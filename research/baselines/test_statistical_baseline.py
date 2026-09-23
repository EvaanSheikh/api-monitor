from datetime import datetime, timedelta

from research.baselines.statistical_baseline import (
    LatencyStatisticalBaseline,
)
from research.features.execution_features import (
    ExecutionObservation,
    build_feature_vector,
)


def make_observation(
    latency: float,
    is_up: bool = True,
):
    return ExecutionObservation(
        checked_at=datetime.now(),
        response_time_ms=latency,
        status_code=200 if is_up else 500,
        response_size_bytes=1000,
        is_up=is_up,
    )


def test_normal_latency_is_not_anomaly():

    history = [
        make_observation(100),
        make_observation(102),
        make_observation(98),
        make_observation(101),
        make_observation(99),
    ]

    features = build_feature_vector(history)

    detector = LatencyStatisticalBaseline(
        z_threshold=3.0
    )

    result = detector.predict(features)

    assert result.is_anomaly is False


def test_large_latency_change_is_anomaly():

    history = [
        make_observation(100),
        make_observation(102),
        make_observation(98),
        make_observation(101),
        make_observation(500),
    ]

    features = build_feature_vector(history)

    detector = LatencyStatisticalBaseline(
        z_threshold=3.0
    )

    result = detector.predict(features)

    assert result.is_anomaly is True