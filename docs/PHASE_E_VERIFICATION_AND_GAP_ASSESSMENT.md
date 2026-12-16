# PulseWatch — Phase E: Unified Regression Verification & Technical Gap Assessment

**Assessment Date:** 2026-12-12  
**Repository:** `C:\Users\Evaan\OneDrive\Desktop\api-monitor`  
**Execution Mode:** Strictly Read-Only (single authorized new report artifact)  
**Git Baseline:** `main` @ `1c5f57d049861b4914c7d41510ad4fe9f6770dfe` (`1c5f57d backup: stable PulseWatch state before product development`)

---

## 1. Executive Summary

PulseWatch has progressed substantially beyond its `1c5f57d` baseline and legacy Django prototype into an operational FastAPI + PostgreSQL + Celery/Redis + Next.js 16 monitoring platform with strong transactional reliability engineering. Read-only inspection of the current source confirms that deterministic HTTP execution, `SKIP LOCKED` scheduler leasing, lease-token worker fencing, configuration and lifecycle versioning (`config_version` / `lifecycle_version`), 8-state health evaluation, transactional outbox dispatching with broker-outage short-circuiting, and background concurrency-safe anomaly snapshots are genuinely implemented in code.

Static checks pass cleanly across both stacks:
- **Backend Ruff (`ruff check --no-cache backend`):** Passed (`rc=0`).
- **Backend Pytest Collection (`pytest backend/tests --collect-only -q -p no:cacheprovider`):** `211` tests collected cleanly (`rc=0`) without opening database connections at collection time.
- **Alembic Offline SQL (`alembic -c backend/alembic.ini upgrade head --sql` and `downgrade 0006_phase_b:base --sql`):** Both succeeded (`rc=0`) with complete structural parity across all 9 ORM tables.
- **Frontend ESLint (`npx --no-install eslint .`) & TypeScript (`npx --no-install tsc --noEmit --incremental false`):** Both passed (`rc=0`).

At the same time, source inspection surfaced **concrete engineering defects and production-readiness gaps** that prevent immediate production sign-off:
1. **HTTP Response Buffering DoS (`P0` / High Security):** `backend/app/execution/engine.py` (`run_http_check`) calls `await client.request(...)` instead of `client.stream(...)`, buffering the entire target response in worker RAM *before* checking `MAX_RESPONSE_BYTES = 1_048_576`.
2. **Unmigrated & Unverified Application Database (`P1`):** `backend/alembic/env.py` targets `localhost:5432/api_monitor`, whose migration state remains **Blocked / Unknown** (database access prohibited in Phase E).
3. **Uncommitted Working Tree & Repository Clutter (`P1`):** `48` modified/untracked Git entries remain uncommitted on top of `1c5f57d`, alongside historical artifacts (`codex_changes.txt`, `reliability-review.zip`) and Next.js auto-generated files (`frontend/AGENTS.md`, `frontend/CLAUDE.md`).
4. **Frontend Automated Test Absence & UI/Contract Mismatches (`P1`–`P2`):** Zero automated unit/component/E2E test files exist in `frontend/`; `AnalyticsView` displays `0` instead of unavailable (`—`) when analytics are `null`; `getAdaptivePresentation` in `frontend/app/lib/health.ts` maps legacy adaptive enum names (`BASELINE`, `ACCELERATED`, `RECOVERING`, `BACKOFF`) instead of backend `choose_next_interval` states (`STABLE`, `SLOW`, `DEGRADED`, `FAILING`); `fetchLatestExecutionsBounded` performs `N` per-monitor API calls on every 15-second poll; and workspace creation (`createWorkspace`) is wired in `api.ts` but unexposed in the UI.
5. **Single-Tenant Email Notifications & Minimal Operational Controls (`P1`–`P2`):** Email alerts route to one global `NOTIFICATION_EMAIL` setting across all tenants, `train_anomaly_models` fits models synchronously inside one serial Beat task, no production container/process deployment specs or retention/rollup jobs exist, and `/health/ready` reports ready even with zero online Celery workers.

---

## 2. Verification Scope and Limitations

Every conclusion in this report is explicitly tagged by its epistemic basis:

| Tag | Meaning |
| --- | --- |
| **Verified** | Directly observed in current repository files, AST/ORM analysis, or read-only CLI checks executed during Phase E. |
| **Historical** | Claimed by earlier Phase A–D.5.2 / Frontend runtime reports; **not** re-executed in Phase E because runtime tests, DB connections, and builds were prohibited. |
| **Inferred** | Engineering conclusion deduced directly from inspecting control flow, queries, and schemas. |
| **Blocked** | Requires prohibited actions (connecting to PostgreSQL `5432`/`5433`/`5434`, running DB-backed `pytest`, running `next build`, sending live emails, or inspecting Redis). |

### Safety Boundaries Respected
- No application source, tests, configurations, or existing docs were edited.
- Only this new file (`docs/PHASE_E_VERIFICATION_AND_GAP_ASSESSMENT.md`) was created.
- Zero database connections were made to ports `5432`, `5433`, or `5434`.
- Zero `pytest` tests were executed (`--collect-only` only).
- Zero packages were installed, zero processes were started/stopped/killed, and zero Git index mutations occurred.

### Installed Skills Consulted
Per the Phase E skills requirement and `C:\Users\Evaan\Downloads\skills.md` (present locally), the following skills were read and applied strictly within read-only boundaries:
- **`investigate-first`** (`C:\Users\Evaan\.agents\skills\investigate-first\SKILL.md`): Guided evidence-first source tracing across execution boundaries, transactions, and frontend/backend contracts without premature fixes.
- **`verify-and-stop`** (`C:\Users\Evaan\.agents\skills\verify-and-stop\SKILL.md`): Kept checks tightly bounded to non-mutating static gates and exact pass/fail/blocked reporting.
- **`migration`** (`C:\Users\Evaan\.agents\skills\migration\SKILL.md`): Structured read-only review of Alembic upgrade/downgrade paths, server defaults, lock risks, and backward compatibility.
- **`graphify`** (`C:\Users\Evaan\.agents\skills\graphify\SKILL.md`): Confirmed `graphify-out/graph.json` does not exist; followed fast-path guidance to inspect code relationships via AST, grep, and `read_file` without installing `graphifyy` or writing `graphify-out/`.
- **`find-docs`** (`C:\Users\Evaan\.agents\skills\find-docs\SKILL.md`): Provided documentation verification conventions without mutating repo packages.

---

## 3. Current Git and Repository State

**Verified** via `git rev-parse`, `git log -1`, `git status --short`, `git diff --stat`, and directory inspection:
- **Branch:** `main`
- **HEAD:** `1c5f57d049861b4914c7d41510ad4fe9f6770dfe`
- **Latest Commit:** `1c5f57d backup: stable PulseWatch state before product development`
- **Status Count:** `48` entries (`26` modified tracked `M`, `22` untracked `??`, `0` deleted, `0` renamed) — unchanged since the previous consolidation audit (`48` entries).
- **Diff Stat (`git diff --stat`):** `26 files changed, 8942 insertions(+), 4205 deletions(-)` (with Windows LF/CRLF warnings on modified files).

### Complete Modified & Untracked Inventory (48 Entries)

