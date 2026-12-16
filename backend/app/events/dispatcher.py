import logging
import socket
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import kombu.exceptions
import redis.exceptions
from sqlalchemy import select, tuple_, update
from sqlalchemy.orm import Session

from app.core.security import sanitize_diagnostic_message
from app.models.monitor import OutboxEvent
from app.notifications.email import notifications_configured
from app.workers.tasks import execute_monitor, send_incident_notification

logger = logging.getLogger(__name__)

_BROKER_OUTAGE_EXCEPTIONS = (
    kombu.exceptions.OperationalError,
    kombu.exceptions.ChannelError,
    kombu.exceptions.HttpError,
    kombu.exceptions.ResourceError,
    redis.exceptions.ConnectionError,
    redis.exceptions.TimeoutError,
    redis.exceptions.BusyLoadingError,
    ConnectionError,
    TimeoutError,
    socket.gaierror,
    socket.herror,
)


@dataclass(frozen=True)
class ClaimedOutboxEvent:
    id: uuid.UUID
    event_type: str
    aggregate_id: uuid.UUID
    claim_token: str


def recover_stale_outbox_events(
    db: Session,
    *,
    stale_timeout_seconds: int = 300,
) -> int:
    """Recover events abandoned in claimed, processing, or published state by a crashed dispatcher or worker."""
    now = datetime.now(UTC)
    stale_cutoff = now - timedelta(seconds=stale_timeout_seconds)

    stale_events = list(
        db.scalars(
            select(OutboxEvent)
            .where(
                # Stale claimed pending events
                (
                    (OutboxEvent.status == "PENDING")
                    & (OutboxEvent.claimed_at.is_not(None))
                    & (OutboxEvent.claimed_at <= stale_cutoff)
                )
                # Stale processing events abandoned by a worker
                | (
                    (OutboxEvent.status == "PROCESSING")
                    & (OutboxEvent.claimed_at.is_not(None))
                    & (OutboxEvent.claimed_at <= stale_cutoff)
                )
                # Stale published notifications whose Celery task was lost or never started
                | (
                    (OutboxEvent.status == "PUBLISHED")
                    & (OutboxEvent.event_type.in_(["INCIDENT_OPENED", "INCIDENT_RESOLVED"]))
                    & (OutboxEvent.published_at.is_not(None))
                    & (OutboxEvent.published_at <= stale_cutoff)
                )
            )
            .with_for_update(skip_locked=True)
        )
    )

    recovered = 0
    for event in stale_events:
        event.status = "PENDING"
        event.claimed_at = None
        event.claim_token = None
        recovered += 1

    if recovered:
        db.commit()
        logger.info("Recovered %d stale outbox events", recovered)

    return recovered


def claim_pending_outbox_events(
    db: Session,
    *,
    limit: int = 100,
    stale_timeout_seconds: int = 300,
) -> list[ClaimedOutboxEvent]:
    """Atomically claim pending events under PostgreSQL row lock with unique fencing tokens."""
    now = datetime.now(UTC)
    stale_cutoff = now - timedelta(seconds=stale_timeout_seconds)

    events = list(
        db.scalars(
            select(OutboxEvent)
            .where(
                OutboxEvent.status == "PENDING",
                (OutboxEvent.claimed_at.is_(None)) | (OutboxEvent.claimed_at <= stale_cutoff),
            )
            .order_by(OutboxEvent.created_at)
            .with_for_update(skip_locked=True)
            .limit(limit)
        )
    )

    if not events:
        return []

    claimed: list[ClaimedOutboxEvent] = []
    for event in events:
        token = f"claim-{uuid.uuid4().hex}"
        event.claimed_at = now
        event.claim_token = token
        claimed.append(
            ClaimedOutboxEvent(
                id=event.id,
                event_type=event.event_type,
                aggregate_id=event.aggregate_id,
                claim_token=token,
            )
        )

    db.commit()
    return claimed


def _publish_claimed_event(event: ClaimedOutboxEvent) -> bool:
    """Publish one outbox event to Celery; return False when skipped prior to broker I/O."""
    if event.event_type == "EXECUTION_QUEUED":
        execute_monitor.delay(str(event.aggregate_id))
        return True
    if event.event_type in {"INCIDENT_OPENED", "INCIDENT_RESOLVED"}:
        if not notifications_configured():
            return False
        send_incident_notification.delay(str(event.id))
        return True
    return False


def _release_claims_on_failure(
    db: Session,
    remaining_events: Sequence[ClaimedOutboxEvent],
    *,
    event_id: uuid.UUID,
    primary_exc: Exception,
    failure_kind: str,
) -> int:
    """Release remaining claims; on DB error, log & attach note while preserving primary_exc."""
    try:
        return _release_claims(db, remaining_events)
    except Exception as release_exc:  # noqa: BLE001
        safe_release_err = sanitize_diagnostic_message(release_exc)
        detail = (
            f"Secondary claim-release failure ({type(release_exc).__name__}: "
            f"{safe_release_err}); {len(remaining_events)} claim(s) were NOT released "
            f"(session in_transaction={db.in_transaction()}, is_active={db.is_active})."
        )
        logger.error(
            "Claim release failed after %s on event %s: %s",
            failure_kind,
            event_id,
            detail,
        )
        if hasattr(primary_exc, "add_note"):
            primary_exc.add_note(detail)
        raise primary_exc


