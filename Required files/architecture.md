# PulseWatch — Architecture Specification

**Version:** 2.0  
**Status:** Current Project Baseline  
**Updated:** 2026-09-20

## 1. Purpose

PulseWatch is currently implemented as a FastAPI-based API monitoring platform with PostgreSQL persistence, Redis/Celery background execution, a Next.js dashboard, scheduled HTTP checks, execution telemetry, incident detection, and analytics endpoints.

This document distinguishes the **implemented system** from the **target production architecture**. The target architecture remains the engineering direction; features not yet verified in the current codebase are explicitly marked as planned rather than presented as implemented.

## 2. Current High-Level Architecture

```text
                         USER
                           |
                           v
                +----------------------+
                | Next.js Frontend     |
                | TypeScript           |
                +----------+-----------+
                           |
                       HTTP/JSON
                           |
                           v
                +----------------------+
                | FastAPI Backend      |
                | Control Plane        |
                +----------+-----------+
                           |
          +----------------+----------------+
          |                |                |
          v                v                v
       Auth/AuthZ      Monitor APIs    Workspace APIs
          |                |                |
          +----------------+----------------+
                           |
                           v
                +----------------------+
                | PostgreSQL           |
                | Durable State        |
                +----------+-----------+
                           |
                     Scheduler
                           |
                     Execution rows
                           |
                     Celery / Redis
                           |
                         Worker
                           |
                       HTTPX check
                           |
                      Target API
                           |
                           v
                Execution Result / Telemetry
                           |
                +----------+----------+
                |                     |
                v                     v
          Incident Engine        Analytics APIs
```

## 3. Implemented Components

### Frontend

Current dashboard is implemented in Next.js/TypeScript and provides:

- workspace-aware dashboard state,
- monitor listing and management,
- monitoring overview,
- incident-oriented views,
- analytics-oriented views,
- connection status to the FastAPI backend,
- monitor creation/pause/resume/delete flows already wired to backend APIs.

The current frontend is still being rectified for TypeScript/state errors and should not be treated as production-complete until build/type validation passes.

### FastAPI Control Plane

The backend currently exposes workspace-scoped monitor operations and execution history. The control plane is responsible for authentication, authorization/dependency checks, monitor configuration, and API responses.

Representative routes currently present include:

```text
GET    /workspaces/{workspace_id}/monitors
POST   /workspaces/{workspace_id}/monitors
PUT    /workspaces/{workspace_id}/monitors/{monitor_id}
POST   /workspaces/{workspace_id}/monitors/{monitor_id}/pause
POST   /workspaces/{workspace_id}/monitors/{monitor_id}/resume
DELETE /workspaces/{workspace_id}/monitors/{monitor_id}
GET    /workspaces/{workspace_id}/monitors/{monitor_id}/executions
```

### PostgreSQL

PostgreSQL stores the durable monitoring state and execution history. The current implementation uses SQLAlchemy/Alembic and has migrations for incident/outbox and response-size telemetry.

### Scheduler

The current scheduler determines due monitors, creates logical execution records, and advances the next scheduled check. PostgreSQL state is used for scheduling and lease/recovery behavior.

Advanced scheduling capabilities from the target design — fairness, workspace quotas, target-level limits, jitter, and complete misfire/coalescing policy — remain hardening work unless verified in code.

### Celery + Redis

Celery workers process queued executions through Redis. The worker loads the execution and monitor, runs the HTTP check, persists the result, and evaluates incident state.

### Execution

The current execution path uses HTTPX-based asynchronous HTTP checks and persists telemetry such as:

- status code,
- response time,
- response size,
- success/failure state,
- failure classification,
- completion timestamp,
- execution attempts.

The complete production-grade execution boundary from the target architecture — centralized SSRF validation, redirect revalidation, resource limits, retry budgets, circuit breakers, and connection/concurrency controls — remains a validation/hardening item unless present in the current implementation.

## 4. Current Execution Flow

