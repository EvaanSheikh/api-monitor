import uuid

from fastapi import APIRouter, HTTPException, Query
from sqlalchemy import select

from app.api.v1.deps import CurrentUser, DbSession, require_workspace_member
from app.models.monitor import Execution, Monitor
from app.schemas.execution import ExecutionResponse

router = APIRouter(
    prefix="/workspaces/{workspace_id}/monitors/{monitor_id}/executions",
    tags=["executions"],
)


@router.get(
    "/latest",
    response_model=ExecutionResponse | None,
)
def latest_execution(
    workspace_id: uuid.UUID,
    monitor_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
) -> Execution | None:
    require_workspace_member(
        db,
        workspace_id,
        user,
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

    return db.scalar(
        select(Execution)
        .where(
            Execution.monitor_id == monitor.id,
            Execution.status != "QUEUED",
        )
        .order_by(
            Execution.completed_at.desc()
        )
        .limit(1)
    )


@router.get(
    "",
    response_model=list[ExecutionResponse],
)
def list_executions(
    workspace_id: uuid.UUID,
    monitor_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
    limit: int = Query(
        default=50,
        ge=1,
        le=100,
    ),
    offset: int = Query(
        default=0,
        ge=0,
    ),
) -> list[Execution]:
    require_workspace_member(
        db,
        workspace_id,
        user,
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

    return list(
        db.scalars(
            select(Execution)
            .where(
                Execution.monitor_id == monitor.id
            )
            .order_by(
                Execution.scheduled_at.desc()
            )
            .limit(limit)
            .offset(offset)
        )
    )