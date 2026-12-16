# Phase F.4 — Independent Integration and Production-Readiness Verification

**Project:** PulseWatch — API Monitoring SaaS  
**Verification Mode:** Strictly Verification-Only (zero modifications to application code, tests, dependencies, configurations, `.env`, migrations, databases, or running services)  
**Repository:** `C:\Users\Evaan\OneDrive\Desktop\api-monitor`  
**Branch / HEAD:** `codex/pulsewatch-product` @ `1c5f57d049861b4914c7d41510ad4fe9f6770dfe`  
**Verification Verdict:** **FAIL** *(Blocking production readiness due to two confirmed security/availability regressions in Phase F.3 authentication/session controls — cross-IP global email account-lockout DoS [`F4-01`] and single-session `jti` logout fail-open replay under Redis outage [`F4-02`] — plus silent frontend truncation above 50 monitors [`F4-03`], unapplied migration `0007_phase_f3`, and unexecuted live PostgreSQL/Redis/Celery/browser runtime checks.)*

---

## 1. Executive Summary & Overall Verdict

An independent, verification-only audit of the consolidated Phase F.3 changes documented in [PHASE_F3_CONSOLIDATED_REMEDIATION.md](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/docs/PHASE_F3_CONSOLIDATED_REMEDIATION.md) confirms that most supply-chain, SSRF, bounded-streaming, health-endpoint, notification-isolation, RBAC, and static-analysis controls work as designed across **108 non-DB backend tests**, **4 frontend tests**, **Ruff**, **Bandit**, **Semgrep**, **ESLint**, **TypeScript**, **Next.js production build**, **`npm audit`**, and **offline Alembic SQL generation**.

However, independent code inspection and `TestClient` runtime probing uncovered **two genuine security/reliability defects** in Workstream B and **one functional truncation defect** in Workstream F that were masked by Phase F.3's mocked test cases, alongside unexecuted database and multi-process runtime suites:

