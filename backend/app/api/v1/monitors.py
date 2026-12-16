import uuid
from collections import defaultdict
from collections.abc import Sequence
from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import func, select

from app.adaptive.health import (
    MATERIAL_CONFIG_FIELDS,
    NON_ENDPOINT_FAILURE_CODES,
    evaluate_monitor_health,
)
from app.api.v1.deps import (
    READ_ROLES,
    WRITE_ROLES,
    CurrentUser,
    DbSession,
    require_workspace_member,
)
from app.models.monitor import Execution, Incident, Monitor
from app.schemas.execution import ExecutionResponse
from app.schemas.monitor import MonitorCreate, MonitorResponse

router = APIRouter(
    prefix="/workspaces/{workspace_id}/monitors",
    tags=["monitors"],
)


def _genuine_completed_execution_filters() -> tuple:
    return (
        Execution.status.in_(["SUCCEEDED", "FAILED"]),
        (Execution.failure_code.is_(None))
        | (Execution.failure_code.notin_(NON_ENDPOINT_FAILURE_CODES)),
    )


def build_monitor_response(
    db,
    monitor: Monitor,
    compute_adaptive: bool = True,
    now: datetime | None = None,
    recent_executions: Sequence[Execution] | None = None,
    has_active_incident: bool | None = None,
) -> MonitorResponse:
    """Build monitor response using the authoritative backend health-state evaluator."""
    config_version = getattr(monitor, "config_version", 1)
    lifecycle_version = getattr(monitor, "lifecycle_version", 1)

    if compute_adaptive:
        if now is None:
            now = datetime.now(UTC)

        if recent_executions is None:
            recent_executions = list(
                db.scalars(
                    select(Execution)
                    .where(
                        Execution.monitor_id == monitor.id,
                        Execution.config_version == config_version,
                        Execution.lifecycle_version == lifecycle_version,
                        *_genuine_completed_execution_filters(),
                    )
                    .order_by(Execution.completed_at.desc().nulls_last())
                    .limit(20)
                )
            )

        if has_active_incident is None:
            has_active_incident = (
                db.scalar(
                    select(Incident.id).where(
                        Incident.monitor_id == monitor.id,
                        Incident.is_active.is_(True),
                        Incident.config_version == config_version,
                    )
                )
                is not None
            )

        evaluation = evaluate_monitor_health(
            monitor=monitor,
            recent_executions=recent_executions,
            has_active_incident=has_active_incident,
            now=now,
        )
        health_state = evaluation.health_state
        health_reason = evaluation.health_reason
        adaptive_state = evaluation.adaptive_state
        adaptive_reason = evaluation.adaptive_reason
        adaptive_interval = evaluation.adaptive_interval_seconds
    else:
        health_state = "PAUSED" if not monitor.is_active else "UNKNOWN"
        health_reason = "monitor_paused" if not monitor.is_active else "no_telemetry"
        adaptive_state = "PAUSED" if not monitor.is_active else "UNKNOWN"
        adaptive_reason = health_reason
        adaptive_interval = monitor.interval_seconds

    latest_execution = (
        ExecutionResponse.model_validate(recent_executions[0])
        if compute_adaptive and recent_executions
        else None
    )

    return MonitorResponse(
        id=monitor.id,
        workspace_id=monitor.workspace_id,
        name=monitor.name,
        url=monitor.url,
        method=monitor.method,
        interval_seconds=monitor.interval_seconds,
        timeout_seconds=monitor.timeout_seconds,
        expected_status_code=monitor.expected_status_code,
        is_active=monitor.is_active,
        next_check_at=monitor.next_check_at,
        config_version=config_version,
        lifecycle_version=lifecycle_version,
        health_state=health_state,
        health_reason=health_reason,
        adaptive_state=adaptive_state,
        adaptive_reason=adaptive_reason,
        adaptive_interval_seconds=adaptive_interval,
        latest_execution=latest_execution,
    )


