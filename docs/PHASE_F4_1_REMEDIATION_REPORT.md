# Phase F4.1 — Consolidated Remediation Report

**Project:** PulseWatch — API Monitoring SaaS  
**Repository:** `C:\Users\Evaan\OneDrive\Desktop\api-monitor`  
**Branch / HEAD:** `codex/pulsewatch-product` @ `1c5f57d049861b4914c7d41510ad4fe9f6770dfe`  
**Remediation Target:** Three confirmed findings (`F4-01`, `F4-02`, `F4-03`) from [PHASE_F4_INDEPENDENT_VERIFICATION.md](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/docs/PHASE_F4_INDEPENDENT_VERIFICATION.md)  
**Overall Outcome:** **COMPLETE** *(All three confirmed Phase F4 defects are resolved and verified across backend DB-independent regression suites, frontend test suites, Ruff, Bandit, Semgrep, ESLint, TypeScript, and Next.js production build; PostgreSQL-backed integration suites and live multi-process runtime remain `NOT RUN` under Section 6 database/infrastructure restrictions.)*

---

## 1. Summary of Findings

| Finding | Title | Final Status | Proof Basis |
|---|---|---|---|
| **`F4-01`** | Global email-based authentication & registration lockout DoS | **RESOLVED** | Keyed composite `(client_ip, normalized_email)` + IP buckets using HMAC-SHA256 Redis keys & atomic Lua counters; **5 regression tests passed** in `test_phase_f4_1_auth_remediation.py` |
| **`F4-02`** | Single-session logout fails open during Redis outage & frontend claims success on failed logout | **RESOLVED** | Explicit 3-state `RevocationStatus` (`ABSENT`, `PRESENT`, `UNAVAILABLE`), fail-closed `503` on store outage across `deps.py` & single-session `logout()`, mandatory `jti`/`tv` claim verification, and frontend error propagation; **3 multi-step regression tests + frontend check passed** |
| **`F4-03`** | Frontend monitor pagination silently omits monitors beyond the first 50 | **RESOLVED** | Bounded sequential `fetchAllMonitors()` (`pageSize=50`), ID deduplication across page boundaries, mid-pagination abort & error propagation, shared `filterAndSortMonitors()`, and aligned dashboard/nav badge totals; **11 new frontend regression tests passed** |

---

## 2. Root Cause of Each Finding

1. **`F4-01` — Global Per-Email Throttling Keys:**
   - [auth.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/app/api/v1/auth.py) called `enforce_rate_limit(bucket="auth_login_acct", identifier=email, ...)` and `enforce_rate_limit(bucket="auth_register_account", identifier=email, ...)` keyed strictly on `email`. An unauthenticated attacker from IP A could intentionally exhaust `auth_account_rate_limit` (`10/60s`) or `auth_register_rate_limit` (`5/60s`) and trigger HTTP `429` globally for the legitimate owner authenticating from IP B. Additionally, Redis keys used unkeyed SHA-256 digests and Lua scripts only applied `EXPIRE` on `current == 1`.
2. **`F4-02` — Fail-Open `is_token_jti_revoked()` & Silent Frontend Logout Catch:**
   - [rate_limit.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/app/core/rate_limit.py) caught `(redis.exceptions.RedisError, OSError)` inside `is_token_jti_revoked()` and returned `False` (treating revocation lookup failure as proof of non-revocation). Meanwhile, default `POST /api/v1/auth/logout` (`all_sessions=false`) stored `jti` only in Redis without bumping `User.token_version`, so any logged-out JWT immediately returned `200 OK` if Redis went down or evicted memory. Furthermore, `logout()` fell back to bumping `token_version` when Redis write failed (terminating unrelated valid sessions), `deps.py` allowed missing `tv` claims to bypass version verification, and `handleSignOut()` in [page.tsx](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/frontend/app/page.tsx) swallowed all `logout()` exceptions and claimed `"Signed out successfully."`.
3. **`F4-03` — Single Unparameterized `/monitors` Fetch:**
   - [monitors.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/app/api/v1/monitors.py) defaults `list_monitors` to `limit=50` (maximum `100`), whereas `fetchMonitors()` in [api.ts](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/frontend/app/lib/api.ts) and `syncWorkspaceData()` in [page.tsx](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/frontend/app/page.tsx) issued a single `/monitors` GET request without `limit`/`offset` parameters or continuation paging. Workspaces exceeding 50 monitors silently dropped items `51+` from navigation badges, Overview distributions, and `MonitorsView` filters while `/analytics/summary` reported the true total.

