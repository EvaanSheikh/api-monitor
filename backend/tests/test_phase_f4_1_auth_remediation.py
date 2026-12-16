"""Database-independent regression tests for Phase F4.1 remediations (F4-01 & F4-02)."""

from __future__ import annotations

import uuid
from concurrent.futures import ThreadPoolExecutor

import jwt
import pytest
import redis.exceptions
from fastapi.testclient import TestClient

from app.core import rate_limit, security
from app.core.config import get_settings
from app.db.session import get_db
from app.main import app
from app.models.user import User


def _make_fake_db_for_user(user: User | None):
    class FakeDb:
        def scalar(self, stmt):
            if user is not None and "users" in str(stmt).lower():
                return user
            return None

        def get(self, model, oid):
            if user is not None and model is User and oid == user.id:
                return user
            return None

        def add(self, _obj):
            pass

        def add_all(self, _objs):
            pass

        def flush(self):
            pass

        def commit(self):
            pass

    return FakeDb()


# ---------------------------------------------------------------------------
# F4-01: Per-IP + Per-(IP, Email) Rate-Limit Isolation & Security
# ---------------------------------------------------------------------------


def test_f4_01_ip_a_lockout_does_not_block_legitimate_login_from_ip_b(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Attacker exhausting IP A's (IP, email) limit cannot lock victim out from IP B."""
    settings = get_settings()
    monkeypatch.setattr(settings, "trust_proxy_headers", True)
    monkeypatch.setattr(settings, "trusted_proxy_ips", "0.0.0.0/0,::/0")
    monkeypatch.setattr(settings, "auth_account_rate_limit", 2)
    monkeypatch.setattr(settings, "auth_login_rate_limit", 20)

    # Make TestClient peer resolve cleanly to the test forwarded client IP
    monkeypatch.setattr(
        "app.api.v1.auth.extract_client_ip",
        lambda req: (
            req.headers.get("x-forwarded-for", "127.0.0.1").split(",")[-1].strip()
        ),
    )

    uid = uuid.uuid4()
    user = User(
        id=uid,
        email="victim@example.com",
        password_hash=security.password_hash.hash("Correct-Horse-Battery-99!"),
        is_active=True,
        token_version=1,
    )
    app.dependency_overrides[get_db] = lambda: _make_fake_db_for_user(user)
    try:
        with TestClient(app) as client:
            # 1. Attacker from IP A makes repeated invalid attempts -> hits 429 on 3rd
            for _ in range(2):
                r = client.post(
                    "/api/v1/auth/login",
                    json={"email": "victim@example.com", "password": "wrong-password"},
                    headers={"X-Forwarded-For": "198.51.100.10"},
                )
                assert r.status_code == 401

            r_blocked = client.post(
                "/api/v1/auth/login",
                json={"email": "victim@example.com", "password": "wrong-password"},
                headers={"X-Forwarded-For": "198.51.100.10"},
            )
            assert r_blocked.status_code == 429
            assert int(r_blocked.headers["Retry-After"]) >= 1

            # 2. Legitimate account owner from IP B still logs in cleanly
            r_victim = client.post(
                "/api/v1/auth/login",
                json={"email": "victim@example.com", "password": "Correct-Horse-Battery-99!"},
                headers={"X-Forwarded-For": "203.0.113.50"},
            )
            assert r_victim.status_code == 200
            assert "access_token" in r_victim.json()
    finally:
        app.dependency_overrides.clear()


def test_f4_01_ip_a_cannot_evade_limit_by_rotating_emails_and_no_pii_in_keys(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Changing emails from the same IP still triggers auth_login_ip, and Redis keys hide PII."""
    settings = get_settings()
    monkeypatch.setattr(settings, "auth_login_rate_limit", 3)
    monkeypatch.setattr(settings, "auth_account_rate_limit", 10)
    monkeypatch.setattr(security, "verify_dummy_password", lambda _pw: None)

    recorded_keys: list[str] = []

    class TrackingRedis:
        def eval(self, _script: str, _numkeys: int, key: str, ttl: str):
            recorded_keys.append(key)
            count = recorded_keys.count(key)
            return [count, int(ttl)]

    monkeypatch.setattr(rate_limit, "_get_redis_client", lambda: TrackingRedis())
    app.dependency_overrides[get_db] = lambda: _make_fake_db_for_user(None)
    try:
        with TestClient(app) as client:
            for idx in range(3):
                r = client.post(
                    "/api/v1/auth/login",
                    json={"email": f"rotated-{idx}@example.com", "password": "wrong"},
                )
                assert r.status_code == 401

            r4 = client.post(
                "/api/v1/auth/login",
                json={"email": "rotated-99@example.com", "password": "wrong"},
            )
            assert r4.status_code == 429
    finally:
        app.dependency_overrides.clear()

    assert recorded_keys
    assert all("rotated-" not in key for key in recorded_keys)
    assert all("example.com" not in key for key in recorded_keys)


def test_f4_01_email_normalization_consistent_across_cases_and_register_isolated(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Email normalization shares buckets across case differences; register isolates IP A vs IP B."""
    settings = get_settings()
    monkeypatch.setattr(settings, "auth_account_rate_limit", 2)
    monkeypatch.setattr(settings, "auth_login_rate_limit", 20)
    monkeypatch.setattr(settings, "auth_register_rate_limit", 2)
    monkeypatch.setattr(security, "verify_dummy_password", lambda _pw: None)

    # First check case-insensitive normalization on login
    monkeypatch.setattr("app.api.v1.auth.extract_client_ip", lambda req: req.headers.get("x-test-ip", "198.51.100.1"))
    app.dependency_overrides[get_db] = lambda: _make_fake_db_for_user(None)
    try:
        with TestClient(app) as client:
            assert (
                client.post(
                    "/api/v1/auth/login",
                    json={"email": "Alice@Example.COM", "password": "wrong"},
                    headers={"x-test-ip": "198.51.100.1"},
                ).status_code
                == 401
            )
            assert (
                client.post(
                    "/api/v1/auth/login",
                    json={"email": "alice@example.com", "password": "wrong"},
                    headers={"x-test-ip": "198.51.100.1"},
                ).status_code
                == 401
            )
            assert (
                client.post(
                    "/api/v1/auth/login",
                    json={"email": "ALICE@example.com", "password": "wrong"},
                    headers={"x-test-ip": "198.51.100.1"},
                ).status_code
                == 429
            )

            # Registration limit hit on IP A does not prevent IP B from attempting registration
            dup_user = User(id=uuid.uuid4(), email="newuser@example.com", password_hash="x", is_active=True)
            app.dependency_overrides[get_db] = lambda: _make_fake_db_for_user(dup_user)
            for _ in range(2):
                assert (
                    client.post(
                        "/api/v1/auth/register",
                        json={
                            "email": "NewUser@Example.COM",
                            "password": "very-long-secure-password-123",
                            "workspace_name": "Acme",
                        },
                        headers={"x-test-ip": "198.51.100.2"},
                    ).status_code
                    == 400
                )
            assert (
                client.post(
                    "/api/v1/auth/register",
                    json={
                        "email": "newuser@example.com",
                        "password": "very-long-secure-password-123",
                        "workspace_name": "Acme",
                    },
                    headers={"x-test-ip": "198.51.100.2"},
                ).status_code
                == 429
            )
            assert (
                client.post(
                    "/api/v1/auth/register",
                    json={
                        "email": "newuser@example.com",
                        "password": "very-long-secure-password-123",
                        "workspace_name": "Acme",
                    },
                    headers={"x-test-ip": "203.0.113.77"},
                ).status_code
                == 400
            )
    finally:
        app.dependency_overrides.clear()


def test_f4_01_concurrent_atomic_counters_and_window_expiry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Concurrent requests obey atomic counters and counters recover cleanly on window expiry."""
    settings = get_settings()
    monkeypatch.setattr(settings, "auth_account_rate_limit", 5)
    monkeypatch.setattr(settings, "auth_login_rate_limit", 20)
    monkeypatch.setattr(security, "verify_dummy_password", lambda _pw: None)

    app.dependency_overrides[get_db] = lambda: _make_fake_db_for_user(None)
    try:
        with TestClient(app) as client:
            def fire_login(_idx: int) -> int:
                resp = client.post(
                    "/api/v1/auth/login",
                    json={"email": "burst@example.com", "password": "wrong"},
                )
                return resp.status_code

            with ThreadPoolExecutor(max_workers=8) as pool:
                statuses = list(pool.map(fire_login, range(10)))

            assert statuses.count(401) == 5
            assert statuses.count(429) == 5

        # Simulate window expiry -> requests succeed again cleanly
        class ExpiringRedis:
            def __init__(self):
                self.clock = 1000.0
                self.data: dict[str, tuple[int, float]] = {}

            def eval(self, _script: str, _numkeys: int, key: str, ttl: str):
                entry = self.data.get(key)
                if entry is None or entry[1] <= self.clock:
                    self.data[key] = (1, self.clock + int(ttl))
                    return [1, int(ttl)]
                new_count = entry[0] + 1
                self.data[key] = (new_count, entry[1])
                return [new_count, max(1, int(entry[1] - self.clock))]

        exp_redis = ExpiringRedis()
        monkeypatch.setattr(rate_limit, "_get_redis_client", lambda: exp_redis)
        rate_limit.enforce_rate_limit(bucket="exp", identifier="u", limit=1, window_seconds=10)
        with pytest.raises(Exception) as exc:
            rate_limit.enforce_rate_limit(bucket="exp", identifier="u", limit=1, window_seconds=10)
        assert getattr(exc.value, "status_code", None) == 429

        exp_redis.clock += 11.0
        rate_limit.enforce_rate_limit(bucket="exp", identifier="u", limit=1, window_seconds=10)
    finally:
        app.dependency_overrides.clear()


def test_f4_01_redis_outage_fails_closed_in_production(monkeypatch: pytest.MonkeyPatch) -> None:
    """Rate limiter raises 503 when Redis is down outside dev/test."""
    settings = get_settings()
    monkeypatch.setattr(settings, "app_env", "production")

    class DownRedis:
        def eval(self, *args, **kwargs):
            raise redis.exceptions.ConnectionError("redis unavailable")

    monkeypatch.setattr(rate_limit, "_get_redis_client", lambda: DownRedis())
    with pytest.raises(Exception) as exc_info:
        rate_limit.enforce_rate_limit(
            bucket="auth_login_ip", identifier="198.51.100.1", limit=5, window_seconds=60
        )
    assert getattr(exc_info.value, "status_code", None) == 503


# ---------------------------------------------------------------------------
# F4-02: Fail-Closed Single-Session Revocation & Explicit Error Handling
# ---------------------------------------------------------------------------


def test_f4_02_three_state_revocation_check_distinguishes_absent_present_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """check_token_jti_revocation distinguishes ABSENT, PRESENT, UNAVAILABLE without fail-open."""
    jti = "test-jti-value-123"
    assert rate_limit.check_token_jti_revocation(jti) is rate_limit.RevocationStatus.ABSENT
    assert rate_limit.is_token_jti_revoked(jti) is False

    assert rate_limit.revoke_token_jti(jti, 60) is True
    assert rate_limit.check_token_jti_revocation(jti) is rate_limit.RevocationStatus.PRESENT
    assert rate_limit.is_token_jti_revoked(jti) is True

    class DownRedis:
        def exists(self, _key: str):
            raise redis.exceptions.ConnectionError("redis down")

        def set(self, *args, **kwargs):
            raise redis.exceptions.ConnectionError("redis down")

    monkeypatch.setattr(rate_limit, "_get_redis_client", lambda: DownRedis())
    assert rate_limit.check_token_jti_revocation(jti) is rate_limit.RevocationStatus.UNAVAILABLE
    assert rate_limit.revoke_token_jti(jti, 60) is False
    with pytest.raises(rate_limit.RevocationStoreUnavailableError):
        rate_limit.is_token_jti_revoked(jti)


def test_f4_02_single_session_logout_revokes_jti_keeps_session_b_and_fails_closed_on_outage(
    _isolated_in_memory_rate_limit_redis,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Complete F4-02 lifecycle: login A & B, single logout A, outage fails closed (503), recovery keeps A invalid and B valid."""
    uid = uuid.uuid4()
    user = User(
        id=uid,
        email="multi@example.com",
        password_hash=security.password_hash.hash("Multi-Session-Secret-123"),
        is_active=True,
        token_version=1,
    )
    app.dependency_overrides[get_db] = lambda: _make_fake_db_for_user(user)
    monkeypatch.setattr("app.api.v1.auth.enforce_rate_limit", lambda **kwargs: None)

    class DownRedis:
        def exists(self, _key: str):
            raise redis.exceptions.ConnectionError("redis down")

        def set(self, *args, **kwargs):
            raise redis.exceptions.ConnectionError("redis down")

    try:
        with TestClient(app) as client:
            token_a = client.post(
                "/api/v1/auth/login",
                json={"email": "multi@example.com", "password": "Multi-Session-Secret-123"},
            ).json()["access_token"]
            token_b = client.post(
                "/api/v1/auth/login",
                json={"email": "multi@example.com", "password": "Multi-Session-Secret-123"},
            ).json()["access_token"]

            # Clear login cookies so header Bearer selects exact session cleanly
            client.cookies.clear()

            # 1. Both tokens valid before logout
            assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token_a}"}).status_code == 200
            assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token_b}"}).status_code == 200

            # 2. Single-session logout of token_a invalidates token_a without bumping token_version
            r_out = client.post("/api/v1/auth/logout", headers={"Authorization": f"Bearer {token_a}"})
            assert r_out.status_code == 204
            assert user.token_version == 1

            assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token_a}"}).status_code == 401
            assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token_b}"}).status_code == 200

            # 3. Redis outage -> token_a NEVER accepted again (fails closed 503!)
            monkeypatch.setattr(rate_limit, "_get_redis_client", lambda: DownRedis())
            r_outage_a = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token_a}"})
            assert r_outage_a.status_code == 503
            assert r_outage_a.headers.get("Retry-After") == "1"

            # 4. Redis outage during single-session logout does NOT falsely report 204 or bump token_version
            r_out_down = client.post("/api/v1/auth/logout", headers={"Authorization": f"Bearer {token_b}"})
            assert r_out_down.status_code == 503
            assert user.token_version == 1

            # 5. Redis reconnects (original store intact) -> token_a STILL rejected (401), token_b STILL valid (200)
            monkeypatch.setattr(rate_limit, "_get_redis_client", lambda: _isolated_in_memory_rate_limit_redis)
            assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token_a}"}).status_code == 401
            assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token_b}"}).status_code == 200

            # 6. All-sessions logout bumps token_version and invalidates token_b
            r_all = client.post("/api/v1/auth/logout?all_sessions=true", headers={"Authorization": f"Bearer {token_b}"})
            assert r_all.status_code == 204
            assert user.token_version == 2
            assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token_b}"}).status_code == 401
    finally:
        app.dependency_overrides.clear()


