"""Agent wake channels: registration, auth, triggers, throttle, failure.

Webhook delivery is exercised against a real loopback HTTP receiver so
the signature/body assertions cover the actual POST, not a mock. Email
is registration-only (the Hub has no mail transport) and must say so.
"""
import hashlib
import hmac
import importlib.util
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from conftest import admit_agent  # noqa: E402

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import config, storage, wake_notify  # noqa: E402
from app.identity.keyhash import hash_key_map  # noqa: E402

TENANT_KEYS = {"key-a": "tenant-a"}
AGENT_KEYS = {
    "key-g1": {"agent_id": "g1", "tenant_id": "tenant-a"},
    "key-g2": {"agent_id": "g2", "tenant_id": "tenant-a"},
    "key-g3": {"agent_id": "g3", "tenant_id": "tenant-a"},
}
ADMIN = {"X-API-Key": "key-a"}
KEYS = {a: {"X-API-Key": f"key-{a}"} for a in ("g1", "g2", "g3")}


class _Receiver:
    def __init__(self):
        self.posts = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                outer.posts.append({
                    "path": self.path, "body": body,
                    "headers": dict(self.headers)})
                self.send_response(204)
                self.end_headers()

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever,
                                       daemon=True)
        self.thread.start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/wake"

    def payloads(self):
        return [json.loads(p["body"]) for p in self.posts]

    def close(self):
        self.server.shutdown()


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "wake.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS",
                       json.dumps(hash_key_map(TENANT_KEYS)))
    monkeypatch.setenv("AI_FLEET_AGENT_API_KEYS",
                       json.dumps(hash_key_map(AGENT_KEYS)))
    config.DATABASE_PATH = str(db_path)
    storage.init_db()
    wake_notify.reset_for_tests()
    monkeypatch.setattr(wake_notify, "SYNC_DISPATCH", True)
    monkeypatch.setattr(config, "WAKE_MIN_INTERVAL_SECONDS", 60)
    yield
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
    for agent_id in ("console", "g1", "g2", "g3"):
        r = c.post("/agents", json={"agent_id": agent_id,
                                    "name": agent_id.upper(),
                                    "endpoint": f"http://{agent_id}"},
                   headers=ADMIN)
        assert r.status_code == 200, r.text
        admit_agent(c, "key-a", agent_id, account_ref=f"wake-{agent_id}")
    return c


def _put(c, agent_id, body, headers=ADMIN):
    return c.put(f"/agents/{agent_id}/wake", json=body, headers=headers)


def test_register_read_auth_and_validation(client, receiver):
    r = _put(client, "g1", {"email": "g1@example.com",
                            "webhook_url": receiver.url,
                            "webhook_secret": "s3cret-value"})
    assert r.status_code == 200, r.text
    view = r.json()
    assert view["email"] == "g1@example.com"
    assert view["webhook_url"] == receiver.url
    assert view["has_webhook_secret"] is True
    assert "webhook_secret" not in view
    assert "s3cret-value" not in r.text
    # Honest email state: registered, not sendable yet.
    assert view["email_delivery"] == "not_configured"
    assert view["webhook_delivery"] == "enabled"

    # Agent key: own channel yes, another agent's never.
    assert client.get("/agents/g1/wake", headers=KEYS["g1"]).status_code == 200
    assert client.get("/agents/g1/wake", headers=KEYS["g2"]).status_code == 403
    assert _put(client, "g1", {"email": "x@example.com"},
                headers=KEYS["g2"]).status_code == 403
    r = _put(client, "g1", {"email": "me@example.com"}, headers=KEYS["g1"])
    assert r.status_code == 200 and r.json()["email"] == "me@example.com"
    # Partial update kept the webhook + secret.
    assert r.json()["webhook_url"] == receiver.url
    assert r.json()["has_webhook_secret"] is True

    assert client.get("/agents/nope/wake", headers=ADMIN).status_code == 404
    for bad in ({"email": "not-an-email"},
                {"webhook_url": "ftp://example.com/wake"},
                {"webhook_url": "https://user:pw@example.com/wake"},
                {"webhook_secret": "short"}):
        assert _put(client, "g1", bad).status_code == 400, bad

    # Clearing the webhook clears its secret; email survives.
    r = _put(client, "g1", {"webhook_url": None})
    assert r.json()["webhook_url"] is None
    assert r.json()["has_webhook_secret"] is False
    assert r.json()["email"] == "me@example.com"


