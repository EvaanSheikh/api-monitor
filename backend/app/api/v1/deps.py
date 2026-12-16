import secrets
import uuid
from collections.abc import Collection
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import rate_limit
from app.core.security import decode_access_token_payload
from app.db.session import get_db
from app.models.user import User
from app.models.workspace import WorkspaceMember

ACCESS_COOKIE_NAME = "pw_access_token"
CSRF_COOKIE_NAME = "pw_csrf_token"
CSRF_HEADER_NAME = "x-csrf-token"

OWNER_ROLES = frozenset({"owner"})
WRITE_ROLES = frozenset({"owner", "admin"})
READ_ROLES = frozenset({"owner", "admin", "member", "viewer"})

_SAFE_HTTP_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

DbSession = Annotated[Session, Depends(get_db)]
bearer_scheme = HTTPBearer(auto_error=False)
BearerCredentials = Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)]


def extract_request_token(
    request: Request | None,
    credentials: HTTPAuthorizationCredentials | None,
) -> tuple[str, bool]:
    """Return `(jwt_token, used_cookie_auth)` or raise 401 if unauthenticated."""
    if credentials is not None and credentials.credentials:
        return credentials.credentials, False
    cookie_token = request.cookies.get(ACCESS_COOKIE_NAME) if request is not None else None
    if cookie_token:
        return cookie_token, True
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Authentication required",
        headers={"WWW-Authenticate": "Bearer"},
    )


def enforce_cookie_csrf(request: Request | None, *, used_cookie_auth: bool) -> None:
    """Require double-submit CSRF validation on state-changing cookie requests."""
    if not used_cookie_auth or request is None:
        return
    if request.method.upper() in _SAFE_HTTP_METHODS:
        return
    cookie_csrf = request.cookies.get(CSRF_COOKIE_NAME) or ""
    header_csrf = request.headers.get(CSRF_HEADER_NAME) or ""
    if not cookie_csrf or not header_csrf or not secrets.compare_digest(cookie_csrf, header_csrf):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="CSRF validation failed",
        )


def get_current_user(
    db: DbSession,
    credentials: BearerCredentials,
    request: Request = None,  # type: ignore[assignment]
) -> User:
    raw_token, used_cookie = extract_request_token(request, credentials)
    enforce_cookie_csrf(request, used_cookie_auth=used_cookie)
    payload = decode_access_token_payload(raw_token)
    jti = payload.get("jti")
    if not isinstance(jti, str) or not jti:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired access token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    token_version = payload.get("tv")
    if token_version is None or isinstance(token_version, bool):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired access token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    try:
        parsed_tv = int(token_version)
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired access token",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    try:
        revoked = rate_limit.is_token_jti_revoked(jti)
    except rate_limit.RevocationStoreUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication service is temporarily unavailable",
            headers={"Retry-After": "1"},
        ) from exc
    if revoked:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired access token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    user_id = uuid.UUID(payload["sub"])
    user = db.get(User, user_id)
    if user is None or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
            headers={"WWW-Authenticate": "Bearer"},
        )
    user_token_version = getattr(user, "token_version", None)
    if user_token_version is None:
        user_token_version = 1
    if parsed_tv != int(user_token_version):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired access token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


def require_workspace_member(
    db: DbSession,
    workspace_id: uuid.UUID,
    user: CurrentUser,
    *,
    required_roles: Collection[str] | None = None,
) -> WorkspaceMember:
    membership = db.scalar(
        select(WorkspaceMember).where(
            WorkspaceMember.workspace_id == workspace_id, WorkspaceMember.user_id == user.id
        )
    )
    if membership is None:
        # Deliberately return 404 so another tenant cannot discover a workspace exists.
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found")
    if required_roles is not None and (membership.role or "").lower() not in required_roles:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Insufficient workspace permissions",
        )
    return membership
