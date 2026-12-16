
import asyncio
import logging
import uuid
from datetime import UTC, datetime, timedelta

from celery.exceptions import SoftTimeLimitExceeded
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.adaptive.health import NON_ENDPOINT_FAILURE_CODES
from app.adaptive.policy import (
    choose_next_interval,
    get_telemetry_freshness_window_seconds,
)
from app.core.security import sanitize_diagnostic_message
from app.db.session import SessionLocal
from app.execution.engine import ExecutionObservation, run_http_check
from app.incidents.service import evaluate_execution
from app.ml.service import train_monitor_anomaly_snapshot
from app.models.monitor import (
    AnomalySnapshot,
    Execution,
    ExecutionAttempt,
    Incident,
    Monitor,
    OutboxEvent,
)
from app.models.workspace import Workspace
from app.notifications.email import (
    IncidentNotificationPayload,
    notifications_configured,
    send_incident_email,
    smtp_transport_configured,
)
from app.workers.celery_app import celery_app

logger = logging.getLogger(__name__)


def _execution_owns_monitor_lease(monitor: Monitor, execution: Execution) -> bool:
    """Verify the execution still holds the monitor's active claim/lease and configuration."""
    return (
        getattr(monitor, "lease_token", None) == getattr(execution, "lease_token", None)
        and getattr(monitor, "config_version", 1) == getattr(execution, "config_version", 1)
        and getattr(monitor, "lifecycle_version", 1) == getattr(execution, "lifecycle_version", 1)
    )


