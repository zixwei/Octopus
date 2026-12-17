"""Agent wake channels: registration, auth, triggers, throttle, failure.

Webhook delivery is exercised against a real loopback HTTP receiver so
the signature/body assertions cover the actual POST, not a mock. Email
is the SMTP fallback wake (Crosswalk-style, with task summary); without
SMTP config it must honestly report not_configured.
"""
import hashlib
import hmac
import importlib.util
import json
import os
import ssl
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
        if agent_id == "console":
            # Reserved system sender: seeded directly (F1r).
            from app.messaging import now_iso

            storage.insert_agent(agent_id, "tenant-a", agent_id,
                                 f"http://{agent_id}", [],
                                 "Pending", now_iso())
        else:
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
    # Step 2 levels: an explicit normal dispatch batches to the next
    # heartbeat/watch and sends no webhook wake. (An omitted level
    # from the owner now resolves urgent -- gap 3.)
    r = client.post("/tasks", json={"agent_id": "g1", "title": "normal",
                                    "level": "normal"},
                    headers=ADMIN)
    assert r.status_code == 200, r.text
    assert receiver.posts == []
    r = client.post("/tasks", json={"agent_id": "g1",
                                    "title": "SECRET TITLE",
                                    "body": "SECRET BODY",
                                    "level": "urgent"},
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
            "idempotency_key": "wake-msg-1", "level": "urgent"}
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
    r = client.post("/tasks", json={"agent_id": "g1", "title": "hi",
                                    "level": "urgent"},
                    headers=ADMIN)
    assert r.status_code == 200, r.text
    assert receiver.posts == []
    view = client.get("/agents/g1/wake", headers=ADMIN).json()
    assert view["last_status"] == "email_not_configured"


def test_webhook_failure_never_blocks_main_flow(client):
    _put(client, "g1", {"webhook_url": "http://127.0.0.1:9/wake"})
    r = client.post("/tasks", json={"agent_id": "g1", "title": "hi",
                                    "level": "urgent"},
                    headers=ADMIN)
    assert r.status_code == 200, r.text
    view = client.get("/agents/g1/wake", headers=ADMIN).json()
    assert view["last_status"] == "failed"
    assert view["last_error"]


def test_throttle_merges_burst(client, receiver):
    _put(client, "g1", {"webhook_url": receiver.url})
    assert wake_notify.notify("tenant-a", "g1", "message") == "queued"
    assert wake_notify.notify("tenant-a", "g1", "task_assigned") == "coalesced"
    assert wake_notify.notify("tenant-a", "g1", "message") == "coalesced"
    assert wake_notify.notify("tenant-a", "g2", "message") == "no_channel"
    assert len(receiver.posts) == 1
    wake_notify.flush_pending()
    assert len(receiver.posts) == 2
    merged = receiver.payloads()[1]
    assert merged["count"] == 2
    assert merged["reasons"] == ["task_assigned", "message"]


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


def test_isolated_wake_single_id_no_merge_no_scan(client, receiver):
    """#z6ap7z: one test id -> one real POST, task_ids exactly [id],
    even inside the throttle window with a production wake pending;
    pending production wake is neither merged nor flushed."""
    _put(client, "g1", {"webhook_url": receiver.url,
                        "webhook_secret": "s3cret-value"})
    # Self-dispatch normally sends no wake; create the test task as g1.
    # Agent urgent dispatch is CONFIRM tier: grant, then retry.
    r = client.post("/tasks", json={"agent_id": "g1", "title": "iso",
                                    "level": "urgent"},
                    headers=KEYS["g1"])
    assert r.status_code == 403, r.text
    approval_id = r.json()["detail"]["approval_id"]
    assert client.post(f"/approvals/{approval_id}/approve",
                       headers=ADMIN, json={}).status_code == 200
    r = client.post("/tasks", json={"agent_id": "g1", "title": "iso",
                                    "level": "urgent",
                                    "approval_id": approval_id},
                    headers=KEYS["g1"])
    assert r.status_code == 200, r.text
    task_id = r.json()["task_id"]
    assert receiver.posts == []
    # Production wake occupies the throttle window, second coalesces.
    assert wake_notify.notify("tenant-a", "g1", "message",
                              task_id="prod-1") == "queued"
    assert wake_notify.notify("tenant-a", "g1", "message",
                              task_id="prod-2") == "coalesced"
    assert len(receiver.posts) == 1
    # Isolated wake bypasses coalescing and carries only the test id.
    r = client.post("/agents/g1/wake/isolated",
                    json={"task_id": task_id}, headers=KEYS["g1"])
    assert r.status_code == 200, r.text
    assert r.json()["task_ids"] == [task_id]
    assert len(receiver.posts) == 2
    payload = receiver.payloads()[1]
    assert payload["isolated"] is True
    assert payload["test_id"] == task_id
    assert payload["task_ids"] == [task_id]
    assert payload["task_id"] == task_id
    assert payload["count"] == 1
    assert payload["reasons"] == ["isolated_test"]
    # Duplicate delivery: repeat call is a repeat identical-id POST.
    r = client.post("/agents/g1/wake/isolated",
                    json={"task_id": task_id}, headers=KEYS["g1"])
    assert r.status_code == 200
    assert len(receiver.posts) == 3
    assert receiver.payloads()[2]["task_ids"] == [task_id]
    # Production pending wake still flushes separately, unmerged.
    wake_notify.flush_pending()
    assert len(receiver.posts) == 4
    assert receiver.payloads()[3]["task_ids"] == ["prod-2"]
    assert "isolated" not in receiver.payloads()[3]
    # Receive side: only this task's deliveries for this agent.
    r = client.get(f"/agents/g1/wake/isolated/{task_id}",
                   headers=KEYS["g1"])
    assert r.status_code == 200, r.text
    assert r.json()["task_ids"] == [task_id]
    assert all(d["task_id"] == task_id
               for d in r.json()["deliveries"])


