from __future__ import annotations

import concurrent.futures
import smtplib
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.security import sanitize_diagnostic_message
from app.events.dispatcher import (
    _mark_published,
    _revert_claim,
    claim_pending_outbox_events,
    dispatch_pending_events,
    recover_stale_outbox_events,
)
from app.execution.engine import ExecutionObservation
from app.models.monitor import Execution, ExecutionAttempt, Incident, Monitor, OutboxEvent
from app.models.workspace import Workspace
from app.scheduler.service import claim_due_monitors
from app.workers.tasks import execute_monitor, recover_stale_executions, send_incident_notification


@pytest.fixture
def sample_workspace(db_session: Session) -> Workspace:
    ws = Workspace(name="Outbox Test Workspace")
    db_session.add(ws)
    db_session.commit()
    return ws


@pytest.fixture
def sample_monitor(db_session: Session, sample_workspace: Workspace) -> Monitor:
    monitor = Monitor(
        workspace_id=sample_workspace.id,
        name="Reliability Test API",
        url="https://api.example.com/health",
        method="GET",
        interval_seconds=60,
        timeout_seconds=5,
        expected_status_code=200,
        failure_threshold=3,
        is_active=True,
        next_check_at=datetime.now(UTC) - timedelta(seconds=10),
    )
    db_session.add(monitor)
    db_session.commit()
    return monitor


@pytest.fixture
def sample_incident(db_session: Session, sample_monitor: Monitor) -> Incident:
    incident = Incident(
        monitor_id=sample_monitor.id,
        status="OPEN",
        is_active=True,
        failure_code="HTTP_500",
    )
    db_session.add(incident)
    db_session.commit()
    return incident


# ============================================================================
# 1. Two concurrent notification workers claiming the same event
# ============================================================================
def test_two_dispatchers_claim_concurrency(db_engine, sample_incident: Incident):
    """Prove that concurrent dispatchers using row locks never claim the same event."""
    SessionMaker = sessionmaker(bind=db_engine, expire_on_commit=False)

    with SessionMaker() as init_session:
        for _ in range(10):
            ev = OutboxEvent(
                event_type="INCIDENT_OPENED",
                aggregate_id=sample_incident.id,
                status="PENDING",
            )
            init_session.add(ev)
        init_session.commit()

    def claim_events():
        with SessionMaker() as thread_session:
            claimed = claim_pending_outbox_events(thread_session, limit=10)
            return [e.id for e in claimed]

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
        f1 = executor.submit(claim_events)
        f2 = executor.submit(claim_events)
        claimed_1 = f1.result()
        claimed_2 = f2.result()

    overlap = set(claimed_1).intersection(set(claimed_2))
    assert overlap == set(), f"Concurrent dispatchers claimed overlapping events: {overlap}"
    assert len(claimed_1) + len(claimed_2) == 10


def test_two_concurrent_notification_workers_claiming_same_event(
    db_engine,
    sample_incident: Incident,
    sample_workspace: Workspace,
):
    """Prove that when two workers race on the same event under PostgreSQL row locking,
    only ONE worker claims the event and executes send_incident_email."""
    import threading

    SessionMaker = sessionmaker(bind=db_engine, expire_on_commit=False)
    with SessionMaker() as s:
        workspace = s.get(Workspace, sample_workspace.id)
        assert workspace is not None
        workspace.notification_email = "alerts@example.test"
        s.commit()

    with SessionMaker() as s:
        event = OutboxEvent(
            event_type="INCIDENT_OPENED",
            aggregate_id=sample_incident.id,
            status="PUBLISHED",
        )
        s.add(event)
        s.commit()
        event_id = str(event.id)

    delivery_count = 0
    in_send_event = threading.Event()
    allow_finish_event = threading.Event()

    def slow_send(*args, **kwargs):
        nonlocal delivery_count
        delivery_count += 1
        in_send_event.set()
        allow_finish_event.wait(timeout=2.0)
        return True

    def run_worker_1():
        with (
            patch("app.workers.tasks.SessionLocal", SessionMaker),
            patch("app.workers.tasks.notifications_configured", return_value=True),
            patch("app.workers.tasks.send_incident_email", side_effect=slow_send),
        ):
            send_incident_notification.request.retries = 0
            return send_incident_notification(event_id)

    def run_worker_2():
        # Wait until worker 1 has transitioned the event to PROCESSING and is inside SMTP send
        in_send_event.wait(timeout=2.0)
        with (
            patch("app.workers.tasks.SessionLocal", SessionMaker),
            patch("app.workers.tasks.notifications_configured", return_value=True),
            patch("app.workers.tasks.send_incident_email", side_effect=slow_send),
        ):
            send_incident_notification.request.retries = 0
            res = send_incident_notification(event_id)
            allow_finish_event.set()
            return res

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
        f1 = executor.submit(run_worker_1)
        f2 = executor.submit(run_worker_2)
        res1 = f1.result()
        res2 = f2.result()

    assert res1 is True
    assert res2 is False
    assert delivery_count == 1

    with SessionMaker() as s:
        ev = s.get(OutboxEvent, event.id)
        assert ev.status == "DELIVERED"
        assert ev.delivered_at is not None


