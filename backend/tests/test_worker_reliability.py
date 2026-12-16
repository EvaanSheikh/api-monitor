
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

from app.execution.engine import ExecutionObservation
from app.workers import tasks


def test_duplicate_delivery_does_not_run_http_check(monkeypatch):
    """A task that cannot claim an execution must not run the HTTP check."""

    execution_id = str(uuid.uuid4())

    db = Mock()
    db.__enter__ = Mock(return_value=db)
    db.__exit__ = Mock(return_value=False)

    result = Mock()
    result.scalar_one_or_none.return_value = None
    db.execute.return_value = result

    monkeypatch.setattr(tasks, "SessionLocal", lambda: db)

    run_http_check = Mock()
    monkeypatch.setattr(tasks, "run_http_check", run_http_check)

    tasks.execute_monitor.run(execution_id)

    db.rollback.assert_called_once()
    run_http_check.assert_not_called()


def test_successful_execution_persists_result_and_reschedules_monitor(
    monkeypatch,
):
    """A successful check updates the execution, attempt, and schedule."""

    execution_id = uuid.uuid4()
    monitor_id = uuid.uuid4()

    execution = SimpleNamespace(
        id=execution_id,
        monitor_id=monitor_id,
        status="RUNNING",
        completed_at=None,
        status_code=None,
        response_time_ms=None,
        response_size_bytes=None,
        failure_code=None,
    )

    monitor = SimpleNamespace(
        id=monitor_id,
        name="Test monitor",
        url="https://example.com/health",
        method="GET",
        timeout_seconds=10,
        expected_status_code=200,
        interval_seconds=300,
        next_check_at=None,
        lease_owner="worker-1",
        lease_expires_at=datetime.now(UTC),
    )

    db = Mock()
    db.__enter__ = Mock(return_value=db)
    db.__exit__ = Mock(return_value=False)

    claim_result = Mock()
    claim_result.scalar_one_or_none.return_value = monitor_id
    db.execute.return_value = claim_result

    def get_model(model, object_id):
        if model is tasks.Execution:
            return execution
        if model is tasks.Monitor:
            return monitor
        raise AssertionError(f"Unexpected model: {model}")

    db.get.side_effect = get_model
    db.scalars.return_value = []
    db.scalar.return_value = execution_id

    monkeypatch.setattr(tasks, "SessionLocal", lambda: db)

    async def successful_check(**kwargs):
        assert kwargs["url"] == monitor.url
        assert kwargs["method"] == "GET"
        return ExecutionObservation(
            status="SUCCEEDED",
            status_code=200,
            response_time_ms=125,
            response_size_bytes=512,
            failure_code=None,
        )

    monkeypatch.setattr(tasks, "run_http_check", successful_check)

    interval_decision = SimpleNamespace(
        state="HEALTHY",
        reason="Successful check",
        next_interval_seconds=60,
    )
    choose_interval = Mock(return_value=interval_decision)
    monkeypatch.setattr(tasks, "choose_next_interval", choose_interval)

    evaluate = Mock()
    monkeypatch.setattr(tasks, "evaluate_execution", evaluate)

    tasks.execute_monitor.run(str(execution_id))

    assert execution.status == "SUCCEEDED"
    assert execution.status_code == 200
    assert execution.response_time_ms == 125
    assert execution.response_size_bytes == 512
    assert execution.failure_code is None
    assert execution.completed_at is not None

    attempt = db.add.call_args.args[0]
    assert attempt.execution_id == execution_id
    assert attempt.attempt_number == 1
    assert attempt.status == "SUCCEEDED"
    assert attempt.status_code == 200
    assert attempt.response_time_ms == 125
    assert attempt.response_size_bytes == 512
    assert attempt.completed_at is not None

    assert monitor.next_check_at is not None
    assert monitor.lease_owner is None
    assert monitor.lease_expires_at is None

    choose_interval.assert_called_once()
    evaluate.assert_called_once_with(
        db,
        execution=execution,
        monitor=monitor,
    )
    assert db.commit.call_count == 2
    db.rollback.assert_not_called()