| Path | Git | Size / Scope | Classification | Notes |
| --- | --- | --- | --- | --- |
| `.env.example` | `M` | +10 lines | Configuration | Added `NOTIFICATION_EMAIL`, `SMTP_*` template vars |
| `.gitignore` | `M` | +1 line | Configuration | Added `*.tsbuildinfo` |
| `backend/pyproject.toml` | `M` | +2 lines | Configuration | Added `numpy>=1.26,<3`, `scikit-learn>=1.4,<2` |
| `backend/app/api/v1/analytics.py` | `M` | 213 lines | Application source | Workspace & monitor analytics + read-only anomaly endpoint |
| `backend/app/api/v1/executions.py` | `M` | 117 lines | Application source | `/executions/latest` (config/lifecycle-scoped) & paginated `/executions` |
| `backend/app/api/v1/monitors.py` | `M` | 438 lines | Application source | Monitor CRUD, batch projection, config/lifecycle versioning |
| `backend/app/api/v1/router.py` | `M` | 12 lines | Application source | Registers `analytics.workspace_router` |
| `backend/app/core/config.py` | `M` | 36 lines | Configuration | Pydantic settings incl. `notification_email` and `smtp_*` |
| `backend/app/core/security.py` | `M` | 73 lines | Application source | Argon2 hashing, HS256 JWT, `sanitize_diagnostic_message` |
| `backend/app/events/dispatcher.py` | `M` | 348 lines | Application source | Outbox claim fencing, recovery, outage short-circuit |
| `backend/app/incidents/service.py` | `M` | 110 lines | Application source | Threshold/recovery evaluator + lifecycle/config fencing |
| `backend/app/main.py` | `M` | 61 lines | Application source | FastAPI CORS, lifespan check, `/health*` endpoints |
| `backend/app/models/monitor.py` | `M` | 178 lines | Application source | `Monitor`, `Execution`, `ExecutionAttempt`, `Incident`, `AnomalySnapshot`, `OutboxEvent` |
| `backend/app/scheduler/service.py` | `M` | 67 lines | Application source | `SKIP LOCKED` claim + lease token creation + outbox insertion |
| `backend/app/scheduler/tasks.py` | `M` | 20 lines | Application source | Celery Beat `scheduler_tick` & `recover_stale_outbox_events` |
| `backend/app/schemas/execution.py` | `M` | 53 lines | Application source | `ExecutionResponse`, `IncidentResponse`, analytics schemas |
| `backend/app/schemas/monitor.py` | `M` | 70 lines | Application source | `MonitorCreate` SSRF check, `HealthState` Literal, `MonitorResponse` |
| `backend/app/workers/celery_app.py` | `M` | 35 lines | Configuration | Celery config (`acks_late`, `beat_schedule`, `result_backend=None`) |
| `backend/app/workers/tasks.py` | `M` | 692 lines | Application source | `execute_monitor`, stale recovery, anomaly training, SMTP task |
| `backend/tests/test_destination_security.py` | `M` | 236 lines | Automated tests | SSRF, DNS rebinding, redirect validation unit tests |
| `frontend/app/layout.tsx` | `M` | 15 lines | Application source | Root layout & PulseWatch metadata |
| `frontend/app/page.tsx` | `M` | 747 lines | Application source | Dashboard shell, auth bootstrap, polling, modal orchestration |
| `frontend/app/styles.css` | `M` | 1,552 lines | Application source | Dark technical console styles & semantic tones |
| `frontend/next-env.d.ts` | `M` | 7 lines | Generated artifact | Managed by Next.js build/dev typegen |
| `frontend/package.json` | `M` | 24 lines | Configuration | Added `eslint`, `eslint-config-next`, `"lint": "eslint ."` |
| `frontend/package-lock.json` | `M` | +5,404 lines | Configuration | Lockfile resolution for ESLint 9 & Next ESLint config |
| `backend/alembic/versions/0005_outbox_reliability.py` | `??` | 51 lines | Database migration | `0005_outbox` columns + `ix_outbox_events_claimed_at` |
| `backend/alembic/versions/0006_phase_b_monitoring_intelligence.py` | `??` | 114 lines | Database migration | `0006_phase_b` versioning, lease tokens, `anomaly_snapshots` |
| `backend/app/adaptive/` (`__init__.py`, `health.py`, `policy.py`) | `??` | 8,146 B | Application source | Unified 8-state evaluator & adaptive interval policy |
| `backend/app/core/health.py` | `??` | 7,871 B | Application source | `collect_operational_health` & Redis/Celery probes |
| `backend/app/ml/` (`__init__.py`, `anomaly.py`, `service.py`) | `??` | 17,879 B | Application source | `IsolationForest`/heuristic detector & DB snapshot lifecycle |
| `backend/app/notifications/` (`__init__.py`, `email.py`) | `??` | 4,056 B | Application source | Global-recipient SMTP incident alert sender |
| `backend/tests/conftest.py` | `??` | 254 lines | Test infrastructure | Strict PG dialect/name guard + `pw_test_<hex>` schema isolation |
| `backend/tests/test_dashboard_projection.py` | `??` | 90 items | Automated tests | Guardrail, projection, analytics, and SSRF schema tests |
| `backend/tests/test_incident_lifecycle.py` | `??` | 10 items | Automated tests | Threshold, `WORKER_LOST` exclusion, `autoflush=False` recovery tests |
| `backend/tests/test_outbox_reliability.py` | `??` | 14 items | Automated tests | Outbox concurrency, claim expiry, redaction, SMTP retry tests |
| `backend/tests/test_phase_b_monitoring_intelligence.py` | `??` | 42 items | Automated tests | Config/lifecycle scoping, leases, anomaly race tests |
| `backend/tests/test_phase_d_operational.py` | `??` | 14 items | Automated tests | Concurrent schedulers, broker outage short-circuit, fencing tests |
| `backend/tests/test_tenant_isolation.py` | `??` | 6 items | Automated tests | Cross-workspace authorization tests |
| `backend/tests/test_test_isolation_safety.py` | `??` | 4 items | Automated tests | Ephemeral schema isolation & exception teardown tests |
| `backend/tests/test_worker_reliability.py` | `??` | 6 items | Automated tests | Mocked-DB worker duplicate/stale/adaptive tests |
| `frontend/app/components/` (8 `.tsx` files) | `??` | 92,644 B | Application source | `AuthModal`, `DeleteMonitorModal`, `IncidentsView`, `MonitorDetailsModal`, `MonitorFormModal`, `MonitorsView`, `OverviewAndAnalyticsView`, `StatusBadges` |
| `frontend/app/lib/` (4 `.ts` files) | `??` | 25,451 B | Application source | `api.ts`, `format.ts`, `health.ts`, `types.ts` |
| `frontend/eslint.config.mjs` | `??` | 397 B | Configuration | ESLint 9 flat config |
| `frontend/AGENTS.md` | `??` | 678 B | Generated artifact | Auto-generated by Next.js 16 `next dev` (`generate-agent-files.js`) |
| `frontend/CLAUDE.md` | `??` | 11 B | Generated artifact | Auto-generated by Next.js 16 `next dev` (`@AGENTS.md`) |
| `codex_changes.txt` | `??` | 45,884 B | Historical artifact | Partial old git diff from an earlier Codex pass; 0 code references |
| `reliability-review.zip` | `??` | 9,991 B | Historical artifact | Archive of 11 older backend file snapshots; 0 code references |

### Tracked Legacy & Ignored Local Artifacts
- **Tracked at `HEAD` (`1c5f57d`):** Legacy Django prototype (`manage.py`, `config/`, `monitors/` including `monitors/tests.py`, `requirements.txt`), reference specs (`Required files/`), research experiments/datasets (`research/`, 38 source/data files), `docker-compose.yml`, `README.md`, `docs/prototype-migration.md`, and `frontend-tree.txt` (`1.11 MB`).
- **Gitignored Local Artifacts Present:** `.env` (`454 B`), `.venv/` + `venv/` (two separate Python environments at root), `db.sqlite3` (`147,456 B` from legacy Django), `celerybeat-schedule*` (`~4.17 MB` total including `-shm` and `-wal`), `frontend/tsconfig.tsbuildinfo`, `frontend/.next/`, `.pytest_cache/`, `.ruff_cache/`.

---

## 4. Complete Architecture Map

```mermaid
flowchart TB
    Browser["Next.js 16 Client (localStorage JWT)"] -->|"HTTP/JSON (/api/v1/*)"| API["FastAPI Control Plane (backend/app/main.py)"]
    API -->|"SQLAlchemy SessionLocal"| PG[("PostgreSQL (Authoritative State)")]
    API -->|"Read-only operational probe"| Redis[("Redis Broker")]

    Beat["Celery Beat (10s / 60s / 300s)"] -->|"scheduler_tick / recover_stale / train_anomaly_models"| Redis
    Redis -->|"scheduler_tick"| Sched["Scheduler (backend/app/scheduler/)"]
    Sched -->|"FOR UPDATE SKIP LOCKED + Lease Token"| PG
    Sched -->|"EXECUTION_QUEUED OutboxEvent + dispatch"| Outbox["Outbox Dispatcher (backend/app/events/dispatcher.py)"]
    Outbox -->|"execute_monitor / send_incident_notification"| Redis

    Redis -->|"execute_monitor"| Worker["Celery Worker (backend/app/workers/tasks.py)"]
    Worker -->|"validate_destination + PinnedAsyncTransport"| HTTP["HTTPX Probe -> Target API"]
    Worker -->|"db.flush() -> evaluate_execution()"| Inc["Incident Engine (backend/app/incidents/service.py)"]
    Inc -->|"INCIDENT_OPENED / RESOLVED OutboxEvent"| PG

    Redis -->|"train_anomaly_models"| ML["Anomaly Service (backend/app/ml/)"]
    ML -->|"ON CONFLICT + FOR UPDATE snapshot upsert"| PG

    Redis -->|"send_incident_notification"| Notify["SMTP Email Sender (backend/app/notifications/email.py)"]
```

### Strict Ownership Boundaries (**Verified**)
1. **Scheduler (`claim_due_monitors`)** never performs HTTP probes; it acquires PostgreSQL row locks (`with_for_update(skip_locked=True)`), assigns `lease_token`/`lease_owner`/`lease_expires_at`, advances `next_check_at` provisionally, creates `Execution(status="QUEUED")` with the monitor's `config_version` and `lifecycle_version`, and inserts `OutboxEvent("EXECUTION_QUEUED")`.
2. **Worker (`execute_monitor`)** opens short DB transactions: Transaction 1 claims `Execution` (`QUEUED`/`PENDING` -> `RUNNING`), checks supersession/pause, creates `ExecutionAttempt`, and **commits before** calling `asyncio.run(run_http_check(...))`; Transaction 2 locks `Execution` (`RUNNING`) and `Monitor` (`FOR UPDATE`), persists telemetry, calls `db.flush()`, invokes `evaluate_execution(...)`, updates `next_check_at` and `adaptive_interval_seconds` only if `_execution_owns_monitor_lease` holds, and commits.
3. **ML Anomaly (`train_anomaly_models` / `monitor_anomaly`)** runs strictly asynchronously on Celery Beat/worker; `GET /analytics/anomaly` calls `read_monitor_anomaly_snapshot()` cleanly without fitting models or mutating database state.

---

## 5. Subsystem-by-Subsystem Implementation Assessment

### B1. Authentication and Tenancy (**Verified**)
- **Implementation:** `backend/app/api/v1/auth.py`, `backend/app/api/v1/deps.py`, `backend/app/api/v1/workspaces.py`, `backend/app/core/security.py`, `backend/app/schemas/auth.py`.
- **Behavior:** `register()` normalizes email lowercase, enforces password length `12..128`, hashes via `pwdlib` Argon2 (`PasswordHash.recommended()`), creates a `User`, `Workspace`, and `WorkspaceMember(role="owner")`, and issues an HS256 JWT (`sub`, `exp`, 30-minute expiry via `ACCESS_TOKEN_MINUTES = 30`). `get_current_user` requires `HTTPBearer`, decodes JWT, and verifies `user.is_active`. `require_workspace_member` returns HTTP `404` ("Workspace not found") for non-members to block workspace ID enumeration. Frontend stores the token in `localStorage` (`pulsewatch_token`) and clears session on `401` (`ApiError.isAuthError`).
- **Gaps:** No refresh token or token revocation/server logout endpoint; `WorkspaceMember.role` is never authorized (RBAC absent); no multi-user workspace membership invite/remove APIs; no rate limiting/lockout on `/auth/login` or `/auth/register`; `localStorage` JWT storage exposes bearer tokens to XSS.

### B2. Monitor Management (**Verified**)
- **Implementation:** `backend/app/api/v1/monitors.py`, `backend/app/schemas/monitor.py`, `backend/app/adaptive/health.py`.
- **Behavior:** `MonitorCreate` validates `method` (`GET|HEAD`), `interval_seconds` (`60..86400`), `timeout_seconds` (`1..60`), `expected_status_code` (`100..599`), and `validate_public_url` (no embedded credentials, no `localhost`/`*.localhost`, rejects non-global literal IPs). `update_monitor` (`PUT`) locks the `Monitor` row `FOR UPDATE`, compares `MATERIAL_CONFIG_FIELDS` (`url`, `method`, `timeout_seconds`, `expected_status_code`, `failure_threshold`), and on material change increments `config_version += 1`, clears active leases/adaptive interval, resets `next_check_at`, and atomically transitions active `Incident`s to `SUPERSEDED` (`resolution_reason="CONFIG_CHANGED"`). `pause_monitor` sets `is_active=False` and clears leases; `resume_monitor` increments `lifecycle_version += 1` (preserving `config_version`) and schedules immediate check.
- **Gaps:** No `GET /workspaces/{workspace_id}/monitors/{monitor_id}` single-resource endpoint exists (frontend looks up details from the list state). `failure_threshold` is included in `MATERIAL_CONFIG_FIELDS` (`backend/app/adaptive/health.py:26`), but `MonitorCreate` does not expose `failure_threshold` so users cannot configure it via API (stuck at default `3`). `pause_monitor` does not supersede an open incident (intentional lifecycle separation vs `CONFIG_CHANGED`, though on `resume_monitor` before the first post-resume probe arrives, `health_state` reports `UNKNOWN` even while an active `OPEN` incident still exists until the first probe resolves or confirms `DOWN`).

