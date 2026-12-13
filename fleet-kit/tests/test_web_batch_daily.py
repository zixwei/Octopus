"""#163 web-batch daily digest: response tiers + accumulation.

A web-only member (GPT/Gemini web) has no wakeable process. Marking it
web_batch makes wakes accumulate in the Hub instead of pushing; one
digest read collects queued reasons + open tasks. Realtime members
keep the existing push behaviour untouched.
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from conftest import admit_agent  # noqa: E402

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import config, storage, wake_notify  # noqa: E402
from app.identity.keyhash import hash_key_map  # noqa: E402

TENANT_KEYS = {"key-a": "tenant-a"}
AGENT_KEYS = {
    "key-web1": {"agent_id": "web1", "tenant_id": "tenant-a"},
    "key-g1": {"agent_id": "g1", "tenant_id": "tenant-a"},
}
ADMIN = {"X-API-Key": "key-a"}
KEYS = {a: {"X-API-Key": f"key-{a}"} for a in ("web1", "g1")}


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "batch.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS",
                       json.dumps(hash_key_map(TENANT_KEYS)))
    monkeypatch.setenv("AI_FLEET_AGENT_API_KEYS",
                       json.dumps(hash_key_map(AGENT_KEYS)))
    config.DATABASE_PATH = str(db_path)
    storage.init_db()
    wake_notify.reset_for_tests()
    monkeypatch.setattr(wake_notify, "SYNC_DISPATCH", True)
    yield
    wake_notify.reset_for_tests()


@pytest.fixture
def client():
    from app.main import app

    c = TestClient(app)
    for agent_id in ("web1", "g1"):
        r = c.post("/agents", json={"agent_id": agent_id,
                                    "name": agent_id.upper(),
                                    "endpoint": f"http://{agent_id}"},
                   headers=ADMIN)
        assert r.status_code == 200, r.text
        admit_agent(c, "key-a", agent_id, account_ref=f"batch-{agent_id}")
    return c


def _put(c, agent_id, body, headers=ADMIN):
    return c.put(f"/agents/{agent_id}/wake", json=body, headers=headers)


def test_tier_registration_and_validation(client):
    # Default tier is realtime; view says so.
    view = client.get("/agents/web1/wake", headers=ADMIN).json()
    assert view["response_tier"] == "realtime"

    r = _put(client, "web1", {"response_tier": "web_batch",
                              "batch_interval_hours": 12})
    assert r.status_code == 200, r.text
    view = r.json()
    assert view["response_tier"] == "web_batch"
    assert view["batch_interval_hours"] == 12
    assert view["batch_pending"] == 0
    assert view["next_batch_due_at"] is None  # never batched: due now

    for bad in ({"response_tier": "instant"},
                {"batch_interval_hours": 0},
                {"batch_interval_hours": 999}):
        assert _put(client, "web1", bad).status_code == 400, bad

    # Partial update of another field keeps the tier.
    r = _put(client, "web1", {"email": "web1@example.com"})
    assert r.json()["response_tier"] == "web_batch"


def test_web_batch_accumulates_instead_of_pushing(client):
    _put(client, "web1", {"response_tier": "web_batch"})
    # No webhook/email push is attempted; wakes queue up.
    assert wake_notify.notify("tenant-a", "web1", "task_assigned",
                              task_id="t1") == "batched"
    assert wake_notify.notify("tenant-a", "web1", "group_mention",
                              group_chat_id="c1") == "batched"
    assert wake_notify.notify("tenant-a", "web1", "task_assigned",
                              task_id="t2") == "batched"
    view = client.get("/agents/web1/wake", headers=ADMIN).json()
    assert view["batch_pending"] == 3
    assert view["last_status"] is None  # nothing was pushed

    # Realtime member without a channel is unchanged.
    assert wake_notify.notify("tenant-a", "g1", "task_assigned") == "no_channel"


def test_digest_peek_then_drain(client):
    _put(client, "web1", {"response_tier": "web_batch",
                          "batch_interval_hours": 24})
    wake_notify.notify("tenant-a", "web1", "task_assigned", task_id="t1")
    wake_notify.notify("tenant-a", "web1", "message", task_id="t1",
                       sender_agent_id="g1")
    # An open task assigned to web1 rides along in the digest.
    r = client.post("/tasks", json={"agent_id": "web1",
                                    "title": "daily summary job"},
                    headers=ADMIN)
    assert r.status_code in (200, 201), r.text

    digest = client.get("/agents/web1/wake/batch", headers=ADMIN).json()
    assert digest["response_tier"] == "web_batch"
    assert digest["queued_wakes"] >= 2
    assert digest["reasons"]["task_assigned"] >= 1
    assert digest["reasons"]["message"] == 1
    assert any(t["title"] == "daily summary job"
               for t in digest["open_tasks"])
    assert digest["drained"] is False
    # Peek changed nothing.
    again = client.get("/agents/web1/wake/batch", headers=ADMIN).json()
    assert again["queued_wakes"] == digest["queued_wakes"]

    drained = client.get("/agents/web1/wake/batch?drain=true",
                         headers=KEYS["web1"]).json()
    assert drained["drained"] is True
    assert drained["queued_wakes"] == digest["queued_wakes"]
    assert drained["last_batch_at"] is not None
    assert drained["next_batch_due_at"] is not None  # +24h from now

    empty = client.get("/agents/web1/wake/batch", headers=ADMIN).json()
    assert empty["queued_wakes"] == 0
    # Open tasks still listed after drain (state lives in the ledger).
    assert any(t["title"] == "daily summary job"
               for t in empty["open_tasks"])


def test_batch_auth_boundaries(client):
    _put(client, "web1", {"response_tier": "web_batch"})
    # Another agent's key cannot read or drain web1's digest.
    assert client.get("/agents/web1/wake/batch",
                      headers=KEYS["g1"]).status_code == 403
    assert client.get("/agents/nope/wake/batch",
                      headers=ADMIN).status_code == 404
