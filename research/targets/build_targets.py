from __future__ import annotations

from pathlib import Path

import pandas as pd


PROJECT_ROOT = Path(__file__).resolve().parents[2]

INPUT_FILE = (
    PROJECT_ROOT
    / "research"
    / "datasets"
    / "research_features.csv"
)

OUTPUT_FILE = (
    PROJECT_ROOT
    / "research"
    / "datasets"
    / "research_targets.csv"
)


def load_data() -> pd.DataFrame:
    df = pd.read_csv(INPUT_FILE)

    df["scheduled_at"] = pd.to_datetime(
        df["scheduled_at"],
        utc=True,
    )

    df = (
        df.sort_values(
            ["monitor_id", "scheduled_at"]
        )
        .reset_index(drop=True)
    )

    return df


def build_targets(df: pd.DataFrame) -> pd.DataFrame:
    result = df[
        [
            "execution_id",
            "monitor_id",
            "workspace_id",
            "scheduled_at",
        ]
    ].copy()

    grouped = df.groupby("monitor_id")

    # =========================================================
    # TARGET 1
    # Does the NEXT execution fail?
    # =========================================================

    result["failure_next_1"] = (
        grouped["is_failure"].shift(-1)
    )

    # =========================================================
    # TARGET 2
    # Does ANY of the next 3 executions fail?
    # =========================================================

    future_3 = pd.concat(
        [
            grouped["is_failure"].shift(-1),
            grouped["is_failure"].shift(-2),
            grouped["is_failure"].shift(-3),
        ],
        axis=1,
    )

    result["failure_next_3"] = (
        future_3.max(axis=1, skipna=True)
    )

    # If there is no future execution at all,
    # there is no valid target.
    result.loc[
        future_3.notna().sum(axis=1).eq(0),
        "failure_next_3",
    ] = pd.NA

    # =========================================================
    # TARGET 3
    # Does ANY of the next 5 executions fail?
    # =========================================================

    future_5 = pd.concat(
        [
            grouped["is_failure"].shift(-1),
            grouped["is_failure"].shift(-2),
            grouped["is_failure"].shift(-3),
            grouped["is_failure"].shift(-4),
            grouped["is_failure"].shift(-5),
        ],
        axis=1,
    )

    result["failure_next_5"] = (
        future_5.max(axis=1, skipna=True)
    )

    # If there is no future execution at all,
    # there is no valid target.
    result.loc[
        future_5.notna().sum(axis=1).eq(0),
        "failure_next_5",
    ] = pd.NA

    # =========================================================
    # TARGET 4
    # Does latency increase by at least 20% on the
    # NEXT execution?
    # =========================================================

    current_latency = df["response_time_ms"]

    future_latency = (
        grouped["response_time_ms"].shift(-1)
    )

    result["latency_increase_20pct_next_1"] = (
        (
            future_latency
            >= current_latency * 1.20
        )
        & future_latency.notna()
        & current_latency.notna()
    ).astype(int)

    # The final execution of each monitor has no next
    # execution, so this target is invalid there.
    result.loc[
        future_latency.isna(),
        "latency_increase_20pct_next_1",
    ] = pd.NA

    # =========================================================
    # FUTURE-HORIZON AVAILABILITY
    # =========================================================

    result["has_next_1"] = (
        grouped["execution_id"]
        .shift(-1)
        .notna()
        .astype(int)
    )

    result["has_next_3"] = (
        grouped["execution_id"]
        .shift(-3)
        .notna()
        .astype(int)
    )

    result["has_next_5"] = (
        grouped["execution_id"]
        .shift(-5)
        .notna()
        .astype(int)
    )

    return result


def audit_targets(df: pd.DataFrame) -> None:
    print()
    print("=" * 60)
    print("TARGET AUDIT")
    print("=" * 60)

    print(f"Rows: {len(df)}")

    targets = [
        "failure_next_1",
        "failure_next_3",
        "failure_next_5",
        "latency_increase_20pct_next_1",
    ]

    for column in targets:
        print()
        print(column)
        print("-" * len(column))

        print(
            df[column]
            .value_counts(dropna=False)
            .sort_index()
        )

        valid = df[column].dropna()

        if len(valid) > 0:
            print(
                "Positive rate:",
                round(
                    valid.mean() * 100,
                    2,
                ),
                "%",
            )

    print()
    print("Rows with valid future horizons:")
    print(
        df[
            [
                "has_next_1",
                "has_next_3",
                "has_next_5",
            ]
        ].sum()
    )

    print()
    print("Targets by monitor:")
    print(
        df.groupby("monitor_id")[
            [
                "failure_next_1",
                "failure_next_3",
                "failure_next_5",
            ]
        ].mean()
    )


def main() -> None:
    print(f"Loading: {INPUT_FILE}")

    df = load_data()

    print(f"Loaded {len(df)} feature rows.")

    targets = build_targets(df)

    targets.to_csv(
        OUTPUT_FILE,
        index=False,
    )

    print()
    print("Created target dataset:")
    print(OUTPUT_FILE)

    print(f"Rows: {len(targets)}")
    print(f"Columns: {len(targets.columns)}")

    audit_targets(targets)


if __name__ == "__main__":
    main()