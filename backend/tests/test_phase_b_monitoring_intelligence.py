from __future__ import annotations

import concurrent.futures
import threading
import uuid
from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.adaptive.health import evaluate_monitor_health
from app.core.security import create_access_token, hash_password
from app.db.session import get_db
from app.execution.engine import ExecutionObservation
from app.incidents.service import evaluate_execution
from app.main import app
from app.ml.service import train_monitor_anomaly_snapshot
from app.models.monitor import (
    AnomalySnapshot,
    Execution,
    ExecutionAttempt,
    Incident,
    Monitor,
    OutboxEvent,
)
from app.models.user import User
from app.models.workspace import Workspace, WorkspaceMember
from app.scheduler.service import claim_due_monitors
from app.workers import tasks


@pytest.fixture
def workspace_and_user(db_session: Session) -> tuple[Workspace, User]:
    ws = Workspace(name="Phase B Intelligence Workspace")
    user = User(
        email=f"phaseb-{uuid.uuid4()}@example.com",
        password_hash=hash_password("strongpassword123"),
    )
    db_session.add_all([ws, user])
    db_session.flush()
    db_session.add(WorkspaceMember(workspace_id=ws.id, user_id=user.id, role="owner"))
    db_session.commit()
    return ws, user


@pytest.fixture
def api_client(db_session: Session) -> Generator[TestClient, None, None]:
    def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as client:
        yield client
    app.dependency_overrides.clear()


@pytest.fixture
def monitor(db_session: Session, workspace_and_user: tuple[Workspace, User]) -> Monitor:
    ws, _ = workspace_and_user
    mon = Monitor(
        workspace_id=ws.id,
        name="Primary API",
        url="https://api.example.com/v1/health",
        method="GET",
        interval_seconds=300,
        timeout_seconds=10,
        expected_status_code=200,
        failure_threshold=3,
        is_active=True,
        next_check_at=datetime.now(UTC) - timedelta(seconds=10),
    )
    db_session.add(mon)
    db_session.commit()
    return mon


# ============================================================================
# 1. Configuration-aware telemetry, incident scoping, and pause/resume
# ============================================================================


def test_url_change_invalidates_prior_telemetry_and_analytics_scoping(
    api_client: TestClient,
    db_session: Session,
    workspace_and_user: tuple[Workspace, User],
    monitor: Monitor,
):
    ws, user = workspace_and_user
    headers = {"Authorization": f"Bearer {create_access_token(user.id)}"}
    now = datetime.now(UTC)

    # Record 5 successful executions under config_version=1
    for i in range(5):
        db_session.add(
            Execution(
                monitor_id=monitor.id,
                scheduled_at=now - timedelta(minutes=10 - i),
                completed_at=now - timedelta(minutes=10 - i),
                status="SUCCEEDED",
                status_code=200,
                response_time_ms=80,
                config_version=1,
                lifecycle_version=1,
            )
        )
    db_session.commit()
    train_monitor_anomaly_snapshot(db_session, monitor_id=monitor.id, now=now)

    # Update URL -> material config change increments config_version to 2
    res = api_client.put(
        f"/api/v1/workspaces/{ws.id}/monitors/{monitor.id}",
        json={
            "name": monitor.name,
            "url": "https://api.example.com/v2/health",
            "method": monitor.method,
            "interval_seconds": monitor.interval_seconds,
            "timeout_seconds": monitor.timeout_seconds,
            "expected_status_code": monitor.expected_status_code,
        },
        headers=headers,
    )
    assert res.status_code == 200
    body = res.json()
    assert body["config_version"] == 2
    assert body["health_state"] == "UNKNOWN"
    assert body["health_reason"] == "no_telemetry"

    # Analytics summary & latest execution must exclude obsolete config_version=1
    summary_res = api_client.get(
        f"/api/v1/workspaces/{ws.id}/monitors/{monitor.id}/analytics/summary",
        headers=headers,
    )
    assert summary_res.status_code == 200
    assert summary_res.json()["total_executions"] == 0

    ws_summary_res = api_client.get(
        f"/api/v1/workspaces/{ws.id}/analytics/summary",
        headers=headers,
    )
    assert ws_summary_res.status_code == 200
    assert ws_summary_res.json()["total_executions"] == 0

    latest_res = api_client.get(
        f"/api/v1/workspaces/{ws.id}/monitors/{monitor.id}/executions/latest",
        headers=headers,
    )
    assert latest_res.status_code == 200
    assert latest_res.json() is None

    # Anomaly endpoint must not serve obsolete v1 snapshot
    anomaly_res = api_client.get(
        f"/api/v1/workspaces/{ws.id}/monitors/{monitor.id}/analytics/anomaly",
        headers=headers,
    )
    assert anomaly_res.status_code == 200
    assert anomaly_res.json()["label"] == "INSUFFICIENT_DATA"
    assert anomaly_res.json()["config_version"] == 2


def test_url_change_supersedes_active_incident_without_carrying_over(
    api_client: TestClient,
    db_session: Session,
    workspace_and_user: tuple[Workspace, User],
    monitor: Monitor,
):
    ws, user = workspace_and_user
    headers = {"Authorization": f"Bearer {create_access_token(user.id)}"}
    now = datetime.now(UTC)

    # Open active incident on config_version=1
    for i in range(monitor.failure_threshold):
        exc = Execution(
            monitor_id=monitor.id,
            scheduled_at=now - timedelta(minutes=5 - i),
            completed_at=now - timedelta(minutes=5 - i),
            status="FAILED",
            failure_code="HTTP_500",
            config_version=1,
            lifecycle_version=1,
        )
        db_session.add(exc)
        db_session.flush()
        evaluate_execution(db_session, execution=exc, monitor=monitor)
    db_session.commit()

    old_inc = db_session.scalar(select(Incident).where(Incident.monitor_id == monitor.id))
    assert old_inc is not None
    assert old_inc.is_active is True
    assert old_inc.config_version == 1

    # Change URL -> old incident must be SUPERSEDED with CONFIG_CHANGED, no resolution email
    res = api_client.put(
        f"/api/v1/workspaces/{ws.id}/monitors/{monitor.id}",
        json={
            "name": monitor.name,
            "url": "https://api.example.com/new-endpoint",
            "method": "GET",
            "interval_seconds": 300,
            "timeout_seconds": 10,
            "expected_status_code": 200,
        },
        headers=headers,
    )
    assert res.status_code == 200
    assert res.json()["health_state"] == "UNKNOWN"
    assert res.json()["config_version"] == 2

    db_session.refresh(old_inc)
    assert old_inc.is_active is False
    assert old_inc.status == "SUPERSEDED"
    assert old_inc.resolution_reason == "CONFIG_CHANGED"
    assert old_inc.resolved_at is not None

    resolved_outbox = db_session.scalar(
        select(OutboxEvent).where(
            OutboxEvent.aggregate_id == old_inc.id,
            OutboxEvent.event_type == "INCIDENT_RESOLVED",
        )
    )
    assert resolved_outbox is None

    # Failures on v2 can open a fresh incident tagged with config_version=2
    db_session.refresh(monitor)
    for i in range(monitor.failure_threshold):
        exc_v2 = Execution(
            monitor_id=monitor.id,
            scheduled_at=now + timedelta(minutes=i + 1),
            completed_at=now + timedelta(minutes=i + 1),
            status="FAILED",
            failure_code="TIMEOUT",
            config_version=2,
            lifecycle_version=1,
        )
        db_session.add(exc_v2)
        db_session.flush()
        evaluate_execution(db_session, execution=exc_v2, monitor=monitor)
    db_session.commit()

    new_inc = db_session.scalar(
        select(Incident).where(Incident.monitor_id == monitor.id, Incident.is_active.is_(True))
    )
    assert new_inc is not None
    assert new_inc.id != old_inc.id
    assert new_inc.config_version == 2


