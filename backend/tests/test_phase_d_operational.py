"""Phase D operational integration & reliability suite running on PostgreSQL (port 5434)."""

from __future__ import annotations

import concurrent.futures
import logging
import threading
import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

import kombu.exceptions
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text
from sqlalchemy.orm import sessionmaker

from app.core import health as health_mod
from app.db.session import get_db
from app.events.dispatcher import (
    ClaimedOutboxEvent,
    _release_claims,
    dispatch_pending_events,
    recover_stale_outbox_events,
)
from app.execution.engine import ExecutionObservation
from app.main import app
from app.models.monitor import (
    Execution,
    ExecutionAttempt,
    Incident,
    Monitor,
    OutboxEvent,
)
from app.models.workspace import Workspace
from app.scheduler.service import claim_due_monitors
from app.workers import tasks
from app.workers.celery_app import celery_app


def _make_workspace_monitor(
    db,
    *,
    name: str = "Phase D Target",
    interval_seconds: int = 60,
    next_check_at: datetime | None = None,
    is_active: bool = True,
) -> tuple[Workspace, Monitor]:
    ws = Workspace(name=f"WS-{uuid.uuid4().hex[:8]}")
    db.add(ws)
    db.flush()
    mon = Monitor(
        workspace_id=ws.id,
        name=name,
        url="https://example.com/",
        method="GET",
        interval_seconds=interval_seconds,
        timeout_seconds=5,
        expected_status_code=200,
        failure_threshold=3,
        is_active=is_active,
        next_check_at=next_check_at or datetime.now(UTC) - timedelta(seconds=5),
    )
    db.add(mon)
    db.commit()
    db.refresh(mon)
    return ws, mon


def test_celery_task_and_beat_registry_complete():
    """Stage A.2: All worker, scheduler, recovery, outbox, and ML tasks register without circular import."""
    celery_app.loader.import_default_modules()
    expected = {
        "api_monitor.scheduler_tick",
        "api_monitor.recover_stale_outbox_events",
        "api_monitor.execute_monitor",
        "api_monitor.recover_stale_executions",
        "api_monitor.train_monitor_anomaly",
        "api_monitor.train_anomaly_models",
        "api_monitor.send_incident_notification",
    }
    missing = expected - set(celery_app.tasks.keys())
    assert not missing, f"Unregistered Celery tasks: {missing}"

    for entry in celery_app.conf.beat_schedule.values():
        assert entry["task"] in celery_app.tasks


def test_concurrent_schedulers_claim_disjoint_monitors(db_engine):
    """Stage D.1 / D.5: Concurrent PostgreSQL schedulers using SKIP LOCKED never double-claim."""
    SessionMaker = sessionmaker(bind=db_engine, expire_on_commit=False)
    now = datetime.now(UTC)
    due_ids: set[uuid.UUID] = set()

    with SessionMaker() as init_db:
        ws = Workspace(name="Concurrent Scheduler WS")
        init_db.add(ws)
        init_db.flush()
        for idx in range(4):
            mon = Monitor(
                workspace_id=ws.id,
                name=f"Due-{idx}",
                url="https://example.com/",
                interval_seconds=60,
                timeout_seconds=5,
                expected_status_code=200,
                is_active=True,
                next_check_at=now - timedelta(seconds=10 + idx),
            )
            init_db.add(mon)
            init_db.flush()
            due_ids.add(mon.id)
        init_db.commit()

    def run_claim(name: str):
        with SessionMaker() as s:
            claimed = claim_due_monitors(s, scheduler_id=name, limit=10)
            s.commit()
            return [(e.monitor_id, e.id, e.lease_token) for e in claimed]

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(run_claim, "sched-a")
        f2 = pool.submit(run_claim, "sched-b")
        res1, res2 = f1.result(), f2.result()

    claimed_mons_1 = {r[0] for r in res1}
    claimed_mons_2 = {r[0] for r in res2}
    assert claimed_mons_1.isdisjoint(claimed_mons_2)
    assert claimed_mons_1 | claimed_mons_2 == due_ids

    with SessionMaker() as verify_db:
        outbox_count = verify_db.scalar(
            select(func.count(OutboxEvent.id)).where(
                OutboxEvent.event_type == "EXECUTION_QUEUED"
            )
        )
        assert outbox_count == 4


