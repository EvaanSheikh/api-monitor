import uuid
from collections.abc import Generator
from datetime import UTC, datetime, timedelta

import pytest
from conftest import validate_test_database_url
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.adaptive.policy import get_telemetry_freshness_window_seconds
from app.api.v1.monitors import build_monitor_response
from app.core.security import create_access_token
from app.db.session import get_db
from app.incidents.service import evaluate_execution
from app.main import app
from app.ml.anomaly import detect_anomaly
from app.ml.service import train_monitor_anomaly_snapshot
from app.models.monitor import Execution, Incident, Monitor
from app.models.user import User
from app.models.workspace import Workspace, WorkspaceMember
from app.schemas.monitor import MonitorCreate


# ============================================================================
# 1. Database Safety Guard Tests (Parameterized)
# ============================================================================
@pytest.mark.parametrize(
    "prohibited_db",
    [
        "contest",
        "latest",
        "fastest",
        "protest_db",
        "api_monitor",
        "postgres",
        "template0",
        "template1",
        "defaultdb",
        "test_prod",
        "prod_test",
        "production_test_db",
        "api_monitor_test_prod",
        "dev_test",
        "development_test",
        "staging_test",
        "stage_test",
        "live_test",
        "main_test",
        "master_test",
        "production",
        "prod",
        "development",
        "dev",
        "staging",
        "stage",
        "my_dev_db",
        "prod_database",
    ],
)
def test_safety_guard_rejects_ambiguous_and_production_databases(prohibited_db: str):
    """Ensure validate_test_database_url refuses destructive DDL on ambiguous and production databases."""
    url = f"postgresql+psycopg://user:pass@localhost:5432/{prohibited_db}"
    with pytest.raises(RuntimeError, match="Safety Violation"):
        validate_test_database_url(url)


@pytest.mark.parametrize(
    "accepted_db",
    [
        "test_api_monitor",
        "api_monitor_test",
        "api-monitor-test",
        "unit_testing_db",
        "product_test",
        "device_test",
        "stagecoach_test",
        "developer_test",
        "mainframe_test",
        "test-db",
        "integration_tests_db",
    ],
)
def test_safety_guard_accepts_explicit_test_databases(accepted_db: str):
    """Ensure validate_test_database_url accepts explicitly designated test databases without prefix false positives."""
    url = f"postgresql+psycopg://user:pass@localhost:5432/{accepted_db}"
    validate_test_database_url(url)


@pytest.mark.parametrize(
    "unsupported_url",
    [
        "sqlite:///test_api_monitor.db",
        "sqlite:///:memory:",
        "sqlite+pysqlite:///test_api_monitor.db",
        "mysql+pymysql://user:pass@localhost:3306/test_api_monitor",
        "mssql+pyodbc://user:pass@localhost:1433/test_api_monitor",
    ],
)
def test_safety_guard_rejects_non_postgresql_dialects(unsupported_url: str):
    """Ensure validate_test_database_url strictly rejects SQLite and all non-PostgreSQL dialects."""
    with pytest.raises(RuntimeError, match="Unsupported database dialect"):
        validate_test_database_url(unsupported_url)


@pytest.mark.parametrize(
    "malformed_url",
    [
        "",
        "not_a_valid_url",
        "postgresql+psycopg://user:pass@localhost:5432/",
        "postgresql+psycopg://user:pass@localhost:5432",
    ],
)
def test_safety_guard_fails_closed_on_malformed_urls(malformed_url: str):
    """Ensure validate_test_database_url fails closed on missing database names or malformed URLs."""
    with pytest.raises(RuntimeError, match="Safety Violation"):
        validate_test_database_url(malformed_url)


def test_get_postgres_test_engine_validates_before_creating_engine(monkeypatch: pytest.MonkeyPatch):
    """Ensure invalid URLs fail closed before sqlalchemy.create_engine is invoked."""
    import conftest

    called = False

    def fail_if_called(*args, **kwargs):
        nonlocal called
        called = True
        raise AssertionError("create_engine should not be called for an invalid URL")

    monkeypatch.setattr(conftest, "create_engine", fail_if_called)
    monkeypatch.setenv("TEST_DATABASE_URL", "sqlite:///test_api_monitor.db")

    with pytest.raises(RuntimeError, match="Unsupported database dialect"):
        conftest.get_postgres_test_engine()

    assert called is False


# ============================================================================
# 2. Fixtures for Dashboard Projection Tests
# ============================================================================
@pytest.fixture
def sample_workspace(db_session: Session) -> Workspace:
    ws = Workspace(name="Dashboard Projection Workspace")
    db_session.add(ws)
    db_session.commit()
    return ws


