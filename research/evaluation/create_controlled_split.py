from pathlib import Path

import pandas as pd


BASE_DIR = Path(__file__).resolve().parent.parent
INPUT_FILE = BASE_DIR / "datasets" / "controlled_targets.csv"
SPLIT_DIR = BASE_DIR / "datasets" / "controlled_splits"


def main():
    if not INPUT_FILE.exists():
        raise FileNotFoundError(
            f"Input file not found: {INPUT_FILE}"
        )

    df = pd.read_csv(INPUT_FILE)

    df["scheduled_at"] = pd.to_datetime(
        df["scheduled_at"],
        utc=True,
    )

    df = (
        df.sort_values("scheduled_at")
        .reset_index(drop=True)
    )

    # ---------------------------------------------------------
    # Only rows with a valid next-execution target can be
    # evaluated for failure_next_1.
    # ---------------------------------------------------------
    valid = df[
        df["has_next_1"].eq(1)
        & df["failure_next_1"].notna()
    ].copy()

    n = len(valid)

    # 60% train, 20% validation, 20% test
    train_end = int(n * 0.60)
    validation_end = int(n * 0.80)

    train = valid.iloc[:train_end].copy()
    validation = valid.iloc[
        train_end:validation_end
    ].copy()
    test = valid.iloc[
        validation_end:
    ].copy()

    SPLIT_DIR.mkdir(
        parents=True,
        exist_ok=True,
    )

    train_file = SPLIT_DIR / "train.csv"
    validation_file = SPLIT_DIR / "validation.csv"
    test_file = SPLIT_DIR / "test.csv"

    train.to_csv(
        train_file,
        index=False,
    )

    validation.to_csv(
        validation_file,
        index=False,
    )

    test.to_csv(
        test_file,
        index=False,
    )

    # ---------------------------------------------------------
    # Summary
    # ---------------------------------------------------------
    print("=" * 70)
    print("CONTROLLED CHRONOLOGICAL SPLIT")
    print("=" * 70)

    for name, data in [
        ("TRAIN", train),
        ("VALIDATION", validation),
        ("TEST", test),
    ]:
        print(f"\n{name}")
        print(f"Rows: {len(data)}")

        print(
            f"Time: "
            f"{data['scheduled_at'].min()} "
            f"→ "
            f"{data['scheduled_at'].max()}"
        )

        print(
            "Failures in current observation:",
            int(data["is_failure"].sum()),
        )

        print(
            "Future failures:",
            int(data["failure_next_1"].sum()),
        )

        print(
            "Future failure rate:",
            f"{data['failure_next_1'].mean():.4f}",
        )

    print("\nFiles:")
    print(train_file)
    print(validation_file)
    print(test_file)

    print("=" * 70)


if __name__ == "__main__":
    main()