@pytest.mark.parametrize(
    "patch_fields",
    [
        {"method": "HEAD"},
        {"timeout_seconds": 25},
        {"expected_status_code": 204},
    ],
)
def test_material_config_changes_increment_config_version(
    api_client: TestClient,
    workspace_and_user: tuple[Workspace, User],
    monitor: Monitor,
    patch_fields: dict,
):
    ws, user = workspace_and_user
    headers = {"Authorization": f"Bearer {create_access_token(user.id)}"}
    payload = {
        "name": monitor.name,
        "url": monitor.url,
        "method": monitor.method,
        "interval_seconds": monitor.interval_seconds,
        "timeout_seconds": monitor.timeout_seconds,
        "expected_status_code": monitor.expected_status_code,
        **patch_fields,
    }
    res = api_client.put(
        f"/api/v1/workspaces/{ws.id}/monitors/{monitor.id}",
        json=payload,
        headers=headers,
    )
    assert res.status_code == 200
    assert res.json()["config_version"] == 2
    assert res.json()["health_state"] == "UNKNOWN"


def test_metadata_and_interval_updates_preserve_config_version_and_telemetry(
    api_client: TestClient,
    db_session: Session,
    workspace_and_user: tuple[Workspace, User],
    monitor: Monitor,
):
    ws, user = workspace_and_user
    headers = {"Authorization": f"Bearer {create_access_token(user.id)}"}
    now = datetime.now(UTC)

    db_session.add(
        Execution(
            monitor_id=monitor.id,
            scheduled_at=now - timedelta(minutes=1),
            completed_at=now - timedelta(minutes=1),
            status="SUCCEEDED",
            status_code=200,
            response_time_ms=95,
            config_version=1,
            lifecycle_version=1,
        )
    )
    db_session.commit()

    res = api_client.put(
        f"/api/v1/workspaces/{ws.id}/monitors/{monitor.id}",
        json={
            "name": "Renamed Primary API",
            "url": monitor.url,
            "method": monitor.method,
            "interval_seconds": 600,
            "timeout_seconds": monitor.timeout_seconds,
            "expected_status_code": monitor.expected_status_code,
        },
        headers=headers,
    )
    assert res.status_code == 200
    body = res.json()
    assert body["config_version"] == 1
    assert body["health_state"] == "OPERATIONAL"
    assert body["adaptive_state"] == "STABLE"


def test_pause_and_resume_lifecycle_behavior(
    api_client: TestClient,
    db_session: Session,
    workspace_and_user: tuple[Workspace, User],
    monitor: Monitor,
):
    ws, user = workspace_and_user
    headers = {"Authorization": f"Bearer {create_access_token(user.id)}"}
    now = datetime.now(UTC)

    # Fresh recent healthy execution
    db_session.add(
        Execution(
            monitor_id=monitor.id,
            scheduled_at=now - timedelta(seconds=30),
            completed_at=now - timedelta(seconds=30),
            status="SUCCEEDED",
            status_code=200,
            response_time_ms=70,
            config_version=1,
            lifecycle_version=1,
        )
    )
    db_session.commit()

    # Pause -> immediately PAUSED regardless of recent telemetry
    pause_res = api_client.post(
        f"/api/v1/workspaces/{ws.id}/monitors/{monitor.id}/pause",
        headers=headers,
    )
    assert pause_res.status_code == 200
    assert pause_res.json()["health_state"] == "PAUSED"
    assert pause_res.json()["is_active"] is False

    # Resume -> advances lifecycle_version while preserving config_version; pre-pause telemetry
    # must NOT appear as fresh OPERATIONAL state
    resume_res = api_client.post(
        f"/api/v1/workspaces/{ws.id}/monitors/{monitor.id}/resume",
        headers=headers,
    )
    assert resume_res.status_code == 200
    body = resume_res.json()
    assert body["is_active"] is True
    assert body["config_version"] == 1
    assert body["lifecycle_version"] == 2
    assert body["health_state"] == "UNKNOWN"
    assert body["health_reason"] == "no_telemetry"

    # Analytics preserves historical uptime for the unchanged config_version
    summary_res = api_client.get(
        f"/api/v1/workspaces/{ws.id}/monitors/{monitor.id}/analytics/summary",
        headers=headers,
    )
    assert summary_res.json()["total_executions"] == 1

    # First post-resume execution (lifecycle_version=2) establishes OPERATIONAL
    db_session.add(
        Execution(
            monitor_id=monitor.id,
            scheduled_at=now + timedelta(seconds=5),
            completed_at=now + timedelta(seconds=5),
            status="SUCCEEDED",
            status_code=200,
            response_time_ms=80,
            config_version=1,
            lifecycle_version=2,
        )
    )
    db_session.commit()

    list_res = api_client.get(f"/api/v1/workspaces/{ws.id}/monitors", headers=headers)
    assert list_res.status_code == 200
    assert list_res.json()[0]["health_state"] == "OPERATIONAL"


def test_old_queued_and_running_executions_after_config_change_are_isolated(
    db_engine,
    db_session: Session,
    monitor: Monitor,
):
    SessionMaker = sessionmaker(bind=db_engine, expire_on_commit=False)
    now = datetime.now(UTC)

    # Queue execution under config_version=1
    exec_queued_v1 = Execution(
        monitor_id=monitor.id,
        scheduled_at=now - timedelta(minutes=2),
        status="QUEUED",
        config_version=1,
        lifecycle_version=1,
        lease_token="lease-v1-queued",
    )
    # Create RUNNING execution already in flight under config_version=1
    exec_running_v1 = Execution(
        monitor_id=monitor.id,
        scheduled_at=now - timedelta(minutes=1),
        status="QUEUED",
        config_version=1,
        lifecycle_version=1,
        lease_token="lease-v1-running",
    )
    db_session.add_all([exec_queued_v1, exec_running_v1])
    monitor.failure_threshold = 1
    monitor.lease_token = "lease-v1-running"
    db_session.commit()

    # 1. Config changes to v2 BEFORE exec_queued_v1 runs -> marked CONFIG_SUPERSEDED, retains v1
    with SessionMaker() as s:
        mon = s.get(Monitor, monitor.id)
        mon.config_version = 2
        mon.url = "https://api.example.com/v2"
        mon.lease_token = "lease-v2"
        s.commit()

    with (
        patch("app.workers.tasks.SessionLocal", SessionMaker),
        patch("app.workers.tasks.run_http_check") as mock_check,
    ):
        tasks.execute_monitor.run(str(exec_queued_v1.id))
        mock_check.assert_not_called()

    with SessionMaker() as s:
        saved_q = s.get(Execution, exec_queued_v1.id)
        mon = s.get(Monitor, monitor.id)
        assert saved_q.config_version == 1
        assert saved_q.status == "FAILED"
        assert saved_q.failure_code == "CONFIG_SUPERSEDED"
        assert mon.lease_token == "lease-v2"

    # 2. Execution started under v1 (same config at claim time), config bumped to v2 during check
    with SessionMaker() as s:
        mon = s.get(Monitor, monitor.id)
        ex = s.get(Execution, exec_running_v1.id)
        ex.config_version = 2
        ex.lease_token = "lease-v2"
        mon.config_version = 2
        mon.lease_token = "lease-v2"
        future_check = now + timedelta(minutes=5)
        mon.next_check_at = future_check
        s.commit()

    in_check = threading.Event()
    proceed = threading.Event()

    async def slow_probe(**kwargs):
        in_check.set()
        proceed.wait(timeout=3.0)
        return ExecutionObservation("FAILED", 500, 120, 0, "ASSERTION_FAILURE")

    def bump_config_mid_flight():
        in_check.wait(timeout=3.0)
        with SessionMaker() as s:
            m = s.get(Monitor, monitor.id)
            m.config_version = 3
            m.url = "https://api.example.com/v3"
            m.lease_token = None
            m.next_check_at = future_check
            s.commit()
        proceed.set()

    t = threading.Thread(target=bump_config_mid_flight)
    t.start()
    with (
        patch("app.workers.tasks.SessionLocal", SessionMaker),
        patch("app.workers.tasks.run_http_check", side_effect=slow_probe),
    ):
        tasks.execute_monitor.run(str(exec_running_v1.id))
    t.join()

    with SessionMaker() as s:
        saved_r = s.get(Execution, exec_running_v1.id)
        mon = s.get(Monitor, monitor.id)
        incidents_v3 = list(
            s.scalars(select(Incident).where(Incident.monitor_id == monitor.id, Incident.config_version == 3))
        )
        assert saved_r.config_version == 2
        assert saved_r.status == "FAILED"
        assert incidents_v3 == []
        assert mon.next_check_at == future_check