def _load_recent_executions_by_monitor(
    db,
    monitors: Sequence[Monitor],
    per_monitor_limit: int = 20,
) -> dict[uuid.UUID, list[Execution]]:
    """Batch-load recent genuine completed executions matching each monitor's current
    configuration and lifecycle generation in a single PostgreSQL query."""
    if not monitors:
        return {}

    monitor_ids = [monitor.id for monitor in monitors]
    ranked = (
        select(
            Execution.id.label("exec_id"),
            func.row_number()
            .over(
                partition_by=Execution.monitor_id,
                order_by=Execution.completed_at.desc().nulls_last(),
            )
            .label("rn"),
        )
        .join(Monitor, Execution.monitor_id == Monitor.id)
        .where(
            Execution.monitor_id.in_(monitor_ids),
            Execution.config_version == Monitor.config_version,
            Execution.lifecycle_version == Monitor.lifecycle_version,
            *_genuine_completed_execution_filters(),
        )
        .subquery()
    )

    executions = list(
        db.scalars(
            select(Execution)
            .join(ranked, Execution.id == ranked.c.exec_id)
            .where(ranked.c.rn <= per_monitor_limit)
            .order_by(Execution.monitor_id, ranked.c.rn)
        )
    )

    grouped: dict[uuid.UUID, list[Execution]] = defaultdict(list)
    for execution in executions:
        grouped[execution.monitor_id].append(execution)
    return grouped


def _load_active_incident_monitor_ids(
    db,
    monitors: Sequence[Monitor],
) -> set[uuid.UUID]:
    """Batch-load monitor IDs that currently have an active incident for their current config."""
    if not monitors:
        return set()
    monitor_ids = [monitor.id for monitor in monitors]
    return set(
        db.scalars(
            select(Incident.monitor_id)
            .join(Monitor, Incident.monitor_id == Monitor.id)
            .where(
                Incident.monitor_id.in_(monitor_ids),
                Incident.is_active.is_(True),
                Incident.config_version == Monitor.config_version,
            )
        )
    )


