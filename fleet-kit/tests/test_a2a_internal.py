# A2A internal (2026-12-22): discovery / dispatch / result between
# agents already connected to this Hub. No public card, no external
# dispatch. Two-agent full chain + cross-tenant / non-participant
# negative cases (404, existence never leaks).
import json

import pytest
from conftest import admit_agent
from fastapi.testclient import TestClient

from app.identity.keyhash import hash_key, hash_key_map
from app.main import app
from app import storage as db


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "a2a-internal.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv(
        "AI_FLEET_TENANT_API_KEYS",
        json.dumps(hash_key_map(
            {"tenant-key-a": "tenant-a", "tenant-key-b": "tenant-b"})))
    monkeypatch.setenv(
        "AI_FLEET_AGENT_API_KEYS",
        json.dumps(hash_key_map({
            "key-worker": {"agent_id": "worker-a", "tenant_id": "tenant-a"},
            "key-helper": {"agent_id": "helper", "tenant_id": "tenant-a"},
            "key-outsider": {"agent_id": "outsider", "tenant_id": "tenant-a"},
            "key-foreign": {"agent_id": "foreign", "tenant_id": "tenant-b"},
        })))
    monkeypatch.setenv("AI_FLEET_OPERATOR_API_KEY", hash_key("operator-key"))
    import app.config as config
    config.DATABASE_PATH = str(db_path)
    db.init_db()
    yield


@pytest.fixture
def client():
    return TestClient(app)


TENANT_A = {"X-API-Key": "tenant-key-a"}
TENANT_B = {"X-API-Key": "tenant-key-b"}
WORKER = {"X-API-Key": "key-worker"}
HELPER = {"X-API-Key": "key-helper"}
OUTSIDER = {"X-API-Key": "key-outsider"}
FOREIGN = {"X-API-Key": "key-foreign"}


def _register(client, agent_id, capabilities, headers=TENANT_A,
              tenant_key="tenant-key-a"):
    r = client.post(
        "/agents",
        json={"agent_id": agent_id, "name": agent_id,
              "endpoint": f"http://{agent_id}",
              "capabilities": capabilities},
        headers=headers)
    assert r.status_code == 200, r.text
    admit_agent(client, tenant_key, agent_id,
                account_ref=f"test-subscription-{agent_id}")


def _setup(client):
    _register(client, "worker-a", ["summarize"])
    _register(client, "helper", ["classify"])
    _register(client, "outsider", ["summarize"])
    # Unsigned card -> UNVERIFIED, merged into discovery.
    r = client.post(
        "/agents/worker-a/card",
        json={"agent_id": "worker-a", "tenant_id": "tenant-a",
              "name": "worker-a", "capabilities": ["summarize"]},
        headers=TENANT_A)
    assert r.status_code == 200, r.text
    assert r.json()["verification_state"] == "UNVERIFIED"


def _dispatch(client):
    return client.post(
        "/a2a/dispatch",
        json={"agent_id": "worker-a", "title": "summarize this",
              "body": "please summarize",
              "client_idempotency_key": "a2a-internal-1"},
        headers=HELPER)


def test_discovery_filters_capability_and_merges_card(client):
    _setup(client)
    r = client.get("/a2a/agents", params={"capability": "summarize"},
                   headers=HELPER)
    assert r.status_code == 200, r.text
    agents = {a["agent_id"]: a for a in r.json()["agents"]}
    assert set(agents) == {"worker-a", "outsider"}
    assert agents["worker-a"]["card"]["verification_state"] == "UNVERIFIED"
    assert agents["outsider"]["card"] is None

    r = client.get("/a2a/agents", headers=HELPER)
    assert {a["agent_id"] for a in r.json()["agents"]} == {
        "worker-a", "helper", "outsider"}

    r = client.get("/a2a/agents", params={"capability": " "},
                   headers=HELPER)
    assert r.status_code == 400, r.text