# ============================================================================
# 2. Unified backend health-state contract (table-driven + OpenAPI schema)
# ============================================================================


@pytest.mark.parametrize(
    ("is_active", "has_incident", "exec_specs", "expected_health", "expected_adaptive"),
    [
        # PAUSED overrides fresh/failing telemetry and active incident
        (False, True, [("SUCCEEDED", 0, 80)], "PAUSED", "PAUSED"),
        (False, False, [("FAILED", 0, None)], "PAUSED", "PAUSED"),
        # UNKNOWN when empty or NULL completed_at
        (True, False, [], "UNKNOWN", "UNKNOWN"),
        (True, False, [("SUCCEEDED", None, 80)], "UNKNOWN", "UNKNOWN"),
        # STALE overrides recent failure/success semantics once past freshness window
        (True, True, [("FAILED", 700, None)], "STALE", "STALE"),
        (True, False, [("SUCCEEDED", 700, 80)], "STALE", "STALE"),
        # DOWN when active incident exists on fresh failure
        (True, True, [("FAILED", 30, None), ("FAILED", 60, None)], "DOWN", "FAILING"),
        (True, True, [("FAILED", 30, None)], "DOWN", "DEGRADED"),
        # FAILING when >=2 consecutive fresh failures without active incident
        (True, False, [("FAILED", 30, None), ("FAILED", 60, None)], "FAILING", "FAILING"),
        # DEGRADED when single fresh failure without active incident
        (True, False, [("FAILED", 30, None), ("SUCCEEDED", 60, 80)], "DEGRADED", "DEGRADED"),
        # SLOW when fresh SUCCEEDED >= 1.20x fresh prior SUCCEEDED
        (True, False, [("SUCCEEDED", 30, 120), ("SUCCEEDED", 60, 100)], "SLOW", "SLOW"),
        # OPERATIONAL when fresh SUCCEEDED within threshold (even after prior failure)
        (True, False, [("SUCCEEDED", 30, 119), ("SUCCEEDED", 60, 100)], "OPERATIONAL", "STABLE"),
        (True, False, [("SUCCEEDED", 30, 90), ("FAILED", 60, None)], "OPERATIONAL", "STABLE"),
    ],
)
def test_unified_health_state_precedence_table(
    is_active: bool,
    has_incident: bool,
    exec_specs: list[tuple[str, int | None, int | None]],
    expected_health: str,
    expected_adaptive: str,
):
    now = datetime.now(UTC)
    mon = Monitor(
        id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
        name="Evaluator Target",
        url="https://api.example.com/health",
        interval_seconds=300,
        is_active=is_active,
        config_version=1,
        lifecycle_version=1,
    )
    executions = [
        Execution(
            id=uuid.uuid4(),
            monitor_id=mon.id,
            scheduled_at=now - timedelta(seconds=age or 10),
            completed_at=None if age is None else now - timedelta(seconds=age),
            status=status,
            response_time_ms=latency,
            config_version=1,
            lifecycle_version=1,
        )
        for status, age, latency in exec_specs
    ]

    result = evaluate_monitor_health(
        monitor=mon,
        recent_executions=executions,
        has_active_incident=has_incident,
        now=now,
    )
    assert result.health_state == expected_health
    assert result.adaptive_state == expected_adaptive


def test_openapi_schema_advertises_exact_health_state_enum():
    schema = app.openapi()
    monitor_schema = schema["components"]["schemas"]["MonitorResponse"]
    health_prop = monitor_schema["properties"]["health_state"]
    expected = {
        "UNKNOWN",
        "OPERATIONAL",
        "DEGRADED",
        "SLOW",
        "FAILING",
        "DOWN",
        "STALE",
        "PAUSED",
    }
    assert set(health_prop["enum"]) == expected


# ============================================================================
# 3. Scheduler lease fencing and real PostgreSQL concurrency
# ============================================================================


def test_two_schedulers_concurrently_claiming_due_monitors(db_engine, workspace_and_user):
    ws, _ = workspace_and_user
    SessionMaker = sessionmaker(bind=db_engine, expire_on_commit=False)
    now = datetime.now(UTC)

    with SessionMaker() as s:
        for i in range(6):
            s.add(
                Monitor(
                    workspace_id=ws.id,
                    name=f"Concurrent Mon {i}",
                    url=f"https://api.example.com/{i}",
                    interval_seconds=60,
                    is_active=True,
                    next_check_at=now - timedelta(seconds=30),
                )
            )
        s.commit()

    def run_scheduler(scheduler_id: str) -> list[uuid.UUID]:
        with SessionMaker() as s:
            claimed = claim_due_monitors(s, scheduler_id=scheduler_id, limit=10)
            s.commit()
            return [ex.monitor_id for ex in claimed]

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(run_scheduler, "sched-1")
        f2 = pool.submit(run_scheduler, "sched-2")
        m1 = f1.result()
        m2 = f2.result()

    assert set(m1).isdisjoint(set(m2))
    assert len(m1) + len(m2) == 6


