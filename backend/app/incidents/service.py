from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.monitor import Execution, Incident, Monitor


def evaluate_execution(db: Session, *, execution: Execution, monitor: Monitor) -> Incident | None:
    """Open after the configured failure threshold; resolve after a success."""
    active_incident = db.scalar(
        select(Incident).where(Incident.monitor_id == monitor.id, Incident.is_active.is_(True))
    )
    if execution.status == "SUCCEEDED":
        if active_incident is not None:
            active_incident.status = "RESOLVED"
            active_incident.is_active = False
            active_incident.resolved_at = datetime.now(UTC)
        return active_incident

    recent = list(
        db.scalars(
            select(Execution)
            .where(Execution.monitor_id == monitor.id, Execution.status != "QUEUED")
            .order_by(Execution.scheduled_at.desc())
            .limit(monitor.failure_threshold)
        )
    )
    enough_consecutive_failures = (
        len(recent) == monitor.failure_threshold and all(item.status == "FAILED" for item in recent)
    )
    if enough_consecutive_failures and active_incident is None:
        active_incident = Incident(monitor_id=monitor.id, failure_code=execution.failure_code)
        db.add(active_incident)
    return active_incident
