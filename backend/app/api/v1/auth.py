import secrets
import time
import uuid

from fastapi import APIRouter, HTTPException, Query, Request, Response, status
from sqlalchemy import select

from app.api.v1.deps import (
    ACCESS_COOKIE_NAME,
    CSRF_COOKIE_NAME,
    BearerCredentials,
    CurrentUser,
    DbSession,
    enforce_cookie_csrf,
    extract_request_token,
)
from app.core.config import get_settings
from app.core.rate_limit import (
    build_ip_account_identifier,
    enforce_rate_limit,
    extract_client_ip,
    revoke_token_jti,
)
from app.core.security import (
    ACCESS_TOKEN_MINUTES,
    create_access_token,
    decode_access_token_payload,
    hash_password,
    verify_dummy_password,
    verify_password,
)
from app.models.user import User
from app.models.workspace import Workspace, WorkspaceMember
from app.schemas.auth import (
    CsrfTokenResponse,
    LoginRequest,
    RegisterRequest,
    TokenResponse,
    UserResponse,
)

router = APIRouter(prefix="/auth", tags=["auth"])


def _set_auth_cookies(response: Response, *, access_token: str) -> None:
    settings = get_settings()
    is_secure = settings.app_env.lower() not in {"development", "dev", "test", "testing"}
    max_age = ACCESS_TOKEN_MINUTES * 60
    samesite = settings.cookie_samesite.lower()
    response.set_cookie(
        key=ACCESS_COOKIE_NAME,
        value=access_token,
        httponly=True,
        secure=is_secure,
        samesite=samesite,
        max_age=max_age,
        path="/",
    )
    response.set_cookie(
        key=CSRF_COOKIE_NAME,
        value=secrets.token_urlsafe(32),
        httponly=False,
        secure=is_secure,
        samesite=samesite,
        max_age=max_age,
        path="/",
    )


def _set_csrf_cookie(response: Response, token: str) -> None:
    settings = get_settings()
    is_secure = settings.app_env.lower() not in {"development", "dev", "test", "testing"}
    response.set_cookie(
        key=CSRF_COOKIE_NAME,
        value=token,
        httponly=False,
        secure=is_secure,
        samesite=settings.cookie_samesite.lower(),
        max_age=ACCESS_TOKEN_MINUTES * 60,
        path="/",
    )


def _clear_auth_cookies(response: Response) -> None:
    response.delete_cookie(key=ACCESS_COOKIE_NAME, path="/")
    response.delete_cookie(key=CSRF_COOKIE_NAME, path="/")


@router.post("/register", response_model=TokenResponse, status_code=status.HTTP_201_CREATED)
def register(
    payload: RegisterRequest,
    request: Request,
    response: Response,
    db: DbSession,
) -> TokenResponse:
    settings = get_settings()
    client_ip = extract_client_ip(request)
    enforce_rate_limit(
        bucket="auth_register_ip",
        identifier=client_ip,
        limit=settings.auth_register_rate_limit,
        window_seconds=settings.auth_rate_window_seconds,
    )

    email = payload.email.strip().casefold()
    enforce_rate_limit(
        bucket="auth_register_account",
        identifier=build_ip_account_identifier(client_ip, email),
        limit=settings.auth_register_rate_limit,
        window_seconds=settings.auth_rate_window_seconds,
    )
    if db.scalar(select(User).where(User.email == email)) is not None:
        # Consume equivalent Argon2 work to close timing-based account enumeration.
        verify_dummy_password(payload.password)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Registration could not be completed with the provided details.",
        )

    user = User(email=email, password_hash=hash_password(payload.password))
    workspace = Workspace(name=payload.workspace_name)
    db.add_all([user, workspace])
    db.flush()
    db.add(WorkspaceMember(workspace_id=workspace.id, user_id=user.id, role="owner"))
    db.commit()

    token = create_access_token(user.id, token_version=getattr(user, "token_version", 1))
    _set_auth_cookies(response, access_token=token)
    return TokenResponse(access_token=token)


@router.post("/login", response_model=TokenResponse)
def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    db: DbSession,
) -> TokenResponse:
    settings = get_settings()
    client_ip = extract_client_ip(request)
    email = payload.email.strip().casefold()

    enforce_rate_limit(
        bucket="auth_login_ip",
        identifier=client_ip,
        limit=settings.auth_login_rate_limit,
        window_seconds=settings.auth_rate_window_seconds,
    )
    enforce_rate_limit(
        bucket="auth_login_acct",
        identifier=build_ip_account_identifier(client_ip, email),
        limit=settings.auth_account_rate_limit,
        window_seconds=settings.auth_rate_window_seconds,
    )

    user = db.scalar(select(User).where(User.email == email))
    if user is None or not user.is_active:
        verify_dummy_password(payload.password)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )
    if not verify_password(payload.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )

    token = create_access_token(user.id, token_version=getattr(user, "token_version", 1))
    _set_auth_cookies(response, access_token=token)
    return TokenResponse(access_token=token)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(
    request: Request,
    response: Response,
    db: DbSession,
    credentials: BearerCredentials,
    all_sessions: bool = Query(default=False),
) -> None:
    try:
        raw_token, used_cookie = extract_request_token(request, credentials)
    except HTTPException:
        _clear_auth_cookies(response)
        return

    enforce_cookie_csrf(request, used_cookie_auth=used_cookie)
    try:
        payload = decode_access_token_payload(raw_token)
    except HTTPException:
        _clear_auth_cookies(response)
        return

    jti = payload.get("jti")
    exp = payload.get("exp")
    ttl = max(1, int(exp - time.time())) if isinstance(exp, (int, float)) else ACCESS_TOKEN_MINUTES * 60

    if all_sessions:
        user = db.get(User, uuid.UUID(payload["sub"]))
        if user is not None:
            current_tv = getattr(user, "token_version", None)
            user.token_version = (1 if current_tv is None else int(current_tv)) + 1
            db.commit()
        if isinstance(jti, str) and jti:
            revoke_token_jti(jti, ttl)
        _clear_auth_cookies(response)
        return

    if not isinstance(jti, str) or not jti:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired access token",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if not revoke_token_jti(jti, ttl):
        # Never claim logout success or delete cookies when server revocation fails.
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Session revocation is temporarily unavailable",
            headers={"Retry-After": "1"},
        )

    _clear_auth_cookies(response)


@router.get("/me", response_model=UserResponse)
def me(user: CurrentUser) -> UserResponse:
    return UserResponse(id=user.id, email=user.email)


@router.get("/csrf", response_model=CsrfTokenResponse)
def csrf_token(response: Response, _user: CurrentUser) -> CsrfTokenResponse:
    """Issue a synchronizer token readable by cross-origin same-site frontends."""
    token = secrets.token_urlsafe(32)
    _set_csrf_cookie(response, token)
    return CsrfTokenResponse(csrf_token=token)