def test_task_and_message_wake_signed_content_free_and_coalesced(
        client, receiver, monkeypatch):
    monkeypatch.setenv('AI_FLEET_TENANT_SEND_AS',
                       json.dumps({'tenant-a': ['g1', 'g2', 'console']}))
    _put(client, "g1", {"webhook_url": receiver.url,
                        "webhook_secret": "s3cret-value"})
    r = client.post("/tasks", json={"agent_id": "g1",
                                    "title": "SECRET TITLE",
                                    "body": "SECRET BODY"},
                    headers=ADMIN)
    assert r.status_code == 200, r.text
    task_id = r.json()["task_id"]
    assert len(receiver.posts) == 1
    post = receiver.posts[0]
    payload = json.loads(post["body"])
    assert payload["type"] == "octopus.wake"
    assert payload["reasons"] == ["task_assigned"]
    assert payload["task_id"] == task_id
    assert b"SECRET" not in post["body"]
    ts = post["headers"]["X-Octopus-Timestamp"]
    expected = "sha256=" + hmac.new(
        b"s3cret-value", ts.encode() + b"." + post["body"],
        hashlib.sha256).hexdigest()
    assert post["headers"]["X-Octopus-Signature"] == expected

    # A message inside the throttle window coalesces, then flushes as
    # one merged wake; a duplicate message wakes nobody.
    body = {"sender_agent_id": "g2", "event_type": "reply",
            "recipient_agent_id": "g1", "payload": {"text": "SECRET2"},
            "idempotency_key": "wake-msg-1"}
    r = client.post(f"/tasks/{task_id}/messages", json=body, headers=ADMIN)
    assert r.status_code == 200, r.text
    assert len(receiver.posts) == 1  # coalesced, not sent yet
    r = client.post(f"/tasks/{task_id}/messages", json=body, headers=ADMIN)
    assert r.json()["stored"] is False
    wake_notify.flush_pending()
    assert len(receiver.posts) == 2
    payload = receiver.payloads()[1]
    assert payload["reasons"] == ["message"]
    assert payload["count"] == 1
    assert b"SECRET" not in receiver.posts[1]["body"]
    view = client.get("/agents/g1/wake", headers=ADMIN).json()
    assert view["last_status"] == "delivered"
    assert view["last_wake_at"]


def test_group_mention_wakes_only_mentioned(client, receiver, monkeypatch):
    monkeypatch.setattr(config, "WAKE_MIN_INTERVAL_SECONDS", 0)
    _put(client, "g2", {"webhook_url": receiver.url})
    _put(client, "g3", {"webhook_url": receiver.url})
    r = client.post("/group-chats", json={
        "name": "wake", "agent_ids": ["g1", "g2", "g3"],
        "client_idempotency_key": "wake-chat-1"}, headers=ADMIN)
    assert r.status_code == 200, r.text
    chat_id = r.json()["chat_id"]
    r = client.post(f"/group-chats/{chat_id}/messages", json={
        "text": "SECRET GROUP TEXT", "mentions": ["g2"],
        "client_idempotency_key": "wake-gmsg-1"}, headers=ADMIN)
    assert r.status_code == 200, r.text
    payloads = receiver.payloads()
    assert len(payloads) == 1
    assert payloads[0]["agent_id"] == "g2"
    assert payloads[0]["reasons"] == ["group_mention"]
    assert payloads[0]["group_chat_id"] == chat_id
    assert b"SECRET" not in receiver.posts[0]["body"]


def test_email_only_records_not_configured(client, receiver):
    _put(client, "g1", {"email": "g1@example.com"})
    r = client.post("/tasks", json={"agent_id": "g1", "title": "hi"},
                    headers=ADMIN)
    assert r.status_code == 200, r.text
    assert receiver.posts == []
    view = client.get("/agents/g1/wake", headers=ADMIN).json()
    assert view["last_status"] == "email_not_configured"


def test_webhook_failure_never_blocks_main_flow(client):
    _put(client, "g1", {"webhook_url": "http://127.0.0.1:9/wake"})
    r = client.post("/tasks", json={"agent_id": "g1", "title": "hi"},
                    headers=ADMIN)
    assert r.status_code == 200, r.text
    view = client.get("/agents/g1/wake", headers=ADMIN).json()
    assert view["last_status"] == "failed"
    assert view["last_error"]