---

## 3. Exact Implementation Changes

### Backend (`F4-01` & `F4-02`)
- **[rate_limit.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/app/core/rate_limit.py):**
  - Updated `_RATE_LIMIT_LUA` to atomically set/heal `EXPIRE` whenever `current == 1 or ttl < 0`.
  - Replaced unkeyed SHA-256 hashes with `_keyed_digest()` (HMAC-SHA256 keyed with `settings.jwt_secret` + domain separator) for both rate-limit keys (`_rate_key`) and revocation keys (`_revocation_key`) so zero raw email or JTI material appears in Redis keys.
  - Added `build_ip_account_identifier(client_ip, email)` producing normalized `"{ip}\x00{email}"` composite identifiers.
  - Added explicit `RevocationStatus(StrEnum)` (`ABSENT`, `PRESENT`, `UNAVAILABLE`) and `RevocationStoreUnavailableError`.
  - Updated `revoke_token_jti()` to return `True` strictly when `client.set(key, "1", ex=ttl)` succeeds in Redis (removing mask-prone local `_fallback_revoked_jtis` splits).
  - Added `check_token_jti_revocation()` returning `ABSENT` / `PRESENT` / `UNAVAILABLE` and updated `is_token_jti_revoked()` to raise `RevocationStoreUnavailableError` on `UNAVAILABLE` rather than returning `False`.
- **[deps.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/app/api/v1/deps.py):**
  - Switched `is_token_jti_revoked` lookup to `rate_limit.is_token_jti_revoked(jti)` so dependency module patching stays consistent.
  - Required valid non-empty string `jti` and non-bool integer `tv` claims on decoded tokens (`401` if stripped).
  - Caught `rate_limit.RevocationStoreUnavailableError` and failed closed with HTTP `503 Service Unavailable` (`Retry-After: 1`).
- **[auth.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/app/api/v1/auth.py):**
  - Normalized `email = payload.email.strip().casefold()` consistently across `/register` and `/login`.
  - Retained pure IP buckets (`auth_register_ip`, `auth_login_ip`) and scoped account buckets (`auth_register_account`, `auth_login_acct`) via `build_ip_account_identifier(client_ip, email)`.
  - Separated single-session and all-session handling in `logout()`:
    - When `all_sessions=True`: increments `User.token_version` in PostgreSQL, commits, performs best-effort `revoke_token_jti()`, and clears auth cookies.
    - When `all_sessions=False`: requires non-empty `jti` (`401` if missing) and successful `revoke_token_jti(jti, ttl)`; on Redis write failure, raises `503 Service Unavailable` without clearing cookies, returning `204`, or bumping `token_version`.
- **[conftest.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/tests/conftest.py):**
  - Added `InMemoryRateLimitRedis` and an `autouse` per-test fixture providing thread-safe isolated in-memory `.eval()` (atomic window + TTL), `.set()`, and `.exists()` so existing DB/unit tests without a live Redis daemon validate fail-closed revocation logic cleanly while per-test `monkeypatch` overrides (`DownRedis`, `FailingRedis`) continue working seamlessly.

### Frontend (`F4-02` & `F4-03`)
- **[monitors.ts](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/frontend/app/lib/monitors.ts) (new):**
  - Extracted pure typed `MonitorSortKey`, `MonitorFilterOptions`, and `filterAndSortMonitors()` shared by UI rendering and native Node TypeScript tests.
- **[api.ts](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/frontend/app/lib/api.ts):**
  - Extended `fetchMonitors()` with optional `{ limit, offset }` query parameters (preserving 3rd-argument `AbortSignal` compatibility).
  - Added `fetchAllMonitors()` (`DEFAULT_MONITOR_PAGE_SIZE = 50`, clamped `1..100`, bounded `maxPages = 200`): sequentially fetches pages one at a time, checks `signal?.aborted` before and after requests, stops on partial/empty final pages, deduplicates overlapping monitor IDs via `dedupeMonitors()`, and propagates any non-abort error rather than silently returning partial data.
- **[page.tsx](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/frontend/app/page.tsx):**
  - Switched `syncWorkspaceData()` to `fetchAllMonitors(null, workspaceId, { signal: controller.signal })`, preserving `syncControllerRef` cancellation and `syncEpochRef` stale-response prevention.
  - Updated navigation `Monitors` badge and `MonitorsView` `totalMonitorsCount` prop to use `analytics.total_monitors` when larger than loaded array length so displayed counts never undercount workspace totals.
  - Updated `handleSignOut()` so server logout failures (`503` / network errors) surface via error banners without falsely clearing session state with `"Signed out successfully."`, while `401` expired sessions clear cleanly.
