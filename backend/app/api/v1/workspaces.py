import uuid

from fastapi import APIRouter, Query, status
from sqlalchemy import select

from app.api.v1.deps import OWNER_ROLES, CurrentUser, DbSession, require_workspace_member
from app.models.workspace import Workspace, WorkspaceMember
from app.schemas.workspace import WorkspaceCreate, WorkspaceNotificationUpdate, WorkspaceResponse

router = APIRouter(prefix="/workspaces", tags=["workspaces"])


@router.get("", response_model=list[WorkspaceResponse])
def list_workspaces(
    db: DbSession,
    user: CurrentUser,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> list[Workspace]:
    return list(
        db.scalars(
            select(Workspace)
            .join(WorkspaceMember)
            .where(WorkspaceMember.user_id == user.id)
            .order_by(Workspace.created_at, Workspace.id)
            .limit(limit)
            .offset(offset)
        )
    )


@router.post("", response_model=WorkspaceResponse, status_code=status.HTTP_201_CREATED)
def create_workspace(payload: WorkspaceCreate, db: DbSession, user: CurrentUser) -> Workspace:
    email = str(payload.notification_email).lower() if payload.notification_email else None
    workspace = Workspace(name=payload.name, notification_email=email)
    db.add(workspace)
    db.flush()
    db.add(WorkspaceMember(workspace_id=workspace.id, user_id=user.id, role="owner"))
    db.commit()
    db.refresh(workspace)
    return workspace


@router.put("/{workspace_id}/notifications", response_model=WorkspaceResponse)
def update_workspace_notifications(
    workspace_id: uuid.UUID,
    payload: WorkspaceNotificationUpdate,
    db: DbSession,
    user: CurrentUser,
) -> Workspace:
    require_workspace_member(db, workspace_id, user, required_roles=OWNER_ROLES)
    workspace = db.get(Workspace, workspace_id)
    workspace.notification_email = (
        str(payload.notification_email).lower() if payload.notification_email else None
    )
    db.commit()
    db.refresh(workspace)
    return workspace
