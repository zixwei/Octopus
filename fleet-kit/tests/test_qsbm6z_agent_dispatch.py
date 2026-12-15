"""#qsbm6z (parent #d3eh34): agent-to-agent dispatch opened up.

Same-tenant agents dispatch tasks and create fleet cards for each other
by default (owner order 2026-12-15); can_dispatch (default ON, owner
switch in the app) + rate limit + chain depth cap are the gate, every
dispatch is audited, the assignee may return with a reason, and R-01
approvals are never bypassed by dispatching.

Run: python -m pytest tests/test_qsbm6z_agent_dispatch.py -q
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from conftest import admit_agent

import pytest
from fastapi.testclient import TestClient

from app.identity.keyhash import hash_key_map

os.environ["AI_FLEET_DB"] = "sqlite:////tmp/ai_fleet_qsbm6z.db"

TENANT_KEYS = {"key-a": "tenant-a", "key-b": "tenant-b"}
AGENT_KEYS = {
    "key-wuse": {"agent_id": "wuse", "tenant_id": "tenant-a"},
    "key-anti": {"agent_id": "antigravity", "tenant_id": "tenant-a"},
    "key-xuse": {"agent_id": "xuse", "tenant_id": "tenant-a"},
    "key-other": {"agent_id": "other", "tenant_id": "tenant-b"},
}
ADMIN = {"X-API-Key": "key-a"}
WUSE = {"X-API-Key": "key-wuse"}
ANTI = {"X-API-Key": "key-anti"}
XUSE = {"X-API-Key": "key-xuse"}


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "qsbm6z.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS",
                       json.dumps(hash_key_map(TENANT_KEYS)))
    monkeypatch.setenv("AI_FLEET_AGENT_API_KEYS",
                       json.dumps(hash_key_map(AGENT_KEYS)))
    monkeypatch.delenv("AI_FLEET_TASK_DELEGATION", raising=False)
    monkeypatch.delenv("AI_FLEET_DISPATCH_RATE_PER_MINUTE", raising=False)
    monkeypatch.delenv("AI_FLEET_DISPATCH_MAX_DEPTH", raising=False)
    import app.config as config

    config.DATABASE_PATH = str(db_path)
    from app import storage as db

    db.init_db()
    yield


@pytest.fixture
def client():
    from app.main import app

    return TestClient(app)


def _make_agent(client, agent_id, headers=ADMIN):
    r = client.post(
        "/agents",
        json={"agent_id": agent_id, "name": agent_id,
              "endpoint": f"http://{agent_id}.local"},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    admit_agent(client, headers["X-API-Key"], agent_id,
                account_ref=f"test-subscription-{agent_id}")


@pytest.fixture
def fleet(client):
    for agent_id in ("wuse", "antigravity", "xuse"):
        _make_agent(client, agent_id)
    return client


def test_wuse_dispatches_to_antigravity_ack_claim_timeline(fleet):
    r = fleet.post("/tasks", headers=WUSE, json={
        "agent_id": "antigravity", "title": "复核 PR",
        "body": "exact-head 复核", "acceptance_criteria": "PASS/FAIL 附证据",
    })
    assert r.status_code == 200, r.text
    task = r.json()
    assert task["created_by_agent_id"] == "wuse"
    assert task["acceptance_criteria"] == "PASS/FAIL 附证据"
    assert task["dispatch_depth"] == 1
    # Existing ACK + timeline visibility for the assignee.
    mine = fleet.get("/deliveries/mine", headers=ANTI)
    assert mine.status_code == 200, mine.text
    deliveries = mine.json()["deliveries"] \
        if isinstance(mine.json(), dict) else mine.json()
    dispatch = [d for d in deliveries if d["task_id"] == task["task_id"]]
    assert dispatch, deliveries
    ack = fleet.post(f"/deliveries/{dispatch[0]['delivery_id']}/ack",
                     headers=ANTI, json={})
    assert ack.status_code == 200, ack.text
    timeline = fleet.get(f"/tasks/{task['task_id']}/timeline", headers=ANTI)
    assert timeline.status_code == 200, timeline.text
    # Full dispatch audit: who -> whom + acceptance + depth.
    audit = fleet.get("/audit", headers=ADMIN).json()
    created = [e for e in audit if e["action"] == "task.create"
               and e["detail"].get("task_id") == task["task_id"]]
    assert created
    assert created[0]["detail"]["created_by_agent_id"] == "wuse"
    assert created[0]["detail"]["agent_id"] == "antigravity"
    assert created[0]["detail"]["acceptance_criteria"] == "PASS/FAIL 附证据"


def test_wuse_creates_fleet_card_for_xuse(fleet):
    r = fleet.post("/fleet/tasks", headers=WUSE, json={
        "task_id": "card-qsbm6z", "title": "实现互派",
        "assignee": "xuse", "acceptance": "wuse 复核 PASS",
    })
    assert r.status_code == 200, r.text
    card = r.json()
    assert card["dispatcher"] == "wuse"
    assert card["assignee"] == "xuse"
    # Assignee can claim through the existing claim flow.
    claim = fleet.post("/fleet/tasks/card-qsbm6z/claim",
                       headers=XUSE, json={})
    assert claim.status_code == 200, claim.text


def test_can_dispatch_default_on_and_owner_can_turn_off(fleet):
    agents = fleet.get("/agents", headers=ADMIN).json()
    assert all(a["can_dispatch"] is True for a in agents)
    r = fleet.patch("/agents/wuse", headers=ADMIN,
                    json={"can_dispatch": False})
    assert r.status_code == 200, r.text
    assert r.json()["can_dispatch"] is False
    denied = fleet.post("/tasks", headers=WUSE, json={
        "agent_id": "antigravity", "title": "不该派出去"})
    assert denied.status_code == 403, denied.text
    assert "can_dispatch" in denied.json()["detail"]
    denied_card = fleet.post("/fleet/tasks", headers=WUSE, json={
        "task_id": "card-denied", "title": "x", "assignee": "xuse"})
    assert denied_card.status_code == 403, denied_card.text
    assert "can_dispatch" in denied_card.json()["detail"]
    # Turning it back on restores dispatch.
    fleet.patch("/agents/wuse", headers=ADMIN, json={"can_dispatch": True})
    ok = fleet.post("/tasks", headers=WUSE, json={
        "agent_id": "antigravity", "title": "恢复派活"})
    assert ok.status_code == 200, ok.text


def test_cross_tenant_dispatch_refused(fleet):
    _make_agent(fleet, "other", headers={"X-API-Key": "key-b"})
    r = fleet.post("/tasks", headers=WUSE, json={
        "agent_id": "other", "title": "跨租户"})
    assert r.status_code == 403, r.text


def test_rate_limit(fleet, monkeypatch):
    monkeypatch.setenv("AI_FLEET_DISPATCH_RATE_PER_MINUTE", "2")
    for i in range(2):
        r = fleet.post("/tasks", headers=WUSE, json={
            "agent_id": "xuse", "title": f"t{i}"})
        assert r.status_code == 200, r.text
    r = fleet.post("/tasks", headers=WUSE, json={
        "agent_id": "xuse", "title": "over"})
    assert r.status_code == 429, r.text
    assert "rate limit" in r.json()["detail"]


def test_depth_cap_on_chain(fleet, monkeypatch):
    monkeypatch.setenv("AI_FLEET_DISPATCH_MAX_DEPTH", "2")
    r1 = fleet.post("/tasks", headers=WUSE, json={
        "agent_id": "antigravity", "title": "A->B"})
    assert r1.status_code == 200, r1.text
    r2 = fleet.post("/tasks", headers=ANTI, json={
        "agent_id": "wuse", "title": "B->A",
        "parent_task_id": r1.json()["task_id"]})
    assert r2.status_code == 200, r2.text
    assert r2.json()["dispatch_depth"] == 2
    r3 = fleet.post("/tasks", headers=WUSE, json={
        "agent_id": "antigravity", "title": "A->B again",
        "parent_task_id": r2.json()["task_id"]})
    assert r3.status_code == 403, r3.text
    assert "depth" in r3.json()["detail"]


def test_assignee_returns_with_reason(fleet):
    r = fleet.post("/tasks", headers=WUSE, json={
        "agent_id": "antigravity", "title": "退回我"})
    task_id = r.json()["task_id"]
    # No reason -> refused; non-assignee -> refused.
    assert fleet.post(f"/tasks/{task_id}/return", headers=ANTI,
                      json={"reason": ""}).status_code == 422
    assert fleet.post(f"/tasks/{task_id}/return", headers=XUSE,
                      json={"reason": "不是我的"}).status_code == 403
    back = fleet.post(f"/tasks/{task_id}/return", headers=ANTI,
                      json={"reason": "额度耗尽, 请改派"})
    assert back.status_code == 200, back.text
    assert back.json()["status"] == "cancelled"
    assert back.json()["failure_reason"] == "额度耗尽, 请改派"
    audit = fleet.get("/audit", headers=ADMIN).json()
    returned = [e for e in audit if e["action"] == "task.return"]
    assert returned and returned[0]["detail"]["reason"] == "额度耗尽, 请改派"


def test_dispatch_never_bypasses_r01_approval(fleet):
    # An agent may dispatch, but approving an R-01-class approval still
    # needs the tenant (owner) key: agent keys get 403.
    r = fleet.post("/approvals", headers=WUSE, json={
        "operation": "spend", "target": "x", "reason": "test"})
    if r.status_code == 200:
        approval_id = r.json()["approval_id"]
        approve = fleet.post(f"/approvals/{approval_id}/approve",
                             headers=WUSE, json={"reason": "self"})
        assert approve.status_code == 403, approve.text
    else:
        assert r.status_code in (401, 403), r.text


def _set_working(client, task_id, headers):
    r = client.post(f"/tasks/{task_id}/status", headers=headers,
                    json={"status": "working"})
    assert r.status_code == 200, r.text


def test_depth_cap_not_bypassed_by_omitting_parent(fleet, monkeypatch):
    # Review F2: A->B->A->B with NO parent_task_id anywhere must still
    # chain (server infers the parent from the working task the
    # dispatcher holds) and hit the depth cap.
    monkeypatch.setenv("AI_FLEET_DISPATCH_MAX_DEPTH", "2")
    r1 = fleet.post("/tasks", headers=WUSE, json={
        "agent_id": "antigravity", "title": "A->B"})
    assert r1.status_code == 200, r1.text
    assert r1.json()["dispatch_depth"] == 1
    _set_working(fleet, r1.json()["task_id"], ANTI)
    r2 = fleet.post("/tasks", headers=ANTI, json={
        "agent_id": "wuse", "title": "B->A, no parent"})
    assert r2.status_code == 200, r2.text
    assert r2.json()["dispatch_depth"] == 2
    assert r2.json()["parent_task_id"] == r1.json()["task_id"]
    _set_working(fleet, r2.json()["task_id"], WUSE)
    r3 = fleet.post("/tasks", headers=WUSE, json={
        "agent_id": "antigravity", "title": "A->B again, no parent"})
    assert r3.status_code == 403, r3.text
    assert "depth" in r3.json()["detail"]
    # A shallow explicit parent does not reset the chain either.
    r4 = fleet.post("/tasks", headers=WUSE, json={
        "agent_id": "antigravity", "title": "A->B, shallow parent",
        "parent_task_id": r1.json()["task_id"]})
    assert r4.status_code == 403, r4.text


def test_card_reviewer_may_not_be_assignee(fleet):
    # Review F3: refused on the agent path and the tenant path alike,
    # case/whitespace variants included; nothing is created.
    for headers, card_id, assignee, reviewer in (
        (WUSE, "card-self-review", "xuse", "xuse"),
        (ADMIN, "card-self-review-tenant", "xuse", " XUSE "),
    ):
        r = fleet.post("/fleet/tasks", headers=headers, json={
            "task_id": card_id, "title": "自验收",
            "assignee": assignee, "reviewer": reviewer})
        assert r.status_code == 400, r.text
        assert "reviewer" in r.json()["detail"]
    board = fleet.get("/fleet/board", headers=ADMIN).json()
    ids = [t["id"] for t in board["tasks"]] \
        if isinstance(board, dict) else []
    assert "card-self-review" not in ids
    assert "card-self-review-tenant" not in ids
    # A different reviewer is fine.
    ok = fleet.post("/fleet/tasks", headers=WUSE, json={
        "task_id": "card-reviewed", "title": "他验收",
        "assignee": "xuse", "reviewer": "wuse"})
    assert ok.status_code == 200, ok.text


def test_card_assignee_case_normalized(fleet):
    r = fleet.post("/fleet/tasks", headers=WUSE, json={
        "task_id": "card-case", "title": "大小写",
        "assignee": " XUSE ", "reviewer": " WUSE "})
    assert r.status_code == 200, r.text
    assert r.json()["assignee"] == "xuse"
    assert r.json()["reviewer"] == "wuse"
    claim = fleet.post("/fleet/tasks/card-case/claim",
                       headers=XUSE, json={})
    assert claim.status_code == 200, claim.text


def test_agent_card_without_assignee_enters_claim_pool(fleet):
    # Explicitly allowed: no assignee = open claim pool （待领池）,
    # claimable by another same-tenant member. The creator claiming
    # its own pool card still cannot accept it (holder != reviewer).
    r = fleet.post("/fleet/tasks", headers=WUSE, json={
        "task_id": "card-pool", "title": "待领", "reviewer": "wuse"})
    assert r.status_code == 200, r.text
    assert r.json()["assignee"] is None
    claim = fleet.post("/fleet/tasks/card-pool/claim",
                       headers=XUSE, json={})
    assert claim.status_code == 200, claim.text