- **[MonitorsView.tsx](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/frontend/app/components/MonitorsView.tsx):**
  - Reused shared `filterAndSortMonitors()` and rendered `displayTotal` incorporating `totalMonitorsCount` consistently.

---

## 4. Design Decisions and Trade-Offs

1. **Per-`(IP, Email)` + Per-`IP` vs. Global Email Throttling (`F4-01`):**
   - Pure global email rate limiting creates a trivial remote denial-of-service vector (`F4-01`). Scoping `auth_login_acct` and `auth_register_account` to `(client_ip, email)` combined with `auth_login_ip` / `auth_register_ip` (plus Argon2 `BoundedSemaphore(8)` and 12-character minimum password entropy) blocks both targeted single-IP password spraying and email-rotation floods without letting one IP lock out another. The deliberate trade-off is that large distributed botnets rotating distinct public IPv4 addresses are bounded globally by Argon2 concurrency and per-IP caps rather than a shared global lockout; adding optional per-account backoff/MFA challenges would sit on top of this without re-introducing hard lockout DoS.
   - All Redis keys use fixed-lifetime (`window_seconds`) HMAC-SHA256 digests (`pw:rl:{bucket}:{24-hex}`), bounding cardinality via TTL eviction in Redis and `OrderedDict(_MAX_FALLBACK_KEYS=10_000)` in dev/test fallback.
2. **Fail-Closed Redis Single-Session Revocation Without New DB Schema (`F4-02`):**
   - In alignment with Section 6 (no unauthorized DB schema migrations), `check_token_jti_revocation()` fails closed (`503`) on any Redis lookup outage rather than trusting an unverified token, while `all_sessions=true` continues recording durable `User.token_version` increments in PostgreSQL.
   - Trade-off documented explicitly: Redis-backed single-session `jti` storage assumes Redis runs with persistence enabled (`AOF`/`RDB`) across planned restarts. If an ephemeral non-persistent Redis instance restarts with wiped memory, previously revoked single-session `jti` keys with remaining TTL would no longer exist until expired (`30m` lifetime) unless a future DB `revoked_tokens(jti, expires_at)` table migration is authorized.
3. **Sequential `limit=50` Frontend Paging (`F4-03`):**
   - Sequentially fetching `pageSize=50` pages honors the backend `Query(default=50, ge=1, le=100)` pagination contract without spiking backend/DB concurrency or altering API schemas. Because `offset/limit` pagination over mutable sets can shift rows if a concurrent delete happens on page 1 between requests, overlapping `syncWorkspaceData` mutations abort prior requests immediately via `AbortController`, and future cursor pagination (`created_at, id`) can be layered later if workspaces grow to thousands of monitors.

---

## 5. New Regression Tests

### Backend ([test_phase_f4_1_auth_remediation.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/tests/test_phase_f4_1_auth_remediation.py) — 8 tests)
1. `test_f4_01_ip_a_lockout_does_not_block_legitimate_login_from_ip_b` — Attacker hitting `429` on IP A (`198.51.100.10`) leaves legitimate owner on IP B (`203.0.113.50`) able to log in (`200`).
2. `test_f4_01_ip_a_cannot_evade_limit_by_rotating_emails_and_no_pii_in_keys` — Rotating distinct email addresses from one IP triggers `auth_login_ip` (`429`) and confirms zero plaintext email leaks in Redis keys.
3. `test_f4_01_email_normalization_consistent_across_cases_and_register_isolated` — Validates case-normalized `(IP, email)` bucketing plus IP isolation on `/auth/register`.
4. `test_f4_01_concurrent_atomic_counters_and_window_expiry` — Uses 8 concurrent worker threads against `ThreadPoolExecutor` (`5` allowed `401`, `5` rejected `429`) and confirms counter reset after window TTL expiration.
5. `test_f4_01_redis_outage_fails_closed_in_production` — Confirms Redis connection outage raises `503` when `app_env == "production"`.
6. `test_f4_02_three_state_revocation_check_distinguishes_absent_present_unavailable` — Exercises `RevocationStatus.ABSENT`, `PRESENT`, and `UNAVAILABLE` + `RevocationStoreUnavailableError`.
7. `test_f4_02_single_session_logout_revokes_jti_keeps_session_b_and_fails_closed_on_outage` — End-to-end session A + session B lifecycle across valid auth (`200`), single logout (`204`, `token_version` unchanged `1`, A `401`, B `200`), Redis outage (`503` on protected endpoint and `503` on single logout), Redis recovery (A remains `401`, B remains `200`), and `all_sessions=true` invalidation (`token_version == 2`, B `401`).
8. `test_f4_02_cookie_logout_write_failure_preserves_cookies_and_rejects_stripped_claims` — Proves failed Redis cookie logout returns `503` without `Set-Cookie` deletions and rejects tokens missing `jti` or `tv` with `401`.