def test_two_agent_full_chain_dispatch_receipt_result(client):
    _setup(client)
    # 1. helper discovers worker-a by capability.
    r = client.get("/a2a/agents", params={"capability": "summarize"},
                   headers=HELPER)
    assert "worker-a" in {a["agent_id"] for a in r.json()["agents"]}

    # 2. helper dispatches to worker-a; retry folds, never duplicates.
    r = _dispatch(client)
    assert r.status_code == 200, r.text
    task_id = r.json()["task_id"]
    correlation_id = r.json()["correlation_id"]
    assert r.json()["created_by_agent_id"] == "helper"
    assert r.json()["stored"] is True
    r = _dispatch(client)
    assert r.status_code == 200, r.text
    assert r.json()["task_id"] == task_id
    assert r.json()["stored"] is False

    # No result yet -> 404, not an empty success.
    r = client.get(f"/a2a/tasks/{task_id}/result", headers=HELPER)
    assert r.status_code == 404, r.text

    # 3. worker-a returns task.result pinned to the correlation.
    r = client.post(
        f"/tasks/{task_id}/messages",
        json={"sender_agent_id": "worker-a",
              "recipient_agent_id": "helper",
              "event_type": "task.result",
              "payload": {"text": "summary done"},
              "correlation_id": correlation_id},
        headers=WORKER)
    assert r.status_code == 200, r.text
    message_id = r.json()["message"]["message_id"]

    # 4. helper receipts the result message.
    r = client.post(
        f"/tasks/{task_id}/messages/{message_id}/receipt",
        json={"recipient_agent_id": "helper"}, headers=HELPER)
    assert r.status_code == 200, r.text
    assert r.json()["stored"] is True

    # 5. helper reads the result back through the A2A surface.
    r = client.get(f"/a2a/tasks/{task_id}/result",
                   params={"correlation_id": correlation_id},
                   headers=HELPER)
    assert r.status_code == 200, r.text
    assert r.json()["correlation_id"] == correlation_id
    assert r.json()["result"]["payload"] == {"text": "summary done"}
    assert r.json()["result"]["sender_agent_id"] == "worker-a"


def test_cross_tenant_and_non_participant_never_leak(client):
    _setup(client)
    _register(client, "foreign", ["summarize"], headers=TENANT_B,
              tenant_key="tenant-key-b")
    task_id = _dispatch(client).json()["task_id"]
    r = client.post(
        f"/tasks/{task_id}/messages",
        json={"sender_agent_id": "worker-a",
              "recipient_agent_id": "helper",
              "event_type": "task.result",
              "payload": {"text": "secret summary"}},
        headers=WORKER)
    assert r.status_code == 200, r.text

    # Cross-tenant discovery sees only its own tenant.
    r = client.get("/a2a/agents", params={"capability": "summarize"},
                   headers=FOREIGN)
    assert {a["agent_id"] for a in r.json()["agents"]} == {"foreign"}

    # Cross-tenant result read: same 404 as unknown id.
    r = client.get(f"/a2a/tasks/{task_id}/result", headers=FOREIGN)
    assert r.status_code == 404, r.text
    r = client.get(f"/a2a/tasks/{task_id}/result", headers=TENANT_B)
    assert r.status_code == 404, r.text

    # Same-tenant non-participant agent: same 404.
    r = client.get(f"/a2a/tasks/{task_id}/result", headers=OUTSIDER)
    assert r.status_code == 404, r.text

    # Cross-tenant dispatch to a tenant-a agent never lands.
    r = client.post(
        "/a2a/dispatch",
        json={"agent_id": "worker-a", "title": "cross tenant"},
        headers=FOREIGN)
    assert r.status_code in (400, 403, 404), r.text


def test_discovery_presence_dispatchable_and_available(client):
    _setup(client)
    # worker-a heartbeats -> online; helper never seen -> offline but
    # still dispatchable (offline Active queues / can be woken).
    r = client.post("/agents/worker-a/heartbeat", json={},
                    headers=WORKER)
    assert r.status_code == 200, r.text
    # outsider suspended -> not dispatchable.
    r = client.post("/agents/outsider/suspend", headers=TENANT_A)
    assert r.status_code == 200, r.text

    r = client.get("/a2a/agents", headers=HELPER)
    assert r.status_code == 200, r.text
    agents = {a["agent_id"]: a for a in r.json()["agents"]}
    assert agents["worker-a"]["presence"] == "online"
    assert agents["worker-a"]["presence_state"] == "online"
    assert agents["worker-a"]["last_seen_at"]
    assert agents["worker-a"]["dispatchable"] is True
    assert agents["helper"]["presence"] == "offline"
    assert agents["helper"]["dispatchable"] is True
    assert agents["outsider"]["status"] == "Suspended"
    assert agents["outsider"]["dispatchable"] is False

    # available=true keeps only dispatchable, capability still applies.
    r = client.get("/a2a/agents",
                   params={"capability": "summarize",
                           "available": "true"},
                   headers=HELPER)
    assert {a["agent_id"] for a in r.json()["agents"]} == {"worker-a"}
    r = client.get("/a2a/agents", params={"available": "true"},
                   headers=HELPER)
    assert {a["agent_id"] for a in r.json()["agents"]} == {
        "worker-a", "helper"}


def test_dispatch_body_message_is_audit_attributed(client):
    # Regression (real-Hub two-agent demo): the task.body message
    # written by dispatch had no message.send audit entry, so the
    # T09 correlation check reported it unattributed.
    _setup(client)
    task_id = _dispatch(client).json()["task_id"]
    # Folded retry must not double-audit the body either.
    _dispatch(client)
    r = client.get(f"/tasks/{task_id}/correlation", headers=TENANT_A)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["messages_total"] >= 1
    assert body["messages_attributed"] == body["messages_total"], body
    assert body["ok"] is True, body
