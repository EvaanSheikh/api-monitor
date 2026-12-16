# Phase F.2 — Application Security and Reliability Audit (READ-ONLY)

**Project:** PulseWatch — API Monitoring SaaS  
**Audit Mode:** Strictly READ-ONLY (zero modifications to application source, tests, dependencies, configurations, `.env`, Alembic migrations, databases, or running services)  
**Repository:** `C:\Users\Evaan\OneDrive\Desktop\api-monitor`  
**Audit Verdict:** **FAIL** (Blockers for production deployment: **2 High**, **6 Medium**, **3 Low** confirmed findings, led by critical/high `next@16.3.1` production advisories on Windows and unthrottled Argon2 authentication/registration endpoints; core SSRF destination pinning, bounded streaming decompression, PostgreSQL tenant scoping, outbox fencing, and Python runtime dependencies are verified strong within current test coverage.)

---

## 1. Executive Summary & Audit Verdict

An independent, strictly read-only security and reliability audit of the current PulseWatch repository confirms that significant prior engineering investments (Phases A–D.5.2 and F.1.1–F.1.6) have produced a well-structured control plane for outbound HTTP monitoring:

- Outbound HTTP probes use a pinned async HTTPX transport (`PinnedAsyncTransport` + `PinnedNetworkBackend`), strict pre-connection DNS resolution via `ipaddress.is_global`, per-hop redirect validation, incremental raw streaming via `aiter_raw()`, and bounded multi-layer decompression (`98 passed` in non-database unit/security suites, plus `All checks passed!` from Ruff and clean Semgrep Python static analysis).
- Python backend application dependencies in `.venv` show zero known runtime vulnerabilities in `pip-audit` following Phase F.1.5.1 (only `pip==26.1.2` carries `PYSEC-2026-3721`, a packaging tool).
- Outbox event dispatching and stale recovery use PostgreSQL row locks (`FOR UPDATE SKIP LOCKED`) and claim-token fencing, and incident lifecycle guards verify `config_version` and `lifecycle_version` under `autoflush=False` transactional discipline.

However, **production readiness is blocked (`FAIL`)** by two **High**-severity confirmed findings (`F2-01` and `F2-02`) and six **Medium**-severity operational/security weaknesses (`F2-03` through `F2-08`):

1. **Critical/High Production Frontend Vulnerabilities (`F2-01`):** `frontend/package.json` resolves `next@16.3.1`, which carries **Critical** advisories including unauthenticated Remote Code Execution on Windows-hosted servers (`GHSA-p293-qw3h-jr36`, CVSS 9.0), Image Optimization AVIF RCE (`GHSA-2xp9-vwfh-vxw4`), `next/og` RCE (`GHSA-vcvr-r3jv-pc5j`), and High Image Optimization SSRF (`GHSA-cjq9-62q9-8jv4`), alongside `sharp` (`<=0.35.5-rc.1`) and `source-map-js` (`1.0.0–1.2.1`) advisories.
2. **Unthrottled Authentication & Registration Endpoints (`F2-02`):** `POST /api/v1/auth/login` and `POST /api/v1/auth/register` have zero rate limiting or account lockout, trigger synchronous Argon2id hashing per call (CPU exhaustion DoS), permit unbounded user/workspace row creation, and reveal registered email addresses via HTTP `409 Conflict`.
3. **Additional Operational & Security Gaps (`F2-03`–`F2-11`):** Weak production `JWT_SECRET` entropy validation (`main.py:16-22` checks only a single literal string), absent JWT revocation/logout invalidation, `localStorage` bearer persistence, unauthenticated operational telemetry + broker ping amplification on `/health` and `/health/ready`, global single-mailbox incident routing, trailing-dot URL failure in `PinnedNetworkBackend`, scheduler lease vs. multi-redirect probe window inversion (`120s` vs. up to `~360s`), omitted `recover_stale_outbox_events` Celery Beat schedule entry, unused `WorkspaceMember.role` enforcement, unpaginated list APIs, N+1 frontend polling (`1 + N` requests every 15s), unauthenticated Docker Redis baseline, whitespace-only name bugs, and zero frontend automated tests.

---

## 2. Repository Baseline & Integrity Check

- **Git Branch:** `main`
- **HEAD Commit:** `1c5f57d049861b4914c7d41510ad4fe9f6770dfe`
- **Pre-Audit Git Status (F.2 Report Creation):** `59` entries (`28` tracked modified `M`, `31` pre-existing untracked `??` including `bandit-report.json`), `0` staged files.
- **Post-Audit Git Status:** `60` entries (`28` tracked modified `M`, `32` untracked `??` = prior `31` + `docs/PHASE_F2_SECURITY_RELIABILITY_AUDIT.md`), `0` staged files.
- **File Integrity Verification:** SHA-256 (16-char prefix) digests computed across all **65** files in `backend/app/` (50 Python files) and `frontend/app/` (15 TypeScript/TSX/CSS files), alongside unchanged tracked-file count (`28` `M`) and `0` staged changes: zero source/test/config files modified by Phase F.2.
- **Architecture Separation Confirmed:**
  - **Active Application:** FastAPI backend (`backend/app/`), SQLAlchemy 2.x ORM (`backend/app/models/`), Alembic revisions `0001_initial` through `0006_phase_b` (`backend/alembic/`), Celery + Redis workers/Beat (`backend/app/workers/`, `backend/app/scheduler/`), and Next.js `16.3.1` React 19 client application (`frontend/app/`).
  - **Legacy Artifacts:** Root `manage.py`, `db.sqlite3`, and `requirements.txt` belong to an older Django prototype outside `backend/pyproject.toml` and `frontend/package.json`. No code paths in `backend/app/` or `frontend/app/` import them.

---

## 3. Verification & Tool Execution Matrix (Strictly Non-Mutating)

All commands executed read-only without database connections (`5432`, `5433`, `5434` untouched) and without modifying dependencies or caches where suppressible:

| Check | Exact Scope | Result | Exit | Limitations / Conditions |
|---|---|---|---:|---|
| Ruff (`python -m ruff check --no-cache backend`) | Full `backend/` Python tree (`app/`, `tests/`, `alembic/`) | **All checks passed!** | `0` | Static lint only |
| Pytest collection (`pytest --collect-only -q -p no:cacheprovider backend/tests`) | All 9 test modules under `backend/tests/` | **278 tests collected** | `0` | Collection only; PostgreSQL-backed suites not executed due to read-only DB rule |
| Non-DB Security & Worker Suite (`pytest -p no:cacheprovider -q ...`) | `test_destination_security.py`, `test_execution_streaming.py`, `test_worker_reliability.py`, `test_dependency_security_regression.py` | **98 passed** (33.63s) | `0` | 1 Starlette deprecation warning (`httpx2`); excludes live PostgreSQL integration suites |
| Alembic Offline SQL (`alembic upgrade head --sql` & `downgrade 0006_phase_b:base --sql`) | Revisions `0001_initial` → `0006_phase_b` and full downgrade back to `base` | Clean DDL generation (`0` errors) | `0` | Offline SQL generation only; live DB schema state on `5432`/`5434` not queried |
| Bandit (`bandit -r backend/app -q -f txt`) | 3,756 LOC across all `backend/app/` modules (`0` skipped files, `0` `#nosec`) | **3 Low**, `0` Medium, `0` High (`B110` `security.py:70`, `B105` `main.py:18`, `B101` `ml/service.py:98`) | `1` | Exit `1` indicates findings reported |
| Semgrep Python (`semgrep scan --metrics=off --config p/python --config p/security-audit --json backend/app`) | 50 tracked files (`backend/app/`), 200 rules executed (198 python + 2 multilang out of 346 community rules), ~100% parsed, 0 skipped rules | **0 findings** | `0` | Telemetry disabled (`--metrics=off`); tracked files only (verified all 50 files in `backend/app` were covered) |
| Semgrep Frontend (`semgrep scan --metrics=off --config p/typescript --config p/react --config p/security-audit --json frontend/app`) | 15 tracked files (`frontend/app/`), 89 rules executed (87 ts + 2 multilang out of 292 community rules), 0 skipped rules | **0 findings** | `0` | **Partial taint caveat:** 2 `Fixpoint timeout` warnings on `raw-html-format` in `MonitorDetailsModal.tsx:46:9` and `MonitorsView.tsx:36:16` |
| `pip-audit` (`pip-audit --path .venv/Lib/site-packages`) | Installed packages in backend `.venv` | **1 packaging vuln** (`pip 26.1.2` `PYSEC-2026-3721`, fix `26.2`); `api-monitor-backend 0.1.0` skipped (local editable pkg); **0 runtime app CVEs** | `1` | Runtime dependencies clean (`certifi==2026.11.20`, `PyJWT==2.15.1`, `dnspython==2.9.2`) |
| Frontend ESLint & TypeScript (`npx --no-install eslint .` & `tsc --noEmit --incremental false`) | All `frontend/` source | ESLint `0` errors; TypeScript `0` errors | `0` | Next.js `16` ESLint flat config (`eslint.config.mjs`) verified |
| `npm audit --omit=dev --json` & full `npm audit --json` | `frontend/node_modules` / `package-lock.json` (`next@16.3.1` verified on disk) | Prod: **3 vulnerable trees** (**1 Critical**, **2 High**); Full: **5 trees** (`2` Critical, `2` High, `1` Low) | `1` | Dependency tree scan; some advisories depend on Next.js Image/OG usage |

