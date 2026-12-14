"""P1 Remote MCP: POST /mcp Streamable HTTP, agent-key auth, tool parity."""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from conftest import admit_agent

import pytest
from fastapi.testclient import TestClient

from app import config, storage
from app.identity.keyhash import hash_key_map

TENANT_KEYS = {"tkey-a": "tenant-a"}
AGENT_KEYS = {
    "muse-key": {"agent_id": "muse", "tenant_id": "tenant-a"},
    "anti-key": {"agent_id": "antigravity", "tenant_id": "tenant-a"},
}
ADMIN = {"X-API-Key": "tkey-a"}
BEARER = {"Authorization": "Bearer anti-key"}
MCP_HEADERS = {**BEARER, "Accept": "application/json, text/event-stream"}


@pytest.fixture()
def hub(tmp_path, monkeypatch):
    db_path = tmp_path / "remote_mcp.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS", json.dumps(hash_key_map(TENANT_KEYS)))
    monkeypatch.setenv("AI_FLEET_AGENT_API_KEYS", json.dumps(hash_key_map(AGENT_KEYS)))
    monkeypatch.setenv("AI_FLEET_TASK_DELEGATION",
                       json.dumps({"tenant-a": {"antigravity": ["muse"]}}))
    monkeypatch.setattr(config, "DATABASE_PATH", str(db_path))
    storage.init_db()
    from app.main import app

    with TestClient(app) as client:
        for aid in ("muse", "antigravity"):
            r = client.post("/agents", headers=ADMIN,
                            json={"agent_id": aid, "name": aid, "endpoint": f"http://{aid}"})
            assert r.status_code == 200, r.text
            admit_agent(client, "tkey-a", aid, account_ref=f"rmcp-{aid}")
        yield client


def rpc(client, method, params=None, headers=MCP_HEADERS, req_id=1):
    body = {"jsonrpc": "2.0", "method": method, "params": params or {}}
    if req_id is not None:
        body["id"] = req_id
    return client.post("/mcp", headers=headers, json=body)


def tool_result(resp):
    assert resp.status_code == 200, resp.text
    result = resp.json()["result"]
    return result, json.loads(result["content"][0]["text"])


def test_initialize_and_tools_list(hub):
    r = rpc(hub, "initialize", {"protocolVersion": "2025-03-26", "capabilities": {},
                                "clientInfo": {"name": "test", "version": "1"}})
    assert r.status_code == 200, r.text
    result = r.json()["result"]
    assert result["protocolVersion"] == "2025-03-26"
    assert result["serverInfo"]["name"] == "octopus-hub"

    r = rpc(hub, "notifications/initialized", req_id=None)
    assert r.status_code == 202

    r = rpc(hub, "tools/list")
    names = {t["name"] for t in r.json()["result"]["tools"]}
    assert names == {
        "create_task", "post_message", "get_task", "list_messages", "receipt",
        "set_status", "get_events", "search_skills", "get_skill", "heartbeat",
        "list_group_chats", "group_send", "group_read",
    }


def test_auth_agent_key_only(hub):
    # No key -> 401
    assert rpc(hub, "tools/list", headers={}).status_code == 401
    # Tenant/admin key refused (same rule as local stdio facade)
    assert rpc(hub, "tools/list", headers={"X-API-Key": "tkey-a"}).status_code == 401
    # Bad key -> 401
    assert rpc(hub, "tools/list", headers={"Authorization": "Bearer nope"}).status_code == 401
    # X-API-Key agent key also works
    assert rpc(hub, "ping", headers={"X-API-Key": "anti-key"}).status_code == 200


def test_stateless_get_delete_405(hub):
    assert hub.get("/mcp", headers=BEARER).status_code == 405
    assert hub.delete("/mcp", headers=BEARER).status_code == 405


def test_tool_calls_end_to_end(hub):
    # heartbeat defaults to authenticated agent
    result, outcome = tool_result(rpc(hub, "tools/call",
                                      {"name": "heartbeat", "arguments": {}}))
    assert outcome["ok"] is True and outcome["data"]["agent_id"] == "antigravity"

    # create_task as antigravity -> muse
    result, outcome = tool_result(rpc(hub, "tools/call", {
        "name": "create_task",
        "arguments": {"agent_id": "muse", "title": "remote mcp task",
                      "client_idempotency_key": "rmcp-1"},
    }))
    assert outcome["ok"] is True, outcome
    task_id = outcome["data"]["task_id"]

    # get_task + resource read
    _, outcome = tool_result(rpc(hub, "tools/call",
                                 {"name": "get_task", "arguments": {"task_id": task_id}}))
    assert outcome["ok"] is True
    r = rpc(hub, "resources/read", {"uri": f"task://{task_id}"})
    assert r.status_code == 200 and task_id in r.json()["result"]["contents"][0]["text"]

    # group chat round-trip
    r = hub.post("/group-chats", headers=ADMIN,
                 json={"name": "rmcp", "agent_ids": ["muse", "antigravity"],
                       "client_idempotency_key": "rmcp-gc"})
    chat_id = r.json()["chat_id"]
    _, outcome = tool_result(rpc(hub, "tools/call", {"name": "list_group_chats", "arguments": {}}))
    assert any(c["chat_id"] == chat_id for c in outcome["data"])
    _, outcome = tool_result(rpc(hub, "tools/call", {
        "name": "group_send",
        "arguments": {"chat_id": chat_id, "text": "via remote mcp", "mentions": ["muse"]},
    }))
    assert outcome["ok"] is True, outcome
    _, outcome = tool_result(rpc(hub, "tools/call", {
        "name": "group_read", "arguments": {"chat_id": chat_id, "limit": 20},
    }))
    assert "via remote mcp" in json.dumps(outcome, ensure_ascii=False)


def test_unknown_tool_and_method(hub):
    r = rpc(hub, "tools/call", {"name": "nope", "arguments": {}})
    assert r.json()["error"]["code"] == -32602
    r = rpc(hub, "no/such", {})
    assert r.json()["error"]["code"] == -32601
    r = rpc(hub, "tools/call", {"name": "get_task", "arguments": {}})
    assert r.json()["error"]["code"] == -32602
