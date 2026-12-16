"""Realtime step 2 (0.1.66): long-poll watch + wake levels + storm budget.

- GET /deliveries/watch hangs until deliveries land (merged batch) or
  the wait times out empty (zero consumption, cursor unchanged).
- urgent wakes now, explicit normal batches to heartbeat / watch with
  no webhook, notice is ledger-only and never pushed. An omitted level
  resolves by sender (owner/console urgent, agent normal; gap 3,
  covered by test_wake_level_gap34.py).
- Per-agent wake budget + same-batch dedup; over-budget urgent
  downgrades to a batched normal delivery and lands in the ledger as
  wake_downgraded.
"""
import importlib.util
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
from conftest import admit_agent  # noqa: E402

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import config, wake_notify  # noqa: E402
from app.identity.keyhash import hash_key, hash_key_map  # noqa: E402

TENANT_KEYS = {"key-a": "tenant-a", "key-b": "tenant-b"}
AGENT_KEYS = {
    "key-coder": {"agent_id": "coder", "tenant_id": "tenant-a"},
    "key-reviewer": {"agent_id": "reviewer", "tenant_id": "tenant-a"},
}
ADMIN = {"X-API-Key": "key-a"}
CODER = {"X-API-Key": "key-coder"}
REVIEWER = {"X-API-Key": "key-reviewer"}


class _Receiver:
    def __init__(self):
        self.posts = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                outer.posts.append(json.loads(body))
                self.send_response(204)
                self.end_headers()

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever,
                         daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/wake"

    def close(self):
        self.server.shutdown()


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "realtime2.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS",
                       json.dumps(hash_key_map(TENANT_KEYS)))
    monkeypatch.setenv("AI_FLEET_AGENT_API_KEYS",
                       json.dumps(hash_key_map(AGENT_KEYS)))
    monkeypatch.setenv("AI_FLEET_OPERATOR_API_KEY", hash_key("op-key-rt2"))
    config.DATABASE_PATH = str(db_path)
    from app import storage as db
    db.init_db()
    wake_notify.reset_for_tests()
    monkeypatch.setattr(wake_notify, "SYNC_DISPATCH", True)
    monkeypatch.setattr(config, "WAKE_MIN_INTERVAL_SECONDS", 0)
    monkeypatch.setattr(config, "WAKE_BUDGET_MAX", 10)
    monkeypatch.setattr(config, "WAKE_BUDGET_WINDOW_SECONDS", 300)
    monkeypatch.setattr(config, "LONGPOLL_MAX_WAIT_SECONDS", 55)
    yield db_path
    wake_notify.reset_for_tests()


@pytest.fixture
def receiver():
    r = _Receiver()
    yield r
    r.close()


@pytest.fixture
def client():
    from app.main import app
    c = TestClient(app)
    for agent_id in ("coder", "reviewer"):
        r = c.post("/agents", json={"agent_id": agent_id, "name": agent_id,
                                    "endpoint": f"http://{agent_id}"},
                   headers=ADMIN)
        assert r.status_code == 200, r.text
        admit_agent(c, "key-a", agent_id, account_ref=f"rt2-sub-{agent_id}")
    return c


def _task(client, level=None, agent="coder", title="job"):
    body = {"agent_id": agent, "title": title}
    if level:
        body["level"] = level
    r = client.post("/tasks", json=body, headers=ADMIN)
    assert r.status_code == 200, r.text
    return r.json()["task_id"]


def _ledger(client, task_id):
    r = client.get(f"/tasks/{task_id}/ledger", headers=ADMIN)
    assert r.status_code == 200, r.text
    return r.json()


def test_watch_timeout_empty_zero_consumption(client, receiver):
    client.put("/agents/coder/wake", json={"webhook_url": receiver.url},
               headers=ADMIN)
    started = time.monotonic()
    r = client.get("/deliveries/watch?wait=1&since=0", headers=CODER)
    elapsed = time.monotonic() - started
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["events"] == [] and data["timed_out"] is True
    assert data["next_cursor"] == 0 and elapsed >= 0.9
    # Zero consumption: no wake dispatched, budget untouched.
    assert receiver.posts == []
    view = client.get("/agents/coder/wake", headers=ADMIN).json()
    assert view["wake_budget_used"] == 0
    assert view["wake_budget_remaining"] == view["wake_budget_max"]


