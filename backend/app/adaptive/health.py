from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from app.adaptive.policy import (
    choose_next_interval,
    get_telemetry_freshness_window_seconds,
)
from app.models.monitor import Execution, Monitor
from app.schemas.monitor import HealthState

NON_ENDPOINT_FAILURE_CODES = (
    "WORKER_LOST",
    "CONFIG_SUPERSEDED",
    "MONITOR_PAUSED",
    "LIFECYCLE_SUPERSEDED",
)
IGNORED_FAILURE_CODES = frozenset(NON_ENDPOINT_FAILURE_CODES)
MATERIAL_CONFIG_FIELDS = (
    "url",
    "method",
    "timeout_seconds",
    "expected_status_code",
    "failure_threshold",
)


@dataclass(frozen=True)
class MonitorHealthEvaluation:
    """Unified authoritative health state and adaptive scheduling projection."""

    health_state: HealthState
    health_reason: str
    adaptive_state: str
    adaptive_reason: str
    adaptive_interval_seconds: int


def is_genuine_current_execution(execution: Execution, monitor: Monitor) -> bool:
    """Return True if an execution belongs to the monitor's current config and lifecycle
    generation and represents a genuine terminal probe observation."""
    if execution.status not in {"SUCCEEDED", "FAILED"}:
        return False
    if execution.failure_code in IGNORED_FAILURE_CODES:
        return False
    if getattr(execution, "config_version", 1) != getattr(monitor, "config_version", 1):
        return False
    return getattr(execution, "lifecycle_version", 1) == getattr(
        monitor, "lifecycle_version", 1
    )


def evaluate_monitor_health(
    *,
    monitor: Monitor,
    recent_executions: Sequence[Execution],
    has_active_incident: bool,
    now: datetime | None = None,
) -> MonitorHealthEvaluation:
    """Single authoritative backend health-state evaluator.

    Precedence order:
    1. PAUSED: Monitor is paused (is_active is False); takes precedence over history.
    2. UNKNOWN: No valid completed probe exists for current config/lifecycle generation.
    3. STALE: Latest valid probe is older than freshness window.
    4. DOWN: Fresh probe is FAILED and an active Incident exists for current config_version.
    5. FAILING: Fresh consecutive_failures >= 2 without an active incident yet.
    6. DEGRADED: Single fresh genuine failure without an active incident.
    7. SLOW: Fresh SUCCEEDED probe with >= 20% latency increase over a fresh prior SUCCEEDED probe.
    8. OPERATIONAL: Active monitor with fresh SUCCEEDED probe and healthy latency.
    """
    if now is None:
        now = datetime.now(UTC)

    base_interval = max(10, monitor.interval_seconds)

    if not monitor.is_active:
        return MonitorHealthEvaluation(
            health_state="PAUSED",
            health_reason="monitor_paused",
            adaptive_state="PAUSED",
            adaptive_reason="monitor_paused",
            adaptive_interval_seconds=monitor.interval_seconds,
        )

    scoped = [ex for ex in recent_executions if is_genuine_current_execution(ex, monitor)]
    if not scoped or scoped[0].completed_at is None:
        return MonitorHealthEvaluation(
            health_state="UNKNOWN",
            health_reason="no_telemetry",
            adaptive_state="UNKNOWN",
            adaptive_reason="no_telemetry",
            adaptive_interval_seconds=monitor.interval_seconds,
        )

    latest = scoped[0]
    freshness_window = get_telemetry_freshness_window_seconds(monitor.interval_seconds)
    cutoff = now - timedelta(seconds=freshness_window)

    if latest.completed_at < cutoff:
        return MonitorHealthEvaluation(
            health_state="STALE",
            health_reason="telemetry_stale",
            adaptive_state="STALE",
            adaptive_reason="telemetry_stale",
            adaptive_interval_seconds=monitor.interval_seconds,
        )

    consecutive_failures = 0
    for execution in scoped:
        if execution.status == "FAILED":
            consecutive_failures += 1
        else:
            break

    previous_response_time = None
    if latest.status == "SUCCEEDED" and len(scoped) >= 2:
        previous_exec = scoped[1]
        if (
            previous_exec.status == "SUCCEEDED"
            and previous_exec.completed_at is not None
            and previous_exec.completed_at >= cutoff
        ):
            previous_response_time = previous_exec.response_time_ms

    decision = choose_next_interval(
        base_interval_seconds=base_interval,
        is_success=latest.status == "SUCCEEDED",
        response_time_ms=latest.response_time_ms,
        previous_response_time_ms=previous_response_time,
        consecutive_failures=consecutive_failures,
    )

    if latest.status == "FAILED":
        if has_active_incident:
            health_state: HealthState = "DOWN"
            health_reason = "active_incident"
        elif consecutive_failures >= 2:
            health_state = "FAILING"
            health_reason = "consecutive_failures"
        else:
            health_state = "DEGRADED"
            health_reason = "execution_failure"
    elif decision.state == "SLOW":
        health_state = "SLOW"
        health_reason = "latency_increase"
    else:
        health_state = "OPERATIONAL"
        health_reason = "healthy_probe"

    return MonitorHealthEvaluation(
        health_state=health_state,
        health_reason=health_reason,
        adaptive_state=decision.state,
        adaptive_reason=decision.reason,
        adaptive_interval_seconds=decision.next_interval_seconds,
    )