---

## 4. Detailed Findings Register

### F2-01 — Vulnerable Production Frontend Packages (`next@16.3.1`, `sharp`, `source-map-js`) Including Windows RCE & SSRF

- **Severity:** High
- **Confidence:** Confirmed
- **Affected Files & Lines:** `frontend/package.json:11-15` (`"next": "^16.0.0"`), resolved in `frontend/node_modules/next/package.json` (`16.3.1`), `frontend/package-lock.json` (`sharp`, `source-map-js`, dev `cross-spawn`, `minimatch`). No `next.config.*` exists in `frontend/`.
- **Code Path / Trigger:** Deploying or running `next start` / `next dev` (`frontend/package.json:6-8`) on Windows (`GHSA-p293-qw3h-jr36`) or enabling Next.js Image Optimization / `next/og` / App Router server features exposes unpatched framework endpoints and request handlers.
- **Explanation:** `npm audit --omit=dev --json` identifies three vulnerable production package trees in the locked frontend installation (`next` `16.3.1` affects ranges `16.0.0–16.4.4`; `sharp <=0.35.5-rc.1`; `source-map-js 1.0.0–1.2.1`):
  - `next`: Critical **Unauthenticated RCE on Windows-hosted servers** (`GHSA-p293-qw3h-jr36`, CVSS 9.0, CWE-22, `<16.3.3`), Critical **Image Optimization AVIF RCE** (`GHSA-2xp9-vwfh-vxw4`, `<16.3.3`), Critical **`next/og` ImageResponse RCE** (`GHSA-vcvr-r3jv-pc5j`, `<16.3.6`), High **SSRF in Image Optimization** (`GHSA-cjq9-62q9-8jv4`, CVSS 6.5, `<16.3.8`), plus 8 Moderate advisories (`GHSA-3w37-wq28-93x7`, `GHSA-4jqv-mc3x-m676`, `GHSA-f87g-xv8r-7p7x`, `GHSA-mcj8-r9mp-w47p`, `GHSA-vc7v-qv4w-wrv8`, `GHSA-7qx7-33qx-rqx2`, `GHSA-f3mh-rxg3-f5g2`, `GHSA-pc58-hwjq-p385`, `GHSA-rhh4-g77r-r9qj`) and 1 Low (`GHSA-39w2-rjm5-chcv`).
  - `sharp` (`GHSA-rgj7-g3m4-5g8c`, `GHSA-wq5f-xc86-pv6w`) and `source-map-js` (`GHSA-68fv-2mgg-jv7q`, CVSS 7.5 DoS). Dev tree also flags `cross-spawn` (Critical `GHSA-ghv9-86vm-4v8m`, `GHSA-m6qr-m48x-3xhh`, `GHSA-w3gc-668g-rf8f`) and `minimatch` (Low `GHSA-3924-r96c-gp9w`).
- **Preconditions / Realistic Attack Scenario:** An unauthenticated remote attacker sends crafted HTTP requests targeting Windows path traversal in Next.js server routing (`GHSA-p293-qw3h-jr36`) or framework metadata/optimization handlers against a live Windows-hosted PulseWatch frontend.
- **Impact:** Unauthenticated remote code execution on Windows hosts, server-side request forgery, cache poisoning, or event-loop denial of service.
- **Reachability:** **Directly reachable on Windows server deployments** for `GHSA-p293-qw3h-jr36`; `next/image` and `next/og` are not currently imported in `frontend/app/`, reducing direct exposure of those two paths unless Next.js built-in optimization routes remain active.
- **Existing Mitigations & Why Insufficient:** `frontend/app/page.tsx:1` uses client rendering (`"use client"`) and does not import `next/image` or `next/og`, but running `next@16.3.1` with default Next.js server handlers on Windows does not mitigate `GHSA-p293-qw3h-jr36` or framework-level routes.
- **Remediation:** Upgrade `next` to a patched `>=16.4.5` release (and update lockfile dependencies `sharp`, `source-map-js`, `cross-spawn`, `minimatch` via controlled `npm update` / `package.json` pin), add `frontend/next.config.ts` with `images: { unoptimized: true }` if image optimization is unused, and verify `npm audit --omit=dev` returns zero Critical/High advisories.
- **Suggested Regression Test:** Automated CI check running `npm audit --omit=dev --audit-level=high` and asserting `node_modules/next/package.json` version `>=16.4.5` (plus Next.js production build & smoke suite).

---

### F2-02 — Unthrottled Argon2 Authentication Endpoints Enable CPU DoS, Brute-Force, Account Enumeration & Registration Flooding

- **Severity:** High
- **Confidence:** Confirmed
- **Affected Files & Lines:** `backend/app/api/v1/auth.py:13-34` (`register`, `login`), `backend/app/core/security.py:10,15-20` (`PasswordHash.recommended()`, `hash_password`, `verify_password`), `backend/app/main.py:26-34` (absent rate-limit middleware).
- **Code Path / Trigger:** Unauthenticated HTTP `POST /api/v1/auth/login` or `POST /api/v1/auth/register` -> `auth.py:16-33` -> synchronous `pwdlib` Argon2 `hash()` / `verify()` + PostgreSQL `User`/`Workspace`/`WorkspaceMember` insertion (`auth.py:19-24`).
- **Explanation:** Neither `login` nor `register` has IP-based throttling, account-based backoff/lockout, CAPTCHA/bot protection, or concurrency caps. Every `/register` call with an unused email allocates CPU/memory for `PasswordHash.recommended()` (Argon2id) and commits three database rows (`users`, `workspaces`, `workspace_members`) with zero quota or verification. Existing emails immediately return HTTP `409 Conflict` (`"Email already registered"`, `auth.py:16-17`), revealing account existence. Every `/login` targeting an active account executes synchronous Argon2id verification on FastAPI's anyio worker threadpool.
- **Preconditions / Realistic Attack Scenario:** An unauthenticated attacker sends concurrent `POST /api/v1/auth/register` requests (flooding DB tables and exhausting CPU/threadpool workers) or runs an automated credential-stuffing/password-guessing loop against `/api/v1/auth/login` after enumerating valid accounts via `/register` `409` responses.
- **Impact:** Denial of service (FastAPI worker threadpool exhaustion from Argon2 CPU/RAM pressure), database storage exhaustion (`users`, `workspaces`, `workspace_members`), account enumeration, and high-throughput brute-force compromise of weak passwords.
- **Reachability:** Publicly reachable (`POST /api/v1/auth/login` and `/api/v1/auth/register` require no authentication).
- **Existing Mitigations & Why Insufficient:** Minimum password length `12` (`schemas/auth.py:8`) raises brute-force entropy for newly registered accounts, and generic `401 Invalid email or password` (`auth.py:32`) avoids login-time enumeration. Neither prevents CPU exhaustion, unbounded account/workspace creation, or `/register` `409` enumeration.
- **Remediation:** Enforce rate limiting (e.g., Redis sliding-window or reverse-proxy + FastAPI limiter keyed by client IP and normalized email) on `/login` and `/register`, add exponential lockout/cooldown on repeated failed logins, bound concurrent Argon2 hashes via an async semaphore/worker cap, and return generic registration responses or require email verification if enumeration is in threat model.
- **Suggested Regression Test:** Integration test verifying rapid repeated requests to `/api/v1/auth/login` and `/api/v1/auth/register` trigger HTTP `429 Too Many Requests` without starving unrelated endpoints.