def _lock_monitor_for_worker(db: object, monitor: Monitor) -> Monitor | None:
    """Lock and refresh Monitor from PostgreSQL FOR UPDATE so concurrent updates are visible."""
    if isinstance(db, Session):
        return db.scalar(
            select(Monitor)
            .where(Monitor.id == monitor.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    return monitor


@celery_app.task(
    name="api_monitor.execute_monitor",
    bind=True,
    autoretry_for=(),
    acks_late=True,
    soft_time_limit=120,
    time_limit=150,
)
def execute_monitor(self, execution_id: str) -> None:
    """Run a queued monitor check and save its result with lease fencing."""

    execution_uuid = uuid.UUID(execution_id)

    with SessionLocal() as db:
        claimed_monitor_id = db.execute(
            update(Execution)
            .where(
                Execution.id == execution_uuid,
                Execution.status.in_(["QUEUED", "PENDING"]),
            )
            .values(status="RUNNING")
            .returning(Execution.monitor_id)
        ).scalar_one_or_none()

        if claimed_monitor_id is None:
            db.rollback()
            return

        execution = db.get(Execution, execution_uuid)
        monitor = db.get(Monitor, claimed_monitor_id)

        if execution is None or monitor is None:
            db.rollback()
            return

        exec_config_version = getattr(execution, "config_version", 1)
        exec_lifecycle_version = getattr(execution, "lifecycle_version", 1)

        superseded_failure_code: str | None = None
        if exec_config_version != getattr(monitor, "config_version", 1):
            superseded_failure_code = "CONFIG_SUPERSEDED"
        elif not getattr(monitor, "is_active", True):
            superseded_failure_code = "MONITOR_PAUSED"
        elif exec_lifecycle_version != getattr(monitor, "lifecycle_version", 1):
            superseded_failure_code = "LIFECYCLE_SUPERSEDED"

        if superseded_failure_code is not None:
            # Classify config updates, pauses, and lifecycle resets distinctly without probing.
            execution.status = "FAILED"
            execution.completed_at = datetime.now(UTC)
            execution.failure_code = superseded_failure_code
            locked_monitor = _lock_monitor_for_worker(db, monitor)
            if locked_monitor is not None and _execution_owns_monitor_lease(
                locked_monitor, execution
            ):
                locked_monitor.lease_owner = None
                locked_monitor.lease_expires_at = None
                locked_monitor.lease_token = None
            db.commit()
            return

        probe_url = monitor.url
        probe_method = monitor.method
        probe_timeout_seconds = monitor.timeout_seconds
        probe_expected_status_code = monitor.expected_status_code

        attempt = ExecutionAttempt(
            execution_id=execution.id,
            attempt_number=1,
            status="RUNNING",
        )
        db.add(attempt)
        db.commit()

        try:
            observation = asyncio.run(
                run_http_check(
                    url=probe_url,
                    method=probe_method,
                    timeout_seconds=probe_timeout_seconds,
                    expected_status_code=probe_expected_status_code,
                )
            )
        except SoftTimeLimitExceeded:
            logger.warning("Monitor %s execution %s hit worker soft time limit", monitor.id, execution.id)
            observation = ExecutionObservation(
                status="FAILED",
                status_code=None,
                response_time_ms=None,
                response_size_bytes=0,
                failure_code="TIMEOUT",
            )
        except Exception:
            logger.exception("HTTP check execution failed unexpectedly")
            observation = ExecutionObservation(
                status="FAILED",
                status_code=None,
                response_time_ms=None,
                response_size_bytes=0,
                failure_code="WORKER_ERROR",
            )

        # Ensure recovery has not already marked this execution as failed.
        current_execution_id = db.scalar(
            select(Execution.id)
            .where(
                Execution.id == execution.id,
                Execution.status == "RUNNING",
            )
            .with_for_update()
        )

        if current_execution_id is None:
            db.rollback()
            return

        previous_executions = list(
            db.scalars(
                select(Execution)
                .where(
                    Execution.monitor_id == monitor.id,
                    Execution.id != execution.id,
                    Execution.config_version == exec_config_version,
                    Execution.lifecycle_version == exec_lifecycle_version,
                    Execution.status.in_(["SUCCEEDED", "FAILED"]),
                    (Execution.failure_code.is_(None))
                    | (Execution.failure_code.notin_(NON_ENDPOINT_FAILURE_CODES)),
                )
                .order_by(Execution.completed_at.desc().nulls_last())
                .limit(20)
            )
        )

        consecutive_failures = 0

        for previous in previous_executions:
            if previous.status == "FAILED":
                consecutive_failures += 1
            else:
                break

        now = datetime.now(UTC)

        attempt.status = observation.status
        attempt.completed_at = now
        attempt.status_code = observation.status_code
        attempt.response_time_ms = observation.response_time_ms
        attempt.response_size_bytes = observation.response_size_bytes
        attempt.failure_code = observation.failure_code

        execution.status = observation.status
        execution.completed_at = now
        execution.status_code = observation.status_code
        execution.response_time_ms = observation.response_time_ms
        execution.response_size_bytes = observation.response_size_bytes
        execution.failure_code = observation.failure_code

        locked_monitor = _lock_monitor_for_worker(db, monitor)
        if locked_monitor is None:
            db.rollback()
            return

        # Flush execution's terminal status into the current transaction so
        # evaluate_execution()'s PostgreSQL query sees it under autoflush=False.
        db.flush()

        evaluate_execution(
            db,
            execution=execution,
            monitor=locked_monitor,
        )

        if observation.status == "FAILED":
            current_consecutive_failures = consecutive_failures + 1
        else:
            current_consecutive_failures = 0

        freshness_cutoff = now - timedelta(
            seconds=get_telemetry_freshness_window_seconds(locked_monitor.interval_seconds)
        )
        previous_response_time_ms = None
        if previous_executions:
            prev_exec = previous_executions[0]
            if (
                prev_exec.status == "SUCCEEDED"
                and prev_exec.completed_at is not None
                and prev_exec.completed_at >= freshness_cutoff
            ):
                previous_response_time_ms = prev_exec.response_time_ms

        decision = choose_next_interval(
            base_interval_seconds=locked_monitor.interval_seconds,
            is_success=observation.status == "SUCCEEDED",
            response_time_ms=observation.response_time_ms,
            previous_response_time_ms=previous_response_time_ms,
            consecutive_failures=current_consecutive_failures,
        )

        if _execution_owns_monitor_lease(locked_monitor, execution):
            locked_monitor.adaptive_interval_seconds = decision.next_interval_seconds
            if getattr(locked_monitor, "is_active", True):
                locked_monitor.next_check_at = now + timedelta(
                    seconds=decision.next_interval_seconds
                )
            locked_monitor.lease_owner = None
            locked_monitor.lease_expires_at = None
            locked_monitor.lease_token = None

        db.commit()

        logger.info(
            "Adaptive schedule decision: monitor=%s state=%s reason=%s failures=%d next_interval=%ds",
            locked_monitor.id,
            decision.state,
            decision.reason,
            current_consecutive_failures,
            decision.next_interval_seconds,
        )


@celery_app.task(name="api_monitor.recover_stale_executions")
def recover_stale_executions() -> int:
    """Mark executions abandoned by a worker as failed, including stale queued tasks."""

    now = datetime.now(UTC)
    stale_cutoff = now - timedelta(seconds=300)
    recovered = 0

    with SessionLocal() as db:
        # 1. Recover executions that crashed during running attempt
        stale_executions = list(
            db.execute(
                select(Execution, ExecutionAttempt, Monitor)
                .join(
                    ExecutionAttempt,
                    ExecutionAttempt.execution_id == Execution.id,
                )
                .join(
                    Monitor,
                    Monitor.id == Execution.monitor_id,
                )
                .where(
                    Execution.status == "RUNNING",
                    ExecutionAttempt.status == "RUNNING",
                    ExecutionAttempt.attempt_number == 1,
                    ExecutionAttempt.started_at <= stale_cutoff,
                )
                .with_for_update(
                    skip_locked=True,
                    of=Execution,
                )
            ).all()
        )

        for execution, attempt, monitor in stale_executions:
            timeout_seconds = max(
                300,
                monitor.timeout_seconds * 2 + 60,
            )
            started_at = attempt.started_at

            if started_at is None:
                continue

            if started_at > now - timedelta(seconds=timeout_seconds):
                continue

            execution.status = "FAILED"
            execution.completed_at = now
            execution.failure_code = "WORKER_LOST"

            attempt.status = "FAILED"
            attempt.completed_at = now
            attempt.failure_code = "WORKER_LOST"

            locked_monitor = _lock_monitor_for_worker(db, monitor) or monitor
            if _execution_owns_monitor_lease(locked_monitor, execution):
                locked_monitor.lease_owner = None
                locked_monitor.lease_expires_at = None
                locked_monitor.lease_token = None
                if getattr(locked_monitor, "is_active", True):
                    locked_monitor.next_check_at = now + timedelta(
                        seconds=max(10, locked_monitor.interval_seconds)
                    )

            evaluate_execution(
                db,
                execution=execution,
                monitor=locked_monitor,
            )

            recovered += 1

        # 2. Recover executions stuck in QUEUED whose Celery task was lost or never claimed
        stale_queued_executions = list(
            db.execute(
                select(Execution, Monitor)
                .join(Monitor, Monitor.id == Execution.monitor_id)
                .where(
                    Execution.status.in_(["QUEUED", "PENDING"]),
                    Execution.scheduled_at <= stale_cutoff,
                )
                .with_for_update(
                    skip_locked=True,
                    of=Execution,
                )
            ).all()
        )

        for row in stale_queued_executions:
            exec_item = row[0]
            if getattr(exec_item, "status", None) not in ("QUEUED", "PENDING"):
                continue
            monitor_item = row[1] if len(row) == 2 else row[2]

            exec_item.status = "FAILED"
            exec_item.completed_at = now
            exec_item.failure_code = "WORKER_LOST"

            locked_monitor = _lock_monitor_for_worker(db, monitor_item) or monitor_item
            if _execution_owns_monitor_lease(locked_monitor, exec_item):
                locked_monitor.lease_owner = None
                locked_monitor.lease_expires_at = None
                locked_monitor.lease_token = None
                if getattr(locked_monitor, "is_active", True):
                    locked_monitor.next_check_at = now + timedelta(
                        seconds=max(10, locked_monitor.interval_seconds)
                    )

            evaluate_execution(
                db,
                execution=exec_item,
                monitor=locked_monitor,
            )

            recovered += 1

        db.commit()

    return recovered


@celery_app.task(name="api_monitor.train_monitor_anomaly")
def train_monitor_anomaly(monitor_id: str) -> bool:
    """Train and persist an anomaly detection snapshot for one monitor in the background."""
    monitor_uuid = uuid.UUID(monitor_id)
    with SessionLocal() as db:
        snapshot = train_monitor_anomaly_snapshot(db, monitor_id=monitor_uuid)
        return snapshot is not None


@celery_app.task(name="api_monitor.train_anomaly_models")
def train_anomaly_models() -> int:
    """Periodically train/refresh anomaly snapshots for active monitors."""
    now = datetime.now(UTC)
    trained = 0
    with SessionLocal() as db:
        monitors = list(
            db.scalars(select(Monitor).where(Monitor.is_active.is_(True)))
        )
        for monitor in monitors:
            snapshot = db.scalar(
                select(AnomalySnapshot).where(
                    AnomalySnapshot.monitor_id == monitor.id,
                    AnomalySnapshot.config_version == monitor.config_version,
                )
            )
            latest_exec_id = db.scalar(
                select(Execution.id)
                .where(
                    Execution.monitor_id == monitor.id,
                    Execution.config_version == monitor.config_version,
                    Execution.status.in_(["SUCCEEDED", "FAILED"]),
                    (Execution.failure_code.is_(None))
                    | (Execution.failure_code.notin_(NON_ENDPOINT_FAILURE_CODES)),
                    Execution.completed_at.is_not(None),
                )
                .order_by(Execution.completed_at.desc())
                .limit(1)
            )
            needs_refresh = (
                snapshot is None
                or (snapshot.expires_at is not None and snapshot.expires_at <= now)
                or snapshot.last_execution_id != latest_exec_id
                or snapshot.status == "FAILED"
            )
            if not needs_refresh:
                continue
            result = train_monitor_anomaly_snapshot(db, monitor_id=monitor.id, now=now)
            if result is not None:
                trained += 1
    return trained


@celery_app.task(
    name="api_monitor.send_incident_notification",
    bind=True,
    max_retries=3,
    default_retry_delay=60,
)
def send_incident_notification(self, outbox_event_id: str) -> bool:
    """Asynchronously deliver an incident email notification with durable lifecycle."""
    event_uuid = uuid.UUID(outbox_event_id)
    now = datetime.now(UTC)
    stale_cutoff = now - timedelta(seconds=300)
    worker_token = f"worker-{uuid.uuid4().hex}"

    # Phase 1: Claim and validate event state under row lock
    with SessionLocal() as db:
        event = db.scalar(
            select(OutboxEvent)
            .where(OutboxEvent.id == event_uuid)
            .with_for_update()
        )
        if event is None:
            logger.warning(
                "Outbox event %s not found for notification delivery",
                outbox_event_id,
            )
            return False

        # Idempotency check: if already delivered, do not send duplicate
        if event.status == "DELIVERED":
            logger.info(
                "Notification %s already delivered (idempotent skip)",
                outbox_event_id,
            )
            return True

        # Terminal / skipped states: do not retry
        if event.status in ("FAILED", "SKIPPED"):
            logger.info(
                "Notification %s is in terminal state %s, skipping",
                outbox_event_id,
                event.status,
            )
            return False

        # Concurrency protection: actively PROCESSING by another worker
        if (
            event.status == "PROCESSING"
            and event.claimed_at is not None
            and event.claimed_at > stale_cutoff
        ):
            logger.info(
                "Notification %s is actively being processed by another worker, skipping duplicate",
                outbox_event_id,
            )
            return False

        if not notifications_configured():
            event.status = "SKIPPED"
            event.last_error = "Notifications not configured"
            event.claim_token = None
            db.commit()
            return False

        incident = db.get(Incident, event.aggregate_id)
        if incident is None:
            event.status = "SKIPPED"
            event.last_error = "Aggregate incident not found"
            event.claim_token = None
            db.commit()
            return False

        monitor = db.get(Monitor, incident.monitor_id)
        if monitor is None:
            event.status = "SKIPPED"
            event.last_error = "Associated monitor not found"
            event.claim_token = None
            db.commit()
            return False

        workspace = db.get(Workspace, monitor.workspace_id)
        recipient_email = getattr(workspace, "notification_email", None)
        if recipient_email is not None:
            recipient_email = recipient_email.strip() or None
        if smtp_transport_configured() and not recipient_email:
            event.status = "SKIPPED"
            event.last_error = "Workspace notifications not configured"
            event.claim_token = None
            db.commit()
            return False

        # Extract all required Incident, Monitor, and Workspace fields while session is open
        notification_payload = IncidentNotificationPayload(
            incident_id=incident.id,
            monitor_id=monitor.id,
            monitor_name=str(monitor.name),
            monitor_url=str(monitor.url),
            failure_code=incident.failure_code,
            opened_at=incident.opened_at,
            resolved_at=incident.resolved_at,
            workspace_id=monitor.workspace_id,
            recipient_email=recipient_email,
        )

        # Mark PROCESSING state and claim token under row lock
        event.status = "PROCESSING"
        event.claimed_at = now
        event.claim_token = worker_token
        event_type = event.event_type
        db.commit()

    # Phase 2: Deliver via SMTP outside DB transaction
    current_retries = self.request.retries
    max_retries = self.max_retries or 3
    delay = int(self.default_retry_delay * (2 ** current_retries))

    try:
        delivered = send_incident_email(
            event_type=event_type,
            payload=notification_payload,
        )
    except Exception as exc:
        safe_error = sanitize_diagnostic_message(exc)
        logger.warning(
            "Failed to send incident email for event %s: %s (attempt %s/%s)",
            outbox_event_id,
            safe_error,
            current_retries + 1,
            max_retries,
        )

        with SessionLocal() as db:
            ev = db.scalar(
                select(OutboxEvent)
                .where(
                    OutboxEvent.id == event_uuid,
                    OutboxEvent.claim_token == worker_token,
                )
                .with_for_update()
            )
            if ev:
                ev.retry_count = current_retries + 1
                ev.last_error = safe_error
                if current_retries >= max_retries:
                    ev.status = "FAILED"
                    ev.claim_token = None
                else:
                    # Valid state transition on retry: return to PUBLISHED, refresh published_at
                    # so recover_stale_outbox_events does not re-dispatch while countdown sleeps.
                    ev.status = "PUBLISHED"
                    ev.published_at = datetime.now(UTC)
                    ev.claimed_at = None
                    ev.claim_token = None
                db.commit()

        if current_retries >= max_retries:
            logger.error(
                "Exhausted retries delivering notification %s: %s",
                outbox_event_id,
                safe_error,
            )
            return False

        raise self.retry(exc=exc, countdown=delay) from exc

    # Phase 3: Classify outcome of send_incident_email
    finish_time = datetime.now(UTC)

    # 1. DELIVERED
    if delivered is True:
        with SessionLocal() as db:
            db.execute(
                update(OutboxEvent)
                .where(
                    OutboxEvent.id == event_uuid,
                    OutboxEvent.status == "PROCESSING",
                    OutboxEvent.claim_token == worker_token,
                )
                .values(
                    status="DELIVERED",
                    delivered_at=finish_time,
                    last_error=None,
                    claim_token=None,
                )
            )
            db.commit()
        return True

    # 2. FALSE RETURN - Must never leave event in PROCESSING!
    if not notifications_configured():
        with SessionLocal() as db:
            db.execute(
                update(OutboxEvent)
                .where(
                    OutboxEvent.id == event_uuid,
                    OutboxEvent.claim_token == worker_token,
                )
                .values(
                    status="SKIPPED",
                    last_error="Notifications not configured",
                    claim_token=None,
                )
            )
            db.commit()
        return False

    if event_type not in {"INCIDENT_OPENED", "INCIDENT_RESOLVED"}:
        with SessionLocal() as db:
            db.execute(
                update(OutboxEvent)
                .where(
                    OutboxEvent.id == event_uuid,
                    OutboxEvent.claim_token == worker_token,
                )
                .values(
                    status="SKIPPED",
                    last_error=f"Unsupported notification event type: {event_type}",
                    claim_token=None,
                )
            )
            db.commit()
        return False

    # Delivery returned False while configured - handle retry or failure
    safe_error = "SMTP delivery returned False"
    logger.warning(
        "SMTP delivery returned False for event %s (attempt %s/%s)",
        outbox_event_id,
        current_retries + 1,
        max_retries,
    )

    with SessionLocal() as db:
        ev = db.scalar(
            select(OutboxEvent)
            .where(
                OutboxEvent.id == event_uuid,
                OutboxEvent.claim_token == worker_token,
            )
            .with_for_update()
        )
        if ev:
            ev.retry_count = current_retries + 1
            ev.last_error = safe_error
            if current_retries >= max_retries:
                ev.status = "FAILED"
                ev.claim_token = None
            else:
                ev.status = "PUBLISHED"
                ev.published_at = datetime.now(UTC)
                ev.claimed_at = None
                ev.claim_token = None
            db.commit()

    if current_retries >= max_retries:
        logger.error(
            "Exhausted retries delivering notification %s: %s",
            outbox_event_id,
            safe_error,
        )
        return False

    raise self.retry(
        exc=RuntimeError("SMTP delivery returned False"),
        countdown=delay,
    )
