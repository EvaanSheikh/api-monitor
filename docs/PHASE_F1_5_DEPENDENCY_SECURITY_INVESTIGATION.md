# Phase F.1.5 — Dependency Security Investigation Report

**Project:** PulseWatch / API Monitoring SaaS  
**Repository:** `C:\Users\Evaan\OneDrive\Desktop\api-monitor`  
**Audit Date:** 2026-12-12  
**Audit Mode:** Strictly Read-Only Investigation & Upgrade Planning  
**Final Verdict:** **READY FOR TARGETED REMEDIATION**

---

## 1. Executive Summary

An independent, read-only dependency security audit was executed against the active backend virtual environment (`C:\Users\Evaan\OneDrive\Desktop\api-monitor\.venv`, Python `3.14.6`), repository manifests, OSV/PyPA/GHSA advisory records, PyPI package metadata, and upstream release commits.

- **Verified audit count:** `pip-audit` reported **19 advisory entries across 3 packages** (`18` unique vulnerabilities, because `PYSEC-2026-4320` on `certifi` appears twice in `pip-audit --format json` output), and **0 vulnerabilities** across the remaining `65` non-editable packages in `.venv` (`68` non-editable packages total).
- **Only 1 vulnerability is `CONFIRMED REACHABLE` at runtime:** `certifi==2026.7.22` (`PYSEC-2026-4320` / `CVE-2026-144304` / `GHSA-6q48-6c7w-9gw2`), because `httpx`/`httpcore` unconditionally load `certifi.where()` via `create_ssl_context(verify=True, cert=None, trust_env=False)` inside `PinnedAsyncTransport.__init__()` on every outbound HTTPS monitor probe. Exploitation still requires an on-path attacker holding one of the eight revoked eMudhra intermediate CA keys (`CVSS 4.0: AV:N/AC:H/AT:P`).
- **Two `PyJWT==2.13.0` advisories are `POTENTIALLY REACHABLE` on the token decoding path (with mitigating preconditions):**
  - `PYSEC-2026-4142` (`CVE-2026-102265` / `GHSA-8wjv-2p76-3863` — uncaught `RecursionError` on a deeply nested JWT header before signature verification): empirically reproduced on this Python `3.14.6` + `PyJWT 2.13.0` runtime at `30,000` nesting levels (`80,008` characters), whereas `decode_access_token()` catches `(jwt.InvalidTokenError, KeyError, ValueError)` and `h11._connection.DEFAULT_MAX_INCOMPLETE_EVENT_SIZE` caps default `h11` headers at `16,384` bytes.
  - `PYSEC-2026-4147` (`CVE-2026-102269` / `GHSA-hxm8-2xgr-2p9m` — non-canonical Base64URL characters in signature segment): parser behavior is reachable via `jwt.decode()`, but its raw-token revocation-bypass impact requires raw serialized token/SHA-256 blocklisting, which PulseWatch does not implement (`backend/app/api/v1/auth.py` uses stateless 30-minute JWTs with DB `user.is_active` checks and has no logout/revocation store).
- **The remaining 12 `PyJWT` advisories and both `dnspython` advisories are `NOT REACHABLE IN CURRENT APPLICATION`:** PulseWatch uses only `HS256` with `get_settings().jwt_secret` (`PyJWK`, `PyJWKSet`, `PyJWKClient`, mixed asymmetric/symmetric algorithms, `verify_signature=False`, reused `options` dicts, PEM/DER keys, and `cryptography` are absent from the codebase and `.venv`), and `pydantic.networks.validate_email()` invokes `email_validator.validate_email(email, check_deliverability=False)`, which does not issue DNS wire queries (`from_wire_parser`) or parse zone files (`from_text`).
- **Important nuance on reported patched versions:**
  1. `pip-audit` lists `fix_versions: []` for `PYSEC-2026-4146` (`GHSA-gvp8-978c-rx2q`), because OSV records `last_affected: 2.13.0` without a `fixed` event. Direct source inspection of upstream commit `0c87c8c8b1a74cac99ad8115f3050efcb7fbed35` and `jwt/api_jwt.py` (`_merge_options`) at tags `2.14.0`, `2.15.0`, and `2.15.1` proves the shallow-copy fix (`merged_options = cast("Options", dict(options))`) already shipped in `PyJWT 2.14.0`.
  2. Upgrading `PyJWT` to **`2.15.1`** (rather than `2.14.0` or `2.15.0`) resolves all 15 `PyJWT` advisory entries AND avoids the `2.14.0`/`2.15.0` `DecodeError` regression on valid trailing `=` Base64URL padding fixed in `2.15.1`.
  3. Upgrading `certifi` to **`2026.11.20`** (or minimum **`2026.10.19`** rather than `2026.10.18`) fixes `PYSEC-2026-4320` while restoring unaffected emSign roots that `2026.10.18` removed wholesale.
  4. Upgrading `dnspython` to **`2.9.2`** resolves both `CVE-2026-114605` (`2.9.0`) and `CVE-2026-128089` (`2.9.2`) and remains compatible with `email-validator==2.3.0` (`dnspython>=2.0.0`), `backend/pyproject.toml` (`requires-python >= ">=3.12"`), and runtime Python `3.14.6`.
- **Dry-run compatibility verified, runtime application verification pending:** `pip install --dry-run --upgrade` resolves `PyJWT==2.15.1`, `certifi==2026.11.20`, and `dnspython==2.9.2` cleanly against the existing `.venv` with no dependency conflicts. No `.venv` packages or application files were modified during this audit.

---

## 2. Verified Baseline

