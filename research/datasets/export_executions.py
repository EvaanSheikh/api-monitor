from __future__ import annotations

import csv
import sys
from pathlib import Path

# Allow this script to import the existing backend package.
PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = PROJECT_ROOT / "backend"

if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from sqlalchemy import select

from app.db.session import SessionLocal
from app.models.monitor import Execution, Monitor


OUTPUT_DIR = PROJECT_ROOT / "research" / "datasets"
OUTPUT_FILE = OUTPUT_DIR / "executions.csv"


def export_executions() -> int:
    """
    Export completed execution telemetry from PostgreSQL
    into a research CSV dataset.

    This function is read-only with respect to PostgreSQL.
    It does not modify production monitoring state.
    """

    OUTPUT_DIR.mkdir(
        parents=True,
        exist_ok=True,
    )

    with SessionLocal() as db:

        rows = db.execute(
            select(
                Execution.id,
                Execution.monitor_id,
                Monitor.workspace_id,
                Execution.scheduled_at,
                Execution.completed_at,
                Execution.status,
                Execution.status_code,
                Execution.response_time_ms,
                Execution.response_size_bytes,
                Execution.failure_code,
            )
            .join(
                Monitor,
                Monitor.id == Execution.monitor_id,
            )
            .where(
                Execution.completed_at.is_not(None)
            )
            .order_by(
                Execution.scheduled_at.asc()
            )
        ).all()

    fieldnames = [
        "execution_id",
        "monitor_id",
        "workspace_id",
        "scheduled_at",
        "completed_at",
        "status",
        "status_code",
        "response_time_ms",
        "response_size_bytes",
        "failure_code",
    ]

    with OUTPUT_FILE.open(
        "w",
        newline="",
        encoding="utf-8",
    ) as csv_file:

        writer = csv.DictWriter(
            csv_file,
            fieldnames=fieldnames,
        )

        writer.writeheader()

        for row in rows:
            writer.writerow(
                {
                    "execution_id": str(row.id),
                    "monitor_id": str(row.monitor_id),
                    "workspace_id": str(row.workspace_id),
                    "scheduled_at": row.scheduled_at.isoformat()
                    if row.scheduled_at
                    else "",
                    "completed_at": row.completed_at.isoformat()
                    if row.completed_at
                    else "",
                    "status": row.status,
                    "status_code": row.status_code,
                    "response_time_ms": row.response_time_ms,
                    "response_size_bytes": row.response_size_bytes,
                    "failure_code": row.failure_code,
                }
            )

    return len(rows)


if __name__ == "__main__":
    count = export_executions()

    print(
        f"Exported {count} executions to:"
    )
    print(OUTPUT_FILE)