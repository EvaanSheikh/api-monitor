from collections.abc import Generator
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.security import create_access_token, hash_password
from app.db.session import get_db
from app.main import app
from app.models.monitor import Execution, Incident, Monitor
from app.models.user import User
from app.models.workspace import Workspace, WorkspaceMember


@pytest.fixture
def client(db_session: Session) -> Generator[TestClient, None, None]:
    def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


@pytest.fixture
def two_tenants(db_session: Session):
    # Tenant A
    user_a = User(email="user_a@example.com", password_hash=hash_password("password123456"))
    ws_a = Workspace(name="Workspace A")
    db_session.add_all([user_a, ws_a])
    db_session.flush()

    member_a = WorkspaceMember(workspace_id=ws_a.id, user_id=user_a.id, role="owner")
    mon_a = Monitor(
        workspace_id=ws_a.id,
        name="Monitor A",
        url="https://api.example.com/a",
        method="GET",
        interval_seconds=300,
        timeout_seconds=10,
        expected_status_code=200,
        is_active=True,
    )
    db_session.add_all([member_a, mon_a])
    db_session.flush()

    # Tenant B
    user_b = User(email="user_b@example.com", password_hash=hash_password("password123456"))
    ws_b = Workspace(name="Workspace B")
    db_session.add_all([user_b, ws_b])
    db_session.flush()

    member_b = WorkspaceMember(workspace_id=ws_b.id, user_id=user_b.id, role="owner")
    mon_b = Monitor(
        workspace_id=ws_b.id,
        name="Monitor B",
        url="https://api.example.com/b",
        method="GET",
        interval_seconds=300,
        timeout_seconds=10,
        expected_status_code=200,
        is_active=True,
    )
    db_session.add_all([member_b, mon_b])
    db_session.flush()

    # Create Execution & Incident in Workspace B
    now = datetime.now(UTC)
    exec_b = Execution(
        monitor_id=mon_b.id,
        scheduled_at=now,
        completed_at=now,
        status="SUCCEEDED",
        status_code=200,
        response_time_ms=100,
    )
    inc_b = Incident(
        monitor_id=mon_b.id,
        status="OPEN",
        is_active=True,
        failure_code="HTTP_500",
    )
    db_session.add_all([exec_b, inc_b])
    db_session.commit()

    return {
        "user_a": user_a,
        "token_a": create_access_token(user_a.id),
        "ws_a": ws_a,
        "mon_a": mon_a,
        "user_b": user_b,
        "token_b": create_access_token(user_b.id),
        "ws_b": ws_b,
        "mon_b": mon_b,
        "exec_b": exec_b,
        "inc_b": inc_b,
    }


def test_user_a_cannot_access_workspace_b_monitors(client, two_tenants):
    headers = {"Authorization": f"Bearer {two_tenants['token_a']}"}
    response = client.get(
        f"/api/v1/workspaces/{two_tenants['ws_b'].id}/monitors",
        headers=headers,
    )
    assert response.status_code == 404
    assert response.json()["detail"] == "Workspace not found"


def test_user_a_cannot_read_workspace_b_monitor_by_id(client, two_tenants):
    headers = {"Authorization": f"Bearer {two_tenants['token_a']}"}
    response = client.put(
        f"/api/v1/workspaces/{two_tenants['ws_b'].id}/monitors/{two_tenants['mon_b'].id}",
        json={
            "name": "Tampered",
            "url": "https://api.example.com/b",
            "method": "GET",
            "interval_seconds": 60,
            "timeout_seconds": 5,
            "expected_status_code": 200,
        },
        headers=headers,
    )
    assert response.status_code == 404


def test_user_a_cannot_delete_workspace_b_monitor(client, two_tenants):
    headers = {"Authorization": f"Bearer {two_tenants['token_a']}"}
    response = client.delete(
        f"/api/v1/workspaces/{two_tenants['ws_b'].id}/monitors/{two_tenants['mon_b'].id}",
        headers=headers,
    )
    assert response.status_code == 404


def test_user_a_cannot_access_workspace_b_executions(client, two_tenants):
    headers = {"Authorization": f"Bearer {two_tenants['token_a']}"}
    response = client.get(
        f"/api/v1/workspaces/{two_tenants['ws_b'].id}/monitors/{two_tenants['mon_b'].id}/executions",
        headers=headers,
    )
    assert response.status_code == 404


def test_user_a_cannot_access_workspace_b_incidents(client, two_tenants):
    headers = {"Authorization": f"Bearer {two_tenants['token_a']}"}
    response = client.get(
        f"/api/v1/workspaces/{two_tenants['ws_b'].id}/incidents",
        headers=headers,
    )
    assert response.status_code == 404


def test_user_a_cannot_access_workspace_b_analytics(client, two_tenants):
    headers = {"Authorization": f"Bearer {two_tenants['token_a']}"}
    response = client.get(
        f"/api/v1/workspaces/{two_tenants['ws_b'].id}/analytics/summary",
        headers=headers,
    )
    assert response.status_code == 404
