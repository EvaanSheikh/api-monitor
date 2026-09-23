from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Iterable, Optional

import math
import statistics


@dataclass
class ExecutionObservation:
    """
    Research-only representation of one monitor execution.
    """

    checked_at: datetime
    response_time_ms: Optional[float]
    status_code: Optional[int]
    response_size_bytes: Optional[int]
    is_up: bool
    failure_code: Optional[str] = None


@dataclass
class FeatureVector:
    """
    Feature vector generated from historical execution telemetry.
    """

    latency_ms: float
    latency_mean_ms: float
    latency_std_ms: float

    status_code: int
    response_size_bytes: float

    success_rate: float
    failure_rate: float

    consecutive_failures: int
    consecutive_successes: int

    latency_change_ratio: float
    recent_failure_rate: float


def _safe_mean(values: list[float]) -> float:
    if not values:
        return 0.0

    return statistics.fmean(values)


def _safe_std(values: list[float]) -> float:
    if len(values) < 2:
        return 0.0

    return statistics.stdev(values)


def _safe_ratio(
    numerator: float,
    denominator: float,
) -> float:
    if denominator == 0:
        return 0.0

    return numerator / denominator


def _consecutive_state(
    observations: list[ExecutionObservation],
    state: bool,
) -> int:

    count = 0

    for observation in reversed(observations):

        if observation.is_up != state:
            break

        count += 1

    return count


def build_feature_vector(
    history: Iterable[ExecutionObservation],
) -> FeatureVector:
    """
    Build features for the newest execution.

    IMPORTANT:
    The current execution is NOT included when calculating
    the historical latency baseline.

    Expected input order:

        oldest -> newest
    """

    observations = list(history)

    if not observations:
        raise ValueError(
            "At least one execution is required."
        )

    current = observations[-1]

    previous_observations = observations[:-1]

    historical_latencies = [
        float(item.response_time_ms)
        for item in previous_observations
        if (
            item.response_time_ms is not None
            and math.isfinite(
                float(item.response_time_ms)
            )
        )
    ]

    current_latency = (
        float(current.response_time_ms)
        if current.response_time_ms is not None
        else 0.0
    )

    mean_latency = _safe_mean(
        historical_latencies
    )

    std_latency = _safe_std(
        historical_latencies
    )

    successful = sum(
        1
        for item in observations
        if item.is_up
    )

    failed = (
        len(observations) - successful
    )

    success_rate = _safe_ratio(
        successful,
        len(observations),
    )

    failure_rate = _safe_ratio(
        failed,
        len(observations),
    )

    consecutive_failures = _consecutive_state(
        observations,
        state=False,
    )

    consecutive_successes = _consecutive_state(
        observations,
        state=True,
    )

    latency_change_ratio = 0.0

    if len(observations) >= 2:

        previous = observations[-2]

        if (
            previous.response_time_ms is not None
            and previous.response_time_ms > 0
            and current.response_time_ms is not None
        ):

            latency_change_ratio = (
                current_latency
                - float(previous.response_time_ms)
            ) / float(
                previous.response_time_ms
            )

    recent_window = observations[-10:]

    recent_failures = sum(
        1
        for item in recent_window
        if not item.is_up
    )

    recent_failure_rate = _safe_ratio(
        recent_failures,
        len(recent_window),
    )

    return FeatureVector(
        latency_ms=current_latency,

        latency_mean_ms=mean_latency,

        latency_std_ms=std_latency,

        status_code=current.status_code or 0,

        response_size_bytes=float(
            current.response_size_bytes or 0
        ),

        success_rate=success_rate,

        failure_rate=failure_rate,

        consecutive_failures=consecutive_failures,

        consecutive_successes=consecutive_successes,

        latency_change_ratio=latency_change_ratio,

        recent_failure_rate=recent_failure_rate,
    )