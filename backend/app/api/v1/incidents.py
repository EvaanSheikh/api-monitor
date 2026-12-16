import uuid

from fastapi import APIRouter, Query
from sqlalchemy import select

from app.api.v1.deps import READ_ROLES, CurrentUser, DbSession, require_workspace_member
from app.models.monitor import Incident, Monitor
from app.schemas.execution import IncidentResponse

router = APIRouter(prefix="/workspaces/{workspace_id}/incidents", tags=["incidents"])


@router.get("", response_model=list[IncidentResponse])
def list_incidents(
    workspace_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
    active_only: bool = False,
    monitor_id: uuid.UUID | None = None,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> list[Incident]:
    require_workspace_member(db, workspace_id, user, required_roles=READ_ROLES)
    query = (
        select(Incident)
        .join(Monitor, Incident.monitor_id == Monitor.id)
        .where(Monitor.workspace_id == workspace_id)
        .order_by(Incident.opened_at.desc(), Incident.id.desc())
        .limit(limit)
        .offset(offset)
    )
    if active_only:
        query = query.where(Incident.is_active.is_(True))
    if monitor_id is not None:
        query = query.where(Incident.monitor_id == monitor_id)
    return list(db.scalars(query))