def test_stale_execution_recovery_marks_worker_lost(monkeypatch):
    """Abandoned running executions are failed and their leases released."""

    now = datetime.now(UTC)
    execution_id = uuid.uuid4()
    monitor_id = uuid.uuid4()

    execution = SimpleNamespace(
        id=execution_id,
        monitor_id=monitor_id,
        status="RUNNING",
        completed_at=None,
        failure_code=None,
    )

    attempt = SimpleNamespace(
        execution_id=execution_id,
        attempt_number=1,
        status="RUNNING",
        started_at=now - timedelta(minutes=10),
        completed_at=None,
        failure_code=None,
    )

    monitor = SimpleNamespace(
        id=monitor_id,
        timeout_seconds=10,
        interval_seconds=300,
        lease_owner="worker-1",
        lease_expires_at=now,
        next_check_at=None,
    )

    db = Mock()
    db.__enter__ = Mock(return_value=db)
    db.__exit__ = Mock(return_value=False)

    query_result = Mock()
    query_result.all.return_value = [(execution, attempt, monitor)]
    db.execute.return_value = query_result

    monkeypatch.setattr(tasks, "SessionLocal", lambda: db)

    evaluate = Mock()
    monkeypatch.setattr(tasks, "evaluate_execution", evaluate)

    recovered = tasks.recover_stale_executions()

    assert recovered == 1

    assert execution.status == "FAILED"
    assert execution.completed_at is not None
    assert execution.failure_code == "WORKER_LOST"

    assert attempt.status == "FAILED"
    assert attempt.completed_at is not None
    assert attempt.failure_code == "WORKER_LOST"

    assert monitor.lease_owner is None
    assert monitor.lease_expires_at is None
    assert monitor.next_check_at is not None
    assert monitor.next_check_at > now

    evaluate.assert_called_once_with(
        db,
        execution=execution,
        monitor=monitor,
    )
    db.commit.assert_called_once()

def test_worker_does_not_overwrite_recovered_execution(monkeypatch):
    """A late worker result must not overwrite recovery's terminal state."""

    execution_id = uuid.uuid4()
    monitor_id = uuid.uuid4()
    recovered_at = datetime.now(UTC)

    execution = SimpleNamespace(
        id=execution_id,
        monitor_id=monitor_id,
        status="RUNNING",
        completed_at=None,
        status_code=None,
        response_time_ms=None,
        response_size_bytes=None,
        failure_code=None,
    )

    monitor = SimpleNamespace(
        id=monitor_id,
        name="Test monitor",
        url="https://example.com/health",
        method="GET",
        timeout_seconds=10,
        expected_status_code=200,
        interval_seconds=300,
        next_check_at=None,
        lease_owner="worker-1",
        lease_expires_at=recovered_at,
    )

    db = Mock()
    db.__enter__ = Mock(return_value=db)
    db.__exit__ = Mock(return_value=False)

    claim_result = Mock()
    claim_result.scalar_one_or_none.return_value = monitor_id
    db.execute.return_value = claim_result
    db.get.side_effect = lambda model, object_id: (
        execution if model is tasks.Execution
        else monitor if model is tasks.Monitor
        else None
    )
    db.scalars.return_value = []

    # The final status check will find that recovery already changed the
    # execution out of RUNNING.
    db.scalar.return_value = None

    monkeypatch.setattr(tasks, "SessionLocal", lambda: db)

    async def late_success(**kwargs):
        # Simulate recovery completing while the HTTP check was in flight.
        execution.status = "FAILED"
        execution.completed_at = recovered_at
        execution.failure_code = "WORKER_LOST"
        monitor.lease_owner = None
        monitor.lease_expires_at = None

        attempt = db.add.call_args.args[0]
        attempt.status = "FAILED"
        attempt.completed_at = recovered_at
        attempt.failure_code = "WORKER_LOST"

        return ExecutionObservation(
            status="SUCCEEDED",
            status_code=200,
            response_time_ms=100,
            response_size_bytes=256,
            failure_code=None,
        )

    monkeypatch.setattr(tasks, "run_http_check", late_success)

    evaluate = Mock()
    monkeypatch.setattr(tasks, "evaluate_execution", evaluate)

    tasks.execute_monitor.run(str(execution_id))

    # The late success must not replace recovery's result.
    assert execution.status == "FAILED"
    assert execution.failure_code == "WORKER_LOST"
    assert execution.completed_at == recovered_at

    attempt = db.add.call_args.args[0]
    assert attempt.status == "FAILED"
    assert attempt.failure_code == "WORKER_LOST"
    assert attempt.completed_at == recovered_at

    assert monitor.lease_owner is None
    assert monitor.lease_expires_at is None

    # Only the initial attempt creation is committed by this worker.
    assert db.commit.call_count == 1
    db.rollback.assert_called_once()
    evaluate.assert_not_called()

