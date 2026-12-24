"""Realtime step 1 (0.1.65): task ledger chain + presence/lease +
delivery ACK (idempotent) + backoff retry -> undelivered.

Hub chain: dispatch -> ack -> claimed -> message -> ack -> delivered.
Fleet chain: dispatched -> ack(claim) -> claimed -> delivered ->
rework -> claimed -> delivered -> accepted, all in one ledger.
"""
import json
import os
import sys
from datetime import datetime, timedelta, timezone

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
}
ADMIN = {"X-API-Key": "key-a"}
OTHER = {"X-API-Key": "key-b"}
CODER = {"X-API-Key": "key-coder"}
REVIEWER = {"X-API-Key": "key-reviewer"}


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "realtime.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS", json.dumps(hash_key_map(TENANT_KEYS)))
    monkeypatch.setenv("AI_FLEET_AGENT_API_KEYS", json.dumps(hash_key_map(AGENT_KEYS)))
    monkeypatch.setenv("AI_FLEET_OPERATOR_API_KEY", hash_key("op-key-rt"))
    monkeypatch.setenv("AI_FLEET_ACK_RETRY_BASE_SECONDS", "30")
    monkeypatch.setenv("AI_FLEET_ACK_MAX_ATTEMPTS", "3")
    import app.config as config
    config.DATABASE_PATH = str(db_path)
    from app import storage as db
    db.init_db()
    yield db_path


@pytest.fixture
def client():
    from app.main import app
    c = TestClient(app)
    for agent_id in ("coder", "reviewer"):
        r = c.post("/agents", json={"agent_id": agent_id, "name": agent_id,
                                    "endpoint": f"http://{agent_id}"}, headers=ADMIN)
        assert r.status_code == 200, r.text
        admit_agent(c, "key-a", agent_id, account_ref=f"rt-sub-{agent_id}")
    return c


def _events(client, task_id, fleet=False):
    path = f"/fleet/tasks/{task_id}/ledger" if fleet else f"/tasks/{task_id}/ledger"
    r = client.get(path, headers=ADMIN)
    assert r.status_code == 200, r.text
    return r.json()


def test_hub_dispatch_ack_idempotent_and_ledger_chain(client):
    r = client.post("/tasks", json={"agent_id": "coder", "title": "job",
                                    "body": "do it"}, headers=ADMIN)
    assert r.status_code == 200, r.text
    task_id = r.json()["task_id"]

    mine = client.get("/deliveries/mine?status=pending", headers=CODER).json()
    assert len(mine) == 1 and mine[0]["kind"] == "dispatch"
    did = mine[0]["delivery_id"]

    # Another agent cannot ACK it; unknown id is 404.
    assert client.post(f"/deliveries/{did}/ack", headers=REVIEWER).status_code == 403
    assert client.post("/deliveries/dlv-nope/ack", headers=CODER).status_code == 404

    first = client.post(f"/deliveries/{did}/ack", headers=CODER).json()
    assert first["stored"] is True and first["delivery"]["status"] == "acked"
    again = client.post(f"/deliveries/{did}/ack", headers=CODER).json()
    assert again["stored"] is False  # idempotent, no second ledger ack

    assert client.post(f"/tasks/{task_id}/status",
                       json={"status": "working"}, headers=CODER).status_code == 200
    msg = client.post(f"/tasks/{task_id}/messages",
                      json={"sender_agent_id": "coder",
                            "recipient_agent_id": "reviewer",
                            "event_type": "note", "payload": {"text": "done"}},
                      headers=CODER)
    assert msg.status_code == 200, msg.text
    message_id = msg.json()["message"]["message_id"]
    # Receipt ACKs the message delivery.
    r = client.post(f"/tasks/{task_id}/messages/{message_id}/receipt",
                    json={}, headers=REVIEWER)
    assert r.status_code == 200, r.text
    deliveries = _events(client, task_id)["deliveries"]
    assert all(d["status"] == "acked" for d in deliveries)

    assert client.post(f"/tasks/{task_id}/status",
                       json={"status": "completed"}, headers=CODER).status_code == 200
    kinds = [e["event_type"] for e in _events(client, task_id)["ledger"]]
    assert kinds == ["dispatched", "ack", "claimed", "message",
                     "delivery_replied", "ack", "delivered"]
    # Cross-tenant ledger read is 404, never a leak.
    assert client.get(f"/tasks/{task_id}/ledger", headers=OTHER).status_code == 404