@pytest.fixture
def sample_user(db_session: Session, sample_workspace: Workspace) -> User:
    user = User(
        email=f"tester-{uuid.uuid4()}@example.com",
        password_hash="hashed_pw_dummy",
    )
    db_session.add(user)
    db_session.commit()

    member = WorkspaceMember(
        workspace_id=sample_workspace.id,
        user_id=user.id,
        role="owner",
    )
    db_session.add(member)
    db_session.commit()
    return user


@pytest.fixture
def sample_monitor(db_session: Session, sample_workspace: Workspace) -> Monitor:
    mon = Monitor(
        id=uuid.uuid4(),
        workspace_id=sample_workspace.id,
        name="Telemetry API Monitor",
        url="https://api.example.com/status",
        interval_seconds=300,
        timeout_seconds=10,
        expected_status_code=200,
        is_active=True,
    )
    db_session.add(mon)
    db_session.commit()
    return mon


# ============================================================================
# 3. Freshness Policy & Dashboard Projection Tests
# ============================================================================
def test_recent_successful_probe_returns_stable(
    db_session: Session,
    sample_monitor: Monitor,
):
    """1. Recent successful probe determines STABLE health."""
    now = datetime.now(UTC)
    exec_success = Execution(
        monitor_id=sample_monitor.id,
        scheduled_at=now - timedelta(minutes=1),
        completed_at=now - timedelta(minutes=1),
        status="SUCCEEDED",
        status_code=200,
        response_time_ms=80,
    )
    db_session.add(exec_success)
    db_session.commit()

    response = build_monitor_response(db_session, sample_monitor, now=now)
    assert response.adaptive_state == "STABLE"
    assert response.adaptive_reason == "stable_success"
    assert response.adaptive_interval_seconds == 300


def test_recent_genuine_failure_returns_degraded_and_failing(
    db_session: Session,
    sample_monitor: Monitor,
):
    """2. Recent genuine failure accurately projects DEGRADED (1 failure) or FAILING (>= 2)."""
    now = datetime.now(UTC)

    # 1 failure -> DEGRADED
    exec_fail_1 = Execution(
        monitor_id=sample_monitor.id,
        scheduled_at=now - timedelta(minutes=2),
        completed_at=now - timedelta(minutes=2),
        status="FAILED",
        failure_code="HTTP_500",
    )
    db_session.add(exec_fail_1)
    db_session.commit()

    res_1 = build_monitor_response(db_session, sample_monitor, now=now)
    assert res_1.adaptive_state == "DEGRADED"
    assert res_1.adaptive_reason == "execution_failure"
    assert res_1.adaptive_interval_seconds == 30

    # 2 consecutive failures -> FAILING
    exec_fail_2 = Execution(
        monitor_id=sample_monitor.id,
        scheduled_at=now - timedelta(minutes=1),
        completed_at=now - timedelta(minutes=1),
        status="FAILED",
        failure_code="TIMEOUT",
    )
    db_session.add(exec_fail_2)
    db_session.commit()

    res_2 = build_monitor_response(db_session, sample_monitor, now=now)
    assert res_2.adaptive_state == "FAILING"
    assert res_2.adaptive_reason == "consecutive_failures"
    assert res_2.adaptive_interval_seconds == 15


def test_old_successful_probe_transitions_to_stale(
    db_session: Session,
    sample_monitor: Monitor,
):
    """3. An old successful probe beyond the freshness window transitions to STALE."""
    now = datetime.now(UTC)
    # Freshness window for interval=300 is max(600, 600) = 600s = 10 min
    exec_old = Execution(
        monitor_id=sample_monitor.id,
        scheduled_at=now - timedelta(minutes=20),
        completed_at=now - timedelta(minutes=20),
        status="SUCCEEDED",
        status_code=200,
        response_time_ms=80,
    )
    db_session.add(exec_old)
    db_session.commit()

    response = build_monitor_response(db_session, sample_monitor, now=now)
    assert response.adaptive_state == "STALE"
    assert response.adaptive_reason == "telemetry_stale"
    assert response.adaptive_interval_seconds == sample_monitor.interval_seconds


def test_old_genuine_failure_transitions_to_stale(
    db_session: Session,
    sample_monitor: Monitor,
):
    """4. An old genuine failure beyond the freshness window transitions to STALE."""
    now = datetime.now(UTC)
    exec_old_fail = Execution(
        monitor_id=sample_monitor.id,
        scheduled_at=now - timedelta(minutes=25),
        completed_at=now - timedelta(minutes=25),
        status="FAILED",
        failure_code="HTTP_500",
    )
    db_session.add(exec_old_fail)
    db_session.commit()

    response = build_monitor_response(db_session, sample_monitor, now=now)
    assert response.adaptive_state == "STALE"
    assert response.adaptive_reason == "telemetry_stale"
    assert response.adaptive_interval_seconds == sample_monitor.interval_seconds