@router.get("", response_model=list[MonitorResponse])
def list_monitors(
    workspace_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> list[MonitorResponse]:
    require_workspace_member(db, workspace_id, user, required_roles=READ_ROLES)

    monitors = list(
        db.scalars(
            select(Monitor)
            .where(Monitor.workspace_id == workspace_id)
            .order_by(Monitor.created_at.desc(), Monitor.id.desc())
            .limit(limit)
            .offset(offset)
        )
    )
    now = datetime.now(UTC)
    recent_by_monitor = _load_recent_executions_by_monitor(db, monitors)
    active_incident_monitors = _load_active_incident_monitor_ids(db, monitors)

    return [
        build_monitor_response(
            db,
            monitor,
            compute_adaptive=True,
            now=now,
            recent_executions=recent_by_monitor.get(monitor.id, []),
            has_active_incident=monitor.id in active_incident_monitors,
        )
        for monitor in monitors
    ]


@router.post(
    "",
    response_model=MonitorResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_monitor(
    workspace_id: uuid.UUID,
    payload: MonitorCreate,
    db: DbSession,
    user: CurrentUser,
) -> MonitorResponse:
    require_workspace_member(db, workspace_id, user, required_roles=WRITE_ROLES)

    monitor = Monitor(
        workspace_id=workspace_id,
        name=payload.name,
        url=str(payload.url),
        method=payload.method,
        interval_seconds=payload.interval_seconds,
        timeout_seconds=payload.timeout_seconds,
        expected_status_code=payload.expected_status_code,
        next_check_at=datetime.now(UTC),
    )

    db.add(monitor)
    db.commit()
    db.refresh(monitor)

    return build_monitor_response(db, monitor)


@router.put(
    "/{monitor_id}",
    response_model=MonitorResponse,
)
def update_monitor(
    workspace_id: uuid.UUID,
    monitor_id: uuid.UUID,
    payload: MonitorCreate,
    db: DbSession,
    user: CurrentUser,
) -> MonitorResponse:
    require_workspace_member(db, workspace_id, user, required_roles=WRITE_ROLES)

    monitor = db.scalar(
        select(Monitor)
        .where(
            Monitor.id == monitor_id,
            Monitor.workspace_id == workspace_id,
        )
        .with_for_update()
    )

    if monitor is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Monitor not found",
        )

    proposed_values = {
        "url": str(payload.url),
        "method": payload.method,
        "timeout_seconds": payload.timeout_seconds,
        "expected_status_code": payload.expected_status_code,
        "failure_threshold": monitor.failure_threshold,
    }
    material_changed = any(
        getattr(monitor, field) != proposed_values[field]
        for field in MATERIAL_CONFIG_FIELDS
    )
    interval_changed = monitor.interval_seconds != payload.interval_seconds

    now = datetime.now(UTC)
    monitor.name = payload.name
    monitor.url = proposed_values["url"]
    monitor.method = proposed_values["method"]
    monitor.interval_seconds = payload.interval_seconds
    monitor.timeout_seconds = proposed_values["timeout_seconds"]
    monitor.expected_status_code = proposed_values["expected_status_code"]

    if material_changed:
        monitor.config_version += 1
        monitor.lease_owner = None
        monitor.lease_expires_at = None
        monitor.lease_token = None
        monitor.adaptive_interval_seconds = None
        monitor.next_check_at = now

        # Supersede any active incident from the obsolete configuration generation
        # atomically inside the same transaction so old outages never carry over.
        active_incidents = list(
            db.scalars(
                select(Incident)
                .where(
                    Incident.monitor_id == monitor.id,
                    Incident.is_active.is_(True),
                )
                .with_for_update()
            )
        )
        for active_incident in active_incidents:
            active_incident.status = "SUPERSEDED"
            active_incident.is_active = False
            active_incident.resolved_at = now
            active_incident.resolution_reason = "CONFIG_CHANGED"
    elif interval_changed:
        monitor.next_check_at = now

    db.commit()
    db.refresh(monitor)

    return build_monitor_response(db, monitor)


@router.post(
    "/{monitor_id}/pause",
    response_model=MonitorResponse,
)
def pause_monitor(
    workspace_id: uuid.UUID,
    monitor_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
) -> MonitorResponse:
    require_workspace_member(db, workspace_id, user, required_roles=WRITE_ROLES)

    monitor = db.scalar(
        select(Monitor)
        .where(
            Monitor.id == monitor_id,
            Monitor.workspace_id == workspace_id,
        )
        .with_for_update()
    )

    if monitor is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Monitor not found",
        )

    monitor.is_active = False
    monitor.lease_owner = None
    monitor.lease_expires_at = None
    monitor.lease_token = None
    monitor.adaptive_interval_seconds = None

    db.commit()
    db.refresh(monitor)

    return build_monitor_response(db, monitor)


@router.post(
    "/{monitor_id}/resume",
    response_model=MonitorResponse,
)
def resume_monitor(
    workspace_id: uuid.UUID,
    monitor_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
) -> MonitorResponse:
    require_workspace_member(db, workspace_id, user, required_roles=WRITE_ROLES)

    monitor = db.scalar(
        select(Monitor)
        .where(
            Monitor.id == monitor_id,
            Monitor.workspace_id == workspace_id,
        )
        .with_for_update()
    )

    if monitor is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Monitor not found",
        )

    if not monitor.is_active:
        # Advance monitoring lifecycle generation while preserving config_version so
        # historical analytics remain intact, yet pre-pause probes are not projected
        # as fresh post-resume telemetry.
        monitor.lifecycle_version += 1
        monitor.lease_owner = None
        monitor.lease_expires_at = None
        monitor.lease_token = None
        monitor.adaptive_interval_seconds = None

    monitor.is_active = True
    monitor.next_check_at = datetime.now(UTC)

    db.commit()
    db.refresh(monitor)

    return build_monitor_response(db, monitor)


@router.delete(
    "/{monitor_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_monitor(
    workspace_id: uuid.UUID,
    monitor_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
) -> None:
    require_workspace_member(db, workspace_id, user, required_roles=WRITE_ROLES)

    monitor = db.scalar(
        select(Monitor).where(
            Monitor.id == monitor_id,
            Monitor.workspace_id == workspace_id,
        )
    )

    if monitor is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Monitor not found",
        )

    db.delete(monitor)
    db.commit()