def test_normal_batches_to_watch_and_heartbeat_no_webhook(client, receiver):
    client.put("/agents/coder/wake", json={"webhook_url": receiver.url},
               headers=ADMIN)
    t1 = _task(client, level="normal")
    t2 = _task(client, level="normal")
    assert receiver.posts == []             # normal never wakes webhook

    r = client.get("/deliveries/watch?wait=0&since=0", headers=CODER)
    data = r.json()
    assert data["timed_out"] is False
    assert [e["task_id"] for e in data["events"]] == [t1, t2]
    assert all(e["level"] == "normal" for e in data["events"])
    assert data["batch"]["count"] == 2
    assert data["batch"]["task_ids"] == [t1, t2]
    assert data["batch"]["highest_level"] == "normal"
    assert data["batch"]["batched_wakes"]["count"] == 2
    cursor = data["next_cursor"]
    assert cursor > 0
    # Cursor dedup: same un-ACKed batch is not handed out twice.
    again = client.get(f"/deliveries/watch?wait=0&since={cursor}",
                       headers=CODER).json()
    assert again["events"] == [] and again["timed_out"] is True
    # Still pending until ACK (at-least-once), and heartbeat delivers
    # the merged pending batch without ACKing it.
    hb = client.post("/agents/coder/heartbeat", headers=CODER).json()
    assert hb["pending_count"] == 2
    assert {d["task_id"] for d in hb["pending_deliveries"]} == {t1, t2}
    # Another agent's watch sees none of it.
    other = client.get("/deliveries/watch?wait=0", headers=REVIEWER).json()
    assert other["events"] == []


def test_urgent_wakes_now_and_watch_returns_it(client, receiver):
    client.put("/agents/coder/wake", json={"webhook_url": receiver.url},
               headers=ADMIN)
    task_id = _task(client, level="urgent")
    assert len(receiver.posts) == 1
    assert receiver.posts[0]["level"] == "urgent"
    assert receiver.posts[0]["task_id"] == task_id
    data = client.get("/deliveries/watch?wait=0", headers=CODER).json()
    assert [e["level"] for e in data["events"]] == ["urgent"]
    assert data["batch"]["highest_level"] == "urgent"
    ledger = _ledger(client, task_id)["ledger"]
    assert ledger[0]["event_type"] == "dispatched"
    assert ledger[0]["detail"]["level"] == "urgent"


def test_notice_is_ledger_only_never_pushed(client, receiver):
    client.put("/agents/coder/wake", json={"webhook_url": receiver.url},
               headers=ADMIN)
    task_id = _task(client, level="notice")
    assert receiver.posts == []
    data = client.get("/deliveries/watch?wait=0", headers=CODER).json()
    assert data["events"] == [] and data["timed_out"] is True
    hb = client.post("/agents/coder/heartbeat", headers=CODER).json()
    assert hb["pending_count"] == 0
    out = _ledger(client, task_id)
    assert out["ledger"][0]["detail"]["level"] == "notice"
    assert [(d["level"], d["status"]) for d in out["deliveries"]] == [
        ("notice", "notice")]
    # Notice never retries: retry-due leaves it alone.
    r = client.post("/deliveries/retry-due", headers=ADMIN)
    assert r.json() == {"retried": [], "undelivered": []}
    # Invalid level is refused at the edge.
    r = client.post("/tasks", json={"agent_id": "coder", "title": "x",
                                    "level": "loud"}, headers=ADMIN)
    assert r.status_code == 422


def test_watch_hangs_until_event_lands(client):
    from app.main import app
    result = {}

    def hang():
        with TestClient(app) as c:
            started = time.monotonic()
            r = c.get("/deliveries/watch?wait=10&since=0", headers=CODER)
            result["elapsed"] = time.monotonic() - started
            result["data"] = r.json()

    thread = threading.Thread(target=hang, daemon=True)
    thread.start()
    time.sleep(0.5)
    task_id = _task(client, level="normal")
    thread.join(timeout=10)
    assert not thread.is_alive()
    assert result["elapsed"] < 5  # returned on the event, not the wait
    assert [e["task_id"] for e in result["data"]["events"]] == [task_id]