### B3. Scheduler (**Verified**)
- **Implementation:** `backend/app/scheduler/service.py`, `backend/app/scheduler/tasks.py`.
- **Behavior:** `scheduler_tick` runs every `10.0s` via Celery Beat. `claim_due_monitors` queries up to `100` active monitors with `next_check_at <= now` and `(lease_expires_at IS NULL OR lease_expires_at < now)` using `with_for_update(skip_locked=True)`, sets a 2-minute lease (`lease_owner`, `lease_expires_at`, `lease_token`), advances `next_check_at = max(now, scheduled_at) + timedelta(seconds=max(10, interval_seconds))` to prevent catch-up avalanches, inserts `Execution(status="QUEUED")` pinned with `(config_version, lifecycle_version, lease_token)` and unique constraint `uq_execution_monitor_schedule`, commits, then calls `dispatch_pending_events(db)`.
- **Ownership & Broker Outages:** Scheduler/worker separation is clean. During broker outages, scheduler transactions commit executions/outbox rows safely while `dispatch_pending_events` releases remaining outbox claims on confirmed outage without blocking for minutes.

### B4. Worker Execution Engine (**Verified**)
- **Implementation:** `backend/app/workers/tasks.py`, `backend/app/execution/engine.py`, `backend/app/execution/destination.py`, `backend/app/execution/transport.py`.
- **Behavior:** `execute_monitor` atomically claims `QUEUED`/`PENDING` -> `RUNNING` (`RETURNING monitor_id`), classifies pre-probe `CONFIG_SUPERSEDED` / `MONITOR_PAUSED` / `LIFECYCLE_SUPERSEDED` without issuing HTTP I/O, records `ExecutionAttempt(attempt_number=1)`, **commits before probing** (zero DB transaction held during HTTP network I/O!), runs `run_http_check` with `validate_destination` + `PinnedAsyncTransport` (preserving TLS SNI while pinning resolved IP) + `follow_redirects=False` + up to `MAX_REDIRECTS=5` hop re-validations + `trust_env=False`, then re-locks `Execution(RUNNING)` and `Monitor` `FOR UPDATE` (`_execution_owns_monitor_lease` guards lease/next_check_at/adaptive_interval mutations). `recover_stale_executions` runs every `60s` to mark abandoned `RUNNING` (> `max(300, timeout*2+60)`s) or `QUEUED`/`PENDING` (> `300s`) executions as `FAILED` (`WORKER_LOST`) and release owned leases.
- **Confirmed Defect:** `backend/app/execution/engine.py:39-45` uses `response = await client.request(method, current_url)` rather than `async with client.stream(method, current_url) as response:`, so `httpx` downloads the entire body into RAM **before** `aiter_bytes()` enforces `MAX_RESPONSE_BYTES = 1_048_576`. Additionally, trailing-dot public domains (e.g., `https://example.com./health`) strip `.` in `validate_destination` (`hostname.rstrip(".")`) while `httpcore` sends the unstripped host into `PinnedNetworkBackend.connect_tcp`, failing closed with `CONNECTION_ERROR`. Note also `print(f"[ADAPTIVE] ...")` on line 258 bypasses structured logging.

### B5. Incident Management (**Verified**)
- **Implementation:** `backend/app/incidents/service.py`.
- **Behavior:** `evaluate_execution` ignores paused monitors (`not monitor.is_active`), mismatched `config_version` or `lifecycle_version`, non-endpoint failure codes (`NON_ENDPOINT_FAILURE_CODES`), and non-terminal statuses. Recovery resolves an active incident (`status="RESOLVED"`, `is_active=False`, `resolution_reason="ENDPOINT_RECOVERED"`) and inserts `OutboxEvent("INCIDENT_RESOLVED")`. Failure calls `db.flush()` (fixing the `autoflush=False` bug found in Phase D.5.2), checks the most recent `monitor.failure_threshold` genuine current-generation executions ordered by `scheduled_at.desc()`, opens one `Incident` (`uq_active_incident_per_monitor` partial unique index backs concurrency safety) + `OutboxEvent("INCIDENT_OPENED")`.
- **Assessments:** Policy is deterministic and fenced against stale/paused/cross-generation executions. Note minor design limitation: recovery requires only `1` `SUCCEEDED` probe (no separate `recovery_threshold > 1` hysteresis setting exists in schema/code).

### B6. Transactional Outbox and Notifications (**Verified**)
- **Implementation:** `backend/app/events/dispatcher.py`, `backend/app/workers/tasks.py` (`send_incident_notification`), `backend/app/notifications/email.py`.
- **Behavior:** `dispatch_pending_events` runs `recover_stale_outbox_events` (`300s` cutoff for stale `PENDING` claims, `PROCESSING` workers, or `PUBLISHED` notification tasks), atomically claims up to `100` rows with `skip_locked=True` and UUID `claim_token`, publishes to Celery, short-circuits on `_BROKER_OUTAGE_EXCEPTIONS` (strictly Kombu/Redis/`ConnectionError`/`TimeoutError`/`socket.gaierror`/`socket.herror`, excluding `OSError`/`FileNotFoundError`), releases remaining `(id, claim_token)` pairs cleanly, and preserves primary exceptions via `add_note()` if `_release_claims` also errors. `send_incident_notification` claims with `FOR UPDATE`, reads notification DTO before releasing DB lock, sends via `smtplib.SMTP(..., timeout=15)` outside DB transaction, retries with exponential backoff (`60s * 2**retries`, `max_retries=3`), and transitions terminal/unconfigured rows cleanly (`DELIVERED`, `SKIPPED`, `FAILED`) without leaving stuck `PROCESSING` rows.
- **Gaps:** Email configuration is single-tenant/global (`settings.notification_email`), not per-workspace or user-configurable; no webhook/Slack notification channels exist; `send_incident_notification` uses blocking `smtplib` and ignores Celery Beat retry if a `FAILURE` alert occurs while SMTP is transiently disabled (`notifications_configured() == False` permanently marks events `SKIPPED`). Also `dispatch_pending_events` only recovers notification events (`INCIDENT_OPENED`/`INCIDENT_RESOLVED`) stuck in `PUBLISHED`, relying on `recover_stale_executions` (`300s`) if `EXECUTION_QUEUED` is lost inside Redis.

### B7. Health and Adaptive Monitoring (**Verified**)
- **Implementation:** `backend/app/adaptive/health.py`, `backend/app/adaptive/policy.py`.
- **Behavior:** Authoritative `evaluate_monitor_health()` enforces strict 8-state precedence: `1. PAUSED -> 2. UNKNOWN -> 3. STALE -> 4. DOWN -> 5. FAILING -> 6. DEGRADED -> 7. SLOW -> 8. OPERATIONAL`, using shared freshness window `max(2 * interval_seconds, interval_seconds + 300)`. Adaptive scheduling (`choose_next_interval`) shortens polling on `FAILING` (`max(10, min(15, base))`), `DEGRADED` (`max(10, min(30, base))`), and `SLOW` (`>= 20%` latency jump over a fresh prior `SUCCEEDED` execution, `max(10, min(30, base))`), returning to `base` on `STABLE` (`max(10, base)`).
- **Assessment:** Adaptive intervals remain bounded `[10, 86400]` and stored separately (`adaptive_interval_seconds`, `adaptive_state`) from deterministic incident thresholds (`failure_threshold`). One subtle interaction: accelerating `next_check_at` to `15s` during failures while keeping `freshness_window` tied to `interval_seconds` (`max(2*interval, interval+300)`) ensures `STALE` cannot misfire early, though `build_monitor_response` calls `evaluate_monitor_health` read-only on `GET /monitors` without mutating DB state.

### B8. Machine Learning Subsystem (**Verified**)
Explicit source-verified answers to all 10 required ML questions (`backend/app/ml/anomaly.py`, `backend/app/ml/service.py`, `backend/app/workers/tasks.py`):

1. **Algorithms Actually Implemented:**
   - **Rule-based deterministic heuristic (`heuristic-v1`)** in `detect_anomaly` (`n < 10` or `_HAS_ML == False`): checks `recent_latency > mean(previous) * 1.5`, `failure_rates[-1] > 0.5`, or `status_changes[-1] > 0`.
   - **Scikit-learn `IsolationForest(n_estimators=100, contamination="auto", random_state=42)` (`iforest-v1`)** when `_HAS_ML` is `True` and `10 <= n <= 100` (with zero-variance short-circuit `np.ptp(X, axis=0).sum() == 0` -> `NORMAL`, score `0.0`).
2. **Used in Production Code:** Both `iforest-v1` (for `10..100` samples) and `heuristic-v1` (for `5..9` samples or if `sklearn`/`numpy` import fails) run inside `train_monitor_anomaly_snapshot()`.
3. **Executes in Background Tasks:** Yes — `train_monitor_anomaly` (per-monitor task) and `train_anomaly_models` (Celery Beat task every `300.0s`) run inside Celery workers only.
4. **Executes in API Request Paths:** Zero model training runs in API handlers. `GET /api/v1/workspaces/{workspace_id}/monitors/{monitor_id}/analytics/anomaly` invokes strictly read-only `read_monitor_anomaly_snapshot()`.
5. **Training Data Used:** Up to `MAX_TRAINING_OBSERVATIONS = 100` most recent completed `SUCCEEDED`/`FAILED` `Execution` rows for `(monitor_id, monitor.config_version)`, excluding `NON_ENDPOINT_FAILURE_CODES`, chronologically ordered. Features (`_compute_feature_vectors`): `[response_time_ms, 5-probe rolling failure rate, binary HTTP status_code change indicator]`.
6. **How Anomalies Are Scored:** `IsolationForest` predicts `-1` (`ANOMALY`) vs `1` (`NORMAL`) on the latest observation in `X` and maps `decision_function` via `clip(0.5 - latest_score, 0.0, 1.0)` (`round(..., 4)`). Note that `IsolationForest.fit(X)` fits and scores **in-sample on the same sliding 100-point window** (`fit` + `predict(X)[-1]`), rather than separating baseline training vs out-of-sample inference or persisting serialized model artifacts.
7. **Insufficient Data Handling:** `< 5` observations returns `status="INSUFFICIENT_DATA"`, `label="INSUFFICIENT_DATA"`, `score=0.0`, `is_anomaly=False` (both in training and live `read_monitor_anomaly_snapshot()`).
8. **Stale Model Handling:** Each snapshot sets `expires_at = trained_at + clamp(interval_seconds * 10, 900, 86400)`. When `expires_at <= now` on a `READY` snapshot, `read_monitor_anomaly_snapshot` dynamically projects `status="STALE"` and `is_stale=True` while `train_anomaly_models` refreshes snapshots whose `expires_at <= now`, `last_execution_id` changed, or `status == "FAILED"`.
9. **Influence on Incident Creation:** **None.** ML operates purely as supplementary read-only intelligence (`AnomalySnapshot`) and never triggers incidents, notifications, or scheduling changes.
10. **Experimental / Incomplete Aspects:** `research/` contains offline evaluation/fault-injection scripts and CSV datasets completely decoupled from runtime; in production `ml/anomaly.py`, thresholds (`1.5x`, rolling window `5`, `IsolationForest` hyperparameters) are fixed constants without drift calibration, per-monitor seasonality/time-of-day features, out-of-sample holdout scoring, or per-attempt multi-monitor queue dispatch (`train_anomaly_models` processes all active monitors sequentially in one Beat task). No AI agent exists anywhere in the codebase.

