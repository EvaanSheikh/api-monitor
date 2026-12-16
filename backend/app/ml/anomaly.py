from __future__ import annotations

import statistics
from dataclasses import dataclass

try:
    import numpy as np
    from sklearn.ensemble import IsolationForest
    _HAS_ML = True
except ImportError:
    _HAS_ML = False
    np = None
    IsolationForest = None


@dataclass
class AnomalyResult:
    is_anomaly: bool
    score: float
    label: str
    reason: str


def detect_anomaly(
    response_times: list[float],
    failure_rates: list[float],
    status_changes: list[int],
) -> AnomalyResult:
    """
    Lightweight read-only anomaly detector.

    Uses recent execution telemetry only.
    It never modifies monitor configuration or execution state.
    """

    if len(response_times) < 5:
        return AnomalyResult(
            is_anomaly=False,
            score=0.0,
            label="INSUFFICIENT_DATA",
            reason="At least 5 historical observations are required.",
        )

    n = min(
        len(response_times),
        len(failure_rates),
        len(status_changes),
    )

    response_times = response_times[-n:]
    failure_rates = failure_rates[-n:]
    status_changes = status_changes[-n:]

    # Datasets under 10 or environments without scikit-learn are handled by deterministic logic.
    if not _HAS_ML or n < 10:
        recent_latency = response_times[-1]
        baseline_latency = (
            statistics.mean(response_times[:-1])
            if len(response_times) > 1
            else response_times[0]
        )

        latency_anomaly = (
            baseline_latency > 0
            and recent_latency > baseline_latency * 1.5
        )

        failure_anomaly = failure_rates[-1] > 0.5
        status_anomaly = status_changes[-1] > 0

        is_anomaly = (
            latency_anomaly
            or failure_anomaly
            or status_anomaly
        )

        reasons = []

        if latency_anomaly:
            reasons.append("response latency increased significantly")

        if failure_anomaly:
            reasons.append("recent failure rate is elevated")

        if status_anomaly:
            reasons.append("HTTP status behavior changed")

        return AnomalyResult(
            is_anomaly=is_anomaly,
            score=0.8 if is_anomaly else 0.1,
            label="ANOMALY" if is_anomaly else "NORMAL",
            reason=(
                "; ".join(reasons)
                if reasons
                else "Recent behavior is within the observed baseline."
            ),
        )

    X = np.array(
        [
            [
                response_times[i],
                failure_rates[i],
                status_changes[i],
            ]
            for i in range(n)
        ],
        dtype=float,
    )

    if np.ptp(X, axis=0).sum() == 0:
        return AnomalyResult(
            is_anomaly=False,
            score=0.0,
            label="NORMAL",
            reason="Recent telemetry is consistent with the learned behavioral baseline.",
        )

    model = IsolationForest(
        n_estimators=100,
        contamination="auto",
        random_state=42,
    )

    model.fit(X)

    predictions = model.predict(X)
    scores = model.decision_function(X)

    latest_prediction = int(predictions[-1])
    latest_score = float(scores[-1])

    is_anomaly = latest_prediction == -1

    # Convert Isolation Forest score into a user-facing 0-1 strength.
    anomaly_strength = float(
        np.clip(
            0.5 - latest_score,
            0.0,
            1.0,
        )
    )

    if is_anomaly:
        label = "ANOMALY"
        reason = "Recent telemetry differs from the learned behavioral baseline."
    else:
        label = "NORMAL"
        reason = "Recent telemetry is consistent with the learned behavioral baseline."

    return AnomalyResult(
        is_anomaly=is_anomaly,
        score=round(anomaly_strength, 4),
        label=label,
        reason=reason,
    )