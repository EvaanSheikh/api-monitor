from pathlib import Path

import numpy as np
import pandas as pd

from sklearn.ensemble import RandomForestClassifier
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    accuracy_score,
    confusion_matrix,
    f1_score,
    precision_score,
    recall_score,
    roc_auc_score,
)
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler


BASE_DIR = Path(__file__).resolve().parents[2]

DATA_DIR = BASE_DIR / "research" / "datasets"
SPLIT_DIR = DATA_DIR / "controlled_splits"
OUTPUT_DIR = BASE_DIR / "research" / "results"

OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

TARGET = "failure_next_1"


# Only features that are available before the NEXT execution.
#
# Deliberately excluded:
# - current status
# - current failure code
# - current failure flag
# - current HTTP status
# - current response time
# - current response size
#
# This prevents the predictor from simply seeing the current outcome.
FEATURES = [
    "execution_gap_seconds",
    "execution_duration_seconds",
    "previous_latency_ms",
    "latency_delta_ms",
    "latency_ratio",
    "previous_status_code",
    "status_code_changed",
    "previous_response_size_bytes",
    "response_size_delta",
    "latency_mean_3",
    "latency_std_3",
    "latency_mean_5",
    "latency_std_5",
    "rolling_failure_rate_3",
    "rolling_failure_rate_5",
    "rolling_success_rate_5",
    "previous_consecutive_failures",
]


def load_split(name: str) -> pd.DataFrame:
    path = SPLIT_DIR / f"{name}.csv"

    if not path.exists():
        raise FileNotFoundError(
            f"Missing split file: {path}"
        )

    df = pd.read_csv(path)

    required = FEATURES + [TARGET]

    missing = [
        column
        for column in required
        if column not in df.columns
    ]

    if missing:
        raise ValueError(
            f"{name}.csv is missing columns: {missing}\n\n"
            f"Available columns:\n"
            f"{list(df.columns)}"
        )

    df = df.dropna(subset=[TARGET]).copy()

    return df


def build_logistic_regression():
    return Pipeline(
        steps=[
            (
                "imputer",
                SimpleImputer(strategy="median"),
            ),
            (
                "scaler",
                StandardScaler(),
            ),
            (
                "model",
                LogisticRegression(
                    max_iter=2000,
                    class_weight="balanced",
                    random_state=42,
                ),
            ),
        ]
    )


def build_random_forest():
    return Pipeline(
        steps=[
            (
                "imputer",
                SimpleImputer(strategy="median"),
            ),
            (
                "model",
                RandomForestClassifier(
                    n_estimators=200,
                    max_depth=4,
                    min_samples_leaf=2,
                    class_weight="balanced",
                    random_state=42,
                ),
            ),
        ]
    )


def evaluate(model, X, y):

    predictions = model.predict(X)

    probabilities = None

    if hasattr(model, "predict_proba"):
        probabilities = model.predict_proba(X)[:, 1]

    result = {
        "samples": len(y),
        "accuracy": accuracy_score(
            y,
            predictions,
        ),
        "precision": precision_score(
            y,
            predictions,
            zero_division=0,
        ),
        "recall": recall_score(
            y,
            predictions,
            zero_division=0,
        ),
        "f1": f1_score(
            y,
            predictions,
            zero_division=0,
        ),
    }

    tn, fp, fn, tp = confusion_matrix(
        y,
        predictions,
        labels=[0, 1],
    ).ravel()

    result["true_negative"] = int(tn)
    result["false_positive"] = int(fp)
    result["false_negative"] = int(fn)
    result["true_positive"] = int(tp)

    if (
        probabilities is not None
        and len(np.unique(y)) == 2
    ):
        result["roc_auc"] = roc_auc_score(
            y,
            probabilities,
        )
    else:
        result["roc_auc"] = np.nan

    return result


def main():

    print("=" * 70)
    print("CONTROLLED ML MODEL EVALUATION")
    print("=" * 70)

    train = load_split("train")
    validation = load_split("validation")
    test = load_split("test")

    X_train = train[FEATURES]
    y_train = train[TARGET].astype(int)

    X_validation = validation[FEATURES]
    y_validation = validation[TARGET].astype(int)

    X_test = test[FEATURES]
    y_test = test[TARGET].astype(int)

    print("\nDATASET")
    print("-" * 70)

    print(f"Train:      {len(train)}")
    print(f"Validation: {len(validation)}")
    print(f"Test:       {len(test)}")

    print("\nTarget distribution")
    print(
        f"Train positives: "
        f"{y_train.sum()} / {len(y_train)}"
    )
    print(
        f"Validation positives: "
        f"{y_validation.sum()} / {len(y_validation)}"
    )
    print(
        f"Test positives: "
        f"{y_test.sum()} / {len(y_test)}"
    )

    models = {
        "LogisticRegression": build_logistic_regression(),
        "RandomForest": build_random_forest(),
    }

    results = []

    for name, model in models.items():

        print("\n" + "-" * 70)
        print(f"MODEL: {name}")
        print("-" * 70)

        model.fit(
            X_train,
            y_train,
        )

        validation_result = evaluate(
            model,
            X_validation,
            y_validation,
        )

        test_result = evaluate(
            model,
            X_test,
            y_test,
        )

        validation_result["model"] = name
        validation_result["split"] = "validation"

        test_result["model"] = name
        test_result["split"] = "test"

        results.append(validation_result)
        results.append(test_result)

        print("\nValidation")

        for key, value in validation_result.items():

            if key not in {
                "model",
                "split",
            }:
                print(
                    f"{key}: {value}"
                )

        print("\nTest")

        for key, value in test_result.items():

            if key not in {
                "model",
                "split",
            }:
                print(
                    f"{key}: {value}"
                )

    results_df = pd.DataFrame(results)

    output_path = (
        OUTPUT_DIR /
        "controlled_ml_results.csv"
    )

    results_df.to_csv(
        output_path,
        index=False,
    )

    print("\n" + "=" * 70)
    print("FINAL RESULTS")
    print("=" * 70)

    columns = [
        "model",
        "split",
        "samples",
        "accuracy",
        "precision",
        "recall",
        "f1",
        "roc_auc",
        "false_positive",
        "false_negative",
    ]

    print(
        results_df[columns].to_string(
            index=False
        )
    )

    print("\nSaved:")
    print(output_path)


if __name__ == "__main__":
    main()