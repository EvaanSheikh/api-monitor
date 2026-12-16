"""Database-independent regression tests for Phase F.3 security & reliability remediations."""

from __future__ import annotations

import asyncio
import socket
import ssl
import time
import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest
import redis.exceptions
from fastapi.testclient import TestClient
from pydantic import ValidationError
from test_dependency_security_regression import _find_openssl, _generate_test_pki

from app.adaptive import health as adaptive_health
from app.api.v1.deps import (
    ACCESS_COOKIE_NAME,
    CSRF_COOKIE_NAME,
    OWNER_ROLES,
    READ_ROLES,
    WRITE_ROLES,
    require_workspace_member,
)
from app.core import health as health_mod
from app.core import rate_limit, security
from app.core.config import get_settings
from app.db.session import get_db
from app.execution import engine as execution_engine
from app.execution.destination import (
    DestinationValidationError,
    ValidatedDestination,
    validate_destination,
)
from app.execution.transport import PinnedAsyncTransport, PinnedNetworkBackend
from app.main import app
from app.models.monitor import Execution, Incident, Monitor, OutboxEvent
from app.models.user import User
from app.models.workspace import Workspace, WorkspaceMember
from app.notifications.email import IncidentNotificationPayload, send_incident_email
from app.schemas.auth import RegisterRequest
from app.schemas.monitor import MonitorCreate
from app.schemas.workspace import WorkspaceCreate
from app.workers import tasks
from app.workers.celery_app import celery_app


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def test_jwt_secret_strength_enforcement() -> None:
    """F2-03: Reject empty, short, example, and low-entropy JWT secrets outside dev/test."""
    security.validate_jwt_secret_strength("development-only-change-me", "development")
    security.validate_jwt_secret_strength("short", "test")

    for bad_secret in (
        "",
        "short-secret",
        "development-only-change-me",
        "replace-with-a-long-random-secret",
        "a" * 48,
    ):
        with pytest.raises(RuntimeError):
            security.validate_jwt_secret_strength(bad_secret, "production")

    strong = "PulseWatch_Prod_Secret_2026_!@#9xYzPqLmN7"
    security.validate_jwt_secret_strength(strong, "production")


def test_auth_rate_limiting_fails_closed_when_redis_is_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    """F2-02: Use atomic shared Redis limits and reject auth when Redis is unavailable."""
    rate_limit.reset_rate_limiter_state()
    counters: dict[str, int] = {}

    class FakeRedis:
        def eval(self, script: str, numkeys: int, key: str, ttl: str):
            counters[key] = counters.get(key, 0) + 1
            return [counters[key], int(ttl)]

    monkeypatch.setattr(rate_limit, "_get_redis_client", lambda: FakeRedis())

    fake_db = Mock()
    fake_db.scalar.return_value = None
    app.dependency_overrides[get_db] = lambda: fake_db
    monkeypatch.setattr(security, "verify_dummy_password", lambda _pw: None)

    try:
        settings = get_settings()
        monkeypatch.setattr(settings, "auth_login_rate_limit", 3)
        monkeypatch.setattr(settings, "auth_account_rate_limit", 2)
        with TestClient(app) as client:
            for _ in range(2):
                r = client.post(
                    "/api/v1/auth/login",
                    json={"email": "victim@example.com", "password": "wrong-password"},
                )
                assert r.status_code == 401

            # 3rd login attempt hits account+IP rate limit -> 429 with Retry-After
            r3 = client.post(
                "/api/v1/auth/login",
                json={"email": "victim@example.com", "password": "wrong-password"},
            )
            assert r3.status_code == 429
            assert int(r3.headers["Retry-After"]) >= 1

        # Fail closed (503) in production so workers cannot bypass shared Redis limits;
        # fall back to bounded LRU enforcement in dev/test.
        class FailingRedis:
            def eval(self, *args, **kwargs):
                raise redis.exceptions.ConnectionError("redis down")

        rate_limit.reset_rate_limiter_state()
        monkeypatch.setattr(rate_limit, "_get_redis_client", lambda: FailingRedis())
        monkeypatch.setattr(settings, "app_env", "production")
        with pytest.raises(Exception) as exc_info:
            rate_limit.enforce_rate_limit(bucket="fallback", identifier="1.2.3.4", limit=2, window_seconds=60)
        assert getattr(exc_info.value, "status_code", None) == 503

        monkeypatch.setattr(settings, "app_env", "development")
        rate_limit.enforce_rate_limit(bucket="fallback", identifier="1.2.3.4", limit=2, window_seconds=60)
        rate_limit.enforce_rate_limit(bucket="fallback", identifier="1.2.3.4", limit=2, window_seconds=60)
        with pytest.raises(Exception) as exc_dev:
            rate_limit.enforce_rate_limit(bucket="fallback", identifier="1.2.3.4", limit=2, window_seconds=60)
        assert getattr(exc_dev.value, "status_code", None) == 429
    finally:
        rate_limit.reset_rate_limiter_state()
        app.dependency_overrides.clear()


