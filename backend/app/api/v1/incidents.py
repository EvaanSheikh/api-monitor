import uuid

from fastapi import APIRouter, Query
from sqlalchemy import select

from app.api.v1.deps import CurrentUser, DbSession, require_workspace_member
from app.models.monitor import Incident, Monitor
from app.schemas.execution import IncidentResponse

router = APIRouter(prefix="/workspaces/{workspace_id}/incidents", tags=["incidents"])


@router.get("", response_model=list[IncidentResponse])
def list_incidents(
    workspace_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
    active_only: bool = False,
    limit: int = Query(default=50, ge=1, le=100),
) -> list[Incident]:
    require_workspace_member(db, workspace_id, user)
    query = (
        select(Incident)
        .join(Monitor, Incident.monitor_id == Monitor.id)
        .where(Monitor.workspace_id == workspace_id)
        .order_by(Incident.opened_at.desc())
        .limit(limit)
    )
    if active_only:
        query = query.where(Incident.is_active.is_(True))
    return list(db.scalars(query))