### Frontend ([monitor-pagination.test.ts](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/frontend/tests/monitor-pagination.test.ts) — 11 tests)
- `0`, `1`, `50` (with empty final page), `51`, `100`, and `125` monitors retrieved sequentially (`maxConcurrent === 1`) without truncation.
- Failure propagation on page 2 (`500`) instead of partial results.
- Cross-page duplicate ID deduplication (`65` unique preserved across `2` requests).
- Mid-pagination `AbortController` cancellation on refresh and clean post-deletion re-sync (`79` monitors).
- Multi-page `filterAndSortMonitors()` filtering (`searchQuery`, `stateFilter`, `methodFilter`) and sorting (`interval`, `name`) hitting items past index `100`.
- Integration assertions on `page.tsx` + `logout()` verifying `fetchAllMonitors` wiring, `total_monitors` badge fallback, and `503` logout error preservation.

---

## 6. Test & Static-Analysis Results

All commands below were executed **after the final code and test edits**:

| Check | Exact Command | Outcome | Scope / Notes |
|---|---|---|---|
| Python bytecode compile | `.\.venv\Scripts\python.exe -m compileall -q backend\app backend\alembic` | **PASS** (`exit 0`) | All backend & Alembic modules |
| Ruff lint | `.\.venv\Scripts\ruff.exe check --no-cache backend` | **PASS** (`All checks passed!`, `exit 0`) | Full `backend/` tree |
| Pytest discovery | `.\.venv\Scripts\pytest.exe -p no:cacheprovider --collect-only -q backend/tests` | **PASS** (`295 tests collected`, `exit 0`) | `287` prior + `8` new F4.1 tests |
| Safe DB-independent backend tests | `.\.venv\Scripts\pytest.exe -p no:cacheprovider -v backend/tests/test_phase_f4_1_auth_remediation.py backend/tests/test_phase_f3_security_reliability.py backend/tests/test_destination_security.py backend/tests/test_execution_streaming.py backend/tests/test_dependency_security_regression.py backend/tests/test_worker_reliability.py backend/tests/test_phase_d_operational.py::test_celery_task_and_beat_registry_complete` | **PASS** (`116 passed, 1 warning in 38.11s`, `exit 0`) | All non-DB suites (`179` PG tests `NOT RUN`) |
| Bandit SAST | `bandit.exe -r backend/app -q -f txt` | **PASS** (`exit 0`) | Zero findings across `backend/app/` |
| Semgrep SAST | `semgrep.exe scan --config p/python --config p/security-audit --metrics=off --quiet backend/app frontend/app` | **PASS** (`exit 0`) | `backend/app/` + `frontend/app/` |
| Frontend tests | `npm test` (`node --test tests/*.test.ts`) | **PASS** (`15 passed, 0 failed`, `exit 0`) | `4` security tests + `11` pagination/logout tests |
| Frontend ESLint | `npm run lint` (`eslint .`) | **PASS** (`exit 0`) | Full frontend codebase including tests |
| Frontend TypeScript | `npx tsc --noEmit --incremental false` | **PASS** (`exit 0`) | Strict type check (`noEmit`) |
| Frontend production build | `npm run build` (`next build`) | **PASS** (`exit 0`) | Next.js `16.5.1` Turbopack (`/` & `/_not-found`) |

---

## 7. Security Validation

Inspection of final code and test runs confirms:
- **CSRF protection (`deps.py`):** Unchanged; `enforce_cookie_csrf()` runs on every state-changing cookie request, verified by `test_cookie_csrf_and_server_logout_revocation`.
- **HttpOnly cookie security (`auth.py`):** `pw_access_token` remains `HttpOnly`, `SameSite=Lax` (configurable), `Secure` outside dev/test; failed server logout no longer wipes UI state while leaving cookie active.
- **JWT validation (`security.py`, `deps.py`):** Signature, expiration, `jti` presence, `tv` integer presence/match, active-user DB verification, and 3-state fail-closed revocation checks are enforced consistently.
- **Trusted proxy handling (`rate_limit.py`):** `extract_client_ip()` remains strictly gated behind `TRUST_PROXY_HEADERS` + `TRUSTED_PROXY_IPS`.
- **Redis atomicity & privacy:** `_RATE_LIMIT_LUA` executes atomically with self-healing TTL; Redis keys store HMAC-SHA256 digests (`_keyed_digest`), never raw PII.
- **Tenant isolation, workspace RBAC, execution & incident paths:** Zero edits touched workspace membership, monitor execution streaming, SSRF pinning, outbox dispatchers, or incident lifecycles; existing security and streaming suites (`test_destination_security.py`, `test_execution_streaming.py`, `test_dependency_security_regression.py`, `test_worker_reliability.py`) all passed (`100%`).