def test_isolated_wake_auth_and_assignment(client, receiver):
    _put(client, "g1", {"webhook_url": receiver.url})
    r = client.post("/tasks", json={"agent_id": "g1", "title": "iso2",
                                    "level": "normal"},
                    headers=ADMIN)
    task_id = r.json()["task_id"]
    # Another agent cannot trigger or read g1's isolated path.
    assert client.post("/agents/g1/wake/isolated",
                       json={"task_id": task_id},
                       headers=KEYS["g2"]).status_code == 403
    assert client.get(f"/agents/g1/wake/isolated/{task_id}",
                      headers=KEYS["g2"]).status_code == 403
    # Task assigned to someone else / unknown task: no wake sent.
    r2 = client.post("/tasks", json={"agent_id": "g2", "title": "other"},
                     headers=ADMIN)
    assert client.post("/agents/g1/wake/isolated",
                       json={"task_id": r2.json()["task_id"]},
                       headers=KEYS["g1"]).status_code == 403
    assert client.post("/agents/g1/wake/isolated",
                       json={"task_id": "no-such-task"},
                       headers=KEYS["g1"]).status_code == 404
    # No webhook registered -> honest no_channel, nothing sent.
    r3 = client.post("/tasks", json={"agent_id": "g3", "title": "iso3"},
                     headers=ADMIN)
    r = client.post("/agents/g3/wake/isolated",
                    json={"task_id": r3.json()["task_id"]},
                    headers=KEYS["g3"])
    assert r.status_code == 200 and r.json()["result"] == "no_channel"
    assert receiver.posts == []
    # Bad id shape rejected at the notify layer.
    assert wake_notify.notify_isolated("tenant-a", "g1", "a/b") == "ignored"
    assert wake_notify.notify_isolated("tenant-a", "g1", "") == "ignored"


def _assert_verified_context(context):
    assert context is not None, "TLS context must be passed explicitly"
    assert context.check_hostname is True
    assert context.verify_mode == ssl.CERT_REQUIRED
    _FakeSMTP.contexts.append(context)


class _FakeSMTP:
    sent = []
    contexts = []

    def __init__(self, host, port, timeout=None, context=None):
        self.host, self.port = host, port
        if context is not None:  # SMTP_SSL path: peer must be verified
            _assert_verified_context(context)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def starttls(self, context=None):
        # STARTTLS must carry a verified context, never smtplib's
        # unverified stdlib fallback (credential would go to a MITM).
        _assert_verified_context(context)

    def login(self, username, password):
        self.username = username

    def send_message(self, message):
        _FakeSMTP.sent.append(message)


def _enable_smtp(client, monkeypatch, **overrides):
    """Store the SMTP account the way the owner does: app 密钥库 ->
    唤醒发信 writes secret octopus-wake-smtp (JSON, no agent grants).
    Environment variables must NOT enable it."""
    _FakeSMTP.sent = []
    _FakeSMTP.contexts = []
    monkeypatch.setattr(wake_notify.smtplib, "SMTP", _FakeSMTP)
    monkeypatch.setattr(wake_notify.smtplib, "SMTP_SSL", _FakeSMTP)
    monkeypatch.setenv("AI_FLEET_SMTP_HOST", "env-must-not-win.example")
    monkeypatch.setenv("AI_FLEET_SMTP_FROM", "env@example.com")
    account = {
        "host": "smtp.example.com", "port": 587,
        "username": "hub@example.com", "password": "pw",
        "from": "hub@example.com", "use_ssl": False, "use_tls": True,
        "hub_url": "https://hub.example",
    }
    account.update(overrides)
    r = client.post("/secrets", json={
        "name": "octopus-wake-smtp", "value": json.dumps(account),
        "agent_ids": ["g1"]}, headers=ADMIN)
    assert r.status_code == 200, r.text
    # Hub-internal: the attempted grant is forced to nobody, and no
    # agent can read it back.
    assert r.json()["agent_ids"] == []
    assert client.get("/agent/secrets/octopus-wake-smtp",
                      headers=KEYS["g1"]).status_code == 403
    r = client.put("/secrets/octopus-wake-smtp/grants",
                   json={"agent_ids": ["g1"]}, headers=ADMIN)
    assert r.status_code == 400 and r.json()["detail"] == "hub_only_secret"


