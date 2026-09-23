from __future__ import annotations

from pathlib import Path

import pandas as pd


PROJECT_ROOT = Path(__file__).resolve().parents[2]

INPUT_FILE = (
    PROJECT_ROOT
    / "research"
    / "datasets"
    / "executions.csv"
)

OUTPUT_FILE = (
    PROJECT_ROOT
    / "research"
    / "datasets"
    / "research_features.csv"
)


ROLLING_WINDOW = 5


def load_data() -> pd.DataFrame:
    df = pd.read_csv(INPUT_FILE)

    df["scheduled_at"] = pd.to_datetime(
        df["scheduled_at"],
        utc=True,
    )

    df["completed_at"] = pd.to_datetime(
        df["completed_at"],
        utc=True,
    )

    df = df.sort_values(
        ["monitor_id", "scheduled_at"]
    ).reset_index(drop=True)

    return df


def build_features(df: pd.DataFrame) -> pd.DataFrame:

    # ---------------------------------------------------------
    # Ground-truth health label
    # ---------------------------------------------------------

    df["is_failure"] = (
        df["status"] == "FAILED"
    ).astype(int)

    df["is_success"] = (
        df["status"] == "SUCCEEDED"
    ).astype(int)

    # ---------------------------------------------------------
    # Scheduled interval
    # ---------------------------------------------------------

    df["interval_seconds"] = (
        df.groupby("monitor_id")["scheduled_at"]
        .diff()
        .dt.total_seconds()
    )

    # ---------------------------------------------------------
    # Latency change
    # ---------------------------------------------------------

    df["previous_latency_ms"] = (
        df.groupby("monitor_id")["response_time_ms"]
        .shift(1)
    )

    df["latency_delta_ms"] = (
        df["response_time_ms"]
        - df["previous_latency_ms"]
    )

    df["latency_ratio"] = (
        df["response_time_ms"]
        / df["previous_latency_ms"].replace(0, pd.NA)
    )

    # ---------------------------------------------------------
    # Rolling latency statistics
    # ---------------------------------------------------------

    grouped_latency = (
        df.groupby("monitor_id")["response_time_ms"]
    )

    df["latency_mean_5"] = (
        grouped_latency
        .transform(
            lambda s: s.shift(1)
            .rolling(ROLLING_WINDOW, min_periods=2)
            .mean()
        )
    )

    df["latency_std_5"] = (
        grouped_latency
        .transform(
            lambda s: s.shift(1)
            .rolling(ROLLING_WINDOW, min_periods=2)
            .std()
        )
    )

    # ---------------------------------------------------------
    # Rolling failure rate
    # IMPORTANT:
    # shift(1) prevents the current observation from
    # influencing its own prediction features.
    # ---------------------------------------------------------

    grouped_failure = (
        df.groupby("monitor_id")["is_failure"]
    )

    df["rolling_failure_rate_5"] = (
        grouped_failure
        .transform(
            lambda s: s.shift(1)
            .rolling(ROLLING_WINDOW, min_periods=1)
            .mean()
        )
    )

    df["rolling_success_rate_5"] = (
        1 - df["rolling_failure_rate_5"]
    )

    # ---------------------------------------------------------
    # Consecutive previous failures
    # ---------------------------------------------------------

    def previous_failure_streak(series: pd.Series) -> pd.Series:
        values = series.astype(int).tolist()
        result = []
        streak = 0

        for value in values:
            result.append(streak)

            if value == 1:
                streak += 1
            else:
                streak = 0

        return pd.Series(
            result,
            index=series.index,
        )

    df["previous_consecutive_failures"] = (
        df.groupby("monitor_id")["is_failure"]
        .transform(previous_failure_streak)
    )

    # ---------------------------------------------------------
    # HTTP status behavior
    # ---------------------------------------------------------

    df["previous_status_code"] = (
        df.groupby("monitor_id")["status_code"]
        .shift(1)
    )

    df["status_code_changed"] = (
        df["status_code"]
        .ne(df["previous_status_code"])
        .astype(int)
    )

    # If both are missing, they are not considered a change.
    both_missing = (
        df["status_code"].isna()
        & df["previous_status_code"].isna()
    )

    df.loc[
        both_missing,
        "status_code_changed"
    ] = 0

    # ---------------------------------------------------------
    # Response-size behavior
    # ---------------------------------------------------------

    df["previous_response_size_bytes"] = (
        df.groupby("monitor_id")["response_size_bytes"]
        .shift(1)
    )

    df["response_size_delta"] = (
        df["response_size_bytes"]
        - df["previous_response_size_bytes"]
    )

    # ---------------------------------------------------------
    # Failure recency
    # ---------------------------------------------------------

    failure_timestamp = df["scheduled_at"].where(
        df["is_failure"] == 1
    )

    previous_failure_timestamp = (
        failure_timestamp
        .groupby(df["monitor_id"])
        .ffill()
        .groupby(df["monitor_id"])
        .shift(1)
    )

    df["time_since_last_failure_seconds"] = (
        (
            df["scheduled_at"]
            - previous_failure_timestamp
        )
        .dt.total_seconds()
    )

    # ---------------------------------------------------------
    # Execution duration
    # ---------------------------------------------------------

    df["execution_duration_seconds"] = (
        (
            df["completed_at"]
            - df["scheduled_at"]
        )
        .dt.total_seconds()
    )

    # ---------------------------------------------------------
    # Research-friendly column ordering
    # ---------------------------------------------------------

    columns = [
        "execution_id",
        "monitor_id",
        "workspace_id",
        "scheduled_at",
        "completed_at",

        "status",
        "is_failure",
        "is_success",

        "status_code",
        "failure_code",

        "response_time_ms",
        "response_size_bytes",

        "interval_seconds",

        "previous_latency_ms",
        "latency_delta_ms",
        "latency_ratio",

        "latency_mean_5",
        "latency_std_5",

        "rolling_failure_rate_5",
        "rolling_success_rate_5",

        "previous_consecutive_failures",

        "previous_status_code",
        "status_code_changed",

        "previous_response_size_bytes",
        "response_size_delta",

        "time_since_last_failure_seconds",

        "execution_duration_seconds",
    ]

    return df[columns]


def main() -> None:

    print(f"Loading: {INPUT_FILE}")

    df = load_data()

    print(f"Loaded {len(df)} executions.")

    features = build_features(df)

    features.to_csv(
        OUTPUT_FILE,
        index=False,
    )

    print(
        f"Created research feature dataset:"
    )
    print(OUTPUT_FILE)

    print(
        f"Rows: {len(features)}"
    )

    print(
        f"Columns: {len(features.columns)}"
    )


if __name__ == "__main__":
    main()