def test_only_worker_lost_executions_returns_unknown(
    db_session: Session,
    sample_monitor: Monitor,
):
    """5. A monitor with only WORKER_LOST executions must report UNKNOWN, not default to STABLE."""
    now = datetime.now(UTC)
    for i in range(3):
        exec_lost = Execution(
            monitor_id=sample_monitor.id,
            scheduled_at=now - timedelta(minutes=i + 1),
            completed_at=now - timedelta(minutes=i + 1),
            status="FAILED",
            failure_code="WORKER_LOST",
        )
        db_session.add(exec_lost)
    db_session.commit()

    response = build_monitor_response(db_session, sample_monitor, now=now)
    assert response.adaptive_state == "UNKNOWN"
    assert response.adaptive_reason == "no_telemetry"
    assert response.adaptive_interval_seconds == sample_monitor.interval_seconds


def test_valid_probe_followed_by_repeated_worker_lost_recent_vs_stale(
    db_session: Session,
    sample_monitor: Monitor,
):
    """6. Valid probe followed by repeated WORKER_LOST executions:
    - If valid probe is within freshness threshold, health reflects the valid probe.
    - If valid probe exceeds freshness threshold, state transitions to STALE.
    """
    now = datetime.now(UTC)

    # 6a. Fresh valid probe (completed 3 minutes ago) followed by WORKER_LOST (1 min ago)
    exec_valid_recent = Execution(
        monitor_id=sample_monitor.id,
        scheduled_at=now - timedelta(minutes=3),
        completed_at=now - timedelta(minutes=3),
        status="SUCCEEDED",
        status_code=200,
        response_time_ms=90,
    )
    exec_lost_1 = Execution(
        monitor_id=sample_monitor.id,
        scheduled_at=now - timedelta(minutes=1),
        completed_at=now - timedelta(minutes=1),
        status="FAILED",
        failure_code="WORKER_LOST",
    )
    db_session.add_all([exec_valid_recent, exec_lost_1])
    db_session.commit()

    res_recent = build_monitor_response(db_session, sample_monitor, now=now)
    assert res_recent.adaptive_state == "STABLE"
    assert res_recent.adaptive_reason == "stable_success"

    # 6b. Now simulate time passing: valid probe is 20 minutes ago, followed by several WORKER_LOST
    now_later = now + timedelta(minutes=20)
    res_stale = build_monitor_response(db_session, sample_monitor, now=now_later)
    assert res_stale.adaptive_state == "STALE"
    assert res_stale.adaptive_reason == "telemetry_stale"


def test_monitor_with_no_executions_returns_unknown(
    db_session: Session,
    sample_monitor: Monitor,
):
    """7. A monitor with no executions returns UNKNOWN telemetry."""
    response = build_monitor_response(db_session, sample_monitor)
    assert response.adaptive_state == "UNKNOWN"
    assert response.adaptive_reason == "no_telemetry"
    assert response.adaptive_interval_seconds == sample_monitor.interval_seconds


def test_boundary_behavior_at_freshness_threshold(
    db_session: Session,
    sample_monitor: Monitor,
):
    """8. Boundary behavior at freshness threshold:
    - Exactly at cutoff (completed_at == cutoff): fresh (STABLE)
    - Just beyond cutoff (completed_at == cutoff - 1s): STALE
    """
    now = datetime.now(UTC)
    window_seconds = get_telemetry_freshness_window_seconds(sample_monitor.interval_seconds)

    # At exact boundary: completed_at == now - window_seconds
    exec_boundary = Execution(
        monitor_id=sample_monitor.id,
        scheduled_at=now - timedelta(seconds=window_seconds),
        completed_at=now - timedelta(seconds=window_seconds),
        status="SUCCEEDED",
        status_code=200,
        response_time_ms=75,
    )
    db_session.add(exec_boundary)
    db_session.commit()

    res_boundary = build_monitor_response(db_session, sample_monitor, now=now)
    assert res_boundary.adaptive_state == "STABLE"
    assert res_boundary.adaptive_reason == "stable_success"

    # Beyond boundary by 1 second: completed_at == now - (window_seconds + 1)
    exec_boundary.completed_at = now - timedelta(seconds=window_seconds + 1)
    db_session.commit()

    res_past_boundary = build_monitor_response(db_session, sample_monitor, now=now)
    assert res_past_boundary.adaptive_state == "STALE"
    assert res_past_boundary.adaptive_reason == "telemetry_stale"