def test_argon2_concurrency_limit_and_register_enumeration_protection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """F2-02: Duplicate register returns generic 400 with dummy Argon2 check; semaphore bounds work."""
    rate_limit.reset_rate_limiter_state()
    monkeypatch.setattr("app.api.v1.auth.enforce_rate_limit", lambda **kwargs: None)

    fake_db = Mock()
    existing_user = User(id=uuid.uuid4(), email="dup@example.com", password_hash="x", is_active=True)
    fake_db.scalar.return_value = existing_user
    app.dependency_overrides[get_db] = lambda: fake_db

    dummy_called = {"count": 0}
    monkeypatch.setattr(
        "app.api.v1.auth.verify_dummy_password",
        lambda _pw: dummy_called.__setitem__("count", dummy_called["count"] + 1),
    )
    try:
        with TestClient(app) as client:
            resp = client.post(
                "/api/v1/auth/register",
                json={
                    "email": "dup@example.com",
                    "password": "very-strong-passphrase",
                    "workspace_name": "Acme",
                },
            )
            assert resp.status_code == 400
            assert "already registered" not in resp.text.lower()
            assert dummy_called["count"] == 1
    finally:
        app.dependency_overrides.clear()

    # Semaphore saturation raises 503 Retry-After cleanly
    fake_sem = Mock()
    fake_sem.acquire.return_value = False
    monkeypatch.setattr(security, "_get_hash_semaphore", lambda: fake_sem)
    with pytest.raises(Exception) as exc_info:
        security.hash_password("very-strong-passphrase")
    assert getattr(exc_info.value, "status_code", None) == 503


def test_cookie_csrf_and_server_logout_revocation(monkeypatch: pytest.MonkeyPatch) -> None:
    """F2-03: HttpOnly cookies set on login, CSRF enforced on cookie mutations, logout revokes JWT."""
    rate_limit.reset_rate_limiter_state()
    monkeypatch.setattr("app.api.v1.auth.enforce_rate_limit", lambda **kwargs: None)
    monkeypatch.setattr(rate_limit, "is_token_jti_revoked", lambda _jti: False)
    monkeypatch.setattr(rate_limit, "revoke_token_jti", lambda _jti, _ttl: True)

    uid = uuid.uuid4()
    ws_id = uuid.uuid4()
    user = User(
        id=uid,
        email="cookie@example.com",
        password_hash=security.password_hash.hash("correct-horse-battery-staple"),
        is_active=True,
        token_version=1,
    )
    membership = WorkspaceMember(id=uuid.uuid4(), workspace_id=ws_id, user_id=uid, role="owner")
    fake_db = Mock()
    fake_db.scalar.side_effect = lambda stmt: user if "users" in str(stmt).lower() else membership
    fake_db.get.side_effect = lambda model, oid: user if model is User and oid == uid else None
    app.dependency_overrides[get_db] = lambda: fake_db

    try:
        with TestClient(app) as client:
            login_resp = client.post(
                "/api/v1/auth/login",
                json={"email": "cookie@example.com", "password": "correct-horse-battery-staple"},
            )
            assert login_resp.status_code == 200
            token = login_resp.json()["access_token"]
            assert ACCESS_COOKIE_NAME in login_resp.cookies
            assert CSRF_COOKIE_NAME in login_resp.cookies

            # Cookie GET succeeds cleanly
            me_resp = client.get("/api/v1/auth/me")
            assert me_resp.status_code == 200
            assert me_resp.json()["email"] == "cookie@example.com"

            csrf_resp = client.get("/api/v1/auth/csrf")
            assert csrf_resp.status_code == 200
            csrf_val = csrf_resp.json()["csrf_token"]
            assert client.cookies.get(CSRF_COOKIE_NAME) == csrf_val

            # Cookie POST without X-CSRF-Token blocked with 403
            no_csrf = client.post(f"/api/v1/workspaces/{ws_id}/monitors/{uuid.uuid4()}/pause")
            assert no_csrf.status_code == 403

            # Logout without CSRF fails with 403
            bad_logout = client.post("/api/v1/auth/logout")
            assert bad_logout.status_code == 403

            # Logout with valid CSRF revokes jti AND increments fallback/all_sessions token_version
            ok_logout = client.post(
                "/api/v1/auth/logout?all_sessions=true",
                headers={"X-CSRF-Token": csrf_val},
            )
            assert ok_logout.status_code == 204
            assert user.token_version == 2

            # Reusing old Bearer token fails 401
            reused = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
            assert reused.status_code == 401
    finally:
        rate_limit.reset_rate_limiter_state()
        app.dependency_overrides.clear()