---

### F2-03 — Incomplete Production `JWT_SECRET` Entropy Validation, No Token Revocation, and `localStorage` Token Storage

- **Severity:** Medium
- **Confidence:** Confirmed
- **Affected Files & Lines:** `backend/app/main.py:16-22` (`lifespan`), `backend/app/core/config.py:15` (`jwt_secret`), `backend/app/core/security.py:11-12,23-37` (`ALGORITHM`, `ACCESS_TOKEN_MINUTES`, `create_access_token`, `decode_access_token`), `backend/app/api/v1/deps.py:19-26` (`get_current_user`), `frontend/app/page.tsx:46,147-159,198,304`.
- **Code Path / Trigger:** Application startup checks only exact inequality with `"development-only-change-me"` (`main.py:18`); login issues stateless 30-minute JWT (`{"sub", "exp"}`) stored in browser `localStorage` (`pulsewatch_token`).
- **Explanation:**
  1. `lifespan()` only blocks `settings.jwt_secret == "development-only-change-me"`. Copying `.env.example:4` verbatim (`JWT_SECRET=replace-with-a-long-random-secret`), or using a short/empty secret in `APP_ENV=production`, passes startup (PyJWT emits only a runtime warning for HS256 keys under 32 bytes).
  2. JWT claims omit `jti`, `iat`, and `iss`/`aud`. Logging out (`frontend/app/page.tsx:147-159`) deletes only browser `localStorage`; there is no server-side revocation list, token version column on `User`, or refresh-token rotation, leaving stolen tokens valid until expiry (`30` minutes).
  3. Storing bearer JWTs in `localStorage` (`frontend/app/page.tsx:198,304`) exposes tokens to any script executing in the origin (unlike `HttpOnly; Secure; SameSite` cookies).
- **Preconditions / Realistic Attack Scenario:** (a) Operator deploys with `.env.example` secret or short HMAC key in production, allowing offline brute-force forging of `HS256` tokens; or (b) a future XSS vector or browser extension reads `localStorage.getItem("pulsewatch_token")` and continues using it even after the user clicks "Sign out".
- **Impact:** Token forgery (if weak secret used in production) or post-logout session hijacking for up to 30 minutes per issued token.
- **Reachability:** Reachable at application startup configuration and across all authenticated API calls (`Authorization: Bearer`).
- **Existing Mitigations & Why Insufficient:** Currently `frontend/app/` contains zero `dangerouslySetInnerHTML`/`innerHTML`/`eval` sinks and React escapes JSX text nodes, and `ACCESS_TOKEN_MINUTES` is capped at `30`, limiting blast radius—but startup still accepts known placeholders/short keys and tokens cannot be revoked server-side.
- **Remediation:** Reject empty, short (`len < 32`), and known example strings (`"replace-with-a-long-random-secret"`, `"development-only-change-me"`) in `lifespan()` for non-dev/test environments; add `jti`/`iat`/per-user `token_version` or Redis blocklist for server-side logout/password-change revocation; migrate frontend session auth to `HttpOnly; Secure; SameSite=Lax` cookies.
- **Suggested Regression Test:** Unit tests verifying `lifespan` rejects weak/example `JWT_SECRET` in `production` and that revoked/logged-out tokens return HTTP `401`.

---

### F2-04 — Unauthenticated Operational Health Endpoints Disclose Internal Telemetry & Enable Broker/DB Amplification

- **Severity:** Medium
- **Confidence:** Confirmed
- **Affected Files & Lines:** `backend/app/main.py:42-61` (`/health/ready`, `/health`), `backend/app/core/health.py:15-38,41-222` (`_probe_redis`, `_probe_celery_workers`, `collect_operational_health`).
- **Code Path / Trigger:** Unauthenticated `GET /health` or `GET /health/ready` -> `collect_operational_health(db)`.
- **Explanation:** Both `/health` and `/health/ready` execute unauthenticated and return `collect_operational_health(db)`, which: (1) runs 8 PostgreSQL aggregate queries (`OutboxEvent`, `Execution`, `ExecutionAttempt`, `Monitor` table counts/max timestamps, `health.py:70-139`), (2) opens a Redis connection and runs `ping()` (`health.py:18-26`), and (3) runs `celery_app.control.ping(timeout=0.75)` (`health.py:34`) which broadcasts over Redis pub/sub to every Celery worker. The JSON payload exposes `environment`, `workers_online` count, `scheduler_beat` state, `outbox_pending_count`, `oldest_pending_outbox_age_seconds`, `outbox_failed_count`, `stale_queued_executions`, `stale_running_executions`, `failed_executions_recent`, `overdue_active_monitors`, `last_scheduler_activity_at`, and `last_successful_probe_at`. Additionally, `/health/ready` (`health.py:210`) computes `"ready": db_status == "connected" and redis_status == "connected"`, ignoring `workers_online == 0` when determining readiness.
- **Preconditions / Realistic Attack Scenario:** Unauthenticated callers probe `/health` to map internal failure rates and worker inventory or repeatedly request `/health` to force Redis broker `control.ping` broadcasts and 8 PostgreSQL aggregate scans per request.
- **Impact:** Information disclosure of internal operational posture and queue backlog/failure metrics; unauthenticated DB and Celery-control broadcast amplification; potential false `ready=true` when API+Redis run with zero online workers.
- **Reachability:** Publicly accessible on `/health` and `/health/ready` without credentials.
- **Existing Mitigations & Why Insufficient:** Secrets/URLs/stack traces are sanitized and omitted (`health.py:44`), and probe timeouts are bounded at `0.75s`, which prevents credential leaks but neither gates telemetry behind auth nor caches/throttles expensive probes.
- **Remediation:** Restrict `/health` and `/health/ready` to minimal unauthenticated readiness (`status`, `ready`, DB/Redis booleans) or place full `pipeline` telemetry on an authenticated/internal-only diagnostics route; rate-limit/cache `_probe_celery_workers` (e.g., 5–10s TTL) so unauthenticated probes cannot flood Celery control broadcasts.
- **Suggested Regression Test:** API test asserting unauthenticated `GET /health/ready` returns minimal status fields without internal queue/failure metrics and uses cached worker probe state under burst requests.

---

### F2-05 — Global Single-Recipient Incident Email Routing Leaks Cross-Tenant Data & Allows Cleartext SMTP

