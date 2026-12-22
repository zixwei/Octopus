"""Stage 1 item 7: MCP tool access — resource + prompt, trust_env fix.

Self-contained: no live network, no real Hub process. Tool-behavior tests
talk to the in-process app via httpx.ASGITransport; protocol tests spawn
mcp_server.py over stdio and never touch the Hub (FLEET_HUB_URL points at
a port with nothing listening).
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any

import httpx
import pytest
from conftest import admit_agent

import app.config as config
import app.storage as db
import mcp_server
from app.identity.keyhash import hash_key, hash_key_map
from app.main import app
from fastapi.testclient import TestClient
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parents[1]

TENANT_KEY = "key-a"
ORCH_KEY = "agent-key-orch"
WORKER_KEY = "agent-key-worker-a"


@pytest.fixture(autouse=True)
def _fresh_db(tmp_path, monkeypatch):
    """Per-test fresh DB + key allowlists (conftest defaults overridden here)."""
    config.DATABASE_PATH = str(tmp_path / "test.db")
    db.init_db()
    monkeypatch.setenv(
        "AI_FLEET_TENANT_API_KEYS",
        json.dumps(hash_key_map({"key-a": "tenant-a"})),
    )
    monkeypatch.setenv(
        "AI_FLEET_AGENT_API_KEYS",
        json.dumps(
            hash_key_map(
                {
                    "agent-key-orch": {
                        "agent_id": "orchestrator-a",
                        "tenant_id": "tenant-a",
                    },
                    "agent-key-worker-a": {
                        "agent_id": "worker-a",
                        "tenant_id": "tenant-a",
                    },
                }
            )
        ),
    )
    monkeypatch.setenv(
        "AI_FLEET_TASK_DELEGATION",
        json.dumps({"tenant-a": {"orchestrator-a": ["worker-a"]}}),
    )


@pytest.fixture()
def client():
    return TestClient(app)


def _tenant_headers() -> dict[str, str]:
    return {"X-API-Key": TENANT_KEY}


def _register_and_approve(client: TestClient, name: str) -> str:
    r = client.post(
        "/agents",
        headers=_tenant_headers(),
        json={
            "agent_id": name,
            "name": name,
            "endpoint": f"https://example.invalid/{name}",
        },
    )
    assert r.status_code == 200, r.text
    admit_agent(client, TENANT_KEY, name, account_ref=f"test-subscription-{name}")
    return name


@pytest.fixture()
def agents(client):
    """Registered + approved orchestrator and worker; returns their ids."""
    return {
        "orchestrator-a": _register_and_approve(client, "orchestrator-a"),
        "worker-a": _register_and_approve(client, "worker-a"),
    }


@pytest.fixture()
def mcp_as_orch(monkeypatch, agents):
    """mcp_server authenticated as orchestrator, talking to the in-process app."""
    monkeypatch.setattr(mcp_server, "AGENT_KEY", ORCH_KEY)
    monkeypatch.setattr(mcp_server, "AGENT_ID", "orchestrator-a")
    monkeypatch.setattr(
        mcp_server,
        "_client",
        # httpx.ASGITransport is async-only in httpx 0.28.1, but the tools
        # use sync `with _client() as c:`; TestClient is a sync client
        # over the same in-process app and matches the call shape.
        lambda: TestClient(app),
    )
    return agents


def _unwrap(fn):
    """FastMCP decorators may wrap the function; use the unwrapped handle."""
    return getattr(fn, "fn", fn)


def _find(obj: Any, *keys: str) -> Any:
    """Find the first value under any of `keys`, searching nested dicts/lists."""
    if isinstance(obj, dict):
        for key in keys:
            if key in obj:
                return obj[key]
        for value in obj.values():
            found = _find(value, *keys)
            if found is not None:
                return found
    elif isinstance(obj, list):
        for item in obj:
            found = _find(item, *keys)
            if found is not None:
                return found
    return None


def _create_task(agents) -> str:
    result = json.loads(
        _unwrap(mcp_server.create_task)(agents["worker-a"], "Do the thing")
    )
    assert result["ok"] is True and result["status"] == 200, result
    task_id = _find(result["data"], "task_id", "id")
    assert task_id, result
    return task_id


def test_create_task_ok(mcp_as_orch):
    task_id = _create_task(mcp_as_orch)
    assert isinstance(task_id, str) and task_id


def test_get_task_ok(mcp_as_orch):
    task_id = _create_task(mcp_as_orch)
    result = json.loads(_unwrap(mcp_server.get_task)(task_id))
    assert result["ok"] is True and result["status"] == 200, result
    assert _find(result["data"], "task_id", "id") == task_id


def test_post_message_and_list_messages(mcp_as_orch):
    task_id = _create_task(mcp_as_orch)
    posted = json.loads(
        _unwrap(mcp_server.post_message)(
            task_id, "note", '{"text": "hi"}'
        )
    )
    assert posted["ok"] is True and posted["status"] == 200, posted
    assert _find(posted["data"], "stored") is True
    listed = json.loads(_unwrap(mcp_server.list_messages)(task_id))
    assert listed["ok"] is True and listed["status"] == 200, listed
    assert "hi" in json.dumps(listed["data"])


def test_receipt_as_recipient(mcp_as_orch, monkeypatch):
    task_id = _create_task(mcp_as_orch)
    posted = json.loads(
        _unwrap(mcp_server.post_message)(
            task_id,
            "note",
            '{"text": "hi"}',
            recipient_agent_id="worker-a",
        )
    )
    message_id = _find(posted["data"], "message_id", "id")
    assert message_id, posted
    # The message is addressed to the worker, so only the worker can receipt it.
    monkeypatch.setattr(mcp_server, "AGENT_KEY", WORKER_KEY)
    monkeypatch.setattr(mcp_server, "AGENT_ID", "worker-a")
    result = json.loads(_unwrap(mcp_server.receipt)(task_id, message_id))
    assert result["ok"] is True and result["status"] == 200, result
    assert _find(result["data"], "stored") is True


def test_set_status_working_forbidden_for_creator(mcp_as_orch):
    task_id = _create_task(mcp_as_orch)
    result = json.loads(_unwrap(mcp_server.set_status)(task_id, "working"))
    assert result["ok"] is False and result["status"] == 403, result


def test_set_status_cancelled_by_creator(mcp_as_orch):
    task_id = _create_task(mcp_as_orch)
    # Cancel is CONFIRM tier for agent credentials: first call returns
    # a pending approval and moves nothing; grant, then retry.
    result = json.loads(_unwrap(mcp_server.set_status)(task_id, "cancelled"))
    assert result["ok"] is False and result["status"] == 403, result
    approval_id = result["error"]["detail"]["approval_id"]
    with TestClient(app) as client:
        r = client.post(f"/approvals/{approval_id}/approve",
                        headers=_tenant_headers(), json={})
        assert r.status_code == 200, r.text
    result = json.loads(_unwrap(mcp_server.set_status)(
        task_id, "cancelled", approval_id=approval_id))
    assert result["ok"] is True and result["status"] == 200, result


def test_get_task_unknown_404(mcp_as_orch):
    result = json.loads(_unwrap(mcp_server.get_task)("no-such-task"))
    assert result["ok"] is False and result["status"] == 404, result


def test_post_message_invalid_payload_json(mcp_as_orch):
    task_id = _create_task(mcp_as_orch)
    result = json.loads(
        _unwrap(mcp_server.post_message)(task_id, "note", "{not json")
    )
    assert result["ok"] is False, result
    assert "invalid payload_json" in result["error"]


def test_client_trust_env_false():
    # The real _client(), not the ASGI-monkeypatched one used above.
    with mcp_server._client() as client:
        trust_env = getattr(client, "trust_env", getattr(client, "_trust_env", None))
    assert trust_env is False


async def _stdio_probe() -> dict[str, Any]:
    env = dict(os.environ)
    env.update(
        {
            "FLEET_HUB_URL": "http://127.0.0.1:9",
            "FLEET_AGENT_API_KEY": ORCH_KEY,
            "FLEET_AGENT_ID": "orchestrator-a",
        }
    )
    params = StdioServerParameters(
        command=sys.executable,
        args=[str(ROOT / "mcp_server.py")],
        env=env,
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            init = await session.initialize()
            tools = await session.list_tools()
            resources = await session.list_resources()
            templates = await session.list_resource_templates()
            prompts = await session.list_prompts()
            brief = await session.get_prompt(
                "task-brief", {"task_id": "t-1"}
            )
    uris = [str(r.uri) for r in resources.resources]
    uris += [str(t.uriTemplate) for t in templates.resourceTemplates]
    prompt_text = ""
    for message in brief.messages:
        text = getattr(message.content, "text", None)
        if text:
            prompt_text += text
    return {
        "protocol_version": str(init.protocolVersion),
        "tool_names": sorted(t.name for t in tools.tools),
        "resource_uris": uris,
        "prompt_names": sorted(p.name for p in prompts.prompts),
        "prompt_text": prompt_text,
    }


def test_stdio_initialize_protocol_version():
    probe = asyncio.run(_stdio_probe())
    assert probe["protocol_version"]  # non-empty string


def test_stdio_list_tools_exactly_seventeen():
    # #k0v13z: get_events is the seventh tool (fire-and-forget catch-up).
    # #wh7dgs: get_skill/search_skills are the eighth and ninth tools.
    # cloud-mcp: heartbeat, list_group_chats, group_send, group_read bring
    # the total to thirteen; list_installed_skills (owner one-click
    # install) makes fourteen so Antigravity/Gemini CLI can collaborate in
    # group chats and stay online over MCP without separate shell scripts.
    # embedded facade: list_agents/list_deliveries/list_approvals (read-only)
    # bring the total to seventeen.
    probe = asyncio.run(_stdio_probe())
    assert probe["tool_names"] == [
        "create_task",
        "get_events",
        "get_skill",
        "get_task",
        "group_read",
        "group_send",
        "heartbeat",
        "list_agents",
        "list_approvals",
        "list_deliveries",
        "list_group_chats",
        "list_installed_skills",
        "list_messages",
        "post_message",
        "receipt",
        "search_skills",
        "set_status",
    ]


def test_stdio_list_resources_task_template():
    probe = asyncio.run(_stdio_probe())
    assert any(uri.startswith("task://") for uri in probe["resource_uris"]), probe


def test_stdio_list_prompts_task_brief():
    probe = asyncio.run(_stdio_probe())
    assert "task-brief" in probe["prompt_names"], probe


def test_stdio_get_prompt_task_brief_mentions_task():
    probe = asyncio.run(_stdio_probe())
    assert "t-1" in probe["prompt_text"], probe
