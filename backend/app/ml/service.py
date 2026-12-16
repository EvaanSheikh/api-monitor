from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.adaptive.health import NON_ENDPOINT_FAILURE_CODES
from app.core.security import sanitize_diagnostic_message
from app.ml.anomaly import _HAS_ML, detect_anomaly
from app.models.monitor import AnomalySnapshot, Execution, Monitor

logger = logging.getLogger(__name__)

MAX_TRAINING_OBSERVATIONS = 100
MIN_OBSERVATIONS = 5
MIN_ML_OBSERVATIONS = 10

MODEL_VERSION_NONE = "none"
MODEL_VERSION_HEURISTIC = "heuristic-v1"
MODEL_VERSION_IFOREST = "iforest-v1"


def _snapshot_ttl_seconds(interval_seconds: int) -> int:
    """Bound cached anomaly snapshot lifetime between 15 minutes and 24 hours."""
    return max(900, min(86_400, interval_seconds * 10))


def _genuine_config_executions_filters(monitor_id: uuid.UUID, config_version: int) -> tuple:
    return (
        Execution.monitor_id == monitor_id,
        Execution.config_version == config_version,
        Execution.status.in_(["SUCCEEDED", "FAILED"]),
        (Execution.failure_code.is_(None))
        | (Execution.failure_code.notin_(NON_ENDPOINT_FAILURE_CODES)),
        Execution.completed_at.is_not(None),
    )


def _compute_feature_vectors(
    executions: list[Execution],
) -> tuple[list[float], list[float], list[int]]:
    response_times = [float(execution.response_time_ms or 0) for execution in executions]

    failure_rates: list[float] = []
    for index in range(len(executions)):
        window = executions[max(0, index - 4) : index + 1]
        failures = sum(1 for item in window if item.status != "SUCCEEDED")
        failure_rates.append(failures / len(window))

    status_changes = [0]
    for index in range(1, len(executions)):
        previous_status = executions[index - 1].status_code
        current_status = executions[index].status_code
        status_changes.append(int(previous_status != current_status))

    return response_times, failure_rates, status_changes