def test_duplicate_task_delivery_executes_once_on_postgresql(db_engine, monkeypatch):
    """Stage D.2: Repeated at-least-once delivery of the same execution_id runs only once."""
    SessionMaker = sessionmaker(bind=db_engine, expire_on_commit=False)
    monkeypatch.setattr(tasks, "SessionLocal", SessionMaker)

    with SessionMaker() as db:
        _ = _make_workspace_monitor(db)
        executed = claim_due_monitors(db, scheduler_id="sched-dup")
        db.commit()
        exec_id = str(executed[0].id)

    http_calls = 0

    async def fake_http(**kwargs):
        nonlocal http_calls
        http_calls += 1
        return ExecutionObservation("SUCCEEDED", 200, 44, 512, None)

    monkeypatch.setattr(tasks, "run_http_check", fake_http)

    tasks.execute_monitor.run(exec_id)
    tasks.execute_monitor.run(exec_id)

    assert http_calls == 1
    with SessionMaker() as verify_db:
        attempts = list(
            verify_db.scalars(
                select(ExecutionAttempt).where(
                    ExecutionAttempt.execution_id == uuid.UUID(exec_id)
                )
            )
        )
        assert len(attempts) == 1
        assert attempts[0].status == "SUCCEEDED"


def test_late_worker_fenced_after_stale_recovery_and_reclaim(db_engine, monkeypatch):
    """Stage D.3 / D.4: Stale QUEUED & RUNNING recovery marks WORKER_LOST, releases lease,
    and fences a slow returning worker without corrupting recovered or newer state."""
    SessionMaker = sessionmaker(bind=db_engine, expire_on_commit=False)
    monkeypatch.setattr(tasks, "SessionLocal", SessionMaker)
    now = datetime.now(UTC)

    with SessionMaker() as db:
        ws, mon_running = _make_workspace_monitor(db, name="Interrupted Worker Mon")
        execs = claim_due_monitors(db, scheduler_id="sched-1")
        running_exec_id = execs[0].id

        mon_queued = Monitor(
            workspace_id=ws.id,
            name="Stale Queued Mon",
            url="https://example.com/",
            interval_seconds=60,
            timeout_seconds=5,
            expected_status_code=200,
            is_active=True,
            next_check_at=now - timedelta(minutes=10),
        )
        db.add(mon_queued)
        db.flush()
        stale_q_exec = Execution(
            monitor_id=mon_queued.id,
            scheduled_at=now - timedelta(minutes=10),
            status="QUEUED",
            config_version=1,
            lifecycle_version=1,
            lease_token="lease-stale-q",
        )
        mon_queued.lease_token = "lease-stale-q"
        mon_queued.lease_expires_at = now - timedelta(minutes=5)
        db.add(stale_q_exec)
        db.commit()
        queued_exec_id = stale_q_exec.id

    entered_http = threading.Event()
    proceed_http = threading.Event()

    async def blocking_http(**kwargs):
        # Verify Stage G: zero open PostgreSQL write/idle-in-tx lock during HTTP I/O
        with SessionMaker() as probe_db:
            idle_in_tx = probe_db.scalar(
                text(
                    "SELECT count(*) FROM pg_stat_activity "
                    "WHERE datname = current_database() AND state = 'idle in transaction'"
                )
            )
            assert idle_in_tx == 0
        entered_http.set()
        proceed_http.wait(timeout=5.0)
        return ExecutionObservation("SUCCEEDED", 200, 75, 256, None)

    monkeypatch.setattr(tasks, "run_http_check", blocking_http)

    worker_thread = threading.Thread(
        target=lambda: tasks.execute_monitor.run(str(running_exec_id)),
        daemon=True,
    )
    worker_thread.start()
    assert entered_http.wait(timeout=5.0)

    # Simulate timeout aging while worker hangs mid-probe
    with SessionMaker() as age_db:
        attempt = age_db.scalar(
            select(ExecutionAttempt).where(
                ExecutionAttempt.execution_id == running_exec_id
            )
        )
        assert attempt is not None
        attempt.started_at = now - timedelta(minutes=15)
        age_db.commit()

    recovered_count = tasks.recover_stale_executions()
    assert recovered_count == 2

    # Unblock the late worker; recovery fence must reject its late SUCCEEDED result
    proceed_http.set()
    worker_thread.join(timeout=5.0)

    with SessionMaker() as check_db:
        r_exec = check_db.get(Execution, running_exec_id)
        q_exec = check_db.get(Execution, queued_exec_id)
        assert r_exec is not None and r_exec.status == "FAILED"
        assert r_exec.failure_code == "WORKER_LOST"
        assert q_exec is not None and q_exec.status == "FAILED"
        assert q_exec.failure_code == "WORKER_LOST"
        assert (
            check_db.scalar(
                select(func.count(Incident.id)).where(
                    Incident.monitor_id == mon_running.id
                )
            )
            == 0
        )


