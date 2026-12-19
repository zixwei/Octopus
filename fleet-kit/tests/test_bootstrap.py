import pytest
from fastapi.testclient import TestClient

from app import main


@pytest.fixture
def auth_override():
    main.app.dependency_overrides[main.require_tenant_auth] = lambda: {
        "tenant_id": "t1",
        "agent_id": None,
    }
    yield
    main.app.dependency_overrides.pop(main.require_tenant_auth, None)
    main.app.dependency_overrides.clear()


@pytest.fixture
def client(auth_override):
    with TestClient(main.app) as c:
        yield c


@pytest.fixture
def anon_client():
    main.app.dependency_overrides.clear()
    with TestClient(main.app) as c:
        yield c
    main.app.dependency_overrides.clear()


def _patch_services(monkeypatch, captured=None):
    monkeypatch.setattr(
        main,
        "_with_response_tier",
        lambda tenant_id, agent: {**agent, "response_tier": "standard"},
    )
    monkeypatch.setattr(
        main.registry,
        "list_agents",
        lambda tenant_id: [{"id": "a1"}, {"id": "a2"}],
    )
    monkeypatch.setattr(
        main.group_chat_service,
        "list_chats",
        lambda tenant_id, agent_id: [{"id": "gc1"}],
    )

    def fake_list_tasks(
        tenant_id,
        group_id=None,
        participant_agent_id=None,
        project_id=None,
        limit=200,
    ):
        if captured is not None:
            captured.append(limit)
        return [{"id": "task-1", "limit_seen": limit}]

    monkeypatch.setattr(main.orchestration, "list_tasks", fake_list_tasks)
    monkeypatch.setattr(
        main.room_ops_service,
        "needs_you",
        lambda tenant_id, limit=50: {"mentions": limit, "rooms": 0},
    )


def test_bootstrap_returns_all_four_sections(client, monkeypatch):
    _patch_services(monkeypatch)

    response = client.get("/bootstrap")

    assert response.status_code == 200
    body = response.json()
    assert set(body.keys()) == {"agents", "group_chats", "tasks", "needs_you"}
    assert body["agents"] == [
        {"id": "a1", "response_tier": "standard"},
        {"id": "a2", "response_tier": "standard"},
    ]
    assert body["group_chats"] == [{"id": "gc1"}]
    assert body["tasks"] == [{"id": "task-1", "limit_seen": 200}]
    assert body["needs_you"] == {"mentions": 50, "rooms": 0}


def test_bootstrap_tasks_limit_passed_through(client, monkeypatch):
    captured = []
    _patch_services(monkeypatch, captured=captured)

    response = client.get("/bootstrap", params={"tasks_limit": 5, "needs_limit": 10})

    assert response.status_code == 200
    body = response.json()
    assert captured == [5]
    assert body["tasks"][0]["limit_seen"] == 5
    assert body["needs_you"]["mentions"] == 10


def test_bootstrap_rejects_invalid_tasks_limit(client, monkeypatch):
    _patch_services(monkeypatch)

    response = client.get("/bootstrap", params={"tasks_limit": 0})

    assert response.status_code == 422


def test_bootstrap_rejects_invalid_tasks_limit_too_large(client, monkeypatch):
    _patch_services(monkeypatch)

    response = client.get("/bootstrap", params={"tasks_limit": 1001})

    assert response.status_code == 422


def test_bootstrap_requires_auth(anon_client):
    response = anon_client.get("/bootstrap")

    assert response.status_code in (401, 403)