def dispatch_pending_events(
    db: Session,
    *,
    limit: int = 100,
    stale_timeout_seconds: int = 300,
) -> int:
    """Publish durable outbox events to Celery with transactional fencing."""
    # 1. Recover any stale claimed or published events from crashed dispatchers/workers
    recover_stale_outbox_events(db, stale_timeout_seconds=stale_timeout_seconds)

    # 2. Claim pending events under row locks with unique claim tokens
    events = claim_pending_outbox_events(
        db,
        limit=limit,
        stale_timeout_seconds=stale_timeout_seconds,
    )

    published = 0

    for idx, event in enumerate(events):
        event_time = datetime.now(UTC)

        try:
            should_publish = _publish_claimed_event(event)
        except _BROKER_OUTAGE_EXCEPTIONS as exc:
            safe_err = sanitize_diagnostic_message(exc)
            logger.warning(
                "Broker transport unavailable while dispatching %s event %s (%s); "
                "short-circuiting batch and releasing %d pending claim(s).",
                event.event_type,
                event.id,
                safe_err,
                len(events) - idx,
            )
            released = _release_claims_on_failure(
                db,
                events[idx:],
                event_id=event.id,
                primary_exc=exc,
                failure_kind="broker transport outage",
            )
            logger.debug(
                "Released %d pending claim(s) cleanly after broker outage on event %s.",
                released,
                event.id,
            )
            break
        except Exception as exc:
            safe_err = sanitize_diagnostic_message(exc)
            logger.error(
                "Non-transport publication failure while dispatching %s event %s (%s); "
                "releasing %d pending claim(s) for retry.",
                event.event_type,
                event.id,
                safe_err,
                len(events) - idx,
            )
            _release_claims_on_failure(
                db,
                events[idx:],
                event_id=event.id,
                primary_exc=exc,
                failure_kind="non-transport failure",
            )
            raise

        if not should_publish:
            _mark_skipped(db, event.id, event.claim_token, event_time)
            continue

        if _mark_published(db, event.id, event.claim_token, event_time):
            published += 1

    return published


def _release_claims(
    db: Session,
    events: Sequence[ClaimedOutboxEvent],
) -> int:
    """Release PENDING claims owned by this dispatcher using exact (id, claim_token) fencing."""
    pairs = [
        (event.id, event.claim_token)
        for event in events
        if event.claim_token is not None
    ]
    if not pairs:
        return 0
    stmt = (
        update(OutboxEvent)
        .where(
            OutboxEvent.status == "PENDING",
            tuple_(OutboxEvent.id, OutboxEvent.claim_token).in_(pairs),
        )
        .values(claimed_at=None, claim_token=None)
    )
    result = db.execute(stmt)
    db.commit()
    return int(result.rowcount or 0)


def _mark_published(
    db: Session,
    event_id: uuid.UUID,
    claim_token: str | None,
    published_at: datetime,
) -> bool:
    """Mark an event as PUBLISHED only if the claim ownership is still valid (fencing)."""
    stmt = (
        update(OutboxEvent)
        .where(
            OutboxEvent.id == event_id,
            OutboxEvent.status == "PENDING",
        )
    )
    if claim_token is not None:
        stmt = stmt.where(OutboxEvent.claim_token == claim_token)

    stmt = stmt.values(
        status="PUBLISHED",
        published_at=published_at,
        claim_token=None,
    )
    result = db.execute(stmt)
    db.commit()
    return result.rowcount > 0


def _revert_claim(
    db: Session,
    event_id: uuid.UUID,
    claim_token: str | None,
) -> bool:
    """Revert a claim only if the caller still owns the claim token."""
    stmt = (
        update(OutboxEvent)
        .where(
            OutboxEvent.id == event_id,
            OutboxEvent.status == "PENDING",
        )
    )
    if claim_token is not None:
        stmt = stmt.where(OutboxEvent.claim_token == claim_token)

    stmt = stmt.values(claimed_at=None, claim_token=None)
    result = db.execute(stmt)
    db.commit()
    return result.rowcount > 0


def _mark_skipped(
    db: Session,
    event_id: uuid.UUID,
    claim_token: str | None,
    published_at: datetime,
) -> bool:
    """Mark an event as SKIPPED only if the claim token matches."""
    stmt = update(OutboxEvent).where(OutboxEvent.id == event_id)
    if claim_token is not None:
        stmt = stmt.where(OutboxEvent.claim_token == claim_token)

    stmt = stmt.values(
        status="SKIPPED",
        published_at=published_at,
        claim_token=None,
    )
    result = db.execute(stmt)
    db.commit()
    return result.rowcount > 0
