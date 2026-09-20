# PulseWatch — Engineering Rules

**Version:** 2.0  
**Status:** Current Engineering Baseline  
**Updated:** 2026-09-20

## 1. Core Rules

1. Reliability before feature expansion.
2. Security is part of the execution boundary.
3. PostgreSQL is the source of truth for durable business state.
4. Redis is infrastructure, not a second business database.
5. Scheduler schedules; workers execute.
6. Production monitoring must remain functional without AI.
7. Research code remains isolated from production control.
8. Architecture changes require evidence and an ADR.
9. Current implementation status must be distinguished from planned capability.

## 2. Backend Rules

Use:

- Python
- FastAPI
- Pydantic
- SQLAlchemy 2.x
- Alembic

The new backend does not revert to Django.

## 3. HTTP Execution Rules

Use HTTPX for production monitoring requests.

All outbound requests must pass through the centralized execution/security boundary.

Do not add:

- `requests` as a parallel production HTTP client,
- shell/subprocess URL execution,
- ad-hoc HTTP calls from API endpoints.

## 4. Database Rules

Use PostgreSQL for durable state.

Use Alembic migrations for schema changes.

Execution-history queries must be bounded and indexed.

Do not silently change schema fields in frontend code. Backend response contracts are authoritative.

## 5. Scheduler Rules

The scheduler may:

- find due monitors,
- acquire PostgreSQL leases,
- create logical executions,
- submit Celery tasks,
- advance scheduling state.

The scheduler may not execute customer HTTP requests.

Logical execution identity must be stable enough to prevent duplicate execution from concurrent scheduler activity.

## 6. Worker Rules

Workers:

- load the execution,
- load the applicable monitor configuration,
- execute the check,
- record attempts/results,
- evaluate health state.

Workers do not own scheduling truth.

Retries must be bounded and must not be confused with incident transitions.

## 7. Incident Rules

Incident state is derived from execution health policy, not from frontend state.

A single failed attempt is not automatically equivalent to an incident when a failure threshold is configured.

A successful execution can resolve an active incident only according to the configured recovery policy.

Never invent incident timestamps or fields. Use the actual database/API contract.

## 8. Security Rules

Monitor URLs are untrusted input.

Before outbound execution, validate:

- scheme,
- hostname,
- DNS result,
- private ranges,
- loopback,
- link-local,
- metadata endpoints,
- redirect destinations.

Apply connection, response-size, redirect, and execution-time limits.

Secrets must never be logged or exposed through ordinary telemetry/API responses.

## 9. Tenant Isolation

Every workspace-owned resource must be authorized against the authenticated workspace/member context.

Required negative tests include:

```text
User A → Workspace B
User A → Workspace B monitor
User A → Workspace B execution
User A → Workspace B incident
```

All unauthorized cases must fail.

## 10. Frontend Rules

The frontend communicates only with public backend APIs.

It must not access:

- PostgreSQL,
- Redis,
- Celery,
- backend secrets.

Frontend state must match the actual backend response schema.

Before completion:

- TypeScript must compile,
- production build must pass,
- loading/error/empty/unauthorized states must be handled.

## 11. Telemetry Rules

Store useful execution telemetry without storing full response bodies by default.

Current useful telemetry includes:

- status code,
- response time,
- response size,
- success/failure,
- failure classification,
- execution timestamps,
- attempt history.

Future ML features must only use data available at prediction time.

## 12. AI/Research Rules

Do not add an AI model merely to make the project appear AI-enabled.

The research method must follow:

```text
Literature
 ↓
Gap
 ↓
Research Question
 ↓
Hypothesis
 ↓
Baseline
 ↓
Method
 ↓
Evaluation
```

AI cannot be the sole authority for:

- authentication,
- authorization,
- SSRF protection,
- deterministic incident state,
- credentials,
- destructive operations.

If an AI component fails, the deterministic monitoring path continues.

## 13. Testing Rules

Every major subsystem requires tests.

Minimum categories:

- unit,
- API/integration,
- security,
- scheduler/worker,
- incident lifecycle,
- frontend build/type validation.

Important negative tests must cover:

- duplicate scheduling,
- cross-workspace access,
- malicious destinations,
- secret leakage,
- worker failure,
- Redis failure.

## 14. Change Rules

Do not modify the architecture simply because a different design looks cleaner.

A significant change requires:

```text
Problem
 ↓
Evidence
 ↓
Impact
 ↓
Alternatives
 ↓
Decision
```

## 15. Current Priority

The immediate engineering priority is:

```text
RECTIFY CURRENT IMPLEMENTATION
        ↓
VERIFY END-TO-END MONITORING
        ↓
HARDEN SECURITY/RELIABILITY
        ↓
ONLY THEN EXPAND FEATURES/RESEARCH
```
