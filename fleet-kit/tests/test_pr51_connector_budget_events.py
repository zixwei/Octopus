"""PR #51 P2-1: connector.* / budget.* outbox events.

Same contract as the #yrqyzz hooks (tests/test_yrqyzz_events_stream.py):
the outbox row is written in the same SQLite transaction as the business
write, under the resource owner's tenant, with a dense per-tenant
tenant_seq; no-op transitions write nothing; existing endpoints and
existing event payloads are unchanged.
"""
import json

import pytest
from fastapi.testclient import TestClient

from app import config
from app import storage as db
from app.identity.keyhash import hash_key, hash_key_map
from app.main import app

KEY_A = "pr51-key-a"
KEY_B = "pr51-key-b"
OPERATOR_KEY = "pr51-operator-key"


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    config.DATABASE_PATH = str(tmp_path / "fleet.db")
    db.init_db()
    monkeypatch.setenv(
        "AI_FLEET_TENANT_API_KEYS",
        json.dumps(hash_key_map({KEY_A: "tenant-a", KEY_B: "tenant-b"})),
    )
    monkeypatch.setenv("AI_FLEET_AGENT_API_KEYS", json.dumps({}))
    monkeypatch.setenv("AI_FLEET_OPERATOR_API_KEY", hash_key(OPERATOR_KEY))
    yield


@pytest.fixture
def client():
    return TestClient(app)


def _connector(connector_id="conn-1"):
    return {
        "connector_id": connector_id,
        "vendor": "acme",
        "api_type": "REST",
        "protocol_version": "v1",
        "sdk_version": "1.0.0",
        "connector_version": "0.1.0",
        "auth_method": "api_key",
        "endpoint": "https://api.acme.example/v1",
    }


def _rows(tenant_id, prefix):
    return [
        r for r in db.list_hub_events_after(0, tenant_id=tenant_id)
        if r["event_type"].startswith(prefix)
    ]


def test_connector_register_enable_disable_emit_events(client):
    h = {"X-API-Key": KEY_A}
    assert client.post("/connectors", json=_connector(), headers=h).status_code == 200
    assert client.post("/connectors/conn-1/enable", headers=h).status_code == 200
    assert client.post("/connectors/conn-1/disable", headers=h).status_code == 200
    rows = _rows("tenant-a", "connector.")
    assert [r["event_type"] for r in rows] == [
        "connector.registered",
        "connector.status.changed",
        "connector.status.changed",
    ]
    payloads = [json.loads(r["envelope_json"])["payload"] for r in rows]
    assert payloads[1] == {"connector_id": "conn-1", "from": "Pending", "to": "Active"}
    assert payloads[2] == {"connector_id": "conn-1", "from": "Active", "to": "Disabled"}
    assert all(r["task_id"] == "conn-1" for r in rows)
    # Dense per-tenant cursor, as for every other outbox row.
    assert [r["tenant_seq"] for r in rows] == [1, 2, 3]


def test_connector_events_are_tenant_isolated(client):
    assert client.post("/connectors", json=_connector(), headers={"X-API-Key": KEY_A}).status_code == 200
    # tenant-b cannot see or move tenant-a's connector, and gets no rows.
    assert client.post("/connectors/conn-1/enable", headers={"X-API-Key": KEY_B}).status_code == 404
    assert _rows("tenant-b", "") == []
    body = client.get("/events", headers={"X-API-Key": KEY_B}).json()
    assert body["events"] == []


def test_connector_noop_status_writes_no_event(client):
    h = {"X-API-Key": KEY_A}
    client.post("/connectors", json=_connector(), headers=h)
    client.post("/connectors/conn-1/enable", headers=h)
    db.set_connector_status("conn-1", "Active", tenant_id="tenant-a")
    assert len(_rows("tenant-a", "connector.status.changed")) == 1


def test_budget_limit_cost_pause_emit_events(client):
    db.set_budget_limit("tenant-a", 100)
    db.insert_budget_event("tenant-a", "cost", task_id="t1", amount_cents=40, usage_after_cents=40, limit_cents=100)
    db.insert_budget_event("tenant-a", "pause", task_id="t2", amount_cents=0, usage_after_cents=120, limit_cents=100)
    rows = _rows("tenant-a", "budget.")
    assert [r["event_type"] for r in rows] == ["budget.limit.changed", "budget.cost", "budget.pause"]
    assert json.loads(rows[0]["envelope_json"])["payload"] == {"tenant_id": "tenant-a", "limit_cents": 100}
    cost = json.loads(rows[1]["envelope_json"])["payload"]
    assert cost["amount_cents"] == 40 and cost["usage_after_cents"] == 40
    assert _rows("tenant-b", "") == []


def test_budget_events_reach_rest_catchup_with_outbox_type(client):
    db.set_budget_limit("tenant-a", 100)
    body = client.get("/events", headers={"X-API-Key": KEY_A}).json()
    assert [(e["event_type"], e["seq"]) for e in body["events"]] == [("budget.limit.changed", 1)]


def test_existing_budget_and_connector_responses_unchanged(client):
    h = {"X-API-Key": KEY_A}
    created = client.post("/connectors", json=_connector(), headers=h).json()
    assert created["connector_id"] == "conn-1" and created["status"] == "Pending"
    summary = client.get("/budgets/tenant-a", headers=h).json()
    assert set(summary) == {"tenant_id", "usage_cents", "limit_cents", "remaining_cents"}
