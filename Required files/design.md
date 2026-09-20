# PulseWatch — Design System

**Version:** 2.0  
**Status:** Current UI Baseline  
**Updated:** 2026-09-20

## 1. Design Objective

PulseWatch is an operational engineering tool. The UI prioritizes system state, monitor health, execution telemetry, incidents, and actionable technical information over decorative presentation.

The current dashboard already follows the main direction of a technical monitoring console. Visual changes must not obscure actual backend state.

## 2. Current Application Structure

The dashboard currently uses:

```text
App Shell
├── Sidebar
├── Top Bar
├── Connection/System Status
├── Overview
├── Monitors
├── Incidents
└── Analytics
```

The frontend is workspace-aware and displays backend connection state. Monitor creation and management are integrated into the dashboard.

## 3. Status Semantics

Status must represent backend state rather than frontend assumptions.

| State | Meaning |
|---|---|
| Operational | Recent successful health checks |
| Degraded | Health/latency indicates a non-critical degradation |
| Down | Active failure/incident condition |
| Paused | Monitor intentionally disabled |
| Unknown | Insufficient or unavailable telemetry |
| Offline | Control-plane connection unavailable |

Color must never be the only status indicator.

## 4. Visual Baseline

### Dark theme

```text
Background:  #09090B
Surface:     #111113
Elevated:    #18181B
Higher:      #1F1F23
Border:      #27272A
```

### Primary

```text
#3B82F6
```

### Semantic

```text
Success: #22C55E
Warning: #F59E0B
Danger:  #EF4444
Info:    #06B6D4
```

These colors are semantic. They should not be used as decoration or as the only encoding of data.

## 5. Typography

Use a clean sans-serif UI font. Technical values such as:

- URLs,
- status codes,
- execution IDs,
- timestamps,
- failure codes

should use a monospace treatment where it improves scanability.

## 6. Dashboard Hierarchy

The main hierarchy is:

```text
Page title
 ↓
System connection/status
 ↓
KPI summary
 ↓
Monitor health
 ↓
Latency/execution trends
 ↓
Incidents
 ↓
Detailed records
```

The dashboard should not claim a monitor is healthy merely because the browser can reach the FastAPI backend. Backend connection health and target-monitor health are separate concepts.

## 7. Monitor Presentation

Each monitor row/card should expose, where available:

- status,
- monitor name,
- URL,
- active/paused state,
- last check,
- response time,
- uptime,
- incident indicator.

Do not fabricate values when telemetry is unavailable. Display `—`, `Unknown`, or an explicit unavailable state.

## 8. Incident Presentation

An incident view should show:

- affected monitor,
- current status,
- opened time,
- duration where available,
- failure classification,
- related executions,
- recovery state.

Do not display an inferred root cause as fact unless the backend actually establishes it.

## 9. Execution Presentation

Execution details should prefer exact technical values:

```text
Execution ID
Timestamp
Status code
Response time
Response size
Failure code
Attempt count
Completion time
```

As richer timing telemetry is implemented, DNS/connection/TLS phases may be added.

## 10. Analytics Presentation

Analytics should provide:

- uptime,
- response-time trend,
- execution history,
- incident frequency/duration,
- success/failure distribution.

Use readable units and time ranges. Do not use decorative rainbow charts or misleading averages for percentile metrics.

## 11. Loading/Error/Empty States

Every backend-driven screen must handle:

- loading,
- success,
- empty,
- backend offline,
- unauthorized,
- forbidden,
- request failure,
- partial/degraded data.

Errors should explain what failed and provide the next action where possible.

## 12. Current Frontend Rectification Requirements

The current `page.tsx` has previously exhibited TypeScript/state errors involving telemetry state, modal/page setters, token/workspace references, and related declarations. These must be resolved before the UI is considered stable.

The rectification rule is:

```text
Backend contract
      ↓
Typed frontend state
      ↓
UI mapping
```

not:

```text
UI assumption
      ↓
Invented backend field
```

## 13. Responsive Behavior

Desktop is the primary operational view. Tablet and mobile layouts should remain usable without simply shrinking the desktop dashboard.

## 14. Accessibility

Maintain:

- keyboard navigation,
- visible focus states,
- semantic controls,
- accessible labels,
- non-color status indicators,
- adequate contrast.

## 15. Design Rules

Avoid:

- excessive gradients,
- glassmorphism,
- decorative animations,
- neon status effects,
- giant cards,
- unnecessary shadows,
- fake telemetry,
- status colors that contradict backend state.

The UI should communicate operational truth before visual polish.
