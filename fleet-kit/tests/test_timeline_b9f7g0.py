"""Buildathon Skill Router timeline (#b9f7g0): GET /tasks/{id}/timeline
and /fleet/tasks/{id}/timeline merge the ledger chain, delivery ACK
state, fleet lease/attempts, the current heartbeat row, the audit
summary and the cost summary into one read model.

Covers: hub chain aggregation + ACK latency, router-event contract
(category/label + detail sanitisation), unknown event tolerance,
fleet lease/attempts/heartbeat + hub<->fleet link merge, gaps
honesty (heartbeat history missing is reported, never faked),
audit/cost merge, and the ledger visibility rules (cross-tenant and
non-participant agent both 404).
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
from conftest import admit_agent

import pytest
from fastapi.testclient import TestClient

from app.identity.keyhash import hash_key, hash_key_map

TENANT_KEYS = {"key-a": "tenant-a", "key-b": "tenant-b"}
AGENT_KEYS = {
    "key-coder": {"agent_id": "coder", "tenant_id": "tenant-a"},
    "key-reviewer": {"agent_id": "reviewer", "tenant_id": "tenant-a"},
    "key-outsider": {"agent_id": "outsider", "tenant_id": "tenant-a"},
}
ADMIN = {"X-API-Key": "key-a"}
OTHER = {"X-API-Key": "key-b"}
CODER = {"X-API-Key": "key-coder"}
REVIEWER = {"X-API-Key": "key-reviewer"}
OUTSIDER = {"X-API-Key": "key-outsider"}


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "timeline.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS", json.dumps(hash_key_map(TENANT_KEYS)))
    monkeypatch.setenv("AI_FLEET_AGENT_API_KEYS", json.dumps(hash_key_map(AGENT_KEYS)))
    monkeypatch.setenv("AI_FLEET_OPERATOR_API_KEY", hash_key("op-key-tl"))
    import app.config as config
    config.DATABASE_PATH = str(db_path)
    from app import storage as db
    db.init_db()
    yield db_path


@pytest.fixture
def client():
    from app.main import app
    c = TestClient(app)
    for agent_id in ("coder", "reviewer", "outsider"):
        r = c.post("/agents", json={"agent_id": agent_id, "name": agent_id,
                                    "endpoint": f"http://{agent_id}"}, headers=ADMIN)
        assert r.status_code == 200, r.text
        admit_agent(c, "key-a", agent_id, account_ref=f"tl-sub-{agent_id}")
    return c


def _hub_task(client):
    r = client.post("/tasks", json={"agent_id": "coder", "title": "job",
                                    "body": "do it"}, headers=ADMIN)
    assert r.status_code == 200, r.text
    return r.json()["task_id"]


def _timeline(client, task_id, fleet=False, headers=ADMIN):
    path = (f"/fleet/tasks/{task_id}/timeline" if fleet
            else f"/tasks/{task_id}/timeline")
    r = client.get(path, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def test_hub_chain_aggregation_and_ack_latency(client):
    task_id = _hub_task(client)
    did = client.get("/deliveries/mine?status=pending",
                     headers=CODER).json()[0]["delivery_id"]
    assert client.post(f"/deliveries/{did}/ack", headers=CODER).status_code == 200
    assert client.post(f"/tasks/{task_id}/status",
                       json={"status": "working"}, headers=CODER).status_code == 200
    assert client.post(f"/tasks/{task_id}/status",
                       json={"status": "completed"}, headers=CODER).status_code == 200

    tl = _timeline(client, task_id)
    kinds = [e["event_type"] for e in tl["entries"]]
    assert kinds[:2] == ["dispatched", "ack"], kinds
    assert "delivered" in kinds
    labels = {e["event_type"]: e["label"] for e in tl["entries"]}
    assert labels["dispatched"] == "派活" and labels["ack"] == "已确认收到"
    cats = {e["event_type"]: e["category"] for e in tl["entries"]}
    assert cats["dispatched"] == "dispatch" and cats["ack"] == "ack"
    assert tl["ack_summary"]["acked"] >= 1
    assert tl["ack_summary"]["first_ack_latency_seconds"] is not None
    assert tl["ack_summary"]["first_ack_latency_seconds"] >= 0
    assert tl["result"]["event_type"] == "delivered"
    # Honest gaps: no fleet task, no router events yet; heartbeat gap
    # only appears when a heartbeat row exists.
    assert "no_fleet_task" in tl["gaps"]
    assert "no_router_events" in tl["gaps"]
    assert "heartbeat_history_missing" not in tl["gaps"]
    assert tl["heartbeat_current"] is None
    assert tl["lease"]["lease_state"] == "none"


def test_router_events_sanitised_and_unknown_tolerated(client):
    from app import storage as db
    task_id = _hub_task(client)
    db.record_ledger(tenant_id="tenant-a", task_id=task_id,
                     event_type="skill_search", actor="router",
                     detail={"query": "ui",
                             "hits": [{"slug": "ui", "score": 0.9}],
                             "api_token": "must-not-leak"})
    db.record_ledger(tenant_id="tenant-a", task_id=task_id,
                     event_type="skill_selected", actor="router",
                     detail={"slug": "ui", "score": 0.9, "reason": "best fit",
                             "nested": {"password": "must-not-leak"}})
    db.record_ledger(tenant_id="tenant-a", task_id=task_id,
                     event_type="risk_blocked", actor="router",
                     detail={"slug": "evil", "risk": "high", "reason": "x"})
    db.record_ledger(tenant_id="tenant-a", task_id=task_id,
                     event_type="brand_new_event", actor="router",
                     detail={"note": "future"})

    tl = _timeline(client, task_id)
    by_type = {e["event_type"]: e for e in tl["entries"]}
    assert by_type["skill_search"]["category"] == "router"
    assert by_type["skill_search"]["label"] == "技能检索"
    assert by_type["skill_selected"]["label"] == "技能选中"
    assert by_type["risk_blocked"]["label"] == "风险拦截"
    assert by_type["brand_new_event"]["category"] == "other"
    assert by_type["brand_new_event"]["label"] == "brand_new_event"
    blob = json.dumps(tl, ensure_ascii=False)
    assert "must-not-leak" not in blob
    assert by_type["skill_selected"]["detail"]["slug"] == "ui"
    assert "no_router_events" not in tl["gaps"]


def test_fleet_lease_attempts_heartbeat_and_hub_link_merge(client):
    hub_id = _hub_task(client)
    r = client.post("/fleet/tasks",
                    json={"task_id": "T-1", "title": "job",
                          "reviewer": "reviewer", "assignee": "coder",
                          "hub_task_id": hub_id},
                    headers=ADMIN)
    assert r.status_code == 200, r.text
    claim = client.post("/fleet/tasks/T-1/claim", json={}, headers=CODER)
    assert claim.status_code == 200, claim.text
    attempt = claim.json()["attempt_id"]
    hb = client.post("/fleet/heartbeat",
                     json={"status": "working", "attempt_id": attempt,
                           "progress": "halfway"}, headers=CODER)
    assert hb.status_code == 200, hb.text

    tl = _timeline(client, "T-1", fleet=True)
    assert tl["fleet_task_id"] == "T-1"
    assert tl["hub_task_id"] == hub_id
    assert tl["lease"]["holder"] == "coder"
    assert tl["lease"]["lease_state"] == "active"
    assert tl["lease"]["seconds_remaining"] > 0
    assert [a["attempt_id"] for a in tl["attempts"]] == [attempt]
    assert tl["heartbeat_current"]["role"] == "coder"
    assert tl["heartbeat_current"]["progress"] == "halfway"
    # Attempt 2: claim + heartbeat beats are in history, so the gap is
    # gone and the beats join the entry flow.
    assert "heartbeat_history_missing" not in tl["gaps"]
    assert [b["progress"] for b in tl["heartbeat_history"]] == [
        "claimed", "halfway"]
    kinds = [e["event_type"] for e in tl["entries"]]
    assert "dispatched" in kinds and "claimed" in kinds
    assert kinds.count("heartbeat") == 2

    # The hub side sees the same merged chain through the link.
    hub_tl = _timeline(client, hub_id)
    assert hub_tl["fleet_task_id"] == "T-1"
    assert hub_tl["lease"]["holder"] == "coder"
    assert [a["attempt_id"] for a in hub_tl["attempts"]] == [attempt]
    hub_kinds = [e["event_type"] for e in hub_tl["entries"]]
    assert "claimed" in hub_kinds  # fleet rows merged in
    assert [b["progress"] for b in hub_tl["heartbeat_history"]] == [
        "claimed", "halfway"]  # fleet heartbeat history merged in too


def test_audit_and_cost_summaries_merge(client):
    task_id = _hub_task(client)
    # Self-reported rows are recorded by the member itself; the owner
    # records hub_measured (legacy hub_metered folds into it).
    r = client.post("/costs", json={"agent_id": "coder", "task_id": task_id,
                                    "tier": "self_reported",
                                    "amount_cents": 150}, headers=CODER)
    assert r.status_code == 201, r.text
    r = client.post("/costs", json={"agent_id": "coder", "task_id": task_id,
                                    "tier": "hub_metered",
                                    "amount_cents": 50}, headers=ADMIN)
    assert r.status_code == 201, r.text
    # A cost row for another task must not leak into this timeline.
    other = _hub_task(client)
    r = client.post("/costs", json={"agent_id": "coder", "task_id": other,
                                    "tier": "self_reported",
                                    "amount_cents": 999}, headers=CODER)
    assert r.status_code == 201, r.text

    tl = _timeline(client, task_id)
    assert tl["cost_summary"]["total_cents"] == 200
    assert tl["cost_summary"]["by_tier"]["self_reported"] == 150
    assert tl["cost_summary"]["by_tier"]["hub_measured"] == 50
    assert tl["cost_summary"]["count"] == 2
    assert tl["audit_summary"]["count"] >= 1
    assert tl["audit_summary"]["latest_seq"] is not None
    assert tl["audit_summary"]["entries"]


def test_timeline_visibility_matches_ledger(client):
    task_id = _hub_task(client)
    # Cross-tenant: 404, existence not leaked.
    assert client.get(f"/tasks/{task_id}/timeline",
                      headers=OTHER).status_code == 404
    # Non-participant agent in the same tenant: 404.
    assert client.get(f"/tasks/{task_id}/timeline",
                      headers=OUTSIDER).status_code == 404
    # Participant agent: 200.
    assert client.get(f"/tasks/{task_id}/timeline",
                      headers=CODER).status_code == 200

    r = client.post("/fleet/tasks",
                    json={"task_id": "T-2", "title": "job",
                          "reviewer": "reviewer", "assignee": "coder"},
                    headers=ADMIN)
    assert r.status_code == 200, r.text
    assert client.get("/fleet/tasks/T-2/timeline",
                      headers=OUTSIDER).status_code == 404
    assert client.get("/fleet/tasks/T-2/timeline",
                      headers=REVIEWER).status_code == 200
    assert client.get("/fleet/tasks/nope/timeline",
                      headers=ADMIN).status_code == 404
