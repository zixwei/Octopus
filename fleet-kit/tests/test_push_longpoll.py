"""Hub push: long-poll wait, wake priority tiers, storm budget, dedup.

Covers the realtime-tier contract: an agent parks one
GET /agents/me/wait instead of polling; urgent/normal wakes break the
wait, notice-tier signals never do (ledger only, piggyback later);
repeated signals for the same task dedup-merge; the hourly wake
budget caps webhook dispatch even for urgent wakes.
"""
import json
import os
import sys
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from conftest import admit_agent  # noqa: E402

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import config, push, storage, wake_notify  # noqa: E402
from app.identity.keyhash import hash_key_map  # noqa: E402

TENANT_KEYS = {"key-a": "tenant-a"}
AGENT_KEYS = {
    "key-g1": {"agent_id": "g1", "tenant_id": "tenant-a"},
    "key-g2": {"agent_id": "g2", "tenant_id": "tenant-a"},
}
ADMIN = {"X-API-Key": "key-a"}
G1 = {"X-API-Key": "key-g1"}


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "push.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS",
                       json.dumps(hash_key_map(TENANT_KEYS)))
    monkeypatch.setenv("AI_FLEET_AGENT_API_KEYS",
                       json.dumps(hash_key_map(AGENT_KEYS)))
    config.DATABASE_PATH = str(db_path)
    storage.init_db()
    wake_notify.reset_for_tests()
    push.reset_for_tests()
    monkeypatch.setattr(wake_notify, "SYNC_DISPATCH", True)
    monkeypatch.setattr(config, "WAKE_MIN_INTERVAL_SECONDS", 60)
    monkeypatch.setattr(config, "WAKE_BUDGET_PER_HOUR", 60)
    yield
    wake_notify.reset_for_tests()
    push.reset_for_tests()


@pytest.fixture()
def client():
    from app.main import app

    c = TestClient(app)
    for agent_id in ("console", "g1", "g2"):
        r = c.post("/agents", json={"agent_id": agent_id,
                                    "name": agent_id.upper(),
                                    "endpoint": f"http://{agent_id}"},
                   headers=ADMIN)
        assert r.status_code == 200, r.text
        admit_agent(c, "key-a", agent_id, account_ref=f"push-{agent_id}")
    return c


def test_wait_requires_agent_credential(client):
    assert client.get("/agents/me/wait?timeout=0", headers=ADMIN).status_code == 401
    r = client.get("/agents/me/wait?timeout=0", headers=G1)
    assert r.status_code == 200, r.text
    assert r.json() == {"agent_id": "g1", "wakes": [],
                        "latest_seq": 0, "timed_out": True}


def test_urgent_breaks_parked_wait(client):
    result = {}

    def park():
        r = client.get("/agents/me/wait?since=0&timeout=10", headers=G1)
        result["body"] = r.json()

    t = threading.Thread(target=park)
    t.start()
    time.sleep(0.3)
    # No webhook registered: the long-poll ring is the channel.
    assert wake_notify.notify("tenant-a", "g1", "task_assigned",
                              task_id="t-1") == "no_channel"
    t.join(timeout=5)
    assert not t.is_alive()
    body = result["body"]
    assert body["timed_out"] is False
    assert body["latest_seq"] == 1
    assert body["wakes"][0]["priority"] == "urgent"
    assert body["wakes"][0]["reason"] == "task_assigned"
    assert body["wakes"][0]["task_id"] == "t-1"


def test_notice_never_breaks_wait_but_piggybacks(client):
    assert wake_notify.notify("tenant-a", "g1", "group_message",
                              group_chat_id="c-1") == "ledger_only"
    r = client.get("/agents/me/wait?since=0&timeout=0", headers=G1)
    assert r.json()["wakes"] == []
    assert r.json()["latest_seq"] == 0  # notice retained for piggyback
    wake_notify.notify("tenant-a", "g1", "message", task_id="t-2")
    r = client.get("/agents/me/wait?since=0&timeout=0", headers=G1)
    wakes = r.json()["wakes"]
    assert [w["priority"] for w in wakes] == ["notice", "normal"]
    assert r.json()["latest_seq"] == wakes[-1]["seq"]


def test_dedup_merges_repeated_signals(client):
    for _ in range(5):
        wake_notify.notify("tenant-a", "g1", "message", task_id="t-3")
    r = client.get("/agents/me/wait?since=0&timeout=0", headers=G1)
    wakes = r.json()["wakes"]
    assert len(wakes) == 1
    assert wakes[0]["count"] == 5


def test_urgent_bypasses_coalesce_window(client, monkeypatch):
    posts = []
    monkeypatch.setattr(wake_notify, "_post_webhook",
                        lambda url, secret, payload: posts.append(payload)
                        or ("delivered", None))
    client.put("/agents/g1/wake",
               json={"webhook_url": "http://127.0.0.1:9/wake"}, headers=ADMIN)
    assert wake_notify.notify("tenant-a", "g1", "message") == "queued"
    assert wake_notify.notify("tenant-a", "g1", "task_assigned") == "queued"
    assert wake_notify.notify("tenant-a", "g1", "message") == "coalesced"
    assert [p["priority"] for p in posts] == ["normal", "urgent"]
    wake_notify.flush_pending()
    assert len(posts) == 3
    assert posts[2]["reasons"] == ["message"]


def test_budget_caps_dispatch_and_merges_excess(client, monkeypatch):
    posts = []
    monkeypatch.setattr(config, "WAKE_BUDGET_PER_HOUR", 2)
    monkeypatch.setattr(wake_notify, "_post_webhook",
                        lambda url, secret, payload: posts.append(payload)
                        or ("delivered", None))
    client.put("/agents/g1/wake",
               json={"webhook_url": "http://127.0.0.1:9/wake"}, headers=ADMIN)
    assert wake_notify.notify("tenant-a", "g1", "task_assigned") == "queued"
    assert wake_notify.notify("tenant-a", "g1", "group_mention") == "queued"
    # Budget exhausted: even urgent merges pending instead of flooding.
    assert wake_notify.notify("tenant-a", "g1", "task_assigned",
                              task_id="t-9") == "budget_exceeded"
    assert wake_notify.notify("tenant-a", "g1", "message") == "budget_exceeded"
    assert len(posts) == 2
    view = client.get("/agents/g1/wake", headers=ADMIN).json()
    assert view["budget_per_hour"] == 2
    assert view["budget_used"] == 2
    assert view["priority_by_reason"]["group_message"] == "notice"
    # Forced flush (window freed) delivers one merged wake, not two.
    wake_notify.flush_pending()
    assert len(posts) == 3
    assert posts[2]["count"] == 2
    assert posts[2]["priority"] == "urgent"