def test_null_completed_at_ordered_last(
    db_session: Session,
    sample_monitor: Monitor,
):
    """9. Explicitly test that completed executions with NULL completed_at are ordered last."""
    now = datetime.now(UTC)

    # Execution with NULL completed_at (e.g. abnormal abort)
    exec_null_time = Execution(
        monitor_id=sample_monitor.id,
        scheduled_at=now - timedelta(minutes=1),
        completed_at=None,
        status="FAILED",
        failure_code="TIMEOUT",
    )
    # Execution with valid recent completed_at
    exec_valid = Execution(
        monitor_id=sample_monitor.id,
        scheduled_at=now - timedelta(minutes=2),
        completed_at=now - timedelta(minutes=2),
        status="SUCCEEDED",
        status_code=200,
        response_time_ms=85,
    )
    db_session.add_all([exec_null_time, exec_valid])
    db_session.commit()

    # Query with nulls_last() ensures exec_valid comes first before exec_null_time
    response = build_monitor_response(db_session, sample_monitor, now=now)
    assert response.adaptive_state == "STABLE"
    assert response.adaptive_reason == "stable_success"

    # If ONLY execution with NULL completed_at exists -> UNKNOWN
    db_session.delete(exec_valid)
    db_session.commit()

    res_only_null = build_monitor_response(db_session, sample_monitor, now=now)
    assert res_only_null.adaptive_state == "UNKNOWN"
    assert res_only_null.adaptive_reason == "no_telemetry"


def test_healthy_endpoint_with_recent_worker_lost_remains_stable(
    api_client: TestClient,
    db_session: Session,
    sample_monitor: Monitor,
    sample_workspace: Workspace,
    sample_user: User,
):
    """A healthy endpoint with a recent WORKER_LOST execution must not be marked DEGRADED or FAILING.
    The monitor's dashboard state must reflect the last genuine probe (SUCCEEDED -> STABLE).
    """
    now = datetime.now(UTC)

    exec_success = Execution(
        monitor_id=sample_monitor.id,
        scheduled_at=now - timedelta(minutes=2),
        completed_at=now - timedelta(minutes=2),
        status="SUCCEEDED",
        status_code=200,
        response_time_ms=95,
    )
    exec_lost = Execution(
        monitor_id=sample_monitor.id,
        scheduled_at=now - timedelta(minutes=1),
        completed_at=now - timedelta(minutes=1),
        status="FAILED",
        failure_code="WORKER_LOST",
    )
    db_session.add_all([exec_success, exec_lost])
    db_session.commit()

    response = build_monitor_response(db_session, sample_monitor, compute_adaptive=True, now=now)
    assert response.adaptive_state == "STABLE"
    assert response.adaptive_reason == "stable_success"
    assert response.adaptive_interval_seconds == 300

    res = api_client.get(
        f"/api/v1/workspaces/{sample_workspace.id}/monitors",
        headers={"Authorization": f"Bearer {create_access_token(sample_user.id)}"},
    )
    assert res.status_code == 200
    monitors_list = res.json()
    assert len(monitors_list) == 1
    assert monitors_list[0]["id"] == str(sample_monitor.id)
    assert monitors_list[0]["adaptive_state"] == "STABLE"
    assert monitors_list[0]["adaptive_reason"] == "stable_success"
    assert monitors_list[0]["health_state"] == "OPERATIONAL"


def test_successful_endpoint_following_genuine_failure_recovers_to_stable(
    db_session: Session,
    sample_monitor: Monitor,
):
    """A genuine success following a failure must restore the dashboard state to STABLE."""
    now = datetime.now(UTC)

    exec_fail = Execution(
        monitor_id=sample_monitor.id,
        scheduled_at=now - timedelta(minutes=3),
        completed_at=now - timedelta(minutes=3),
        status="FAILED",
        failure_code="HTTP_503",
    )
    exec_success = Execution(
        monitor_id=sample_monitor.id,
        scheduled_at=now - timedelta(minutes=1),
        completed_at=now - timedelta(minutes=1),
        status="SUCCEEDED",
        status_code=200,
        response_time_ms=110,
    )
    db_session.add_all([exec_fail, exec_success])
    db_session.commit()

    response = build_monitor_response(db_session, sample_monitor, compute_adaptive=True, now=now)
    assert response.adaptive_state == "STABLE"
    assert response.adaptive_reason == "stable_success"
    assert response.adaptive_interval_seconds == 300


def test_worker_lost_does_not_increment_consecutive_failure_count(
    db_session: Session,
    sample_monitor: Monitor,
):
    """A WORKER_LOST execution after a genuine failure must not increment consecutive failures to 2 (FAILING)."""
    now = datetime.now(UTC)

    exec_fail = Execution(
        monitor_id=sample_monitor.id,
        scheduled_at=now - timedelta(minutes=2),
        completed_at=now - timedelta(minutes=2),
        status="FAILED",
        failure_code="HTTP_500",
    )
    exec_lost = Execution(
        monitor_id=sample_monitor.id,
        scheduled_at=now - timedelta(minutes=1),
        completed_at=now - timedelta(minutes=1),
        status="FAILED",
        failure_code="WORKER_LOST",
    )
    db_session.add_all([exec_fail, exec_lost])
    db_session.commit()

    response = build_monitor_response(db_session, sample_monitor, compute_adaptive=True, now=now)
    assert response.adaptive_state == "DEGRADED"
    assert response.adaptive_reason == "execution_failure"