### B9. Analytics and Execution History (**Verified**)
- **Implementation:** `backend/app/api/v1/analytics.py`, `backend/app/api/v1/executions.py`, `backend/app/api/v1/incidents.py`.
- **Behavior:** `_aggregate_execution_summary` calculates uptime and mean latency across all genuine `SUCCEEDED`/`FAILED` rows scoped to `Execution.config_version == Monitor.config_version` (intentionally keeping analytics across pause/resume `lifecycle_version` increments). `list_monitors` avoids N+1 DB queries using `ROW_NUMBER() OVER (PARTITION BY monitor_id ...)` window batching (`_load_recent_executions_by_monitor`). `list_executions` paginates with `limit (1..100)` and `offset >= 0`.
- **Query & Scalability Gaps:**
  - `executions` has **no retention/pruning policy, rollup tables, or table partitioning**, so `_aggregate_execution_summary` scans all historical rows of the active `config_version` per workspace/monitor analytics request.
  - `GET /executions` returns raw `list[ExecutionResponse]` without total count or filters (`status`, `config_version`, `lifecycle_version`, `date range`), and lacks a covering index on `(monitor_id, scheduled_at DESC)` (only `ix_executions_monitor_id` and `ix_executions_monitor_config` exist).
  - `GET /incidents` supports `limit <= 100` (`active_only` boolean) with **no `offset` pagination or `monitor_id` query filter**.

### B10. Operational Health (**Verified**)
- **Implementation:** `backend/app/main.py`, `backend/app/core/health.py`.
- **Behavior:** `/health/live` returns process liveness (`200`). `/health/ready` and `/health` invoke `collect_operational_health(db)` checking `SELECT 1` on PostgreSQL, `redis.ping()` (`0.75s` timeout), `celery_app.control.ping()` (`0.75s` timeout), outbox pending count/oldest age/failed count, stale queued/running execution counts (`300s`), recent failures (`1h`), and overdue active monitors (`120s`). Sensitive host strings/credentials are omitted.
- **False-Positive / Operational Gaps:**
  - `/health/ready` returns **`200 OK` (`ready=True`) even when `workers_online == 0`**, Celery Beat is stalled (`overdue_active_monitors > 0`), or stale executions accumulate — readiness checks only DB + Redis connectivity.
  - `beat_status` infers `"active"` solely from `MAX(Execution.scheduled_at) IS NOT NULL` (`health.py:175`), meaning if Celery Beat crashes while no monitors are active/overdue, `scheduler_beat` still reports `"active"`.
  - `outbox_failed_count > 0` does **not** trigger `pipeline_degraded` (`health.py:186-194`).

### B11. Frontend (**Verified**)
- **Implementation:** `frontend/app/page.tsx`, `frontend/app/layout.tsx`, `frontend/app/styles.css`, `frontend/app/lib/*`, `frontend/app/components/*`.
- **Implemented Features:** Complete App Router dark UI with Auth login/register (`AuthScreen`), workspace switcher, Overview KPI cards, 8-state distribution strip, latest latency bars, active incident list, filterable/sortable/paginated Monitors cards, Create/Edit/Pause/Resume/Delete modals (native `<dialog>` with `AbortController`), MonitorDetailsModal (analytics summary, read-only anomaly card, SVG latency trend, incident history, paginated execution logs), and Incidents view with `OPEN` / `RESOLVED` / `SUPERSEDED` distinction and local-timezone timestamps with ISO tooltips.
- **Confirmed Defects & Mismatches:**
  1. **Zero fallback on unavailable analytics (`OverviewAndAnalyticsView.tsx:448-463`):** `AnalyticsView` renders `0` for `Total Valid Probes` and `Failed Probes` when `analytics === null` instead of `...` / `—` like `OverviewView`.
  2. **Adaptive State Enum Drift (`frontend/app/lib/health.ts:173-194` & `StatusBadges.tsx:45`):** `getAdaptivePresentation()` switches on obsolete keys (`BASELINE`, `ACCELERATED`, `RECOVERING`, `BACKOFF`) while the backend actually sends `STABLE`, `SLOW`, `DEGRADED`, `FAILING`, `PAUSED`, `UNKNOWN`, `STALE` (hitting the fallback `humanizeToken` branch with `neutral` tone; `StatusBadges.tsx:45` also defaults title fallback to `BASELINE`).
  3. **Reason Label Drift (`frontend/app/lib/health.ts:147-160`):** `REASON_LABELS` includes `HTTP_STATUS_MISMATCH`, `SSRF_BLOCKED`, `REDIRECT_LIMIT_EXCEEDED`, while `engine.py` emits `ASSERTION_FAILURE`, `VALIDATION_ERROR`, `TOO_MANY_REDIRECTS`, `RESPONSE_TOO_LARGE`, `WORKER_ERROR`.
  4. **N+1 Polling Pattern (`frontend/app/page.tsx:51-82, 246`):** Every 15s poll issues 3 workspace requests + `N` individual requests to `/executions/latest` (concurrency 4).
  5. **Unused `createWorkspace` API & Single-Endpoint Read (`frontend/app/lib/api.ts:238`):** Users with zero or single workspaces cannot create another workspace in the UI.
  6. **100-Incident Cap Without Server Pagination (`page.tsx:236` & `MonitorDetailsModal.tsx:200`):** `fetchIncidents(..., { limit: 100 })` silently omits older incidents from both `IncidentsView` and `MonitorDetailsModal`.
  7. **SVG Trend Chart Scope (`MonitorDetailsModal.tsx:205-212`):** Renders response times only from the active 20-row page without distinguishing `FAILED` timeouts from `SUCCEEDED` probes.
  8. **Client URL Pre-validation Narrower Than Server (`format.ts:138-147`):** Only checks `localhost`, `*.localhost`, `127.0.0.1`, `::1` client-side (relying on backend `MonitorCreate` 422 response for RFC1918/link-local/decimal IP literals).

---

## 6. Backend Static Verification

### Test Infrastructure Safety Audit (`backend/tests/conftest.py`) — **Verified**
- **Fixtures:** `db_engine` and `db_session` (`autoflush=True`, `expire_on_commit=False`). No module-level DB connection is created during pytest import/collection.
- **Validation Guard:** `validate_test_database_url()` executes before engine creation, schema creation, and schema teardown; enforces `url.get_backend_name() == "postgresql"` (no SQLite fallback) and strict delimiter-tokenized test tokens (`test`, `tests`, `testing`) while rejecting `api_monitor`, `postgres`, `prod`, `dev`, `staging`, `main`, etc.
- **Schema Isolation:** Generates internal `pw_test_<12-hex>` schemas (`_validate_generated_schema_name`), sets `search_path` exclusively to that schema (excluding `public` and `$user`) on both `connect_args` and SQLAlchemy `connect` events, runs `Base.metadata.create_all(bind=isolated_engine)` inside that schema only, and drops only that generated schema on teardown (`DROP SCHEMA IF EXISTS "{schema_name}" CASCADE`) even after test failure exceptions.
- **Static Checks Executed:**
  - `ruff check --no-cache backend`: **PASSED** (`All checks passed!`, exit code `0`).
  - `pytest backend/tests --collect-only -q -p no:cacheprovider`: **PASSED** (`211 tests collected in 5.37s`, exit code `0`; `StarletteDeprecationWarning` on `httpx` + `TestClient`).

### Test Module Inventory (`211` Collected Items, Not Executed)

| Test module | Collected items | Main coverage | Database dependency | Execution status |
| --- | ---: | --- | --- | --- |
| [test_dashboard_projection.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/tests/test_dashboard_projection.py) | 90 | URL validator guards (54 cases), SSRF `MonitorCreate` schema (18), 8-state projection & freshness (11), analytics & anomaly scoping (6), anomaly zero-variance (1) | Mixed: **22** PG integration (6 w/ `TestClient`) + **68** unit | Collected only (not executed in Phase E) |
| [test_phase_b_monitoring_intelligence.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/tests/test_phase_b_monitoring_intelligence.py) | 42 | Config/lifecycle versioning, OpenAPI & health-state precedence (14 unit), scheduler/worker lease fencing, pause/resume incident isolation, anomaly concurrency races | Mixed: **28** PG integration + **14** unit | Collected only (not executed in Phase E) |
| [test_destination_security.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/tests/test_destination_security.py) | 25 | Disallowed schemes/IPs/trailing-dot/numeric IPv4, DNS private IP rejection, redirect SSRF, `PinnedNetworkBackend` / TLS SNI pinning | Unit / mocked DNS & socket transport (0 PG) | Collected only (not executed in Phase E) |
| [test_phase_d_operational.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/tests/test_phase_d_operational.py) | 14 | Celery Beat/task registry, disjoint multi-scheduler claims, duplicate delivery, broker outage short-circuit, exception preservation, health endpoints | Mixed: **13** PG integration (mocked broker boundary) + **1** registry unit | Collected only (not executed in Phase E) |
| [test_outbox_reliability.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/tests/test_outbox_reliability.py) | 14 | Concurrent outbox claims, worker retry/FAILED/SKIPPED/stale recovery, production `autoflush=False` notify flow, diagnostic credential redaction | Mixed: **13** PG integration (mocked `.delay()`/`smtplib`) + **1** unit | Collected only (not executed in Phase E) |
| [test_incident_lifecycle.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/tests/test_incident_lifecycle.py) | 10 | Failure threshold, deduplication, `WORKER_LOST` exclusion, `autoflush=False` regression tests, recovery | **10** PG integration (1 mocks `run_http_check`) | Collected only (not executed in Phase E) |
| [test_tenant_isolation.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/tests/test_tenant_isolation.py) | 6 | Cross-workspace isolation across monitor list/edit/delete, executions, incidents, analytics | **6** PG integration + `TestClient` | Collected only (not executed in Phase E) |
| [test_worker_reliability.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/tests/test_worker_reliability.py) | 6 | Worker duplicate execution skip, attempt update, stale recovery, adaptive interval checks | **6** Mocked-DB (`Mock()` `SessionLocal`) unit tests | Collected only (not executed in Phase E) |
| [test_test_isolation_safety.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/tests/test_test_isolation_safety.py) | 4 | Schema regex guard, multi-thread `search_path` isolation, normal + exception-injected fixture teardown | Mixed: **3** PG integration + **1** unit | Collected only (not executed in Phase E) |
| **Total** | **211** | **9 modules / 120 test functions** | **95 PG-backed + 116 unit/mocked** | **All 211 collected; 0 executed** |