- **Severity:** Medium
- **Confidence:** Confirmed
- **Affected Files & Lines:** `backend/app/core/config.py:19-26`, `backend/app/notifications/email.py:30-39,83-144` (`notifications_configured`, `send_incident_email`), `backend/app/workers/tasks.py:497-547` (`send_incident_notification`).
- **Code Path / Trigger:** Incident opened/resolved -> `OutboxEvent` dispatched -> `send_incident_notification` -> `send_incident_email` sends `monitor_name`, `monitor_url`, and `failure_code` to global `settings.notification_email`.
- **Explanation:** PulseWatch is a multi-tenant workspace SaaS, yet incident notifications have no workspace or monitor recipient model. All workspaces share one global `NOTIFICATION_EMAIL` (`email.py:123`), exposing every tenant's monitor names, target URLs, and failure states to one shared address if SMTP is configured. Furthermore, if `SMTP_USE_TLS=false` (`config.py:26`, `email.py:135-142`), `smtp.login()` transmits `smtp_username` and `smtp_password` over cleartext TCP without requiring TLS. (Additionally, `MonitorCreate.name` accepts `\r`/`\n` characters up to 120 chars; while Python `EmailMessage` rejects header newlines with `ValueError` rather than injecting headers, it would permanently fail notification delivery after 3 retries.)
- **Preconditions / Realistic Attack Scenario:** An operator enables SMTP notifications in a multi-workspace deployment, causing Workspace A and Workspace B alerts to be delivered to the same inbox; or disables `SMTP_USE_TLS` in a non-encrypted network path.
- **Impact:** Cross-tenant operational data leakage to a shared mailbox, inability for workspace owners to receive their own alerts securely, or plaintext SMTP credential exposure if `SMTP_USE_TLS=false`.
- **Reachability:** Reachable whenever `NOTIFICATION_EMAIL` and `SMTP_*` variables are configured in `.env`/environment.
- **Existing Mitigations & Why Insufficient:** Production `.env.example` leaves SMTP variables blank by default (`notifications_configured()` returns `False`, marking outbox events `SKIPPED`), and `sanitize_diagnostic_message` scrubs `smtp_password` in error logs (`security.py:66-67`). These disable notifications entirely rather than isolating tenants.
- **Remediation:** Add workspace-level notification channels/verified recipient addresses (`NotificationChannel` per workspace or monitor), enforce TLS (`STARTTLS` or `SMTP_SSL`) outside explicit local development, and strip/reject control characters (`\r`, `\n`) in `MonitorCreate.name` and `WorkspaceCreate.name`.
- **Suggested Regression Test:** Multi-tenant notification test verifying Workspace A incidents deliver only to Workspace A channels and reject `\r\n` control characters in monitor names.

---

### F2-06 — Trailing-Dot Hostname Mismatch Between Destination Validator and Pinned Transport

- **Severity:** Medium
- **Confidence:** Confirmed
- **Affected Files & Lines:** `backend/app/execution/destination.py:39` (`validate_destination`), `backend/app/execution/transport.py:25` (`PinnedNetworkBackend.connect_tcp`), `backend/app/execution/engine.py:311-318` (`run_http_check`).
- **Code Path / Trigger:** Monitor configured with valid trailing-dot FQDN (e.g., `https://example.com./health`) -> `validate_destination(current_url)` strips `.` (`hostname = parsed.hostname.rstrip(".").lower()`) -> `PinnedAsyncTransport("example.com", address)` -> `client.stream(method, "https://example.com./health")` passes `request.url.raw_host = b"example.com."` (`transport.py:70`) -> `PinnedNetworkBackend.connect_tcp(host="example.com.")` looks up `self._pinned_hosts.get("example.com.")` (`transport.py:25`) -> `None` -> raises `httpcore.ConnectError("Connection attempted without destination validation")` -> caught as `CONNECTION_ERROR` (`engine.py:364-365`).
- **Explanation:** `validate_destination()` intentionally normalizes trailing dots (`destination.py:39`) so `localhost.` cannot evade `.localhost` checks, and `MonitorCreate.validate_public_url` (`schemas/monitor.py:35`) stores the unstripped `str(payload.url)`. However, `PinnedNetworkBackend.connect_tcp()` does `host.lower()` without `.rstrip(".")` (or normalizing the URL passed to `client.stream`), breaking any valid monitor or redirect URL containing an FQDN trailing dot.
- **Preconditions / Realistic Attack Scenario:** A user creates a monitor or a monitored public endpoint returns a `Location` redirect containing an FQDN trailing dot (e.g., `https://status.example.com./`).
- **Impact:** Deterministic false-positive `CONNECTION_ERROR` failures and false incidents/downtime on valid public trailing-dot targets or redirects. (Note: Does *not* weaken SSRF blocking—it fails closed rather than bypassing pinning.)
- **Reachability:** Reproducible on any monitor URL or redirect target with a trailing dot on a public hostname.
- **Existing Mitigations & Why Insufficient:** Fail-closed guard in `transport.py:26-27` prevents unpinned connections, which stops SSRF but breaks legitimate trailing-dot FQDNs.
- **Remediation:** Normalize `host.rstrip(".").lower()` identically in `PinnedNetworkBackend.connect_tcp()` (or strip trailing dot on `request.url.host` only after matching, while keeping TLS SNI/Host header behavior tested).
- **Suggested Regression Test:** Add unit test in `test_destination_security.py` confirming a public FQDN with a trailing dot (`https://example.com./health` mocked to `93.184.216.34`) pins correctly rather than failing `PinnedNetworkBackend` lookup, while `http://localhost./` and `http://api.localhost./` remain rejected.

---

### F2-07 — Lease vs. Multi-Redirect Probe Window Inversion & Omitted Beat Schedule Entry for Outbox Stale Recovery

- **Severity:** Medium
- **Confidence:** Confirmed
- **Affected Files & Lines:** `backend/app/scheduler/service.py:18`, `backend/app/execution/engine.py:14,310-318`, `backend/app/workers/tasks.py:246-254,272,302-312`, `backend/app/workers/celery_app.py:21-34`, `backend/app/scheduler/tasks.py:16-20`, `backend/app/events/dispatcher.py:188`.
- **Code Path / Trigger:**
  1. `MonitorCreate` permits `timeout_seconds <= 60` (`schemas/monitor.py:26`), while `engine.py:14,310` loops `MAX_REDIRECTS + 1` = `6` hops each with a `timeout_seconds` timeout -> legitimate worst-case probe duration is `~360s` (`> 120s` scheduler lease at `scheduler/service.py:18`, and `> max(300, 60*2+60) = 300s` stale recovery cutoff at `workers/tasks.py:272,302-312`).
  2. `recover_stale_outbox_events_task` (`scheduler/tasks.py:16-20`) is defined as a Celery task but absent from `celery_app.conf.beat_schedule` (`celery_app.py:21-34`); recovery instead only runs inside `dispatch_pending_events` (`dispatcher.py:188`), which itself only runs synchronously inside `scheduler_tick` (`scheduler/tasks.py:13`).
- **Explanation:**
  - If a valid slow monitor (`timeout_seconds=60`) follows 3–5 slow redirects totaling `120–360s`, its 120s scheduler lease expires before the probe completes, permitting `claim_due_monitors` to issue a new `lease_token` and spawn an overlapping probe; if it exceeds `300s`, `recover_stale_executions` marks the still-running attempt `WORKER_LOST`, wasting work and discarding the valid response when the first worker finishes (`workers/tasks.py:151-162`).
  - Coupling outbox stale recovery strictly to `scheduler_tick` (without an independent Beat entry) means that if `scheduler_tick` skips a cycle or aborts during `claim_due_monitors`, stale `PROCESSING`/`PUBLISHED` notification events are not recovered independently on schedule, and `scheduler_tick` bears synchronous Redis publication latency (up to 100 sequential `.delay()` calls in one Beat task).