def test_retry_backoff_then_undelivered_in_ledger(client):
    r = client.post("/tasks", json={"agent_id": "coder", "title": "job"},
                    headers=ADMIN)
    task_id = r.json()["task_id"]
    from app import ledger as ledger_service
    from app import storage as db

    def force_due():
        past = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
        with db.connect() as conn:
            conn.execute("UPDATE deliveries SET next_retry_at = ? "
                         "WHERE status = 'pending'", (past,))
            conn.commit()

    # Attempts: 1 (push) -> retry 2 -> retry 3 -> cap -> undelivered.
    for expected_attempt in (2, 3):
        force_due()
        out = ledger_service.retry_due(tenant_id="tenant-a")
        assert len(out["retried"]) == 1 and not out["undelivered"]
        d = db.list_deliveries("tenant-a")[0]
        assert d["attempts"] == expected_attempt and d["status"] == "pending"
        # Backoff grows: next retry is in the future.
        assert d["next_retry_at"] > datetime.now(timezone.utc).isoformat()
    force_due()
    out = ledger_service.retry_due(tenant_id="tenant-a")
    assert len(out["undelivered"]) == 1
    d = db.list_deliveries("tenant-a")[0]
    assert d["status"] == "undelivered"
    kinds = [e["event_type"] for e in _events(client, task_id)["ledger"]]
    assert kinds == ["dispatched", "delivery_retry", "delivery_retry",
                     "delivery_undelivered"]
    # Late ACK still counts, exactly once.
    did = d["delivery_id"]
    assert client.post(f"/deliveries/{did}/ack", headers=CODER).json()["stored"] is True
    assert client.post(f"/deliveries/{did}/ack", headers=CODER).json()["stored"] is False


def test_fleet_chain_dispatch_claim_deliver_rework_accept(client):
    r = client.post("/fleet/tasks",
                    json={"task_id": "T-1", "title": "job",
                          "reviewer": "reviewer", "assignee": "coder"},
                    headers=ADMIN)
    assert r.status_code == 200, r.text
    mine = client.get("/deliveries/mine?status=pending", headers=CODER).json()
    assert [d["kind"] for d in mine] == ["fleet_dispatch"]

    claim = client.post("/fleet/tasks/T-1/claim", json={}, headers=CODER)
    assert claim.status_code == 200, claim.text
    attempt = claim.json()["attempt_id"]
    # Claim ACKed the dispatch delivery.
    assert client.get("/deliveries/mine?status=pending", headers=CODER).json() == []

    assert client.post(f"/fleet/attempts/{attempt.replace('#', '%23')}/deliver",
                       json={"output_ref": "pr-1"}, headers=CODER).status_code == 200
    # Reviewer got a review delivery to ACK.
    rev = client.get("/deliveries/mine?status=pending", headers=REVIEWER).json()
    assert [d["kind"] for d in rev] == ["fleet_review"]

    # Return for changes -> rework; claim again, deliver, accept.
    r = client.post("/fleet/tasks/T-1/review",
                    json={"accept": False, "note": "fix"}, headers=REVIEWER)
    assert r.status_code == 200, r.text
    claim2 = client.post("/fleet/tasks/T-1/claim", json={}, headers=CODER)
    assert claim2.status_code == 200, claim2.text
    attempt2 = claim2.json()["attempt_id"]
    assert client.post(f"/fleet/attempts/{attempt2.replace('#', '%23')}/deliver",
                       json={"output_ref": "pr-2"}, headers=CODER).status_code == 200
    r = client.post("/fleet/tasks/T-1/review",
                    json={"accept": True}, headers=REVIEWER)
    assert r.status_code == 200, r.text

    kinds = [e["event_type"] for e in _events(client, "T-1", fleet=True)["ledger"]]
    assert kinds == ["dispatched", "claimed", "ack", "delivered",
                     "rework", "claimed", "delivered", "accepted"], kinds


