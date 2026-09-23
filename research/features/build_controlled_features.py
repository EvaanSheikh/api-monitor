from pathlib import Path

import pandas as pd


BASE_DIR = Path(__file__).resolve().parent.parent
INPUT_FILE = BASE_DIR / "datasets" / "controlled_executions.csv"
OUTPUT_FILE = BASE_DIR / "datasets" / "controlled_features.csv"


def main():
    if not INPUT_FILE.exists():
        raise FileNotFoundError(f"Input file not found: {INPUT_FILE}")

    df = pd.read_csv(INPUT_FILE)

    # ---------------------------------------------------------
    # 1. Parse and sort timestamps
    # ---------------------------------------------------------
    df["scheduled_at"] = pd.to_datetime(
        df["scheduled_at"],
        utc=True,
    )

    df["completed_at"] = pd.to_datetime(
        df["completed_at"],
        utc=True,
    )

    df = df.sort_values("scheduled_at").reset_index(drop=True)

    # ---------------------------------------------------------
    # 2. Basic temporal features
    # ---------------------------------------------------------
    df["execution_gap_seconds"] = (
        df["scheduled_at"]
        .diff()
        .dt.total_seconds()
    )

    df["execution_duration_seconds"] = (
        df["completed_at"] - df["scheduled_at"]
    ).dt.total_seconds()

    # ---------------------------------------------------------
    # 3. Previous-observation features
    #
    # IMPORTANT:
    # These use only information available BEFORE the
    # current observation.
    # ---------------------------------------------------------
    df["previous_latency_ms"] = (
        df["response_time_ms"].shift(1)
    )

    df["latency_delta_ms"] = (
        df["response_time_ms"]
        - df["previous_latency_ms"]
    )

    df["latency_ratio"] = (
        df["response_time_ms"]
        / df["previous_latency_ms"]
    )

    df["previous_status_code"] = (
        df["status_code"].shift(1)
    )

    df["status_code_changed"] = (
        df["status_code"]
        != df["previous_status_code"]
    ).astype(int)

    df["previous_response_size_bytes"] = (
        df["response_size_bytes"].shift(1)
    )

    df["response_size_delta"] = (
        df["response_size_bytes"]
        - df["previous_response_size_bytes"]
    )

    # ---------------------------------------------------------
    # 4. Rolling latency statistics
    #
    # shift(1) is critical:
    # the current observation must NOT be included in its
    # own prediction features.
    # ---------------------------------------------------------
    previous_latency = df["response_time_ms"].shift(1)

    df["latency_mean_3"] = (
        previous_latency
        .rolling(window=3, min_periods=1)
        .mean()
    )

    df["latency_std_3"] = (
        previous_latency
        .rolling(window=3, min_periods=2)
        .std()
    )

    df["latency_mean_5"] = (
        previous_latency
        .rolling(window=5, min_periods=1)
        .mean()
    )

    df["latency_std_5"] = (
        previous_latency
        .rolling(window=5, min_periods=2)
        .std()
    )

    # ---------------------------------------------------------
    # 5. Previous failure behavior
    # ---------------------------------------------------------
    previous_failure = df["is_failure"].shift(1)

    df["rolling_failure_rate_3"] = (
        previous_failure
        .rolling(window=3, min_periods=1)
        .mean()
    )

    df["rolling_failure_rate_5"] = (
        previous_failure
        .rolling(window=5, min_periods=1)
        .mean()
    )

    df["rolling_success_rate_5"] = (
        1.0 - df["rolling_failure_rate_5"]
    )

    # ---------------------------------------------------------
    # 6. Consecutive failures BEFORE current observation
    # ---------------------------------------------------------
    consecutive_failures = []
    count = 0

    for value in df["is_failure"].tolist():
        consecutive_failures.append(count)

        if value == 1:
            count += 1
        else:
            count = 0

    df["previous_consecutive_failures"] = consecutive_failures

    # ---------------------------------------------------------
    # 7. Time since previous failure
    # ---------------------------------------------------------
    failure_times = []
    last_failure_time = None

    for timestamp, is_failure in zip(
        df["scheduled_at"],
        df["is_failure"],
    ):
        if last_failure_time is None:
            failure_times.append(None)
        else:
            failure_times.append(
                (timestamp - last_failure_time).total_seconds()
            )

        if is_failure == 1:
            last_failure_time = timestamp

    df["time_since_last_failure_seconds"] = failure_times

    # ---------------------------------------------------------
    # 8. Current-observation labels
    # ---------------------------------------------------------
    df["is_latency_elevated"] = (
        df["response_time_ms"]
        > df["latency_mean_5"] * 1.5
    ).astype(int)

    # ---------------------------------------------------------
    # 9. Save
    # ---------------------------------------------------------
    df.to_csv(
        OUTPUT_FILE,
        index=False,
    )

    # ---------------------------------------------------------
    # 10. Summary
    # ---------------------------------------------------------
    print("=" * 70)
    print("CONTROLLED FEATURE DATASET")
    print("=" * 70)

    print(f"Input rows:  {len(df)}")
    print(f"Output rows: {len(df)}")
    print(f"Features:    {len(df.columns)}")

    print("\nColumns:")
    for column in df.columns:
        print(f" - {column}")

    print("\nFeature preview:")
    print(
        df[
            [
                "scheduled_at",
                "status",
                "response_time_ms",
                "previous_latency_ms",
                "latency_delta_ms",
                "latency_mean_5",
                "latency_std_5",
                "rolling_failure_rate_5",
                "previous_consecutive_failures",
            ]
        ].to_string(index=False)
    )

    print("\nSaved:")
    print(OUTPUT_FILE)

    print("=" * 70)


if __name__ == "__main__":
    main()