# ============================================================================
# 2. Duplicate task received while another notification is PROCESSING
# ============================================================================
def test_duplicate_task_received_while_notification_processing(
    db_engine,
    db_session: Session,
    sample_incident: Incident,
):
    """A duplicate task arriving while an event is actively in PROCESSING must not send an email."""
    event = OutboxEvent(
        event_type="INCIDENT_OPENED",
        aggregate_id=sample_incident.id,
        status="PROCESSING",
        claimed_at=datetime.now(UTC) - timedelta(seconds=10),  # fresh claim
        claim_token="worker-active-123",
    )
    db_session.add(event)
    db_session.commit()

    SessionMaker = sessionmaker(bind=db_engine, expire_on_commit=False)
    with (
        patch("app.workers.tasks.SessionLocal", SessionMaker),
        patch("app.workers.tasks.notifications_configured", return_value=True),
        patch("app.workers.tasks.send_incident_email", return_value=True) as mock_send,
    ):
        send_incident_notification.request.retries = 0
        res = send_incident_notification(str(event.id))
        assert res is False
        mock_send.assert_not_called()

    db_session.refresh(event)
    assert event.status == "PROCESSING"
    assert event.claim_token == "worker-active-123"


# ============================================================================
# 3. Stale PUBLISHED notification recovery
# ============================================================================
def test_stale_published_notification_recovery(
    db_session: Session,
    sample_incident: Incident,
):
    """Notification events published > stale_timeout ago whose Celery task was lost
    must be recovered back to PENDING and safely redispatched."""
    now = datetime.now(UTC)
    stale_time = now - timedelta(seconds=400)

    event = OutboxEvent(
        event_type="INCIDENT_OPENED",
        aggregate_id=sample_incident.id,
        status="PUBLISHED",
        published_at=stale_time,
    )
    db_session.add(event)
    db_session.commit()

    # Recovery detects stale PUBLISHED notification
    recovered = recover_stale_outbox_events(db_session, stale_timeout_seconds=300)
    assert recovered == 1

    db_session.refresh(event)
    assert event.status == "PENDING"
    assert event.claimed_at is None
    assert event.claim_token is None

    # Next dispatcher tick redispatches it
    with (
        patch("app.events.dispatcher.notifications_configured", return_value=True),
        patch("app.events.dispatcher.send_incident_notification.delay") as mock_delay,
    ):
        published = dispatch_pending_events(db_session, stale_timeout_seconds=300)
        assert published == 1
        mock_delay.assert_called_once_with(str(event.id))

    db_session.refresh(event)
    assert event.status == "PUBLISHED"