@pytest.fixture
def api_client(db_session: Session) -> Generator[TestClient, None, None]:
    def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


# ============================================================================
# 4. Analytics API: exclude in-flight & WORKER_LOST, recent anomaly window
# ============================================================================


def test_workspace_analytics_excludes_worker_lost_and_inflight_from_uptime(
    api_client: TestClient,
    db_session: Session,
    sample_monitor: Monitor,
    sample_workspace: Workspace,
    sample_user: User,
):
    """GET /analytics/summary must exclude WORKER_LOST, QUEUED, PENDING, and RUNNING
    executions from total_executions and failed_executions."""
    now = datetime.now(UTC)

    db_session.add_all([
        Execution(
            monitor_id=sample_monitor.id,
            scheduled_at=now - timedelta(minutes=5),
            completed_at=now - timedelta(minutes=5),
            status="SUCCEEDED",
            status_code=200,
            response_time_ms=80,
        ),
        Execution(
            monitor_id=sample_monitor.id,
            scheduled_at=now - timedelta(minutes=4),
            completed_at=now - timedelta(minutes=4),
            status="FAILED",
            failure_code="WORKER_LOST",
        ),
        Execution(
            monitor_id=sample_monitor.id,
            scheduled_at=now - timedelta(minutes=3),
            completed_at=None,
            status="RUNNING",
        ),
        Execution(
            monitor_id=sample_monitor.id,
            scheduled_at=now - timedelta(minutes=2),
            completed_at=None,
            status="PENDING",
        ),
        Execution(
            monitor_id=sample_monitor.id,
            scheduled_at=now - timedelta(minutes=1),
            completed_at=None,
            status="QUEUED",
        ),
    ])
    db_session.commit()

    headers = {"Authorization": f"Bearer {create_access_token(sample_user.id)}"}
    res = api_client.get(
        f"/api/v1/workspaces/{sample_workspace.id}/analytics/summary",
        headers=headers,
    )
    assert res.status_code == 200
    body = res.json()
    assert body["total_executions"] == 1
    assert body["successful_executions"] == 1
    assert body["failed_executions"] == 0
    assert body["uptime_percentage"] == 100.0
    assert body["average_response_time_ms"] == 80.0


def test_monitor_analytics_excludes_worker_lost_and_inflight_from_uptime(
    api_client: TestClient,
    db_session: Session,
    sample_monitor: Monitor,
    sample_workspace: Workspace,
    sample_user: User,
):
    """GET /monitors/{id}/analytics/summary must exclude WORKER_LOST and in-flight runs."""
    now = datetime.now(UTC)

    db_session.add_all([
        Execution(
            monitor_id=sample_monitor.id,
            scheduled_at=now - timedelta(minutes=6),
            completed_at=now - timedelta(minutes=6),
            status="SUCCEEDED",
            status_code=200,
            response_time_ms=60,
        ),
        Execution(
            monitor_id=sample_monitor.id,
            scheduled_at=now - timedelta(minutes=5),
            completed_at=now - timedelta(minutes=5),
            status="SUCCEEDED",
            status_code=200,
            response_time_ms=80,
        ),
        Execution(
            monitor_id=sample_monitor.id,
            scheduled_at=now - timedelta(minutes=3),
            completed_at=now - timedelta(minutes=3),
            status="FAILED",
            failure_code="WORKER_LOST",
        ),
        Execution(
            monitor_id=sample_monitor.id,
            scheduled_at=now - timedelta(minutes=1),
            completed_at=None,
            status="RUNNING",
        ),
    ])
    db_session.commit()

    headers = {"Authorization": f"Bearer {create_access_token(sample_user.id)}"}
    res = api_client.get(
        f"/api/v1/workspaces/{sample_workspace.id}/monitors/{sample_monitor.id}/analytics/summary",
        headers=headers,
    )
    assert res.status_code == 200
    body = res.json()
    assert body["total_executions"] == 2
    assert body["successful_executions"] == 2
    assert body["uptime_percentage"] == 100.0
    assert body["average_response_time_ms"] == 70.0