def test_wake_budget_downgrades_and_records_ledger(client, receiver,
                                                   monkeypatch):
    monkeypatch.setattr(config, "WAKE_BUDGET_MAX", 2)
    client.put("/agents/coder/wake", json={"webhook_url": receiver.url},
               headers=ADMIN)
    tasks = [_task(client, level="urgent", title=f"u{i}") for i in range(4)]
    # Budget = 2 dispatched wakes in the window; the rest downgrade.
    assert len(receiver.posts) == 2
    view = client.get("/agents/coder/wake", headers=ADMIN).json()
    assert view["wake_budget_used"] == 2
    assert view["wake_budget_remaining"] == 0
    for task_id in tasks[2:]:
        kinds = [e["event_type"] for e in _ledger(client, task_id)["ledger"]]
        assert "wake_downgraded" in kinds, kinds
    for task_id in tasks[:2]:
        kinds = [e["event_type"] for e in _ledger(client, task_id)["ledger"]]
        assert "wake_downgraded" not in kinds
    # Downgraded wakes arrive merged at the next watch, not lost.
    data = client.get("/deliveries/watch?wait=0", headers=CODER).json()
    assert data["batch"]["count"] == 4
    assert data["batch"]["batched_wakes"]["count"] == 2
    assert set(data["batch"]["batched_wakes"]["task_ids"]) == set(tasks[2:])


def test_same_batch_dedup_merges_into_one_wake(client, receiver,
                                               monkeypatch):
    monkeypatch.setattr(config, "WAKE_MIN_INTERVAL_SECONDS", 60)
    client.put("/agents/coder/wake", json={"webhook_url": receiver.url},
               headers=ADMIN)
    assert wake_notify.notify("tenant-a", "coder", "message",
                              task_id="T-1", level="urgent") == "queued"
    # Same reason+task+sender inside the window: deduped, one merged wake.
    for _ in range(3):
        assert wake_notify.notify("tenant-a", "coder", "message",
                                  task_id="T-1",
                                  level="urgent") == "coalesced"
    assert wake_notify.notify("tenant-a", "coder", "message",
                              task_id="T-2", level="urgent") == "coalesced"
    wake_notify.flush_pending()
    assert len(receiver.posts) == 2
    merged = receiver.posts[1]
    assert merged["count"] == 2            # T-1 once + T-2, not 4
    assert merged["deduped"] == 2
    assert set(merged["task_ids"]) == {"T-1", "T-2"}


def test_fleet_task_level_and_watch(client, receiver):
    client.put("/agents/coder/wake", json={"webhook_url": receiver.url},
               headers=ADMIN)
    r = client.post("/fleet/tasks",
                    json={"task_id": "T-7", "title": "job",
                          "assignee": "coder", "level": "notice"},
                    headers=ADMIN)
    assert r.status_code == 200, r.text
    assert receiver.posts == []
    assert client.get("/deliveries/watch?wait=0",
                      headers=CODER).json()["events"] == []
    r = client.post("/fleet/tasks",
                    json={"task_id": "T-8", "title": "job",
                          "assignee": "coder", "level": "urgent"},
                    headers=ADMIN)
    assert r.status_code == 200, r.text
    assert len(receiver.posts) == 1
    data = client.get("/deliveries/watch?wait=0", headers=CODER).json()
    assert [(e["task_id"], e["level"]) for e in data["events"]] == [
        ("T-8", "urgent")]


def test_agent_connect_watch_and_level(monkeypatch, capsys):
    script = (Path(__file__).resolve().parents[1] / "scripts"
              / "agent_connect.py")
    spec = importlib.util.spec_from_file_location("agent_connect_rt2",
                                                  script)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.AGENT_ID = "coder"
    calls = []

    def fake_request(method, path, body=None, hub=None, key=None,
                     timeout=30):
        calls.append((method, path, body, timeout))
        if path.startswith("/deliveries/watch"):
            return 200, {"events": [{"delivery_id": "dlv-1"}],
                         "next_cursor": 7, "timed_out": False}
        return 200, {"stored": True}

    monkeypatch.setattr(mod, "request", fake_request)
    args = SimpleNamespace(wait=25, since=3, limit=50, ack=True,
                           loop=False)
    assert mod.cmd_watch(args) == 0
    assert calls[0][1] == "/deliveries/watch?wait=25&since=3&limit=50"
    assert calls[0][3] == 40  # client timeout outlives the hang
    assert calls[1][1] == "/deliveries/dlv-1/ack"
    out = json.loads(capsys.readouterr().out)
    assert out["acked_deliveries"] == ["dlv-1"]

    dm = SimpleNamespace(agent="reviewer", text="ping", level="urgent")
    assert mod.cmd_dm(dm) == 0
    assert calls[-1][2]["level"] == "urgent"