def test_slow_execution_overlapping_later_scheduler_claim_cannot_clear_newer_lease(
    db_engine,
    monitor: Monitor,
):
    SessionMaker = sessionmaker(bind=db_engine, expire_on_commit=False)
    now = datetime.now(UTC)

    with SessionMaker() as s:
        mon = s.get(Monitor, monitor.id)
        mon.interval_seconds = 60
        mon.next_check_at = now - timedelta(seconds=10)
        s.commit()

    # Scheduler 1 claims monitor -> Exec 1
    with SessionMaker() as s:
        claimed_1 = claim_due_monitors(s, scheduler_id="sched-1")
        s.commit()
        exec1_id = claimed_1[0].id
        lease1_token = claimed_1[0].lease_token

    in_http = threading.Event()
    allow_finish = threading.Event()

    async def slow_check(**kwargs):
        in_http.set()
        allow_finish.wait(timeout=3.0)
        return ExecutionObservation("SUCCEEDED", 200, 90, 128, None)

    def second_scheduler_reclaim():
        in_http.wait(timeout=3.0)
        # Simulate Exec 1 exceeding the 120s lease and monitor becoming due again
        with SessionMaker() as s:
            mon = s.get(Monitor, monitor.id)
            mon.lease_expires_at = datetime.now(UTC) - timedelta(seconds=5)
            mon.next_check_at = datetime.now(UTC) - timedelta(seconds=1)
            s.commit()

        with SessionMaker() as s:
            claimed_2 = claim_due_monitors(s, scheduler_id="sched-2")
            s.commit()
            assert len(claimed_2) == 1
            assert claimed_2[0].lease_token != lease1_token
        allow_finish.set()

    t = threading.Thread(target=second_scheduler_reclaim)
    t.start()
    with (
        patch("app.workers.tasks.SessionLocal", SessionMaker),
        patch("app.workers.tasks.run_http_check", side_effect=slow_check),
    ):
        tasks.execute_monitor.run(str(exec1_id))
    t.join()

    # Exec 1 saved its result, but MUST NOT overwrite sched-2's active lease or next_check_at
    with SessionMaker() as s:
        mon = s.get(Monitor, monitor.id)
        ex1 = s.get(Execution, exec1_id)
        ex2 = s.scalar(
            select(Execution).where(Execution.monitor_id == monitor.id, Execution.id != exec1_id)
        )
        assert ex1.status == "SUCCEEDED"
        assert ex2 is not None
        assert mon.lease_owner == "sched-2"
        assert mon.lease_token == ex2.lease_token
        assert mon.lease_expires_at is not None


def test_old_worker_finishing_after_newer_execution_claimed_and_completed(
    db_engine,
    monitor: Monitor,
):
    SessionMaker = sessionmaker(bind=db_engine, expire_on_commit=False)
    now = datetime.now(UTC)

    with SessionMaker() as s:
        mon = s.get(Monitor, monitor.id)
        mon.interval_seconds = 300
        mon.next_check_at = now - timedelta(minutes=2)
        s.commit()

    with SessionMaker() as s:
        exec1 = claim_due_monitors(s, scheduler_id="sched-1")[0]
        s.commit()
        exec1_id = exec1.id

    in_http_1 = threading.Event()
    allow_1 = threading.Event()

    async def probe_1(**kwargs):
        in_http_1.set()
        allow_1.wait(timeout=3.0)
        return ExecutionObservation("FAILED", 500, 150, 0, "ASSERTION_FAILURE")

    async def probe_2(**kwargs):
        return ExecutionObservation("SUCCEEDED", 200, 60, 100, None)

    def run_exec_2_to_completion():
        in_http_1.wait(timeout=3.0)
        with SessionMaker() as s:
            mon = s.get(Monitor, monitor.id)
            mon.lease_expires_at = datetime.now(UTC) - timedelta(seconds=10)
            mon.next_check_at = datetime.now(UTC) - timedelta(seconds=1)
            s.commit()
        with SessionMaker() as s:
            exec2 = claim_due_monitors(s, scheduler_id="sched-2")[0]
            s.commit()
            exec2_id = exec2.id
        with (
            patch("app.workers.tasks.SessionLocal", SessionMaker),
            patch("app.workers.tasks.run_http_check", side_effect=probe_2),
        ):
            tasks.execute_monitor.run(str(exec2_id))
        allow_1.set()

    t = threading.Thread(target=run_exec_2_to_completion)
    t.start()
    with (
        patch("app.workers.tasks.SessionLocal", SessionMaker),
        patch("app.workers.tasks.run_http_check", side_effect=probe_1),
    ):
        tasks.execute_monitor.run(str(exec1_id))
    t.join()

    # Exec 2 set adaptive_interval_seconds=300 and next_check_at ~ +300s;
    # Late Exec 1 (DEGRADED, 30s) must NOT overwrite it to ~ +30s!
    with SessionMaker() as s:
        mon = s.get(Monitor, monitor.id)
        assert mon.adaptive_interval_seconds == 300
        assert (mon.next_check_at - datetime.now(UTC)).total_seconds() > 200


def test_stale_recovery_racing_with_worker_completion_on_postgresql(
    db_engine,
    monitor: Monitor,
):
    SessionMaker = sessionmaker(bind=db_engine, expire_on_commit=False)

    with SessionMaker() as s:
        exec1 = claim_due_monitors(s, scheduler_id="sched-1")[0]
        s.commit()
        exec1_id = exec1.id

    in_http = threading.Event()
    recovery_done = threading.Event()

    async def probe_slow(**kwargs):
        in_http.set()
        recovery_done.wait(timeout=3.0)
        return ExecutionObservation("SUCCEEDED", 200, 50, 100, None)

    def run_recovery():
        in_http.wait(timeout=3.0)
        with SessionMaker() as s:
            attempt = s.scalar(select(ExecutionAttempt).where(ExecutionAttempt.execution_id == exec1_id))
            attempt.started_at = datetime.now(UTC) - timedelta(minutes=15)
            s.commit()
        with patch("app.workers.tasks.SessionLocal", SessionMaker):
            recovered = tasks.recover_stale_executions()
            assert recovered == 1
        recovery_done.set()

    t = threading.Thread(target=run_recovery)
    t.start()
    with (
        patch("app.workers.tasks.SessionLocal", SessionMaker),
        patch("app.workers.tasks.run_http_check", side_effect=probe_slow),
    ):
        tasks.execute_monitor.run(str(exec1_id))
    t.join()

    with SessionMaker() as s:
        saved = s.get(Execution, exec1_id)
        assert saved.status == "FAILED"
        assert saved.failure_code == "WORKER_LOST"


def test_duplicate_celery_delivery_postgresql(db_engine, monitor: Monitor):
    SessionMaker = sessionmaker(bind=db_engine, expire_on_commit=False)

    with SessionMaker() as s:
        exec1 = claim_due_monitors(s, scheduler_id="sched-1")[0]
        s.commit()
        exec1_id = str(exec1.id)

    call_count = 0

    async def fake_probe(**kwargs):
        nonlocal call_count
        call_count += 1
        return ExecutionObservation("SUCCEEDED", 200, 45, 100, None)

    def invoke_worker():
        with (
            patch("app.workers.tasks.SessionLocal", SessionMaker),
            patch("app.workers.tasks.run_http_check", side_effect=fake_probe),
        ):
            tasks.execute_monitor.run(exec1_id)

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(invoke_worker)
        f2 = pool.submit(invoke_worker)
        f1.result()
        f2.result()

    assert call_count == 1


