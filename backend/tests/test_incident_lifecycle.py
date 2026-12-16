import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.execution.engine import ExecutionObservation
from app.incidents.service import evaluate_execution
from app.models.monitor import Execution, Incident, Monitor, OutboxEvent
from app.models.workspace import Workspace
from app.workers import tasks


@pytest.fixture
def sample_workspace(db_session: Session) -> Workspace:
    ws = Workspace(name="Incident Test Workspace")
    db_session.add(ws)
    db_session.commit()
    return ws


@pytest.fixture
def monitor(db_session: Session, sample_workspace: Workspace) -> Monitor:
    mon = Monitor(
        id=uuid.uuid4(),
        workspace_id=sample_workspace.id,
        name="Test API Monitor",
        url="https://api.example.com/health",
        failure_threshold=3,
        interval_seconds=60,
    )
    db_session.add(mon)
    db_session.commit()
    return mon


def test_single_failure_does_not_open_incident(db_session, monitor):
    now = datetime.now(UTC)
    exec1 = Execution(
        monitor_id=monitor.id,
        scheduled_at=now,
        completed_at=now,
        status="FAILED",
        failure_code="TIMEOUT",
    )
    db_session.add(exec1)
    db_session.flush()

    incident = evaluate_execution(db_session, execution=exec1, monitor=monitor)
    assert incident is None

    # Verify no incident in DB
    db_incident = db_session.scalar(select(Incident).where(Incident.monitor_id == monitor.id))
    assert db_incident is None


def test_consecutive_failures_reach_threshold_opens_incident_and_outbox(db_session, monitor):
    now = datetime.now(UTC)
    for i in range(monitor.failure_threshold):
        sched = now + timedelta(minutes=i)
        exc = Execution(
            monitor_id=monitor.id,
            scheduled_at=sched,
            completed_at=sched,
            status="FAILED",
            failure_code="HTTP_500",
        )
        db_session.add(exc)
        db_session.flush()
        incident = evaluate_execution(db_session, execution=exc, monitor=monitor)

    assert incident is not None
    assert incident.status == "OPEN"
    assert incident.is_active is True
    assert incident.failure_code == "HTTP_500"

    # Verify OutboxEvent was created
    outbox = db_session.scalar(
        select(OutboxEvent).where(
            OutboxEvent.aggregate_id == incident.id,
            OutboxEvent.event_type == "INCIDENT_OPENED",
        )
    )
    assert outbox is not None
    assert outbox.status == "PENDING"


def test_subsequent_failure_while_open_does_not_create_duplicate(db_session, monitor):
    now = datetime.now(UTC)
    # Open incident with threshold failures
    for i in range(monitor.failure_threshold):
        sched = now + timedelta(minutes=i)
        exc = Execution(
            monitor_id=monitor.id,
            scheduled_at=sched,
            completed_at=sched,
            status="FAILED",
            failure_code="TIMEOUT",
        )
        db_session.add(exc)
        db_session.flush()
        evaluate_execution(db_session, execution=exc, monitor=monitor)

    # 4th failure
    exc_extra = Execution(
        monitor_id=monitor.id,
        scheduled_at=now + timedelta(minutes=10),
        completed_at=now + timedelta(minutes=10),
        status="FAILED",
        failure_code="TIMEOUT",
    )
    db_session.add(exc_extra)
    db_session.flush()
    evaluate_execution(db_session, execution=exc_extra, monitor=monitor)

    # Verify only 1 incident exists
    all_incidents = list(db_session.scalars(select(Incident).where(Incident.monitor_id == monitor.id)))
    assert len(all_incidents) == 1


def test_successful_check_resolves_active_incident_and_emits_outbox(db_session, monitor):
    now = datetime.now(UTC)
    # Open incident
    for i in range(monitor.failure_threshold):
        sched = now + timedelta(minutes=i)
        exc = Execution(
            monitor_id=monitor.id,
            scheduled_at=sched,
            completed_at=sched,
            status="FAILED",
            failure_code="CONNECTION_ERROR",
        )
        db_session.add(exc)
        db_session.flush()
        evaluate_execution(db_session, execution=exc, monitor=monitor)

    # Succeeded execution
    success_exec = Execution(
        monitor_id=monitor.id,
        scheduled_at=now + timedelta(minutes=5),
        completed_at=now + timedelta(minutes=5),
        status="SUCCEEDED",
        status_code=200,
        response_time_ms=50,
    )
    db_session.add(success_exec)
    db_session.flush()

    resolved_incident = evaluate_execution(db_session, execution=success_exec, monitor=monitor)
    assert resolved_incident is not None
    assert resolved_incident.status == "RESOLVED"
    assert resolved_incident.is_active is False
    assert resolved_incident.resolved_at is not None

    # Verify outbox event for resolution
    outbox_resolve = db_session.scalar(
        select(OutboxEvent).where(
            OutboxEvent.aggregate_id == resolved_incident.id,
            OutboxEvent.event_type == "INCIDENT_RESOLVED",
        )
    )
    assert outbox_resolve is not None
    assert outbox_resolve.status == "PENDING"