# ============================================================================
# 4. Stale QUEUED execution recovery
# ============================================================================
def test_stale_queued_execution_recovery(
    db_engine,
    db_session: Session,
    sample_monitor: Monitor,
):
    """Executions that remain in QUEUED past stale timeout (because the Celery task was lost)
    must be marked FAILED with failure_code='WORKER_LOST', release the monitor lease,
    and update next_check_at."""
    now = datetime.now(UTC)
    stale_time = now - timedelta(seconds=400)

    execution = Execution(
        monitor_id=sample_monitor.id,
        status="QUEUED",
        scheduled_at=stale_time,
    )
    sample_monitor.lease_owner = "scheduler-old"
    sample_monitor.lease_expires_at = stale_time + timedelta(minutes=2)

    db_session.add(execution)
    db_session.commit()
    execution_id = execution.id
    monitor_id = sample_monitor.id

    SessionMaker = sessionmaker(bind=db_engine, expire_on_commit=False)
    with patch("app.workers.tasks.SessionLocal", SessionMaker):
        recovered = recover_stale_executions()
        assert recovered >= 1

    with SessionMaker() as check_session:
        recovered_exec = check_session.get(Execution, execution_id)
        assert recovered_exec is not None
        assert recovered_exec.status == "FAILED"
        assert recovered_exec.failure_code == "WORKER_LOST"
        assert recovered_exec.completed_at is not None

        updated_monitor = check_session.get(Monitor, monitor_id)
        assert updated_monitor is not None
        assert updated_monitor.lease_owner is None
        assert updated_monitor.lease_expires_at is None
        assert updated_monitor.next_check_at > now


# ============================================================================
# 5. SMTP returning False (Outcome classification)
# ============================================================================
def test_smtp_returning_false_unconfigured(
    db_engine,
    db_session: Session,
    sample_incident: Incident,
):
    """When notifications are unconfigured, SMTP returning False transitions event to SKIPPED,
    never leaving it in PROCESSING."""
    event = OutboxEvent(
        event_type="INCIDENT_OPENED",
        aggregate_id=sample_incident.id,
        status="PUBLISHED",
    )
    db_session.add(event)
    db_session.commit()

    SessionMaker = sessionmaker(bind=db_engine, expire_on_commit=False)
    with (
        patch("app.workers.tasks.SessionLocal", SessionMaker),
        patch("app.workers.tasks.notifications_configured", return_value=False),
    ):
        send_incident_notification.request.retries = 0
        res = send_incident_notification(str(event.id))
        assert res is False

    db_session.refresh(event)
    assert event.status == "SKIPPED"
    assert "Notifications not configured" in (event.last_error or "")


def test_smtp_returning_false_triggers_retry_and_terminal_failed(
    db_engine,
    db_session: Session,
    sample_incident: Incident,
    sample_workspace: Workspace,
):
    """When notifications are configured but SMTP returns False, the worker triggers retry;
    upon retries exhausted, transitions to terminal FAILED."""
    workspace = db_session.get(Workspace, sample_workspace.id)
    assert workspace is not None
    workspace.notification_email = "alerts@example.test"
    db_session.commit()
    event = OutboxEvent(
        event_type="INCIDENT_OPENED",
        aggregate_id=sample_incident.id,
        status="PUBLISHED",
    )
    db_session.add(event)
    db_session.commit()

    SessionMaker = sessionmaker(bind=db_engine, expire_on_commit=False)

    # Attempt 1: retryable
    send_incident_notification.request.retries = 0
    with (
        patch("app.workers.tasks.SessionLocal", SessionMaker),
        patch("app.workers.tasks.notifications_configured", return_value=True),
        patch("app.workers.tasks.send_incident_email", return_value=False),
        patch.object(send_incident_notification, "retry", side_effect=Exception("CeleryRetry")),
        pytest.raises(Exception, match="CeleryRetry"),
    ):
        send_incident_notification(str(event.id))

    db_session.refresh(event)
    assert event.status == "PUBLISHED"  # valid state transition on retry
    assert event.retry_count == 1
    assert "SMTP delivery returned False" in (event.last_error or "")

    # Attempt 2: last retry exhausted
    send_incident_notification.request.retries = 3
    with (
        patch("app.workers.tasks.SessionLocal", SessionMaker),
        patch("app.workers.tasks.notifications_configured", return_value=True),
        patch("app.workers.tasks.send_incident_email", return_value=False),
    ):
        res = send_incident_notification(str(event.id))
        assert res is False

    db_session.refresh(event)
    assert event.status == "FAILED"
    assert event.retry_count == 4