def test_monitor_anomaly_uses_most_recent_100_genuine_executions(
    api_client: TestClient,
    db_session: Session,
    sample_monitor: Monitor,
    sample_workspace: Workspace,
    sample_user: User,
):
    """GET /analytics/anomaly must inspect the most recent 100 genuine executions,
    not the oldest 100, and must exclude WORKER_LOST and RUNNING records."""
    now = datetime.now(UTC)

    # Insert 105 older normal baseline executions
    executions = [
        Execution(
            monitor_id=sample_monitor.id,
            scheduled_at=now - timedelta(minutes=200 - i),
            completed_at=now - timedelta(minutes=200 - i),
            status="SUCCEEDED",
            status_code=200,
            response_time_ms=80,
        )
        for i in range(105)
    ]
    # Add a severe recent latency + status spike at the end (most recent)
    executions.append(
        Execution(
            monitor_id=sample_monitor.id,
            scheduled_at=now - timedelta(minutes=2),
            completed_at=now - timedelta(minutes=2),
            status="FAILED",
            status_code=503,
            response_time_ms=4500,
            failure_code="ASSERTION_FAILURE",
        )
    )
    # Add a WORKER_LOST row after the spike — must be excluded
    executions.append(
        Execution(
            monitor_id=sample_monitor.id,
            scheduled_at=now - timedelta(minutes=1),
            completed_at=now - timedelta(minutes=1),
            status="FAILED",
            failure_code="WORKER_LOST",
        )
    )
    db_session.add_all(executions)
    db_session.commit()

    # Background training prepares the snapshot for GET /analytics/anomaly
    snapshot = train_monitor_anomaly_snapshot(db_session, monitor_id=sample_monitor.id, now=now)
    assert snapshot is not None
    assert snapshot.sample_count == 100

    headers = {"Authorization": f"Bearer {create_access_token(sample_user.id)}"}
    res = api_client.get(
        f"/api/v1/workspaces/{sample_workspace.id}/monitors/{sample_monitor.id}/analytics/anomaly",
        headers=headers,
    )
    assert res.status_code == 200
    body = res.json()
    assert body["is_anomaly"] is True
    assert body["label"] == "ANOMALY"
    assert body["model_version"] == "iforest-v1"


# ============================================================================
# 5. /executions/latest API: exclude RUNNING & WORKER_LOST, use nulls_last
# ============================================================================


def test_latest_execution_endpoint_excludes_running_and_worker_lost(
    api_client: TestClient,
    db_session: Session,
    sample_monitor: Monitor,
    sample_workspace: Workspace,
    sample_user: User,
):
    """GET /executions/latest must exclude RUNNING, QUEUED, PENDING, and WORKER_LOST."""
    now = datetime.now(UTC)

    exec_success = Execution(
        monitor_id=sample_monitor.id,
        scheduled_at=now - timedelta(minutes=5),
        completed_at=now - timedelta(minutes=5),
        status="SUCCEEDED",
        status_code=200,
        response_time_ms=90,
    )
    exec_worker_lost = Execution(
        monitor_id=sample_monitor.id,
        scheduled_at=now - timedelta(minutes=2),
        completed_at=now - timedelta(minutes=2),
        status="FAILED",
        failure_code="WORKER_LOST",
    )
    exec_running = Execution(
        monitor_id=sample_monitor.id,
        scheduled_at=now - timedelta(minutes=1),
        completed_at=None,
        status="RUNNING",
    )
    db_session.add_all([exec_success, exec_worker_lost, exec_running])
    db_session.commit()

    headers = {"Authorization": f"Bearer {create_access_token(sample_user.id)}"}
    res = api_client.get(
        f"/api/v1/workspaces/{sample_workspace.id}/monitors/{sample_monitor.id}/executions/latest",
        headers=headers,
    )
    assert res.status_code == 200
    body = res.json()
    assert body is not None
    assert body["id"] == str(exec_success.id)
    assert body["status"] == "SUCCEEDED"


def test_latest_execution_endpoint_null_completed_at_sorted_last(
    api_client: TestClient,
    db_session: Session,
    sample_monitor: Monitor,
    sample_workspace: Workspace,
    sample_user: User,
):
    """GET /executions/latest must sort rows with NULL completed_at after timestamped rows."""
    now = datetime.now(UTC)

    exec_succeeded = Execution(
        monitor_id=sample_monitor.id,
        scheduled_at=now - timedelta(minutes=5),
        completed_at=now - timedelta(minutes=5),
        status="SUCCEEDED",
        status_code=200,
        response_time_ms=75,
    )
    exec_null_completed = Execution(
        monitor_id=sample_monitor.id,
        scheduled_at=now - timedelta(minutes=1),
        completed_at=None,
        status="FAILED",
        failure_code="WORKER_ERROR",
    )
    db_session.add_all([exec_succeeded, exec_null_completed])
    db_session.commit()

    headers = {"Authorization": f"Bearer {create_access_token(sample_user.id)}"}
    res = api_client.get(
        f"/api/v1/workspaces/{sample_workspace.id}/monitors/{sample_monitor.id}/executions/latest",
        headers=headers,
    )
    assert res.status_code == 200
    body = res.json()
    assert body is not None
    assert body["id"] == str(exec_succeeded.id)


