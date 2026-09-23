from __future__ import annotations

from pathlib import Path

import pandas as pd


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

OUTPUT_DIR = (
    PROJECT_ROOT
    / "research"
    / "datasets"
    / "splits"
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

    target_columns = [
        "execution_id",
        "failure_next_1",
        "failure_next_3",
        "failure_next_5",
        "has_next_1",
        "has_next_3",
        "has_next_5",
    ]

    df = features.merge(
        targets[target_columns],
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


def split_monitor_data(
    monitor_df: pd.DataFrame,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:

    monitor_df = (
        monitor_df
        .sort_values("scheduled_at")
        .reset_index(drop=True)
    )

    n = len(monitor_df)

    train_end = int(n * 0.60)
    validation_end = int(n * 0.80)

    train = monitor_df.iloc[:train_end].copy()

    validation = monitor_df.iloc[
        train_end:validation_end
    ].copy()

    test = monitor_df.iloc[
        validation_end:
    ].copy()

    return train, validation, test


def print_partition(
    name: str,
    df: pd.DataFrame,
) -> None:

    print()
    print(name)
    print("-" * 70)

    if df.empty:
        print("EMPTY")
        return

    print("Rows:", len(df))

    print(
        "Start:",
        df["scheduled_at"].min(),
    )

    print(
        "End:",
        df["scheduled_at"].max(),
    )

    print(
        "Failures:",
        int(df["is_failure"].sum()),
    )

    print(
        "Successes:",
        int(df["is_success"].sum()),
    )

    valid_targets = df["failure_next_1"].dropna()

    if len(valid_targets) > 0:
        print(
            "Valid future-failure targets:",
            len(valid_targets),
        )

        print(
            "Future failure rate:",
            round(
                valid_targets.mean() * 100,
                2,
            ),
            "%",
        )
    else:
        print(
            "Valid future-failure targets: 0"
        )


def main() -> None:

    print("=" * 70)
    print("CHRONOLOGICAL TRAIN / VALIDATION / TEST AUDIT")
    print("=" * 70)

    df = load_data()

    print()
    print("Total rows:", len(df))

    print(
        "Monitors:",
        df["monitor_id"].nunique(),
    )

    OUTPUT_DIR.mkdir(
        parents=True,
        exist_ok=True,
    )

    all_train = []
    all_validation = []
    all_test = []

    for monitor_id, monitor_df in df.groupby(
        "monitor_id",
        sort=False,
    ):

        print()
        print("=" * 70)
        print("MONITOR")
        print(monitor_id)
        print("=" * 70)

        train, validation, test = split_monitor_data(
            monitor_df
        )

        print_partition(
            "TRAIN",
            train,
        )

        print_partition(
            "VALIDATION",
            validation,
        )

        print_partition(
            "TEST",
            test,
        )

        # -----------------------------------------------------
        # Temporal leakage check
        # -----------------------------------------------------

        if not train.empty and not validation.empty:

            if (
                train["scheduled_at"].max()
                >= validation["scheduled_at"].min()
            ):
                raise RuntimeError(
                    "TEMPORAL LEAKAGE: "
                    "training data overlaps validation data."
                )

        if not validation.empty and not test.empty:

            if (
                validation["scheduled_at"].max()
                >= test["scheduled_at"].min()
            ):
                raise RuntimeError(
                    "TEMPORAL LEAKAGE: "
                    "validation data overlaps test data."
                )

        all_train.append(train)
        all_validation.append(validation)
        all_test.append(test)

    # ---------------------------------------------------------
    # Combine monitor-specific partitions
    # ---------------------------------------------------------

    train_df = pd.concat(
        all_train,
        ignore_index=True,
    )

    validation_df = pd.concat(
        all_validation,
        ignore_index=True,
    )

    test_df = pd.concat(
        all_test,
        ignore_index=True,
    )

    # ---------------------------------------------------------
    # Save
    # ---------------------------------------------------------

    train_file = OUTPUT_DIR / "train.csv"
    validation_file = OUTPUT_DIR / "validation.csv"
    test_file = OUTPUT_DIR / "test.csv"

    train_df.to_csv(
        train_file,
        index=False,
    )

    validation_df.to_csv(
        validation_file,
        index=False,
    )

    test_df.to_csv(
        test_file,
        index=False,
    )

    # ---------------------------------------------------------
    # Final summary
    # ---------------------------------------------------------

    print()
    print("=" * 70)
    print("FINAL SPLIT SUMMARY")
    print("=" * 70)

    print()
    print(
        f"TRAIN      : {len(train_df)} rows"
    )

    print(
        f"VALIDATION : {len(validation_df)} rows"
    )

    print(
        f"TEST       : {len(test_df)} rows"
    )

    print()

    for name, split in [
        ("TRAIN", train_df),
        ("VALIDATION", validation_df),
        ("TEST", test_df),
    ]:

        print(
            f"{name} monitor count:",
            split["monitor_id"].nunique(),
        )

        print(
            f"{name} failure count:",
            int(split["is_failure"].sum()),
        )

    print()
    print("Saved:")

    print(train_file)
    print(validation_file)
    print(test_file)


if __name__ == "__main__":
    main()