# ============================================================================
# 6. Expired dispatcher attempting to update an event it no longer owns (Fencing)
# ============================================================================
def test_expired_dispatcher_claim_fencing(
    db_session: Session,
    sample_incident: Incident,
):
    """Verify that an expired dispatcher with an old claim token cannot update or revert
    an event that has been reclaimed by a new dispatcher."""
    event = OutboxEvent(
        event_type="INCIDENT_OPENED",
        aggregate_id=sample_incident.id,
        status="PENDING",
        claimed_at=datetime.now(UTC) - timedelta(seconds=600),
        claim_token="claim-dispatcher-A",
    )
    db_session.add(event)
    db_session.commit()

    # Dispatcher B reclaims the event with a new fencing token
    event.claim_token = "claim-dispatcher-B"
    event.claimed_at = datetime.now(UTC)
    db_session.commit()

    # Dispatcher A (expired) attempts to mark published with old claim token
    updated = _mark_published(
        db_session,
        event.id,
        claim_token="claim-dispatcher-A",
        published_at=datetime.now(UTC),
    )
    assert updated is False  # Fenced! 0 rows affected

    db_session.refresh(event)
    assert event.status == "PENDING"
    assert event.claim_token == "claim-dispatcher-B"

    # Dispatcher A attempts to revert claim with old claim token
    reverted = _revert_claim(
        db_session,
        event.id,
        claim_token="claim-dispatcher-A",
    )
    assert reverted is False  # Fenced!

    db_session.refresh(event)
    assert event.claim_token == "claim-dispatcher-B"

    # Dispatcher B (valid) marks published with its active claim token
    valid_update = _mark_published(
        db_session,
        event.id,
        claim_token="claim-dispatcher-B",
        published_at=datetime.now(UTC),
    )
    assert valid_update is True

    db_session.refresh(event)
    assert event.status == "PUBLISHED"
    assert event.claim_token is None


# ============================================================================
# 7. Broker exception containing credentials (Diagnostics Sanitization)
# ============================================================================
def test_broker_exception_credential_redaction():
    """Verify that diagnostics sanitize credentials from URLs, passwords, and tokens."""
    exc1 = ConnectionError("Failed to connect to redis://:super_secret_redis_pw@redis.prod:6379/0")
    sanitized1 = sanitize_diagnostic_message(exc1)
    assert "super_secret_redis_pw" not in sanitized1
    assert "redis://:[REDACTED]@redis.prod:6379/0" in sanitized1

    exc2 = smtplib.SMTPAuthenticationError(535, "Auth failed password=my_smtp_secret_pass")
    sanitized2 = sanitize_diagnostic_message(exc2)
    assert "my_smtp_secret_pass" not in sanitized2
    assert "password=[REDACTED]" in sanitized2

    raw_token = "token=eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.secret"
    sanitized3 = sanitize_diagnostic_message(raw_token)
    assert "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.secret" not in sanitized3
    assert "token=[REDACTED]" in sanitized3


# ============================================================================
# 8. Terminal FAILED event receiving a duplicate task
# ============================================================================
def test_terminal_failed_event_duplicate_task(
    db_engine,
    db_session: Session,
    sample_incident: Incident,
):
    """An event in terminal FAILED state must never send an email upon duplicate task delivery."""
    event = OutboxEvent(
        event_type="INCIDENT_OPENED",
        aggregate_id=sample_incident.id,
        status="FAILED",
        retry_count=4,
        last_error="SMTPAuthenticationError: [REDACTED]",
    )
    db_session.add(event)
    db_session.commit()

    SessionMaker = sessionmaker(bind=db_engine, expire_on_commit=False)
    with (
        patch("app.workers.tasks.SessionLocal", SessionMaker),
        patch("app.workers.tasks.notifications_configured", return_value=True),
        patch("app.workers.tasks.send_incident_email", return_value=True) as mock_send,
    ):
        send_incident_notification.request.retries = 0
        res = send_incident_notification(str(event.id))
        assert res is False
        mock_send.assert_not_called()

    db_session.refresh(event)
    assert event.status == "FAILED"