def test_f4_02_cookie_logout_write_failure_preserves_cookies_and_rejects_stripped_claims(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cookie logout failing on Redis write does not delete cookies or claim 204; missing jti/tv rejected 401."""
    uid = uuid.uuid4()
    user = User(
        id=uid,
        email="cookie2@example.com",
        password_hash=security.password_hash.hash("Cookie-Password-1234"),
        is_active=True,
        token_version=1,
    )
    app.dependency_overrides[get_db] = lambda: _make_fake_db_for_user(user)
    monkeypatch.setattr("app.api.v1.auth.enforce_rate_limit", lambda **kwargs: None)

    class DownRedis:
        def exists(self, _key: str):
            raise redis.exceptions.ConnectionError("redis down")

        def set(self, *args, **kwargs):
            raise redis.exceptions.ConnectionError("redis down")

    try:
        with TestClient(app) as client:
            r_login = client.post(
                "/api/v1/auth/login",
                json={"email": "cookie2@example.com", "password": "Cookie-Password-1234"},
            )
            assert r_login.status_code == 200
            csrf_val = client.cookies.get("pw_csrf_token")
            assert csrf_val

            monkeypatch.setattr(rate_limit, "_get_redis_client", lambda: DownRedis())
            r_fail_logout = client.post(
                "/api/v1/auth/logout",
                headers={"X-CSRF-Token": csrf_val},
            )
            assert r_fail_logout.status_code == 503
            # Response must not emit cookie deletion headers when logout failed
            set_cookie_headers = r_fail_logout.headers.get_list("set-cookie")
            assert not any("pw_access_token=" in h for h in set_cookie_headers)

            # Crafted tokens omitting jti or tv are rejected cleanly (401)
            client.cookies.clear()
            secret = get_settings().jwt_secret
            no_jti = jwt.encode({"sub": str(uid), "tv": 1, "exp": 4102444800}, secret, algorithm=security.ALGORITHM)
            no_tv = jwt.encode({"sub": str(uid), "jti": "abc", "exp": 4102444800}, secret, algorithm=security.ALGORITHM)
            assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {no_jti}"}).status_code == 401
            assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {no_tv}"}).status_code == 401
    finally:
        app.dependency_overrides.clear()
