"""S1C02: Stage 1 capability 2 - capability description and online status.

Capabilities register verbatim and read back via single-get and list;
presence derives from the last heartbeat (online iff seen within
ONLINE_THRESHOLD_SECONDS, else offline) and transitions reproducibly.

Auth note (verified against app/identity _check_client_key): an agent
credential is live only while its agent is registered in its own tenant
and Active, so heartbeat tests must approve the worker first, and an
unregistered agent's heartbeat is refused 401 at auth, never 404.
"""
import json
from datetime import datetime, timedelta, timezone

import pytest
from conftest import admit_agent
from fastapi.testclient import TestClient

from app.identity.keyhash import hash_key, hash_key_map
from app.main import app


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "s1c02.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv(
        "AI_FLEET_TENANT_API_KEYS",
        json.dumps(hash_key_map({"tenant-key-a": "tenant-a", "tenant-key-b": "tenant-b"})),
    )
    monkeypatch.setenv(
        "AI_FLEET_AGENT_API_KEYS",
        json.dumps(hash_key_map({"key-worker": {"agent_id": "worker-a", "tenant_id": "tenant-a"}})),
    )
    monkeypatch.setenv("AI_FLEET_OPERATOR_API_KEY", hash_key("operator-key"))

    import app.config as config
    config.DATABASE_PATH = str(db_path)

    from app import storage as db
    db.init_db()
    yield


@pytest.fixture
def client():
    return TestClient(app)


TENANT_HEADERS = {"X-API-Key": "tenant-key-a"}
OTHER_TENANT_HEADERS = {"X-API-Key": "tenant-key-b"}
WORKER_HEADERS = {"X-API-Key": "key-worker"}


def _register(client, agent_id, headers=TENANT_HEADERS, capabilities=None, name=None, endpoint=None):
    body = {
        "agent_id": agent_id,
        "name": name or f"{agent_id}-name",
        "endpoint": endpoint or f"http://{agent_id}.local",
    }
    if capabilities is not None:
        body["capabilities"] = capabilities
    return client.post("/agents", json=body, headers=headers)


def _approve(client, agent_id, headers=TENANT_HEADERS):
    # #c98gun: approval now needs a verified subscription + owner
    # confirmation; callers ignore the return value.
    return admit_agent(
        client,
        headers["X-API-Key"],
        agent_id,
        account_ref=f"test-subscription-{agent_id}",
    )


def test_get_single_agent_returns_capabilities(client):
    resp = _register(client, "agent-1", capabilities=["summarize", "translate"])
    assert resp.status_code == 200

    resp = client.get("/agents/agent-1", headers=TENANT_HEADERS)
    assert resp.status_code == 200
    assert resp.json()["capabilities"] == ["summarize", "translate"]


def test_list_agents_returns_capabilities(client):
    _register(client, "agent-2", capabilities=["classify"])

    resp = client.get("/agents", headers=TENANT_HEADERS)
    assert resp.status_code == 200
    match = next(a for a in resp.json() if a["agent_id"] == "agent-2")
    assert match["capabilities"] == ["classify"]


def test_register_without_capabilities_defaults_to_empty_list(client):
    resp = _register(client, "agent-3")
    assert resp.status_code == 200

    resp = client.get("/agents/agent-3", headers=TENANT_HEADERS)
    assert resp.json()["capabilities"] == []


def test_heartbeat_sets_presence_online(client):
    _register(client, "worker-a", capabilities=["summarize"])
    _approve(client, "worker-a")

    resp = client.post("/agents/worker-a/heartbeat", headers=WORKER_HEADERS)
    assert resp.status_code == 200
    body = resp.json()
    assert body["presence"] == "online"
    assert body["last_seen_at"]


def test_agent_without_heartbeat_is_offline(client):
    _register(client, "agent-5")

    resp = client.get("/agents/agent-5", headers=TENANT_HEADERS)
    assert resp.json()["presence"] == "offline"


def test_stale_last_seen_is_offline(client):
    _register(client, "agent-6")

    from app import storage as db

    from app.registry import ONLINE_THRESHOLD_SECONDS

    stale = (datetime.now(timezone.utc)
             - timedelta(seconds=ONLINE_THRESHOLD_SECONDS + 61)).isoformat()
    db.set_agent_last_seen("agent-6", stale, tenant_id="tenant-a")

    resp = client.get("/agents/agent-6", headers=TENANT_HEADERS)
    assert resp.json()["presence"] == "offline"


def test_presence_transitions_online_to_offline(client):
    _register(client, "worker-a")
    _approve(client, "worker-a")

    resp = client.post("/agents/worker-a/heartbeat", headers=WORKER_HEADERS)
    assert resp.json()["presence"] == "online"

    from app import storage as db

    from app.registry import ONLINE_THRESHOLD_SECONDS

    stale = (datetime.now(timezone.utc)
             - timedelta(seconds=ONLINE_THRESHOLD_SECONDS + 61)).isoformat()
    db.set_agent_last_seen("worker-a", stale, tenant_id="tenant-a")

    resp = client.get("/agents/worker-a", headers=TENANT_HEADERS)
    assert resp.json()["presence"] == "offline"


def test_heartbeat_unregistered_agent_returns_401(client):
    # No agent registered: the key-worker's credential is dead until its
    # agent is registered and Active (identity._check_client_key), so auth
    # refuses 401 before the route's 404 branch can run.
    resp = client.post("/agents/worker-a/heartbeat", headers=WORKER_HEADERS)
    assert resp.status_code == 401


def test_heartbeat_for_another_agent_returns_403(client):
    _register(client, "agent-9")
    _register(client, "worker-a")
    _approve(client, "worker-a")

    resp = client.post("/agents/agent-9/heartbeat", headers=WORKER_HEADERS)
    assert resp.status_code == 403


def test_heartbeat_with_tenant_key_returns_401(client):
    _register(client, "worker-a")

    resp = client.post("/agents/worker-a/heartbeat", headers=TENANT_HEADERS)
    assert resp.status_code == 401


def test_cross_tenant_get_single_agent_returns_404(client):
    _register(client, "agent-11")

    resp = client.get("/agents/agent-11", headers=OTHER_TENANT_HEADERS)
    assert resp.status_code == 404