- **Preconditions / Realistic Attack Scenario:** Target endpoint has `timeout_seconds=60` and stalls `~35s` across 4 redirects (`~140s > 120s` lease), or stalls `~55s` across 6 hops (`~330s > 300s` stale recovery). Separately, transient `claim_due_monitors` exception skips `dispatch_pending_events` in `scheduler_tick`.
- **Impact:** Duplicate concurrent probes against slow multi-redirect endpoints, spurious `WORKER_LOST` execution churn (prevented from corrupting incidents only by lease-token fencing and `NON_ENDPOINT_FAILURE_CODES`), and delayed notification recovery if `scheduler_tick` is interrupted.
- **Reachability:** Reproducible with configurable `timeout_seconds=60` and slow multi-hop redirects.
- **Existing Mitigations & Why Insufficient:** `_execution_owns_monitor_lease` (`workers/tasks.py:38-44`) and `status == 'RUNNING'` row lock (`workers/tasks.py:151-162`) prevent state corruption when a lease is reclaimed or recovered early, which preserves correctness at the cost of redundant probes and lost observations; `dispatch_pending_events` catches broker outages cleanly (`dispatcher.py:204-226`) when reached.
- **Remediation:** Track an overall cumulative probe deadline across all redirect hops bounded by `timeout_seconds` (not per-hop `timeout_seconds`), scale `lease_expires_at` (`> max_probe_duration + margin`) dynamically from `timeout_seconds`, and register a dedicated `recover-stale-outbox-events` periodic entry in `celery_app.py` (separating or asynchronously triggering dispatch if batch volume grows).
- **Suggested Regression Test:** Unit test in `test_execution_streaming.py` asserting 6 slow redirects respect one cumulative `timeout_seconds` wall-clock deadline rather than `6 * timeout_seconds`, and `test_phase_d_operational.py` check verifying `recover-stale-outbox-events` is in `beat_schedule`.

---

### F2-08 — Missing Role-Based Authorization, Unpaginated List APIs, Unindexed Execution History & N+1 Frontend Polling

- **Severity:** Medium
- **Confidence:** Confirmed
- **Affected Files & Lines:**
  - Role gap: `backend/app/models/workspace.py:30` (`role`), `backend/app/api/v1/deps.py:32-41` (`require_workspace_member`).
  - Unbounded endpoints: `backend/app/api/v1/workspaces.py:11-20` (`list_workspaces`), `backend/app/api/v1/monitors.py:181-210` (`list_monitors`), `backend/app/api/v1/incidents.py:13-31` (`limit<=100`, no `offset` or `monitor_id` filter).
  - Indexing & unbounded growth: `backend/app/models/monitor.py:54-64,165-178` (`executions` index covers `(monitor_id, config_version, lifecycle_version)` only, lacking `(monitor_id, scheduled_at)` / `(monitor_id, completed_at)` for `ORDER BY scheduled_at DESC` at `executions.py:107` & `completed_at DESC` at `executions.py:61`; analytics aggregates all historical rows with no time window).
  - N+1 Polling: `frontend/app/page.tsx:48-82,233-256` (`POLL_INTERVAL_MS = 15_000`, `fetchLatestExecutionsBounded` executes up to `N` `GET .../executions/latest` HTTP requests after `fetchMonitors`).
- **Code Path / Trigger:** Authenticated workspace member triggers `GET /workspaces/{id}/monitors` or `PUT`/`DELETE` monitor; dashboard background loop refreshes every 15 seconds.
- **Explanation:** `WorkspaceMember` models `role` (`"owner"`), but `require_workspace_member` checks membership existence only—any future invited non-owner member could delete monitors or modify URLs. `GET /workspaces` and `GET /workspaces/{id}/monitors` return complete unbounded collections (with `list_monitors` loading up to `20 * N` recent executions into Python memory via `_load_recent_executions_by_monitor`). Meanwhile, `DashboardPage` fans out `1 + N` requests on every 15s tick to populate latest probe latencies, compounding API + DB load linearly with monitor count.
- **Preconditions / Realistic Attack Scenario:** Workspace accumulates hundreds of monitors or tens of thousands of historical `executions`; concurrent users keeping dashboard tabs open generate `~4 * (3 + N)` API calls/minute per tab while full-history analytics scans grow.
- **Impact:** Linear latency/memory degradation on dashboard polling and workspace analytics, inability to paginate incidents beyond top 100 or monitors at all, and zero RBAC distinction if multi-user invitations are enabled.
- **Reachability:** Active across all authenticated workspace API and frontend dashboard sessions.
- **Existing Mitigations & Why Insufficient:** Client-side `MonitorsView.tsx:34` paginates only in memory (`PAGE_SIZE = 10`) after downloading all monitors; `fetchLatestExecutionsBounded` caps concurrent browser requests to `4`, which limits socket burstiness but still generates `N` separate FastAPI + PostgreSQL roundtrips per cycle.
- **Remediation:** Enforce explicit role checks (`owner`/`admin` vs. `viewer`) before introducing workspace invitations; add `limit`/`offset` pagination to `GET /workspaces`, `GET /monitors`, and `GET /incidents`; embed optional `latest_execution` summary directly in `MonitorResponse` (already queried via `_load_recent_executions_by_monitor`) to eliminate `fetchLatestExecutionsBounded`; add composite descending index `(monitor_id, config_version, lifecycle_version, completed_at DESC)` and retention/time-windowed analytics.
- **Suggested Regression Test:** API pagination bounds test + assertion that `list_monitors` response exposes `latest_execution` (removing N+1 frontend calls) + role-enforcement unit test once non-owner roles are added.

---

### F2-09 — Non-Hardened Docker Compose Baseline & Missing HTTP Security / CORS Method Restrictions

- **Severity:** Low
- **Confidence:** Confirmed
- **Affected Files & Lines:** `docker-compose.yml:1-29`, `backend/app/main.py:27-34`.
- **Code Path / Trigger:** Deploying directly from `docker-compose.yml` or exposing FastAPI directly without an edge proxy adding security headers and `Host` validation.
- **Explanation:** `docker-compose.yml` runs Redis (`redis:7-alpine`) bound on `6379:6379` with no password (`--requirepass`), ACLs, or TLS, and Postgres (`postgres:17-alpine`) with `api_monitor:api_monitor` on `5432:5432`, without container memory/CPU limits. In `backend/app/main.py:27-34`, `CORSMiddleware` allows `allow_methods=["*"]` and `allow_headers=["*"]` with `allow_credentials=True` (for configured `cors_origins`), and FastAPI configures neither `TrustedHostMiddleware` nor HTTP security response headers (`X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`, CSP).
- **Preconditions / Realistic Attack Scenario:** Host port `6379` is reachable beyond localhost, or reverse proxy fails to strip/add security headers and allowed hosts.
- **Impact:** Expanded local/adjacent-network attack surface against unauthenticated Redis task queues and missing defense-in-depth browser headers.
- **Reachability:** Environment/deployment configuration dependent.
- **Existing Mitigations & Why Insufficient:** Default `cors_origins` restricts origin to `http://localhost:3000` (`config.py:16`), preventing arbitrary-origin credentialed CORS in default dev config, and `engine.py` uses `trust_env=False`.
- **Remediation:** Bind `docker-compose.yml` ports to `127.0.0.1` (`"127.0.0.1:5432:5432"`, `"127.0.0.1:6379:6379"`), enable Redis authentication (`requirepass`/ACL) and container resource limits for production manifests, tighten `CORSMiddleware` to explicit methods/headers (`GET, POST, PUT, DELETE, OPTIONS`, `Authorization, Content-Type`), and add security headers middleware + `TrustedHostMiddleware`.
- **Suggested Regression Test:** Test asserting security headers (`X-Content-Type-Options`, `X-Frame-Options`) appear on API responses and disallowed `Host` headers are rejected when configured.

---

### F2-10 — Minor Input Validation Edge Cases, Unused `assert`, `print()` Logging & Serial ML Training Loop