def test_stale_recovery_ignores_fresh_execution(monkeypatch):
    """Recovery must leave a recently started execution untouched."""

    now = datetime.now(UTC)
    execution = SimpleNamespace(
        id=uuid.uuid4(),
        monitor_id=uuid.uuid4(),
        status="RUNNING",
        completed_at=None,
        failure_code=None,
    )
    attempt = SimpleNamespace(
        execution_id=execution.id,
        attempt_number=1,
        status="RUNNING",
        started_at=now - timedelta(seconds=30),
        completed_at=None,
        failure_code=None,
    )
    monitor = SimpleNamespace(
        id=execution.monitor_id,
        timeout_seconds=10,
        interval_seconds=300,
        lease_owner="worker-1",
        lease_expires_at=now + timedelta(minutes=1),
        next_check_at=None,
    )

    db = Mock()
    db.__enter__ = Mock(return_value=db)
    db.__exit__ = Mock(return_value=False)

    result = Mock()
    result.all.return_value = [(execution, attempt, monitor)]
    db.execute.return_value = result

    monkeypatch.setattr(tasks, "SessionLocal", lambda: db)
    evaluate = Mock()
    monkeypatch.setattr(tasks, "evaluate_execution", evaluate)

    recovered = tasks.recover_stale_executions()

    assert recovered == 0
    assert execution.status == "RUNNING"
    assert execution.completed_at is None
    assert execution.failure_code is None
    assert attempt.status == "RUNNING"
    assert attempt.completed_at is None
    assert attempt.failure_code is None
    assert monitor.lease_owner == "worker-1"
    assert monitor.next_check_at is None

    evaluate.assert_not_called()
    db.commit.assert_called_once()


def test_worker_adaptive_check_ignores_stale_or_failed_previous_latency(monkeypatch):
    """Worker adaptive scheduling must not treat a stale or FAILED previous execution
    as a latency baseline for SLOW detection."""
    execution_id = uuid.uuid4()
    monitor_id = uuid.uuid4()
    now = datetime.now(UTC)

    execution = SimpleNamespace(
        id=execution_id,
        monitor_id=monitor_id,
        status="RUNNING",
        completed_at=None,
        status_code=None,
        response_time_ms=None,
        response_size_bytes=None,
        failure_code=None,
    )
    monitor = SimpleNamespace(
        id=monitor_id,
        name="Test monitor",
        url="https://example.com/health",
        method="GET",
        timeout_seconds=10,
        expected_status_code=200,
        interval_seconds=300,
        next_check_at=None,
        lease_owner="worker-1",
        lease_expires_at=now,
    )
    stale_previous = SimpleNamespace(
        status="SUCCEEDED",
        completed_at=now - timedelta(hours=2),
        response_time_ms=20,
    )

    db = Mock()
    db.__enter__ = Mock(return_value=db)
    db.__exit__ = Mock(return_value=False)
    claim_result = Mock()
    claim_result.scalar_one_or_none.return_value = monitor_id
    db.execute.return_value = claim_result
    db.get.side_effect = lambda model, _id: (
        execution if model is tasks.Execution else monitor if model is tasks.Monitor else None
    )
    db.scalars.return_value = [stale_previous]
    db.scalar.return_value = execution_id

    monkeypatch.setattr(tasks, "SessionLocal", lambda: db)

    async def slow_looking_check(**kwargs):
        return ExecutionObservation(
            status="SUCCEEDED",
            status_code=200,
            response_time_ms=100,
            response_size_bytes=256,
            failure_code=None,
        )

    monkeypatch.setattr(tasks, "run_http_check", slow_looking_check)
    monkeypatch.setattr(tasks, "evaluate_execution", Mock())

    tasks.execute_monitor.run(str(execution_id))

    # Stale 20ms baseline must be ignored, so interval stays at base 300s (STABLE), not 30s (SLOW)
    assert monitor.next_check_at is not None
    scheduled_delta = (monitor.next_check_at - now).total_seconds()
    assert scheduled_delta >= 295
