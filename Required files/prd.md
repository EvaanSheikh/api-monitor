# PulseWatch — Product Requirements Document

**Version:** 2.0  
**Status:** Current Project Baseline  
**Updated:** 2026-09-20

## 1. Product Definition

PulseWatch is a SaaS-style API/service monitoring platform. It periodically executes configurable HTTP/HTTPS checks, records execution telemetry, identifies repeated failures as incidents, and exposes operational history through a web dashboard.

The project has two connected outputs:

1. a working monitoring product;
2. a separate research plane that can later use collected telemetry for an evidence-based intelligent monitoring study.

The research contribution is not treated as fixed until the literature-review and research-problem gates are completed.

## 2. Current Implemented Product

The current implementation already provides the core monitoring loop:

```text
Workspace
  ↓
Create Monitor
  ↓
Store monitor configuration
  ↓
Scheduler detects due monitor
  ↓
Create execution
  ↓
Celery worker
  ↓
HTTPX request
  ↓
Persist result
  ↓
Incident evaluation
  ↓
Dashboard / history / analytics
```

Current backend capabilities include monitor CRUD, pause/resume/delete, scheduled execution, execution attempts, execution history, incident threshold evaluation, incident recovery, response-size telemetry, outbox infrastructure, and analytics summaries.

## 3. Current User Workflow

```text
Login
  ↓
Workspace
  ↓
Create Monitor
  ↓
Configure URL + interval + health policy
  ↓
Scheduled Checks
  ↓
Execution History
  ↓
Failure Threshold
  ↓
Incident
  ↓
Successful Recovery
  ↓
Resolved Monitoring State
```

## 4. Core MVP Requirements

### Authentication / Workspace

Required:

- registration/login,
- authenticated requests,
- workspace membership,
- workspace-scoped authorization.

### Monitor

Current monitor functionality includes:

- name,
- URL,
- check interval,
- active state,
- creation/update state,
- pause/resume/delete,
- failure-threshold-driven health evaluation.

The target monitor contract additionally includes method, headers, body, authentication, timeout, expected status, latency threshold, assertions, retry policy, and configuration versioning. These are implementation backlog items unless already present in the current schema.

### Execution Telemetry

Current execution records include:

- monitor reference,
- status code,
- response time,
- response size,
- success/failure state,
- failure code/classification,
- checked/completed timestamps,
- execution attempts.

### Incident Management

Current behavior:

- repeated failures are counted,
- an incident is opened when the configured failure threshold is reached,
- a successful execution resolves the active incident,
- incident records are stored in PostgreSQL.

Target hardening includes richer incident events, recovery hysteresis, maintenance windows, flapping protection, and complete deduplication semantics.

### Analytics

Current analytics provide bounded historical execution/uptime/latency information suitable for the dashboard.

Future production requirements include rollups, percentiles, retention, and large-volume query protection.

## 5. Notifications

Notification delivery is part of the target product boundary but is not considered complete merely because outbox infrastructure exists.

Required completion criteria:

- email/webhook channel configuration,
- notification policies,
- delivery records,
- retries,
- cooldowns,
- idempotency,
- failure recovery.

## 6. Security Requirements

Because users control monitor destinations, SSRF protection is mandatory before production deployment.

Required controls:

- URL normalization,
- HTTP/HTTPS restriction,
- DNS validation,
- IPv4/IPv6 validation,
- private/internal address blocking,
- loopback/link-local blocking,
- cloud metadata protection,
- redirect revalidation,
- connection/timeout limits,
- response-size limits.

Secrets must be excluded from logs and normal API responses.

## 7. Reliability Requirements

Required final behavior:

- PostgreSQL-backed scheduling state,
- scheduler leases,
- duplicate logical-execution protection,
- at-least-once worker delivery,
- bounded retries/backoff/jitter,
- worker recovery,
- Redis recovery without losing scheduling truth,
- outbox recovery,
- bounded execution-history queries.

## 8. Research Boundary

The production monitoring system must remain useful without an ML model.

Research follows:

```text
Telemetry
  ↓
Literature Review
  ↓
Research Gap
  ↓
Research Question
  ↓
Hypothesis
  ↓
Baseline(s)
  ↓
Proposed Method
  ↓
Controlled Evaluation
```

Possible research directions remain candidates only:

- anomaly detection,
- contextual anomaly detection,
- failure prediction,
- alert prioritization,
- incident correlation,
- root-cause inference,
- adaptive monitoring.

No method is called novel solely because PulseWatch implements it.

## 9. Non-Goals

The initial product does not require:

- DNS/TCP/gRPC/browser monitoring,
- Kubernetes/infrastructure monitoring,
- billing,
- multi-region execution,
- autonomous remediation,
- unrestricted LLM agents,
- arbitrary shell/SQL execution by AI,
- microservice decomposition.

## 10. Definition of Done

### Current rectification gate

- frontend TypeScript/build errors resolved,
- backend starts cleanly,
- database migrations are consistent,
- monitor CRUD works,
- scheduler produces one logical execution,
- Celery worker consumes executions,
- HTTP checks persist results,
- incidents open/resolve correctly,
- dashboard reads the actual backend contract,
- no known API/UI field mismatches remain.

### Production hardening gate

- SSRF/security tests pass,
- tenant isolation tests pass,
- failure/recovery tests pass,
- notification delivery is reliable,
- analytics remain bounded at scale,
- observability is operational,
- backup/restore is tested.