- **Severity:** Low
- **Confidence:** Confirmed
- **Affected Files & Lines:** `backend/app/api/v1/auth.py:20`, `backend/app/api/v1/workspaces.py:25`, `backend/app/api/v1/monitors.py:228,286`, `backend/app/ml/service.py:98` (Bandit `B101`), `backend/app/core/security.py:70` (Bandit `B110`), `backend/app/workers/tasks.py:258,398-438`, `frontend/app/components/IncidentsView.tsx:133`.
- **Code Path / Trigger:** Creating/updating resources with whitespace-only strings (`"   "`); running `python -O`; executing `execute_monitor` (`print("[ADAPTIVE] ...")`) or `train_anomaly_models` across many active monitors.
- **Explanation:**
  1. `RegisterRequest.workspace_name`, `WorkspaceCreate.name`, and `MonitorCreate.name` validate `min_length=1` *before* endpoints call `.strip()`, storing empty `""` names when whitespace-only strings are sent.
  2. Bandit flagged `B101` (`assert locked is not None` at `ml/service.py:98`, skipped under `-O`) and `B110` (`try...except Exception: pass` inside `sanitize_diagnostic_message` at `security.py:70`).
  3. `execute_monitor` writes telemetry via bare `print()` (`tasks.py:258`) instead of structured `logger.info()`, and `train_anomaly_models` (`tasks.py:398-438`) fits `IsolationForest` models sequentially inside one Beat task across all active monitors.
  4. UI copy at `IncidentsView.tsx:133` states *"Config changes and pauses cleanly supersede older incidents"*, whereas `pause_monitor` (`monitors.py:354-363`) leaves existing open incidents `OPEN` (unlike `update_monitor`, which sets `SUPERSEDED` on material change).
- **Preconditions / Realistic Attack Scenario:** Whitespace-only monitor/workspace names bypass length validation and produce blank UI/email labels; large monitor counts lengthen single `train_anomaly_models` task runs.
- **Impact:** Minor UI/notification data-hygiene defects, unformatted stdout logs, and Beat/worker tail latency under high monitor count.
- **Reachability:** Reachable through normal create/update APIs and worker Beat ticks.
- **Existing Mitigations & Why Insufficient:** IsolationForest failures are isolated per-monitor cleanly (`ml/service.py`), and `pause_monitor` intentionally fences incident state (`incidents/service.py:31-32`) even though open incidents stay open; only UI copy and validation hygiene drift.
- **Remediation:** Normalize `.strip()` inside Pydantic `@field_validator` rules (rejecting empty/control-char strings), replace `assert locked is not None` with explicit `RuntimeError`, switch `print("[ADAPTIVE] ...")` to `logger.info()`, fan out anomaly training per monitor if monitor scale grows, and align `IncidentsView.tsx` helper copy with pause semantics.
- **Suggested Regression Test:** Schema validation tests asserting `"   "` is rejected (`422 Unprocessable Entity`) on registration, workspace creation, and monitor creation.

---

### F2-11 — Zero Automated Frontend Test Suite & Unbounded `executions`/`outbox_events` Table Retention

- **Severity:** Low
- **Confidence:** Confirmed
- **Affected Files & Lines:** `frontend/package.json:5-10` (no `test` script or test runner files), `backend/app/models/monitor.py:54-64,165-178`.
- **Code Path / Trigger:** Regressions in `frontend/app/` React state, modals, URL validation, or session handling rely exclusively on `eslint`, `tsc`, and manual/ad-hoc browser verification; `executions` and terminal `outbox_events` (`DELIVERED`, `SKIPPED`, `FAILED`) grow without scheduled pruning.
- **Explanation:** Inspection confirms `frontend/` has zero `.test.*`/`.spec.*` suites and no Vitest/Jest/Playwright dependency in `frontend/package.json`. In the database schema, every check inserts `Execution` + `ExecutionAttempt` + `OutboxEvent` rows with no retention/partitioning task.
- **Preconditions / Realistic Attack Scenario:** Future UI edits regress auth error handling or client URL validation silently; long-running production deployments accumulate multi-million-row `executions` and `outbox_events` tables.
- **Impact:** Lower frontend regression confidence across changes; gradual PostgreSQL storage and analytics-scan growth over months.
- **Reachability:** Structural/lifecycle gap across frontend maintenance and long-term DB operations.
- **Existing Mitigations & Why Insufficient:** Backend has 278 collected tests covering API, worker, streaming, and tenant isolation; TypeScript strict compilation catches type mismatches, not behavioral regressions.
- **Remediation:** Add Vitest + React Testing Library tests covering `validateMonitorUrlClient`, auth expiry/logout flow, workspace switching isolation, and modal state transitions; schedule retention cleanup/archival for aged `outbox_events` and historical `executions`.
- **Suggested Regression Test:** CI step running `npm test` (Vitest) alongside `eslint .` and `tsc --noEmit`.

---

## 5. Authentication & Authorization Assessment

- **Verified Strong Controls:**
  - Passwords hashed with Argon2id via `pwdlib` (`PasswordHash.recommended()`, `core/security.py:10,15-20`).
  - JWT algorithm explicitly pinned to `algorithms=["HS256"]` (`decode_access_token`, `core/security.py:30`), verifying expiry (`exp`) and active user status (`deps.py:24`).
  - Workspace scoping enforced across monitors, executions, incidents, and analytics via `require_workspace_member` (`deps.py:32-41`), deliberately returning `404 Workspace not found` to hide cross-tenant existence (`deps.py:39-40`).
- **Identified Weaknesses:** Missing rate limiting & account enumeration (`F2-02`), incomplete `JWT_SECRET` entropy validation & absent token revocation / `localStorage` storage (`F2-03`), unused `WorkspaceMember.role` authorization (`F2-08`), and unauthenticated `/health` telemetry (`F2-04`).

---

## 6. Outbound HTTP Execution & SSRF Assessment

- **Verified Strong Controls (98 non-DB tests passed in this session):**
  - Dual-layer SSRF boundary: schema-level validation (`MonitorCreate.validate_public_url`, `schemas/monitor.py:29-44`) plus authoritative runtime validation (`validate_destination`, `execution/destination.py:19-58`) using Python `ipaddress.is_global` across DNS records, blocking private, loopback, link-local, CGNAT, multicast, unspecified, IPv4-mapped IPv6, and embedded credentials.
  - DNS rebinding protection: `PinnedAsyncTransport` + `PinnedNetworkBackend` (`execution/transport.py:12-89`) connects TCP directly to the single prevalidated IP while preserving hostname SNI/cert validation (`verify=True`, `trust_env=False`, HTTP/2 disabled, Unix sockets rejected, explicit `ConnectError` fail-closed).
  - Redirects disabled in HTTPX (`follow_redirects=False`, `engine.py:316`) and validated hop-by-hop up to `MAX_REDIRECTS = 5` via `urljoin` + `validate_destination`.
  - Memory-hardened bounded streaming & decompression (verified per Phases F.1.3 & F.1.6): `aiter_raw()`, `MAX_RESPONSE_BYTES = 1_048_576`, `MAX_RAW_RESPONSE_BYTES = 1_114_112`, `MAX_ENCODING_LAYERS = 4`, `MAX_ENCODING_TOKENS = 32`, `MAX_INTERMEDIATE_DECOMPRESSED_BYTES = 3_342_336`, iterative non-recursive pipeline, `deque` buffer eliminating quadratic `unused_data` copying, and `HEAD` body-decoder bypass.
- **Identified Weaknesses:** Trailing-dot hostname mismatch in `PinnedNetworkBackend.connect_tcp` (`F2-06`) and per-hop vs. cumulative redirect timeout budget exceeding 120s lease / 300s stale recovery (`F2-07`).

---

## 7. Scheduler, Worker, Outbox & Concurrency Reliability Assessment

- **Verified Strong Controls:**
  - `claim_due_monitors` (`scheduler/service.py:10-63`) uses `with_for_update(skip_locked=True)` + `UniqueConstraint("monitor_id", "scheduled_at")` (`models/monitor.py:57`), and advances `next_check_at = max(now, scheduled_at) + ...` to avoid backlog storms.
  - `execute_monitor` (`workers/tasks.py:59-265`) guards duplicate Celery delivery atomically via `UPDATE ... WHERE status IN ('QUEUED', 'PENDING') RETURNING monitor_id`, fences lease ownership via `_execution_owns_monitor_lease`, uses `db.flush()` prior to `evaluate_execution()` so `autoflush=False` sessions observe current failure status (`tasks.py:212`, `incidents/service.py:67-68`), and isolates stale `config_version`/`lifecycle_version`/paused monitors.
  - `dispatch_pending_events` (`events/dispatcher.py:180-254`) pairs `(event_id, claim_token)` fencing, narrows `_BROKER_OUTAGE_EXCEPTIONS` cleanly without bare `OSError`, short-circuits batches on broker outages, and preserves primary publication exceptions via `add_note()` on secondary release failures.
  - `train_monitor_anomaly_snapshot` (`ml/service.py`) uses `ON CONFLICT DO NOTHING` + `FOR UPDATE` + freshness ordering (`last_execution_id` / timestamp) so slow/failed training cannot clobber newer `READY` snapshots, and keeps `GET /analytics/anomaly` strictly read-only.
