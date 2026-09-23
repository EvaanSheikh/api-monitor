from __future__ import annotations

from dataclasses import dataclass

import math

from research.features.execution_features import FeatureVector


@dataclass
class BaselineResult:
    is_anomaly: bool
    score: float
    reason: str


class LatencyStatisticalBaseline:
    """
    Simple interpretable anomaly detector.

    An observation is anomalous when its latency is sufficiently
    far from the historical mean.

    This is a research baseline, not production incident logic.
    """

    def __init__(self, z_threshold: float = 3.0):
        if z_threshold <= 0:
            raise ValueError("z_threshold must be positive.")

        self.z_threshold = z_threshold

    def predict(
        self,
        features: FeatureVector,
    ) -> BaselineResult:

        if features.latency_std_ms <= 0:
            return BaselineResult(
                is_anomaly=False,
                score=0.0,
                reason="insufficient_latency_variance",
            )

        z_score = (
            features.latency_ms
            - features.latency_mean_ms
        ) / features.latency_std_ms

        score = abs(z_score)

        if not math.isfinite(score):
            return BaselineResult(
                is_anomaly=False,
                score=0.0,
                reason="invalid_score",
            )

        if score >= self.z_threshold:
            return BaselineResult(
                is_anomaly=True,
                score=score,
                reason="latency_z_score",
            )

        return BaselineResult(
            is_anomaly=False,
            score=score,
            reason="within_baseline",
        )