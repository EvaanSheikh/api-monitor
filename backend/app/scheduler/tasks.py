from app.db.session import SessionLocal
from app.events.dispatcher import dispatch_pending_events, recover_stale_outbox_events
from app.scheduler.service import claim_due_monitors, scheduler_identity
from app.workers.celery_app import celery_app


@celery_app.task(name="api_monitor.scheduler_tick")
def scheduler_tick() -> int:
    """Schedule due monitors, then publish their durable outbox events."""
    with SessionLocal() as db:
        claim_due_monitors(db, scheduler_id=scheduler_identity())
        db.commit()
        return dispatch_pending_events(db)


@celery_app.task(name="api_monitor.recover_stale_outbox_events")
def recover_stale_outbox_events_task() -> int:
    """Recover events abandoned in claimed or processing state."""
    with SessionLocal() as db:
        return recover_stale_outbox_events(db)
