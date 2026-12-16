"""Distributed Redis-backed rate limiting and JWT revocation helpers."""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import logging
import threading
import time
from collections import OrderedDict
from enum import StrEnum

import redis
from fastapi import HTTPException, Request, status

from app.core.config import get_settings

logger = logging.getLogger(__name__)

# Atomic fixed-window counter with bounded, self-healing key lifetime in Redis.
_RATE_LIMIT_LUA = """
local current = redis.call('INCR', KEYS[1])
local ttl = redis.call('TTL', KEYS[1])
if current == 1 or ttl < 0 then
    redis.call('EXPIRE', KEYS[1], tonumber(ARGV[1]))
    ttl = tonumber(ARGV[1])
end
return {current, ttl}
"""

_MAX_FALLBACK_KEYS = 10_000
_fallback_lock = threading.Lock()
_fallback_windows: OrderedDict[str, tuple[int, float]] = OrderedDict()


class RevocationStatus(StrEnum):
    """Explicit three-state outcome when checking JWT revocation."""

    ABSENT = "absent"
    PRESENT = "present"
    UNAVAILABLE = "unavailable"


class RevocationStoreUnavailableError(RuntimeError):
    """Raised when the revocation store cannot verify whether a JWT was revoked."""

_redis_lock = threading.Lock()
_redis_url_cached: str | None = None
_redis_client_cached: redis.Redis | None = None


def _get_redis_client() -> redis.Redis:
    """Return a shared thread-safe Redis client configured with short timeouts."""
    global _redis_url_cached, _redis_client_cached
    redis_url = get_settings().redis_url
    with _redis_lock:
        if _redis_client_cached is None or _redis_url_cached != redis_url:
            if _redis_client_cached is not None:
                try:
                    _redis_client_cached.close()
                except Exception:  # noqa: BLE001
                    logger.debug("Ignoring close error while recycling Redis client")
            _redis_url_cached = redis_url
            _redis_client_cached = redis.Redis.from_url(
                redis_url,
                socket_connect_timeout=0.5,
                socket_timeout=0.5,
                decode_responses=True,
            )
        return _redis_client_cached


def reset_rate_limiter_state() -> None:
    """Clear in-process fallback state and cached Redis client (for tests)."""
    global _redis_url_cached, _redis_client_cached
    with _fallback_lock:
        _fallback_windows.clear()
    with _redis_lock:
        if _redis_client_cached is not None:
            try:
                _redis_client_cached.close()
            except Exception:  # noqa: BLE001
                logger.debug("Ignoring Redis close error during test reset")
        _redis_client_cached = None
        _redis_url_cached = None


def extract_client_ip(request: Request) -> str:
    """Determine client IP, honoring forwarding only from explicitly trusted proxies."""
    settings = get_settings()
    raw_host = request.client.host if request.client and request.client.host else ""
    try:
        peer = ipaddress.ip_address(raw_host)
    except ValueError:
        return "unknown"
    if settings.trust_proxy_headers and getattr(settings, "trusted_proxy_ips", ""):
        networks = []
        for value in settings.trusted_proxy_ips.split(","):
            try:
                networks.append(ipaddress.ip_network(value.strip(), strict=False))
            except ValueError:
                continue
        if any(peer in network for network in networks):
            forwarded_for = request.headers.get("x-forwarded-for", "")
            for candidate in reversed(forwarded_for.split(",")):
                try:
                    address = ipaddress.ip_address(candidate.strip())
                except ValueError:
                    continue
                if not any(address in network for network in networks):
                    return address.compressed
    return peer.compressed


def _keyed_digest(namespace: str, raw_value: str, *, length: int = 32) -> str:
    """Derive a deterministic HMAC-SHA256 key token without exposing raw PII in Redis."""
    secret = (get_settings().jwt_secret or "pulsewatch-rate-limit-key").encode("utf-8", errors="replace")
    payload = f"{namespace}\x00{raw_value}".encode("utf-8", errors="replace")
    return hmac.new(secret, payload, hashlib.sha256).hexdigest()[:length]


def build_ip_account_identifier(client_ip: str, email: str) -> str:
    """Construct an unambiguous composite identifier isolating per-IP + email limits."""
    normalized_ip = (client_ip or "unknown").strip() or "unknown"
    normalized_email = (email or "").strip().casefold()
    return f"{normalized_ip}\x00{normalized_email}"