```text
Monitor
  ↓
PostgreSQL scheduling state
  ↓
Scheduler tick
  ↓
Logical Execution
  ↓
Celery task
  ↓
Execution Attempt
  ↓
HTTPX health check
  ↓
Result classification
  ↓
PostgreSQL Execution Result
  ↓
Incident evaluation
```

The scheduler must never perform the target HTTP request itself.

## 5. Incident Architecture

The current implementation evaluates execution results against a configured failure threshold and maintains active incidents. The observed implementation opens an incident after the configured consecutive-failure threshold and resolves an active incident after a successful execution.

Target lifecycle:

```text
HEALTHY → SUSPECT → OPEN → RECOVERING → RESOLVED
```

Current implementation is simpler and should be extended only when the additional states are required and tested. Incident timestamps must use the actual schema field (`opened_at`) rather than an assumed `started_at` field.

## 6. Transactional Outbox

The current project contains an outbox/dispatcher path introduced with the incident architecture. The intended contract is:

```text
Database state change
        +
Outbox event
        ↓
Same transaction
        ↓
Dispatcher
        ↓
Celery / notification consumer
```

Notification delivery itself is not considered complete until email/webhook delivery, retry, cooldown, and idempotency behavior are verified.

## 7. Analytics

The current backend exposes bounded analytics summaries including uptime/latency information and bounded execution history. Response-size telemetry is also persisted.

The target architecture requires rollups and retention before the system is considered ready for large execution volumes. Raw execution tables must not become the long-term dashboard query source.

## 8. Database Model — Current vs Target

### Currently evidenced

```text
users
workspaces
workspace_members / membership authorization
monitors
executions
execution_attempts
incidents
outbox events
response-size telemetry
```

### Target additions / hardening

```text
monitor_config_versions
schedules
incident_events
notification_channels
notifications
maintenance_windows
audit_logs
usage_records
analytics rollups
research datasets/features/models/experiments/evaluations
```

These should be introduced through migrations and only when their corresponding subsystem is implemented.

## 9. Security Boundary

Outbound monitoring requests are security-sensitive because monitor URLs are user-controlled.

Required production boundary:

```text
URL normalization
 ↓
DNS resolution/validation
 ↓
Private/loopback/link-local/metadata blocking
 ↓
Connection validation
 ↓
HTTPX
 ↓
Redirect destination validation
```

No endpoint may bypass the centralized execution security boundary.

Secrets must not appear in logs, normal API responses, or telemetry records.

## 10. Target Production Architecture

The final target remains:

```text
Next.js
   ↓
FastAPI Control Plane
   ↓
PostgreSQL
   ↓
Scheduler + PG leases
   ↓
Celery / Redis
   ↓
Secure Execution Workers
   ↓
HTTPX
   ↓
Execution Telemetry
   ↓
Incident Engine / Analytics
   ↓
Research Plane
```

The research plane remains isolated from production execution. Any future ML prediction must pass through deterministic policy and safety guardrails.

## 11. Technology Stack — Current Baseline

### Frontend
- Next.js
- TypeScript
- CSS/design-system implementation already present

### Backend
- Python
- FastAPI
- Pydantic
- SQLAlchemy
- Alembic

### Infrastructure
- PostgreSQL
- Redis
- Celery

### HTTP execution
- HTTPX

### Authentication/security
- JWT-based authentication
- password hashing with the configured backend

### Research — planned
- Pandas/NumPy/scikit-learn or another method selected after literature review
- versioned datasets and reproducible experiments

## 12. Architecture Rules

1. PostgreSQL remains the source of truth for durable business state.
2. Redis is infrastructure, not the business database.
3. Scheduler schedules; workers execute.
4. Execution retries do not automatically mean incident creation.
5. Tenant authorization is enforced in the backend.
6. Raw telemetry queries remain bounded.
7. Research code cannot directly control production.
8. New architecture is added only when required by a demonstrated problem.
9. Current implementation status must never be confused with planned capability.