1. **Confirmed Security Defect (`F4-01` — High/Medium): Global Per-Email Login & Registration Rate Limit Enables Cross-IP Account-Lockout DoS:** Both `login()` ([auth.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/app/api/v1/auth.py#L144-L149)) and `register()` ([auth.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/app/api/v1/auth.py#L100-L106)) key account rate limits solely on normalized `email` rather than `(ip, email)`. Independent `TestClient` execution confirmed that bad attempts from an attacker IP cause legitimate password logins from a separate IP (`203.0.113.50`) to fail with HTTP `429`.
2. **Confirmed Security Defect (`F4-02` — Medium): Single-Session Logout Fails Open Under Redis Outage:** `POST /api/v1/auth/logout` without `all_sessions=true` revokes only the token's `jti` in Redis ([auth.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/app/api/v1/auth.py#L192-L198)) while leaving `User.token_version` unchanged (`1`). Because `is_token_jti_revoked()` fails **open** (`return False`) on `(redis.exceptions.RedisError, OSError)` ([rate_limit.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/app/core/rate_limit.py#L213-L218)), independent `TestClient` verification proved that a logged-out JWT returning `401` while Redis is up becomes valid again (`200 OK` on `/api/v1/auth/me`) upon transient Redis failure or key loss.
3. **Confirmed Functional Defect (`F4-03` — Medium): Frontend Silently Truncates Monitor Lists Beyond 50 Items:** [monitors.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/app/api/v1/monitors.py#L195-L213) enforces bounded pagination (`limit: int = Query(default=50, ge=1, le=100)`), whereas `fetchMonitors()` ([api.ts](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/frontend/app/lib/api.ts#L304-L313)) and [page.tsx](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/frontend/app/page.tsx#L197-L201) request `/monitors` with no query parameters or paging loop. Workspaces with `>50` monitors silently drop items `51+` from the sidebar badge, Overview summary, and Monitors table while `/analytics/summary` reports the full backend total.
4. **Unexecuted Live Verification & Unapplied Migration (`F4-04`):** Migration [0007_phase_f3_security_reliability.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/alembic/versions/0007_phase_f3_security_reliability.py) remains unapplied; **179 PostgreSQL-dependent tests** (`NOT RUN` per database-access restrictions) and live browser/API/Redis/Celery/SMTP runtime execution remain unverified end to end.

Consequently, the honest engineering verdict is **FAIL** for immediate production release until `F4-01`, `F4-02`, and `F4-03` are remediated, `0007_phase_f3` is applied in an authorized migration run, and the PostgreSQL + multi-process runtime suites execute cleanly.

---

## 2. Repository Baseline, Branch, Commit & F.3 Diff Inventory

- **Active Branch:** `codex/pulsewatch-product`
- **HEAD Commit:** `1c5f57d049861b4914c7d41510ad4fe9f6770dfe` (identical to baseline pre-F.3 commit; F.3 made no commits, resets, checkouts, merges, stashes, or staged changes)
- **Staged Files (`git diff --cached --name-only`):** `0`
- **Pre-Report Working Tree (`git status --short`):** `76` total entries (`39` modified tracked `M`, `37` untracked `??`, `0` deleted)
- **Post-Report Working Tree:** `77` entries (`39` modified tracked `M`, `38` untracked `??` — sole addition is this new file `docs/PHASE_F4_INDEPENDENT_VERIFICATION.md`)
- **Diff Summary (`git diff --stat` vs `1c5f57d`):** `39 files changed, 10285 insertions(+), 4471 deletions(-)`

### Modified Tracked Files (`39` entries)
`.env.example`, `.gitignore`, `backend/app/api/v1/analytics.py`, `backend/app/api/v1/auth.py`, `backend/app/api/v1/deps.py`, `backend/app/api/v1/executions.py`, `backend/app/api/v1/incidents.py`, `backend/app/api/v1/monitors.py`, `backend/app/api/v1/router.py`, `backend/app/api/v1/workspaces.py`, `backend/app/core/config.py`, `backend/app/core/security.py`, `backend/app/events/dispatcher.py`, `backend/app/execution/destination.py`, `backend/app/execution/engine.py`, `backend/app/execution/transport.py`, `backend/app/incidents/service.py`, `backend/app/main.py`, `backend/app/models/monitor.py`, `backend/app/models/user.py`, `backend/app/models/workspace.py`, `backend/app/scheduler/service.py`, `backend/app/scheduler/tasks.py`, `backend/app/schemas/auth.py`, `backend/app/schemas/execution.py`, `backend/app/schemas/monitor.py`, `backend/app/schemas/workspace.py`, `backend/app/workers/celery_app.py`, `backend/app/workers/tasks.py`, `backend/pyproject.toml`, `backend/tests/test_destination_security.py`, `docker-compose.yml`, `frontend/app/layout.tsx`, `frontend/app/page.tsx`, `frontend/app/styles.css`, `frontend/next-env.d.ts`, `frontend/package-lock.json`, `frontend/package.json`, `frontend/tsconfig.json`.

### Pre-Existing Untracked Files (`37` entries preserved untouched)
`backend/alembic/versions/0005_outbox_reliability.py`, `backend/alembic/versions/0006_phase_b_monitoring_intelligence.py`, `backend/alembic/versions/0007_phase_f3_security_reliability.py`, `backend/app/adaptive/`, `backend/app/core/health.py`, `backend/app/core/rate_limit.py`, `backend/app/ml/`, `backend/app/notifications/`, `backend/tests/conftest.py`, `backend/tests/test_dashboard_projection.py`, `backend/tests/test_dependency_security_regression.py`, `backend/tests/test_execution_streaming.py`, `backend/tests/test_incident_lifecycle.py`, `backend/tests/test_outbox_reliability.py`, `backend/tests/test_phase_b_monitoring_intelligence.py`, `backend/tests/test_phase_d_operational.py`, `backend/tests/test_phase_f3_security_reliability.py`, `backend/tests/test_tenant_isolation.py`, `backend/tests/test_test_isolation_safety.py`, `backend/tests/test_worker_reliability.py`, `codex_changes.txt`, `docs/PHASE_E_VERIFICATION_AND_GAP_ASSESSMENT.md`, `docs/PHASE_F1_2_DECOMPRESSION_SECURITY_REVIEW.md`, `docs/PHASE_F1_3_DECOMPRESSION_REMEDIATION.md`, `docs/PHASE_F1_5_1_DEPENDENCY_REMEDIATION.md`, `docs/PHASE_F1_5_DEPENDENCY_SECURITY_INVESTIGATION.md`, `docs/PHASE_F1_6_DECOMPRESSION_HARDENING.md`, `docs/PHASE_F2_SECURITY_RELIABILITY_AUDIT.md`, `docs/PHASE_F3_CONSOLIDATED_REMEDIATION.md`, `frontend/AGENTS.md`, `frontend/CLAUDE.md`, `frontend/app/components/`, `frontend/app/lib/`, `frontend/eslint.config.mjs`, `frontend/next.config.ts`, `frontend/tests/`, `reliability-review.zip`.

---

## 3. Environment, Services & Verification Boundaries Observed

Read-only socket and Docker inspection confirmed the host environment state without altering any process or container:

- **PostgreSQL `5432` (Windows Service, PID `6584`):** Listening — **untouched** (prohibited).
- **PostgreSQL `5433`:** Inactive — **untouched** (prohibited corrupted cluster).
- **PostgreSQL `127.0.0.1:5434` (PID `25352`):** Listening — **untouched** (no SQL or test connection performed per verification-only DB boundary).
- **Redis `127.0.0.1:6380` (PID `984`):** Listening (historical test port; default `.env.example` / `config.py` `REDIS_URL` targets `6379`) — **untouched**.
- **Redis `6379`, FastAPI `8000`, Next.js `3000`, Celery Worker / Beat:** **Not listening / not running**.
- **Docker (`docker ps`):** Only `supabase_vector_portfolio` (`unhealthy`, unrelated workspace external container) was running.

All runtime behavioral checks executed strictly against in-process FastAPI `TestClient` with explicit in-memory fakes/mocks (`FakeDb`, `FakeRedis`), never touching PostgreSQL, Redis sockets, filesystem state outside temporary `$env:TEMP` SQL verification files (immediately deleted), or external network destinations.

---

## 4. Master Verification Matrix

Evidence labels follow strict epistemic rules: **`PASS`** (independently executed after F.3 edits with zero mocking of the tested invariant), **`FAIL`** (independently reproduced defect), **`MOCKED`** (passed using mocked DB/Redis/transport doubles), **`STATICALLY VERIFIED`** (inspected source + static tooling only), **`NOT RUN`** (excluded by F.4 DB/service boundaries), **`BLOCKED`** (cannot complete without authorized infrastructure).

| Category / Check | Exact Command / Inspection | Scope | Result | Outcome / Notes |
|---|---|---|---|---|
| Python bytecode compile | `.\.venv\Scripts\python.exe -m compileall -q backend\app backend\alembic` | All backend & Alembic Python modules | **PASS** | Exit `0` |
| Backend lint (Ruff) | `.\.venv\Scripts\ruff.exe check --no-cache backend` | `backend/app`, `backend/tests`, `backend/alembic` | **PASS** | Exit `0` (`All checks passed!`) |
| Pytest discovery | `.\.venv\Scripts\pytest.exe -p no:cacheprovider --collect-only -q backend/tests` | Full backend test tree (12 modules) | **PASS** | Exit `0` (`287 tests collected`) |
| Non-DB backend suites | `pytest -p no:cacheprovider -v test_phase_f3_security_reliability.py test_destination_security.py test_execution_streaming.py test_dependency_security_regression.py test_worker_reliability.py` | 5 non-DB test modules (`107` tests) | **PASS** *(mix of `PASS` + `MOCKED` internals)* | Exit `0` (`107 passed, 1 warning in 22.42s`); Starlette `httpx2` warning only; includes mocked DB/Redis unit tests |
| Non-DB Celery registry test | `pytest -p no:cacheprovider -q backend/tests/test_phase_d_operational.py::test_celery_task_and_beat_registry_complete` | Celery task & Beat registration | **PASS** | Exit `0` (`1 passed in 5.27s`) |
| PostgreSQL integration suites | 7 DB-backed test files (`179` tests using `db_engine` / `db_session`) | `test_dashboard_projection.py`, `test_incident_lifecycle.py`, `test_outbox_reliability.py`, `test_phase_b_monitoring_intelligence.py`, 12 tests in `test_phase_d_operational.py`, `test_tenant_isolation.py`, `test_test_isolation_safety.py` | **NOT RUN** | Excluded by F.4 strict ban on connecting to PG ports `5432`/`5433`/`5434` |
| Offline Alembic upgrade & downgrade | `alembic upgrade head --sql` & `alembic downgrade 0007_phase_f3:base --sql` | `0001_initial` → `0007_phase_f3` and full reverse | **PASS** *(offline SQL only)* | Exit `0`; `237` upgrade SQL lines, `106` downgrade SQL lines; live DB state **NOT RUN** |
| Bandit SAST | `bandit.exe -r backend/app -q -f txt` | All `backend/app/` modules | **PASS** | Exit `0` (`0` issues) |
| Semgrep Python + TypeScript/React | `semgrep.exe scan --config p/python --config p/security-audit --metrics=off --quiet backend/app frontend/app` | `backend/app` + `frontend/app` | **PASS** | Exit `0` (`0` findings; note `--quiet` output suppressed rule-level warnings) |
| Backend dependency CVE scan | `pip-audit.exe --path .venv/Lib/site-packages --skip-editable` | `.venv` installed packages | **PASS (app runtime)** / **1 tooling CVE** | Exit `1` due solely to packaging tool `pip==26.1.2` (`PYSEC-2026-3721`, fix `26.2`/`26.2.0`); app runtime deps clean |
| Frontend unit/security tests | `npm test` (`node --test tests/*.test.ts`) | `frontend/tests/frontend-security-reliability.test.ts` | **PASS** | Exit `0` (`4/4` passed in `337.7ms`) |
| Frontend lint & type-check | `npm run lint` (`eslint .`) & `npx tsc --noEmit --incremental false` | Full `frontend/` codebase | **PASS** | Exit `0` both (`tests/` excluded from `tsconfig.json` build) |
| Next.js production build | `npm run build` (`next build`) | Next.js `16.5.1` Turbopack | **PASS** | Exit `0` (routes `/` and `/_not-found` built cleanly) |
| Frontend npm CVE audit | `npm audit --omit=dev` & `npm audit` | Production & full `package-lock.json` | **PASS** | Exit `0` (`0 vulnerabilities` for both) |
| Cross-IP email rate-limit DoS check | Independent `TestClient` + `FakeRedis` probe against `/api/v1/auth/login` | Account rate-limit bucket key scoping | **FAIL (`F4-01`)** | Exhausting `auth_login_acct` locked out valid password login from separate IP (`429`) |
| Single-session logout Redis-outage probe | Independent `TestClient` + `FakeRedis` -> `DownRedis` replay on `/api/v1/auth/me` | `POST /api/v1/auth/logout` without `all_sessions=true` | **FAIL (`F4-02`)** | Returned `401` when Redis up, **`200`** after simulated Redis outage (`token_version` stayed `1`) |
| `extract_client_ip` spoofing probe | Direct Python runtime check on `rate_limit.extract_client_ip` | Untrusted proxy vs trusted CIDR chain | **PASS** | `IP_TRUST_OFF=10.0.0.5`, `IP_TRUST_CHAIN=198.51.100.7`, `IP_SPOOF_PEER=198.51.100.99` |
| Live multi-process & browser E2E | Live API (`8000`), Next (`3000`), Redis (`6379`), Celery Worker/Beat, SMTP | Real browser cookies/CSRF, live DB `0007_phase_f3`, live Celery tasks | **NOT RUN / BLOCKED** | Services stopped & DB access prohibited under F.4 |

---

## 5. Workstream A — Authentication & Session Security

### What Works (`STATICALLY VERIFIED` + `MOCKED` / Unit `PASS`)
- **Password & Argon2 Controls ([security.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/app/core/security.py), [auth.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/app/api/v1/auth.py)):**
  - `validate_jwt_secret_strength()` enforces minimum length/distinct-character entropy and SHA-256 placeholder digest checks outside `development`/`test` ([main.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/app/main.py#L17-L31) fails startup on weak secrets).
  - Argon2id operations are bounded by a `threading.BoundedSemaphore` (`AUTH_MAX_CONCURRENT_HASHES=8`), returning HTTP `503` with `Retry-After` on saturation ([security.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/app/core/security.py)).
  - Duplicate `/register` and unknown-email/inactive `/login` perform precomputed `_DUMMY_PASSWORD_HASH` verification and return generic errors (`400` on register conflict, `401` on bad credentials), preventing enumeration via status code or trivial timing skip.
- **Cookies, CSRF & Proxy IP Extraction ([deps.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/app/api/v1/deps.py#L49-L122), [auth.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/app/api/v1/auth.py#L40-L82,L208-L213), [rate_limit.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/app/core/rate_limit.py#L75-L99), [page.tsx](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/frontend/app/page.tsx#L122)):**
  - `_set_auth_cookies` sets `HttpOnly`, `SameSite=Lax` (configurable), `Secure` outside `development`/`dev`/`test`/`testing` `pw_access_token` alongside readable `pw_csrf_token`.
  - `enforce_cookie_csrf()` checks matching header `X-CSRF-Token` against cookie `pw_csrf_token` only when cookie auth is used without explicit `Authorization: Bearer`, preserving API token compatibility.
  - `GET /api/v1/auth/csrf` requires `CurrentUser` and is invoked inside `hydrateSession()` ([page.tsx](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/frontend/app/page.tsx#L122)), populating `csrfTokenInMemory` ([api.ts](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/frontend/app/lib/api.ts#L178-L183,L272-L275)) even if cross-origin frontend JavaScript cannot read backend `document.cookie`.
  - Independent runtime probe confirmed `extract_client_ip()` ignores `X-Forwarded-For` when `trust_proxy_headers=False` (`10.0.0.5`), ignores spoofed peer `198.51.100.99`, and extracts rightmost untrusted client `198.51.100.7` behind trusted CIDR `10.0.0.0/24`.

### Independent Defects Discovered (`FAIL`)
1. **`F4-01` — Global Per-Email Login/Register Account-Lockout DoS:**
   - [auth.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/app/api/v1/auth.py#L144-L149) executes `enforce_rate_limit(bucket="auth_login_acct", identifier=email, limit=settings.auth_account_rate_limit, window_seconds=settings.auth_rate_window_seconds)`, keying strictly by `email` (and similarly `auth_register_account` by `email` at [auth.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/app/api/v1/auth.py#L100-L106)).
   - **Verified Runtime Output:** With `auth_account_rate_limit=2`, 2 wrong-password requests from one client plus 1 prior login caused a subsequent legitimate login with the **correct password** and a different `X-Forwarded-For` (`203.0.113.50`) to fail with `CROSS_IP_LOCKOUT_STATUS= 429` (`pw:rl:auth_login_acct:... = 4`).
   - **Impact:** Any remote attacker knowing a user's email can fire 10 failed logins per 60s from a single IP and lock the victim out across **every IP globally**.
2. **`F4-02` — Single-Session Logout `jti` Revocation Fails Open on Redis Outage:**
   - [auth.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/app/api/v1/auth.py#L192-L198) calls `revoke_token_jti(...)` and only increments `User.token_version` when `all_sessions or not jti_revoked`. On normal single-session logout (`all_sessions=false`), `token_version` remains unchanged (`1`), relying solely on Redis storing `pw:jwt:revoked:{digest}`.
   - However, `is_token_jti_revoked()` ([rate_limit.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/app/core/rate_limit.py#L213-L218)) explicitly **fails open** (`return False`) on `(redis.exceptions.RedisError, OSError)`.
   - **Verified Runtime Output:** After `POST /api/v1/auth/logout` returned `204` (`USER_TV_AFTER_LOGOUT= 1`), `GET /api/v1/auth/me` returned `REPLAY_WITH_REDIS_UP= 401` while Redis worked, then immediately returned **`REPLAY_AFTER_REDIS_OUTAGE= 200`** when Redis errored (and local fallback cache was absent on another worker or restarted process). Note that [test_phase_f3_security_reliability.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/tests/test_phase_f3_security_reliability.py#L233-L242) only exercised `?all_sessions=true`, missing this default browser-logout failure mode.

---

## 6. Workstream B — Health Endpoints & Network Security Posture

- **Health Separation ([health.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/app/core/health.py), [main.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/app/main.py)):**
  - `test_public_health_non_disclosure_and_auth_details` (`MOCKED` DB/Redis/Celery ping, **`PASS`**) verifies `/health` omits `workers_online`, `outbox_pending_count`, and `environment`, caches Celery worker broadcast pings across repeated `/health` calls (`1` broadcast across `3` calls), transitions `/health` to `"degraded"` when workers are offline, rejects unauthenticated `GET /health/details` with `401`, and returns full operational telemetry when authenticated.
  - Security headers (`X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`) and startup `TrustedHostMiddleware` / non-wildcard `CORS_ORIGINS` enforcement outside dev/test are cleanly wired in [main.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/app/main.py#L17-L60).
- **Nuance (`LOW`):** Any workspace user (`CurrentUser`) can query `/health/details`; multi-tenant SaaS deployments expecting operator-only diagnostics should introduce an operator role/scope before opening public self-registration.

---

## 7. Workstream C & D — Execution Engine, SSRF Pinning & Worker/Outbox Reliability

- **SSRF Pinning & Trailing-Dot Hostname Normalization ([destination.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/app/execution/destination.py#L19-L65), [transport.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/app/execution/transport.py#L14-L94)):**
  - `canonicalize_hostname()` strips trailing root dots and lowercases consistently across `validate_destination()`, `PinnedNetworkBackend` lookup keys, and `PinnedAsyncTransport.handle_async_request()` (`raw_host`).
  - `25` tests in `test_destination_security.py` + `test_trailing_dot_fqdn_pinning_and_tls_sni` (real local asyncio TLS + OpenSSL PKI SAN validation) **`PASS`**.
- **Monotonic Cumulative Deadline & Bounded Decompression ([engine.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/app/execution/engine.py#L274-L415)):**
  - `run_http_check()` computes one wall-clock `deadline = start + max(0.001, float(timeout_seconds))`, passes `remaining` into `asyncio.wait_for(asyncio.to_thread(validate_destination, current_url), timeout=remaining)`, resets `httpx.Timeout(remaining, connect=min(remaining, 5.0))`, and passes `deadline` into `_read_bounded_response_size()`.
  - `57` bounded-streaming/decompression tests (`test_execution_streaming.py`) + `test_execution_cumulative_deadline_and_beat_outbox_schedule` **`PASS`**.
- **Task Timeouts, Beat Schedule & Outbox Reliability ([celery_app.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/app/workers/celery_app.py#L21-L39), [tasks.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/app/workers/tasks.py#L62-L163), [dispatcher.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/app/events/dispatcher.py#L20-L279), [scheduler/service.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/app/scheduler/service.py#L10-L63)):**
  - `execute_monitor` sets `soft_time_limit=120`, `time_limit=150`, handles `SoftTimeLimitExceeded` explicitly, flushes terminal execution status before `evaluate_execution()` ([tasks.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/app/workers/tasks.py#L224-L232)), and fences lease/adaptive updates with `_execution_owns_monitor_lease()`. Scheduler leases remain `120s` and stale recovery runs at `300s`.
  - `celery_app.conf.beat_schedule` registers `"recover-stale-outbox-events"` (`60.0s`) calling [scheduler/tasks.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/app/scheduler/tasks.py#L16-L20); `test_celery_task_and_beat_registry_complete` and `6` worker unit tests (`test_worker_reliability.py`) **`PASS`**. Live worker/Beat execution across real Redis remains **`NOT RUN`**.

---

## 8. Workstream E — Workspace-Scoped Notifications & TLS Enforcement

- **Tenant Scoping ([models/workspace.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/app/models/workspace.py#L16), [workspaces.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/app/api/v1/workspaces.py#L44-L58), [tasks.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/app/workers/tasks.py#L535-L558), [email.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/app/notifications/email.py#L43-L105)):**
  - `Workspace.notification_email` is managed via owner-only `PUT /api/v1/workspaces/{workspace_id}/notifications`.
  - `send_incident_notification` resolves `workspace.notification_email` strictly per monitor's workspace and marks the outbox event `SKIPPED` if unconfigured when SMTP transport is enabled (`test_workspace_notification_isolation_and_tls_requirement` **`PASS`** via `Mock` DB), preventing cross-tenant alert leakage.
  - `send_incident_email()` raises `RuntimeError` if `smtp_use_tls` is disabled outside `development`/`dev`/`test`/`testing`, and neutralizes CR/LF/NUL characters in recipients and subjects. Real SMTP delivery remains **`NOT RUN`**.

---

## 9. Workstream F — RBAC, Pagination, Indexing & Frontend Polling

- **Workspace RBAC & Name Validation ([deps.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/app/api/v1/deps.py#L21-L122), [monitors.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/app/api/v1/monitors.py), [incidents.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/app/api/v1/incidents.py), [executions.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/app/api/v1/executions.py), [analytics.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/app/api/v1/analytics.py)):**
  - Every monitor, execution, incident, analytics, and workspace mutation endpoint enforces `READ_ROLES` / `WRITE_ROLES` / `OWNER_ROLES` (non-members receive `404`, insufficient role receives `403`). `_normalize_clean_name` rejects whitespace-only and control-character names (`test_workspace_role_enforcement_pagination_and_name_normalization` **`PASS`**).
- **Polling Elimination & Composite Indexes ([monitors.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/app/api/v1/monitors.py#L100-L228), [page.tsx](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/frontend/app/page.tsx#L197-L209)):**
  - `list_monitors` batch-loads latest genuine completed executions via `ROW_NUMBER() OVER (PARTITION BY monitor_id ...)` and active incidents in constant query count rather than `1 + N` requests, and embeds `latest_execution` in `MonitorResponse`. `page.tsx` populates `latestExecutions` directly from `monitorList`.
- **Confirmed Defect (`F4-03` — Medium): Frontend Silently Truncates >50 Monitors:**
  - `list_monitors()` defaults to `limit=50, max 100` ([monitors.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/app/api/v1/monitors.py#L200-L201)), and neither `X-Total-Count` nor a cursor envelope is returned.
  - `fetchMonitors()` ([api.ts](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/frontend/app/lib/api.ts#L304-L313)) and `syncWorkspaceData()` ([page.tsx](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/frontend/app/page.tsx#L197-L201)) send zero pagination parameters for `/monitors` or `/workspaces`, while `MonitorsView`, `OverviewView`, and the navigation badge (`page.tsx:443`) compute counts and lists from the truncated `monitors` array. Any workspace with `>50` monitors displays incomplete lists/badges inconsistent with `/analytics/summary` (`total_monitors`), and similarly `/incidents` caps at `100` for the open-incident badge (`page.tsx:199,359-361`).

---

## 10. Workstream G — Frontend Dependencies, Supply Chain, Next.js Build & Tooling

- **Next.js Upgrade & Security Hardening ([frontend/package.json](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/frontend/package.json#L12-L24), [next.config.ts](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/frontend/next.config.ts)):**
  - `next` and `eslint-config-next` updated to `^16.5.1`; `next.config.ts` sets `images: { unoptimized: true }` and `poweredByHeader: false`.
  - Both `npm audit --omit=dev` and `npm audit` report **`0 vulnerabilities`**, resolving prior Critical/High Windows RCE and Image Optimization advisories.
  - `npm test` (`4/4` passing native Node TypeScript tests), `npm run lint` (`0` errors), `npx tsc --noEmit --incremental false` (`0` errors), and `npm run build` (`Next.js 16.5.1 Turbopack`, exit `0`) all **`PASS`** independently.
- **Backend Supply Chain & SAST:**
  - `ruff check --no-cache backend` (**`PASS`**, exit `0`), `bandit -r backend/app -q -f txt` (**`PASS`**, exit `0`, zero findings), and `semgrep scan --config p/python --config p/security-audit --metrics=off --quiet backend/app frontend/app` (**`PASS`**, exit `0`).
  - `pip-audit.exe --path .venv/Lib/site-packages --skip-editable`: **0 application runtime CVEs** (`certifi==2026.11.20`, `PyJWT==2.15.1`, `dnspython==2.9.2` clean; packaging tool `pip==26.1.2` carries `PYSEC-2026-3721`, fix `26.2`/`26.2.0`; `api-monitor-backend` editable skipped).
- **Docker Compose (`docker-compose.yml`):** Postgres (`127.0.0.1:5432`) and Redis (`127.0.0.1:6379`) bind to loopback. Non-local Redis ACL/TLS hardening remains deployment configuration scope.

---

## 11. Workstream H — Migration `0007_phase_f3` & Ephemeral Test Fixture Isolation Audit

- **Migration Integrity ([0007_phase_f3_security_reliability.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/alembic/versions/0007_phase_f3_security_reliability.py)):**
  - `down_revision = "0006_phase_b"`, `revision = "0007_phase_f3"`.
  - `upgrade()` adds `users.token_version` (`Integer, nullable=False, server_default="1"` matching [models/user.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/app/models/user.py#L18-L20)), `workspaces.notification_email` (`String(320), nullable=True` matching [models/workspace.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/app/models/workspace.py#L16)), and indexes `ix_executions_monitor_scope_completed` and `ix_executions_monitor_scheduled` matching [models/monitor.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/app/models/monitor.py#L64-L75).
  - `downgrade()` cleanly reverses both indexes and columns. Offline `alembic upgrade head --sql` (`237` lines) and `alembic downgrade 0007_phase_f3:base --sql` (`106` lines) succeeded with exit `0`.
  - **Deployment Warning (`F4-04`):** `0007_phase_f3` is **NOT APPLIED** on any PostgreSQL instance. Application queries referencing `User.token_version` or `Workspace.notification_email` will fail until `alembic upgrade head` runs.
- **Test Fixture Isolation ([backend/tests/conftest.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/tests/conftest.py#L101-L254)):**
  - `STATICALLY VERIFIED` safe: `validate_test_database_url()` requires `postgresql` backend, blocks production/system tokens, requires explicit test token (`test`, `tests`, `testing`) before engine/DDL execution; `db_engine` allocates `pw_test_<12-hex>`, pins `search_path` excluding `public`/`$user`, runs `create_all()` only inside that ephemeral schema, and drops only that schema in `finally`.

---

## 12. PostgreSQL Integration Suite Coverage Audit

- Out of **`287` collected tests** across `backend/tests/`:
  - **`108` non-DB tests** executed independently and passed (`107` across the 5 non-DB modules + `1` non-DB Celery registry test in `test_phase_d_operational.py`), though several rely on `Mock`/`FakeRedis` doubles (`MOCKED` internals).
  - **`179` PostgreSQL-dependent tests** across `test_dashboard_projection.py`, `test_incident_lifecycle.py`, `test_outbox_reliability.py`, `test_phase_b_monitoring_intelligence.py`, 12 tests in `test_phase_d_operational.py` (including `test_health_endpoints_distinguish_liveness_readiness_and_degraded_pipeline`), `test_tenant_isolation.py`, and `test_test_isolation_safety.py` were **NOT RUN** per strict prohibition against connecting to PostgreSQL ports `5432`/`5433`/`5434`.
  - Crucially, new SQL queries/columns introduced in Phase F.3 (`User.token_version`, `Workspace.notification_email`, `_load_recent_executions_by_monitor` window-function `ROW_NUMBER()`, `_load_active_incident_monitor_ids`, and `require_workspace_member` across all endpoints) have **zero live PostgreSQL execution proof** to date.

---

## 13. Live Multi-Process & Browser Runtime Status

Status: **NOT RUN / BLOCKED (Environment Inactive & DB Restricted)**

No PulseWatch runtime stack was running during Phase F.4 (`3000`, `6379`, `8000`, Celery worker, Celery Beat all offline). Therefore, the following integrations remain unverified in real processes:
- Browser ↔ FastAPI CORS preflight, `Set-Cookie` (`HttpOnly`, `SameSite=Lax`), page-reload `/auth/csrf` rehydration, CSRF rejection/acceptance on real browser requests, and sign-out across Next.js (`16.5.1`) and Uvicorn.
- Real multi-worker Redis rate limiting (`eval` Lua script against Redis `7.x`) and `jti` revocation propagation.
- Live Celery Beat firing `api_monitor.recover_stale_outbox_events` (`60s`), `scheduler_tick`, `execute_monitor`, `SoftTimeLimitExceeded` under `120s/150s`, and SMTP STARTTLS delivery (`send_incident_email`).

---

## 14. Phase F.2 & Phase F.3 Claim Reconciliation Table

| Finding | F.3 Claimed Status | F.4 Independent Result | Evidence & Reconciliation Notes |
|---|---|---|---|
| **F2-01** (`next@16.3.1` & npm CVEs) | **RESOLVED** | **PASS (Verified Resolved)** | `next@16.5.1`, `next.config.ts`, `npm audit` `0` vulns, `next build`/`lint`/`tsc`/`npm test` pass |
| **F2-02** (Auth/register rate limit & DoS) | **RESOLVED** | **FAIL (Regression: `F4-01`)** | Argon2 semaphore + timing balance pass, **but** `auth_login_acct` & `auth_register_account` lock out victims cross-IP by global email key (`429` verified) |
| **F2-03** (`JWT_SECRET`, revocation & cookies) | **RESOLVED** | **FAIL (Partial Gap: `F4-02`)** | Entropy validation, cookies, CSRF & `all_sessions=true` work, **but** default single-session logout skips DB `token_version` and fails open (`200 OK`) if Redis errs/restarts |
| **F2-04** (`/health` disclosure & ping) | **RESOLVED** | **PASS** *(unit-mocked + static)* | Public `/health` stripped + 5s worker ping cache + `/health/details` gated (`CurrentUser`); DB integration test `NOT RUN` |
| **F2-05** (Workspace email & TLS) | **RESOLVED** *(unapplied DB)* | **PASS (Logic)** / **NOT RUN (Live DB/SMTP)** | Tenant isolation & non-dev TLS check verified by mock tests + source inspection; requires `0007_phase_f3` + live SMTP smoke test |
| **F2-06** (Trailing-dot URLs) | **RESOLVED** | **PASS** | `canonicalize_hostname()` verified across `destination.py`, `transport.py`, and OpenSSL PKI SAN test |
| **F2-07** (Redirect deadline & Beat task) | **RESOLVED** | **PASS (Unit)** / **NOT RUN (Live Beat)** | Monotonic cumulative `deadline` (`engine.py`), `120s/150s` task limits, Beat `recover-stale-outbox-events` entry verified |
| **F2-08** (RBAC, pagination, indexes, N+1) | **PARTIALLY RESOLVED** | **FAIL (Truncation Defect: `F4-03`)** | RBAC + window-query batching (`latest_execution`) + indexes verified in code/SQL, **but** frontend `fetchMonitors()` silently drops monitors `51+` (`limit=50` default) and PG window SQL is `NOT RUN` |
| **F2-09** (`docker-compose` & HTTP security) | **RESOLVED** | **PASS** *(static + `TestClient`)* | `127.0.0.1` binds, security headers, CORS, `TrustedHostMiddleware` verified |
| **F2-10** (Names, Bandit, `print`, ML, copy) | **PARTIALLY RESOLVED** | **PASS** *(with serial ML caveat)* | Clean-name validator, Bandit `0` findings, structured logging, pause copy fixed; serial ML loop remains deferred |
| **F2-11** (Frontend tests & retention) | **PARTIALLY RESOLVED** | **PASS** *(with live E2E/retention deferred)* | `4/4` frontend unit tests pass; Playwright E2E and DB retention policy remain deferred |

---

## 15. Confirmed Defects & Gaps Register

| ID | Severity | Title & Location | Concrete Impact / Evidence | Required Fix |
|---|---|---|---|---|
| **`F4-01`** | **High** | **Cross-IP Global Email Account-Lockout DoS** (`backend/app/api/v1/auth.py#L100-L106`, `#L144-L149`) | Attacker sending 10 bad logins/min for `victim@example.com` locks victim out across all IPs (`429` confirmed via `TestClient`). | Key per-account brute-force throttling by `f"{client_ip}:{email}"` (while keeping pure IP limits for distributed flood control and optional soft delay/challenge instead of global account lockout). |
| **`F4-02`** | **Medium** | **Single-Session Logout Fails Open Under Redis Outage** (`backend/app/api/v1/auth.py#L192-L198`, `backend/app/core/rate_limit.py#L213-L218`) | Default single-session `POST /auth/logout` leaves `User.token_version` unchanged (`1`); on Redis failure/restart `is_token_jti_revoked()` returns `False`, re-accepting logged-out JWT (`200 OK` confirmed via `TestClient`). | Either fail closed on `is_token_jti_revoked()` outside dev/test (`503`), persist revoked `jti` rows in PostgreSQL (pruned by `exp`), or document/enforce `Redis AOF + fail-closed` semantics for revocation checks. |
| **`F4-03`** | **Medium** | **Silent Monitor List & Badge Truncation Above 50 Items** (`frontend/app/lib/api.ts#L304-L313`, `frontend/app/page.tsx#L197-L201`, `backend/app/api/v1/monitors.py#L200-L201`) | `list_monitors` defaults to `limit=50`; frontend sends no pagination params and renders counts/tables from `monitors`, causing mismatches with `/analytics/summary` `total_monitors` once a workspace exceeds 50 monitors (and >100 incidents). | Return pagination metadata (`total` / `next_offset` or `X-Total-Count`) from `/monitors` and `/incidents`, paginate cleanly in `page.tsx` or drive counts from backend analytics + explicit UI paging controls. |
| **`F4-04`** | **Critical (Ops Gate)** | **Unapplied `0007_phase_f3` & 179 PG + Live Runtime Checks Unrun** (`backend/alembic/versions/0007_phase_f3_security_reliability.py`, `backend/tests/`) | ORM queries reference unmigrated columns (`users.token_version`, `workspaces.notification_email`); `179` PG tests (including `_load_recent_executions_by_monitor` window SQL) and live browser/Redis/Celery/SMTP flows have not executed. | Run `alembic upgrade head` in isolated test/staging DB, execute all `287` pytest cases, and run authenticated browser ↔ FastAPI ↔ Redis ↔ Celery live verification. |

---

## 16. Installed Skills Applied & Contributions

| Skill | Path | Contribution to Phase F.4 |
|---|---|---|
| `investigate-first` | `C:\Users\Evaan\.agents\skills\investigate-first\SKILL.md` | Guided inspection of actual code paths (`auth.py`, `rate_limit.py`, `page.tsx`, `api.ts`, `monitors.py`, `dispatcher.py`) rather than accepting Phase F.3 summary claims |
| `post-patch-validation` | `C:\Users\Evaan\.agents\skills\post-patch-validation\SKILL.md` | Shaped adversarial variant probes (`TestClient` cross-IP lockout reproduction, single-logout Redis-outage token replay, proxy header spoofing) |
| `verification-before-completion` | `C:\Users\Evaan\.agents\skills\verification-before-completion\SKILL.md` | Enforced strict evidence labels (`PASS`, `FAIL`, `MOCKED`, `NOT RUN`), fresh post-change run outputs, and explicit unrun-scope reporting |
| `verify-and-stop` | `C:\Users\Evaan\.agents\skills\verify-and-stop\SKILL.md` | Enforced verification-only zero-edit boundaries and clean halt after writing this report |
| `modern-python` | `C:\Users\Evaan\.agents\skills\modern-python\SKILL.md` | Verified clean `.venv` toolchain execution (`ruff`, `compileall`, `pytest`, `pip-audit`) |
| `semgrep` | `C:\Users\Evaan\.agents\skills\semgrep\SKILL.md` | Executed offline-metrics Python/TypeScript/React static security scans cleanly |
| `migration` | `C:\Users\Evaan\.agents\skills\migration\SKILL.md` | Audited `0007_phase_f3` schema parity and reversible offline upgrade/downgrade SQL |
| `caveman` | `C:\Users\Evaan\.agents\skills\caveman\SKILL.md` | Applied strictly to concise chat responses while preserving full technical clarity in this report |

---

## 17. Release-Readiness Determination & Actionable Remediation Priorities

**Release-Readiness Status:** **NOT READY FOR PRODUCTION (`FAIL`)**

Required sequence before release sign-off:
1. **Fix `F4-01`:** Scope `auth_login_acct` and `auth_register_account` rate-limit keys by `(client_ip, email)` (not global `email`) and add a cross-IP regression test verifying attacker throttling does not block a legitimate IP.
2. **Fix `F4-02`:** Close the single-session logout Redis-outage replay gap (durable DB revocation or fail-closed JTI verification outside dev/test) and add a non-`all_sessions` logout + Redis-failure regression test.
3. **Fix `F4-03`:** Wire cursor/page pagination or full bounded aggregation between `monitors.py`/`incidents.py` and `frontend/app/page.tsx` + `MonitorsView.tsx` so workspaces with `>50` monitors display accurate lists and counts.
4. **Execute `F4-04` (Authorized Integration Phase):** Apply `alembic upgrade head` (`0007_phase_f3`) on an isolated test environment, run all **`287`** backend tests against PostgreSQL `127.0.0.1:5434`, and complete a live multi-process smoke test covering Next.js cookies/CSRF, Redis Lua rate limits, Celery Beat outbox/worker tasks, and SMTP STARTTLS delivery.