# ============================================================================
# Defect 2: WORKER_LOST executions must not create customer incidents
# ============================================================================

def test_three_consecutive_worker_lost_executions_do_not_open_incident(
    db_session: Session,
    monitor: Monitor,
):
    """Executions marked WORKER_LOST represent infrastructure failures, not endpoint failures.
    Multiple consecutive WORKER_LOST events must never open an incident or emit an outbox event.
    """
    now = datetime.now(UTC)
    for i in range(monitor.failure_threshold):
        sched = now + timedelta(minutes=i)
        exc = Execution(
            monitor_id=monitor.id,
            scheduled_at=sched,
            completed_at=sched,
            status="FAILED",
            failure_code="WORKER_LOST",
        )
        db_session.add(exc)
        db_session.flush()
        incident = evaluate_execution(db_session, execution=exc, monitor=monitor)
        assert incident is None

    # Verify no incident was opened in the database
    db_incident = db_session.scalar(select(Incident).where(Incident.monitor_id == monitor.id))
    assert db_incident is None

    # Verify no outbox event was generated
    outbox_event = db_session.scalar(select(OutboxEvent).where(OutboxEvent.event_type == "INCIDENT_OPENED"))
    assert outbox_event is None


def test_worker_lost_does_not_increment_endpoint_failure_threshold(
    db_session: Session,
    monitor: Monitor,
):
    """WORKER_LOST must not count towards the endpoint failure threshold.
    Two genuine failures + one WORKER_LOST must NOT open an incident on threshold=3.
    Only when the third genuine failure occurs should the incident open.
    """
    now = datetime.now(UTC)

    # 1. First genuine failure (HTTP_500)
    exec1 = Execution(
        monitor_id=monitor.id,
        scheduled_at=now,
        completed_at=now,
        status="FAILED",
        failure_code="HTTP_500",
    )
    db_session.add(exec1)
    db_session.flush()
    assert evaluate_execution(db_session, execution=exec1, monitor=monitor) is None

    # 2. Worker loss occurs (WORKER_LOST) - must not increment endpoint failure count
    exec_lost = Execution(
        monitor_id=monitor.id,
        scheduled_at=now + timedelta(minutes=1),
        completed_at=now + timedelta(minutes=1),
        status="FAILED",
        failure_code="WORKER_LOST",
    )
    db_session.add(exec_lost)
    db_session.flush()
    assert evaluate_execution(db_session, execution=exec_lost, monitor=monitor) is None

    # 3. Second genuine failure (HTTP_500) - count is only 2, so should NOT open incident yet
    exec2 = Execution(
        monitor_id=monitor.id,
        scheduled_at=now + timedelta(minutes=2),
        completed_at=now + timedelta(minutes=2),
        status="FAILED",
        failure_code="HTTP_500",
    )
    db_session.add(exec2)
    db_session.flush()
    incident_after_2_genuine = evaluate_execution(db_session, execution=exec2, monitor=monitor)
    assert incident_after_2_genuine is None
    assert db_session.scalar(select(Incident).where(Incident.monitor_id == monitor.id)) is None

    # 4. Third genuine failure (HTTP_500) - threshold=3 reached, opens incident!
    exec3 = Execution(
        monitor_id=monitor.id,
        scheduled_at=now + timedelta(minutes=3),
        completed_at=now + timedelta(minutes=3),
        status="FAILED",
        failure_code="HTTP_500",
    )
    db_session.add(exec3)
    db_session.flush()
    incident_after_3_genuine = evaluate_execution(db_session, execution=exec3, monitor=monitor)
    assert incident_after_3_genuine is not None
    assert incident_after_3_genuine.status == "OPEN"
    assert incident_after_3_genuine.is_active is True
    assert incident_after_3_genuine.failure_code == "HTTP_500"