def test_outbox_broker_outage_reverts_and_retry_refreshes_published_at(
    db_engine, monkeypatch
):
    """Stage E.2 / E.3: Broker outage reverts outbox claims cleanly; notification retry
    refreshes published_at to avoid duplicate recovery while exhaustion fails safely."""
    SessionMaker = sessionmaker(bind=db_engine, expire_on_commit=False)
    monkeypatch.setattr(tasks, "SessionLocal", SessionMaker)
    with SessionMaker() as db:
        ws, mon = _make_workspace_monitor(db)
        ws.notification_email = "alerts@example.test"
        db.commit()

        inc = Incident(
            monitor_id=mon.id,
            status="OPEN",
            is_active=True,
            failure_code="TIMEOUT",
            config_version=1,
        )
        db.add(inc)
        db.flush()
        ev = OutboxEvent(event_type="INCIDENT_OPENED", aggregate_id=inc.id)
        db.add(ev)
        db.commit()
        ev_id = ev.id

    # 1. Broker failure reverts claim to PENDING
    monkeypatch.setattr(
        "app.events.dispatcher.notifications_configured", lambda: True
    )
    monkeypatch.setattr(
        "app.events.dispatcher.send_incident_notification.delay",
        Mock(side_effect=ConnectionError("redis://user:supersecret@broker:6379 down")),
    )
    with SessionMaker() as db:
        published = dispatch_pending_events(db)
        assert published == 0
        reverted = db.get(OutboxEvent, ev_id)
        assert reverted is not None
        assert reverted.status == "PENDING"
        assert reverted.claim_token is None
        assert reverted.claimed_at is None

    # 2. Simulate first SMTP failure returning to PUBLISHED with fresh published_at
    monkeypatch.setattr(tasks, "notifications_configured", lambda: True)
    monkeypatch.setattr(
        tasks,
        "send_incident_email",
        Mock(side_effect=RuntimeError("smtp://bot:topsecretpassword@mail:587 refused")),
    )
    with SessionMaker() as db:
        ev = db.get(OutboxEvent, ev_id)
        assert ev is not None
        ev.status = "PUBLISHED"
        ev.published_at = datetime.now(UTC) - timedelta(minutes=10)
        db.commit()

    monkeypatch.setattr(
        tasks.send_incident_notification,
        "retry",
        Mock(side_effect=RuntimeError("CELERY_RETRY")),
    )
    with pytest.raises(RuntimeError, match="CELERY_RETRY"):
        tasks.send_incident_notification.run(str(ev_id))

    with SessionMaker() as db:
        retried_ev = db.get(OutboxEvent, ev_id)
        assert retried_ev is not None
        assert retried_ev.status == "PUBLISHED"
        assert retried_ev.retry_count == 1
        assert "topsecretpassword" not in (retried_ev.last_error or "")
        assert "[REDACTED]" in (retried_ev.last_error or "")
        # Freshly refreshed published_at prevents premature recovery reset during backoff
        assert recover_stale_outbox_events(db, stale_timeout_seconds=300) == 0