def _ensure_and_lock_snapshot(
    db: Session,
    *,
    workspace_id: uuid.UUID,
    monitor_id: uuid.UUID,
    config_version: int,
) -> AnomalySnapshot:
    """Atomically ensure an AnomalySnapshot row exists for (monitor_id, config_version)
    and acquire a PostgreSQL FOR UPDATE row lock on it."""
    db.execute(
        pg_insert(AnomalySnapshot)
        .values(
            id=uuid.uuid4(),
            workspace_id=workspace_id,
            monitor_id=monitor_id,
            config_version=config_version,
            status="TRAINING",
            is_anomaly=False,
            score=0.0,
            label="MODEL_UNAVAILABLE",
            reason="Anomaly training in progress.",
            model_version=MODEL_VERSION_NONE,
            sample_count=0,
        )
        .on_conflict_do_nothing(constraint="uq_anomaly_snapshot_monitor_config")
    )
    locked = db.scalar(
        select(AnomalySnapshot)
        .where(
            AnomalySnapshot.monitor_id == monitor_id,
            AnomalySnapshot.config_version == config_version,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked is None:
        raise RuntimeError("Failed to acquire anomaly snapshot row lock")
    return locked


def _is_candidate_older_than_snapshot(
    db: Session,
    *,
    snapshot: AnomalySnapshot,
    last_execution_id: uuid.UUID | None,
    latest_exec_completed_at: datetime | None,
    sample_count: int,
    started_at: datetime,
) -> bool:
    """Return True if a newer valid result already owns the persisted snapshot."""
    if snapshot.status not in ("READY", "INSUFFICIENT_DATA"):
        return False

    if snapshot.last_execution_id is not None:
        existing_exec = db.get(Execution, snapshot.last_execution_id)
        if existing_exec is not None and existing_exec.completed_at is not None:
            if latest_exec_completed_at is None:
                return True
            existing_key = (
                existing_exec.completed_at.astimezone(UTC),
                str(existing_exec.id),
            )
            candidate_key = (
                latest_exec_completed_at.astimezone(UTC),
                str(last_execution_id),
            )
            if existing_key > candidate_key:
                return True
        elif last_execution_id is None:
            return True

    if snapshot.last_execution_id == last_execution_id:
        if snapshot.sample_count > sample_count:
            return True
        if snapshot.trained_at is not None and snapshot.trained_at.astimezone(UTC) > started_at.astimezone(UTC):
            return True

    return False


def train_monitor_anomaly_snapshot(
    db: Session,
    *,
    monitor_id: uuid.UUID,
    now: datetime | None = None,
) -> AnomalySnapshot | None:
    """Concurrency-safe background workflow to train/score anomaly detection for a
    monitor's active configuration generation and persist the result in PostgreSQL.

    Never raises into caller monitoring/scheduling flows on training failures.
    """
    started_at = now or datetime.now(UTC)

    monitor = db.get(Monitor, monitor_id)
    if monitor is None:
        return None

    workspace_id = monitor.workspace_id
    config_version = monitor.config_version
    interval_seconds = monitor.interval_seconds

    try:
        executions = list(
            db.scalars(
                select(Execution)
                .where(*_genuine_config_executions_filters(monitor_id, config_version))
                .order_by(Execution.completed_at.desc(), Execution.id.desc())
                .limit(MAX_TRAINING_OBSERVATIONS)
            )
        )
        executions.reverse()

        sample_count = len(executions)
        last_execution_id = executions[-1].id if executions else None
        latest_exec_completed_at = executions[-1].completed_at if executions else None
        ttl_seconds = _snapshot_ttl_seconds(interval_seconds)

        if sample_count == 0:
            candidate_status = "INSUFFICIENT_DATA"
            is_anomaly = False
            score = 0.0
            label = "INSUFFICIENT_DATA"
            reason = "No completed execution history is available."
            model_version = MODEL_VERSION_NONE
        else:
            response_times, failure_rates, status_changes = _compute_feature_vectors(executions)
            result = detect_anomaly(
                response_times=response_times,
                failure_rates=failure_rates,
                status_changes=status_changes,
            )
            is_anomaly = result.is_anomaly
            score = result.score
            label = result.label
            reason = result.reason[:500]
            if result.label == "INSUFFICIENT_DATA":
                model_version = MODEL_VERSION_NONE
                candidate_status = "INSUFFICIENT_DATA"
            elif _HAS_ML and sample_count >= MIN_ML_OBSERVATIONS:
                model_version = MODEL_VERSION_IFOREST
                candidate_status = "READY"
            else:
                model_version = MODEL_VERSION_HEURISTIC
                candidate_status = "READY"

        current_monitor = db.scalar(
            select(Monitor)
            .where(Monitor.id == monitor_id)
            .execution_options(populate_existing=True)
        )
        if current_monitor is None or current_monitor.config_version != config_version:
            db.rollback()
            return None

        locked_snapshot = _ensure_and_lock_snapshot(
            db,
            workspace_id=workspace_id,
            monitor_id=monitor_id,
            config_version=config_version,
        )

        if _is_candidate_older_than_snapshot(
            db,
            snapshot=locked_snapshot,
            last_execution_id=last_execution_id,
            latest_exec_completed_at=latest_exec_completed_at,
            sample_count=sample_count,
            started_at=started_at,
        ):
            db.commit()
            return locked_snapshot

        locked_snapshot.workspace_id = workspace_id
        locked_snapshot.status = candidate_status
        locked_snapshot.is_anomaly = is_anomaly
        locked_snapshot.score = score
        locked_snapshot.label = label
        locked_snapshot.reason = reason
        locked_snapshot.model_version = model_version
        locked_snapshot.sample_count = sample_count
        locked_snapshot.last_execution_id = last_execution_id
        locked_snapshot.trained_at = started_at
        locked_snapshot.expires_at = started_at + timedelta(seconds=ttl_seconds)
        locked_snapshot.last_error = None
        db.commit()
        return locked_snapshot

    except Exception as exc:  # noqa: BLE001
        db.rollback()
        safe_err = sanitize_diagnostic_message(exc)
        logger.warning(
            "Anomaly training failed for monitor=%s config_version=%s: %s",
            monitor_id,
            config_version,
            safe_err,
        )
        current_monitor = db.scalar(
            select(Monitor)
            .where(Monitor.id == monitor_id)
            .execution_options(populate_existing=True)
        )
        if current_monitor is None or current_monitor.config_version != config_version:
            db.rollback()
            return None

        locked_snapshot = _ensure_and_lock_snapshot(
            db,
            workspace_id=workspace_id,
            monitor_id=monitor_id,
            config_version=config_version,
        )
        if locked_snapshot.status in ("READY", "INSUFFICIENT_DATA"):
            # Never clobber an already valid snapshot on a failed concurrent training attempt.
            locked_snapshot.last_error = safe_err
        else:
            locked_snapshot.status = "FAILED"
            locked_snapshot.is_anomaly = False
            locked_snapshot.score = 0.0
            locked_snapshot.label = "MODEL_UNAVAILABLE"
            locked_snapshot.reason = "Anomaly evaluation is temporarily unavailable."
            locked_snapshot.model_version = MODEL_VERSION_NONE
            locked_snapshot.last_error = safe_err
        db.commit()
        return locked_snapshot


def read_monitor_anomaly_snapshot(
    db: Session,
    *,
    monitor: Monitor,
    now: datetime | None = None,
) -> dict[str, object]:
    """Read the precomputed anomaly result for a monitor's current configuration.

    Strictly read-only: never performs synchronous IsolationForest training in HTTP handlers.
    """
    if now is None:
        now = datetime.now(UTC)

    snapshot = db.scalar(
        select(AnomalySnapshot).where(
            AnomalySnapshot.workspace_id == monitor.workspace_id,
            AnomalySnapshot.monitor_id == monitor.id,
            AnomalySnapshot.config_version == monitor.config_version,
        )
    )

    if snapshot is None:
        available_count = int(
            db.scalar(
                select(func.count(Execution.id)).where(
                    *_genuine_config_executions_filters(monitor.id, monitor.config_version)
                )
            )
            or 0
        )
        if available_count == 0:
            return {
                "monitor_id": str(monitor.id),
                "config_version": monitor.config_version,
                "status": "INSUFFICIENT_DATA",
                "is_anomaly": False,
                "score": 0.0,
                "label": "INSUFFICIENT_DATA",
                "reason": "No completed execution history is available.",
                "model_version": MODEL_VERSION_NONE,
                "trained_at": None,
                "is_stale": False,
            }
        if available_count < MIN_OBSERVATIONS:
            return {
                "monitor_id": str(monitor.id),
                "config_version": monitor.config_version,
                "status": "INSUFFICIENT_DATA",
                "is_anomaly": False,
                "score": 0.0,
                "label": "INSUFFICIENT_DATA",
                "reason": "At least 5 historical observations are required.",
                "model_version": MODEL_VERSION_NONE,
                "trained_at": None,
                "is_stale": False,
            }
        return {
            "monitor_id": str(monitor.id),
            "config_version": monitor.config_version,
            "status": "UNAVAILABLE",
            "is_anomaly": False,
            "score": 0.0,
            "label": "MODEL_UNAVAILABLE",
            "reason": "Anomaly baseline has not been trained yet for the current configuration.",
            "model_version": MODEL_VERSION_NONE,
            "trained_at": None,
            "is_stale": True,
        }

    if snapshot.status == "FAILED":
        return {
            "monitor_id": str(monitor.id),
            "config_version": monitor.config_version,
            "status": "FAILED",
            "is_anomaly": False,
            "score": 0.0,
            "label": "MODEL_UNAVAILABLE",
            "reason": "Anomaly evaluation is temporarily unavailable.",
            "model_version": snapshot.model_version,
            "trained_at": snapshot.trained_at.isoformat() if snapshot.trained_at else None,
            "is_stale": True,
        }

    is_expired = snapshot.expires_at is not None and snapshot.expires_at <= now
    effective_status = "STALE" if is_expired and snapshot.status == "READY" else snapshot.status

    return {
        "monitor_id": str(monitor.id),
        "config_version": monitor.config_version,
        "status": effective_status,
        "is_anomaly": snapshot.is_anomaly,
        "score": snapshot.score,
        "label": snapshot.label,
        "reason": snapshot.reason,
        "model_version": snapshot.model_version,
        "trained_at": snapshot.trained_at.isoformat() if snapshot.trained_at else None,
        "is_stale": is_expired,
    }