### Test Coverage Gaps Identified (**Verified**)
1. No regression test for streaming response-size overflow (`RESPONSE_TOO_LARGE` when an endpoint sends >1 MB without exhausting worker RAM prior to `aiter_bytes`).
2. No negative tenant-isolation tests covering `/analytics/anomaly`, `/executions/latest`, `/pause`, `/resume`, or `/auth/login` rate/token expiry boundaries in `test_tenant_isolation.py`.
3. `test_worker_reliability.py` relies heavily on `Mock()` sessions/namespaces (partially compensated by PG tests in `test_phase_b_*` and `test_phase_d_*`, though dedicated PG-backed attempt persistence tests for `TIMEOUT`/`CONNECTION_ERROR`/`RESPONSE_TOO_LARGE` end-to-end are thin).
4. `health_state` production `lifespan` check (`JWT_SECRET` in `APP_ENV=production`) has no unit test.
5. No Alembic upgrade/downgrade schema parity test against a live empty isolated schema in `pytest`.

---

## 7. Frontend Static Verification

- **ESLint (`npx --no-install eslint .` in `frontend/`):** **PASSED** (`rc=0`, `eslint.config.mjs` extends `eslint-config-next/core-web-vitals` + `eslint-config-next/typescript`; ignores `.next/**`, `out/**`, `build/**`, `next-env.d.ts`, caches).
- **TypeScript (`npx --no-install tsc --noEmit --incremental false`):** **PASSED** (`rc=0`, `"strict": true` in `tsconfig.json`).
- **Production Build (`npm run build`):** **Intentionally NOT executed** because Next.js `next build` mutates `.next/` and has historically altered tracked `frontend/next-env.d.ts` (`.next/dev/types` <-> `.next/types`).

### Exact List of Frontend Testing & Contract Gaps
1. **Zero Automated Test Framework:** No Vitest, Jest, React Testing Library, or Playwright configuration or `*.test.*` / `*.spec.*` files exist anywhere in `frontend/`.
2. **Untested State Transitions:** No automated unit tests for `health.ts` (`getHealthPresentation`, `getIncidentPresentation`, `getAdaptivePresentation`, `getAnomalyPresentation`), `format.ts`, or `api.ts` error extraction / `AbortSignal` composition.
3. **Untested Component Flows (Regression Risk):** Auth login/register/expiry redirect, workspace switch abort behavior, monitor CRUD modal validation/error rendering, `AnalyticsView` `null` state vs `0` handling, and `MonitorDetailsModal` offset pagination.
4. **No CI / Headless Browser Regression Suite:** Prior browser verification relied on manual interactive sessions (historical) rather than repeatable automated specs.

---

## 8. Database and Migration Review

### Revision Ancestry & Head Verification (**Verified**)
Linear chain with a **single head**:
`0001_initial` -> `0002_scheduler` -> `0003_incidents` -> `0004_response_sizes` -> `0005_outbox` -> `0006_phase_b` (`head`).

- `backend/alembic/env.py` imports `app.db.base.Base` and all model modules (`user`, `workspace`, `monitor`), overrides `sqlalchemy.url` with `get_settings().database_url`, and runs offline generation with `literal_binds=True` and `compare_type=True`.
- `alembic -c backend/alembic.ini upgrade head --sql`: **`rc=0`** (`225` SQL lines).
- `alembic -c backend/alembic.ini downgrade 0006_phase_b:base --sql`: **`rc=0`**, cleanly dropping all tables/indexes/columns back to empty `alembic_version`.

### Migration `0005_outbox` & `0006_phase_b` Summary
- **`0005_outbox` (`0005_outbox_reliability.py`):** Adds `retry_count` (`INTEGER DEFAULT '0' NOT NULL`), `last_error`, `delivered_at`, `claimed_at`, `claim_token`, and `ix_outbox_events_claimed_at` on `outbox_events`. Reverses cleanly.
- **`0006_phase_b` (`0006_phase_b_monitoring_intelligence.py`):** Adds `config_version` (`DEFAULT '1' NOT NULL`), `lifecycle_version` (`DEFAULT '1' NOT NULL`), `lease_token`, `adaptive_interval_seconds` to `monitors`; `config_version`, `lifecycle_version`, `lease_token`, and `ix_executions_monitor_config` to `executions`; `config_version`, `resolution_reason` to `incidents`; and creates `anomaly_snapshots` with `uq_anomaly_snapshot_monitor_config`, two FK cascades, and workspace/monitor indexes. Reverses cleanly.

### ORM vs. Cumulative Migration Parity (**Verified**)
Programmatic comparison of compiled PostgreSQL DDL from `Base.metadata.sorted_tables` vs cumulative `0001`–`0006` SQL confirms **exact 9-table parity** across column names, types, nullability, primary keys, `ON DELETE CASCADE` foreign keys, unique constraints, partial unique index (`uq_active_incident_per_monitor WHERE is_active`), B-tree indexes, and `server_default` expressions (`monitors.failure_threshold` consistently has `server_default=None` after `0003` drops `DEFAULT '3'`; `anomaly_snapshots` and `outbox_events` server defaults match `0005`/`0006` exactly).

### Locking, Large-Table & Environment Risks
1. **Application Database Identity (`Blocked`):** `settings.database_url` resolves to `postgresql+psycopg://***@localhost:5432/api_monitor`, distinct from test cluster `127.0.0.1:5434/test_api_monitor`. The actual `alembic_version` and schema state of `5432/api_monitor` were **not inspected** (prohibited).
2. **Table Locks on Non-Empty Databases:** `0005` (`CREATE INDEX ix_outbox_events_claimed_at`) and `0006` (`CREATE INDEX ix_executions_monitor_config`) do not use `postgresql_concurrently=True`; on large live `executions` tables, `CREATE INDEX` acquires `SHARE` locks blocking concurrent writes during index build.
3. **Missing Indexes for Growing Workloads:** `executions` lacks `(monitor_id, scheduled_at DESC)` (used by `GET /executions` and incident threshold lookups) and `(status, scheduled_at)` (for stale queued scans); `incidents` lacks `(monitor_id, opened_at DESC)`.

---

## 9. Security Review

| Severity | Area | File & Symbol | Evidence & Failure Scenario | Impact | Recommended Remediation |
| --- | --- | --- | --- | --- | --- |
| **High** | Response-size limits / Worker DoS | `backend/app/execution/engine.py` -> `run_http_check` (L39–45) | Calls `await client.request(method, current_url)` before `aiter_bytes()` checks `MAX_RESPONSE_BYTES = 1_048_576`. `httpx.AsyncClient.request()` buffers the entire response body into RAM before returning. | A malicious or compromised monitor endpoint serving multi-hundred-MB payloads can OOM Celery workers before the 1 MB limit trips. | Switch to `async with client.stream(method, current_url, follow_redirects=False) as response:` and abort as soon as streamed byte count exceeds `MAX_RESPONSE_BYTES`. |
| **Medium** | Frontend session token storage & lifetime | `frontend/app/page.tsx` (`TOKEN_STORAGE_KEY`, L46, L304); `backend/app/core/security.py` (`create_access_token`, L12, L23) | JWT stored in browser `localStorage`; 30-min access tokens have no refresh flow, CSRF-safe `HttpOnly` cookie option, or server revocation list. | Any XSS vulnerability leaks long-lived/active JWTs across tabs; "Sign out" only deletes client storage while token stays valid until `exp`. | Move auth tokens to `HttpOnly; Secure; SameSite=Lax` cookies (with CSRF protection) or add short-lived tokens + revocable refresh tokens / logout blocklist. |
| **Medium** | Auth brute-force & CORS permissiveness | `backend/app/api/v1/auth.py` (`login`, `register`); `backend/app/main.py` (L27–33) | No rate limiting or account lockout on `/auth/login` or `/auth/register`; CORS configures `allow_methods=["*"]`, `allow_headers=["*"]`, `allow_credentials=True`. | Credential stuffing/brute-force attacks against user accounts or automated workspace spam; overly broad CORS headers/methods. | Add IP/account rate limiting on auth endpoints and restrict `allow_methods`/`allow_headers` explicitly. |
| **Medium** | Redis/Celery transport & broker security | `backend/app/core/config.py` (L14); `docker-compose.yml` (L18–21) | Default `REDIS_URL=redis://localhost:6379/0` uses unauthenticated plaintext Redis; Celery `accept_content=["json"]` safely avoids pickle RCE, but lacks broker TLS/auth in base config. | In shared/non-loopback deployments, unauthenticated Redis allows rogue task injection or queue tampering. | Require Redis ACL/password + `rediss://` TLS in production configs and enforce startup validation similar to `JWT_SECRET`. |
| **Low** | URL secret exposure & multi-tenant SMTP | `backend/app/notifications/email.py` (`send_incident_email`, L88, L123); `backend/app/models/monitor.py` (`Monitor.url`) | Monitor URLs (which may include `?token=...` or query secrets) are stored verbatim, returned to workspace members, and mailed to a single global `settings.notification_email`. | Cross-tenant privacy violation if global `NOTIFICATION_EMAIL` receives alerts for all workspaces; URL query secrets persist in UI/logs. | Move notifications to per-workspace recipients/channels and redact sensitive query parameters in logs/alerts where possible. |
| **Low** | Missing workspace RBAC enforcement | `backend/app/api/v1/deps.py` (`require_workspace_member`, L32–41) | Verifies membership (`404` anti-IDOR), but never checks `WorkspaceMember.role` (`owner` vs `viewer`/`member`). | Future non-owner members could mutate or delete monitors if roles are added without endpoint guards. | Enforce role checks on mutating endpoints before adding multi-member workspaces. |
| **Low** | API schema vs DNS-time SSRF split | `backend/app/schemas/monitor.py` (`MonitorCreate.validate_public_url`, L29–44) | Rejects credentials, `localhost`/`*.localhost`, and non-global IP literals; defers hostname DNS lookup to runtime `validate_destination`. | Hostnames resolving to private IPs can be saved via CRUD (failing safely later at runtime with `VALIDATION_ERROR`); public hosts with trailing dot (`example.com.`) fail `PinnedNetworkBackend` lookup (`CONNECTION_ERROR`). | Intentional anti-blocking design; optionally add trailing-dot normalization in `PinnedNetworkBackend` key lookup or reject trailing-dot hostnames consistently in `MonitorCreate`. |
| **Informational** | SSRF runtime boundary & SQL safety | `backend/app/execution/destination.py`, `transport.py`; `core/security.py` (`sanitize_diagnostic_message`) | Runtime checks enforce scheme, credentials, port range, full `getaddrinfo` IP `is_global`, redirect hop re-validation (`follow_redirects=False`), `PinnedNetworkBackend` anti-DNS-rebinding, `trust_env=False`, and parameterized SQLAlchemy queries. `sanitize_diagnostic_message` scrubs passwords/secrets. | Strong baseline defense against SSRF, DNS rebinding, SQL injection, and error-log credential leaks. | Preserve in CI regression tests. |

