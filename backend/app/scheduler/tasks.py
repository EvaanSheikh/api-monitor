from app.db.session import SessionLocal
from app.events.dispatcher import dispatch_pending_events
from app.scheduler.service import claim_due_monitors, scheduler_identity
from app.workers.celery_app import celery_app


@celery_app.task(name="api_monitor.scheduler_tick")
def scheduler_tick() -> int:
    """Schedule due monitors, then publish their durable outbox events."""
    with SessionLocal() as db:
        claim_due_monitors(db, scheduler_id=scheduler_identity())
        db.commit()
        return dispatch_pending_events(db)