def _rate_key(bucket: str, identifier: str) -> str:
    digest = _keyed_digest(f"rl:{bucket}", identifier.strip().casefold(), length=24)
    return f"pw:rl:{bucket}:{digest}"


def _revocation_key(jti: str) -> str:
    digest = _keyed_digest("jti", jti, length=32)
    return f"pw:jwt:revoked:{digest}"


def _check_fallback_limit(key: str, *, limit: int, window_seconds: int) -> tuple[bool, int]:
    now = time.monotonic()
    with _fallback_lock:
        if len(_fallback_windows) >= _MAX_FALLBACK_KEYS:
            expired = [k for k, (_, exp) in _fallback_windows.items() if exp <= now]
            for k in expired:
                _fallback_windows.pop(k, None)
            while len(_fallback_windows) >= _MAX_FALLBACK_KEYS:
                _fallback_windows.popitem(last=False)

        entry = _fallback_windows.get(key)
        if entry is None or entry[1] <= now:
            expires_at = now + window_seconds
            _fallback_windows[key] = (1, expires_at)
            _fallback_windows.move_to_end(key)
            return True, window_seconds

        count, expires_at = entry
        new_count = count + 1
        _fallback_windows[key] = (new_count, expires_at)
        _fallback_windows.move_to_end(key)
        ttl = max(1, int(expires_at - now))
        return new_count <= limit, ttl


def enforce_rate_limit(
    *,
    bucket: str,
    identifier: str,
    limit: int,
    window_seconds: int,
) -> None:
    """Enforce an atomic shared rate limit via Redis.

    Outside dev/test, Redis outages fail closed (503) so multiple workers cannot bypass
    shared limits. In dev/test, a bounded in-memory LRU fallback keeps local testing
    resilient while still enforcing per-bucket limits.
    """
    if limit <= 0:
        return
    window = max(1, int(window_seconds))
    key = _rate_key(bucket, identifier)
    settings = get_settings()
    try:
        client = _get_redis_client()
        raw = client.eval(_RATE_LIMIT_LUA, 1, key, str(window))
        count = int(raw[0])
        ttl = max(1, int(raw[1]) if raw[1] and int(raw[1]) > 0 else window)
        allowed = count <= limit
    except (redis.exceptions.RedisError, OSError, ValueError, TypeError) as exc:
        logger.warning(
            "Redis rate limiter unavailable for bucket=%s (%s)",
            bucket,
            type(exc).__name__,
        )
        is_dev_or_test = settings.app_env.lower() in {"development", "dev", "test", "testing"}
        if not is_dev_or_test:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Authentication is temporarily unavailable",
                headers={"Retry-After": "1"},
            ) from exc
        allowed, ttl = _check_fallback_limit(key, limit=limit, window_seconds=window)

    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many authentication attempts. Please retry shortly.",
            headers={"Retry-After": str(ttl)},
        )


def revoke_token_jti(jti: str, ttl_seconds: int) -> bool:
    """Record a revoked JWT identifier durably in Redis until token expiry.

    Returns True only when the revocation entry was persisted in the shared store.
    """
    if not jti or not isinstance(jti, str):
        return False
    ttl = max(1, int(ttl_seconds))
    key = _revocation_key(jti)
    try:
        client = _get_redis_client()
        client.set(key, "1", ex=ttl)
        return True
    except (redis.exceptions.RedisError, OSError, ValueError, TypeError) as exc:
        logger.warning("Redis JWT revocation unavailable (%s)", type(exc).__name__)
        return False


def check_token_jti_revocation(jti: str | None) -> RevocationStatus:
    """Inspect JWT revocation status with explicit three-state classification."""
    if not jti or not isinstance(jti, str):
        return RevocationStatus.UNAVAILABLE
    key = _revocation_key(jti)
    try:
        client = _get_redis_client()
        return RevocationStatus.PRESENT if bool(client.exists(key)) else RevocationStatus.ABSENT
    except (redis.exceptions.RedisError, OSError, ValueError, TypeError) as exc:
        logger.warning("Redis JWT revocation lookup failed (%s)", type(exc).__name__)
        return RevocationStatus.UNAVAILABLE


def is_token_jti_revoked(jti: str | None) -> bool:
    """Return True if revoked, False if absent, or fail closed on store outage."""
    revocation_status = check_token_jti_revocation(jti)
    if revocation_status is RevocationStatus.PRESENT:
        return True
    if revocation_status is RevocationStatus.ABSENT:
        return False
    raise RevocationStoreUnavailableError("Unable to verify token revocation status")
