import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import select

from app.api.v1.deps import CurrentUser, DbSession, require_workspace_member
from app.models.monitor import Monitor
from app.schemas.monitor import MonitorCreate, MonitorResponse

router = APIRouter(
    prefix="/workspaces/{workspace_id}/monitors",
    tags=["monitors"],
)


@router.get("", response_model=list[MonitorResponse])
def list_monitors(
    workspace_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
) -> list[Monitor]:
    require_workspace_member(db, workspace_id, user)

    return list(
        db.scalars(
            select(Monitor)
            .where(Monitor.workspace_id == workspace_id)
            .order_by(Monitor.created_at.desc())
        )
    )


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
) -> Monitor:
    require_workspace_member(db, workspace_id, user)

    monitor = Monitor(
        workspace_id=workspace_id,
        name=payload.name.strip(),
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

    return monitor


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
) -> Monitor:
    require_workspace_member(db, workspace_id, user)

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

    monitor.name = payload.name.strip()
    monitor.url = str(payload.url)
    monitor.method = payload.method
    monitor.interval_seconds = payload.interval_seconds
    monitor.timeout_seconds = payload.timeout_seconds
    monitor.expected_status_code = payload.expected_status_code

    # Recalculate the next execution after changing the interval.
    monitor.next_check_at = datetime.now(UTC)

    db.commit()
    db.refresh(monitor)

    return monitor


@router.post(
    "/{monitor_id}/pause",
    response_model=MonitorResponse,
)
def pause_monitor(
    workspace_id: uuid.UUID,
    monitor_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
) -> Monitor:
    require_workspace_member(db, workspace_id, user)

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

    monitor.is_active = False

    db.commit()
    db.refresh(monitor)

    return monitor


@router.post(
    "/{monitor_id}/resume",
    response_model=MonitorResponse,
)
def resume_monitor(
    workspace_id: uuid.UUID,
    monitor_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
) -> Monitor:
    require_workspace_member(db, workspace_id, user)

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

    monitor.is_active = True
    monitor.next_check_at = datetime.now(UTC)

    db.commit()
    db.refresh(monitor)

    return monitor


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
    require_workspace_member(db, workspace_id, user)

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