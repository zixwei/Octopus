"""One-click routine approve (decision inbox).

POST /approvals/approve-all-routine grants the tenant's pending
routine approvals in one transaction; action cards, budget,
workflow, blacklist and spelling variants stay pending. Per-row
approval.decided events, event set == granted set under a
count-preserving concurrent swap (same construction as #354 void).
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest
from fastapi.testclient import TestClient

from app import approvals as svc
from app import config, storage
from app.identity.keyhash import hash_key, hash_key_map

ADMIN = {"X-API-Key": "tkey-a"}
ADMIN_B = {"X-API-Key": "tkey-b"}
AGENT_HDR = {"X-API-Key": "agent-key"}
OPERATOR_HDR = {"X-API-Key": "operator-key"}
TENANT = "tenant-a"


@pytest.fixture()
def hub(tmp_path, monkeypatch):
    db_path = tmp_path / "one_click.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS", json.dumps(hash_key_map(
        {"tkey-a": TENANT, "tkey-b": "tenant-b"})))
    monkeypatch.setenv("AI_FLEET_AGENT_API_KEYS", json.dumps(hash_key_map(
        {"agent-key": {"agent_id": "agent-1", "tenant_id": TENANT}})))
    monkeypatch.setenv("AI_FLEET_OPERATOR_API_KEY", hash_key("operator-key"))
    monkeypatch.delenv("OCTOPUS_MCP_EMERGENCY_STOP", raising=False)
    monkeypatch.setattr(config, "DATABASE_PATH", str(db_path))
    storage.init_db()
    from app.main import app
    with TestClient(app) as client:
        from conftest import admit_agent
        r = client.post("/agents", headers=ADMIN, json={
            "agent_id": "agent-1", "name": "agent-1",
            "endpoint": "http://agent-1"})
        assert r.status_code == 200, r.text
        admit_agent(client, "tkey-a", "agent-1", account_ref="one-click")
        yield client


def _decided_events(tenant_id=TENANT):
    return [
        json.loads(r["envelope_json"])
        for r in storage.list_hub_events_after(0, tenant_id=tenant_id)
        if r["event_type"] == "approval.decided"
    ]


def test_approve_all_routine_only(hub):
    a = svc.request_approval(TENANT, "rest.send_task", "muse", "wuse",
                             reason="派活")
    b = svc.request_approval(TENANT, "mcp.group_send", "room", "muse")
    c = svc.request_approval(TENANT, "rest.post_blackboard", "bb", "xuse")
    keep_card = svc.request_approval(TENANT, "fleet.action_card", "c1",
                                     "muse")
    keep_budget = svc.request_approval(TENANT, "budget.limit.set",
                                       TENANT, "muse")
    keep_wf = svc.request_approval(TENANT, "workflow.step.review", "s1",
                                   "engine")
    keep_variant = svc.request_approval(TENANT, "MCP.SEND_TASK", "muse",
                                        "wuse")
    other = svc.request_approval("tenant-b", "rest.send_task", "muse",
                                 "wuse")
    done = svc.request_approval(TENANT, "rest.send_task", "muse", "wuse")
    svc.decide_approval(TENANT, done["approval_id"], False, TENANT)

    r = hub.post("/approvals/approve-all-routine", headers=ADMIN)
    assert r.status_code == 200, r.text
    assert r.json() == {"approved": 3, "remaining_pending": 4}

    rows = {row["approval_id"]: row
            for row in svc.list_approvals(tenant_id=TENANT)}
    for granted in (a, b, c):
        row = rows[granted["approval_id"]]
        assert row["status"] == "granted"
        assert row["decided_by"] == TENANT
        assert row["decided_at"]
    # Original request reason kept, not overwritten by the bulk grant.
    assert rows[a["approval_id"]]["reason"] == "派活"
    for kept in (keep_card, keep_budget, keep_wf, keep_variant):
        assert rows[kept["approval_id"]]["status"] == "pending"
    assert rows[done["approval_id"]]["status"] == "denied"
    # Other tenant untouched.
    assert svc.get_approval(other["approval_id"])["status"] == "pending"

    # Per-row decided events: granted set exactly, plus the earlier
    # single deny. Idempotent second run grants zero, emits nothing.
    events = _decided_events()
    granted_events = {e["payload"]["approval_id"] for e in events
                      if e["payload"]["decision"] == "granted"}
    # admit_agent in the fixture leaves its own granted routine row;
    # ours are exactly these three, kept rows emit no granted event.
    assert {a["approval_id"], b["approval_id"],
            c["approval_id"]} <= granted_events
    for kept in (keep_card, keep_budget, keep_wf, keep_variant, done):
        assert kept["approval_id"] not in granted_events
    r2 = hub.post("/approvals/approve-all-routine", headers=ADMIN)
    assert r2.json() == {"approved": 0, "remaining_pending": 4}
    assert len(_decided_events()) == len(events)


def test_approve_all_routine_tenant_only(hub):
    svc.request_approval(TENANT, "rest.send_task", "muse", "wuse")
    for hdr in (AGENT_HDR, OPERATOR_HDR):
        r = hub.post("/approvals/approve-all-routine", headers=hdr)
        assert r.status_code == 403, r.text
    rows = svc.list_approvals(tenant_id=TENANT, status="pending")
    assert len(rows) == 1


def test_approve_all_routine_cross_tenant_scoped(hub):
    svc.request_approval(TENANT, "rest.send_task", "muse", "wuse")
    r = hub.post("/approvals/approve-all-routine", headers=ADMIN_B)
    assert r.status_code == 200, r.text
    assert r.json() == {"approved": 0, "remaining_pending": 0}
    assert len(svc.list_approvals(tenant_id=TENANT,
                                  status="pending")) == 1


def test_approve_all_event_set_under_concurrent_swap(hub):
    # Count-preserving swap: A denied + new routine B inserted while
    # the bulk grant runs. BEGIN IMMEDIATE serializes; events only
    # for the RETURNING set actually granted (B and C, never A).
    import threading

    a = svc.request_approval(TENANT, "rest.send_task", "mA", "wuse")
    c = svc.request_approval(TENANT, "mcp.group_send", "mC", "muse")
    holder = storage.connect()
    holder.execute("BEGIN IMMEDIATE")
    holder.execute(
        "UPDATE approvals SET status='denied', decided_by='owner' "
        "WHERE approval_id=?", (a["approval_id"],))
    holder.execute(
        "INSERT INTO approvals (approval_id, tenant_id, operation, "
        "target, status, requested_by, reason, created_at) VALUES "
        "(?, ?, 'rest.send_task', 'mB', 'pending', 'wuse', '', "
        "'2026-12-20T00:00:00Z')", ("appr-b-swap", TENANT))
    result = {}
    t = threading.Thread(target=lambda: result.__setitem__(
        "r", svc.approve_all_routine(TENANT, TENANT)))
    t.start()
    t.join(timeout=0.5)
    assert t.is_alive(), "bulk grant ran past a held write lock"
    holder.commit()
    holder.close()
    t.join(timeout=10)
    assert not t.is_alive()
    assert result["r"]["approved"] == 2
    rows = {row["target"]: row["status"]
            for row in svc.list_approvals(tenant_id=TENANT)
            if row["target"] in ("mA", "mB", "mC")}
    assert rows == {"mA": "denied", "mB": "granted", "mC": "granted"}
    granted_events = {e["payload"]["approval_id"]
                      for e in _decided_events()
                      if e["payload"]["decision"] == "granted"}
    assert {"appr-b-swap", c["approval_id"]} <= granted_events
    assert a["approval_id"] not in granted_events