def test_downtime_catchup_avoids_avalanche_and_lease_expiry_reclaims(
    db_session: Session,
    monitor: Monitor,
):
    now = datetime.now(UTC)
    monitor.next_check_at = now - timedelta(hours=3)
    monitor.interval_seconds = 120
    monitor.lease_owner = "crashed-sched"
    monitor.lease_expires_at = now - timedelta(seconds=1)
    monitor.lease_token = "expired-lease"
    db_session.commit()

    claimed = claim_due_monitors(db_session, scheduler_id="healthy-sched")
    db_session.commit()

    assert len(claimed) == 1
    assert claimed[0].lease_token is not None
    assert claimed[0].lease_token != "expired-lease"
    assert monitor.lease_owner == "healthy-sched"
    assert monitor.next_check_at >= now + timedelta(seconds=115)

    # Subsequent tick immediately after must NOT reclaim while lease is active
    claimed_again = claim_due_monitors(db_session, scheduler_id="other-sched")
    assert claimed_again == []


# ============================================================================
# 4. Async anomaly detection lifecycle
# ============================================================================


def test_get_anomaly_never_fits_model_on_request_and_enforces_lifecycle(
    api_client: TestClient,
    db_session: Session,
    workspace_and_user: tuple[Workspace, User],
    monitor: Monitor,
    monkeypatch: pytest.MonkeyPatch,
):
    ws, user = workspace_and_user
    headers = {"Authorization": f"Bearer {create_access_token(user.id)}"}
    now = datetime.now(UTC)

    # Seed 12 observations (enough for IsolationForest)
    for i in range(12):
        db_session.add(
            Execution(
                monitor_id=monitor.id,
                scheduled_at=now - timedelta(minutes=15 - i),
                completed_at=now - timedelta(minutes=15 - i),
                status="SUCCEEDED",
                status_code=200,
                response_time_ms=80 if i < 11 else 900,
                config_version=1,
                lifecycle_version=1,
            )
        )
    db_session.commit()

        # Prove GET never invokes IsolationForest.fit.
    from sklearn.ensemble import IsolationForest

    with monkeypatch.context() as patcher:
        patcher.setattr(
            IsolationForest,
            "fit",
            lambda *args, **kwargs: (_ for _ in ()).throw(
                AssertionError(
                    "IsolationForest.fit must not be called in GET /analytics/anomaly"
                )
            ),
        )

        # Before background training runs -> MODEL_UNAVAILABLE
        pre_res = api_client.get(
            f"/api/v1/workspaces/{ws.id}/monitors/{monitor.id}/analytics/anomaly",
            headers=headers,
        )

    assert pre_res.status_code == 200
    assert pre_res.json()["label"] == "MODEL_UNAVAILABLE"
    assert pre_res.json()["status"] == "UNAVAILABLE"
    assert pre_res.json()["is_stale"] is True

    # The scoped patch has ended. Background training can now call fit().
    snapshot = train_monitor_anomaly_snapshot(
        db_session, monitor_id=monitor.id, now=now
    )
    assert snapshot is not None
    assert snapshot.status == "READY"
    assert snapshot.model_version == "iforest-v1"
    assert snapshot.is_anomaly is True

    # Prove GET reads the prepared snapshot without fitting the model.
    with monkeypatch.context() as patcher:
        patcher.setattr(
            IsolationForest,
            "fit",
            lambda *args, **kwargs: (_ for _ in ()).throw(
                AssertionError("GET /analytics/anomaly must read persisted snapshot")
            ),
        )

        ready_res = api_client.get(
            f"/api/v1/workspaces/{ws.id}/monitors/{monitor.id}/analytics/anomaly",
            headers=headers,
        )

    assert ready_res.status_code == 200
    assert ready_res.json()["status"] == "READY"
    assert ready_res.json()["is_anomaly"] is True
    assert ready_res.json()["is_stale"] is False

    # Expire snapshot -> status=STALE, is_stale=True (without retraining in GET)
    snapshot.expires_at = now - timedelta(seconds=1)
    db_session.commit()
    stale_res = api_client.get(
        f"/api/v1/workspaces/{ws.id}/monitors/{monitor.id}/analytics/anomaly",
        headers=headers,
    )
    assert stale_res.status_code == 200
    assert stale_res.json()["status"] == "STALE"
    assert stale_res.json()["is_stale"] is True


def test_anomaly_training_failure_is_isolated_from_monitoring(
    api_client: TestClient,
    db_session: Session,
    workspace_and_user: tuple[Workspace, User],
    monitor: Monitor,
    monkeypatch: pytest.MonkeyPatch,
):
    ws, user = workspace_and_user
    headers = {"Authorization": f"Bearer {create_access_token(user.id)}"}
    now = datetime.now(UTC)

    for i in range(6):
        db_session.add(
            Execution(
                monitor_id=monitor.id,
                scheduled_at=now - timedelta(minutes=8 - i),
                completed_at=now - timedelta(minutes=8 - i),
                status="SUCCEEDED",
                status_code=200,
                response_time_ms=80,
                config_version=1,
                lifecycle_version=1,
            )
        )
    db_session.commit()

    monkeypatch.setattr(
        "app.ml.service.detect_anomaly",
        lambda **kwargs: (_ for _ in ()).throw(RuntimeError("ML crash password=secret")),
    )
    snapshot = train_monitor_anomaly_snapshot(db_session, monitor_id=monitor.id, now=now)
    assert snapshot is not None
    assert snapshot.status == "FAILED"
    assert "secret" not in (snapshot.last_error or "")

    # GET reports MODEL_UNAVAILABLE without crashing or leaking internal error
    res = api_client.get(
        f"/api/v1/workspaces/{ws.id}/monitors/{monitor.id}/analytics/anomaly",
        headers=headers,
    )
    assert res.status_code == 200
    assert res.json()["label"] == "MODEL_UNAVAILABLE"
    assert "secret" not in res.json()["reason"]

    # Normal monitor health remains unaffected (OPERATIONAL)
    mon_res = api_client.get(f"/api/v1/workspaces/{ws.id}/monitors", headers=headers)
    assert mon_res.status_code == 200
    assert mon_res.json()[0]["health_state"] == "OPERATIONAL"


def test_anomaly_snapshots_isolated_between_tenants(
    api_client: TestClient,
    db_session: Session,
    workspace_and_user: tuple[Workspace, User],
    monitor: Monitor,
):
    _, user_a = workspace_and_user
    now = datetime.now(UTC)

    # Tenant B with separate workspace/user/monitor
    ws_b = Workspace(name="Tenant B Workspace")
    user_b = User(
        email=f"tenantb-{uuid.uuid4()}@example.com",
        password_hash=hash_password("strongpassword123"),
    )
    db_session.add_all([ws_b, user_b])
    db_session.flush()
    db_session.add(WorkspaceMember(workspace_id=ws_b.id, user_id=user_b.id, role="owner"))
    mon_b = Monitor(
        workspace_id=ws_b.id,
        name="Tenant B API",
        url="https://b.example.com/health",
        interval_seconds=300,
        is_active=True,
    )
    db_session.add(mon_b)
    db_session.flush()
    db_session.add(
        AnomalySnapshot(
            workspace_id=ws_b.id,
            monitor_id=mon_b.id,
            config_version=1,
            status="READY",
            is_anomaly=True,
            score=0.95,
            label="ANOMALY",
            reason="Tenant B private anomaly",
            model_version="iforest-v1",
            sample_count=20,
            trained_at=now,
            expires_at=now + timedelta(hours=1),
        )
    )
    db_session.commit()

    # User A querying Tenant B's monitor or workspace gets 404
    res = api_client.get(
        f"/api/v1/workspaces/{ws_b.id}/monitors/{mon_b.id}/analytics/anomaly",
        headers={"Authorization": f"Bearer {create_access_token(user_a.id)}"},
    )
    assert res.status_code == 404