# ============================================================================
# 9. Broker unavailable before publication & recovery
# ============================================================================
def test_broker_unavailable_before_publication(db_session: Session, sample_incident: Incident):
    event = OutboxEvent(
        event_type="INCIDENT_OPENED",
        aggregate_id=sample_incident.id,
        status="PENDING",
    )
    db_session.add(event)
    db_session.commit()

    with (
        patch("app.events.dispatcher.notifications_configured", return_value=True),
        patch(
            "app.events.dispatcher.send_incident_notification.delay",
            side_effect=ConnectionError("Redis connection refused"),
        ),
    ):
        published = dispatch_pending_events(db_session)
        assert published == 0

    db_session.refresh(event)
    assert event.status == "PENDING"
    assert event.published_at is None
    assert event.claimed_at is None

    with (
        patch("app.events.dispatcher.notifications_configured", return_value=True),
        patch("app.events.dispatcher.send_incident_notification.delay") as mock_delay,
    ):
        published_retry = dispatch_pending_events(db_session)
        assert published_retry == 1
        mock_delay.assert_called_once_with(str(event.id))

    db_session.refresh(event)
    assert event.status == "PUBLISHED"
    assert event.published_at is not None


# ============================================================================
# 10. Execution event dispatch compatibility
# ============================================================================
def test_execution_event_dispatch_compatibility(
    db_engine,
    db_session: Session,
    sample_monitor: Monitor,
):
    executions = claim_due_monitors(db_session, scheduler_id="scheduler-test-1")
    db_session.commit()
    assert len(executions) == 1
    execution = executions[0]

    outbox_events = list(
        db_session.scalars(
            select(OutboxEvent).where(OutboxEvent.aggregate_id == execution.id)
        )
    )
    assert len(outbox_events) == 1
    event = outbox_events[0]
    assert event.event_type == "EXECUTION_QUEUED"
    assert event.status == "PENDING"

    with patch("app.events.dispatcher.execute_monitor.delay") as mock_delay:
        published = dispatch_pending_events(db_session)
        assert published == 1
        mock_delay.assert_called_once_with(str(execution.id))

    db_session.refresh(event)
    assert event.status == "PUBLISHED"
    assert event.published_at is not None

    SessionMaker = sessionmaker(bind=db_engine, expire_on_commit=False)
    with (
        patch("app.workers.tasks.SessionLocal", SessionMaker),
        patch(
            "app.workers.tasks.run_http_check",
            return_value=ExecutionObservation(
                status="SUCCEEDED",
                status_code=200,
                response_time_ms=120,
                response_size_bytes=1024,
                failure_code=None,
            ),
        ),
    ):
        execute_monitor(str(execution.id))

    db_session.refresh(execution)
    assert execution.status == "SUCCEEDED"
    assert execution.status_code == 200
    assert execution.response_time_ms == 120

    attempts = list(
        db_session.scalars(
            select(ExecutionAttempt).where(ExecutionAttempt.execution_id == execution.id)
        )
    )
    assert len(attempts) == 1
    assert attempts[0].status == "SUCCEEDED"


