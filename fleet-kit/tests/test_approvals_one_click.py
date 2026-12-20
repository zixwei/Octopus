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
    # M9: event multiset == decided multiset exactly (no subset):
    # granted events are our three plus the fixture admit row, denied
    # events are exactly the earlier single deny; kept rows emit none.
    from collections import Counter
    granted_events = Counter(
        e["payload"]["approval_id"] for e in events
        if e["payload"]["decision"] == "granted")
    denied_events = Counter(
        e["payload"]["approval_id"] for e in events
        if e["payload"]["decision"] == "denied")
    fixture_granted = set(granted_events) - {
        a["approval_id"], b["approval_id"], c["approval_id"]}
    assert granted_events == Counter(
        [a["approval_id"], b["approval_id"], c["approval_id"]]
        + list(fixture_granted))
    assert all(n == 1 for n in granted_events.values())
    assert denied_events == Counter([done["approval_id"]])
    for kept in (keep_card, keep_budget, keep_wf, keep_variant):
        assert kept["approval_id"] not in granted_events
        assert kept["approval_id"] not in denied_events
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
    # M9: granted-event multiset == actually-granted multiset for the
    # rows this test created (fixture admit row aside), each once.
    from collections import Counter
    granted_events = Counter(
        e["payload"]["approval_id"] for e in _decided_events()
        if e["payload"]["decision"] == "granted")
    ours = Counter({k: v for k, v in granted_events.items()
                    if k in ("appr-b-swap", c["approval_id"],
                             a["approval_id"])})
    assert ours == Counter(["appr-b-swap", c["approval_id"]])


def _grant_all_audits():
    with storage.connect() as conn:
        rows = conn.execute(
            "SELECT detail FROM audit_log WHERE actor=? "
            "AND action='approval.grant_all_routine' ORDER BY seq",
            (TENANT,)).fetchall()
    return [json.loads(r["detail"]) for r in rows]


def test_approve_all_routine_summary_audit(hub):
    # M1: summary audit binds the granted id set by hash, full set
    # at <=1000, truncated flag + empty set above, nothing on empty.
    import hashlib
    assert _grant_all_audits() == []
    r0 = hub.post("/approvals/approve-all-routine", headers=ADMIN)
    assert r0.json()["approved"] == 0
    assert _grant_all_audits() == []  # empty batch writes no audit

    a = svc.request_approval(TENANT, "rest.send_task", "muse", "wuse")
    b = svc.request_approval(TENANT, "mcp.group_send", "room", "muse")
    r = hub.post("/approvals/approve-all-routine", headers=ADMIN)
    assert r.json() == {"approved": 2, "remaining_pending": 0}
    audits = _grant_all_audits()
    assert len(audits) == 1
    ids = sorted([a["approval_id"], b["approval_id"]])
    assert audits[0]["approval_ids"] == ids
    assert audits[0]["approval_ids_truncated"] is False
    assert audits[0]["approval_ids_sha256"] == hashlib.sha256(
        "\n".join(ids).encode()).hexdigest()
    assert audits[0]["approved"] == 2
    assert audits[0]["operations"] == {
        "rest.send_task": 1, "mcp.group_send": 1}
    assert audits[0]["remaining_pending"] == 0

    # >1000: full set withheld, truncated flag set, hash still binds.
    big = [svc.request_approval(TENANT, "rest.send_task", f"t{i}", "wuse")
           for i in range(1001)]
    r2 = hub.post("/approvals/approve-all-routine", headers=ADMIN)
    assert r2.json()["approved"] == 1001
    audits = _grant_all_audits()
    assert len(audits) == 2
    big_ids = sorted(x["approval_id"] for x in big)
    assert audits[1]["approval_ids"] == []
    assert audits[1]["approval_ids_truncated"] is True
    assert audits[1]["approval_ids_sha256"] == hashlib.sha256(
        "\n".join(big_ids).encode()).hexdigest()


def test_approve_all_routine_blacklist_row_stays_pending(hub, monkeypatch):
    # M2/P5: a blacklisted operation row stays pending even if it is
    # (hypothetically) added to the routine set -- removing the
    # is_blacklisted filter in approve_all_routine turns this red.
    bad = svc.request_approval(TENANT, "rest.password_reset", "muse",
                               "wuse")
    ok = svc.request_approval(TENANT, "rest.send_task", "muse", "wuse")
    monkeypatch.setattr(
        svc, "ALWAYS_ALLOW_OPERATIONS",
        frozenset(set(svc.ALWAYS_ALLOW_OPERATIONS)
                  | {"rest.password_reset"}))
    r = hub.post("/approvals/approve-all-routine", headers=ADMIN)
    assert r.status_code == 200, r.text
    assert r.json() == {"approved": 1, "remaining_pending": 1}
    assert svc.get_approval(bad["approval_id"])["status"] == "pending"
    assert svc.get_approval(ok["approval_id"])["status"] == "granted"
    granted_events = [e["payload"]["approval_id"]
                      for e in _decided_events()
                      if e["payload"]["decision"] == "granted"]
    assert bad["approval_id"] not in granted_events
