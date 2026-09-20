from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.monitor import OutboxEvent
from app.workers.tasks import execute_monitor


def dispatch_pending_events(db: Session, *, limit: int = 100) -> int:
    """Publish committed outbox events with at-least-once delivery semantics."""
    events = list(
        db.scalars(
            select(OutboxEvent)
            .where(OutboxEvent.status == "PENDING")
            .order_by(OutboxEvent.created_at)
            .with_for_update(skip_locked=True)
            .limit(limit)
        )
    )
    published = 0
    for event in events:
        if event.event_type != "EXECUTION_QUEUED":
            continue
        execute_monitor.delay(str(event.aggregate_id))
        event.status = "PUBLISHED"
        event.published_at = datetime.now(UTC)
        published += 1
    db.commit()
    return published