---

## 10. Performance and Scalability Review

*Qualitative engineering estimates from source inspection (no benchmarks executed).*

1. **Frontend N+1 Polling (`frontend/app/page.tsx:51-82`):** Every 15s background refresh issues `3` workspace calls + up to `N` calls to `/executions/latest` (bounded to concurrency `4`). At `100` monitors, one open dashboard tab generates `~412` HTTP requests/minute per user. *Fix:* Return latest execution summary directly in `GET /monitors` or add a batch latest endpoint.
2. **Unbounded Raw Execution Scans (`analytics.py:39-75`, `executions.py`):** `_aggregate_execution_summary` scans all historical `executions` matching `config_version`, and `executions` lacks retention/archival, rollups, partitioning, or `(monitor_id, scheduled_at DESC)` indexing. High-frequency monitors (`60s` interval = `~525,600` rows/year per monitor) will steadily degrade `/analytics/summary` latency and bloat PostgreSQL storage.
3. **Synchronous Single-Task ML Loop (`workers/tasks.py:398-438`):** `train_anomaly_models` runs serially inside one Beat task every `300s`, issuing per-monitor queries (`N+1` queries checking snapshot + latest execution) and fitting `IsolationForest(n_estimators=100)` synchronously per stale/updated monitor. Large monitor fleets (> hundreds of active monitors) will overflow the `300s` cadence and monopolize a worker slot; dispatching `train_monitor_anomaly.delay(...)` per stale monitor avoids head-of-line blocking.
4. **Blocking `asyncio.run` + Single Celery Queue (`workers/tasks.py:132`, `celery_app.py`):** Each probe spins up/tears down a fresh asyncio event loop via `asyncio.run`, and all tasks (`scheduler_tick`, `execute_monitor`, `send_incident_notification`, `train_anomaly_models`, `recover_stale_executions`) share the default Celery queue, risking probe/ML bursts delaying `scheduler_tick` (`10s` cadence).
5. **Sequential Outbox Dispatch (`events/dispatcher.py:199-253`):** Claims `100` events and calls `.delay()` one-by-one. Broker outages now short-circuit safely on first transport failure, keeping scheduler impact bounded, though high event throughput would benefit from dedicated `outbox` beat separation from `scheduler_tick`.
6. **Incident Cap & List Payload (`page.tsx:236`):** Hard-coded `limit=100` avoids huge JSON payloads today but truncates visibility for workspaces with >100 historical incidents.

---

## 11. Product Completeness Matrix

| Capability | Status | Evidence |
| --- | --- | --- |
| Authentication | Implemented, historically runtime-tested | `auth.py`, `security.py`, `AuthModal.tsx` (Argon2 + HS256 JWT; lacks refresh/logout/rate-limit) |
| Workspace isolation | Implemented, historically runtime-tested | `deps.py` (`404` anti-IDOR), `workspaces.py`, `test_tenant_isolation.py` (6 collected; no RBAC/invites UI) |
| Monitor CRUD | Implemented, historically runtime-tested | `monitors.py`, `MonitorFormModal.tsx`, `DeleteMonitorModal.tsx` (`failure_threshold` & `GET /{id}` omitted) |
| Scheduled monitoring | Implemented, historically runtime-tested | `scheduler/service.py`, `scheduler/tasks.py`, `celery_app.py` (`SKIP LOCKED` + lease tokens) |
| HTTP execution | Implemented, historically runtime-tested | `execution/engine.py`, `destination.py`, `transport.py` (SSRF pinned transport; **body-buffering bug in `client.request`**) |
| Execution history | Implemented, historically runtime-tested | `executions.py`, `MonitorDetailsModal.tsx` (lacks filters, total count, retention) |
| Incident management | Implemented, historically runtime-tested | `incidents/service.py`, `monitors.py` (`OPEN`/`RESOLVED`/`SUPERSEDED`, `uq_active_incident_per_monitor`, `db.flush()` fix) |
| Recovery detection | Implemented, historically runtime-tested | `incidents/service.py`, `workers/tasks.py` (`recover_stale_executions`, `ENDPOINT_RECOVERED`; fixed 1-success recovery) |
| Email notifications | Partially implemented | `events/dispatcher.py`, `notifications/email.py`, `tasks.py` (outbox durable; **global `NOTIFICATION_EMAIL` only, not multi-tenant**) |
| Dashboard analytics | Implemented, historically runtime-tested | `analytics.py`, `OverviewAndAnalyticsView.tsx` (server-side scoped uptime/avg; **null analytics displays `0` in `AnalyticsView`**) |
| Health evaluation | Implemented and statically verified | `adaptive/health.py` (`evaluate_monitor_health` strict 8-state evaluator, 13-row precedence test) |
| Adaptive scheduling | Implemented and statically verified | `adaptive/policy.py`, `workers/tasks.py` (bounded `[10, base]` interval adjustments, minor frontend badge enum drift) |
| ML anomaly detection | Implemented and statically verified | `ml/anomaly.py`, `ml/service.py`, `tasks.py` (in-sample `IsolationForest` / heuristic + concurrency-safe DB snapshot) |
| Operational health | Implemented and statically verified | `main.py`, `core/health.py` (`/health*` endpoints; `/health/ready` treats `workers_online == 0` as ready) |
| Frontend integration | Implemented, historically runtime-tested | `frontend/app/*` (Next.js 16 ESLint/TSC pass; zero build/test automation in Phase E; minor UX/contract defects) |
| Automated frontend tests | Not implemented | 0 `*.test.*` / `*.spec.*` files, no Vitest/Playwright setup |
| Deployment configuration | Partially implemented | `docker-compose.yml` covers local Postgres + Redis only; no `Dockerfile`s, production ASGI/Celery manifests, reverse proxy, or TLS/secrets templates |
| Production logging | Partially implemented | Standard Python `logging` in outbox/worker/ML + raw `print("[ADAPTIVE] ...")` in `workers/tasks.py:258`; no JSON/structured logging or correlation IDs |
| Backup/recovery documentation | Not implemented | No backup/restore runbook or tested WAL/dump procedure in `docs/` |
| Monitoring of PulseWatch itself | Partially implemented | `/health`, `/health/live`, `/health/ready` inspect DB/Redis/workers/backlog, but no external alert hooks, Prometheus metrics, or Sentry/OTel tracing exist |

---

## 12. Documentation Audit

### Existing Docs vs. Actual Implementation (**Verified**)
- **[README.md](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/README.md):** Outdated bootstrap notes; does not mention Next.js frontend, Celery worker/Beat startup, Alembic migrations, PostgreSQL test cluster (`5434`), or SMTP configuration.
- **[docs/prototype-migration.md](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/docs/prototype-migration.md):** Accurate migration policy for the legacy Django code, which still remains tracked in `main`.
- **[Required files/architecture.md](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/Required%20files/architecture.md), `prd.md`, `phases.md`, `design.md`, `rules.md` (`2026-09-20` baseline):** Severely behind the current code — describe the frontend as needing "rectification for TypeScript/state errors", state SSRF/redirect/response limits/config versioning/anomaly detection as future backlog items, use legacy `HEALTHY → SUSPECT → OPEN` design terminology instead of the implemented 8-state health contract (`PAUSED`, `UNKNOWN`, `STALE`, `DOWN`, `FAILING`, `DEGRADED`, `SLOW`, `OPERATIONAL`), and lack Phases A–D architecture documentation (`0005`–`0006`, lease fencing, outbox outage short-circuiting, ephemeral `pw_test_*` test fixtures).
- **[.env.example](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/.env.example):** Matches `backend/app/core/config.py`, missing `NEXT_PUBLIC_API_URL` and `TEST_DATABASE_URL` documentation.

