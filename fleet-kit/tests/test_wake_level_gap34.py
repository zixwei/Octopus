"""Gap 3/4: omitted wake level resolves by sender; task messages
auto-invoke near_realtime API members.

- TaskIn/MessageIn level defaults to None: console/owner -> urgent,
  agent -> normal; an explicit level always wins.
- Group chat: sender None/console with no @mention -> urgent; a plain
  agent group message stays normal; explicit level wins.
- mcp_server group_send level defaults to None (Hub resolves it, so an
  @mention is no longer forced back to normal by the facade).
- POST /tasks/{id}/messages calls maybe_auto_invoke(reason="message")
  and api_adapter allows that reason.
- F1/F2 (wuse review): POST /fleet/tasks and relay resolve an
  omitted level by sender too; remote MCP send_task likewise.
"""
import ast
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from conftest import admit_agent  # noqa: E402

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import api_adapter, config, storage, wake_notify  # noqa: E402
from app.identity.keyhash import hash_key_map  # noqa: E402
from app.main import (  # noqa: E402
    FleetTaskIn, MessageIn, RelayTaskIn, TaskIn, _resolve_wake_level)

TENANT_KEYS = {"key-a": "tenant-a"}
AGENT_KEYS = {
    "key-coder": {"agent_id": "coder", "tenant_id": "tenant-a"},
    "key-reviewer": {"agent_id": "reviewer", "tenant_id": "tenant-a"},
}
ADMIN = {"X-API-Key": "key-a"}
CODER = {"X-API-Key": "key-coder"}
REVIEWER = {"X-API-Key": "key-reviewer"}


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "gap34.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS",
                       json.dumps(hash_key_map(TENANT_KEYS)))
    monkeypatch.setenv("AI_FLEET_AGENT_API_KEYS",
                       json.dumps(hash_key_map(AGENT_KEYS)))
    monkeypatch.setenv("AI_FLEET_TENANT_SEND_AS", json.dumps(
        {"tenant-a": ["console", "coder", "reviewer"]}))
    config.DATABASE_PATH = str(db_path)
    storage.init_db()
    wake_notify.reset_for_tests()
    monkeypatch.setattr(config, "WAKE_MIN_INTERVAL_SECONDS", 0)
    yield db_path
    wake_notify.reset_for_tests()


@pytest.fixture
def client():
    from app.main import app
    c = TestClient(app)
    for agent_id in ("console", "coder", "reviewer"):
        if agent_id == "console":
            # Reserved system sender: seeded directly (F1r).
            from app.messaging import now_iso

            storage.insert_agent(agent_id, "tenant-a", agent_id,
                                 f"http://{agent_id}", [],
                                 "Pending", now_iso())
        else:
            r = c.post("/agents", json={"agent_id": agent_id, "name": agent_id,
                                        "endpoint": f"http://{agent_id}"},
                       headers=ADMIN)
            assert r.status_code == 200, r.text
        admit_agent(c, "key-a", agent_id, account_ref=f"gap34-{agent_id}")
    return c


def _watch_levels(client, headers=CODER):
    data = client.get("/deliveries/watch?wait=0", headers=headers).json()
    return [(e["task_id"], e["level"]) for e in data["events"]]


def test_level_defaults_none_and_resolution_matrix():
    assert TaskIn(agent_id="coder", title="t").level is None
    assert MessageIn(sender_agent_id="console",
                     event_type="message").level is None
    assert _resolve_wake_level(None, None) == "urgent"
    assert _resolve_wake_level(None, "console") == "urgent"
    assert _resolve_wake_level(None, "coder") == "normal"
    # Explicit level always wins, whoever sends.
    assert _resolve_wake_level("normal", "console") == "normal"
    assert _resolve_wake_level("urgent", "coder") == "urgent"
    assert _resolve_wake_level("notice", None) == "notice"


def test_owner_task_omitted_level_urgent_agent_task_normal(client):
    r = client.post("/tasks", json={"agent_id": "coder", "title": "owner"},
                    headers=ADMIN)
    assert r.status_code == 200, r.text
    owner_task = r.json()["task_id"]
    r = client.post("/tasks", json={"agent_id": "coder", "title": "agent"},
                    headers=REVIEWER)
    assert r.status_code == 200, r.text
    agent_task = r.json()["task_id"]
    r = client.post("/tasks", json={"agent_id": "coder", "title": "explicit",
                                    "level": "normal"}, headers=ADMIN)
    assert r.status_code == 200, r.text
    explicit_task = r.json()["task_id"]
    assert dict(_watch_levels(client)) == {
        owner_task: "urgent", agent_task: "normal",
        explicit_task: "normal"}


