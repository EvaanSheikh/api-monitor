from __future__ import annotations

from pathlib import Path

import pandas as pd
from sklearn.metrics import (
    accuracy_score,
    confusion_matrix,
    f1_score,
    precision_score,
    recall_score,
)


PROJECT_ROOT = Path(__file__).resolve().parents[2]

FEATURE_FILE = (
    PROJECT_ROOT
    / "research"
    / "datasets"
    / "research_features.csv"
)

TARGET_FILE = (
    PROJECT_ROOT
    / "research"
    / "datasets"
    / "research_targets.csv"
)

OUTPUT_FILE = (
    PROJECT_ROOT
    / "research"
    / "evaluation"
    / "baseline_results.csv"
)


def load_data() -> pd.DataFrame:
    features = pd.read_csv(FEATURE_FILE)

    targets = pd.read_csv(TARGET_FILE)

    features["scheduled_at"] = pd.to_datetime(
        features["scheduled_at"],
        utc=True,
    )

    targets["scheduled_at"] = pd.to_datetime(
        targets["scheduled_at"],
        utc=True,
    )

    df = features.merge(
        targets[
            [
                "execution_id",
                "failure_next_1",
                "failure_next_3",
                "failure_next_5",
                "has_next_1",
                "has_next_3",
                "has_next_5",
            ]
        ],
        on="execution_id",
        how="inner",
    )

    df = (
        df.sort_values(
            ["monitor_id", "scheduled_at"]
        )
        .reset_index(drop=True)
    )

    return df


def evaluate_predictions(
    y_true: pd.Series,
    y_pred: pd.Series,
) -> dict:

    return {
        "accuracy": accuracy_score(
            y_true,
            y_pred,
        ),
        "precision": precision_score(
            y_true,
            y_pred,
            zero_division=0,
        ),
        "recall": recall_score(
            y_true,
            y_pred,
            zero_division=0,
        ),
        "f1": f1_score(
            y_true,
            y_pred,
            zero_division=0,
        ),
    }


def persistence_baseline(
    df: pd.DataFrame,
) -> pd.Series:
    """
    Predict that the next execution will fail
    if the current execution failed.
    """

    return df["is_failure"].astype(int)


def consecutive_failure_baseline(
    df: pd.DataFrame,
    threshold: int,
) -> pd.Series:
    """
    Predict the next execution will fail when
    there are at least `threshold` previous
    consecutive failures.
    """

    return (
        df["previous_consecutive_failures"]
        >= threshold
    ).astype(int)


def rolling_failure_baseline(
    df: pd.DataFrame,
    threshold: float,
) -> pd.Series:
    """
    Predict the next execution will fail when
    the historical 5-execution failure rate is
    at least the specified threshold.
    """

    return (
        df["rolling_failure_rate_5"]
        >= threshold
    ).astype(int)


def run_baseline(
    name: str,
    df: pd.DataFrame,
    predictions: pd.Series,
) -> dict:

    # ---------------------------------------------------------
    # IMPORTANT:
    # Only evaluate rows where an actual NEXT execution exists.
    # ---------------------------------------------------------

    valid = (
        df["has_next_1"].eq(1)
        & df["failure_next_1"].notna()
        & predictions.notna()
    )

    y_true = (
        df.loc[valid, "failure_next_1"]
        .astype(int)
    )

    y_pred = (
        predictions.loc[valid]
        .astype(int)
    )

    metrics = evaluate_predictions(
        y_true,
        y_pred,
    )

    tn, fp, fn, tp = confusion_matrix(
        y_true,
        y_pred,
        labels=[0, 1],
    ).ravel()

    metrics.update(
        {
            "model": name,
            "samples": len(y_true),
            "true_negative": tn,
            "false_positive": fp,
            "false_negative": fn,
            "true_positive": tp,
        }
    )

    return metrics


def main() -> None:

    print("=" * 70)
    print("BASELINE FAILURE-PREDICTION EVALUATION")
    print("=" * 70)

    df = load_data()

    print()
    print(f"Loaded rows: {len(df)}")

    print(
        "Valid next-execution targets:",
        df["has_next_1"].sum(),
    )

    results = []

    # =========================================================
    # BASELINE 1
    # Persistence
    # =========================================================

    predictions = persistence_baseline(df)

    results.append(
        run_baseline(
            "Persistence",
            df,
            predictions,
        )
    )

    # =========================================================
    # BASELINE 2
    # Consecutive failures
    # =========================================================

    for threshold in [1, 2, 3]:

        predictions = consecutive_failure_baseline(
            df,
            threshold,
        )

        results.append(
            run_baseline(
                f"ConsecutiveFailures >= {threshold}",
                df,
                predictions,
            )
        )

    # =========================================================
    # BASELINE 3
    # Rolling failure rate
    # =========================================================

    for threshold in [
        0.2,
        0.4,
        0.6,
        0.8,
    ]:

        predictions = rolling_failure_baseline(
            df,
            threshold,
        )

        results.append(
            run_baseline(
                f"RollingFailureRate >= {threshold}",
                df,
                predictions,
            )
        )

    # =========================================================
    # RESULTS
    # =========================================================

    results_df = pd.DataFrame(results)

    print()
    print("RESULTS")
    print("=" * 70)

    print(
        results_df[
            [
                "model",
                "samples",
                "accuracy",
                "precision",
                "recall",
                "f1",
                "false_positive",
                "false_negative",
                "true_positive",
                "true_negative",
            ]
        ].to_string(index=False)
    )

    results_df.to_csv(
        OUTPUT_FILE,
        index=False,
    )

    print()
    print(
        f"Saved results to: {OUTPUT_FILE}"
    )


if __name__ == "__main__":
    main()