### 20-Item Documentation Plan
1. **Project Overview:** Concise product summary, stack (`FastAPI`, `SQLAlchemy 2`, `PostgreSQL`, `Celery`, `Redis`, `Next.js 16`), current status vs roadmap.
2. **Product Requirements (PRD v3):** Updated implemented capabilities (8-state monitoring, config versioning, lifecycle scoping, ML advisory snapshots) vs backlog (multi-tenant notifications, rollups).
3. **System Architecture:** Updated control-plane/data-plane diagrams matching `main` after Phase D.5.2.
4. **Backend Architecture:** Module map (`api/v1`, `adaptive`, `core`, `events`, `execution`, `incidents`, `ml`, `models`, `notifications`, `scheduler`, `workers`).
5. **Frontend Architecture:** Next.js 16 App Router structure, polling/cancellation (`AbortController` + epoch guard), token flow, `health.ts` presentation layer.
6. **Database Schema & ER Diagram:** All 9 PostgreSQL tables, constraints (`uq_active_incident_per_monitor`, `uq_anomaly_snapshot_monitor_config`, `uq_execution_monitor_schedule`), and `0001`–`0006` evolution.
7. **API Reference:** Complete v1 endpoints, auth headers, request/response schemas, `404` anti-IDOR semantics, pagination bounds.
8. **Scheduler & Worker Lifecycle:** `SKIP LOCKED` leasing, `lease_token` fencing, commit-before-probe transaction split, `300s` stale recovery.
9. **Incident Lifecycle:** Consecutive failure threshold, `db.flush()` ordering, `OPEN` / `RESOLVED` / `SUPERSEDED` rules, pause/resume vs config-change boundaries.
10. **Outbox & Notification Architecture:** Claim tokens, broker-outage short-circuiting, primary-exception preservation, retry/backoff, `SKIPPED` vs `FAILED` states.
11. **ML Methodology & Model Lifecycle:** `heuristic-v1` vs `iforest-v1` feature extraction, in-sample scoring, TTL freshness, concurrency-safe upserts, and clear distinction from `research/`.
12. **Security Architecture:** `MonitorCreate` validation, `validate_destination`, `PinnedAsyncTransport`, redirect checks, credential redaction, known hardening backlog (`client.stream`).
13. **Environment Variables:** Unified `.env` catalog covering backend, `NEXT_PUBLIC_API_URL`, `TEST_DATABASE_URL`, and SMTP overrides.
14. **Local Development Setup:** Authoritative setup using one standardized virtualenv, Docker Compose, Alembic upgrade, FastAPI, Celery worker (`--pool=solo` on Windows), Celery Beat, and Next.js.
15. **Testing Guide:** Ephemeral `pw_test_<hex>` PostgreSQL isolation on port `5434`, safety guards, mocked vs PG integration suites, Ruff, ESLint, TSC.
16. **Deployment Guide:** Containerization (`Dockerfile`s), Gunicorn/Uvicorn + Celery worker/Beat + Redis TLS/ACL + non-root runtime + environment validation.
17. **Operations & Troubleshooting:** Interpreting `/health`, `/health/ready`, `/health/live`, stalled Beat recovery, outbox backlog inspection, Celery queue drainage.
18. **Backup & Disaster Recovery:** PostgreSQL `pg_dump`/WAL backup schedule, tested restore verification, Alembic rollback rules, Redis loss recovery via PostgreSQL truth.
19. **Known Limitations:** Single global `NOTIFICATION_EMAIL`, raw-table analytics without rollups, in-sample ML limitations, `failure_threshold` UI omission, N+1 polling.
20. **Future Roadmap:** Prioritized post-Phase E milestones aligned with Section 14.

---

## 13. Prioritized Gap Register

### P0 — Release Blockers
| ID | Area | Finding | Severity | Evidence | Required action | Dependency |
| --- | --- | --- | --- | --- | --- | --- |
| **GAP-01** | HTTP Execution / Security | `run_http_check` buffers full HTTP body before checking `MAX_RESPONSE_BYTES` (`1 MB`) | High | `backend/app/execution/engine.py:39-45` (`await client.request(...)` instead of `client.stream(...)`) | Stream response via `client.stream(...)`, close stream immediately on overflow, add >1 MB streaming test | None |

### P1 — Required Before Production
| ID | Area | Finding | Severity | Evidence | Required action | Dependency |
| --- | --- | --- | --- | --- | --- | --- |
| **GAP-02** | Database & Migrations | Application DB (`5432/api_monitor`) migration state (`0005`–`0006`) unverified/unapplied; non-concurrent indexes lock large tables | High | `backend/alembic/env.py:13`, `0005_outbox_reliability.py`, `0006_phase_b_monitoring_intelligence.py` | Authorize inspection of target DB, take pre-migration backup, run `alembic upgrade head`, add migration CI test on disposable clone | User DB authorization |
| **GAP-03** | Full Regression Verification | All `211` collected backend tests + `npm run build` have not been run together cleanly after consolidation | High | `pytest --collect-only` = 211 items; prior runs recorded 126 (subset) or 209 (pre-closure) | Execute full 211-test suite against isolated PG `5434`, Ruff, ESLint, TSC, and `next build` | PG `5434` daemon |
| **GAP-04** | Repository Hygiene | `48` modified/untracked changes uncommitted; historical dumps (`codex_changes.txt`, `reliability-review.zip`), Next agent files, and dual venvs clutter workspace | Medium | `git status --short` (48 entries); root `venv/` + `.venv/` | Clean/ignore generated & historical artifacts; stage & commit logical groups; standardize on one venv | GAP-03 verification |
| **GAP-05** | Notifications / Multi-tenancy | Email alerts route to a single global `NOTIFICATION_EMAIL` across all workspaces | Medium | `backend/app/notifications/email.py:34,123` (`settings.notification_email`) | Add workspace-scoped `notification_channels` (email/webhook) + migration + per-tenant routing | GAP-02 |
| **GAP-06** | Auth & Session Security | `localStorage` JWT without refresh/revocation, no login/register rate limiting, overly broad `allow_methods`/`headers=["*"]` | Medium | `frontend/app/page.tsx:46,304`; `security.py:12,23`; `auth.py:13-33`; `main.py:27-33` | Implement rate limiting, explicit CORS allowlists, and `HttpOnly` cookie session or refresh/revocation flow | None |
| **GAP-07** | Deployment & Operations | No production Dockerfiles/manifests, no Redis ACL/TLS enforcement, `/health/ready` reports ready with `workers_online == 0` | Medium | Root `docker-compose.yml` (dev only); `core/health.py:210` | Add backend/frontend Dockerfiles, production Compose/deploy config, Redis auth/TLS config, and worker/Beat readiness controls | GAP-02 |
| **GAP-08** | Automated Frontend Tests | Zero automated unit/component/E2E tests in `frontend/` | Medium | `frontend/` glob for `*.test.*`/`*.spec.*` = 0 | Add Vitest + React Testing Library for `health.ts`/views and Playwright E2E CI smoke suite | None |

### P2 — Important Product Improvements
| ID | Area | Finding | Severity | Evidence | Required action | Dependency |
| --- | --- | --- | --- | --- | --- | --- |
| **GAP-09** | Frontend UI / Contract Parity | `AnalyticsView` shows `0` when `analytics === null`; `getAdaptivePresentation` & `REASON_LABELS` contain legacy enum names | Medium | `OverviewAndAnalyticsView.tsx:448-463`; `frontend/app/lib/health.ts:147-194` | Show `...`/`—` on unavailable analytics; align `health.ts` keys with `STABLE`/`SLOW`/`DEGRADED`/`FAILING` & `engine.py` failure codes | None |
| **GAP-10** | Performance / API Efficiency | Frontend triggers N+1 `/executions/latest` calls every 15s; missing workspace creation UI (`createWorkspace` unused) & incident pagination (`limit=100`) | Medium | `page.tsx:51-82,236`; `api.ts:238`; `incidents.py:14-31` | Embed `latest_execution` in monitor projection or batch endpoint; add `offset` + `monitor_id` filter to `/incidents`; wire workspace creation modal | None |
| **GAP-11** | Database Scalability | Unbounded raw `executions` table without retention/rollups/partitioning; missing `(monitor_id, scheduled_at DESC)` index | Medium | `analytics.py:39-75`; `executions.py:106-116`; `models/monitor.py` | Add covering indexes (`executions(monitor_id, scheduled_at DESC)`), rollup/retention worker task, and cursor pagination | GAP-02 |
| **GAP-12** | Worker Queue & Logging | `train_anomaly_models` loops/fits synchronously in 1 task; `print("[ADAPTIVE] ...")` bypasses structured logging; shared Celery queue | Low | `workers/tasks.py:258,398-438`; `celery_app.py` | Fan out `train_monitor_anomaly.delay`, separate `ml`/`notifications` queues, adopt structured JSON logging | None |
| **GAP-13** | Monitor / Execution Edge Cases | Trailing-dot public hosts fail `PinnedNetworkBackend` lookup; `failure_threshold` not editable via `MonitorCreate` API | Low | `destination.py:39` vs `transport.py:25`; `schemas/monitor.py:21-28` vs `adaptive/health.py:26` | Strip trailing `.` in `PinnedNetworkBackend.connect_tcp` (`host.rstrip(".").lower()`); optionally expose `failure_threshold` & `GET /monitors/{id}` | None |
| **GAP-14** | Documentation | `README.md` and `Required files/*` lag Phases A–D; backup/recovery & runbooks absent | Low | `README.md`, `Required files/*.md` | Execute the 20-section documentation plan in `docs/` | GAP-04 |

### P3 — Future Enhancements
| ID | Area | Finding | Severity | Evidence | Required action | Dependency |
| --- | --- | --- | --- | --- | --- | --- |
| **GAP-15** | ML & Telemetry Intelligence | `IsolationForest` fits in-sample without holdout calibration, seasonality features, or serialized baseline persistence | Low | `backend/app/ml/anomaly.py:119-142` | Evaluate walk-forward baselines from `research/`, separate fit/score baseline windows, add seasonality & drift metrics | GAP-11 |
| **GAP-16** | Enterprise / Product Features | No multi-user workspace invites/RBAC UI, webhooks/Slack channels, Prometheus metrics, or multi-step recovery hysteresis | Low | `workspaces.py`, `deps.py`, `incidents/service.py` | Add RBAC policies, webhook/Slack channels, OpenTelemetry/Prometheus exporter, configurable `recovery_threshold` | GAP-05, GAP-07 |

---

## 14. Recommended Implementation Roadmap

Ordered strictly by risk, dependency, and safe rollout gates:

### Phase 1 — Security & Correctness Hotfixes
- **Objective:** Eliminate P0/high correctness & security defects before any release or staging commit.
- **Deliverables:** Streaming `MAX_RESPONSE_BYTES` enforcement in `run_http_check`, trailing-dot host lookup fix in `PinnedNetworkBackend`, `AnalyticsView` `null` state fix, `health.ts` adaptive/failure enum alignment, auth endpoint rate-limiting + explicit CORS allowlists, `/health/ready` worker awareness option.
- **Likely Files:** `backend/app/execution/engine.py`, `backend/app/execution/transport.py`, `backend/app/main.py`, `backend/app/api/v1/auth.py`, `frontend/app/components/OverviewAndAnalyticsView.tsx`, `frontend/app/lib/health.ts`.
- **Dependencies:** None.
- **Risks:** Streaming rewrite must preserve redirect hop loop cleanly without leaking `AsyncClient` connections.
- **Acceptance Criteria & Required Tests:** Regression test proving >1 MB HTTP stream aborts immediately without buffering full payload; unit tests verifying `STABLE`/`SLOW`/`DEGRADED`/`FAILING` badge mapping and `AnalyticsView` null state.
- **Complexity:** Low–Medium | **DB Migration:** No | **External Infra:** Isolated PG `5434` for backend suite.

