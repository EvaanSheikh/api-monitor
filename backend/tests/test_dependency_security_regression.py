"""Database-independent regression tests for Phase F.1.5.1 dependency updates.

Covers:
1. PyJWT 2.15.1 authentication semantics, error handling, and security boundaries.
2. Certifi 2026.11.20 CA bundle integrity and PinnedAsyncTransport TLS verification.
3. dnspython 2.9.2 / email-validator offline EmailStr validation without DNS queries.
"""

from __future__ import annotations

import asyncio
import base64
import json
import pathlib
import shutil
import ssl
import subprocess
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import certifi
import dns
import dns.resolver
import httpx
import jwt
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.api.v1.deps import get_current_user, require_workspace_member
from app.core.config import get_settings
from app.core.security import (
    ACCESS_TOKEN_MINUTES,
    ALGORITHM,
    create_access_token,
    decode_access_token,
)
from app.db.session import get_db
from app.execution.transport import PinnedAsyncTransport
from app.main import app
from app.models.user import User
from app.schemas.auth import LoginRequest, RegisterRequest


def _b64u(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _find_openssl() -> str | None:
    found = shutil.which("openssl")
    if found:
        return found
    git_openssl = pathlib.Path(r"C:\Program Files\Git\usr\bin\openssl.exe")
    return str(git_openssl) if git_openssl.is_file() else None


def _run_openssl(openssl_bin: str, args: list[str], *, cwd: pathlib.Path) -> None:
    subprocess.run(
        [openssl_bin, *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    )


def _generate_test_pki(
    tmp_path: pathlib.Path, openssl_bin: str
) -> dict[str, tuple[pathlib.Path, pathlib.Path] | pathlib.Path]:
    """Generate a local CA and valid, expired, and hostname-mismatched leaf certs."""
    ca_key = tmp_path / "ca.key"
    ca_crt = tmp_path / "ca.crt"
    _run_openssl(
        openssl_bin,
        [
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-keyout",
            str(ca_key),
            "-out",
            str(ca_crt),
            "-days",
            "2",
            "-subj",
            "/CN=PulseWatch Test Root CA",
            "-addext",
            "basicConstraints=critical,CA:TRUE",
            "-addext",
            "keyUsage=critical,keyCertSign,cRLSign",
        ],
        cwd=tmp_path,
    )

    # OpenSSL ca command database + serial files for controlled validity windows.
    index_txt = tmp_path / "index.txt"
    index_txt.write_text("", encoding="utf-8")
    serial_txt = tmp_path / "serial.txt"
    serial_txt.write_text("01\n", encoding="utf-8")

    ca_conf = tmp_path / "ca.cnf"
    ca_conf.write_text(
        "[ca]\n"
        "default_ca = CA_default\n"
        "[CA_default]\n"
        f"database = {index_txt.as_posix()}\n"
        f"serial = {serial_txt.as_posix()}\n"
        f"new_certs_dir = {tmp_path.as_posix()}\n"
        "default_md = sha256\n"
        "policy = policy_any\n"
        "copy_extensions = copy\n"
        "unique_subject = no\n"
        "[policy_any]\n"
        "commonName = supplied\n",
        encoding="utf-8",
    )

    def make_leaf(
        name: str, san_dns: str, *, expired: bool = False
    ) -> tuple[pathlib.Path, pathlib.Path]:
        key_path = tmp_path / f"{name}.key"
        csr_path = tmp_path / f"{name}.csr"
        crt_path = tmp_path / f"{name}.crt"
        ext_path = tmp_path / f"{name}.ext"
        ext_path.write_text(
            f"[req]\nprompt = no\ndistinguished_name = dn\nreq_extensions = v3_req\n"
            f"[dn]\nCN = {san_dns}\n"
            f"[v3_req]\nsubjectAltName = DNS:{san_dns}\n"
            "keyUsage = digitalSignature, keyEncipherment\n"
            "extendedKeyUsage = serverAuth\n",
            encoding="utf-8",
        )
        _run_openssl(
            openssl_bin,
            [
                "req",
                "-new",
                "-newkey",
                "rsa:2048",
                "-nodes",
                "-keyout",
                str(key_path),
                "-out",
                str(csr_path),
                "-config",
                str(ext_path),
            ],
            cwd=tmp_path,
        )
        sign_args = [
            "ca",
            "-batch",
            "-config",
            str(ca_conf),
            "-cert",
            str(ca_crt),
            "-keyfile",
            str(ca_key),
            "-in",
            str(csr_path),
            "-out",
            str(crt_path),
        ]
        if expired:
            sign_args.extend(["-startdate", "20200101000000Z", "-enddate", "20200102000000Z"])
        else:
            sign_args.extend(["-days", "1"])
        _run_openssl(openssl_bin, sign_args, cwd=tmp_path)
        return crt_path, key_path

    valid_pair = make_leaf("valid", "api.example.test")
    expired_pair = make_leaf("expired", "api.example.test", expired=True)
    mismatch_pair = make_leaf("mismatch", "wrong.example.test")
    return {
        "ca_crt": ca_crt,
        "valid": valid_pair,
        "expired": expired_pair,
        "mismatch": mismatch_pair,
    }


async def _serve_once_and_request(
    *,
    cert_path: pathlib.Path,
    key_path: pathlib.Path,
    ca_path: pathlib.Path | None,
    sni_hostname: str,
) -> httpx.Response:
    server_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_ctx.load_cert_chain(certfile=str(cert_path), keyfile=str(key_path))

    async def handle_client(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            await asyncio.wait_for(reader.read(4096), timeout=2.0)
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok")
            await writer.drain()
        except (OSError, TimeoutError, ssl.SSLError):
            return
        finally:
            writer.close()

    server = await asyncio.start_server(handle_client, "127.0.0.1", 0, ssl=server_ctx)
    port = server.sockets[0].getsockname()[1]
    transport = PinnedAsyncTransport(sni_hostname, "127.0.0.1")
    if ca_path is not None:
        # Preserve verify=True and check_hostname=True while trusting only the test root CA.
        transport._pool._ssl_context = ssl.create_default_context(cafile=str(ca_path))

    try:
        async with (
            server,
            httpx.AsyncClient(
                transport=transport,
                follow_redirects=False,
                timeout=3.0,
                trust_env=False,
            ) as client,
        ):
            return await client.get(f"https://{sni_hostname}:{port}/health")
    finally:
        await transport.aclose()


# ---------------------------------------------------------------------------
# 1. PyJWT 2.15.1 authentication and security regression tests
# ---------------------------------------------------------------------------


def test_pyjwt_target_version_and_hs256_roundtrip() -> None:
    assert jwt.__version__ == "2.15.1"
    user_id = uuid.uuid4()
    token = create_access_token(user_id)

    assert decode_access_token(token) == user_id
    decoded = jwt.decode(token, get_settings().jwt_secret, algorithms=[ALGORITHM])
    assert decoded["sub"] == str(user_id)
    assert decoded["exp"] > int(datetime.now(UTC).timestamp())
    assert decoded["exp"] <= int(
        (datetime.now(UTC) + timedelta(minutes=ACCESS_TOKEN_MINUTES + 1)).timestamp()
    )


def test_pyjwt_rejects_invalid_signature_wrong_secret_and_expired_token() -> None:
    user_id = uuid.uuid4()
    wrong_secret_token = jwt.encode(
        {"sub": str(user_id), "exp": datetime.now(UTC) + timedelta(minutes=5)},
        "different-secret-value-at-least-32-bytes",
        algorithm=ALGORITHM,
    )
    expired_token = jwt.encode(
        {"sub": str(user_id), "exp": datetime.now(UTC) - timedelta(seconds=10)},
        get_settings().jwt_secret,
        algorithm=ALGORITHM,
    )

    for bad in (wrong_secret_token, expired_token, "not-a-jwt", "a.b"):
        with pytest.raises(HTTPException) as exc_info:
            decode_access_token(bad)
        assert exc_info.value.status_code == 401


def test_pyjwt_rejects_unsupported_algorithms_and_missing_or_bad_sub() -> None:
    secret = get_settings().jwt_secret
    none_header = _b64u(json.dumps({"alg": "none", "typ": "JWT"}).encode())
    body = _b64u(
        json.dumps(
            {"sub": str(uuid.uuid4()), "exp": int((datetime.now(UTC) + timedelta(minutes=5)).timestamp())}
        ).encode()
    )
    none_token = f"{none_header}.{body}."

    rs256_header = _b64u(json.dumps({"alg": "RS256", "typ": "JWT"}).encode())
    rs256_token = f"{rs256_header}.{body}.{_b64u(b'fake-signature')}"

    missing_sub = jwt.encode(
        {"exp": datetime.now(UTC) + timedelta(minutes=5)}, secret, algorithm=ALGORITHM
    )
    non_uuid_sub = jwt.encode(
        {"sub": "not-a-uuid", "exp": datetime.now(UTC) + timedelta(minutes=5)},
        secret,
        algorithm=ALGORITHM,
    )

    for bad in (none_token, rs256_token, missing_sub, non_uuid_sub):
        with pytest.raises(HTTPException) as exc_info:
            decode_access_token(bad)
        assert exc_info.value.status_code == 401


def test_pyjwt_handles_deep_nesting_and_canonical_vs_padded_signatures() -> None:
    user_id = uuid.uuid4()
    valid_token = create_access_token(user_id)

    # PYSEC-2026-4142: PyJWT 2.13.0 raised uncaught RecursionError here; 2.15.1 raises DecodeError -> 401.
    deep_header = _b64u(b"[" * 30_000 + b"]" * 30_000)
    with pytest.raises(HTTPException) as exc_info:
        decode_access_token(f"{deep_header}.e30.sig")
    assert exc_info.value.status_code == 401

    # PYSEC-2026-4147: Non-Base64URL garbage appended to valid signature must be rejected.
    with pytest.raises(HTTPException) as exc_info:
        decode_access_token(f"{valid_token}!!!!")
    assert exc_info.value.status_code == 401

    # PyJWT 2.15.1 fix (#1209): valid trailing Base64URL '=' padding remains accepted.
    header_seg, payload_seg, sig_seg = valid_token.split(".")
    pad = "=" * ((4 - len(sig_seg) % 4) % 4)
    padded_token = f"{header_seg}.{payload_seg}.{sig_seg}{pad}"
    assert decode_access_token(padded_token) == user_id


def test_protected_routes_and_auth_dependencies_without_db() -> None:
    user_id = uuid.uuid4()
    active_user = SimpleNamespace(id=user_id, email="owner@example.com", is_active=True)
    inactive_user = SimpleNamespace(id=user_id, email="owner@example.com", is_active=False)

    fake_db = Mock()
    fake_db.get.return_value = active_user
    fake_db.scalars.return_value = []
    fake_db.scalar.return_value = None

    def override_get_db():
        yield fake_db

    app.dependency_overrides[get_db] = override_get_db
    try:
        with TestClient(app) as client:
            # Missing bearer token
            assert client.get("/api/v1/auth/me").status_code == 401
            assert client.get("/api/v1/workspaces").status_code == 401

            # Invalid token
            assert (
                client.get(
                    "/api/v1/auth/me", headers={"Authorization": "Bearer invalid.token.value"}
                ).status_code
                == 401
            )

            # Valid token & active user
            token = create_access_token(user_id)
            me_resp = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
            assert me_resp.status_code == 200
            assert me_resp.json() == {"id": str(user_id), "email": "owner@example.com"}

            ws_resp = client.get("/api/v1/workspaces", headers={"Authorization": f"Bearer {token}"})
            assert ws_resp.status_code == 200
            assert ws_resp.json() == []

            # Inactive user rejected
            fake_db.get.return_value = inactive_user
            assert (
                client.get(
                    "/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"}
                ).status_code
                == 401
            )
    finally:
        app.dependency_overrides.clear()

    # Cross-workspace denial when membership lookup returns None
    with pytest.raises(HTTPException) as exc_info:
        require_workspace_member(fake_db, uuid.uuid4(), active_user)
    assert exc_info.value.status_code == 404

    with pytest.raises(HTTPException) as exc_info:
        get_current_user(fake_db, None)
    assert exc_info.value.status_code == 401


# ---------------------------------------------------------------------------
# 2. Certifi 2026.11.20 & PinnedAsyncTransport TLS regression tests
# ---------------------------------------------------------------------------


def test_certifi_bundle_updated_and_emsign_g3_removed(monkeypatch: pytest.MonkeyPatch) -> None:
    assert certifi.__version__ == "2026.11.20"
    pem_text = pathlib.Path(certifi.where()).read_text(encoding="utf-8")

    # PYSEC-2026-4320: Compromised emSign ECC Root CA - G3 must be absent.
    assert "emSign ECC Root CA - G3" not in pem_text
    # Unaffected root restored in certifi >= 2026.10.19 remains trusted.
    assert "emSign Root CA - G1" in pem_text

    # PinnedAsyncTransport ignores SSL_CERT_FILE (trust_env=False) and keeps verify_mode=CERT_REQUIRED.
    monkeypatch.setenv("SSL_CERT_FILE", "/nonexistent/custom-bundle.pem")
    transport = PinnedAsyncTransport("api.example.com", "93.184.216.34")
    try:
        ctx = transport._pool._ssl_context
        assert ctx is not None
        assert ctx.verify_mode == ssl.CERT_REQUIRED
        assert ctx.check_hostname is True
        assert ctx.cert_store_stats()["x509_ca"] >= 100
    finally:
        asyncio.run(transport.aclose())


def test_pinned_transport_tls_verification_behavior(tmp_path: pathlib.Path) -> None:
    openssl_bin = _find_openssl()
    if openssl_bin is None:
        pytest.skip("OpenSSL binary unavailable for ephemeral TLS test PKI generation")

    pki = _generate_test_pki(tmp_path, openssl_bin)
    ca_crt = pki["ca_crt"]
    valid_crt, valid_key = pki["valid"]
    expired_crt, expired_key = pki["expired"]
    mismatch_crt, mismatch_key = pki["mismatch"]
    assert isinstance(ca_crt, pathlib.Path)

    # 1. Valid certificate with matching SNI succeeds
    resp = asyncio.run(
        _serve_once_and_request(
            cert_path=valid_crt,
            key_path=valid_key,
            ca_path=ca_crt,
            sni_hostname="api.example.test",
        )
    )
    assert resp.status_code == 200
    assert resp.text == "ok"

    # 2. Default real certifi trust store rejects untrusted private CA certificate
    with pytest.raises(httpx.ConnectError, match="CERTIFICATE_VERIFY_FAILED"):
        asyncio.run(
            _serve_once_and_request(
                cert_path=valid_crt,
                key_path=valid_key,
                ca_path=None,
                sni_hostname="api.example.test",
            )
        )

    # 3. Expired certificate rejected even when signed by trusted CA
    with pytest.raises(httpx.ConnectError, match="expired"):
        asyncio.run(
            _serve_once_and_request(
                cert_path=expired_crt,
                key_path=expired_key,
                ca_path=ca_crt,
                sni_hostname="api.example.test",
            )
        )

    # 4. Hostname mismatch rejected even when signed by trusted CA
    with pytest.raises(httpx.ConnectError, match="Hostname mismatch"):
        asyncio.run(
            _serve_once_and_request(
                cert_path=mismatch_crt,
                key_path=mismatch_key,
                ca_path=ca_crt,
                sni_hostname="api.example.test",
            )
        )


# ---------------------------------------------------------------------------
# 3. dnspython 2.9.2 / email validation offline regression tests
# ---------------------------------------------------------------------------


def test_dnspython_and_email_validation_without_dns_queries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert dns.__version__ == "2.9.2"

    def fail_dns_lookup(*args: object, **kwargs: object) -> None:
        raise AssertionError("Email schema validation must not invoke dnspython network queries")

    monkeypatch.setattr(dns.resolver, "resolve", fail_dns_lookup)
    monkeypatch.setattr(dns.resolver.Resolver, "resolve", fail_dns_lookup)

    reg = RegisterRequest(
        email="Security.User+tag@Example.COM",
        password="correct-horse-battery-staple",
        workspace_name="PulseWatch",
    )
    assert reg.email == "Security.User+tag@example.com"

    intl = LoginRequest(
        email="user@bücher.example",
        password="correct-horse-battery-staple",
    )
    assert intl.email == "user@bücher.example"

    with pytest.raises(ValidationError):
        RegisterRequest(
            email="invalid-email-address",
            password="correct-horse-battery-staple",
            workspace_name="PulseWatch",
        )


def test_register_route_email_validation_with_mocked_db(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail_dns_lookup(*args: object, **kwargs: object) -> None:
        raise AssertionError("Registration must not perform dnspython DNS lookups")

    monkeypatch.setattr(dns.resolver, "resolve", fail_dns_lookup)

    fake_db = Mock()
    fake_db.scalar.return_value = None

    added_objects: list[object] = []

    def fake_add(obj: object) -> None:
        added_objects.append(obj)

    def fake_add_all(objs: list[object]) -> None:
        added_objects.extend(objs)

    def fake_flush() -> None:
        for obj in added_objects:
            if getattr(obj, "id", None) is None:
                obj.id = uuid.uuid4()

    fake_db.add.side_effect = fake_add
    fake_db.add_all.side_effect = fake_add_all
    fake_db.flush.side_effect = fake_flush

    def override_get_db():
        yield fake_db

    app.dependency_overrides[get_db] = override_get_db
    try:
        with TestClient(app) as client:
            resp = client.post(
                "/api/v1/auth/register",
                json={
                    "email": "NewUser@Example.COM",
                    "password": "correct-horse-battery-staple",
                    "workspace_name": "Acme Workspace",
                },
            )
            assert resp.status_code == 201
            payload = resp.json()
            assert payload["token_type"] == "bearer"
            registered_user = next(obj for obj in added_objects if isinstance(obj, User))
            assert registered_user.email == "newuser@example.com"
            assert decode_access_token(payload["access_token"]) == registered_user.id

            bad_resp = client.post(
                "/api/v1/auth/register",
                json={
                    "email": "not-an-email",
                    "password": "correct-horse-battery-staple",
                    "workspace_name": "Acme Workspace",
                },
            )
            assert bad_resp.status_code == 422
    finally:
        app.dependency_overrides.clear()