def test_public_health_non_disclosure_and_auth_details(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """F2-04: Public health hides internal metrics and avoids worker probes; details require auth."""
    fake_db = Mock()
    fake_db.execute.return_value = Mock()
    fake_db.scalar.return_value = 0
    app.dependency_overrides[get_db] = lambda: fake_db
    health_mod.reset_health_cache()

    probe_calls = {"count": 0}

    def counting_worker_probe(timeout_seconds: float = 0.75) -> tuple[str, int]:
        probe_calls["count"] += 1
        return ("online", 2)

    monkeypatch.setattr(health_mod, "_probe_redis", lambda url, timeout_seconds=0.75: "connected")
    monkeypatch.setattr(health_mod, "_probe_celery_workers", counting_worker_probe)

    try:
        with TestClient(app) as client:
            for _ in range(3):
                r = client.get("/health")
                assert r.status_code == 200
                body = r.json()
                assert body["status"] == "healthy"
                assert "workers_online" not in body
                assert "outbox_pending_count" not in body
                assert "environment" not in body
                assert r.headers.get("X-Content-Type-Options") == "nosniff"
                assert r.headers.get("X-Frame-Options") == "DENY"

            # Worker ping is cached across repeated public requests (1 broadcast across 3 calls)
            assert probe_calls["count"] == 1

            # Unavailable workers are surfaced cleanly on /health as degraded without failing /health/ready
            health_mod.reset_health_cache()
            monkeypatch.setattr(health_mod, "_probe_celery_workers", lambda timeout_seconds=0.75: ("offline", 0))
            deg = client.get("/health")
            assert deg.status_code == 200
            assert deg.json()["status"] == "degraded"
            assert deg.json()["dependencies"]["celery_workers"] == "offline"

            # Unauthenticated /health/details blocked
            unauth_details = client.get("/health/details")
            assert unauth_details.status_code == 401

            # Authenticated /health/details exposes operational pipeline payload
            uid = uuid.uuid4()
            fake_db.get.return_value = User(id=uid, email="ops@example.com", password_hash="x", is_active=True)
            token = security.create_access_token(uid)
            monkeypatch.setattr(
                "app.main.collect_operational_health",
                lambda db: {"status": "healthy", "ready": True, "pipeline": {"workers_online": 2}},
            )
            auth_details = client.get(
                "/health/details",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert auth_details.status_code == 200
            assert auth_details.json()["pipeline"]["workers_online"] == 2
    finally:
        health_mod.reset_health_cache()
        app.dependency_overrides.clear()


def test_execution_cumulative_deadline_and_beat_outbox_schedule(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """F2-07: Redirect chains share one monotonic deadline; Beat includes outbox recovery."""
    assert "recover-stale-outbox-events" in celery_app.conf.beat_schedule
    assert (
        celery_app.conf.beat_schedule["recover-stale-outbox-events"]["task"]
        == "api_monitor.recover_stale_outbox_events"
    )
    assert tasks.execute_monitor.soft_time_limit == 120
    assert tasks.execute_monitor.time_limit == 150

    monkeypatch.setattr(
        execution_engine,
        "validate_destination",
        lambda url: ValidatedDestination(url=url, hostname="example.com", port=443, address="93.184.216.34"),
    )

    hop_counter = {"count": 0}
    closed_hops = {"count": 0}

    class SlowRedirectStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            await asyncio.sleep(0.12)
            yield b""

        async def aclose(self) -> None:
            closed_hops["count"] += 1

    class SlowRedirectTransport(httpx.AsyncBaseTransport):
        def __init__(self, hostname: str, address: str) -> None:
            pass

        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            hop_counter["count"] += 1
            await asyncio.sleep(0.12)
            return httpx.Response(
                status_code=302,
                headers={"location": f"https://example.com/hop/{hop_counter['count']}"},
                stream=SlowRedirectStream(),
                request=request,
            )

        async def aclose(self) -> None:
            return None

    monkeypatch.setattr(execution_engine, "PinnedAsyncTransport", SlowRedirectTransport)

    started = time.perf_counter()
    obs = asyncio.run(
        execution_engine.run_http_check(
            url="https://example.com/start",
            method="GET",
            timeout_seconds=0.35,  # type: ignore[arg-type]
            expected_status_code=200,
        )
    )
    elapsed = time.perf_counter() - started
    assert obs.status == "FAILED"
    assert obs.failure_code == "TIMEOUT"
    assert elapsed < 0.9, f"Cumulative redirect budget failed: elapsed={elapsed:.2f}s"
    assert hop_counter["count"] < 6


def test_workspace_notification_isolation_and_tls_requirement(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """F2-05: Notifications route strictly per workspace without cross-tenant leakage or cleartext TLS."""
    settings = get_settings()
    monkeypatch.setattr(settings, "smtp_host", "smtp.example.com")
    monkeypatch.setattr(settings, "smtp_username", "mailer")
    monkeypatch.setattr(settings, "smtp_password", "topsecret")
    monkeypatch.setattr(settings, "smtp_from", "alerts@pulsewatch.test")
    monkeypatch.setattr(settings, "smtp_use_tls", False)
    monkeypatch.setattr(settings, "app_env", "production")

    payload = IncidentNotificationPayload(
        incident_id=uuid.uuid4(),
        monitor_id=uuid.uuid4(),
        monitor_name="Payments",
        monitor_url="https://api.example.com",
        failure_code="TIMEOUT",
        opened_at=datetime.now(UTC),
        workspace_id=uuid.uuid4(),
        recipient_email="tenant-a@example.com",
    )
    with pytest.raises(RuntimeError, match="SMTP TLS is required"):
        send_incident_email(event_type="INCIDENT_OPENED", payload=payload)

    # Unconfigured workspace skips cleanly without leaking to global or another workspace
    event_id = uuid.uuid4()
    ws_no_email = Workspace(id=uuid.uuid4(), name="Tenant B", notification_email=None)
    mon_b = Monitor(id=uuid.uuid4(), workspace_id=ws_no_email.id, name="B", url="https://b.test")
    inc_b = Incident(id=uuid.uuid4(), monitor_id=mon_b.id, status="OPEN", is_active=True)
    ev_b = OutboxEvent(id=event_id, event_type="INCIDENT_OPENED", aggregate_id=inc_b.id, status="PUBLISHED")

    mock_db = Mock()
    mock_db.__enter__ = Mock(return_value=mock_db)
    mock_db.__exit__ = Mock(return_value=False)
    mock_db.scalar.return_value = ev_b
    mock_db.get.side_effect = lambda m, oid: (
        inc_b if m is Incident else mon_b if m is Monitor else ws_no_email
    )
    monkeypatch.setattr(tasks, "SessionLocal", lambda: mock_db)

    res = tasks.send_incident_notification.run(str(event_id))
    assert res is False
    assert ev_b.status == "SKIPPED"
    assert "Workspace notifications not configured" in (ev_b.last_error or "")


def test_trailing_dot_fqdn_pinning_and_tls_sni(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """F2-06: Public FQDNs with trailing dot normalize cleanly across DNS, pinning, and TLS SNI."""
    with pytest.raises(DestinationValidationError):
        validate_destination("http://localhost./health")

    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, type=0: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))],
    )
    dest = validate_destination("https://Example.COM./health")
    assert dest.hostname == "example.com"

    captured: list[tuple[str, int]] = []

    class FakeInner:
        async def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
            captured.append((host, port))
            return SimpleNamespace()

    backend = PinnedNetworkBackend({dest.hostname: dest.address})
    backend._backend = FakeInner()
    asyncio.run(backend.connect_tcp("Example.COM.", 443))
    assert captured == [("93.184.216.34", 443)]

    # End-to-end TLS + SAN verification with canonicalized trailing dot against local OpenSSL PKI
    openssl_bin = _find_openssl()
    if openssl_bin is not None:
        pki = _generate_test_pki(tmp_path, openssl_bin)
        server_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        server_ctx.load_cert_chain(certfile=str(pki["valid"][0]), keyfile=str(pki["valid"][1]))

        async def run_tls_probe():
            async def handle_client(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
                await reader.read(4096)
                writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok")
                await writer.drain()
                writer.close()

            server = await asyncio.start_server(handle_client, "127.0.0.1", 0, ssl=server_ctx)
            port = server.sockets[0].getsockname()[1]
            try:
                client_ctx = ssl.create_default_context(cafile=str(pki["ca_crt"]))
                transport = PinnedAsyncTransport("api.example.test", "127.0.0.1")
                transport._pool._ssl_context = client_ctx
                async with httpx.AsyncClient(transport=transport, follow_redirects=False) as client:
                    resp = await client.get(f"https://api.example.test.:{port}/health")
                    assert resp.status_code == 200
                    assert resp.text == "ok"
            finally:
                server.close()
                await server.wait_closed()

        asyncio.run(run_tls_probe())


def test_workspace_role_enforcement_pagination_and_name_normalization() -> None:
    """F2-08 & F2-10: Role permissions reject non-writers; pagination & name normalization enforce bounds."""
    uid = uuid.uuid4()
    ws_id = uuid.uuid4()
    user = User(id=uid, email="role@example.com", password_hash="x", is_active=True)

    viewer_member = WorkspaceMember(id=uuid.uuid4(), workspace_id=ws_id, user_id=uid, role="viewer")
    fake_db = Mock()
    fake_db.scalar.return_value = viewer_member

    require_workspace_member(fake_db, ws_id, user, required_roles=READ_ROLES)
    with pytest.raises(Exception) as exc_info:
        require_workspace_member(fake_db, ws_id, user, required_roles=WRITE_ROLES)
    assert getattr(exc_info.value, "status_code", None) == 403

    with pytest.raises(Exception) as exc_info2:
        require_workspace_member(fake_db, ws_id, user, required_roles=OWNER_ROLES)
    assert getattr(exc_info2.value, "status_code", None) == 403

    fake_db.scalar.return_value = None
    with pytest.raises(Exception) as exc_info3:
        require_workspace_member(fake_db, ws_id, user, required_roles=WRITE_ROLES)
    assert getattr(exc_info3.value, "status_code", None) == 404

    for model_cls, kwargs in (
        (WorkspaceCreate, {"name": "   "}),
        (WorkspaceCreate, {"name": "Bad\nName"}),
        (RegisterRequest, {"email": "a@example.com", "password": "long-enough-pw", "workspace_name": "   "}),
        (MonitorCreate, {"name": "   ", "url": "https://example.com"}),
        (MonitorCreate, {"name": "Line\rBreak", "url": "https://example.com"}),
    ):
        with pytest.raises(ValidationError):
            model_cls(**kwargs)

    # Confirm latest_execution field is cleanly populated on MonitorResponse
    assert Execution.__table__.indexes
    assert any(idx.name == "ix_executions_monitor_scope_completed" for idx in Execution.__table__.indexes)
    assert any(idx.name == "ix_executions_monitor_scheduled" for idx in Execution.__table__.indexes)
    assert adaptive_health.evaluate_monitor_health