# ============================================================================
# 5. Phase B Closure Remediation: Pause/Resume Lifecycle & Concurrency Tests
# ============================================================================


def test_pause_while_execution_queued_marks_monitor_paused_without_probe(
    api_client: TestClient,
    db_engine,
    db_session: Session,
    workspace_and_user: tuple[Workspace, User],
    monitor: Monitor,
):
    ws, user = workspace_and_user
    headers = {"Authorization": f"Bearer {create_access_token(user.id)}"}
    SessionMaker = sessionmaker(bind=db_engine, expire_on_commit=False)

    claimed = claim_due_monitors(db_session, scheduler_id="sched-1")[0]
    db_session.commit()
    exec_id = claimed.id
    scheduled_before = monitor.next_check_at

    pause_res = api_client.post(
        f"/api/v1/workspaces/{ws.id}/monitors/{monitor.id}/pause",
        headers=headers,
    )
    assert pause_res.status_code == 200
    assert pause_res.json()["health_state"] == "PAUSED"

    with (
        patch("app.workers.tasks.SessionLocal", SessionMaker),
        patch("app.workers.tasks.run_http_check") as mock_check,
    ):
        tasks.execute_monitor.run(str(exec_id))
        mock_check.assert_not_called()

    with SessionMaker() as s:
        saved_exec = s.get(Execution, exec_id)
        saved_mon = s.get(Monitor, monitor.id)
        assert saved_exec.status == "FAILED"
        assert saved_exec.failure_code == "MONITOR_PAUSED"
        assert saved_mon.is_active is False
        assert saved_mon.config_version == 1
        assert saved_mon.next_check_at == scheduled_before
        assert s.scalar(select(Incident).where(Incident.monitor_id == monitor.id)) is None


def test_pause_while_execution_running_preserves_history_without_mutating_incidents_or_schedule(
    api_client: TestClient,
    db_engine,
    db_session: Session,
    workspace_and_user: tuple[Workspace, User],
    monitor: Monitor,
):
    ws, user = workspace_and_user
    headers = {"Authorization": f"Bearer {create_access_token(user.id)}"}
    SessionMaker = sessionmaker(bind=db_engine, expire_on_commit=False)
    monitor.failure_threshold = 1
    db_session.commit()

    claimed = claim_due_monitors(db_session, scheduler_id="sched-1")[0]
    db_session.commit()
    exec_id = claimed.id

    in_http = threading.Event()
    proceed = threading.Event()

    async def slow_failure(**kwargs):
        in_http.set()
        proceed.wait(timeout=3.0)
        return ExecutionObservation("FAILED", 503, 140, 0, "ASSERTION_FAILURE")

    def pause_mid_flight():
        in_http.wait(timeout=3.0)
        pause_res = api_client.post(
            f"/api/v1/workspaces/{ws.id}/monitors/{monitor.id}/pause",
            headers=headers,
        )
        assert pause_res.status_code == 200
        proceed.set()

    t = threading.Thread(target=pause_mid_flight)
    t.start()
    with (
        patch("app.workers.tasks.SessionLocal", SessionMaker),
        patch("app.workers.tasks.run_http_check", side_effect=slow_failure),
    ):
        tasks.execute_monitor.run(str(exec_id))
    t.join()

    with SessionMaker() as s:
        saved_exec = s.get(Execution, exec_id)
        saved_mon = s.get(Monitor, monitor.id)
        assert saved_exec.status == "FAILED"
        assert saved_exec.failure_code == "ASSERTION_FAILURE"
        assert saved_mon.is_active is False
        assert saved_mon.adaptive_interval_seconds is None
        assert s.scalar(select(Incident).where(Incident.monitor_id == monitor.id)) is None


def test_resume_while_pre_pause_execution_running_fences_incidents_and_schedule(
    api_client: TestClient,
    db_engine,
    db_session: Session,
    workspace_and_user: tuple[Workspace, User],
    monitor: Monitor,
):
    ws, user = workspace_and_user
    headers = {"Authorization": f"Bearer {create_access_token(user.id)}"}
    SessionMaker = sessionmaker(bind=db_engine, expire_on_commit=False)
    monitor.failure_threshold = 1
    db_session.commit()

    claimed = claim_due_monitors(db_session, scheduler_id="sched-1")[0]
    db_session.commit()
    exec_id = claimed.id

    in_http = threading.Event()
    proceed = threading.Event()

    async def slow_failure(**kwargs):
        in_http.set()
        proceed.wait(timeout=3.0)
        return ExecutionObservation("FAILED", 500, 120, 0, "ASSERTION_FAILURE")

    def pause_and_resume_mid_flight():
        in_http.wait(timeout=3.0)
        api_client.post(f"/api/v1/workspaces/{ws.id}/monitors/{monitor.id}/pause", headers=headers)
        res = api_client.post(
            f"/api/v1/workspaces/{ws.id}/monitors/{monitor.id}/resume",
            headers=headers,
        )
        assert res.status_code == 200
        assert res.json()["lifecycle_version"] == 2
        proceed.set()

    t = threading.Thread(target=pause_and_resume_mid_flight)
    t.start()
    with (
        patch("app.workers.tasks.SessionLocal", SessionMaker),
        patch("app.workers.tasks.run_http_check", side_effect=slow_failure),
    ):
        tasks.execute_monitor.run(str(exec_id))
    t.join()

    with SessionMaker() as s:
        saved_exec = s.get(Execution, exec_id)
        saved_mon = s.get(Monitor, monitor.id)
        assert saved_exec.lifecycle_version == 1
        assert saved_exec.status == "FAILED"
        assert saved_mon.lifecycle_version == 2
        assert saved_mon.adaptive_interval_seconds is None
        assert s.scalar(select(Incident).where(Incident.monitor_id == monitor.id)) is None


def test_old_pre_resume_succeeded_cannot_resolve_and_failed_cannot_open_incident(
    db_session: Session,
    monitor: Monitor,
):
    now = datetime.now(UTC)
    monitor.failure_threshold = 1
    monitor.is_active = True
    monitor.lifecycle_version = 1
    db_session.flush()

    # Open active incident during lifecycle_version=1
    opening_fail = Execution(
        monitor_id=monitor.id,
        scheduled_at=now - timedelta(minutes=5),
        completed_at=now - timedelta(minutes=5),
        status="FAILED",
        failure_code="HTTP_500",
        config_version=1,
        lifecycle_version=1,
    )
    db_session.add(opening_fail)
    db_session.flush()
    inc = evaluate_execution(db_session, execution=opening_fail, monitor=monitor)
    assert inc is not None and inc.is_active is True

    # Simulate pause -> resume to lifecycle_version=2
    monitor.lifecycle_version = 2
    db_session.commit()

    # Old pre-resume SUCCEEDED execution (lifecycle_version=1) must NOT resolve active incident
    old_success = Execution(
        monitor_id=monitor.id,
        scheduled_at=now - timedelta(minutes=4),
        completed_at=now - timedelta(minutes=1),
        status="SUCCEEDED",
        status_code=200,
        response_time_ms=80,
        config_version=1,
        lifecycle_version=1,
    )
    db_session.add(old_success)
    db_session.flush()
    res_inc = evaluate_execution(db_session, execution=old_success, monitor=monitor)
    assert res_inc is not None and res_inc.is_active is True
    assert (
        db_session.scalar(
            select(OutboxEvent).where(
                OutboxEvent.aggregate_id == inc.id,
                OutboxEvent.event_type == "INCIDENT_RESOLVED",
            )
        )
        is None
    )

    # Resolve incident via valid v2 probe, then verify old pre-resume FAILED (lifecycle=1) cannot open one
    valid_v2_success = Execution(
        monitor_id=monitor.id,
        scheduled_at=now,
        completed_at=now,
        status="SUCCEEDED",
        status_code=200,
        response_time_ms=75,
        config_version=1,
        lifecycle_version=2,
    )
    db_session.add(valid_v2_success)
    db_session.flush()
    resolved = evaluate_execution(db_session, execution=valid_v2_success, monitor=monitor)
    assert resolved is not None and resolved.is_active is False

    old_fail = Execution(
        monitor_id=monitor.id,
        scheduled_at=now - timedelta(minutes=3),
        completed_at=now + timedelta(seconds=5),
        status="FAILED",
        failure_code="TIMEOUT",
        config_version=1,
        lifecycle_version=1,
    )
    db_session.add(old_fail)
    db_session.flush()
    after_old_fail = evaluate_execution(db_session, execution=old_fail, monitor=monitor)
    assert after_old_fail is None


