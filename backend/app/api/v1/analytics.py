import uuid

from fastapi import APIRouter, HTTPException
from sqlalchemy import case, func, select

from app.adaptive.health import NON_ENDPOINT_FAILURE_CODES
from app.api.v1.deps import (
    READ_ROLES,
    CurrentUser,
    DbSession,
    require_workspace_member,
)
from app.ml.service import read_monitor_anomaly_snapshot
from app.models.monitor import Execution, Incident, Monitor
from app.schemas.execution import (
    MonitorAnalyticsResponse,
    WorkspaceAnalyticsResponse,
)

router = APIRouter(
    prefix="/workspaces/{workspace_id}/monitors/{monitor_id}/analytics",
    tags=["analytics"],
)

workspace_router = APIRouter(
    prefix="/workspaces/{workspace_id}/analytics",
    tags=["analytics"],
)


def _genuine_execution_filters() -> tuple:
    """Exclude incomplete executions and non-endpoint failure outcomes from endpoint metrics."""
    return (
        Execution.status.in_(["SUCCEEDED", "FAILED"]),
        (Execution.failure_code.is_(None))
        | (Execution.failure_code.notin_(NON_ENDPOINT_FAILURE_CODES)),
    )


def _aggregate_execution_summary(
    db: DbSession,
    *,
    workspace_id: uuid.UUID | None = None,
    monitor: Monitor | None = None,
) -> tuple[int, int, float | None]:
    query = select(
        func.count(Execution.id),
        func.coalesce(
            func.sum(
                case(
                    (Execution.status == "SUCCEEDED", 1),
                    else_=0,
                )
            ),
            0,
        ),
        func.avg(Execution.response_time_ms),
    ).where(*_genuine_execution_filters())

    if workspace_id is not None:
        query = query.join(Monitor, Execution.monitor_id == Monitor.id).where(
            Monitor.workspace_id == workspace_id,
            Execution.config_version == Monitor.config_version,
        )
    if monitor is not None:
        query = query.where(
            Execution.monitor_id == monitor.id,
            Execution.config_version == monitor.config_version,
        )

    total, successful, average = db.execute(query).one()
    return (
        int(total),
        int(successful),
        round(float(average), 2) if average is not None else None,
    )


@workspace_router.get(
    "/summary",
    response_model=WorkspaceAnalyticsResponse,
)
def workspace_summary(
    workspace_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
) -> WorkspaceAnalyticsResponse:

    require_workspace_member(db, workspace_id, user, required_roles=READ_ROLES)

    total_monitors, active_monitors = db.execute(
        select(
            func.count(Monitor.id),
            func.coalesce(
                func.sum(
                    case(
                        (Monitor.is_active.is_(True), 1),
                        else_=0,
                    )
                ),
                0,
            ),
        ).where(
            Monitor.workspace_id == workspace_id
        )
    ).one()

    total, successful, average_ms = _aggregate_execution_summary(
        db,
        workspace_id=workspace_id,
    )

    active_incidents = db.scalar(
        select(func.count(Incident.id))
        .join(
            Monitor,
            Incident.monitor_id == Monitor.id,
        )
        .where(
            Monitor.workspace_id == workspace_id,
            Incident.is_active.is_(True),
            Incident.config_version == Monitor.config_version,
        )
    )

    return WorkspaceAnalyticsResponse(
        total_monitors=int(total_monitors),
        active_monitors=int(active_monitors),
        total_executions=total,
        successful_executions=successful,
        failed_executions=total - successful,
        uptime_percentage=round(
            (successful / total * 100) if total else 0,
            2,
        ),
        average_response_time_ms=average_ms,
        active_incidents=int(active_incidents or 0),
    )


@router.get(
    "/summary",
    response_model=MonitorAnalyticsResponse,
)
def monitor_summary(
    workspace_id: uuid.UUID,
    monitor_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
) -> MonitorAnalyticsResponse:

    require_workspace_member(
        db,
        workspace_id,
        user,
        required_roles=READ_ROLES,
    )

    monitor = db.scalar(
        select(Monitor).where(
            Monitor.id == monitor_id,
            Monitor.workspace_id == workspace_id,
        )
    )

    if monitor is None:
        raise HTTPException(
            status_code=404,
            detail="Monitor not found",
        )

    total, successful, average_ms = _aggregate_execution_summary(
        db,
        monitor=monitor,
    )

    return MonitorAnalyticsResponse(
        monitor_id=monitor.id,
        total_executions=total,
        successful_executions=successful,
        uptime_percentage=round(
            (successful / total * 100) if total else 0,
            2,
        ),
        average_response_time_ms=average_ms,
    )


@router.get("/anomaly")
def monitor_anomaly(
    workspace_id: uuid.UUID,
    monitor_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
):
    require_workspace_member(
        db,
        workspace_id,
        user,
        required_roles=READ_ROLES,
    )

    monitor = db.scalar(
        select(Monitor).where(
            Monitor.id == monitor_id,
            Monitor.workspace_id == workspace_id,
        )
    )

    if monitor is None:
        raise HTTPException(
            status_code=404,
            detail="Monitor not found",
        )

    return read_monitor_anomaly_snapshot(db, monitor=monitor)