| Attribute | Verified Value |
|---|---|
| Repository Path | `C:\Users\Evaan\OneDrive\Desktop\api-monitor` |
| Git Branch | `main` |
| Git HEAD | `1c5f57d049861b4914c7d41510ad4fe9f6770dfe` |
| Staged Files (pre-report) | `0` (`git diff --cached --name-only` empty) |
| Git Status Entries (pre-report) | `54` (`28` tracked modified, `26` untracked paths/files) |
| Active Backend Manifest | `backend/pyproject.toml` (`name = "api-monitor-backend"`, `version = "0.1.0"`, `requires-python = ">=3.12"`) |
| Root `requirements.txt` | Present at repo root (`Django==6.0.6`, `djangorestframework==3.17.1`, `psycopg2-binary==2.9.12`, `python-dotenv==1.2.2`, `sqlparse==0.5.5`, `tzdata==2026.2`) — legacy/unrelated to `api-monitor-backend` (`backend/pyproject.toml`) |
| Backend Lockfiles | None (`uv.lock`, `poetry.lock`, `backend/requirements*.txt`, `.python-version` absent; `uv` not installed) |
| Active Python Runtime (`.venv`) | `Python 3.14.6` |
| Package Installer (`.venv`) | `pip 26.1.2` |
| Vulnerability Scanner | `C:\Users\Evaan\.local\share\security-tools-venv\Scripts\pip-audit.exe` (`-r $env:TEMP\f1_5_freeze.txt --no-deps --format json --desc`, exit code `1`) |
| Installed Target Packages | `PyJWT==2.13.0`, `certifi==2026.7.22`, `dnspython==2.8.0` |
| Related Installed Dependencies | `fastapi==0.141.1`, `pydantic==2.13.4`, `pydantic-settings==2.15.0`, `email-validator==2.3.0`, `httpx==0.28.1`, `httpcore==1.0.9`, `h11==0.16.0`, `anyio==4.14.2`, `celery==5.6.3`, `kombu==5.6.2`, `redis==6.4.0`, `SQLAlchemy==2.0.52`, `psycopg==3.3.4`, `psycopg-binary==3.3.4`, `alembic==1.19.1`, `pwdlib==0.3.1`, `argon2-cffi==25.1.0`, `uvicorn==0.52.3`, `numpy==2.5.5`, `scikit-learn==1.9.1`, `scipy==1.18.1` |
| `cryptography` Package | **Not installed** in `.venv` (`importlib.util.find_spec("cryptography") is None`) |
| Backend Test Collection | `258 tests collected` across `10` modules (`backend/tests/test_*.py`); **not executed** in this read-only phase |

---

## 3. Advisory-by-Advisory Analysis

All 19 `pip-audit` entries (18 unique vulnerabilities) are verified below against OSV (`https://api.osv.dev/v1/vulns/<id>`), PyPI, and upstream source commits.

### 3.1 `PyJWT==2.13.0` (15 `pip-audit` entries / 15 unique advisories)