def test_health_endpoints_distinguish_liveness_readiness_and_degraded_pipeline(
    db_engine, monkeypatch
):
    """Stage F / Phase F.3: Public /health & /health/ready remain lightweight without
    exposing internal worker/queue/outbox metrics; authenticated /health/details returns full ops."""
    SessionMaker = sessionmaker(bind=db_engine, expire_on_commit=False)

    def override_get_db():
        with SessionMaker() as s:
            yield s

    app.dependency_overrides[get_db] = override_get_db
    health_mod.reset_health_cache()
    try:
        # 1. With Redis offline, /health returns degraded and /health/ready returns 503
        monkeypatch.setattr(
            health_mod, "_probe_redis", lambda url, timeout_seconds=0.75: "unavailable"
        )
        with TestClient(app) as client:
            live = client.get("/health/live")
            assert live.status_code == 200
            assert live.json() == {"status": "alive"}

            ready_down = client.get("/health/ready")
            assert ready_down.status_code == 503
            assert ready_down.json()["ready"] is False

            health_deg = client.get("/health")
            assert health_deg.status_code == 200
            body = health_deg.json()
            assert body["status"] == "degraded"
            assert body["dependencies"]["postgresql"] == "connected"
            assert body["dependencies"]["redis"] == "unavailable"
            assert body["pipeline_status"] == "degraded"
            assert "workers_online" not in body
            assert "pipeline" not in body
            serialized = str(body).lower()
            assert "postgres@" not in serialized
            assert "redis://" not in serialized

            # 2. When Redis and worker are online, /health/ready reports healthy & ready
            health_mod.reset_health_cache()
            monkeypatch.setattr(
                health_mod, "_probe_redis", lambda url, timeout_seconds=0.75: "connected"
            )
            monkeypatch.setattr(
                health_mod,
                "_probe_celery_workers",
                lambda timeout_seconds=0.75: ("online", 1),
            )
            ready_ok = client.get("/health/ready")
            assert ready_ok.status_code == 200
            assert ready_ok.json()["status"] == "healthy"
            assert ready_ok.json()["dependencies"]["celery_workers"] == "online"
    finally:
        health_mod.reset_health_cache()
        app.dependency_overrides.clear()


# ============================================================================
# Phase D.2: Outbox Broker-Outage Short-Circuit & Fenced Bulk-Release Tests
# ============================================================================