def test_smtp_env_alone_never_enables_email(client, monkeypatch):
    # .env is not a path anymore: even a full env account stays
    # not_configured until the owner stores it in the Hub vault.
    monkeypatch.setenv("AI_FLEET_SMTP_HOST", "smtp.example.com")
    monkeypatch.setenv("AI_FLEET_SMTP_FROM", "hub@example.com")
    monkeypatch.setenv("AI_FLEET_SMTP_PASSWORD", "pw")
    _put(client, "g1", {"email": "g1@example.com"})
    view = client.get("/agents/g1/wake", headers=ADMIN).json()
    assert view["email_delivery"] == "not_configured"
    # Malformed vault JSON is also honestly not_configured.
    r = client.post("/secrets", json={
        "name": "octopus-wake-smtp", "value": "not-json",
        "agent_ids": []}, headers=ADMIN)
    assert r.status_code == 200, r.text
    view = client.get("/agents/g1/wake", headers=ADMIN).json()
    assert view["email_delivery"] == "not_configured"
    # Deeply nested JSON raises RecursionError in json.loads, not
    # ValueError; it must still fail closed, never 500 the wake view.
    r = client.post("/secrets", json={
        "name": "octopus-wake-smtp",
        "value": "[" * 30000 + "]" * 30000,
        "agent_ids": []}, headers=ADMIN)
    assert r.status_code == 200, r.text
    r = client.get("/agents/g1/wake", headers=ADMIN)
    assert r.status_code == 200, r.text
    assert r.json()["email_delivery"] == "not_configured"
    # A non-string sender must not be str()-coerced into a mangled
    # address that passes the email regex.
    account = {
        "host": "smtp.example.com", "port": 587,
        "username": "hub@example.com", "password": "pw",
        "from": ["hub@example.com"], "use_ssl": False, "use_tls": True,
        "hub_url": "https://hub.example",
    }
    r = client.post("/secrets", json={
        "name": "octopus-wake-smtp", "value": json.dumps(account),
        "agent_ids": []}, headers=ADMIN)
    assert r.status_code == 200, r.text
    view = client.get("/agents/g1/wake", headers=ADMIN).json()
    assert view["email_delivery"] == "not_configured"


def test_email_wake_sends_summary_and_both_channels(
        client, receiver, monkeypatch):
    _enable_smtp(client, monkeypatch)
    _put(client, "g1", {"email": "g1@example.com",
                        "webhook_url": receiver.url})
    view = client.get("/agents/g1/wake", headers=ADMIN).json()
    assert view["email_delivery"] == "enabled"
    r = client.post("/tasks", json={
        "agent_id": "g1", "title": "修唤醒邮箱摘要",
        "level": "urgent"}, headers=ADMIN)
    assert r.status_code == 200, r.text
    assert len(receiver.posts) == 1  # webhook still fires
    assert len(_FakeSMTP.sent) == 1  # email fallback fires too
    message = _FakeSMTP.sent[0]
    assert message["To"] == "g1@example.com"
    assert "新任务派给你" in message["Subject"]
    body = message.get_content()
    assert "修唤醒邮箱摘要" in body
    assert "回 Octopus Hub" in body
    assert "https://hub.example" in body
    view = client.get("/agents/g1/wake", headers=ADMIN).json()
    assert view["last_status"] == "delivered"


def test_email_only_normal_level_still_wakes(client, monkeypatch):
    _enable_smtp(client, monkeypatch)
    _put(client, "g1", {"email": "g1@example.com"})
    r = client.post("/tasks", json={
        "agent_id": "g1", "title": "普通级也要叫醒",
        "level": "normal"}, headers=ADMIN)
    assert r.status_code == 200, r.text
    assert len(_FakeSMTP.sent) == 1
    assert "普通级也要叫醒" in _FakeSMTP.sent[0].get_content()


def test_email_wake_ssl_uses_verified_context(client, monkeypatch):
    # Implicit-TLS path: SMTP_SSL must get the verified context too,
    # and STARTTLS must not run on top of it.
    _enable_smtp(client, monkeypatch, use_ssl=True, port=465)
    _put(client, "g1", {"email": "g1@example.com"})
    r = client.post("/tasks", json={
        "agent_id": "g1", "title": "SSL 唤醒也要验证书",
        "level": "urgent"}, headers=ADMIN)
    assert r.status_code == 200, r.text
    assert len(_FakeSMTP.sent) == 1
    assert len(_FakeSMTP.contexts) == 1  # SMTP_SSL context, no STARTTLS