def test_three_genuine_endpoint_failures_open_incident(
    db_session: Session,
    monitor: Monitor,
):
    """Three genuine endpoint failures (HTTP_500, TIMEOUT, CONNECTION_ERROR) open an incident."""
    now = datetime.now(UTC)
    failure_codes = ["HTTP_500", "TIMEOUT", "CONNECTION_ERROR"]

    incident = None
    for i, code in enumerate(failure_codes):
        sched = now + timedelta(minutes=i)
        exc = Execution(
            monitor_id=monitor.id,
            scheduled_at=sched,
            completed_at=sched,
            status="FAILED",
            failure_code=code,
        )
        db_session.add(exc)
        db_session.flush()
        incident = evaluate_execution(db_session, execution=exc, monitor=monitor)

    assert incident is not None
    assert incident.status == "OPEN"
    assert incident.is_active is True
    assert incident.failure_code == "CONNECTION_ERROR"

    outbox = db_session.scalar(
        select(OutboxEvent).where(
            OutboxEvent.aggregate_id == incident.id,
            OutboxEvent.event_type == "INCIDENT_OPENED",
        )
    )
    assert outbox is not None
    assert outbox.status == "PENDING"


def test_genuine_successful_probe_follows_existing_recovery_policy(
    db_session: Session,
    monitor: Monitor,
):
    """A genuine successful probe resolves an active incident and emits INCIDENT_RESOLVED outbox event,
    even if an intermediate WORKER_LOST occurred while the incident was open.
    """
    now = datetime.now(UTC)

    # Open incident with 3 genuine failures
    for i in range(monitor.failure_threshold):
        sched = now + timedelta(minutes=i)
        exc = Execution(
            monitor_id=monitor.id,
            scheduled_at=sched,
            completed_at=sched,
            status="FAILED",
            failure_code="HTTP_503",
        )
        db_session.add(exc)
        db_session.flush()
        evaluate_execution(db_session, execution=exc, monitor=monitor)

    active_inc = db_session.scalar(
        select(Incident).where(
            Incident.monitor_id == monitor.id,
            Incident.is_active.is_(True),
        )
    )
    assert active_inc is not None

    # An intermediate WORKER_LOST occurs while incident is open - incident remains OPEN
    lost_exec = Execution(
        monitor_id=monitor.id,
        scheduled_at=now + timedelta(minutes=5),
        completed_at=now + timedelta(minutes=5),
        status="FAILED",
        failure_code="WORKER_LOST",
    )
    db_session.add(lost_exec)
    db_session.flush()
    res_incident = evaluate_execution(db_session, execution=lost_exec, monitor=monitor)
    assert res_incident is not None
    assert res_incident.is_active is True
    assert res_incident.status == "OPEN"

    # Now a genuine successful probe occurs
    success_exec = Execution(
        monitor_id=monitor.id,
        scheduled_at=now + timedelta(minutes=6),
        completed_at=now + timedelta(minutes=6),
        status="SUCCEEDED",
        status_code=200,
        response_time_ms=75,
    )
    db_session.add(success_exec)
    db_session.flush()
    resolved_incident = evaluate_execution(db_session, execution=success_exec, monitor=monitor)

    assert resolved_incident is not None
    assert resolved_incident.status == "RESOLVED"
    assert resolved_incident.is_active is False
    assert resolved_incident.resolved_at is not None

    # Verify resolution outbox event
    outbox_resolve = db_session.scalar(
        select(OutboxEvent).where(
            OutboxEvent.aggregate_id == resolved_incident.id,
            OutboxEvent.event_type == "INCIDENT_RESOLVED",
        )
    )
    assert outbox_resolve is not None
    assert outbox_resolve.status == "PENDING"