- **Identified Weaknesses:** `lease_until` (`120s`) and `recover_stale_executions` (`300s`) are shorter than `6 * 60s` worst-case multi-redirect probes (`F2-07`), `recover_stale_outbox_events_task` lacks an independent Beat entry (`F2-07`), `train_anomaly_models` executes serially inside one Beat task (`F2-10`), and `execute_monitor` prints telemetry via stdout (`F2-10`).

---

## 8. Database Schema & Migration Integrity Assessment

- **Verified Parity:** All 6 Alembic revisions (`0001_initial` → `0006_phase_b`) map cleanly to ORM models in `backend/app/models/` (`users`, `workspaces`, `workspace_members`, `monitors`, `executions`, `execution_attempts`, `incidents`, `anomaly_snapshots`, `outbox_events`), including partial unique active-incident index (`uq_active_incident_per_monitor`), unique `(monitor_id, config_version)` snapshot constraint, `ON DELETE CASCADE` foreign keys, and safe server defaults for Phase B columns. Offline SQL generation (`upgrade head --sql` and `downgrade 0006_phase_b:base --sql`) exited `0`.
- **Identified Weaknesses:** `executions` lacks a composite descending time-ordered index `(monitor_id, config_version, lifecycle_version, completed_at DESC)` / `(monitor_id, scheduled_at DESC)` (`F2-08`), `outbox_events.aggregate_id` has no FK and terminal `outbox_events`/`executions` lack retention cleanup (`F2-11`), and whitespace-only names pass schema validation (`F2-10`).

---

## 9. Frontend Security & Runtime Contract Assessment

- **Verified Strong Controls:** Static inspection and Semgrep scanning confirm **0** occurrences of `dangerouslySetInnerHTML`, `innerHTML`, `eval`, `document.cookie`, `window.open`, or `sessionStorage`. Monitor URLs and names render inside JSX text nodes (auto-escaped; no `<a href={monitor.url}>` `javascript:` sink). `frontend/app/lib/health.ts`, `format.ts`, `types.ts`, and `OverviewAndAnalyticsView.tsx` align cleanly with the backend's unified eight-state health model, `config_version`/`lifecycle_version` scoping, and `AbortController` request cancellation (`api.ts`, `MonitorDetailsModal.tsx`, `page.tsx`). ESLint (`0` errors) and TypeScript `tsc --noEmit` (`0` errors) pass cleanly.
- **Identified Weaknesses:** `next@16.3.1` + `sharp` + `source-map-js` dependency advisories (`F2-01`), `localStorage` bearer token persistence (`F2-03`), `1 + N` polling fan-out every 15 seconds (`F2-08`), inaccurate helper copy regarding pause supersession (`F2-10`), zero automated frontend tests (`F2-11`), and 2 Semgrep taint fixpoint timeouts (`MonitorDetailsModal.tsx:46`, `MonitorsView.tsx:36`) noted as partial static coverage.

---

## 10. Infrastructure, Configuration & Supply-Chain Posture

- **Python Backend:** `pip-audit` reports **0 runtime application CVEs** across `.venv` after Phase F.1.5.1 upgrades (`certifi==2026.11.20`, `PyJWT==2.15.1`, `dnspython==2.9.2`); only packaging tool `pip==26.1.2` (`PYSEC-2026-3721`) remains flagged.
- **Frontend Node/npm:** `npm audit --omit=dev --json` reports **3 vulnerable trees** (`1` Critical, `2` High — `next@16.3.1`, `sharp`, `source-map-js`), and full audit adds `cross-spawn` (Critical) and `minimatch` (Low).
- **Secrets & Runtime Config:** Root `.env` was preserved untouched (not modified or exposed). Production configuration depends on operator overrides for `JWT_SECRET`, `DATABASE_URL`, `REDIS_URL`, `CORS_ORIGINS`, and `SMTP_*`; `docker-compose.yml` exposes unauthenticated Redis and hardcoded dev DB credentials suitable only for local development (`F2-09`), and SMTP notifications rely on a single global recipient (`F2-05`).

---

## 11. Prioritized Remediation Plan

| Priority | Finding | Severity | Recommended action | Dependencies |
|---|---|---|---|---|
| **P0** | **F2-01** (`next@16.3.1` & prod npm CVEs) | High | Upgrade `next` to `>=16.4.5` (updating `sharp`, `source-map-js`, `cross-spawn`, `minimatch` in `package-lock.json`); add `next.config.ts` with `images: { unoptimized: true }` if unused; verify `npm audit --omit=dev`. | Frontend build & ESLint/TS checks |
| **P0** | **F2-02** (Auth/register rate limit & CPU DoS) | High | Add Redis-backed / IP+account rate limiting & login backoff on `/api/v1/auth/login` and `/api/v1/auth/register`, cap concurrent Argon2 hashes, and mitigate `/register` `409` email enumeration. | Redis availability / proxy IP headers (`X-Forwarded-For` trust boundary) |
| **P1** | **F2-03** (`JWT_SECRET` check, revocation & `localStorage`) | Medium | Validate `len(jwt_secret) >= 32` and reject `.env.example` placeholder in prod `lifespan()`; add `jti`/token revocation or server session invalidation on logout; move web auth token to `HttpOnly; Secure; SameSite` cookie. | Auth endpoints & frontend `api.ts`/`page.tsx` |
| **P1** | **F2-04** (`/health` telemetry disclosure & ping amplification) | Medium | Strip sensitive pipeline counts from unauthenticated `/health` & `/health/ready` (or protect behind auth), cache `_probe_celery_workers`, and review whether `/health/ready` requires workers online. | Monitoring & LB healthcheck contract |
| **P1** | **F2-06** (Trailing-dot URL failure in transport) | Medium | Normalize `host.rstrip(".").lower()` in `PinnedNetworkBackend.connect_tcp()` (consistent with `validate_destination()`) and add SSRF/public trailing-dot regression tests. | None (self-contained in `transport.py`) |
| **P1** | **F2-07** (Lease vs. redirect deadline & Beat outbox task) | Medium | Apply one cumulative `timeout_seconds` deadline across redirects in `run_http_check()`, scale scheduler lease duration above max probe time, and register `recover-stale-outbox-events` in `beat_schedule`. | `engine.py`, `scheduler/service.py`, `celery_app.py` |
| **P2** | **F2-05** (Single global email & plaintext SMTP option) | Medium | Introduce workspace-scoped notification recipients/channels, enforce TLS when SMTP auth is enabled outside local dev, and disallow control chars in names. | Alembic migration + workspace settings UI |
| **P2** | **F2-08** (RBAC, list pagination, index & N+1 polling) | Medium | Add `limit`/`offset` to `/workspaces` & `/monitors`, return optional `latest_execution` on `MonitorResponse` to drop 15s N+1 polling, add `(monitor_id, config_version, lifecycle_version, completed_at DESC)` index, and enforce role checks when invites are added. | API schema sync + Alembic index migration |
| **P3** | **F2-09** (Docker Compose & HTTP security headers) | Low | Bind compose ports to `127.0.0.1`, require Redis auth/ACL in non-dev, narrow `allow_methods`/`allow_headers` in CORS, and add security headers + `TrustedHostMiddleware`. | Reverse proxy / deployment topology |
| **P3** | **F2-10** (Whitespace names, `assert`, `print`, serial ML) | Low | Strip and reject whitespace-only names in Pydantic validators, replace `assert` (`ml/service.py:98`) with `RuntimeError`, use `logger.info` (`tasks.py:258`), parallel/queue ML fits if needed, and fix pause helper text in `IncidentsView.tsx:133`. | None |
| **P3** | **F2-11** (Frontend tests & DB retention) | Low | Add Vitest + React Testing Library UI regression tests (`validateMonitorUrlClient`, auth/workspace switching) and scheduled retention cleanup for old `executions` and terminal `outbox_events`. | Frontend devDependencies (`vitest`) |

