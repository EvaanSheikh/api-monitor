from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.api.v1.deps import CurrentUser, DbSession
from app.api.v1.router import api_router
from app.core.config import get_settings
from app.core.health import collect_operational_health, collect_public_health
from app.core.security import validate_jwt_secret_strength

settings = get_settings()


@asynccontextmanager
async def lifespan(app: FastAPI):
    validate_jwt_secret_strength(settings.jwt_secret, settings.app_env)
    environment = settings.app_env.lower()
    if settings.cookie_samesite.lower() not in {"lax", "strict", "none"}:
        raise RuntimeError("COOKIE_SAMESITE must be Lax, Strict, or None.")
    if environment not in {"development", "dev", "test", "testing"}:
        configured_hosts = [host.strip() for host in settings.allowed_hosts.split(",") if host.strip()]
        configured_origins = [origin.strip() for origin in settings.cors_origins.split(",") if origin.strip()]
        if not configured_hosts or "*" in configured_hosts:
            raise RuntimeError("ALLOWED_HOSTS must list trusted hostnames outside development/test.")
        if not configured_origins or "*" in configured_origins:
            raise RuntimeError("CORS_ORIGINS must list exact frontend origins outside development/test.")
        if settings.trust_proxy_headers and not settings.trusted_proxy_ips.strip():
            raise RuntimeError("TRUSTED_PROXY_IPS is required when TRUST_PROXY_HEADERS is enabled.")
    yield


app = FastAPI(title=settings.app_name, version="0.1.0", lifespan=lifespan)

allowed_hosts = [host.strip() for host in settings.allowed_hosts.split(",") if host.strip()]
if allowed_hosts and allowed_hosts != ["*"]:
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=allowed_hosts)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[origin.strip() for origin in settings.cors_origins.split(",") if origin.strip()],
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-CSRF-Token"],
)


@app.middleware("http")
async def add_security_headers(request: Request, call_next) -> Response:
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    if request.url.path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "no-store")
    return response


app.include_router(api_router, prefix="/api/v1")


@app.get("/health/live", tags=["health"])
def health_live() -> dict[str, str]:
    return {"status": "alive"}


@app.get("/health/ready", tags=["health"])
def health_ready(
    response: Response,
    db: DbSession,
) -> dict[str, object]:
    payload = collect_public_health(db)
    if not payload["ready"]:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return payload


@app.get("/health", tags=["health"])
def health(
    response: Response,
    db: DbSession,
) -> dict[str, object]:
    payload = collect_public_health(db)
    if payload["status"] == "unhealthy":
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return payload


@app.get("/health/details", tags=["health"])
def health_details(
    response: Response,
    db: DbSession,
    _user: CurrentUser,
) -> dict[str, object]:
    payload = collect_operational_health(db)
    if payload["status"] == "unhealthy":
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return payload
