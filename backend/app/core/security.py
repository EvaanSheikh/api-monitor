import hashlib
import logging
import re
import threading
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import jwt
from fastapi import HTTPException, status
from pwdlib import PasswordHash

from app.core.config import get_settings

logger = logging.getLogger(__name__)

password_hash = PasswordHash.recommended()
ALGORITHM = "HS256"
ACCESS_TOKEN_MINUTES = 30
MIN_PRODUCTION_SECRET_BYTES = 32
MIN_PRODUCTION_DISTINCT_CHARS = 12

# Digests of known example/placeholder JWT secrets (checked without literal secret comparisons).
_WEAK_SECRET_DIGESTS = frozenset({
    hashlib.sha256(b"development-only-change-me").hexdigest(),
    hashlib.sha256(b"replace-with-a-long-random-secret").hexdigest(),
    hashlib.sha256(b"changeme").hexdigest(),
    hashlib.sha256(b"secret").hexdigest(),
    hashlib.sha256(b"dev-secret").hexdigest(),
})

# Precomputed dummy hash balances timing on unknown-email logins against real Argon2 checks.
_DUMMY_PASSWORD_HASH = password_hash.hash("pulsewatch-dummy-timing-balance-key")

_hash_semaphore_lock = threading.Lock()
_hash_semaphore_capacity: int | None = None
_hash_semaphore: threading.BoundedSemaphore | None = None


def _get_hash_semaphore() -> threading.BoundedSemaphore:
    global _hash_semaphore_capacity, _hash_semaphore
    limit = max(1, get_settings().auth_max_concurrent_hashes)
    with _hash_semaphore_lock:
        if _hash_semaphore is None or _hash_semaphore_capacity != limit:
            _hash_semaphore_capacity = limit
            _hash_semaphore = threading.BoundedSemaphore(limit)
        return _hash_semaphore


@contextmanager
def bounded_password_work():
    """Limit concurrent Argon2 CPU/memory operations across request threads."""
    sem = _get_hash_semaphore()
    if not sem.acquire(timeout=2.0):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication service busy. Please retry shortly.",
            headers={"Retry-After": "2"},
        )
    try:
        yield
    finally:
        sem.release()


def validate_jwt_secret_strength(secret: str, app_env: str) -> None:
    """Reject empty, placeholder, or low-entropy JWT signing secrets outside dev/test."""
    if app_env.lower() in {"development", "dev", "test", "testing"}:
        return
    if not secret or len(secret.encode("utf-8")) < MIN_PRODUCTION_SECRET_BYTES:
        raise RuntimeError(
            "CRITICAL: JWT_SECRET must be at least 32 bytes outside development/test mode."
        )
    digest = hashlib.sha256(secret.strip().lower().encode("utf-8")).hexdigest()
    if digest in _WEAK_SECRET_DIGESTS:
        raise RuntimeError(
            "CRITICAL: JWT_SECRET must not use an example or default placeholder."
        )
    if len(set(secret)) < MIN_PRODUCTION_DISTINCT_CHARS:
        raise RuntimeError(
            "CRITICAL: JWT_SECRET lacks sufficient character diversity for production use."
        )


def hash_password(password: str) -> str:
    with bounded_password_work():
        return password_hash.hash(password)


def verify_password(password: str, hashed_password: str) -> bool:
    with bounded_password_work():
        return password_hash.verify(password, hashed_password)


def verify_dummy_password(password: str) -> None:
    """Consume equivalent Argon2 work when an account is missing."""
    try:
        with bounded_password_work():
            password_hash.verify(password, _DUMMY_PASSWORD_HASH)
    except HTTPException:
        raise
    except Exception:  # noqa: BLE001
        logger.debug("Dummy Argon2 verification failed safely")


def create_access_token(user_id: UUID, *, token_version: int = 1) -> str:
    now = datetime.now(UTC)
    expires_at = now + timedelta(minutes=ACCESS_TOKEN_MINUTES)
    payload: dict[str, Any] = {
        "sub": str(user_id),
        "iat": now,
        "exp": expires_at,
        "jti": uuid.uuid4().hex,
        "tv": token_version,
    }
    return jwt.encode(payload, get_settings().jwt_secret, ALGORITHM)


def decode_access_token_payload(token: str) -> dict[str, Any]:
    try:
        payload = jwt.decode(token, get_settings().jwt_secret, algorithms=[ALGORITHM])
        UUID(payload["sub"])
    except (jwt.InvalidTokenError, KeyError, ValueError, TypeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired access token",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc
    return payload


def decode_access_token(token: str) -> UUID:
    payload = decode_access_token_payload(token)
    return UUID(payload["sub"])


def sanitize_diagnostic_message(msg_or_exc: object) -> str:
    """Sanitize error messages and diagnostics to scrub passwords, tokens, auth headers, and URLs with credentials."""
    if isinstance(msg_or_exc, Exception):
        cls_name = msg_or_exc.__class__.__name__
        raw = str(msg_or_exc)
        text = f"{cls_name}: {raw}"
    else:
        text = str(msg_or_exc)

    # 1. Redact URLs containing user/password (e.g. redis://:pass@host, postgresql://user:pass@host)
    text = re.sub(r"://([^:@\s]+):([^@\s]+)@", r"://\1:[REDACTED]@", text)
    text = re.sub(r"://:([^@\s]+)@", r"://:[REDACTED]@", text)

    # 2. Redact key-value pairs (e.g. password=..., token=..., auth=..., secret=...)
    text = re.sub(
        r"\b(password|passwd|token|secret|auth_token|api_key|access_key)[=:\s]+[^\s,;&]+",
        r"\1=[REDACTED]",
        text,
        flags=re.IGNORECASE,
    )

    # 3. Explicitly redact configured credentials if loaded in settings
    try:
        settings = get_settings()
        if settings.smtp_password and settings.smtp_password in text:
            text = text.replace(settings.smtp_password, "[REDACTED]")
        if settings.jwt_secret and settings.jwt_secret in text:
            text = text.replace(settings.jwt_secret, "[REDACTED]")
    except (RuntimeError, ValueError, OSError) as exc:
        logger.debug("Settings diagnostics redaction skipped (%s)", type(exc).__name__)

    return text.strip()[:255]