---

## 8. Remaining Limitations

1. **PostgreSQL Integration Tests Unrun (`179` tests):** The 7 PostgreSQL-dependent test files (`test_dashboard_projection.py`, `test_incident_lifecycle.py`, `test_outbox_reliability.py`, `test_phase_b_monitoring_intelligence.py`, 12 tests in `test_phase_d_operational.py`, `test_tenant_isolation.py`, `test_test_isolation_safety.py`) remain `NOT RUN` due to Section 6 database access prohibitions.
2. **Unapplied Migration & Inactive Live Stack:** Migration `0007_phase_f3` remains unapplied, and live multi-process API/Next.js/Redis/Celery Beat/SMTP integration has not yet been executed in this phase.
3. **Operational Redis Persistence Assumption:** Single-session `jti` revocation across Redis daemon restarts relies on Redis persistence (`AOF`/`RDB`).

---

## 9. Files Changed in Phase F4.1

- **Modified pre-existing tracked files:**
  - [backend/app/api/v1/auth.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/app/api/v1/auth.py)
  - [backend/app/api/v1/deps.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/app/api/v1/deps.py)
  - [frontend/app/page.tsx](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/frontend/app/page.tsx)
- **Modified pre-existing untracked files:**
  - [backend/app/core/rate_limit.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/app/core/rate_limit.py)
  - [backend/tests/conftest.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/tests/conftest.py)
  - [frontend/app/lib/api.ts](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/frontend/app/lib/api.ts)
  - [frontend/app/components/MonitorsView.tsx](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/frontend/app/components/MonitorsView.tsx)
- **Created in Phase F4.1:**
  - [backend/tests/test_phase_f4_1_auth_remediation.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/tests/test_phase_f4_1_auth_remediation.py)
  - [frontend/app/lib/monitors.ts](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/frontend/app/lib/monitors.ts)
  - [frontend/tests/monitor-pagination.test.ts](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/frontend/tests/monitor-pagination.test.ts)
  - [docs/PHASE_F4_1_REMEDIATION_REPORT.md](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/docs/PHASE_F4_1_REMEDIATION_REPORT.md)

---

## 10. Git Preservation Evidence

- **Branch / HEAD:** `codex/pulsewatch-product` @ `1c5f57d049861b4914c7d41510ad4fe9f6770dfe` (unchanged).
- **Staged Files (`git diff --cached --name-only`):** `0`.
- **Deleted Files:** `0`.
- **Pre-F4.1 Baseline:** `77` status entries (`39` modified tracked `M`, `38` untracked `??`, including preserved [PHASE_F4_INDEPENDENT_VERIFICATION.md](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/docs/PHASE_F4_INDEPENDENT_VERIFICATION.md)).
- **Post-F4.1 Status:** All prior modified/untracked files and legacy artifacts preserved intact; `docs/PHASE_F4_INDEPENDENT_VERIFICATION.md` unmodified; `git status --short` shows `79` entries total (the 2 newly created files inside already-untracked `frontend/app/lib/` and `frontend/tests/` collapse under their existing directory entries alongside `backend/tests/test_phase_f4_1_auth_remediation.py` and `docs/PHASE_F4_1_REMEDIATION_REPORT.md`).

---

## 11. Database & Infrastructure Boundary Confirmation

I explicitly confirm that during Phase F4.1:
- **Zero** connections were made to PostgreSQL ports `5432`, `5433`, or `5434`.
- Migration `0007_phase_f3` was **not** applied, and no new Alembic migration or schema change was created.
- **Zero** databases, tables, schemas, or rows were created, dropped, reset, or truncated.
- **Zero** Docker, Redis, PostgreSQL, Uvicorn, Next.js, or Celery services were started, stopped, or modified.
- **Zero** real emails were sent and **zero** Git staging/commit/push/stash/reset/checkout operations were performed.