# ============================================================================
# 11. Defect 1: Detached ORM Objects & Production Session Configuration
# ============================================================================
def test_notification_delivery_with_production_session_configuration(
    db_engine,
    sample_monitor: Monitor,
    sample_incident: Incident,
    sample_workspace: Workspace,
):
    """Prove that notification delivery works with the actual production SessionLocal
    configuration (autocommit=False, autoflush=False, expire_on_commit=True).

    Before the fix, when db.commit() was called, all attributes of `incident` and `monitor`
    were expired. When the session closed, send_incident_email raised DetachedInstanceError.
    With IncidentNotificationPayload, all required fields are extracted into an immutable DTO
    while the session is open, allowing full access after session close.
    """
    event = OutboxEvent(
        event_type="INCIDENT_OPENED",
        aggregate_id=sample_incident.id,
        status="PUBLISHED",
    )
    with sessionmaker(bind=db_engine, expire_on_commit=False)() as s:
        workspace = s.get(Workspace, sample_workspace.id)
        assert workspace is not None
        workspace.notification_email = "alerts@example.test"
        s.commit()

        s.add(event)
        s.commit()
        event_id = str(event.id)

    # Use production session configuration where expire_on_commit defaults to True!
    ProductionSessionMaker = sessionmaker(bind=db_engine, autocommit=False, autoflush=False)

    sent_messages = []

    class MockSMTP:
        def __init__(self, host, port, timeout=15):
            self.host = host
            self.port = port
            self.timeout = timeout

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc_val, exc_tb):
            pass

        def ehlo(self):
            pass

        def starttls(self, context=None):
            pass

        def login(self, username, password):
            pass

        def send_message(self, message):
            sent_messages.append(message)

    with (
        patch("app.workers.tasks.SessionLocal", ProductionSessionMaker),
        patch("app.workers.tasks.notifications_configured", return_value=True),
        patch("app.notifications.email.notifications_configured", return_value=True),
        patch("smtplib.SMTP", MockSMTP),
    ):
        send_incident_notification.request.retries = 0
        success = send_incident_notification(event_id)
        assert success is True

    assert len(sent_messages) == 1
    msg = sent_messages[0]
    # Verify that all fields from Monitor and Incident were formatted into the message body
    # after session close without DetachedInstanceError
    body = msg.get_content()
    assert sample_monitor.name in body
    assert sample_monitor.url in body
    assert "OPEN" in body
    assert sample_incident.failure_code in body
    assert f"[PulseWatch] Incident opened: {sample_monitor.name}" == msg["Subject"]

    # Verify event state transitioned to DELIVERED
    with ProductionSessionMaker() as check_session:
        saved_event = check_session.get(OutboxEvent, event.id)
        assert saved_event.status == "DELIVERED"
        assert saved_event.delivered_at is not None
        assert saved_event.claim_token is None


def test_notification_delivery_resolved_event_with_production_session_configuration(
    db_engine,
    sample_monitor: Monitor,
    sample_incident: Incident,
    sample_workspace: Workspace,
):
    """Prove that INCIDENT_RESOLVED notifications also work with production SessionLocal."""
    with sessionmaker(bind=db_engine, expire_on_commit=False)() as s:
        workspace = s.get(Workspace, sample_workspace.id)
        assert workspace is not None
        workspace.notification_email = "alerts@example.test"
        s.commit()
        inc = s.get(Incident, sample_incident.id)
        inc.status = "RESOLVED"
        inc.is_active = False
        inc.resolved_at = datetime.now(UTC)
        s.commit()

        event = OutboxEvent(
            event_type="INCIDENT_RESOLVED",
            aggregate_id=sample_incident.id,
            status="PUBLISHED",
        )
        s.add(event)
        s.commit()
        event_id = str(event.id)

    ProductionSessionMaker = sessionmaker(bind=db_engine, autocommit=False, autoflush=False)
    sent_messages = []

    class MockSMTP:
        def __init__(self, host, port, timeout=15):
            pass

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc_val, exc_tb):
            pass

        def ehlo(self):
            pass

        def starttls(self, context=None):
            pass

        def login(self, username, password):
            pass

        def send_message(self, message):
            sent_messages.append(message)

    with (
        patch("app.workers.tasks.SessionLocal", ProductionSessionMaker),
        patch("app.workers.tasks.notifications_configured", return_value=True),
        patch("app.notifications.email.notifications_configured", return_value=True),
        patch("smtplib.SMTP", MockSMTP),
    ):
        send_incident_notification.request.retries = 0
        success = send_incident_notification(event_id)
        assert success is True

    assert len(sent_messages) == 1
    body = sent_messages[0].get_content()
    assert "RESOLVED" in body
    assert "The monitored endpoint has recovered." in body
    assert sample_monitor.name in body

    with ProductionSessionMaker() as check_session:
        saved_event = check_session.get(OutboxEvent, event.id)
        assert saved_event.status == "DELIVERED"
        assert saved_event.delivered_at is not None
