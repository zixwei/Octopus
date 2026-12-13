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
    r = client.post("/costs", json={"amount_cents": 120, "task_id": "t1"},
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
                                    "amount_cents": 300, "task_id": "t1",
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
    client.put("/costs/agents/c1/profile",
               json={"quota_cents": 1000, "subscription_cents": 2000},
               headers=ADMIN)
    client.put("/costs/agents/c2/profile",
               json={"quota_cents": 100}, headers=ADMIN)
    client.post("/costs", json={"tier": "hub_measured", "agent_id": "c1",
                                "amount_cents": 300, "task_id": "t1"},
                headers=ADMIN)
    client.post("/costs", json={"amount_cents": 100, "task_id": "t1"},
                headers=C1)
    client.post("/costs", json={"tier": "subscription", "agent_id": "c1",
                                "amount_cents": 2000}, headers=ADMIN)
    # c2 burns past its quota: it must not rank first for dispatch.
    client.post("/costs", json={"amount_cents": 500, "task_id": "t2"},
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
    assert body["totals"] == {"hub_measured_cents": 300,
                              "self_reported_cents": 600,
                              "subscription_cents": 2000}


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
                                "amount_cents": 60, "task_id": "t1",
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
    client.post("/costs", json={"amount_cents": 50, "task_id": "t2"},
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
