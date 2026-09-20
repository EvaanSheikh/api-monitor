import uuid

from fastapi import APIRouter, HTTPException
from sqlalchemy import case, func, select

from app.api.v1.deps import CurrentUser, DbSession, require_workspace_member
from app.models.monitor import Execution, Monitor
from app.schemas.execution import MonitorAnalyticsResponse

router = APIRouter(prefix="/workspaces/{workspace_id}/monitors/{monitor_id}/analytics", tags=["analytics"])


@router.get("/summary", response_model=MonitorAnalyticsResponse)
def monitor_summary(
    workspace_id: uuid.UUID, monitor_id: uuid.UUID, db: DbSession, user: CurrentUser
) -> MonitorAnalyticsResponse:
    require_workspace_member(db, workspace_id, user)
    monitor = db.scalar(select(Monitor).where(Monitor.id == monitor_id, Monitor.workspace_id == workspace_id))
    if monitor is None:
        raise HTTPException(status_code=404, detail="Monitor not found")
    total, successful, average = db.execute(
        select(
            func.count(Execution.id),
            func.coalesce(func.sum(case((Execution.status == "SUCCEEDED", 1), else_=0)), 0),
            func.avg(Execution.response_time_ms),
        ).where(Execution.monitor_id == monitor.id, Execution.status != "QUEUED")
    ).one()
    total = int(total)
    successful = int(successful)
    return MonitorAnalyticsResponse(
        monitor_id=monitor.id,
        total_executions=total,
        successful_executions=successful,
        uptime_percentage=round((successful / total * 100) if total else 0, 2),
        average_response_time_ms=round(float(average), 2) if average is not None else None,
    )
