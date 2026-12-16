from dataclasses import dataclass


@dataclass(frozen=True)
class AdaptiveDecision:
    next_interval_seconds: int
    state: str
    reason: str


def get_telemetry_freshness_window_seconds(interval_seconds: int) -> int:
    """Derive the telemetry freshness window in seconds.

    Derived from:
    1. Base probe interval: The monitor is configured to run every `interval_seconds`.
    2. Task & network execution budget: Normal probe timeout <= 60s.
    3. Worker crash recovery budget: Stale execution recovery (tasks.py STALE_EXECUTION_TIMEOUT = 300s)
       takes up to 300s to detect a lost worker, mark WORKER_LOST, and allow rescheduling.
    4. Deterministic window: max(2 * interval_seconds, interval_seconds + 300) guarantees
       at least 2 scheduled check intervals, or 1 interval plus the 300s crash recovery
       allowance before telemetry is deemed stale.
    """
    return max(2 * interval_seconds, interval_seconds + 300)


def choose_next_interval(
    *,
    base_interval_seconds: int,
    is_success: bool,
    response_time_ms: int | None,
    previous_response_time_ms: int | None,
    consecutive_failures: int,
) -> AdaptiveDecision:
    """
    Behavior-aware monitoring policy.

    Base interval is controlled by the monitor configuration.
    The policy temporarily increases monitoring frequency when
    failures or latency degradation are observed.
    """

    base = max(10, base_interval_seconds)

    # Repeated failure: aggressive monitoring.
    if not is_success and consecutive_failures >= 2:
        return AdaptiveDecision(
            next_interval_seconds=max(10, min(15, base)),
            state="FAILING",
            reason="consecutive_failures",
        )

    # Single failure: temporarily increase monitoring frequency.
    if not is_success:
        return AdaptiveDecision(
            next_interval_seconds=max(10, min(30, base)),
            state="DEGRADED",
            reason="execution_failure",
        )

    # Detect a >=20% latency increase on a healthy execution.
    if (
        response_time_ms is not None
        and previous_response_time_ms is not None
        and previous_response_time_ms > 0
        and response_time_ms >= previous_response_time_ms * 1.20
    ):
        return AdaptiveDecision(
            next_interval_seconds=max(10, min(30, base)),
            state="SLOW",
            reason="latency_increase",
        )

    return AdaptiveDecision(
        next_interval_seconds=base,
        state="STABLE",
        reason="stable_success",
    )