---

## 12. Reconciliation With Previous Audit Reports (Phase E and F.1.3–F.1.6)

| Prior Item | Previous Status (Phase E / F.1.4) | Current Observed Status (Phase F.2) | Notes |
|---|---|---|---|
| **Phase E GAP-01** (`engine.py` response buffering) | Critical / Open in Phase E | **CLOSED** | Resolved across F.1.1, F.1.3, and F.1.6 (`deque` unused-data fix); verified by `test_execution_streaming.py` in the 98 passing non-DB tests |
| **Phase F.1.4 Advisories** (`certifi`, `PyJWT`, `dnspython` 19 CVEs) | Open in F.1.4 | **CLOSED** | Remediated in F.1.5.1 (`certifi==2026.11.20`, `PyJWT==2.15.1`, `dnspython==2.9.2`); confirmed `0` app runtime CVEs in current `pip-audit` |
| **Phase E GAP-13** (`transport.py:25` trailing-dot mismatch) | Open in Phase E | **STILL OPEN (`F2-06`)** | Re-verified in `destination.py:39` vs. `transport.py:25` |
| **Phase E GAP-05 / GAP-06 / GAP-07** (SMTP routing, Auth/JWT/CORS, Health/Docker) | Open in Phase E | **STILL OPEN (`F2-02`–`F2-05`, `F2-09`)** | Refined in Phase F.2: auth rate-limit/CPU-DoS elevated to High (`F2-02`) |
| **Phase E GAP-08 / GAP-11 / GAP-12** (Frontend tests, DB indexes/retention, ML `print()`/serial loop) | Open in Phase E | **STILL OPEN (`F2-08`, `F2-10`, `F2-11`)** | Verified `MonitorResponse` / `list_monitors` pagination & frontend N+1 `fetchLatestExecutionsBounded` still active |
| **New in F.2 (`F2-01`)** (`next@16.3.1` & npm audit) | Not flagged as High/Critical in Phase E | **NEW HIGH (`F2-01`)** | Newly surfaced by `npm audit --omit=dev --json` on locked `next@16.3.1` (Windows RCE `GHSA-p293-qw3h-jr36` et al.) |
| **New in F.2 (`F2-07`)** (Redirect wall-time vs. lease + Beat outbox entry) | Partially noted (`celery_app.py`) | **CONFIRMED MEDIUM (`F2-07`)** | Confirmed `6 * 60s = 360s` > `120s` lease & `300s` stale recovery cutoff |

---

## 13. Verification Coverage, Exclusions & Limitations

- **Live Database / PostgreSQL Suites Not Executed:** Consistent with Phase F.2's strict non-execution / read-only database rule (`5432`, `5433`, `5434` untouched), pytest collected `278` tests, and `98` non-DB tests ran (`test_destination_security.py`, `test_execution_streaming.py`, `test_worker_reliability.py`, `test_dependency_security_regression.py`), while PostgreSQL-backed integration tests (`test_dashboard_projection.py`, `test_incident_lifecycle.py`, `test_outbox_reliability.py`, `test_phase_b_monitoring_intelligence.py`, `test_phase_d_operational.py`, `test_tenant_isolation.py`, `test_test_isolation_safety.py`) were not re-executed in this phase.
- **No Live Runtime Service Probing:** API, Next.js SSR/production server, Redis, and Celery workers were not started, restarted, or dynamically fuzzed during Phase F.2.
- **Semgrep Scanner Coverage:** All telemetry disabled (`--metrics=off`). Community rulepacks (`p/python`, `p/security-audit`, `p/typescript`, `p/react`) executed 200 rules on all 50 `backend/app/` files (`0` findings) and 89 rules on all 15 `frontend/app/` files (`0` findings), with two fixpoint timeouts on `javascript.express.security.injection.raw-html-format.raw-html-format` (`MonitorDetailsModal.tsx:46`, `MonitorsView.tsx:36`) supplemented by direct manual inspection of JSX sinks (`0` `dangerouslySetInnerHTML`/`innerHTML`).

---

## 14. Installed Skills Applied

The following skills from the workspace/user skill inventory (`C:\Users\Evaan\.agents\skills\`) were reviewed and applied directly to this audit:

| Skill | File Path | Concrete Influence on Phase F.2 Audit |
|---|---|---|
| `investigate-first` | `C:\Users\Evaan\.agents\skills\investigate-first\SKILL.md` | Enforced baseline capture, source inspection across all backend/frontend boundaries, and empirical verification prior to writing findings |
| `audit-context-building` | `C:\Users\Evaan\.agents\skills\audit-context-building\SKILL.md` | Guided end-to-end call-chain tracing (e.g., `engine.py` -> `destination.py` -> `transport.py`, `auth.py` -> `security.py`, `scheduler` -> `workers`) and strict separation of confirmed bugs vs. design trade-offs |
| `variant-analysis` | `C:\Users\Evaan\.agents\skills\variant-analysis\SKILL.md` | Extended individual discoveries across sibling surfaces (`list_workspaces` + `list_monitors` pagination; `RegisterRequest.workspace_name` + `WorkspaceCreate.name` + `MonitorCreate.name` `.strip()` defects; both `/health` + `/health/ready`) |
| `sharp-edges` | `C:\Users\Evaan\.agents\skills\sharp-edges\SKILL.md` | Highlighted subtle failure modes in security-adjacent boundaries (`JWT_SECRET` single-string check vs. `.env.example`, trailing-dot lookup asymmetry, per-hop vs. cumulative redirect timeout vs. lease duration) |
| `supply-chain-risk-auditor` | `C:\Users\Evaan\.agents\skills\supply-chain-risk-auditor\SKILL.md` | Structured dual-ecosystem audit (`pip-audit` on `.venv` + `npm audit --omit=dev` on `frontend`), distinguishing packaging tools (`pip 26.1.2`) from production runtime RCE/SSRF exposure (`next@16.3.1`) |
| `semgrep` | `C:\Users\Evaan\.agents\skills\semgrep\SKILL.md` | Enforced `--metrics=off`, explicit rule/target counts, and accurate disclosure of the two frontend taint fixpoint timeouts |
| `verify-and-stop` | `C:\Users\Evaan\.agents\skills\verify-and-stop\SKILL.md` | Kept the audit strictly read-only except for the authorized deliverable report and enforced SHA-256 post-audit integrity verification |
| `caveman` | `C:\Users\Evaan\.agents\skills\caveman\SKILL.md` | Applied strictly to chat responses per user instruction while keeping this persisted Markdown report in standard clear technical prose per the skill's Boundaries section |

*Note: `entry-point-analyzer` was inspected and explicitly excluded because its `SKILL.md` limits scope to smart-contract codebases.*

---

## 15. Recommended Next Phase

Execute **Phase F.3 — Targeted Production Security Remediation**, scoped narrowly to the **P0** and **P1** items (`F2-01`, `F2-02`, `F2-03`, `F2-04`, `F2-06`, `F2-07`):
1. Upgrade `next` (`>=16.4.5`) and vulnerable production npm dependencies in `frontend/` and verify clean `npm audit --omit=dev`, `eslint`, `tsc`, and `next build`.
2. Add rate limiting, Argon2 concurrency bounds, and enumeration/entropy hardening to FastAPI auth & `lifespan()`.
3. Narrow unauthenticated `/health` & `/health/ready` output and cache Celery worker probes.
4. Fix `PinnedNetworkBackend` trailing-dot normalization, bound total HTTP redirect probe wall-time beneath lease duration, and register `recover_stale_outbox_events` on Celery Beat.
