import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.monitor import Execution, Monitor, OutboxEvent


def claim_due_monitors(db: Session, *, scheduler_id: str, limit: int = 100) -> list[Execution]:
    """Create logical executions under a PostgreSQL row lock.

    `skip_locked` permits multiple scheduler processes to safely share the due
    queue. The uniqueness constraint on `(monitor_id, scheduled_at)` is a
    second, durable idempotency barrier.
    """
    now = datetime.now(UTC)
    lease_until = now + timedelta(minutes=2)
    monitors = list(
        db.scalars(
            select(Monitor)
            .where(
                Monitor.is_active.is_(True),
                Monitor.next_check_at <= now,
                (Monitor.lease_expires_at.is_(None)) | (Monitor.lease_expires_at < now),
            )
            .order_by(Monitor.next_check_at)
            .with_for_update(skip_locked=True)
            .limit(limit)
        )
    )
    executions: list[Execution] = []
    for monitor in monitors:
        scheduled_at = monitor.next_check_at
        if scheduled_at is None:
            continue

        lease_token = f"lease-{uuid.uuid4().hex}"
        monitor.lease_owner = scheduler_id
        monitor.lease_expires_at = lease_until
        monitor.lease_token = lease_token

        # Advance provisionally so an expired lease cannot repeatedly
        # claim the same scheduled timestamp, while ensuring we do not fall
        # into a backlog catchup avalanche if the scheduler was delayed.
        monitor.next_check_at = max(now, scheduled_at) + timedelta(
            seconds=max(10, monitor.interval_seconds)
        )

        execution = Execution(
            monitor_id=monitor.id,
            scheduled_at=scheduled_at,
            status="QUEUED",
            config_version=monitor.config_version,
            lifecycle_version=monitor.lifecycle_version,
            lease_token=lease_token,
        )
        db.add(execution)
        executions.append(execution)
    db.flush()
    for execution in executions:
        db.add(OutboxEvent(event_type="EXECUTION_QUEUED", aggregate_id=execution.id))
    return executions


def scheduler_identity() -> str:
    return f"scheduler-{uuid.uuid4()}"
