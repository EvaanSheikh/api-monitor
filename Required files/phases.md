# PulseWatch — Project Phases

**Version:** 2.0  
**Status:** Current Execution Roadmap  
**Updated:** 2026-09-20

## 1. Current Strategy

The project is no longer in architecture-definition mode. The architecture baseline has been established. Work now proceeds by implementation rectification and phase-gated hardening.

```text
ARCHITECTURE BASELINE ✓
        ↓
IMPLEMENTATION AUDIT / RECTIFICATION ← CURRENT
        ↓
CORE PRODUCT VALIDATION
        ↓
SECURITY + RELIABILITY HARDENING
        ↓
TELEMETRY / ANALYTICS HARDENING
        ↓
LITERATURE REVIEW
        ↓
ONE RESEARCH CONTRIBUTION
        ↓
CONTROLLED EXPERIMENTS
        ↓
FINAL HARDENING / PAPER
```

## 2. Phase Status

| Area | Current state | Status |
|---|---|---|
| Product definition | PRD established | Complete |
| Architecture | Updated architecture baseline established | Complete |
| Design system | Defined | Complete |
| Backend foundation | FastAPI + SQLAlchemy + Alembic present | Implemented / validate |
| Auth/workspace | Present in current backend flow | Implemented / validate |
| Monitor CRUD | Present | Implemented |
| Scheduler | Present with PostgreSQL-backed scheduling state | Implemented / harden |
| Celery/Redis workers | Present | Implemented / validate |
| HTTP execution | HTTPX-based checks present | Implemented / security harden |
| Execution telemetry | Present | Implemented |
| Incident engine | Threshold-based open/recovery present | Implemented / harden |
| Outbox | Present | Implemented / validate delivery |
| Analytics | Bounded summaries/history present | Implemented / harden |
| Frontend | Dashboard present | Rectification required |
| Notifications | Not yet treated as complete | Backlog |
| Advanced security | Not yet treated as complete | Backlog |
| Research pipeline | Not implemented as production capability | Future phase |

## 3. Phase A — Current Error Rectification

### Objective

Make the current implementation internally consistent and buildable without changing the architecture.

### Tasks

- inspect backend/frontend contracts,
- fix TypeScript syntax/state errors,
- verify route paths and response fields,
- verify monitor status mapping,
- verify execution history calls,
- verify incident field names,
- verify scheduler timestamps,
- verify Celery task registration,
- verify database migrations,
- run backend tests,
- run frontend type/build checks.

### Exit Criteria

```text
Frontend build/type check: PASS
Backend startup: PASS
Migrations: PASS
Core API tests: PASS
Scheduler test: PASS
Worker execution test: PASS
Incident test: PASS
Dashboard integration: PASS
```

## 4. Phase B — Core Monitoring Validation

Validate the complete path:

```text
Monitor
 ↓
Schedule
 ↓
Execution
 ↓
Worker
 ↓
HTTPX
 ↓
Result
 ↓
Incident
 ↓
Recovery
```

Test scenarios:

- healthy 200 response,
- HTTP 500/503,
- timeout,
- connection failure,
- repeated failures,
- recovery,
- paused monitor,
- deleted monitor,
- multiple monitors.

## 5. Phase C — Security Hardening

Implement and test:

- SSRF protection,
- redirect validation,
- private/loopback/link-local blocking,
- metadata endpoint protection,
- response-size limits,
- timeout boundaries,
- secret redaction,
- workspace authorization/IDOR tests.

No production deployment should occur before this gate.

## 6. Phase D — Scheduler/Worker Hardening

Validate:

- PostgreSQL leases,
- duplicate prevention,
- task idempotency,
- worker restart recovery,
- Redis outage behavior,
- bounded retries,
- scheduler lag handling.

Then add only justified advanced scheduling features:

- fairness,
- quotas,
- jitter,
- target rate limits,
- misfire/coalescing.

## 7. Phase E — Incident/Notification Hardening

Complete:

- incident event history,
- deduplication,
- recovery hysteresis,
- flapping protection,
- notification policies,
- email/webhook delivery,
- retry/cooldown/idempotency.

## 8. Phase F — Analytics/Data Lifecycle

Implement:

- indexed execution queries,
- rollups,
- uptime calculations,
- percentile calculations where statistically valid,
- retention,
- partitioning when justified by volume.

The dashboard must not depend on unbounded raw-history scans.

## 9. Phase G — Research Preparation

Only after reliable telemetry exists:

1. literature review,
2. literature matrix,
3. research gap,
4. research question,
5. hypothesis,
6. dataset/ground truth,
7. baseline selection,
8. proposed method.

The exact ML method is not frozen by this roadmap.

## 10. Phase H — Research Evaluation

Use chronological/walk-forward evaluation where required.

Prevent:

- temporal leakage,
- feature leakage,
- test-set tuning,
- unsupported claims.

Report appropriate metrics and limitations.

## 11. Phase I — Final Validation

### Product
- [ ] End-to-end workflow passes
- [ ] Monitor CRUD passes
- [ ] Execution history passes
- [ ] Incidents pass
- [ ] Recovery passes
- [ ] Notifications pass
- [ ] Analytics pass

### Security
- [ ] SSRF tests pass
- [ ] IDOR/RBAC tests pass
- [ ] Secret leakage tests pass
- [ ] Resource limits pass

### Reliability
- [ ] Duplicate prevention passes
- [ ] Scheduler recovery passes
- [ ] Worker recovery passes
- [ ] Redis recovery passes
- [ ] Outbox recovery passes

### Research
- [ ] Gap documented
- [ ] One research contribution selected
- [ ] Baselines implemented
- [ ] Dataset reproducible
- [ ] Experiments reproducible
- [ ] Results validated

## 12. Anti-Circle Rule

The architecture is considered frozen unless a concrete implementation problem produces evidence that a documented architectural decision is wrong.

The next task is implementation correction, not another architecture redesign.
