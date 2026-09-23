from pathlib import Path

import pandas as pd


CONTROLLED_MONITOR_ID = "0a076bd9-7d2c-4205-9f22-8514282ec83a"

BASE_DIR = Path(__file__).resolve().parent
INPUT_FILE = BASE_DIR / "executions.csv"
OUTPUT_FILE = BASE_DIR / "controlled_executions.csv"
AUDIT_FILE = BASE_DIR / "controlled_executions_audit.csv"


def main():
    if not INPUT_FILE.exists():
        raise FileNotFoundError(f"Input file not found: {INPUT_FILE}")

    df = pd.read_csv(INPUT_FILE)

    # ---------------------------------------------------------
    # 1. Select ONLY the controlled fault-injection monitor
    # ---------------------------------------------------------
    controlled = df[
        df["monitor_id"].astype(str).eq(CONTROLLED_MONITOR_ID)
    ].copy()

    if controlled.empty:
        raise RuntimeError(
            f"No executions found for controlled monitor: "
            f"{CONTROLLED_MONITOR_ID}"
        )

    # ---------------------------------------------------------
    # 2. Parse timestamps
    # ---------------------------------------------------------
    controlled["scheduled_at"] = pd.to_datetime(
        controlled["scheduled_at"],
        utc=True,
    )

    controlled["completed_at"] = pd.to_datetime(
        controlled["completed_at"],
        utc=True,
    )

    # ---------------------------------------------------------
    # 3. Sort chronologically
    # ---------------------------------------------------------
    controlled = controlled.sort_values(
        "scheduled_at"
    ).reset_index(drop=True)

    # ---------------------------------------------------------
    # 4. Preserve all records in an audit dataset
    #
    # VALIDATION_ERROR is retained here so the experiment
    # remains auditable.
    # ---------------------------------------------------------
    audit = controlled.copy()

    audit["is_infrastructure_artifact"] = (
        audit["failure_code"].eq("VALIDATION_ERROR")
    )

    audit["is_target_failure"] = (
        audit["status"].eq("FAILED")
        & ~audit["is_infrastructure_artifact"]
    )

    audit.to_csv(AUDIT_FILE, index=False)

    # ---------------------------------------------------------
    # 5. Remove known infrastructure artifacts from the
    # modeling dataset
    # ---------------------------------------------------------
    controlled = controlled[
        ~controlled["failure_code"].eq("VALIDATION_ERROR")
    ].copy()

    # ---------------------------------------------------------
    # 6. Derive clean binary outcome
    # ---------------------------------------------------------
    controlled["is_failure"] = (
        controlled["status"].eq("FAILED")
    ).astype(int)

    controlled["is_success"] = (
        controlled["status"].eq("SUCCEEDED")
    ).astype(int)

    # ---------------------------------------------------------
    # 7. Derive HTTP-level indicators
    # ---------------------------------------------------------
    controlled["is_http_2xx"] = (
        controlled["status_code"].between(200, 299)
    ).astype(int)

    controlled["is_http_5xx"] = (
        controlled["status_code"].between(500, 599)
    ).astype(int)

    # ---------------------------------------------------------
    # 8. Keep only observations useful for the research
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
        "is_http_2xx",
        "is_http_5xx",
    ]

    controlled = controlled[columns]

    # ---------------------------------------------------------
    # 9. Save clean controlled dataset
    # ---------------------------------------------------------
    controlled.to_csv(
        OUTPUT_FILE,
        index=False,
    )

    # ---------------------------------------------------------
    # 10. Print experiment summary
    # ---------------------------------------------------------
    print("=" * 70)
    print("CONTROLLED RESEARCH DATASET")
    print("=" * 70)

    print(f"Monitor ID:       {CONTROLLED_MONITOR_ID}")
    print(f"Raw observations: {len(audit)}")
    print(f"Clean observations: {len(controlled)}")
    print(
        f"Artifacts removed: "
        f"{audit['is_infrastructure_artifact'].sum()}"
    )

    print("\nStatus distribution:")
    print(controlled["status"].value_counts(dropna=False))

    print("\nFailure-code distribution:")
    print(controlled["failure_code"].value_counts(dropna=False))

    print("\nHTTP status distribution:")
    print(controlled["status_code"].value_counts(dropna=False))

    print("\nLatency statistics:")
    print(
        controlled["response_time_ms"].describe()
    )

    print("\nTime range:")
    print(f"Start: {controlled['scheduled_at'].min()}")
    print(f"End:   {controlled['scheduled_at'].max()}")

    print("\nFiles created:")
    print(OUTPUT_FILE)
    print(AUDIT_FILE)

    print("=" * 70)


if __name__ == "__main__":
    main()