| # | Advisory ID | Aliases | Affected Range / Fixed Version (OSV & Verified) | Published / Modified (UTC) | CVSS v3.1 Score / Vector | Root Cause & Trigger Condition | Application Reachability | Rationale |
|---|---|---|---|---|---|---|---|---|
| 1 | `PYSEC-2026-4140` | `CVE-2026-101917`, `GHSA-2gx3-rcp4-g85q` | `>=0, <2.14.0`; Fixed: `2.14.0` | `2026-10-01` / `2026-10-01` | `5.3 Medium` (`AV:N/AC:L/PR:N/UI:N/S:U/C:N/I:N/A:L`) | `PyJWKClient.get_signing_key(kid)` triggers unthrottled `fetch_data(refresh=True)` on unknown `kid` values. | `NOT REACHABLE IN CURRENT APPLICATION` | `PyJWKClient` is never imported or called anywhere in `backend/app/`. |
| 2 | `PYSEC-2026-4141` | `CVE-2026-101918`, `GHSA-42vr-xj54-vc7v` | `>=2.0.0a1, <2.15.0`; Fixed: `2.15.0` | `2026-10-01` / `2026-10-01` | `5.3 Medium` (`AV:N/AC:L/PR:N/UI:N/S:U/C:N/I:N/A:L`) | `PyJWT._decode_payload` catches `ValueError` only during `json.loads()`, leaking `RecursionError` on `PyJWKClient.get_signing_key_from_jwt` or `decode(..., options={"verify_signature": False})`. | `NOT REACHABLE IN CURRENT APPLICATION` | `backend/app/core/security.py:30` runs `jwt.decode(token, ..., algorithms=["HS256"])` with signature verification enabled; signature failure runs before payload parsing (`_verify_signature` precedes `_decode_payload`), and `PyJWKClient` / `verify_signature=False` are unused. |
| 3 | `PYSEC-2026-4142` | `CVE-2026-102265`, `GHSA-8wjv-2p76-3863` | `>=2.13.0` (tested), `<2.14.0`; Fixed: `2.14.0` | `2026-10-01` / `2026-10-01` | `5.3 Medium` (`AV:N/AC:L/PR:N/UI:N/S:U/C:N/I:N/A:L`) | `PyJWS._load()` parses compact JWT header with `json.loads()` *before* `_verify_signature()` and catches `ValueError` only; a deeply nested JSON header raises uncaught `RecursionError`. | `POTENTIALLY REACHABLE` | Verified in `.venv` (`PyJWT 2.13.0`, Python `3.14.6`): `30,000`-deep `[` header (`80,008` token chars) raises `RecursionError`, bypassing `except (jwt.InvalidTokenError, KeyError, ValueError)` in `decode_access_token()`. Mitigated over default HTTP/`h11` (`DEFAULT_MAX_INCOMPLETE_EVENT_SIZE = 16,384` bytes), unless larger header limits are configured upstream. |
| 4 | `PYSEC-2026-4143` | `CVE-2026-102266`, `GHSA-9j54-fg26-wv3r` | `=2.13.0`; Fixed: `2.14.0` | `2026-10-01` / `2026-10-01` | `7.4 High` (`AV:N/AC:H/PR:N/UI:N/S:U/C:H/I:H/A:N`) | `HMACAlgorithm.from_jwk` decodes `{"kty":"oct","k":""}` to `b""` and `PyJWK` bypasses `prepare_key()`, allowing empty-key HS256 forgery. | `NOT REACHABLE IN CURRENT APPLICATION` | App never uses `PyJWK`, `PyJWKSet`, `PyJWKClient`, or JWK dicts; raw secret path in `2.13.0` already enforces `prepare_key()`. |
| 5 | `PYSEC-2026-4144` | `CVE-2026-102267`, `GHSA-9v7f-9g4p-ffgj` | `<=2.13.0`; Fixed: `2.14.0` | `2026-10-01` / `2026-10-01` | `7.4 High` (`AV:N/AC:H/PR:N/UI:N/S:U/C:H/I:H/A:N`) | `PyJWKClient` follows HTTP redirects without validating destinations when fetching remote JWKS. | `NOT REACHABLE IN CURRENT APPLICATION` | App does not use `PyJWKClient` or fetch JWKS endpoints. |
| 6 | `PYSEC-2026-4145` | `CVE-2026-102268`, `GHSA-ffc3-869f-jxw9` | `<=2.13.0`; Fixed: `2.14.0` | `2026-10-01` / `2026-10-01` | `9.1 Critical` (`AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:N`) | `is_pem_format` misses mutated PEM public keys (whitespace/CR-only/single-line), allowing HS/asymmetric key confusion when `algorithms` mixes `HS*` + asymmetric AND `cryptography` is installed. | `NOT REACHABLE IN CURRENT APPLICATION` | `security.py:30` sets `algorithms=["HS256"]` only, uses symmetric `jwt_secret` (no asymmetric public keys), and `cryptography` is not installed. |
| 7 | `PYSEC-2026-4146` | `CVE-2026-103001`, `GHSA-gvp8-978c-rx2q` | OSV: `>=2.11.0, <=2.13.0` (`fix=[]` in `pip-audit`). **Verified fixed in `>=2.14.0`** (commit `0c87c8c8` in `2.13.0..2.14.0`) | `2026-10-01` / `2026-10-01` | `6.8 Medium` (`AV:N/AC:H/PR:N/UI:N/S:U/C:L/I:H/A:N`) | `_merge_options()` mutates caller's `options` dict in place when `verify_signature` is falsy, leaking `verify_exp=False` etc. across dict reuse. | `NOT REACHABLE IN CURRENT APPLICATION` | App never passes an `options` dict (`security.py:30`) and never sets `verify_signature=False`. |
| 8 | `PYSEC-2026-4147` | `CVE-2026-102269`, `GHSA-hxm8-2xgr-2p9m` | `<=2.13.0`; Fixed: `2.14.0` | `2026-10-01` / `2026-10-01` | `4.8 Medium` (`AV:N/AC:H/PR:N/UI:N/S:U/C:L/I:L/A:N`) | `PyJWS` accepts non-Base64URL characters (e.g. appended `!!!!`) in signature segments; same claims verify while raw serialized token / SHA-256 hash differs, bypassing raw-token revocation lists. | `POTENTIALLY REACHABLE` *(parser path reached; exploit condition absent)* | `jwt.decode` parser path runs on every bearer token, so non-canonical suffixes on a legitimately signed token are accepted by `2.13.0`; however, PulseWatch has no logout/raw-token blocklist or replay table, so revocation bypass does not occur. |
| 9 | `PYSEC-2026-4148` | `CVE-2026-102270`, `GHSA-jwrc-g2q2-pq5p` | `<=2.13.0`; Fixed: `2.14.0` | `2026-10-01` / `2026-10-01` | `4.4 Medium` (`AV:N/AC:H/PR:H/UI:N/S:U/C:N/I:N/A:H`) | Quadratic ReDoS ($O(N^2)$) in `is_pem_format()` regex `.+?` when scanning attacker-controlled certificates/keys with many `-----BEGIN CERTIFICATE-----` lines and no `END`. | `NOT REACHABLE IN CURRENT APPLICATION` | `security.py` passes server-configured `get_settings().jwt_secret` only; attacker cannot supply verification keys or certificates to `PyJWT`. |
| 10 | `PYSEC-2026-4149` | `CVE-2026-102271`, `GHSA-p4g4-x82p-q773` | `>=2.4.0, <=2.13.0`; Fixed: `2.14.0` | `2026-10-01` / `2026-10-01` | `7.4 High` (`AV:N/AC:H/PR:N/UI:N/S:U/C:H/I:H/A:N`) | `HMACAlgorithm.prepare_key` checks text PEM/SSH markers only, accepting binary DER asymmetric keys as HMAC secrets on mixed `algorithms` allow-lists. | `NOT REACHABLE IN CURRENT APPLICATION` | No mixed algorithms (`algorithms=["HS256"]`), no asymmetric DER keys, no `cryptography`. |
| 11 | `PYSEC-2026-4150` | `CVE-2026-102272`, `GHSA-r6x4-923q-g947` | `=2.13.0`; Fixed: `2.14.0` | `2026-10-01` / `2026-10-01` | `7.4 High` (`AV:N/AC:H/PR:N/UI:N/S:U/C:H/I:H/A:N`) | `HMACAlgorithm.prepare_key` strips ASCII whitespace via `lstrip()`, skipping UTF-8 BOM-prefixed JWK public keys so they pass as HMAC secrets. | `NOT REACHABLE IN CURRENT APPLICATION` | No JWK public keys and no mixed asymmetric/`HS*` allow-list (`algorithms=["HS256"]`). |
| 12 | `PYSEC-2026-4151` | `CVE-2026-102273`, `GHSA-w2cx-738m-mc7w` | `=2.13.0`; Fixed: `2.14.0` | `2026-10-01` / `2026-10-01` | `7.4 High` (`AV:N/AC:H/PR:N/UI:N/S:U/C:H/I:H/A:N`) | `HMACAlgorithm.prepare_key` fails to detect public JWK material wrapped in JWKS objects/arrays/nested containers, enabling key confusion on mixed allow-lists. | `NOT REACHABLE IN CURRENT APPLICATION` | No raw JWK/JWKS keys and no mixed asymmetric/`HS*` allow-list. |
| 13 | `PYSEC-2026-4152` | `CVE-2026-102274`, `GHSA-w6j9-cwv2-h6wq` | `>=2.9.0, <=2.13.0`; Fixed: `2.14.0` | `2026-10-01` / `2026-10-01` | `5.3 Medium` (`AV:N/AC:H/PR:N/UI:N/S:U/C:N/I:N/A:H`) | Malformed RSA private JWK causes `RSAAlgorithm.from_jwk` to raise `ValueError` instead of `PyJWTError`, aborting `PyJWKSet` parsing. | `NOT REACHABLE IN CURRENT APPLICATION` | `PyJWKSet` / `RSAAlgorithm` / `PyJWKClient` / `cryptography` are unused. |
| 14 | `PYSEC-2026-4183` | `CVE-2026-102275`, `GHSA-x33g-cr3x-6449` | `>=2.1.0, <2.15.0`; Fixed: `2.15.0` | `2026-09-28` / `2026-10-07` | `7.1 High` (`AV:N/AC:L/PR:N/UI:N/S:U/C:L/I:H/A:N`) *(GHSA records `AC:H`, score `6.8`)* | `OKPAlgorithm.from_jwk` constructs Ed25519/Ed448 key from `d` without validating consistency with `x`. | `NOT REACHABLE IN CURRENT APPLICATION` | `OKPAlgorithm`, JWK imports, sender-constrained PoP tokens, and `cryptography` are unused. |
| 15 | `GHSA-pxh4-856f-4h89` | None in OSV (`aliases: None`) | `<=2.13.0`; Fixed: `2.14.0` | `2026-10-22` / `2026-10-22` | `7.4 High` (`AV:N/AC:H/PR:N/UI:N/S:U/C:H/I:H/A:N`) | `HMACAlgorithm.from_jwk` returns `b""` for `{"kty":"oct","k":""}` without raising `InvalidKeyError`, bypassing empty-key checks on `PyJWK` / `PyJWKSet` / `PyJWKClient`. Distinct OSV/commit record (`af8181ca`) addressing same defect class as `PYSEC-2026-4143` (`f91ed44d`). | `NOT REACHABLE IN CURRENT APPLICATION` | App does not use `PyJWK` / `PyJWKSet` / `PyJWKClient` or `from_jwk()`. |