def test_outbox_outage_short_circuits_batch_preserves_published_and_skipped(
    db_engine, monkeypatch, caplog
):
    """PostgreSQL integration + mocked broker test:
    - Event 1 (EXECUTION_QUEUED) publishes -> remains PUBLISHED.
    - Event 2 (INCIDENT_OPENED while unconfigured) skips -> remains SKIPPED.
    - Event 3 encounters kombu OperationalError -> batch stops immediately.
    - Event 3 + unattempted Events 4, 5 release their claims for later dispatch.
    """
    SessionMaker = sessionmaker(bind=db_engine, expire_on_commit=False)
    now = datetime.now(UTC)

    with SessionMaker() as db:
        _, mon = _make_workspace_monitor(db)
        inc = Incident(
            monitor_id=mon.id,
            status="OPEN",
            is_active=True,
            failure_code="TIMEOUT",
            config_version=1,
        )
        db.add(inc)
        db.flush()

        ev1 = OutboxEvent(
            event_type="EXECUTION_QUEUED",
            aggregate_id=uuid.uuid4(),
            created_at=now - timedelta(seconds=50),
        )
        ev2 = OutboxEvent(
            event_type="INCIDENT_OPENED",
            aggregate_id=inc.id,
            created_at=now - timedelta(seconds=40),
        )
        ev3 = OutboxEvent(
            event_type="EXECUTION_QUEUED",
            aggregate_id=uuid.uuid4(),
            created_at=now - timedelta(seconds=30),
        )
        ev4 = OutboxEvent(
            event_type="EXECUTION_QUEUED",
            aggregate_id=uuid.uuid4(),
            created_at=now - timedelta(seconds=20),
        )
        ev5 = OutboxEvent(
            event_type="EXECUTION_QUEUED",
            aggregate_id=uuid.uuid4(),
            created_at=now - timedelta(seconds=10),
        )
        db.add_all([ev1, ev2, ev3, ev4, ev5])
        db.commit()
        ids = [ev1.id, ev2.id, ev3.id, ev4.id, ev5.id]

    delay_calls: list[str] = []

    def flaky_delay(exec_id: str) -> None:
        delay_calls.append(exec_id)
        if len(delay_calls) >= 2:
            raise kombu.exceptions.OperationalError(
                "Error 10061 connecting to redis://:secret@127.0.0.1:6379/0."
            )

    monkeypatch.setattr("app.events.dispatcher.notifications_configured", lambda: False)
    monkeypatch.setattr("app.events.dispatcher.execute_monitor.delay", flaky_delay)

    with caplog.at_level(logging.WARNING, logger="app.events.dispatcher"), SessionMaker() as db:
        published_count = dispatch_pending_events(db)

    assert published_count == 1
    assert len(delay_calls) == 2  # ev1 succeeded, ev3 failed; ev4 & ev5 NOT attempted
    assert any("short-circuiting batch" in rec.message for rec in caplog.records)
    assert all("secret" not in rec.message for rec in caplog.records)

    with SessionMaker() as db:
        states = [db.get(OutboxEvent, eid) for eid in ids]
        assert states[0].status == "PUBLISHED" and states[0].published_at is not None
        assert states[1].status == "SKIPPED" and states[1].claim_token is None
        for pending_ev in states[2:]:
            assert pending_ev.status == "PENDING"
            assert pending_ev.claimed_at is None
            assert pending_ev.claim_token is None

    # Subsequent tick publishes remaining 3 previously released events
    recovered_calls: list[str] = []
    monkeypatch.setattr(
        "app.events.dispatcher.execute_monitor.delay",
        lambda exec_id: recovered_calls.append(exec_id),
    )
    with SessionMaker() as db:
        rep_count = dispatch_pending_events(db)

    assert rep_count == 3
    assert len(recovered_calls) == 3
    with SessionMaker() as db:
        for eid in ids[2:]:
            ev = db.get(OutboxEvent, eid)
            assert ev.status == "PUBLISHED"


def test_release_claims_fenced_against_stale_claim_token(db_engine):
    """PostgreSQL integration test: stale claim_token cannot release another dispatcher's claim."""
    SessionMaker = sessionmaker(bind=db_engine, expire_on_commit=False)

    with SessionMaker() as db:
        ev = OutboxEvent(
            event_type="EXECUTION_QUEUED",
            aggregate_id=uuid.uuid4(),
            status="PENDING",
            claimed_at=datetime.now(UTC),
            claim_token="claim-owner-B",
        )
        db.add(ev)
        db.commit()
        ev_id = ev.id

        released = _release_claims(
            db,
            [ClaimedOutboxEvent(ev_id, "EXECUTION_QUEUED", ev.aggregate_id, "claim-stale-A")],
        )
        assert released == 0

        still_owned = db.get(OutboxEvent, ev_id)
        assert still_owned is not None
        assert still_owned.claim_token == "claim-owner-B"
        assert still_owned.claimed_at is not None