# ============================================================================
# 6. SLOW freshness gate & multi-monitor batch projection
# ============================================================================


def test_slow_state_not_triggered_by_stale_previous_execution(
    db_session: Session,
    sample_monitor: Monitor,
):
    """The SLOW state must not be triggered when the previous execution is outside the
    freshness window (i.e. it is a stale historical comparison point).

    Before the fix, build_monitor_response used recent_executions[1].response_time_ms
    regardless of its age. A very fast previous execution from days ago would falsely
    trigger SLOW on a healthy latency today.
    """
    now = datetime.now(UTC)

    # An old execution with very fast latency that is way outside the freshness window
    old_fast_exec = Execution(
        monitor_id=sample_monitor.id,
        scheduled_at=now - timedelta(hours=2),
        completed_at=now - timedelta(hours=2),
        status="SUCCEEDED",
        status_code=200,
        response_time_ms=50,  # 50ms baseline from 2 hours ago
    )
    # A fresh execution with somewhat higher latency (20% above old baseline)
    fresh_exec = Execution(
        monitor_id=sample_monitor.id,
        scheduled_at=now - timedelta(minutes=1),
        completed_at=now - timedelta(minutes=1),
        status="SUCCEEDED",
        status_code=200,
        response_time_ms=61,  # 22% above 50ms — would trigger SLOW if old baseline used
    )
    db_session.add_all([old_fast_exec, fresh_exec])
    db_session.commit()

    response = build_monitor_response(db_session, sample_monitor, compute_adaptive=True, now=now)
    # The previous execution is outside the freshness window so must NOT be used for SLOW detection
    assert response.adaptive_state == "STABLE", (
        f"Expected STABLE (previous execution is outside freshness window), got {response.adaptive_state}. "
        "The SLOW state must not be triggered by a stale historical comparison point."
    )
    assert response.adaptive_reason == "stable_success"


def test_slow_state_triggered_by_fresh_previous_execution(
    db_session: Session,
    sample_monitor: Monitor,
):
    """The SLOW state must be triggered when the previous execution IS within the freshness
    window and latency increased by >= 20%.
    """
    now = datetime.now(UTC)

    # Both executions are well within the freshness window
    fresh_prev = Execution(
        monitor_id=sample_monitor.id,
        scheduled_at=now - timedelta(minutes=4),
        completed_at=now - timedelta(minutes=4),
        status="SUCCEEDED",
        status_code=200,
        response_time_ms=100,  # baseline
    )
    fresh_latest = Execution(
        monitor_id=sample_monitor.id,
        scheduled_at=now - timedelta(minutes=1),
        completed_at=now - timedelta(minutes=1),
        status="SUCCEEDED",
        status_code=200,
        response_time_ms=125,  # 25% above baseline — must trigger SLOW
    )
    db_session.add_all([fresh_prev, fresh_latest])
    db_session.commit()

    response = build_monitor_response(db_session, sample_monitor, compute_adaptive=True, now=now)
    assert response.adaptive_state == "SLOW", (
        f"Expected SLOW (fresh previous execution, 25% latency increase), got {response.adaptive_state}."
    )
    assert response.adaptive_reason == "latency_increase"


def test_slow_state_not_triggered_when_previous_execution_failed(
    db_session: Session,
    sample_monitor: Monitor,
):
    """A fast FAILED execution (e.g. connection refused in 5ms) must not serve as
    the latency baseline to falsely mark the next SUCCEEDED execution as SLOW."""
    now = datetime.now(UTC)

    failed_prev = Execution(
        monitor_id=sample_monitor.id,
        scheduled_at=now - timedelta(minutes=2),
        completed_at=now - timedelta(minutes=2),
        status="FAILED",
        response_time_ms=5,
        failure_code="CONNECTION_ERROR",
    )
    succeeded_latest = Execution(
        monitor_id=sample_monitor.id,
        scheduled_at=now - timedelta(minutes=1),
        completed_at=now - timedelta(minutes=1),
        status="SUCCEEDED",
        status_code=200,
        response_time_ms=90,
    )
    db_session.add_all([failed_prev, succeeded_latest])
    db_session.commit()

    response = build_monitor_response(db_session, sample_monitor, compute_adaptive=True, now=now)
    assert response.adaptive_state == "STABLE"
    assert response.adaptive_reason == "stable_success"