def test_group_owner_no_mention_urgent_agent_plain_normal(client):
    r = client.post("/group-chats", json={
        "name": "gap34", "agent_ids": ["coder", "reviewer"],
        "client_idempotency_key": "gap34-chat"}, headers=ADMIN)
    assert r.status_code == 200, r.text
    chat_id = r.json()["chat_id"]

    r = client.post(f"/group-chats/{chat_id}/messages", json={
        "text": "owner plain", "client_idempotency_key": "gap34-g1"},
        headers=ADMIN)
    assert r.status_code == 200, r.text
    assert {d["agent_id"]: d["level"] for d in r.json()["deliveries"]} == {
        "coder": "urgent", "reviewer": "urgent"}

    r = client.post(f"/group-chats/{chat_id}/messages", json={
        "text": "agent plain", "client_idempotency_key": "gap34-g2"},
        headers=REVIEWER)
    assert r.status_code == 200, r.text
    assert {d["agent_id"]: d["level"] for d in r.json()["deliveries"]} == {
        "coder": "normal"}

    # Explicit level still wins over the owner default.
    r = client.post(f"/group-chats/{chat_id}/messages", json={
        "text": "owner explicit", "client_idempotency_key": "gap34-g3",
        "level": "normal"}, headers=ADMIN)
    assert r.status_code == 200, r.text
    assert {d["level"] for d in r.json()["deliveries"]} == {"normal"}


def test_send_message_auto_invokes_reason_message(client, monkeypatch):
    from app import main
    calls = []
    monkeypatch.setattr(
        main.adapter_service, "maybe_auto_invoke",
        lambda tenant_id, agent_id, **kw: calls.append(
            (tenant_id, agent_id, kw)) or True)
    r = client.post("/tasks", json={"agent_id": "coder", "title": "job",
                                    "level": "normal"}, headers=ADMIN)
    assert r.status_code == 200, r.text
    task_id = r.json()["task_id"]
    calls.clear()  # the task_assigned call is not what this test checks

    r = client.post(f"/tasks/{task_id}/messages", json={
        "sender_agent_id": "console", "event_type": "message",
        "payload": {"text": "ping coder"}}, headers=ADMIN)
    assert r.status_code == 200, r.text
    assert len(calls) == 1
    tenant_id, agent_id, kw = calls[0]
    assert (tenant_id, agent_id) == ("tenant-a", "coder")
    assert kw["reason"] == "message"
    assert kw["prompt"] == "ping coder"
    assert kw["task_id"] == task_id
    assert kw["sender_agent_id"] == "console"
    assert kw["level"] == "urgent"  # console, level omitted

    # An agent reply with omitted level stays normal.
    calls.clear()
    r = client.post(f"/tasks/{task_id}/messages", json={
        "sender_agent_id": "coder", "event_type": "reply",
        "payload": {"text": "on it"}}, headers=CODER)
    assert r.status_code == 200, r.text
    assert len(calls) == 1
    assert calls[0][1] == "console"
    assert calls[0][2]["reason"] == "message"
    assert calls[0][2]["level"] == "normal"


def test_api_adapter_allows_message_reason(monkeypatch):
    seen = []
    monkeypatch.setattr(api_adapter, "_auto_wake_enabled", lambda: True)
    monkeypatch.setattr(
        api_adapter.storage, "get_agent_adapter",
        lambda tenant_id, agent_id: seen.append((tenant_id, agent_id)))
    # Allowed: reaches the adapter-row check (no row -> False).
    assert api_adapter.maybe_auto_invoke(
        "tenant-a", "coder", reason="message", prompt="hi",
        task_id="t1", sender_agent_id="console", level="urgent") is False
    assert seen == [("tenant-a", "coder")]
    # A reason outside the allowlist still stops before the row check.
    seen.clear()
    assert api_adapter.maybe_auto_invoke(
        "tenant-a", "coder", reason="something_else", prompt="hi",
        task_id="t1", sender_agent_id="console", level="urgent") is False
    assert seen == []


def test_mcp_group_send_level_defaults_none():
    src = (Path(__file__).resolve().parents[1] / "mcp_server.py").read_text(
        encoding="utf-8")
    tree = ast.parse(src)
    fn = next(n for n in tree.body
              if isinstance(n, ast.FunctionDef) and n.name == "group_send")
    defaults = dict(zip(
        [a.arg for a in fn.args.args][-len(fn.args.defaults):],
        fn.args.defaults))
    assert isinstance(defaults["level"], ast.Constant)
    assert defaults["level"].value is None