def test_concurrent_dispatchers_publish_each_event_once(db_engine, monkeypatch):
    """PostgreSQL integration + mocked broker test: concurrent dispatchers publish each row once."""
    SessionMaker = sessionmaker(bind=db_engine, expire_on_commit=False)

    with SessionMaker() as db:
        for idx in range(12):
            db.add(
                OutboxEvent(
                    event_type="EXECUTION_QUEUED",
                    aggregate_id=uuid.uuid4(),
                    created_at=datetime.now(UTC) + timedelta(milliseconds=idx),
                )
            )
        db.commit()

    published_ids: list[str] = []
    lock = threading.Lock()

    def thread_safe_delay(exec_id: str) -> None:
        with lock:
            published_ids.append(exec_id)

    monkeypatch.setattr("app.events.dispatcher.execute_monitor.delay", thread_safe_delay)

    def run_dispatcher() -> int:
        with SessionMaker() as db:
            return dispatch_pending_events(db, limit=12)

    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        counts = [f.result() for f in [pool.submit(run_dispatcher) for _ in range(3)]]

    assert sum(counts) == 12
    assert len(published_ids) == 12
    assert len(set(published_ids)) == 12


def test_outbox_serialization_error_not_mislabeled_as_broker_outage(
    db_engine, monkeypatch, caplog
):
    """PostgreSQL integration + mocked broker test: non-transport failures keep events retryable,
    do not blame Redis availability, and propagate without being swallowed."""
    SessionMaker = sessionmaker(bind=db_engine, expire_on_commit=False)

    with SessionMaker() as db:
        ev1 = OutboxEvent(event_type="EXECUTION_QUEUED", aggregate_id=uuid.uuid4())
        ev2 = OutboxEvent(event_type="EXECUTION_QUEUED", aggregate_id=uuid.uuid4())
        db.add_all([ev1, ev2])
        db.commit()
        ids = [ev1.id, ev2.id]

    monkeypatch.setattr(
        "app.events.dispatcher.execute_monitor.delay",
        Mock(side_effect=kombu.exceptions.EncodeError("cannot JSON-encode payload")),
    )

    with (
        caplog.at_level(logging.ERROR, logger="app.events.dispatcher"),
        SessionMaker() as db,
        pytest.raises(kombu.exceptions.EncodeError),
    ):
        dispatch_pending_events(db)

    assert any("Non-transport publication failure" in rec.message for rec in caplog.records)
    assert all("Broker transport unavailable" not in rec.message for rec in caplog.records)

    with SessionMaker() as db:
        for eid in ids:
            ev = db.get(OutboxEvent, eid)
            assert ev is not None
            assert ev.status == "PENDING"
            assert ev.claimed_at is None
            assert ev.claim_token is None