def test_list_monitors_batch_projection_multiple_monitors(
    api_client: TestClient,
    db_session: Session,
    sample_workspace: Workspace,
    sample_user: User,
):
    """GET /monitors must accurately project adaptive states across multiple monitors
    via batch loading without N+1 per-monitor queries."""
    now = datetime.now(UTC)

    mon_stable = Monitor(
        workspace_id=sample_workspace.id,
        name="Stable API",
        url="https://api.example.com/stable",
        interval_seconds=300,
        is_active=True,
    )
    mon_failing = Monitor(
        workspace_id=sample_workspace.id,
        name="Failing API",
        url="https://api.example.com/failing",
        interval_seconds=300,
        is_active=True,
    )
    mon_unknown = Monitor(
        workspace_id=sample_workspace.id,
        name="New API",
        url="https://api.example.com/new",
        interval_seconds=300,
        is_active=True,
    )
    db_session.add_all([mon_stable, mon_failing, mon_unknown])
    db_session.flush()

    db_session.add_all([
        Execution(
            monitor_id=mon_stable.id,
            scheduled_at=now - timedelta(minutes=1),
            completed_at=now - timedelta(minutes=1),
            status="SUCCEEDED",
            status_code=200,
            response_time_ms=80,
        ),
        Execution(
            monitor_id=mon_failing.id,
            scheduled_at=now - timedelta(minutes=2),
            completed_at=now - timedelta(minutes=2),
            status="FAILED",
            failure_code="HTTP_500",
        ),
        Execution(
            monitor_id=mon_failing.id,
            scheduled_at=now - timedelta(minutes=1),
            completed_at=now - timedelta(minutes=1),
            status="FAILED",
            failure_code="HTTP_500",
        ),
    ])
    db_session.commit()

    headers = {"Authorization": f"Bearer {create_access_token(sample_user.id)}"}
    res = api_client.get(f"/api/v1/workspaces/{sample_workspace.id}/monitors", headers=headers)
    assert res.status_code == 200
    by_name = {item["name"]: item for item in res.json()}
    assert by_name["Stable API"]["adaptive_state"] == "STABLE"
    assert by_name["Failing API"]["adaptive_state"] == "FAILING"
    assert by_name["Failing API"]["adaptive_interval_seconds"] == 15
    assert by_name["New API"]["adaptive_state"] == "UNKNOWN"


# ============================================================================
# 7. Validation, Incident Guard, and Anomaly Zero-Variance Tests
# ============================================================================


def test_monitor_create_rejects_embedded_credentials():
    """MonitorCreate must reject URLs with embedded credentials."""
    with pytest.raises(ValidationError, match="credentials"):
        MonitorCreate(
            name="Credential Leak Monitor",
            url="https://user:secret@api.example.com/health",
        )


@pytest.mark.parametrize(
    "unsafe_url",
    [
        "http://localhost/health",
        "http://sub.localhost/health",
        "http://localhost./health",
        "http://127.0.0.1/health",
        "http://[::1]/health",
        "http://[fc00::1]/health",
        "http://[fd12:3456::1]/health",
        "http://[fe80::1]/health",
        "http://[::ffff:127.0.0.1]/health",
        "http://[::ffff:169.254.169.254]/health",
        "http://169.254.169.254/latest/meta-data",
        "http://10.0.0.1/internal",
        "http://192.168.1.10/status",
        "http://2130706433/health",
        "http://0x7f000001/health",
        "http://0177.0.0.1/health",
        "http://127.1/health",
    ],
)
def test_monitor_create_rejects_non_public_destinations(unsafe_url: str):
    """MonitorCreate must reject localhost, trailing-dot localhost, private/link-local IPv4/IPv6,
    IPv4-mapped IPv6, and alternative numeric IPv4 SSRF representations."""
    with pytest.raises(ValidationError, match="public"):
        MonitorCreate(
            name="Unsafe Destination Monitor",
            url=unsafe_url,
        )


def test_anomaly_detector_zero_variance_returns_zero_score():
    """Identical telemetry across >= 10 samples must report NORMAL with score 0.0."""
    result = detect_anomaly(
        response_times=[80.0] * 15,
        failure_rates=[0.0] * 15,
        status_changes=[0] * 15,
    )
    assert result.is_anomaly is False
    assert result.label == "NORMAL"
    assert result.score == 0.0


def test_evaluate_execution_ignores_non_terminal_statuses(
    db_session: Session,
    sample_monitor: Monitor,
):
    """evaluate_execution must ignore QUEUED/PENDING/RUNNING executions."""
    now = datetime.now(UTC)
    sample_monitor.failure_threshold = 1
    db_session.flush()

    queued_exec = Execution(
        monitor_id=sample_monitor.id,
        scheduled_at=now,
        status="RUNNING",
    )
    db_session.add(queued_exec)
    db_session.flush()

    incident = evaluate_execution(db_session, execution=queued_exec, monitor=sample_monitor)
    assert incident is None
    assert db_session.query(Incident).filter(Incident.monitor_id == sample_monitor.id).count() == 0
