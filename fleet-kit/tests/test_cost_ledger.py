"""Cost ledger, three tiers -- Hub-side acceptance (docs/cost-ledger.md).

- hub_measured: Hub-measured real numbers, verified=true, tenant key only;
- self_reported: an agent reports only its own spend, always
  verified=false (未核), never merged into the verified total;
- subscription: fixed monthly seat cost, tenant key only, not quota burn;
- summary is the dispatch view: quota remaining, burn by tier, average
  per task, cheapest first, exhausted quota never ranks first;
- cross-tenant rows never leak.

Run:  python -m pytest tests/test_cost_ledger.py -q
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from conftest import admit_agent

import pytest
from fastapi.testclient import TestClient

from app import config
from app import storage
from app.identity.keyhash import hash_key_map

TENANT_KEYS = {"key-a": "tenant-a", "key-b": "tenant-b"}
AGENT_KEYS = {
    "key-c1": {"agent_id": "c1", "tenant_id": "tenant-a"},
    "key-c2": {"agent_id": "c2", "tenant_id": "tenant-a"},
}
ADMIN = {"X-API-Key": "key-a"}
ADMIN_B = {"X-API-Key": "key-b"}
C1 = {"X-API-Key": "key-c1"}
C2 = {"X-API-Key": "key-c2"}


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "cost_ledger.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS",
                       json.dumps(hash_key_map(TENANT_KEYS)))
    monkeypatch.setenv("AI_FLEET_AGENT_API_KEYS",
                       json.dumps(hash_key_map(AGENT_KEYS)))
    monkeypatch.setattr(config, "DATABASE_PATH", str(db_path))
    storage.init_db()
    yield


@pytest.fixture
def client():
    from app.main import app

    c = TestClient(app)
    for agent_id in ("c1", "c2"):
        r = c.post("/agents", json={"agent_id": agent_id,
                                    "name": agent_id.upper(),
                                    "endpoint": f"http://{agent_id}"},
                   headers=ADMIN)
        assert r.status_code == 200, r.text
        admit_agent(c, "key-a", agent_id, account_ref=f"cost-{agent_id}")
    return c


def test_agent_self_reports_unverified_only(client):
    r = client.post("/costs", json={"amount_cents": 120},
                    headers=C1)
    assert r.status_code == 201, r.text
    entry = r.json()
    assert entry["tier"] == "self_reported"
    assert entry["verified"] is False
    assert entry["agent_id"] == "c1"
    # An agent cannot claim Hub-measured numbers or report for others.
    r = client.post("/costs", json={"tier": "hub_measured",
                                    "amount_cents": 1}, headers=C1)
    assert r.status_code == 403, r.text
    r = client.post("/costs", json={"agent_id": "c2", "amount_cents": 1},
                    headers=C1)
    assert r.status_code == 403, r.text


def test_tenant_records_metered_and_subscription(client):
    r = client.post("/costs", json={"tier": "hub_measured", "agent_id": "c1",
                                    "amount_cents": 300,
                                    "model": "m", "tokens_in": 10},
                    headers=ADMIN)
    assert r.status_code == 201, r.text
    assert r.json()["verified"] is True
    r = client.post("/costs", json={"tier": "subscription", "agent_id": "c1",
                                    "amount_cents": 2000, "period": "2026-12"},
                    headers=ADMIN)
    assert r.status_code == 201, r.text
    assert r.json()["verified"] is False
    r = client.post("/costs", json={"tier": "bogus", "amount_cents": 1},
                    headers=ADMIN)
    assert r.status_code == 400, r.text
    r = client.post("/costs", json={"tier": "hub_measured",
                                    "amount_cents": -1}, headers=ADMIN)
    assert r.status_code == 400, r.text


def test_summary_quota_ranking_and_tier_separation(client):
    for tid, who in (("T-1", "c1"), ("T-2", "c2")):
        r = client.post("/fleet/tasks", json={
            "task_id": tid, "title": "job", "assignee": who}, headers=ADMIN)
        assert r.status_code == 200, r.text
    client.put("/costs/agents/c1/profile",
               json={"quota_cents": 1000, "subscription_cents": 2000},
               headers=ADMIN)
    client.put("/costs/agents/c2/profile",
               json={"quota_cents": 100}, headers=ADMIN)
    client.post("/costs", json={"tier": "hub_measured", "agent_id": "c1",
                                "amount_cents": 300, "task_id": "T-1"},
                headers=ADMIN)
    client.post("/costs", json={"amount_cents": 100, "task_id": "T-1"},
                headers=C1)
    client.post("/costs", json={"tier": "subscription", "agent_id": "c1",
                                "amount_cents": 2000}, headers=ADMIN)
    # c2 burns past its quota: it must not rank first for dispatch.
    client.post("/costs", json={"amount_cents": 500, "task_id": "T-2"},
                headers=C2)

    r = client.get("/costs/summary", headers=ADMIN)
    assert r.status_code == 200, r.text
    body = r.json()
    by_id = {a["agent_id"]: a for a in body["agents"]}
    c1 = by_id["c1"]
    assert c1["hub_measured_cents"] == 300
    assert c1["self_reported_cents"] == 100
    assert c1["subscription_cents"] == 2000
    assert c1["subscription_fixed_cents"] == 2000
    # Subscription is fixed cost, not quota burn: 1000 - (300 + 100).
    assert c1["quota_remaining_cents"] == 600
    assert c1["has_quota"] is True
    assert c1["avg_cents_per_task"] == 400
    assert by_id["c2"]["has_quota"] is False
    assert body["agents"][0]["agent_id"] == "c1"
    assert body["totals"]["hub_measured_cents"] == 300
    assert body["totals"]["self_reported_cents"] == 600
    assert body["totals"]["subscription_cents"] == 2000
    assert body["totals"]["unassigned_cents"] == 0


def test_profile_is_tenant_only_and_cross_tenant_isolated(client):
    r = client.put("/costs/agents/c1/profile",
                   json={"quota_cents": 999999}, headers=C1)
    assert r.status_code == 403, r.text
    client.post("/costs", json={"amount_cents": 42}, headers=C1)
    r = client.get("/costs", headers=ADMIN_B)
    assert r.status_code == 200, r.text
    assert r.json()["entries"] == []
    r = client.get("/costs/summary", headers=ADMIN_B)
    assert r.json()["totals"]["self_reported_cents"] == 0


def test_quota_can_accept_and_capabilities(client):
    # Static capability tags: owner edits via PATCH, visible in /quota.
    r = client.patch("/agents/c1", json={
        "capabilities": ["代码", "复核", "代码"]}, headers=ADMIN)
    assert r.status_code == 200, r.text
    assert r.json()["capabilities"] == ["代码", "复核"]
    r = client.patch("/agents/c1", json={"capabilities": [""]},
                     headers=ADMIN)
    assert r.status_code == 400, r.text
    # Quota: used/remaining/period/can_accept before dispatch.
    client.put("/costs/agents/c1/profile",
               json={"quota_cents": 100, "quota_period": "month",
                     "subscription_cents": 2000}, headers=ADMIN)
    client.post("/costs", json={"tier": "hub_metered", "agent_id": "c1",
                                "amount_cents": 60,
                                "tokens_in": 10, "tokens_out": 5},
                headers=ADMIN)
    q = client.get("/quota", headers=ADMIN).json()
    c1 = next(a for a in q["agents"] if a["agent_id"] == "c1")
    # Legacy hub_metered input lands as hub_measured.
    assert c1["hub_measured_cents"] == 60
    assert c1["quota_used_cents"] == 60
    assert c1["quota_remaining_cents"] == 40
    assert c1["quota_period"] == "month"
    assert c1["can_accept"] is True
    assert c1["accept_block_reason"] is None
    assert c1["capabilities"] == ["代码", "复核"]
    entries = client.get("/costs?tier=hub_measured",
                         headers=ADMIN).json()["entries"]
    assert entries[0]["source"] == "hub_measured"
    assert entries[0]["verified"] is True
    # Exhaust the quota: can_accept flips with a reason.
    client.post("/costs", json={"amount_cents": 50},
                headers=C1)
    q = client.get("/quota", headers=ADMIN).json()
    c1 = next(a for a in q["agents"] if a["agent_id"] == "c1")
    assert c1["can_accept"] is False
    assert c1["accept_block_reason"] == "额度已用完"


def test_deliver_receipt_carries_self_reported_cost(client):
    r = client.post("/fleet/tasks",
                    json={"task_id": "T-7", "title": "job",
                          "reviewer": "c2", "assignee": "c1"},
                    headers=ADMIN)
    assert r.status_code == 200, r.text
    claim = client.post("/fleet/tasks/T-7/claim", json={}, headers=C1)
    assert claim.status_code == 200, claim.text
    attempt = claim.json()["attempt_id"]
    r = client.post(
        f"/fleet/attempts/{attempt.replace('#', '%23')}/deliver",
        json={"output_ref": "pr-7", "cost_cents": 33,
              "tokens_in": 100, "tokens_out": 40, "model": "m1"},
        headers=C1)
    assert r.status_code == 200, r.text
    entry = r.json()["cost_entry"]
    assert entry["tier"] == "self_reported"
    assert entry["verified"] is False
    assert entry["task_id"] == "T-7"
    assert entry["amount_cents"] == 33


def test_rework_window_merge_ghost_cap_and_visibility(client):
    """wuse #174 F1/F4/F5/F6/F8/F9/F10: quota window resets, profile
    field merge, ghost agent/task refused, amount cap, member reads
    own detail only, subscription once per period."""
    client.put("/costs/agents/c1/profile",
               json={"quota_cents": 100, "subscription_cents": 2000},
               headers=ADMIN)
    # F4: partial PUT keeps quota.
    r = client.put("/costs/agents/c1/profile",
                   json={"subscription_cents": 3000}, headers=ADMIN)
    assert r.json()["quota_cents"] == 100
    assert r.json()["subscription_cents"] == 3000
    # F1: a row from a past month does not burn this month's quota.
    storage.insert_cost_entry({
        "entry_id": "old-row", "tenant_id": "tenant-a", "agent_id": "c1",
        "task_id": None, "tier": "hub_measured", "amount_cents": 99999,
        "tokens_in": None, "tokens_out": None, "model": "", "note": "",
        "period": "2025-01", "reported_by_kind": "tenant",
        "reported_by_agent_id": None,
        "created_at": "2025-01-15T00:00:00+00:00",
        "idempotency_key": None})
    q = client.get("/quota", headers=ADMIN).json()
    c1 = next(a for a in q["agents"] if a["agent_id"] == "c1")
    assert c1["quota_used_cents"] == 0 and c1["can_accept"] is True
    # F5/F6/F10 refusals.
    assert client.post("/costs", json={
        "tier": "hub_measured", "agent_id": "ghost",
        "amount_cents": 1}, headers=ADMIN).status_code == 400
    assert client.put("/costs/agents/ghost/profile",
                      json={"quota_cents": 1},
                      headers=ADMIN).status_code == 400
    assert client.post("/costs", json={
        "amount_cents": 1, "task_id": "no-such"},
        headers=C1).status_code == 400
    assert client.post("/costs", json={
        "tier": "hub_measured", "agent_id": "c1",
        "amount_cents": 10 ** 19}, headers=ADMIN).status_code == 400
    assert client.post("/costs", json={
        "tier": "self_reported", "agent_id": "c1", "amount_cents": 1},
        headers=ADMIN).status_code == 403
    # Subscription once per period.
    body = {"tier": "subscription", "agent_id": "c1",
            "amount_cents": 2000, "period": "2026-12"}
    assert client.post("/costs", json=body,
                       headers=ADMIN).status_code == 201
    assert client.post("/costs", json=body,
                       headers=ADMIN).status_code == 409
    # F8: member detail list is own rows only.
    client.post("/costs", json={"amount_cents": 7, "note": "mine"},
                headers=C1)
    client.post("/costs", json={"amount_cents": 8, "note": "theirs"},
                headers=C2)
    mine = client.get("/costs", headers=C1).json()["entries"]
    assert mine and all(e["agent_id"] == "c1" for e in mine)
    assert all(e["note"] != "theirs" for e in mine)
    # F9: legacy hub_metered row matches hub_measured filter.
    storage.insert_cost_entry({
        "entry_id": "legacy-row", "tenant_id": "tenant-a",
        "agent_id": "c1", "task_id": None, "tier": "hub_metered",
        "amount_cents": 5, "tokens_in": None, "tokens_out": None,
        "model": "", "note": "", "period": "",
        "reported_by_kind": "tenant", "reported_by_agent_id": None,
        "created_at": "2026-12-14T00:00:00+00:00",
        "idempotency_key": None})
    entries = client.get("/costs?tier=hub_measured",
                         headers=ADMIN).json()["entries"]
    assert any(e["entry_id"] == "legacy-row" for e in entries)


def test_rework_dispatch_gate_and_capability_sole_source(client):
    """F2: server dispatch blocks exhausted quota; capabilities read
    from capability_table everywhere, column tamper does not win."""
    client.patch("/agents/c1", json={"capabilities": ["代码"]},
                 headers=ADMIN)
    agents = {a["agent_id"]: a
              for a in client.get("/agents", headers=ADMIN).json()}
    assert agents["c1"]["capabilities"] == ["代码"]
    with storage.connect() as conn:
        conn.execute("UPDATE agents SET capabilities = '[\"假\"]' "
                     "WHERE agent_id = 'c1'")
        conn.commit()
    agents = {a["agent_id"]: a
              for a in client.get("/agents", headers=ADMIN).json()}
    assert agents["c1"]["capabilities"] == ["代码"]
    q = client.get("/quota", headers=ADMIN).json()
    c1 = next(a for a in q["agents"] if a["agent_id"] == "c1")
    assert c1["capabilities"] == ["代码"]
    # Exhaust quota: hub dispatch and fleet dispatch both 403.
    client.put("/costs/agents/c1/profile", json={"quota_cents": 10},
               headers=ADMIN)
    client.post("/costs", json={"amount_cents": 10}, headers=C1)
    r = client.post("/tasks", json={"agent_id": "c1", "title": "job"},
                    headers=ADMIN)
    assert r.status_code == 403, r.text
    r = client.post("/fleet/tasks", json={
        "task_id": "T-8", "title": "job", "assignee": "c1"},
        headers=ADMIN)
    assert r.status_code == 403, r.text
    # c2 still dispatchable.
    r = client.post("/tasks", json={"agent_id": "c2", "title": "job"},
                    headers=ADMIN)
    assert r.status_code == 200, r.text


def test_rework_deliver_stale_and_retry_idempotent(client):
    """F3: stale delivery records nothing; retrying an accepted
    delivery records exactly one cost row."""
    client.post("/fleet/tasks", json={
        "task_id": "T-9", "title": "job", "reviewer": "c2",
        "assignee": "c1"}, headers=ADMIN)
    claim = client.post("/fleet/tasks/T-9/claim", json={}, headers=C1)
    attempt = claim.json()["attempt_id"]
    path = f"/fleet/attempts/{attempt.replace('#', '%23')}/deliver"
    r = client.post(path, json={"output_ref": "pr-9", "cost_cents": 33},
                    headers=C1)
    assert r.status_code == 200 and r.json()["in_review"] is True
    # Retry same attempt: stale now, no second row.
    r = client.post(path, json={"output_ref": "pr-9", "cost_cents": 33},
                    headers=C1)
    assert r.status_code == 200, r.text
    # No ledger row on stale: cost_entry key absent (old shape kept).
    assert r.json()["stale"] is True and "cost_entry" not in r.json()
    entries = client.get("/costs", headers=ADMIN).json()["entries"]
    assert len([e for e in entries if e["task_id"] == "T-9"]) == 1


def test_usage_units_token_points_dollar_separate(client):
    # Muse seat rows are token, points rows stay 积分, USD stays 美元;
    # totals split by unit, never hard-added into one dollar number.
    r = client.post("/costs", json={"tier": "hub_measured", "agent_id": "c1",
                                    "usage_amount": 1200, "usage_unit": "token"},
                    headers=ADMIN)
    assert r.status_code == 201, r.text
    assert r.json()["usage_unit"] == "token"
    r = client.post("/costs", json={"usage_amount": 55, "usage_unit": "积分"},
                    headers=C2)
    assert r.status_code == 201, r.text
    r = client.post("/costs", json={"tier": "subscription", "agent_id": "c1",
                                    "amount_cents": 2000, "period": "2026-12"},
                    headers=ADMIN)
    assert r.status_code == 201, r.text
    r = client.post("/costs", json={"usage_amount": 1, "usage_unit": "欧元"},
                    headers=C1)
    assert r.status_code == 400, r.text
    body = client.get("/costs/summary", headers=ADMIN).json()
    assert body["totals"]["usage_by_unit"] == {
        "token": 1200, "积分": 55, "美元": 2000}
    by_id = {a["agent_id"]: a for a in body["agents"]}
    assert by_id["c1"]["usage_by_unit"] == {"token": 1200, "美元": 2000}
    assert by_id["c2"]["usage_by_unit"] == {"积分": 55}


def test_billing_unit_muse_agents_token():
    from app.cost_ledger import billing_unit
    for aid in ("muse", "xuse", "wuse", "guse"):
        assert billing_unit(aid, "Muse") == "token"
    assert billing_unit("amd", "AMD Token Lab") == "积分"
    assert billing_unit("other", "Subscription") == "美元"
    # #u260ol: unknown products are honest unknowns, never guessed 美元.
    assert billing_unit("other", "Some New Vendor") == "未知"
    assert billing_unit("other", "") == "未知"


def test_token_only_write_without_amount_cents(client):
    r = client.post("/costs", json={"tier": "hub_measured", "agent_id": "c1",
                                    "usage_unit": "token", "tokens_in": 100,
                                    "tokens_out": 20}, headers=ADMIN)
    assert r.status_code == 201, r.text
    body = client.get("/costs/summary", headers=ADMIN).json()
    assert body["totals"]["usage_by_unit"]["token"] == 120