### Phase 2 — Full Verification, Hygiene & Git Consolidation
- **Objective:** Achieve a clean, reproducible, committed repository baseline on `main`.
- **Deliverables:** Remove/relocate `codex_changes.txt` & `reliability-review.zip`, gitignore `frontend/AGENTS.md` & `frontend/CLAUDE.md`, standardize one Python venv, execute full `211+` backend tests + Ruff + ESLint + TSC + `next build`, commit staged groups cleanly.
- **Likely Files:** `.gitignore`, staging across `backend/`, `frontend/`, `docs/`.
- **Dependencies:** Phase 1.
- **Risks:** `next build` updates `frontend/next-env.d.ts` (decide standard dev vs build entry policy).
- **Acceptance Criteria & Required Tests:** `100%` backend suite pass on `5434`, clean Ruff, clean ESLint/TSC/`next build`.
- **Complexity:** Low | **DB Migration:** No | **External Infra:** PG `5434`.

### Phase 3 — Frontend Automated Testing & API Efficiency
- **Objective:** Close automated frontend regression and dashboard polling gaps.
- **Deliverables:** Add Vitest + React Testing Library + Playwright suite; batch `latest_execution` projection or list embedding to remove N+1 polling; add `offset`/`monitor_id` filters to `GET /incidents`; expose `createWorkspace` UI; improve client SSRF pre-validation & monitor detail chart/incident filtering.
- **Likely Files:** `frontend/package.json`, `frontend/tests/*`, `frontend/app/page.tsx`, `frontend/app/components/*`, `backend/app/api/v1/monitors.py`, `backend/app/api/v1/incidents.py`.
- **Dependencies:** Phase 2.
- **Risks:** Changing `MonitorResponse` to embed `latest_execution` requires coordinating frontend & backend schemas cleanly.
- **Acceptance Criteria & Required Tests:** Automated Vitest + Playwright auth/CRUD/lifecycle/incident CI suite passes; monitor list sync sends `O(1)` requests regardless of monitor count.
- **Complexity:** Medium | **DB Migration:** Optional/No | **External Infra:** Local PG + Redis for E2E.

### Phase 4 — Authorized Database Migration Validation & Scalability Hardening
- **Objective:** Safely bring `api_monitor` DB schema to head and prepare indexes/rollups for growth.
- **Deliverables:** Authorized inspection/backup of target `5432/api_monitor`, `alembic upgrade head` validation, automated Alembic upgrade/downgrade roundtrip test on disposable ephemeral schemas, `0007` migration for `executions(monitor_id, scheduled_at DESC)` + retention/rollup tables, fan out `train_anomaly_models` into per-monitor tasks.
- **Likely Files:** `backend/alembic/versions/0007_*`, `backend/app/models/monitor.py`, `backend/app/workers/tasks.py`, `backend/tests/test_migrations.py`.
- **Dependencies:** Explicit user authorization for target DB + Phase 2.
- **Risks:** Lock contention during index creation on populated tables (mitigate with `CONCURRENTLY` outside transactions where needed).
- **Acceptance Criteria & Required Tests:** Upgrade/downgrade + schema parity passes cleanly; long-running retention & rollup tests pass on PG `5434`.
- **Complexity:** Medium–High | **DB Migration:** Yes (`0007`) | **External Infra:** Authorized target PostgreSQL instance.

### Phase 5 — Multi-Tenant Notifications, Auth Hardening & Deployment Readiness
- **Objective:** Move PulseWatch from single-tenant dev prototype settings to production-ready multi-tenant SaaS operations.
- **Deliverables:** Per-workspace `notification_channels` (email + webhook) & cooldowns, `HttpOnly` cookie/refresh-token session model, structured JSON logging (`print` removal), multi-queue Celery routing, production `Dockerfile`s & TLS/Redis ACL deployment config, full 20-section documentation suite incl. backup/DR runbook.
- **Likely Files:** `backend/app/models/*`, `backend/app/notifications/*`, `backend/app/core/security.py`, `backend/app/workers/celery_app.py`, `Dockerfile*`, `docs/*`.
- **Dependencies:** Phase 4.
- **Risks:** Auth cookie migration affects frontend CORS/credential configuration; webhook delivery inherits SSRF boundary requirements (must reuse `PinnedAsyncTransport`/`validate_destination`!).
- **Acceptance Criteria & Required Tests:** Cross-workspace notification isolation tests, webhook SSRF rejection tests, containerized smoke test + backup/restore drill pass.
- **Complexity:** High | **DB Migration:** Yes (`0008`) | **External Infra:** Docker, SMTP sandbox, Redis with ACL/TLS.

### Phase 6 — Advanced ML & Enterprise Evolution
- **Objective:** Elevate anomaly detection from in-sample sliding heuristics to validated research-backed forecasting and enterprise features.
- **Deliverables:** Walk-forward calibrated anomaly/forecasting models promoted from `research/`, workspace RBAC + member invitations, Prometheus/OTel metrics, configurable `recovery_threshold`.
- **Dependencies:** Phase 5 & real multi-week telemetry accumulation.
- **Complexity:** High | **DB Migration:** Yes | **External Infra:** Observability stack.

---

## 15. Commands Executed and Results

| Command | Purpose | Exit Code | Key Output / Result |
| --- | --- | --- | --- |
| `Test-Path "C:\Users\Evaan\Downloads\skills.md"`, `Test-Path ".\docs\PHASE_E_VERIFICATION_AND_GAP_ASSESSMENT.md"` | Verify skills inventory & confirm new report path absent | `0` | Skills inventory `True`; `docs/` `True`; report file `False` |
| `git rev-parse --abbrev-ref HEAD; git rev-parse HEAD; git log -1 --oneline` | Confirm branch & HEAD baseline | `0` | `main`, `1c5f57d049861b4914c7d41510ad4fe9f6770dfe` |
| `git status --short; git diff --stat --no-color` | Inventory working tree delta | `0` | `48` entries (`26` M, `22` ??); `26 files changed, 8942 insertions(+), 4205 deletions(-)` |
| `Get-ChildItem -Path backend/app,frontend/app,docs,"Required files" -File -Recurse` | Inventory source & documentation files | `0` | Listed all backend, frontend, and doc modules |
| `Get-ChildItem -Path research -File -Recurse` | Inventory research directory | `0` | Verified decoupled research scripts and CSVs |
| `.\.venv\Scripts\ruff.exe check --no-cache backend` | Static Python lint without edits/cache writes | `0` | `All checks passed!` |
| `.\.venv\Scripts\pytest.exe backend/tests --collect-only -q -p no:cacheprovider` | Safe test discovery without DB execution | `0` | `211 tests collected in 5.37s` (`StarletteDeprecationWarning` on `httpx`/`TestClient`) |
| `npx --no-install eslint .` (in `frontend/`) | Static JS/TS/Next ESLint check without autofix | `0` | Clean pass (`0` errors/warnings printed) |
| `npx --no-install tsc --noEmit --incremental false` (in `frontend/`) | Strict TypeScript type-check with zero file output | `0` | Clean pass |
| `git status --short \| Measure-Object -Line; Test-Path "frontend/.eslintcache"` | Verify read-only checks created zero working-tree changes | `0` | Still `48` entries; `.eslintcache` `False` |

*(Cumulative offline Alembic SQL and ORM DDL parity were additionally verified read-only immediately prior on the identical `48`-entry working tree via `alembic -c backend/alembic.ini upgrade head --sql` (`rc=0`), `downgrade 0006_phase_b:base --sql` (`rc=0`), and `Base.metadata.sorted_tables` DDL inspection.)*

---

## 16. Commands Intentionally Not Executed and Why

| Command / Operation | Reason Intentionally Not Executed |
| --- | --- |
| `pytest backend/tests` (actual test execution) | Prohibited by Phase E rules: integration fixtures create/drop `pw_test_*` schemas on PostgreSQL port `5434`. |
| Any query or inspection against PostgreSQL `5432`, `5433`, `5434` | Phase E prohibits all database connections; `5432/api_monitor` state remains Blocked pending explicit user authorization, and `5433` is permanently off-limits. |
| `alembic upgrade` / `alembic downgrade` (live) | Prohibited DB mutation & unauthorized target DB connection. |
| `npm run build` (`next build`) | Mutates `.next/` cache and previously modified tracked `frontend/next-env.d.ts`. |
| `ruff check --fix` / `eslint --fix` | Mutates files; non-mutating check-only flags were used instead. |
| `git add` / `commit` / `reset` / `clean` / `rm` | Strictly prohibited in read-only Phase E. |
| Live Celery/Redis/SMTP execution | Prohibited in Phase E to prevent broker mutations, process changes, or outbound email delivery. |

---

## 17. Historical Claims Not Independently Verified

The following results come exclusively from prior session/phase reports and remain **Historical** (not re-executed in Phase E):
- **126 backend regression tests passed** (frontend runtime remediation run) and **209 backend tests passed** (Phase D.5.1 / D.4.1 runs) against isolated PostgreSQL `127.0.0.1:5434`.
- **Live infrastructure smoke tests (Phase D.5.1 / D.5.2):** Docker Redis container (`pulsewatch-d5-redis` on `6380`), live Celery worker/Beat execution, temporary Cloudflare Quick Tunnel HTTP `200->500->200` incident recovery, and worker-loss `SIGKILL` lease-fencing drill.
- **Next.js `npm run build` (`next build`)** passing and **authenticated browser runtime verification** (Phase C.1 and post-Codex frontend pass).

---

## 18. Final Engineering Readiness Assessment

**Verdict: Conditionally Ready for Controlled Hardening & Staging; NOT Ready for Production Release.**

PulseWatch has an unusually solid core reliability foundation for its stage: PostgreSQL-authoritative leasing (`SKIP LOCKED`), lease-token worker fencing, atomic config/lifecycle versioning, `autoflush=False`-safe incident evaluation, transactional outbox outage handling, and pinned anti-DNS-rebinding transport represent production-grade engineering decisions rather than prototype scaffolding.

However, **four non-negotiable gates** remain before production deployment:
1. Fixing the **High-severity streaming response-size vulnerability (`GAP-01`)** in `backend/app/execution/engine.py`.
2. Executing a **unified full validation run (`211` backend tests + frontend build + Ruff/ESLint/TSC)** and committing cleanly out of the current 48-entry uncommitted working tree (**`GAP-03`**, **`GAP-04`**).
3. Obtaining authorization to inspect and migrate the **target application database (`5432/api_monitor`)** (**`GAP-02`**).
4. Adding **automated frontend tests (`GAP-08`)**, **multi-tenant notification channels (`GAP-05`)**, and **production auth/Redis/deployment hardening (`GAP-06`, `GAP-07`)**.