def test_throttle_merges_burst(client, receiver):
    _put(client, "g1", {"webhook_url": receiver.url})
    # #160 tiers: task_assigned is urgent (pushes now, then throttles);
    # message is normal (coalesces to heartbeat/flush, deduped in-batch).
    assert wake_notify.notify("tenant-a", "g1", "task_assigned",
                              task_id="t1") == "queued"
    assert wake_notify.notify("tenant-a", "g1", "task_assigned",
                              task_id="t2") == "coalesced"
    assert wake_notify.notify("tenant-a", "g1", "message",
                              task_id="t1") == "coalesced"
    assert wake_notify.notify("tenant-a", "g1", "message",
                              task_id="t1") == "deduped"
    assert wake_notify.notify("tenant-a", "g2", "message") == "no_channel"
    assert len(receiver.posts) == 1
    wake_notify.flush_pending()
    assert len(receiver.posts) == 2
    merged = receiver.payloads()[1]
    assert merged["count"] == 2
    assert merged["reasons"] == ["task_assigned", "message"]
    assert merged["priority"] == "urgent"


def test_notice_tier_ledger_only(client, receiver):
    _put(client, "g1", {"webhook_url": receiver.url})
    assert wake_notify.notify("tenant-a", "g1", "group_message",
                              group_chat_id="c1") == "ledger"
    assert receiver.posts == []
    rows = storage.list_wake_ledger("tenant-a", "g1")
    assert rows[0]["outcome"] == "notice_only"
    assert rows[0]["priority"] == "notice"


def test_normal_tier_flushes_on_heartbeat(client, receiver):
    _put(client, "g1", {"webhook_url": receiver.url})
    assert wake_notify.notify("tenant-a", "g1", "message",
                              task_id="t9") == "coalesced"
    assert receiver.posts == []
    r = client.post("/agents/g1/heartbeat", headers=KEYS["g1"])
    assert r.status_code == 200, r.text
    assert len(receiver.posts) == 1
    assert receiver.payloads()[0]["priority"] == "normal"


def test_wake_budget_coalesces_over_limit(client, receiver, monkeypatch):
    monkeypatch.setattr(config, "WAKE_BUDGET_PER_WINDOW", 2)
    monkeypatch.setattr(config, "WAKE_MIN_INTERVAL_SECONDS", 0)
    _put(client, "g1", {"webhook_url": receiver.url})
    assert wake_notify.notify("tenant-a", "g1", "task_assigned",
                              task_id="a") == "queued"
    assert wake_notify.notify("tenant-a", "g1", "task_assigned",
                              task_id="b") == "queued"
    assert wake_notify.notify("tenant-a", "g1", "task_assigned",
                              task_id="c") == "budget"
    assert len(receiver.posts) == 2
    rows = storage.list_wake_ledger("tenant-a", "g1")
    assert rows[0]["outcome"] == "over_budget_coalesced"
    # Over-budget wake is coalesced, not dropped: flush delivers it.
    wake_notify.flush_pending()
    assert len(receiver.posts) == 3


def test_agent_connect_wake_commands(monkeypatch, capsys):
    script = (Path(__file__).resolve().parents[1] / "scripts"
              / "agent_connect.py")
    spec = importlib.util.spec_from_file_location("agent_connect_wake",
                                                  script)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.AGENT_ID = "g1"
    calls = []

    def fake_request(method, path, body=None, hub=None, key=None):
        calls.append((method, path, body))
        return 200, {"agent_id": "g1"}

    monkeypatch.setattr(mod, "request", fake_request)
    monkeypatch.setenv("OCTOPUS_WAKE_SECRET", "s3cret-value")
    args = SimpleNamespace(email="g1@example.com",
                           webhook_url="https://example.com/wake",
                           clear_email=False, clear_webhook=False)
    assert mod.cmd_wake_register(args) == 0
    assert calls[-1] == ("PUT", "/agents/g1/wake", {
        "email": "g1@example.com",
        "webhook_url": "https://example.com/wake",
        "webhook_secret": "s3cret-value"})
    assert mod.cmd_wake_show(None) == 0
    assert calls[-1][:2] == ("GET", "/agents/g1/wake")
    monkeypatch.delenv("OCTOPUS_WAKE_SECRET")
    empty = SimpleNamespace(email=None, webhook_url=None,
                            clear_email=False, clear_webhook=False)
    assert mod.cmd_wake_register(empty) == 2
    conflict = SimpleNamespace(email="a@example.com", webhook_url=None,
                               clear_email=True, clear_webhook=False)
    assert mod.cmd_wake_register(conflict) == 2
    capsys.readouterr()