@pytest.mark.parametrize(
    "exc_factory",
    [
        lambda: FileNotFoundError("Missing TLS CA bundle /etc/ssl/missing.pem"),
        lambda: PermissionError("Permission denied opening local socket/file"),
    ],
)
def test_filesystem_os_errors_not_classified_as_broker_outage(
    db_engine, monkeypatch, caplog, exc_factory
):
    """PostgreSQL integration + mocked broker test: FileNotFoundError and PermissionError
    must NOT be caught as broker outages; prior published/skipped events stay intact,
    remaining batch claims are released, and original exception propagates."""
    SessionMaker = sessionmaker(bind=db_engine, expire_on_commit=False)
    now = datetime.now(UTC)

    with SessionMaker() as db:
        _, mon = _make_workspace_monitor(db)
        inc = Incident(
            monitor_id=mon.id,
            status="OPEN",
            is_active=True,
            failure_code="TIMEOUT",
            config_version=1,
        )
        db.add(inc)
        db.flush()

        ev1 = OutboxEvent(
            event_type="EXECUTION_QUEUED",
            aggregate_id=uuid.uuid4(),
            created_at=now - timedelta(seconds=40),
        )
        ev2 = OutboxEvent(
            event_type="INCIDENT_OPENED",
            aggregate_id=inc.id,
            created_at=now - timedelta(seconds=30),
        )
        ev3 = OutboxEvent(
            event_type="EXECUTION_QUEUED",
            aggregate_id=uuid.uuid4(),
            created_at=now - timedelta(seconds=20),
        )
        ev4 = OutboxEvent(
            event_type="EXECUTION_QUEUED",
            aggregate_id=uuid.uuid4(),
            created_at=now - timedelta(seconds=10),
        )
        db.add_all([ev1, ev2, ev3, ev4])
        db.commit()
        ids = [ev1.id, ev2.id, ev3.id, ev4.id]

    calls = 0

    def fail_on_third(exec_id: str) -> None:
        nonlocal calls
        calls += 1
        if calls >= 2:
            raise exc_factory()

    monkeypatch.setattr("app.events.dispatcher.notifications_configured", lambda: False)
    monkeypatch.setattr("app.events.dispatcher.execute_monitor.delay", fail_on_third)

    expected_type = type(exc_factory())
    with (
        caplog.at_level(logging.WARNING, logger="app.events.dispatcher"),
        SessionMaker() as db,
        pytest.raises(expected_type),
    ):
        dispatch_pending_events(db)

    assert calls == 2  # Batch stopped at failure; ev4 not attempted
    assert any("Non-transport publication failure" in rec.message for rec in caplog.records)
    assert all("Broker transport unavailable" not in rec.message for rec in caplog.records)

    with SessionMaker() as db:
        states = [db.get(OutboxEvent, eid) for eid in ids]
        assert states[0].status == "PUBLISHED"
        assert states[1].status == "SKIPPED"
        for rel in states[2:]:
            assert rel.status == "PENDING"
            assert rel.claimed_at is None
            assert rel.claim_token is None


def test_non_transport_error_logged_before_release_and_preserved_if_release_fails(
    db_engine, monkeypatch, caplog
):
    """PostgreSQL integration + mocked failure test: original publication error is logged
    BEFORE claim release executes, and if _release_claims fails, the original exception
    remains primary with the secondary DB error retained in log and __notes__."""
    import app.events.dispatcher as dispatcher_mod

    SessionMaker = sessionmaker(bind=db_engine, expire_on_commit=False)

    with SessionMaker() as db:
        ev = OutboxEvent(event_type="EXECUTION_QUEUED", aggregate_id=uuid.uuid4())
        db.add(ev)
        db.commit()
        ev_id = ev.id

    observed_log_count_when_releasing = 0
    real_release = dispatcher_mod._release_claims

    def spy_release_then_fail(db, events):
        nonlocal observed_log_count_when_releasing
        observed_log_count_when_releasing = sum(
            1 for r in caplog.records if "Non-transport publication failure" in r.message
        )
        raise RuntimeError("simulated database connection drop during claim release")

    monkeypatch.setattr(
        "app.events.dispatcher.execute_monitor.delay",
        Mock(side_effect=kombu.exceptions.EncodeError("primary serialization error")),
    )
    monkeypatch.setattr("app.events.dispatcher._release_claims", spy_release_then_fail)

    with (
        caplog.at_level(logging.ERROR, logger="app.events.dispatcher"),
        SessionMaker() as db,
        pytest.raises(kombu.exceptions.EncodeError, match="primary serialization error") as exc_info,
    ):
        dispatch_pending_events(db)

    # Original publication failure was logged BEFORE _release_claims ran
    assert observed_log_count_when_releasing == 1
    # Both failures remain diagnosable without hiding the primary EncodeError
    assert any("Claim release failed after non-transport failure" in r.message for r in caplog.records)
    notes = getattr(exc_info.value, "__notes__", [])
    assert any("Secondary claim-release failure" in note for note in notes)
    assert any("RuntimeError" in note for note in notes)

    # Confirm claim was NOT falsely marked released when _release_claims failed
    monkeypatch.setattr("app.events.dispatcher._release_claims", real_release)
    with SessionMaker() as db:
        still_claimed = db.get(OutboxEvent, ev_id)
        assert still_claimed is not None
        assert still_claimed.status == "PENDING"
        assert still_claimed.claim_token is not None


