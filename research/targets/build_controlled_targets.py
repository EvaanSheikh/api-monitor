from pathlib import Path

import pandas as pd


BASE_DIR = Path(__file__).resolve().parent.parent
INPUT_FILE = BASE_DIR / "datasets" / "controlled_features.csv"
OUTPUT_FILE = BASE_DIR / "datasets" / "controlled_targets.csv"


def future_failure(series: pd.Series, horizon: int):
    """
    Returns:
        1 -> at least one failure occurs in the next `horizon`
             valid observations
        0 -> no failure occurs in the next `horizon`
        NaN -> insufficient future observations
    """

    values = series.to_numpy()
    result = []

    for i in range(len(values)):
        future_values = values[i + 1 : i + 1 + horizon]

        if len(future_values) < horizon:
            result.append(float("nan"))
            continue

        result.append(
            int(future_values.sum() > 0)
        )

    return result


def future_latency_increase(
    latency: pd.Series,
    horizon: int,
    threshold: float = 0.20,
):
    """
    Returns:
        1 -> any future latency is >= threshold above the
             current latency
        0 -> otherwise
        NaN -> insufficient future observations
    """

    values = latency.to_numpy()
    result = []

    for i in range(len(values)):
        future_values = values[i + 1 : i + 1 + horizon]

        if len(future_values) < horizon:
            result.append(float("nan"))
            continue

        current = values[i]

        if pd.isna(current):
            result.append(float("nan"))
            continue

        increased = future_values >= current * (1.0 + threshold)

        result.append(
            int(increased.any())
        )

    return result


def main():
    if not INPUT_FILE.exists():
        raise FileNotFoundError(
            f"Input file not found: {INPUT_FILE}"
        )

    df = pd.read_csv(INPUT_FILE)

    # ---------------------------------------------------------
    # 1. Parse timestamps and guarantee chronological order
    # ---------------------------------------------------------
    df["scheduled_at"] = pd.to_datetime(
        df["scheduled_at"],
        utc=True,
    )

    df = (
        df.sort_values("scheduled_at")
        .reset_index(drop=True)
    )

    # ---------------------------------------------------------
    # 2. Future failure targets
    # ---------------------------------------------------------
    df["failure_next_1"] = future_failure(
        df["is_failure"],
        horizon=1,
    )

    df["failure_next_3"] = future_failure(
        df["is_failure"],
        horizon=3,
    )

    df["failure_next_5"] = future_failure(
        df["is_failure"],
        horizon=5,
    )

    # ---------------------------------------------------------
    # 3. Future latency-degradation targets
    # ---------------------------------------------------------
    df["latency_increase_20pct_next_1"] = (
        future_latency_increase(
            df["response_time_ms"],
            horizon=1,
            threshold=0.20,
        )
    )

    df["latency_increase_20pct_next_3"] = (
        future_latency_increase(
            df["response_time_ms"],
            horizon=3,
            threshold=0.20,
        )
    )

    # ---------------------------------------------------------
    # 4. Explicit horizon-validity flags
    #
    # These prevent terminal rows from accidentally becoming
    # negative examples.
    # ---------------------------------------------------------
    n = len(df)

    df["has_next_1"] = (
        pd.Series(range(n)) + 1 < n
    ).astype(int)

    df["has_next_3"] = (
        pd.Series(range(n)) + 3 < n
    ).astype(int)

    df["has_next_5"] = (
        pd.Series(range(n)) + 5 < n
    ).astype(int)

    # ---------------------------------------------------------
    # 5. Save
    # ---------------------------------------------------------
    df.to_csv(
        OUTPUT_FILE,
        index=False,
    )

    # ---------------------------------------------------------
    # 6. Print target summary
    # ---------------------------------------------------------
    print("=" * 70)
    print("CONTROLLED FUTURE-EVENT TARGET DATASET")
    print("=" * 70)

    print(f"Rows: {len(df)}")

    for target, validity in [
        ("failure_next_1", "has_next_1"),
        ("failure_next_3", "has_next_3"),
        ("failure_next_5", "has_next_5"),
        (
            "latency_increase_20pct_next_1",
            "has_next_1",
        ),
        (
            "latency_increase_20pct_next_3",
            "has_next_3",
        ),
    ]:
        valid = df[validity].eq(1)
        values = df.loc[valid, target]

        print(f"\n{target}")
        print(f"  Valid samples: {len(values)}")
        print(f"  Positive:      {int(values.sum())}")
        print(
            f"  Negative:      {int((values == 0).sum())}"
        )
        print(
            f"  Positive rate: {values.mean():.4f}"
        )

    print("\nTarget preview:")

    print(
        df[
            [
                "scheduled_at",
                "status",
                "response_time_ms",
                "failure_next_1",
                "failure_next_3",
                "failure_next_5",
                "latency_increase_20pct_next_1",
            ]
        ].to_string(index=False)
    )

    print("\nSaved:")
    print(OUTPUT_FILE)

    print("=" * 70)


if __name__ == "__main__":
    main()