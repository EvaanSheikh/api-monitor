from pathlib import Path

import pandas as pd
from sklearn.metrics import (
    accuracy_score,
    precision_score,
    recall_score,
    f1_score,
    confusion_matrix,
)


BASE_DIR = Path(__file__).resolve().parent.parent
INPUT_FILE = BASE_DIR / "datasets" / "controlled_targets.csv"
OUTPUT_FILE = BASE_DIR / "datasets" / "controlled_baseline_results.csv"


def evaluate_predictions(y_true, y_pred):
    tn, fp, fn, tp = confusion_matrix(
        y_true,
        y_pred,
        labels=[0, 1],
    ).ravel()

    return {
        "samples": len(y_true),
        "accuracy": accuracy_score(y_true, y_pred),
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
        "false_positive": fp,
        "false_negative": fn,
        "true_positive": tp,
        "true_negative": tn,
    }


def main():
    if not INPUT_FILE.exists():
        raise FileNotFoundError(
            f"Input file not found: {INPUT_FILE}"
        )

    df = pd.read_csv(INPUT_FILE)

    # ---------------------------------------------------------
    # We evaluate failure_next_1 only.
    #
    # Rows without a next observation are excluded.
    # ---------------------------------------------------------
    df = df[
        df["has_next_1"].eq(1)
    ].copy()

    y_true = df["failure_next_1"].astype(int)

    results = []

    # ---------------------------------------------------------
    # Baseline 1: Persistence
    #
    # Predict that the next execution has the same failure
    # state as the current execution.
    # ---------------------------------------------------------
    y_pred = df["is_failure"].astype(int)

    result = evaluate_predictions(
        y_true,
        y_pred,
    )

    result["model"] = "Persistence"

    results.append(result)

    # ---------------------------------------------------------
    # Baseline 2-4:
    # Consecutive failure rules
    # ---------------------------------------------------------
    for threshold in [1, 2, 3]:
        y_pred = (
            df["previous_consecutive_failures"]
            >= threshold
        ).astype(int)

        result = evaluate_predictions(
            y_true,
            y_pred,
        )

        result["model"] = (
            f"ConsecutiveFailures >= {threshold}"
        )

        results.append(result)

    # ---------------------------------------------------------
    # Baseline 5-7:
    # Rolling failure-rate rules
    # ---------------------------------------------------------
    for threshold in [0.20, 0.40, 0.60]:
        y_pred = (
            df["rolling_failure_rate_5"]
            >= threshold
        ).astype(int)

        # Missing rolling rate occurs only at the very
        # beginning of the sequence. Treat it as no warning.
        y_pred = y_pred.fillna(0).astype(int)

        result = evaluate_predictions(
            y_true,
            y_pred,
        )

        result["model"] = (
            f"RollingFailureRate >= {threshold}"
        )

        results.append(result)

    # ---------------------------------------------------------
    # Arrange columns
    # ---------------------------------------------------------
    results_df = pd.DataFrame(results)

    results_df = results_df[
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
    ]

    results_df.to_csv(
        OUTPUT_FILE,
        index=False,
    )

    # ---------------------------------------------------------
    # Display
    # ---------------------------------------------------------
    print("=" * 80)
    print("CONTROLLED DATASET BASELINE EVALUATION")
    print("=" * 80)

    print(
        results_df.to_string(
            index=False,
            float_format=lambda x: f"{x:.4f}",
        )
    )

    print("\nSaved:")
    print(OUTPUT_FILE)

    print("=" * 80)


if __name__ == "__main__":
    main()