def test_fleet_and_relay_level_defaults_none():
    assert FleetTaskIn(task_id="T-1", title="t").level is None
    assert RelayTaskIn(agent_id="coder").level is None


def test_fleet_task_omitted_level_resolves_by_sender(client):
    # F1: owner fleet dispatch, level omitted -> urgent.
    r = client.post("/fleet/tasks", json={
        "task_id": "T-G34-OWNER", "title": "owner card",
        "reviewer": "reviewer", "assignee": "coder"}, headers=ADMIN)
    assert r.status_code == 200, r.text
    # Agent fleet dispatch, level omitted -> normal.
    r = client.post("/fleet/tasks", json={
        "task_id": "T-G34-AGENT", "title": "agent card",
        "reviewer": "console", "assignee": "coder"}, headers=REVIEWER)
    assert r.status_code == 200, r.text
    # Explicit level still wins for the owner.
    r = client.post("/fleet/tasks", json={
        "task_id": "T-G34-EXPLICIT", "title": "explicit card",
        "reviewer": "reviewer", "assignee": "coder",
        "level": "normal"}, headers=ADMIN)
    assert r.status_code == 200, r.text
    levels = dict(_watch_levels(client))
    assert levels["T-G34-OWNER"] == "urgent"
    assert levels["T-G34-AGENT"] == "normal"
    assert levels["T-G34-EXPLICIT"] == "normal"


def _completed_task(client, title):
    r = client.post("/tasks", json={"agent_id": "coder", "title": title,
                                    "level": "normal"}, headers=ADMIN)
    assert r.status_code == 200, r.text
    task_id = r.json()["task_id"]
    for status in ("working", "completed"):
        r = client.post(f"/tasks/{task_id}/status",
                        json={"status": status}, headers=CODER)
        assert r.status_code == 200, r.text
    return task_id


def test_relay_omitted_level_resolves_by_sender(client):
    # F2: owner relay, level omitted -> urgent for the recipient.
    source = _completed_task(client, "relay owner source")
    r = client.post(f"/tasks/{source}/relay",
                    json={"agent_id": "reviewer"}, headers=ADMIN)
    assert r.status_code == 200, r.text
    owner_follow = r.json()["task"]["task_id"]
    assert dict(_watch_levels(client, REVIEWER))[owner_follow] == "urgent"

    # Agent relay, level omitted -> normal.
    source = _completed_task(client, "relay agent source")
    r = client.post(f"/tasks/{source}/relay",
                    json={"agent_id": "coder"}, headers=REVIEWER)
    assert r.status_code == 200, r.text
    agent_follow = r.json()["task"]["task_id"]
    assert dict(_watch_levels(client))[agent_follow] == "normal"

    # Explicit level still wins for the owner.
    source = _completed_task(client, "relay explicit source")
    r = client.post(f"/tasks/{source}/relay",
                    json={"agent_id": "reviewer", "level": "normal"},
                    headers=ADMIN)
    assert r.status_code == 200, r.text
    explicit_follow = r.json()["task"]["task_id"]
    assert dict(_watch_levels(client, REVIEWER))[explicit_follow] == "normal"


def test_remote_mcp_send_task_omitted_level_resolves_by_sender(client):
    def send(headers, title, **extra):
        r = client.post("/mcp", headers=headers, json={
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "send_task", "arguments": {
                "agent_id": "coder", "title": title, **extra}}})
        assert r.status_code == 200, r.text
        res = r.json()["result"]
        assert res["isError"] is False, res
        return json.loads(res["content"][0]["text"])["data"]["task_id"]

    # Tenant credential dispatches as console/owner -> effective
    # urgent, which is CONFIRM tier: grant first, then it lands urgent.
    r = client.post("/mcp", headers=ADMIN, json={
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": "send_task", "arguments": {
            "agent_id": "coder", "title": "mcp owner"}}})
    res = r.json()["result"]
    assert res["isError"] is True, res
    approval_id = json.loads(res["content"][0]["text"])["approval_id"]
    assert client.post(f"/approvals/{approval_id}/approve",
                       headers=ADMIN, json={}).status_code == 200
    owner_task = send(ADMIN, "mcp owner", approval_id=approval_id)
    # Agent credential -> normal; explicit level wins either way.
    agent_task = send(REVIEWER, "mcp agent")
    explicit_task = send(ADMIN, "mcp explicit", level="normal")
    levels = dict(_watch_levels(client))
    assert levels[owner_task] == "urgent"
    assert levels[agent_task] == "normal"
    assert levels[explicit_task] == "normal"
