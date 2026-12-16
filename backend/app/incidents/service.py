from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adaptive.health import NON_ENDPOINT_FAILURE_CODES
from app.models.monitor import Execution, Incident, Monitor, OutboxEvent


def evaluate_execution(
    db: Session,
    *,
    execution: Execution,
    monitor: Monitor,
) -> Incident | None:
    monitor_config_version = getattr(monitor, "config_version", 1)
    monitor_lifecycle_version = getattr(monitor, "lifecycle_version", 1)
    exec_config_version = getattr(execution, "config_version", 1)
    exec_lifecycle_version = getattr(execution, "lifecycle_version", 1)

    active_incident = db.scalar(
        select(Incident).where(
            Incident.monitor_id == monitor.id,
            Incident.is_active.is_(True),
            Incident.config_version == monitor_config_version,
        )
    )

    # Paused monitors and executions from obsolete config or lifecycle generations
    # retain historical Execution rows, but must not mutate current incident state.
    if not getattr(monitor, "is_active", True):
        return active_incident

    if exec_config_version != monitor_config_version:
        return active_incident

    if exec_lifecycle_version != monitor_lifecycle_version:
        return active_incident

    if execution.failure_code in NON_ENDPOINT_FAILURE_CODES:
        return active_incident

    if execution.status not in {"SUCCEEDED", "FAILED"}:
        return active_incident

    # Successful execution resolves an active incident for the current configuration.
    if execution.status == "SUCCEEDED":
        if active_incident is not None:
            active_incident.status = "RESOLVED"
            active_incident.is_active = False
            active_incident.resolved_at = datetime.now(UTC)
            active_incident.resolution_reason = "ENDPOINT_RECOVERED"

            db.add(
                OutboxEvent(
                    event_type="INCIDENT_RESOLVED",
                    aggregate_id=active_incident.id,
                )
            )
            db.flush()

        return active_incident

    # Look at the most recent genuine endpoint probe executions in the current
    # configuration and lifecycle generation. Flush pending state inside the
    # active transaction so autoflush=False sessions include the current row.
    if isinstance(db, Session):
        db.flush()

    recent = list(
        db.scalars(
            select(Execution)
            .where(
                Execution.monitor_id == monitor.id,
                Execution.config_version == monitor_config_version,
                Execution.lifecycle_version == monitor_lifecycle_version,
                Execution.status.in_(["SUCCEEDED", "FAILED"]),
                (Execution.failure_code.is_(None))
                | (Execution.failure_code.notin_(NON_ENDPOINT_FAILURE_CODES)),
            )
            .order_by(Execution.scheduled_at.desc())
            .limit(monitor.failure_threshold)
        )
    )

    enough_consecutive_failures = (
        len(recent) == monitor.failure_threshold
        and all(item.status == "FAILED" for item in recent)
    )

    # Open a new incident only when there isn't already one.
    if enough_consecutive_failures and active_incident is None:
        active_incident = Incident(
            monitor_id=monitor.id,
            failure_code=execution.failure_code,
            config_version=monitor_config_version,
        )

        db.add(active_incident)
        db.flush()

        db.add(
            OutboxEvent(
                event_type="INCIDENT_OPENED",
                aggregate_id=active_incident.id,
            )
        )
        db.flush()

    return active_incident