def test_lease_expiration_without_reclaim_allows_worker_completion_and_reschedule(
    db_engine,
    db_session: Session,
    monitor: Monitor,
):
    SessionMaker = sessionmaker(bind=db_engine, expire_on_commit=False)
    claimed = claim_due_monitors(db_session, scheduler_id="sched-1")[0]
    # Expire lease without any other scheduler reclaiming it
    monitor.lease_expires_at = datetime.now(UTC) - timedelta(seconds=30)
    db_session.commit()
    exec_id = claimed.id

    async def ok_probe(**kwargs):
        return ExecutionObservation("SUCCEEDED", 200, 75, 256, None)

    with (
        patch("app.workers.tasks.SessionLocal", SessionMaker),
        patch("app.workers.tasks.run_http_check", side_effect=ok_probe),
    ):
        tasks.execute_monitor.run(str(exec_id))

    with SessionMaker() as s:
        saved_exec = s.get(Execution, exec_id)
        saved_mon = s.get(Monitor, monitor.id)
        assert saved_exec.status == "SUCCEEDED"
        assert saved_mon.adaptive_interval_seconds == 300
        assert saved_mon.lease_owner is None
        assert saved_mon.lease_token is None
        assert saved_mon.lease_expires_at is None
        assert saved_mon.next_check_at > datetime.now(UTC) + timedelta(seconds=250)


def test_normal_incident_open_and_recovery_after_resume(
    api_client: TestClient,
    db_session: Session,
    workspace_and_user: tuple[Workspace, User],
    monitor: Monitor,
):
    ws, user = workspace_and_user
    headers = {"Authorization": f"Bearer {create_access_token(user.id)}"}
    monitor.failure_threshold = 2
    db_session.commit()

    api_client.post(f"/api/v1/workspaces/{ws.id}/monitors/{monitor.id}/pause", headers=headers)
    resume_res = api_client.post(
        f"/api/v1/workspaces/{ws.id}/monitors/{monitor.id}/resume",
        headers=headers,
    )
    assert resume_res.json()["lifecycle_version"] == 2
    db_session.refresh(monitor)

    now = datetime.now(UTC)
    for i in range(2):
        fail_ex = Execution(
            monitor_id=monitor.id,
            scheduled_at=now + timedelta(minutes=i),
            completed_at=now + timedelta(minutes=i),
            status="FAILED",
            failure_code="HTTP_502",
            config_version=1,
            lifecycle_version=2,
        )
        db_session.add(fail_ex)
        db_session.flush()
        evaluate_execution(db_session, execution=fail_ex, monitor=monitor)

    active_inc = db_session.scalar(
        select(Incident).where(Incident.monitor_id == monitor.id, Incident.is_active.is_(True))
    )
    assert active_inc is not None

    rec_ex = Execution(
        monitor_id=monitor.id,
        scheduled_at=now + timedelta(minutes=3),
        completed_at=now + timedelta(minutes=3),
        status="SUCCEEDED",
        status_code=200,
        response_time_ms=65,
        config_version=1,
        lifecycle_version=2,
    )
    db_session.add(rec_ex)
    db_session.flush()
    resolved = evaluate_execution(db_session, execution=rec_ex, monitor=monitor)
    db_session.commit()

    assert resolved is not None
    assert resolved.status == "RESOLVED"
    assert resolved.is_active is False
    assert resolved.resolution_reason == "ENDPOINT_RECOVERED"


# ============================================================================
# 6. Anomaly Snapshot Concurrency & Real PostgreSQL Transaction Tests
# ============================================================================


def _seed_executions(db: Session, monitor_id: uuid.UUID, count: int, base_time: datetime, spike: bool = False) -> list[Execution]:
    rows: list[Execution] = []
    for i in range(count):
        ts = base_time + timedelta(minutes=i)
        latency = 4000 if (spike and i == count - 1) else 80
        ex = Execution(
            monitor_id=monitor_id,
            scheduled_at=ts,
            completed_at=ts,
            status="SUCCEEDED",
            status_code=200,
            response_time_ms=latency,
            config_version=1,
            lifecycle_version=1,
        )
        rows.append(ex)
    db.add_all(rows)
    db.commit()
    return rows


def test_two_simultaneous_cold_start_training_attempts_same_monitor_config(
    db_engine,
    db_session: Session,
    monitor: Monitor,
):
    SessionMaker = sessionmaker(bind=db_engine, expire_on_commit=False)
    _seed_executions(db_session, monitor.id, 12, datetime.now(UTC) - timedelta(minutes=20))

    barrier = threading.Barrier(2)

    def run_training() -> str:
        barrier.wait(timeout=3.0)
        with SessionMaker() as s:
            snap = train_monitor_anomaly_snapshot(s, monitor_id=monitor.id)
            assert snap is not None
            return snap.status

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(run_training)
        f2 = pool.submit(run_training)
        s1 = f1.result()
        s2 = f2.result()

    assert s1 == "READY"
    assert s2 == "READY"

    with SessionMaker() as check:
        rows = list(
            check.scalars(select(AnomalySnapshot).where(AnomalySnapshot.monitor_id == monitor.id))
        )
        assert len(rows) == 1
        assert rows[0].status == "READY"
        assert rows[0].sample_count == 12