### 3.2 `certifi==2026.7.22` (2 `pip-audit` entries / 1 unique advisory)

| # | Advisory ID | Aliases | Affected Range / Fixed Version | Published / Modified (UTC) | Severity / CVSS v4.0 | Root Cause & Trigger Condition | Application Reachability | Rationale |
|---|---|---|---|---|---|---|---|---|
| 16 (x2 in `pip-audit`) | `PYSEC-2026-4320` | `CVE-2026-144304`, `GHSA-6q48-6c7w-9gw2` | `>=2019.03.09, <2026.10.18`; `2026.10.18` removed all emSign roots; **`2026.10.19`+ restored unaffected emSign roots** | `2026-10-20` / `2026-12-03` | CVSS 4.0 (`AV:N/AC:H/AT:P/PR:N/UI:N/VC:H/VI:H/VA:N/SC:N/SI:N/SA:N`) | `certifi < 2026.10.18` bundles `emSign ECC Root CA - G3`; 8 eMudhra intermediate CAs chaining to it have compromised private keys (revoked). On-path MITM attacker with a compromised key can forge TLS certs trusted by clients using `certifi.where()`. | **`CONFIRMED REACHABLE`** | Every HTTPS monitor check in `run_http_check()` constructs `PinnedAsyncTransport`, which calls `httpx._config.create_ssl_context(verify=True, cert=None, trust_env=False)`, unconditionally setting `cafile=certifi.where()`. |

*Note on duplicate `pip-audit` entry:* `pip-audit` emitted two identical `PYSEC-2026-4320` entries under `certifi==2026.7.22` (same ID, alias `GHSA-6q48-6c7w-9gw2`, fix `2026.10.18`, and identical text), accounting for `15 + 2 + 2 = 19` total reported findings vs `18` distinct advisories.

### 3.3 `dnspython==2.8.0` (2 `pip-audit` entries / 2 unique advisories)

| # | Advisory ID | Aliases | Affected Range / Fixed Version | Published / Modified (UTC) | CVSS v3.1 Score / Vector | Root Cause & Trigger Condition | Application Reachability | Rationale |
|---|---|---|---|---|---|---|---|---|
| 17 | `CVE-2026-114605` | `GHSA-45c3-73f7-pv4m` | `<2.9.0`; Fixed: `2.9.0` | `2026-10-22` / `2026-12-11` | `7.5 High` (`AV:N/AC:L/PR:N/UI:N/S:U/C:N/I:N/A:H`) | `dns.name.from_wire_parser()` follows DNS compression pointer chains without a hop limit; crafted DNS wire messages cause excessive CPU (DoS). | `NOT REACHABLE IN CURRENT APPLICATION` | `dnspython` is only present for `email-validator==2.3.0`. Pydantic's `EmailStr` calls `email_validator.validate_email(..., check_deliverability=False)`, performing zero DNS queries. Outbound SSRF DNS resolution uses stdlib `socket.getaddrinfo()`. |
| 18 | `CVE-2026-128089` | `GHSA-vvf4-9x63-8xvv` | `<2.9.2`; Fixed: `2.9.2` | `2026-11-13` / `2026-12-08` | `7.5 High` (`AV:N/AC:L/PR:N/UI:N/S:U/C:N/I:N/A:H`) | `from_text()` parser for `WKS` records does not validate service numbers in `[0, 65535]`, causing unbounded bitmap allocation (CPU/memory exhaustion) on attacker-controlled zone files. | `NOT REACHABLE IN CURRENT APPLICATION` | Application never parses DNS zone files or calls `dns.rdata.from_text()`. |