def test_broker_outage_preserves_primary_exception_if_release_fails(
    db_engine, monkeypatch, caplog
):
    """PostgreSQL integration + mocked broker/DB failure test: when a broker transport
    exception occurs and _release_claims raises a secondary error, the original broker
    exception remains primary, the release failure is logged & added to notes, prior
    published/skipped rows stay intact, and un-released rows remain claimed."""
    SessionMaker = sessionmaker(bind=db_engine, expire_on_commit=False)
    now = datetime.now(UTC)

    with SessionMaker() as db:
        _, mon = _make_workspace_monitor(db)
        inc = Incident(
            monitor_id=mon.id,
            status="OPEN",
            is_active=True,
            failure_code="TIMEOUT",
            config_version=1,
        )
        db.add(inc)
        db.flush()

        ev1 = OutboxEvent(
            event_type="EXECUTION_QUEUED",
            aggregate_id=uuid.uuid4(),
            created_at=now - timedelta(seconds=40),
        )
        ev2 = OutboxEvent(
            event_type="INCIDENT_OPENED",
            aggregate_id=inc.id,
            created_at=now - timedelta(seconds=30),
        )
        ev3 = OutboxEvent(
            event_type="EXECUTION_QUEUED",
            aggregate_id=uuid.uuid4(),
            created_at=now - timedelta(seconds=20),
        )
        ev4 = OutboxEvent(
            event_type="EXECUTION_QUEUED",
            aggregate_id=uuid.uuid4(),
            created_at=now - timedelta(seconds=10),
        )
        db.add_all([ev1, ev2, ev3, ev4])
        db.commit()
        ids = [ev1.id, ev2.id, ev3.id, ev4.id]

    calls = 0

    def fail_on_third(exec_id: str) -> None:
        nonlocal calls
        calls += 1
        if calls >= 2:
            raise kombu.exceptions.OperationalError("primary broker outage")

    monkeypatch.setattr("app.events.dispatcher.notifications_configured", lambda: False)
    monkeypatch.setattr("app.events.dispatcher.execute_monitor.delay", fail_on_third)
    monkeypatch.setattr(
        "app.events.dispatcher._release_claims",
        Mock(side_effect=RuntimeError("secondary db release outage")),
    )

    with (
        caplog.at_level(logging.DEBUG, logger="app.events.dispatcher"),
        SessionMaker() as db,
        pytest.raises(
            kombu.exceptions.OperationalError, match="primary broker outage"
        ) as exc_info,
    ):
        dispatch_pending_events(db)

    assert calls == 2
    assert any("Broker transport unavailable" in r.message for r in caplog.records)
    assert any(
        "Claim release failed after broker transport outage" in r.message
        for r in caplog.records
    )
    assert all("Released " not in r.message for r in caplog.records)
    notes = getattr(exc_info.value, "__notes__", [])
    assert any("Secondary claim-release failure" in note for note in notes)
    assert any("secondary db release outage" in note for note in notes)
    assert any("were NOT released" in note for note in notes)

    with SessionMaker() as db:
        states = [db.get(OutboxEvent, eid) for eid in ids]
        assert states[0].status == "PUBLISHED"
        assert states[1].status == "SKIPPED"
        for unrel in states[2:]:
            assert unrel.status == "PENDING"
            assert unrel.claim_token is not None