def test_presence_online_offline_lease_expired(client):
    agents = {a["agent_id"]: a for a in client.get("/agents", headers=ADMIN).json()}
    assert agents["coder"]["presence_state"] == "offline"
    assert agents["coder"]["lease_task_id"] is None

    assert client.post("/agents/coder/heartbeat", headers=CODER).status_code == 200
    agents = {a["agent_id"]: a for a in client.get("/agents", headers=ADMIN).json()}
    assert agents["coder"]["presence"] == "online"
    assert agents["coder"]["presence_state"] == "online"

    # Hold a lease, then let it expire in the stored board: presence
    # must report lease_expired with the task/attempt, not just offline.
    client.post("/fleet/tasks", json={"task_id": "T-9", "title": "x",
                                      "assignee": "coder"}, headers=ADMIN)
    claim = client.post("/fleet/tasks/T-9/claim",
                        json={"lease_minutes": 60}, headers=CODER)
    assert claim.status_code == 200, claim.text
    agents = {a["agent_id"]: a for a in client.get("/agents", headers=ADMIN).json()}
    assert agents["coder"]["lease_task_id"] == "T-9"
    assert agents["coder"]["lease_attempt_id"] == "T-9#1"
    assert agents["coder"]["presence_state"] == "online"

    from app import fleet as fleet_service
    def expire(board):
        t = board.tasks["T-9"]
        t.lease_expires = datetime.now(timezone.utc) - timedelta(minutes=1)
    fleet_service.mutate("tenant-a", expire, sweep=False)
    agents = {a["agent_id"]: a for a in client.get("/agents", headers=ADMIN).json()}
    assert agents["coder"]["presence_state"] == "lease_expired"
    assert agents["coder"]["lease_expires_at"] is not None


def test_guards_retry_attempts_task_filter_and_done_heartbeat(client):
    """wuse #172 rework: retry attempts guard, list_deliveries task_id
    pushdown, DONE heartbeat with stale lease is not lease_expired."""
    from app import storage as db
    r = client.post("/tasks", json={"agent_id": "coder", "title": "job"},
                    headers=ADMIN)
    task_id = r.json()["task_id"]
    d = db.list_deliveries("tenant-a", task_id=task_id)
    assert len(d) == 1
    assert db.list_deliveries("tenant-a", task_id="no-such-task") == []
    did = d[0]["delivery_id"]
    now = datetime.now(timezone.utc).isoformat()
    # Stale expected_attempts (concurrent sweep already bumped): no-op.
    assert db.mark_delivery_retry(did, 2, now, now,
                                  expected_attempts=99) is False
    assert db.list_deliveries("tenant-a", task_id=task_id)[0]["attempts"] == 1
    assert db.mark_delivery_retry(did, 2, now, now,
                                  expected_attempts=1) is True
    # Second writer with the same read value loses.
    assert db.mark_delivery_retry(did, 2, now, now,
                                  expected_attempts=1) is False

    from app import fleet as fleet_service
    from octopus.fleet.models import AgentStatus, Heartbeat
    past = datetime.now(timezone.utc) - timedelta(hours=2)
    hb = Heartbeat(role="coder", status=AgentStatus.DONE,
                   attempt_id="T-1#1", at=past, lease_expires=past)
    view = fleet_service.heartbeat_view(hb, datetime.now(timezone.utc))
    assert view["lease_expired"] is False
    assert view["presence_state"] != "lease_expired"
    hb2 = Heartbeat(role="coder", status=AgentStatus.WORKING,
                    attempt_id="T-1#1", at=past, lease_expires=past)
    view2 = fleet_service.heartbeat_view(hb2, datetime.now(timezone.utc))
    assert view2["lease_expired"] is True