---

## 4. Application Reachability Analysis

### 4.1 `PyJWT` (`backend/app/core/security.py`, `backend/app/api/v1/deps.py`, `backend/app/api/v1/auth.py`, `backend/app/main.py`)
- **Exact Usage:**
  - `backend/app/core/security.py:4`: `import jwt`
  - `backend/app/core/security.py:11-12`: `ALGORITHM = "HS256"`, `ACCESS_TOKEN_MINUTES = 30`
  - `backend/app/core/security.py:23-25`: `create_access_token(user_id: UUID)` calls `jwt.encode({"sub": str(user_id), "exp": expires_at}, get_settings().jwt_secret, ALGORITHM)`.
  - `backend/app/core/security.py:28-37`: `decode_access_token(token: str)` calls:
    ```python
    payload = jwt.decode(token, get_settings().jwt_secret, algorithms=[ALGORITHM])
    return UUID(payload["sub"])
    ```
    catching only `(jwt.InvalidTokenError, KeyError, ValueError)`.
  - `backend/app/api/v1/deps.py:19-26`: `get_current_user` extracts bearer credentials via `HTTPBearer(auto_error=False)`, passes `credentials.credentials` to `decode_access_token`, and checks `db.get(User, user_id)` and `user.is_active`.
  - `backend/app/api/v1/auth.py:13-38`: exposes `/auth/register`, `/auth/login`, `/auth/me`. There is no `/logout`, refresh-token table, or raw-token hash blocklist.
  - `backend/app/main.py:16-22`: refuses startup in `app_env == "production"` if `jwt_secret == "development-only-change-me"`.
- **Empirical Verification of `PYSEC-2026-4142` (`RecursionError`):**
  - Testing `jwt.decode(tok, "secret", algorithms=["HS256"])` directly in `.venv` (`PyJWT 2.13.0`, `Python 3.14.6`):
    - `depth=10,000` (`26,675` token chars): raises `jwt.DecodeError` (caught by `decode_access_token`).
    - `depth=30,000` (`80,008` token chars): raises uncaught `RecursionError: Stack overflow (used 2912 kB) while decoding a JSON array`.
  - HTTP ingress constraint observed in `.venv`: `h11._connection.DEFAULT_MAX_INCOMPLETE_EVENT_SIZE == 16384` (16 KiB). Default `h11` rejects an 80 KB `Authorization: Bearer ...` header prior to FastAPI routing, though `uvicorn[standard]` can run `httptools` or a reverse proxy / custom `--h11-max-incomplete-event-size` may accept larger headers. Hence `PYSEC-2026-4142` is **`POTENTIALLY REACHABLE`** (`decode_access_token()` lacks a guard and `jwt.decode` fails with `RecursionError` if reached).
- **Non-Reachable Surfaces:** Zero occurrences of `PyJWK`, `PyJWKSet`, `PyJWKClient`, `options=`, `verify_signature=False`, `RSA`/`EC`/`OKP`/`EdDSA` keys, or `cryptography` anywhere in `backend/app/` or `.venv`. Note: `redis==6.4.0` declares `pyjwt>=2.9.0; extra == 'jwt'`, which is not requested (`celery[redis]`) and unused (`backend/app/core/health.py` and `backend/app/events/dispatcher.py` use standard `redis.Redis.from_url` / exceptions only).

### 4.2 `certifi` (`backend/app/execution/transport.py`, `backend/app/execution/engine.py`, `backend/app/notifications/email.py`)
- **Outbound HTTP Monitoring (`CONFIRMED REACHABLE`):**
  - `backend/app/execution/engine.py:297-305` loops up to `MAX_REDIRECTS + 1` hops, calls `validate_destination(current_url)`, constructs `PinnedAsyncTransport(destination.hostname, destination.address)`, and connects with `httpx.AsyncClient(transport=transport, follow_redirects=False, timeout=timeout, trust_env=False)`.
  - `backend/app/execution/transport.py:50-59` configures `httpcore.AsyncConnectionPool(ssl_context=create_ssl_context(verify=True, cert=None, trust_env=False), ...)`.
  - Inspection of `httpx._config.create_ssl_context` in `.venv` (`httpx==0.28.1`) confirms that when `verify is True` and `trust_env=False`, line `ctx = ssl.create_default_context(cafile=certifi.where())` is unconditionally executed.
  - Because `validate_destination()` admits any public HTTPS host/redirect target, monitored endpoints chaining to `emSign ECC Root CA - G3` trust `certifi==2026.7.22`'s store on every HTTPS check.
- **Notification Email (`NOT AFFECTED`):** `backend/app/notifications/email.py:126` calls Python stdlib `ssl.create_default_context()` (OS trust store), not `certifi`.

### 4.3 `dnspython` (`backend/app/schemas/auth.py`, `backend/app/execution/destination.py`)
- **Email Validation (`NOT REACHABLE IN CURRENT APPLICATION`):**
  - `backend/app/schemas/auth.py:7,13,24` uses Pydantic `EmailStr` on `RegisterRequest`, `LoginRequest`, and `UserResponse`.
  - Inspection of `pydantic.networks.validate_email` (`pydantic==2.13.4`) in `.venv` confirms it always invokes `email_validator.validate_email(email, check_deliverability=False)`.
  - Runtime test in `.venv` confirmed `validate_email("User@Example.COM", check_deliverability=False)` imports only `dns.version` and `dns`, without importing `dns.resolver` / `dns.name` wire parsing or performing network DNS lookups.
