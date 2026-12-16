import uuid

from fastapi import APIRouter, HTTPException, Query
from sqlalchemy import select

from app.adaptive.health import NON_ENDPOINT_FAILURE_CODES
from app.api.v1.deps import READ_ROLES, CurrentUser, DbSession, require_workspace_member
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

    return db.scalar(
        select(Execution)
        .where(
            Execution.monitor_id == monitor.id,
            Execution.config_version == monitor.config_version,
            Execution.lifecycle_version == monitor.lifecycle_version,
            # Exclude incomplete executions and non-endpoint outcomes so /latest
            # returns the most recent completed customer endpoint probe observation.
            Execution.status.in_(["SUCCEEDED", "FAILED"]),
            (Execution.failure_code.is_(None))
            | (Execution.failure_code.notin_(NON_ENDPOINT_FAILURE_CODES)),
        )
        .order_by(
            # nulls_last() ensures that any row with a NULL completed_at sorts after
            # all completed rows rather than floating to the top (PostgreSQL default).
            Execution.completed_at.desc().nulls_last()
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