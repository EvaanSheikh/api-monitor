# Phase F.1.5.1 — Controlled Dependency Security Remediation Report

**Project:** PulseWatch / API Monitoring SaaS  
**Repository:** `C:\Users\Evaan\OneDrive\Desktop\api-monitor`  
**Date:** 2026-12-13  
**Git Branch / HEAD:** `main` / `1c5f57d049861b4914c7d41510ad4fe9f6770dfe`  
**Final Verdict:** **COMPLETE**

---

## 1. Executive Summary

Implemented the three approved dependency security updates in `C:\Users\Evaan\OneDrive\Desktop\api-monitor\.venv` (`Python 3.14.6`, `pip 26.1.2`), tightened authoritative version floors in [pyproject.toml](file:///C:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/pyproject.toml), added a focused database-independent regression suite in [test_dependency_security_regression.py](file:///C:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/tests/test_dependency_security_regression.py), and verified all static, dependency-audit, and behavioral checks.

### Separated Verification Claims (Not Conflated)
1. **Packages installed successfully:** `pip install --no-deps --upgrade` installed `certifi==2026.11.20`, `PyJWT==2.15.1`, and `dnspython==2.9.2` cleanly; `pip freeze` diff before vs. after confirmed **only** those three packages changed (`0` unrelated package upgrades).
2. **Dependency resolver verified compatibility:** `pip check` exited `0` (`No broken requirements found.`), complementing the pre-upgrade `--dry-run` resolution against `Python 3.14.6` and `backend/pyproject.toml`.
3. **Application tests passed (DB-independent scope):** `87 passed, 1 warning in 17.56s` across `test_dependency_security_regression.py` (`9` new tests), `test_destination_security.py` (`25`), `test_execution_streaming.py` (`47`), and `test_worker_reliability.py` (`6`), plus clean `ruff check --no-cache backend` and `compileall`. Database-dependent tests (`171` tests) were intentionally excluded per Section 7 database prohibitions.
4. **Security behavior independently verified:** Before-vs.-after checks confirmed `emSign ECC Root CA - G3` removal from `certifi.where()`, rejection of untrusted/expired/hostname-mismatched certificates over `PinnedAsyncTransport`, elimination of `PYSEC-2026-4142` (`RecursionError` on `30,000`-deep headers -> HTTP `401`), rejection of `!!!!` non-canonical signatures (`PYSEC-2026-4147` -> HTTP `401`), preservation of trailing `=` Base64URL padding, zero DNS lookups during `EmailStr` validation, and `pip-audit` dropping from `19` baseline entries to **`No known vulnerabilities found` (exit `0`)**.

---

## 2. Before-and-After Dependency Versions

| Package | Before (`.venv`) | Target Approved | After (`.venv`) | Unrelated Packages Changed |
|---|---:|---:|---:|---|
| `certifi` | `2026.7.22` | `2026.11.20` | **`2026.11.20`** | None |
| `PyJWT` | `2.13.0` | `2.15.1` | **`2.15.1`** | None |
| `dnspython` | `2.8.0` | `2.9.2` | **`2.9.2`** | None |

Verified via PowerShell `Compare-Object` between pre-upgrade and post-upgrade `pip freeze --exclude-editable` snapshots (`6` lines differing total: exact `3` old vs. `3` new versions).

---

## 3. Exact Dependency Declaration Changes

Authoritative backend manifest: [pyproject.toml](file:///C:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/pyproject.toml#L6-L20) (`requires-python = ">=3.12"`).

`git diff backend/pyproject.toml` (only target floors added/updated; `numpy>=1.26,<3` and `scikit-learn>=1.4,<2` were already part of pre-existing tracked modifications):
```diff
   "alembic>=1.16,<2",
   "celery[redis]>=5.5,<6",
+  "certifi>=2026.11.20",
+  "dnspython>=2.9.2,<3",
   "email-validator>=2.2,<3",
   "fastapi>=0.115,<1",
   "httpx>=0.28,<1",
   "httpcore>=1,<2",
   "numpy>=1.26,<3",
   "pwdlib[argon2]>=0.2,<1",
-  "PyJWT>=2.10,<3",
+  "PyJWT>=2.15.1,<3",
```

- **`certifi>=2026.11.20`:** Uses CalVer lower-bound floor (omitting an artificial `<3` SemVer cap because `certifi` versions by `YYYY.MM.DD`) so fresh installs cannot resolve `certifi < 2026.11.20`.
- **`PyJWT>=2.15.1,<3`:** Raises the previous `>=2.10,<3` floor to exclude `<=2.15.0` (both vulnerable releases and the `2.14.0`/`2.15.0` trailing-`=` padding regression).
- **`dnspython>=2.9.2,<3`:** Pins an explicit security floor above `2.8.0`–`2.9.1` so `email-validator>=2.2,<3` (`dnspython>=2.0.0`) cannot resolve a vulnerable `dnspython` release in future installs.

---

## 4. Lockfile Status and Rationale

- **Repository Root `requirements.txt`:** Inspected (`Django==6.0.6`, `djangorestframework==3.17.1`, `psycopg2-binary==2.9.12`, `python-dotenv==1.2.2`, `sqlparse==0.5.5`, `tzdata==2026.2`). Per [prototype-migration.md](file:///C:/Users/Evaan/OneDrive/Desktop/api-monitor/docs/prototype-migration.md#L17), root `requirements.txt` belongs solely to the retired read-only Django prototype and was left **untouched**.
- **Backend Lockfiles:** None exist in the repository (`uv.lock`, `poetry.lock`, `backend/requirements*.txt`, and `.python-version` are absent; `uv` is not installed). Per Section 5 Step D ("Do not create a new lockfile without an established project requirement"), no synthetic lockfile was generated; this remains a documented reproducibility limitation in Section 17.

---

## 5. Advisory Remediation Results

All `19` baseline `pip-audit` advisory entries (`18` unique vulnerabilities across `certifi`, `PyJWT`, and `dnspython`) are resolved:

| Package | Baseline (`pip-audit` pre-upgrade) | Post-Remediation (`pip-audit`) | Notes |
|---|---|---|---|
| `certifi` | `2` entries (`PYSEC-2026-4320` x2 / `CVE-2026-144304` / `GHSA-6q48-6c7w-9gw2`) | `0` advisories | Fixed in `>=2026.10.18`; `2026.11.20` preserves unaffected emSign roots restored in `2026.10.19`. |
| `PyJWT` | `15` entries (`PYSEC-2026-4140..4152`, `PYSEC-2026-4183`, `GHSA-pxh4-856f-4h89`) | `0` advisories | Fixed in `2.15.1` (including `PYSEC-2026-4146` whose fix commit `0c87c8c8` shipped in `2.14.0`). |
| `dnspython` | `2` entries (`CVE-2026-114605`, `CVE-2026-128089`) | `0` advisories | Fixed in `2.9.0` and `2.9.2`, respectively. |
| All other `65` packages | `0` advisories | `0` advisories | Unchanged. |

---

## 6. Certifi CA-Bundle Verification

Direct inspection of `certifi.where()` (`C:\Users\Evaan\OneDrive\Desktop\api-monitor\.venv\Lib\site-packages\certifi\cacert.pem`) before vs. after upgrading:

- **Before (`certifi 2026.07.22`):** `121` X.509 CA certificates (`cert_store_stats: {'x509': 121, 'crl': 0, 'x509_ca': 121}`), containing all four emSign roots (`emSign Root CA - G1`, **`emSign ECC Root CA - G3`**, `emSign Root CA - C1`, `emSign ECC Root CA - C3`).
- **After (`certifi 2026.11.20`):** `113` X.509 CA certificates (`cert_store_stats: {'x509': 113, 'crl': 0, 'x509_ca': 113}`). **`emSign ECC Root CA - G3` is absent**, while unaffected `emSign Root CA - G1` remains present.
- **Transport SSL Invariants:** `PinnedAsyncTransport` retains `ssl.CERT_REQUIRED` (`verify_mode == 2`), `check_hostname == True`, and `trust_env=False` (verified to ignore `SSL_CERT_FILE` env overrides in `test_certifi_bundle_updated_and_emsign_g3_removed`).

---

## 7. PyJWT Authentication Regression Results

Empirical before-vs.-after runtime checks and automated regression coverage (`test_dependency_security_regression.py`):

| Check | Before (`PyJWT 2.13.0`) | After (`PyJWT 2.15.1`) |
|---|---|---|
| `create_access_token()` / `decode_access_token()` HS256 round-trip | Passed (`UUID` match) | Passed (`UUID` match, `exp` bounded by `ACCESS_TOKEN_MINUTES`) |
| Wrong secret / invalid signature / expired token / malformed string | Rejected (`401`) | Rejected (`401`) |
| `alg=none` / `RS256` token / missing or invalid `sub` claim | Rejected (`401`) | Rejected (`401`) |
| Deeply nested `30,000`-`[` header (`80,008` chars, `PYSEC-2026-4142`) | **Uncaught `RecursionError`** | **Safely rejected as HTTP `401` (`DecodeError`)** |
| Non-canonical `!!!!` signature suffix (`PYSEC-2026-4147`) | **Accepted (`UUID` returned)** | **Rejected (`401`)** |
| Valid trailing `=` Base64URL padding (`PyJWT` `#1209`) | Accepted (`UUID` returned) | **Preserved / accepted (`UUID` returned)** |
| Protected FastAPI routes (`/api/v1/auth/me`, `/api/v1/workspaces`) + inactive user + `require_workspace_member` (`404`) | Not previously unit-tested without DB | **Covered & passed (mocked `get_db`)** |

---

## 8. dnspython / Email Validation Regression Results

- Verified `dns.__version__ == "2.9.2"`.
- Verified `RegisterRequest` and `LoginRequest` (`backend/app/schemas/auth.py`) normalize valid emails, accept internationalized domains (`user@bücher.example`), reject malformed addresses (`ValidationError` / HTTP `422`), and execute `/api/v1/auth/register` cleanly with mocked DB without invoking `dns.resolver.resolve` or `dns.resolver.Resolver.resolve`.
- Confirmed `backend/app/execution/destination.py` continues using stdlib `socket.getaddrinfo()`.

---

## 9. HTTPX / TLS / Streaming Regression Results

- Generated an ephemeral RSA-2048 CA and leaf certificates in `tmp_path` via `OpenSSL 3.5.7` (`test_pinned_transport_tls_verification_behavior`) and verified live loopback TLS handshakes over `PinnedAsyncTransport` + `httpx.AsyncClient(follow_redirects=False, trust_env=False)`:
  1. Valid leaf cert matching SNI `api.example.test` with trusted CA -> HTTP `200 ok`.
  2. Untrusted private CA cert evaluated against real `certifi 2026.11.20` store -> rejected (`httpx.ConnectError: CERTIFICATE_VERIFY_FAILED`).
  3. Expired leaf cert signed by trusted CA -> rejected (`httpx.ConnectError` matching `expired`).
  4. Wrong-SAN (`wrong.example.test`) leaf cert signed by trusted CA -> rejected (`httpx.ConnectError` matching `Hostname mismatch`).
- Preserved all SSRF, redirect validation, pinned-IP transport, bounded streaming, and decompression security behaviors (`test_destination_security.py` + `test_execution_streaming.py` + `test_worker_reliability.py`).

---

## 10. Test Commands and Exact Results

1. **Pre-upgrade DB-independent suite:**
   `.\.venv\Scripts\python.exe -m pytest -p no:cacheprovider -q backend/tests/test_destination_security.py backend/tests/test_execution_streaming.py backend/tests/test_worker_reliability.py`
   -> **`78 passed in 30.93s`** (`EXIT=0`).
2. **Post-upgrade DB-independent suite (including new regression tests):**
   `.\.venv\Scripts\python.exe -m pytest -p no:cacheprovider -v backend/tests/test_dependency_security_regression.py backend/tests/test_destination_security.py backend/tests/test_execution_streaming.py backend/tests/test_worker_reliability.py`
   -> **`87 passed, 1 warning in 17.56s`** (`EXIT=0`).
   - Breakdown: `9` passed in `test_dependency_security_regression.py`, `25` passed in `test_destination_security.py`, `47` passed in `test_execution_streaming.py`, `6` passed in `test_worker_reliability.py`.
   - Single warning: pre-existing `StarletteDeprecationWarning` from `fastapi/testclient.py:1` (`Using httpx with starlette.testclient is deprecated; install httpx2 instead`).
3. **Database-dependent tests (NOT run per Section 7 prohibition):** `test_dashboard_projection.py`, `test_incident_lifecycle.py`, `test_outbox_reliability.py`, `test_phase_b_monitoring_intelligence.py`, `test_phase_d_operational.py`, `test_tenant_isolation.py`, `test_test_isolation_safety.py`.

---

## 11. Ruff, Syntax, and `pip check` Results

- **Ruff (`backend`):** `.\.venv\Scripts\python.exe -m ruff check --no-cache backend` -> **`All checks passed!`** (`EXIT=0`).
- **Python bytecode compilation:** `.\.venv\Scripts\python.exe -m compileall -q backend/app backend/tests` -> **`EXIT=0`**.
- **Dependency consistency:** `.\.venv\Scripts\python.exe -m pip check` -> **`No broken requirements found.`** (`EXIT=0`).

---

## 12. Final `pip-audit` Output and Comparison with Phase F.1.5

| Metric | Phase F.1.5 / Pre-Upgrade Baseline | Post-Remediation Final Run |
|---|---:|---:|
| Command | `pip-audit.exe -r $env:TEMP\f1_5_1_freeze_before.txt --no-deps` | `pip-audit.exe -r $env:TEMP\f1_5_1_freeze_after.txt --no-deps` |
| Exit Code | `1` | **`0`** |
| Summary Output | `Found 19 known vulnerabilities in 3 packages` | **`No known vulnerabilities found`** |
| `certifi` advisories | `2` (`PYSEC-2026-4320` x2 on `2026.7.22`) | **`0`** (`2026.11.20`) |
| `PyJWT` advisories | `15` (`PYSEC-2026-4140..4152`, `4183`, `GHSA-pxh4-856f-4h89` on `2.13.0`) | **`0`** (`2.15.1`) |
| `dnspython` advisories | `2` (`CVE-2026-114605`, `CVE-2026-128089` on `2.8.0`) | **`0`** (`2.9.2`) |
| Other `65` packages | `0` | **`0`** |

*(Temporary freeze files in `$env:TEMP` were deleted immediately after verification.)*

---

## 13. Newly Discovered Issues / Observations

- **No production defects discovered.** Two minor environmental observations occurred during tooling/test setup:
  1. Refreshing editable `api-monitor-backend` `.dist-info` metadata via `pip install --no-deps --no-build-isolation -e ./backend` exited `2` (`BackendUnavailable: Cannot import 'setuptools.build_meta'`) because `setuptools` is absent in `.venv`; `backend/pyproject.toml` itself carries the updated version constraints for any fresh environment install, and `setuptools` was intentionally not installed to keep `.venv` free of unapproved package additions.
  2. During initial authoring of `test_dependency_security_regression.py`, Python 3.14 / OpenSSL 3.5 strict X.509 checking (`VERIFY_X509_STRICT`) rejected the test-only local Root CA until `basicConstraints=critical,CA:TRUE`, `keyUsage=critical,keyCertSign,cRLSign`, and `unique_subject = no` were added to the test PKI helper.

---

## 14. Skills Actually Used

| Skill | Path | Contribution |
|---|---|---|
| `investigate-first` | `C:\Users\Evaan\.agents\skills\investigate-first\SKILL.md` | Verified root `requirements.txt` ownership via `docs/prototype-migration.md`, classified all `10` test files by DB dependency (`0` vs. non-zero DB refs) before running tests, and diagnosed the OpenSSL 3.5 CA extension error before editing the test helper. |
| `post-patch-validation` | `C:\Users\Evaan\.agents\skills\post-patch-validation\SKILL.md` | Guided capturing vulnerable-base vs. patched observations (`emSign ECC Root CA - G3` present -> absent; `RecursionError` & `!!!!` accepted -> `401` rejected; control valid cert/token preserved). |
| `safe-refactor` | `C:\Users\Evaan\.agents\skills\safe-refactor\SKILL.md` | Kept changes strictly inside [pyproject.toml](file:///C:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/pyproject.toml), target wheel upgrades (`--no-deps`), and isolated new tests without touching unrelated files or production code. |
| `sharp-edges` | `C:\Users\Evaan\.agents\skills\sharp-edges\SKILL.md` | Reinforced checks on `algorithms=["HS256"]` enforcement, `alg=none` rejection, `verify_mode=CERT_REQUIRED`, `check_hostname=True`, and `trust_env=False`. |
| `modern-python` | `C:\Users\Evaan\.agents\skills\modern-python\SKILL.md` | Guided inspection of `backend/pyproject.toml` metadata, `requires-python`, and lockfile status. |
| `verify-and-stop` | `C:\Users\Evaan\.agents\skills\verify-and-stop\SKILL.md` | Scoped verification strictly to DB-independent regression suites, Ruff, `compileall`, `pip check`, and `pip-audit`, halting without expanding into DB/Phase F.1.6 work. |

*(Context from `supply-chain-risk-auditor` and `find-docs` carried over from Phase F.1.5.)*

---

## 15. Tools Unavailable or Blocked

- **`uv` CLI:** Not installed on host (`Get-Command uv` absent).
- **PostgreSQL ports `5432`, `5433`, `5434` / Redis / Celery / Docker:** Intentionally not accessed or altered per Section 7 restrictions.
- **OpenSSL CLI (`C:\Program Files\Git\usr\bin\openssl.exe`):** Found and used read-only into pytest `tmp_path` (`OpenSSL 3.5.7 9 Jun 2026`).

---

## 16. Exact Git Delta and Preservation Evidence

- **Branch / HEAD:** `main` / `1c5f57d049861b4914c7d41510ad4fe9f6770dfe` (unchanged).
- **Staged files:** `0` (`git diff --cached --name-only` empty).
- **Exact files created or modified by Phase F.1.5.1:**
  1. Modified: [backend/pyproject.toml](file:///C:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/pyproject.toml) (`+4/-1` lines vs. pre-F.1.5.1 state; only `certifi`, `dnspython`, `PyJWT` floors).
  2. Created: [backend/tests/test_dependency_security_regression.py](file:///C:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/tests/test_dependency_security_regression.py) (`9` DB-independent regression tests).
  3. Created: [docs/PHASE_F1_5_1_DEPENDENCY_REMEDIATION.md](file:///C:/Users/Evaan/OneDrive/Desktop/api-monitor/docs/PHASE_F1_5_1_DEPENDENCY_REMEDIATION.md) (this report).
- All prior working-tree changes, untracked files, `.env` files, and legacy `requirements.txt` remain preserved untouched.

---

## 17. Remaining Risks and Limitations

1. **No Authoritative Backend Lockfile:** Because `backend/` uses `pyproject.toml` ranges without a lockfile (`uv.lock` or `backend/requirements*.txt`), fresh deployments remain deterministic only with respect to the enforced minimum floors (`certifi>=2026.11.20`, `PyJWT>=2.15.1,<3`, `dnspython>=2.9.2,<3`), not exact upper patch hashes, unless a project-standard lockfile/constraints workflow is adopted later.
2. **Database-Dependent Tests Deferred:** `171` PostgreSQL-dependent integration tests were not executed in Phase F.1.5.1 due to Section 7 database prohibitions; full-suite execution against isolated schema test infrastructure (port `5434`) should be run in a subsequent validation phase if desired.
3. **Hypothesis Property Suite & Live Worker Smoke Not Re-Run:** `hypothesis` (`security-tools-venv`) and live Docker/Redis/Celery probes were not re-executed because `engine.py`, `transport.py`, and worker/broker packages (`httpx`, `httpcore`, `celery`, `kombu`, `redis`) were unchanged.
