import asyncio
import uuid
from datetime import UTC, datetime

from sqlalchemy import select

from app.db.session import SessionLocal
from app.execution.engine import run_http_check
from app.incidents.service import evaluate_execution
from app.models.monitor import Execution, ExecutionAttempt, Monitor
from app.workers.celery_app import celery_app


@celery_app.task(name="api_monitor.execute_monitor", bind=True, autoretry_for=(), acks_late=True)
def execute_monitor(self, execution_id: str) -> None:
    """Execute an already-created logical execution.

    The scheduler creates the execution and sends only its immutable ID. The
    implementation intentionally lives behind the security boundary in
    `app.execution`; no task accepts an arbitrary user URL.
    """
    execution_uuid = uuid.UUID(execution_id)
    with SessionLocal() as db:
        execution = db.scalar(select(Execution).where(Execution.id == execution_uuid))
        if execution is None or execution.status not in {"QUEUED", "PENDING"}:
            return

        attempt = ExecutionAttempt(execution_id=execution.id, attempt_number=1, status="RUNNING")
        db.add(attempt)
        db.flush()

        monitor = db.get(Monitor, execution.monitor_id)
        if monitor is None:
            return
        observation = asyncio.run(
            run_http_check(
                url=monitor.url,
                method=monitor.method,
                timeout_seconds=monitor.timeout_seconds,
                expected_status_code=monitor.expected_status_code,
            )
        )
        now = datetime.now(UTC)
        attempt.status = observation.status
        attempt.completed_at = now
        attempt.status_code = observation.status_code
        attempt.response_time_ms = observation.response_time_ms
        attempt.response_size_bytes = observation.response_size_bytes
        attempt.failure_code = observation.failure_code
        execution.status = observation.status
        execution.completed_at = now
        execution.status_code = observation.status_code
        execution.response_time_ms = observation.response_time_ms
        execution.response_size_bytes = observation.response_size_bytes
        execution.failure_code = observation.failure_code
        evaluate_execution(db, execution=execution, monitor=monitor)
        db.commit()