- **SSRF / Destination DNS (`NOT REACHABLE IN CURRENT APPLICATION`):**
  - `backend/app/execution/destination.py:45` resolves hostnames via stdlib `socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)`, never `dnspython`.

---

## 5. Package Dependency Trees

Verified via `importlib.metadata` across `.venv` and `backend/pyproject.toml`:

```text
api-monitor-backend==0.1.0 (requires-python >= 3.12)
├── PyJWT<3,>=2.10  ───────────────────────────► PyJWT==2.13.0 (DIRECT)
├── httpx>=0.28,<1  ──► httpx==0.28.1 ──► certifi ──────► certifi==2026.7.22 (TRANSITIVE)
├── httpcore>=1,<2  ──► httpcore==1.0.9 ─► certifi ──────► certifi==2026.7.22 (TRANSITIVE)
└── email-validator>=2.2,<3 ─► email-validator==2.3.0
                                  └── dnspython>=2.0.0 ──► dnspython==2.8.0 (TRANSITIVE)
```

- **Optional / Non-Triggered Edges Observed in `.venv` Metadata:**
  - `redis==6.4.0`: declares `pyjwt>=2.9.0; extra == 'jwt'` (note upstream `redis==8.2.0` bumped this extra to `pyjwt>=2.15.1`).
  - `psycopg==3.3.4`: declares `dnspython>=2.1; extra == "dev"` (not a runtime dependency).
  - `PyJWT==2.13.0`: declares `cryptography>=3.4.0; extra == "crypto"` (not requested, not installed).

---

## 6. Compatibility Matrix

PyPI metadata, Python `3.14.6` / `>=3.12` constraints, upstream release histories, and `pip install --dry-run` resolution were checked across target packages and dependents:

| Package | Current | Advisory-Minimum Patched | Recommended Target | `requires_python` | Python `3.14` Classifier | Dependent Constraints Satisfied | Notes / Behavioral Changes |
|---|---|---|---|---|---|---|---|
| `PyJWT` | `2.13.0` | `2.15.0` *(covers 15/15 advisories incl. `4146` verified via source)* | **`2.15.1`** | `>=3.9` | Yes (`3.9`–`3.15`) | `api-monitor-backend` (`>=2.10,<3`); `redis 6.4.0` extra (`>=2.9.0`) | `2.14.0` tightened compact-JWS Base64URL checks and broke tokens with trailing `=` padding (fixed in `2.15.1`, `#1209`). No change to `jwt.encode`/`jwt.decode` HS256 API. |
| `certifi` | `2026.7.22` | `2026.10.18` *(removes all emSign roots)*; `2026.10.19` *(restores safe roots)* | **`2026.11.20`** | `>=3.7` | Yes (`3.7`–`3.15`) | `httpx 0.28.1` (`certifi`); `httpcore 1.0.9` (`certifi`) | Advisory text explicitly directs `2026.10.19` or later to avoid dropping unaffected emSign roots removed in `2026.10.18`. |
| `dnspython` | `2.8.0` | `2.9.2` *(covers both CVEs; `2.9.0` covers wire only)* | **`2.9.2`** | `>=3.11` | Yes (`3.11`–`3.15`) | `email-validator 2.3.0` (`>=2.0.0`); `backend/pyproject.toml` (`>=3.12`) | Raises `requires-python` from `>=3.10` (`2.8.0`) to `>=3.11`, compatible with `api-monitor-backend` (`>=3.12`) and Python `3.14.6`. |

### Read-Only Dependency Resolution Proof (`pip install --dry-run`)
- Executed: `.\.venv\Scripts\python.exe -m pip install --dry-run --upgrade "PyJWT==2.15.1" "certifi==2026.11.20" "dnspython==2.9.2"` -> `Would install PyJWT-2.15.1 certifi-2026.11.20 dnspython-2.9.2` (zero conflicts).
- Executed: `.\.venv\Scripts\python.exe -m pip install --dry-run --upgrade "PyJWT==2.15.0" "certifi==2026.10.19" "dnspython==2.9.2"` -> `Would install PyJWT-2.15.0 certifi-2026.10.19 dnspython-2.9.2` (zero conflicts).
- Queried `https://api.osv.dev/v1/querybatch` for candidate targets:
  - `PyJWT==2.14.0`: still flags `GHSA-42vr-xj54-vc7v` (`PYSEC-2026-4141`), `GHSA-x33g-cr3x-6449` (`PYSEC-2026-4183`).
  - `PyJWT==2.15.0` & `PyJWT==2.15.1`: `0` OSV advisories (`[]`).
  - `certifi==2026.10.18`, `2026.10.19`, & `2026.11.20`: `0` OSV advisories (`[]`).
  - `dnspython==2.9.0` & `2.9.1`: still flags `GHSA-vvf4-9x63-8xvv` (`CVE-2026-128089`).
  - `dnspython==2.9.2`: `0` OSV advisories (`[]`).

---

## 7. Proposed Safe Versions and Upgrade Sequence

Validation status is explicitly separated below:

| Package | Advisory-Confirmed Fixed Version | Package-Manager-Compatible Version (Dry-Run Verified) | Application-Tested Version | Recommended `pyproject.toml` Policy |
|---|---|---|---|---|
| `PyJWT` | `>=2.15.0` (source-verified incl. `4146`); `2.15.1` recommended for Base64URL padding compat | `2.15.1` (`2.15.0` also dry-run clean) | **None yet** (not installed/tested in read-only audit) | Raise floor to `"PyJWT>=2.15.1,<3"` (currently `"PyJWT>=2.10,<3"`) |
| `certifi` | `>=2026.10.18` (advisory recommends `>=2026.10.19`) | `2026.11.20` (`2026.10.19` also dry-run clean) | **None yet** | Do not add as a synthetic direct app import unless establishing a lockfile/constraints file; enforce minimum `certifi>=2026.10.19` (target `2026.11.20`) in `.venv`, container builds, and any future lockfile |
| `dnspython` | `>=2.9.2` | `2.9.2` | **None yet** | Keep transitive via `email-validator>=2.2,<3`; enforce minimum `dnspython>=2.9.2` in `.venv`, container builds, and any future lockfile |