def test_two_training_runs_completing_out_of_order_preserves_newer_snapshot(
    db_engine,
    db_session: Session,
    monitor: Monitor,
):
    SessionMaker = sessionmaker(bind=db_engine, expire_on_commit=False)
    base_time = datetime.now(UTC) - timedelta(minutes=30)
    execs = _seed_executions(db_session, monitor.id, 10, base_time)

    # Worker A starts earlier with 10 normal executions; pauses inside detect_anomaly
    run_a_in_fit = threading.Event()
    run_b_done = threading.Event()

    def wrapped_detect(**kwargs):
        if len(kwargs["response_times"]) == 10:
            run_a_in_fit.set()
            run_b_done.wait(timeout=3.0)
        from app.ml.anomaly import detect_anomaly as real_detect

        return real_detect(**kwargs)

    def run_worker_a():
        with (
            SessionMaker() as s,
            patch("app.ml.service.detect_anomaly", side_effect=wrapped_detect),
        ):
            return train_monitor_anomaly_snapshot(s, monitor_id=monitor.id)

    def run_worker_b():
        run_a_in_fit.wait(timeout=3.0)
        # Newer spike executions arrive before Worker B starts
        with SessionMaker() as s:
            for offset, lat in [(11, 80), (12, 4500)]:
                ts = base_time + timedelta(minutes=offset)
                s.add(
                    Execution(
                        monitor_id=monitor.id,
                        scheduled_at=ts,
                        completed_at=ts,
                        status="SUCCEEDED",
                        status_code=200,
                        response_time_ms=lat,
                        config_version=1,
                        lifecycle_version=1,
                    )
                )
            s.commit()
        with SessionMaker() as s:
            snap_b = train_monitor_anomaly_snapshot(s, monitor_id=monitor.id)
            assert snap_b is not None
            assert snap_b.sample_count == 12
        run_b_done.set()

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        fa = pool.submit(run_worker_a)
        fb = pool.submit(run_worker_b)
        fb.result()
        fa.result()

    # Worker A (10 samples) finished last, MUST NOT overwrite Worker B's newer 12-sample snapshot
    with SessionMaker() as s:
        persisted = s.scalar(
            select(AnomalySnapshot).where(
                AnomalySnapshot.monitor_id == monitor.id,
                AnomalySnapshot.config_version == 1,
            )
        )
        assert persisted is not None
        assert persisted.sample_count == 12
        assert persisted.last_execution_id != execs[-1].id
        assert persisted.is_anomaly is True


def test_failed_training_run_racing_with_successful_run_does_not_overwrite_ready(
    db_engine,
    db_session: Session,
    monitor: Monitor,
):
    SessionMaker = sessionmaker(bind=db_engine, expire_on_commit=False)
    _seed_executions(db_session, monitor.id, 10, datetime.now(UTC) - timedelta(minutes=20))

    fail_started = threading.Event()
    success_committed = threading.Event()
    failing_tid: list[int] = []

    from app.ml.anomaly import detect_anomaly as real_detect

    def selective_detect(**kwargs):
        if failing_tid and threading.get_ident() == failing_tid[0]:
            fail_started.set()
            success_committed.wait(timeout=3.0)
            raise RuntimeError("transient ml failure")
        return real_detect(**kwargs)

    def run_failing():
        failing_tid.append(threading.get_ident())
        with SessionMaker() as s:
            return train_monitor_anomaly_snapshot(s, monitor_id=monitor.id)

    def run_succeeding():
        fail_started.wait(timeout=3.0)
        with SessionMaker() as s:
            snap = train_monitor_anomaly_snapshot(s, monitor_id=monitor.id)
            assert snap is not None and snap.status == "READY"
        success_committed.set()

    with (
        patch("app.ml.service.detect_anomaly", side_effect=selective_detect),
        concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool,
    ):
        ff = pool.submit(run_failing)
        fs = pool.submit(run_succeeding)
        fs.result()
        ff.result()

    with SessionMaker() as s:
        persisted = s.scalar(
            select(AnomalySnapshot).where(
                AnomalySnapshot.monitor_id == monitor.id,
                AnomalySnapshot.config_version == 1,
            )
        )
        assert persisted is not None
        assert persisted.status == "READY"
        assert persisted.label in ("NORMAL", "ANOMALY")
        assert persisted.last_error is not None


def test_concurrent_anomaly_training_across_different_workspaces(
    db_engine,
    db_session: Session,
    workspace_and_user: tuple[Workspace, User],
    monitor: Monitor,
):
    ws_a, _ = workspace_and_user
    SessionMaker = sessionmaker(bind=db_engine, expire_on_commit=False)
    now = datetime.now(UTC)

    ws_b = Workspace(name="Workspace B Concurrent ML")
    db_session.add(ws_b)
    db_session.flush()
    mon_b = Monitor(
        workspace_id=ws_b.id,
        name="Workspace B API",
        url="https://b.example.com/health",
        interval_seconds=300,
        is_active=True,
    )
    db_session.add(mon_b)
    db_session.commit()

    _seed_executions(db_session, monitor.id, 10, now - timedelta(minutes=20), spike=False)
    _seed_executions(db_session, mon_b.id, 12, now - timedelta(minutes=20), spike=True)

    barrier = threading.Barrier(2)

    def train_one(m_id: uuid.UUID):
        barrier.wait(timeout=3.0)
        with SessionMaker() as s:
            return train_monitor_anomaly_snapshot(s, monitor_id=m_id)

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        fa = pool.submit(train_one, monitor.id)
        fb = pool.submit(train_one, mon_b.id)
        fa.result()
        fb.result()

    with SessionMaker() as s:
        snap_a = s.scalar(select(AnomalySnapshot).where(AnomalySnapshot.monitor_id == monitor.id))
        snap_b = s.scalar(select(AnomalySnapshot).where(AnomalySnapshot.monitor_id == mon_b.id))
        assert snap_a is not None and snap_a.workspace_id == ws_a.id and snap_a.is_anomaly is False
        assert snap_b is not None and snap_b.workspace_id == ws_b.id and snap_b.is_anomaly is True


def test_config_change_while_anomaly_training_running_does_not_publish_for_new_config(
    api_client: TestClient,
    db_engine,
    db_session: Session,
    workspace_and_user: tuple[Workspace, User],
    monitor: Monitor,
):
    ws, user = workspace_and_user
    headers = {"Authorization": f"Bearer {create_access_token(user.id)}"}
    SessionMaker = sessionmaker(bind=db_engine, expire_on_commit=False)
    _seed_executions(db_session, monitor.id, 12, datetime.now(UTC) - timedelta(minutes=20), spike=True)

    in_fit = threading.Event()
    config_updated = threading.Event()

    def slow_detect(**kwargs):
        in_fit.set()
        config_updated.wait(timeout=3.0)
        from app.ml.anomaly import detect_anomaly as real_detect

        return real_detect(**kwargs)

    def bump_config():
        in_fit.wait(timeout=3.0)
        res = api_client.put(
            f"/api/v1/workspaces/{ws.id}/monitors/{monitor.id}",
            json={
                "name": monitor.name,
                "url": "https://api.example.com/v2/health",
                "method": "GET",
                "interval_seconds": 300,
                "timeout_seconds": 10,
                "expected_status_code": 200,
            },
            headers=headers,
        )
        assert res.status_code == 200
        assert res.json()["config_version"] == 2
        config_updated.set()

    def run_v1_training():
        with (
            SessionMaker() as s,
            patch("app.ml.service.detect_anomaly", side_effect=slow_detect),
        ):
            return train_monitor_anomaly_snapshot(s, monitor_id=monitor.id)

    t = threading.Thread(target=bump_config)
    t.start()
    result = run_v1_training()
    t.join()

    assert result is None
    with SessionMaker() as s:
        v2_snap = s.scalar(
            select(AnomalySnapshot).where(
                AnomalySnapshot.monitor_id == monitor.id,
                AnomalySnapshot.config_version == 2,
            )
        )
        assert v2_snap is None

    get_res = api_client.get(
        f"/api/v1/workspaces/{ws.id}/monitors/{monitor.id}/analytics/anomaly",
        headers=headers,
    )
    assert get_res.status_code == 200
    assert get_res.json()["config_version"] == 2
    assert get_res.json()["label"] == "INSUFFICIENT_DATA"