def test_worker_autoflush_false_opens_incident_on_third_failure_and_recovers(
    db_engine, monkeypatch
):
    """Production SessionLocal uses autoflush=False.

    Reproduces the live failure where execute_monitor updated execution.status in
    memory without flushing before evaluate_execution(), causing failure #3 on a
    failure_threshold=3 monitor to miss opening an incident until failure #4.
    """
    ProductionSession = sessionmaker(
        bind=db_engine,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )
    monkeypatch.setattr(tasks, "SessionLocal", ProductionSession)

    with ProductionSession() as setup_db:
        ws = Workspace(name="Autoflush False WS")
        setup_db.add(ws)
        setup_db.flush()
        mon = Monitor(
            workspace_id=ws.id,
            name="Autoflush Monitor",
            url="https://example.com/probe",
            failure_threshold=3,
            interval_seconds=60,
            timeout_seconds=10,
            expected_status_code=200,
        )
        setup_db.add(mon)
        setup_db.commit()
        mon_id = mon.id

    base_time = datetime.now(UTC)
    observations = iter([
        ExecutionObservation("FAILED", 500, 120, 64, "ASSERTION_FAILURE"),
        ExecutionObservation("FAILED", 500, 110, 64, "ASSERTION_FAILURE"),
        ExecutionObservation("FAILED", 500, 105, 64, "ASSERTION_FAILURE"),
        ExecutionObservation("FAILED", 500, 100, 64, "ASSERTION_FAILURE"),
        ExecutionObservation("SUCCEEDED", 200, 90, 64, None),
        ExecutionObservation("SUCCEEDED", 200, 85, 64, None),
    ])

    async def scripted_http(**kwargs):
        return next(observations)

    monkeypatch.setattr(tasks, "run_http_check", scripted_http)

    for step in range(6):
        with ProductionSession() as queue_db:
            locked_mon = queue_db.get(Monitor, mon_id)
            assert locked_mon is not None
            token = f"lease-af-{step}"
            locked_mon.lease_token = token
            queued = Execution(
                monitor_id=mon_id,
                scheduled_at=base_time + timedelta(minutes=step),
                status="QUEUED",
                config_version=1,
                lifecycle_version=1,
                lease_token=token,
            )
            queue_db.add(queued)
            queue_db.commit()
            exec_id = queued.id

        tasks.execute_monitor.run(str(exec_id))

        with ProductionSession() as verify_db:
            incidents = list(
                verify_db.scalars(
                    select(Incident)
                    .where(Incident.monitor_id == mon_id)
                    .order_by(Incident.opened_at)
                )
            )
            opened_events = list(
                verify_db.scalars(
                    select(OutboxEvent).where(OutboxEvent.event_type == "INCIDENT_OPENED")
                )
            )
            resolved_events = list(
                verify_db.scalars(
                    select(OutboxEvent).where(OutboxEvent.event_type == "INCIDENT_RESOLVED")
                )
            )

            if step < 2:
                assert incidents == []
                assert opened_events == []
            elif step in (2, 3):
                assert len(incidents) == 1
                assert incidents[0].monitor_id == mon_id
                assert incidents[0].status == "OPEN"
                assert incidents[0].is_active is True
                assert incidents[0].failure_code == "ASSERTION_FAILURE"
                assert len(opened_events) == 1
                assert opened_events[0].aggregate_id == incidents[0].id
                assert resolved_events == []
            else:
                assert len(incidents) == 1
                assert incidents[0].status == "RESOLVED"
                assert incidents[0].is_active is False
                assert incidents[0].resolution_reason == "ENDPOINT_RECOVERED"
                assert len(opened_events) == 1
                assert len(resolved_events) == 1
                assert resolved_events[0].aggregate_id == incidents[0].id


def test_direct_evaluate_execution_with_autoflush_false_without_manual_flush(
    db_engine,
):
    """Calling evaluate_execution directly under autoflush=False sees in-session status updates."""
    ProductionSession = sessionmaker(
        bind=db_engine,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )
    now = datetime.now(UTC)

    with ProductionSession() as setup_db:
        ws = Workspace(name="Direct Autoflush WS")
        setup_db.add(ws)
        setup_db.flush()
        mon = Monitor(
            workspace_id=ws.id,
            name="Direct Evaluator Monitor",
            url="https://example.com/health",
            failure_threshold=3,
            interval_seconds=60,
        )
        setup_db.add(mon)
        setup_db.flush()

        for i in range(2):
            setup_db.add(
                Execution(
                    monitor_id=mon.id,
                    scheduled_at=now + timedelta(minutes=i),
                    completed_at=now + timedelta(minutes=i),
                    status="FAILED",
                    status_code=500,
                    failure_code="ASSERTION_FAILURE",
                )
            )
        third = Execution(
            monitor_id=mon.id,
            scheduled_at=now + timedelta(minutes=2),
            status="RUNNING",
        )
        setup_db.add(third)
        setup_db.commit()
        mon_id = mon.id
        third_id = third.id

    with ProductionSession() as eval_db:
        eval_mon = eval_db.get(Monitor, mon_id)
        eval_third = eval_db.get(Execution, third_id)
        assert eval_mon is not None and eval_third is not None

        # Mutate in-memory WITHOUT calling eval_db.flush() in the test.
        eval_third.status = "FAILED"
        eval_third.status_code = 500
        eval_third.completed_at = now + timedelta(minutes=2)
        eval_third.failure_code = "ASSERTION_FAILURE"

        incident = evaluate_execution(eval_db, execution=eval_third, monitor=eval_mon)
        assert eval_db.in_transaction()
        assert incident is not None
        assert incident.status == "OPEN"
        assert incident.monitor_id == mon_id
        eval_db.commit()