### Safest Execution Sequence (When Remediation Phase Is Authorized)
1. **Priority 1 (`certifi` -> `2026.11.20`):** Eliminates the only `CONFIRMED REACHABLE` advisory (`PYSEC-2026-4320`). Verify `certifi.where()` loads and HTTPS probing via `PinnedAsyncTransport` passes without regressions on valid TLS chains.
2. **Priority 2 (`PyJWT` -> `2.15.1`):** Tighten `backend/pyproject.toml` from `"PyJWT>=2.10,<3"` to `"PyJWT>=2.15.1,<3"` and upgrade `.venv` (`pip install --upgrade "PyJWT>=2.15.1,<3"`). Eliminates `POTENTIALLY REACHABLE` `PYSEC-2026-4142` (`RecursionError` DoS), `PYSEC-2026-4147`, and all 13 remaining `PyJWT` advisories without the `2.14.0`/`2.15.0` `=` padding break.
3. **Priority 3 (`dnspython` -> `2.9.2`):** Upgrade `.venv` (`pip install --upgrade "dnspython>=2.9.2"`). Eliminates both `dnspython` advisories as defense-in-depth should `check_deliverability=True` or DNS parsing ever be introduced.
4. **Re-audit & Reproducibility Check:** Re-run `pip-audit` against frozen `.venv` (expect `0` known vulnerabilities across all packages) and `ruff check`, followed by the regression test plan in Section 9.

---

## 8. Required Code Changes

- **Mandatory code changes for package upgrades:** **None.**
  - `PyJWT 2.15.1` preserves `jwt.encode(payload, key, algorithm)` and `jwt.decode(token, key, algorithms=[...])` signatures, exception hierarchy (`jwt.InvalidTokenError`), and `HS256` behavior verified in Context7 (`/jpadilla/pyjwt` `--tag 2.15.1`) and upstream changelog.
  - `certifi 2026.11.20` preserves `certifi.where()` consumed by `httpx._config.create_ssl_context`.
  - `dnspython 2.9.2` preserves `dnspython>=2.0.0` APIs used by `email-validator==2.3.0`.
- **Optional defense-in-depth improvement (not required by dependency upgrade):** `backend/app/core/security.py:32` currently catches `(jwt.InvalidTokenError, KeyError, ValueError)`. Adding `RecursionError` (or upgrading to `PyJWT>=2.15.1`, which converts header/payload `RecursionError` into `jwt.DecodeError`, a subclass of `jwt.InvalidTokenError`) ensures `decode_access_token()` never leaks an unhandled 500 on malformed deeply nested tokens.

---

## 9. Regression Test Plan

Codebase search across `backend/tests/` revealed an **existing test gap**: zero dedicated unit/integration tests directly exercise `/api/v1/auth/*`, `decode_access_token()`, `EmailStr` validation, or `certifi`-backed TLS verification.

| Test Category | Existing Suites (Verify Unchanged Behavior) | New Targeted Tests Recommended After Upgrade | PostgreSQL Required? |
|---|---|---|---|
| **Authentication / `PyJWT`** | `backend/tests/test_tenant_isolation.py`, `backend/tests/test_dashboard_projection.py`, `backend/tests/test_phase_b_monitoring_intelligence.py` (exercise `create_access_token` + `get_current_user`) | Unit tests for `create_access_token()` / `decode_access_token()` (valid token round-trip, expired `exp`, wrong secret, wrong `alg=none`/asymmetric rejection, deeply nested `30,000`-level header returning HTTP 401 `DecodeError` rather than `RecursionError`, canonical vs `!!!!`-suffixed token signature rejection -> 401, optional `=` padding tolerance) + FastAPI `/auth/register`, `/auth/login`, `/auth/me` flow | **No** for `core/security.py` unit tests; **Yes** (isolated schema on port `5434` via `conftest.py`) for `/auth/*` & `test_tenant_isolation.py` |
| **HTTP / TLS / `certifi`** | `backend/tests/test_destination_security.py`, `backend/tests/test_execution_streaming.py`, `backend/tests/test_worker_reliability.py` | Unit test verifying `PinnedAsyncTransport.__init__` creates an `ssl.SSLContext` via `create_ssl_context(verify=True, trust_env=False)` with `certifi.where()` readable and non-empty (`cert_store_stats()`), and rejects untrusted/self-signed certs over mocked/loopback TLS handshake without weakening `verify=True` | **No** |
| **Email Validation / `dnspython`** | None | Unit test instantiating `RegisterRequest` / `LoginRequest` (`backend/app/schemas/auth.py`) with valid and invalid email addresses, verifying Pydantic succeeds offline without invoking DNS network queries (`check_deliverability=False`) | **No** |
| **Audit & Static Checks** | `ruff check`, `pip-audit` | Re-run `pip-audit --no-deps` on `.venv` freeze -> assert `0` vulnerabilities | **No** |

---

## 10. Risk Ranking and Priority

| Priority | Package | Reachability | Effective Risk Justification |
|---|---|---|---|
| **1 (Highest)** | `certifi` (`2026.7.22` -> `2026.11.20`) | `CONFIRMED REACHABLE` | Only vulnerable component executed on live untrusted external I/O paths (every HTTPS monitor probe uses `certifi.where()`). Although MITM requires compromised eMudhra intermediate key possession, upgrading eliminates real CA-trust exposure immediately. |
| **2 (Medium)** | `PyJWT` (`2.13.0` -> `2.15.1`) | `POTENTIALLY REACHABLE` (`4142`, `4147`); 13 others `NOT REACHABLE` | `PYSEC-2026-4142` (`RecursionError` on `jwt.decode`) is an unpatched library defect on the active decode path, mitigated in default HTTP mode by `h11`'s `16,384`-byte header limit. Remaining high/critical advisories (`4143`–`4145`, `4149`–`4151`, `4183`, `GHSA-pxh4`) require unused JWKS/asymmetric/`verify_signature=False`/`cryptography` features. |
| **3 (Low)** | `dnspython` (`2.8.0` -> `2.9.2`) | `NOT REACHABLE IN CURRENT APPLICATION` | Neither DNS wire parsing (`from_wire_parser`) nor zone-file `WKS` text parsing (`from_text`) is called because Pydantic enforces `check_deliverability=False` and SSRF DNS uses `socket.getaddrinfo()`. Upgrade serves purely as hygiene and future-proofing. |

---

## 11. Sources and Verification Dates

All external advisory and metadata checks were retrieved directly on **2026-12-12**:
- Local `.venv` audit via `C:\Users\Evaan\.local\share\security-tools-venv\Scripts\pip-audit.exe --no-deps --format json --desc`
- OSV REST API (`https://api.osv.dev/v1/querybatch`, `https://api.osv.dev/v1/vulns/<ID>`) for all 18 unique advisory records and candidate versions
- PyPI JSON API (`https://pypi.org/pypi/{PyJWT,certifi,dnspython,email-validator,httpx,httpcore,redis,psycopg}/json`)
- Upstream GitHub releases, commits, and raw tags via `https://api.github.com` / `https://raw.githubusercontent.com` (`jpadilla/pyjwt` `2.13.0..2.15.1`, commit `0c87c8c8`; `certifi/python-certifi` `2026.07.22..2026.11.20`; `rthalley/dnspython` `v2.7.0..v2.9.2`)
- Context7 CLI (`npx -y ctx7@latest docs /jpadilla/pyjwt ... --tag 2.15.1`)
- Direct source inspection in `backend/app/`, `backend/pyproject.toml`, `backend/tests/`, and `.venv` site-packages (`email_validator`, `pydantic.networks`, `httpx._config`, `h11._connection`, `jwt`).

---

## 12. Skills Used and Their Contribution

The following installed skills from `C:\Users\Evaan\.agents\skills\` were read and applied:
- `supply-chain-risk-auditor`: Guided registry/manifest/lockfile verification, direct reverse-dependency tracing, avoiding guessed advisory/version claims, and separating measured evidence from coverage limits (note: its `uv run scripts/collect.py` helper was skipped because `uv` is not installed).
- `investigate-first`: Enforced empirical root-cause proof before planning—leading directly to testing `PYSEC-2026-4142` recursion thresholds in Python `3.14.6`, checking `pydantic.networks.validate_email(check_deliverability=False)`, checking `httpx.create_ssl_context`, and inspecting upstream commit `0c87c8c8` to resolve `PYSEC-2026-4146`'s empty `fix_versions`.
- `find-docs`: Used Context7 CLI (`npx -y ctx7@latest`) to verify `PyJWT 2.15.1` `jwt.decode`/`jwt.encode` behavior against current official docs.
- `modern-python`: Verified `pyproject.toml` dependency group structure, `requires-python` alignment, and absence of lockfiles.
- `verify-and-stop`: Bounded verification strictly to read-only evidence collection, dry-run compatibility resolution, and halting once proof was complete.

---

## 13. Tools Unavailable / Blocked

- **CodeRabbit MCP (`coderabbit_coderabbit:connection_status`):** Unavailable — returned `oauth2: "invalid_grant" "Reconnect CodeRabbit."`. Not retried.
- **`uv` CLI:** Not installed (`Get-Command uv` absent), so `uv pip compile` and `supply-chain-risk-auditor/scripts/collect.py` could not run; compatibility was verified instead via `.venv\Scripts\python.exe -m pip install --dry-run` and direct PyPI/OSV API queries.

---

## 14. Git and Workspace Preservation Verification

- No source files, tests, `pyproject.toml`, `.env`, lockfiles, `.venv` packages, PostgreSQL instances (`5432`, `5433`, `5434`), Redis/Celery/Docker services, or Git index entries were modified or staged.
- Only `docs/PHASE_F1_5_DEPENDENCY_SECURITY_INVESTIGATION.md` was created for this deliverable.
- Temporary audit files in `$env:TEMP` (`f1_5_freeze.txt`, `f1_5_osv_pypi.txt`, `f1_5_osv_digest.txt`) were removed.

---

## 15. Explicit Unresolved Questions

1. **Production/Deployment Pinning Mechanism:** Neither `backend/` nor `.venv` has a backend lockfile (`uv.lock` or `backend/requirements.txt`), while repo root `requirements.txt` contains an unrelated Django dependency list. How staging/production container images pin exact versions (`certifi`, `dnspython`) is outside what repository manifests currently specify.
2. **Ingress Header Limits in Deployment:** Default `h11` enforces `16,384` bytes (`DEFAULT_MAX_INCOMPLETE_EVENT_SIZE`), which blocks an ~80 KB `Authorization: Bearer ...` header from triggering `PYSEC-2026-4142`. Whether production runs `uvicorn[standard]` (`httptools`) or an upstream reverse proxy with a header-size limit >= 80 KB has not been tested in live deployment config.
3. **Runtime Execution Against Upgraded Wheels:** Because `.venv` was kept untouched, actual pytest execution with `PyJWT==2.15.1`, `certifi==2026.11.20`, and `dnspython==2.9.2` remains deferred to the remediation phase.

---

## 16. Final Verdict

**READY FOR TARGETED REMEDIATION**

All 19 reported `pip-audit` entries (18 unique vulnerabilities) are fully verified, reachability is established from source inspection and runtime checks, zero source-code API incompatibilities exist, and a clean upgrade path (`PyJWT==2.15.1`, `certifi==2026.11.20`, `dnspython==2.9.2`) resolves all advisories in `pip install --dry-run` against Python `3.14.6`.
