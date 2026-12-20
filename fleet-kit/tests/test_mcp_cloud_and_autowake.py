"""Tests for cloud-Hub MCP proxy handling, MCP group/heartbeat tools,
and near_realtime event-driven auto-wake."""
import contextlib
import json
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from conftest import admit_agent

import httpx
import pytest
from fastapi.testclient import TestClient

from app import api_adapter, config, storage
from app.identity.keyhash import hash_key_map
from app.messaging.bus import bus
import mcp_server

TENANT_KEYS = {"tkey-a": "tenant-a"}
AGENT_KEYS = {
    "muse-key": {"agent_id": "muse", "tenant_id": "tenant-a"},
    "anti-key": {"agent_id": "antigravity", "tenant_id": "tenant-a"},
    "gem-key": {"agent_id": "gemini", "tenant_id": "tenant-a"},
}
ADMIN = {"X-API-Key": "tkey-a"}
MUSE = {"X-API-Key": "muse-key"}


def _unwrap(tool):
    return getattr(tool, "fn", tool)


@pytest.fixture()
def isolated_hub(tmp_path, monkeypatch):
    db_path = tmp_path / "cloud_autowake.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv(
        "AI_FLEET_TENANT_API_KEYS",
        json.dumps(hash_key_map(TENANT_KEYS)),
    )
    monkeypatch.setenv(
        "AI_FLEET_AGENT_API_KEYS",
        json.dumps(hash_key_map(AGENT_KEYS)),
    )
    monkeypatch.setattr(config, "DATABASE_PATH", str(db_path))
    monkeypatch.delenv("OCTOPUS_AGENT_KEY_GEMINI", raising=False)
    monkeypatch.delenv("AI_FLEET_ADAPTER_AUTO_WAKE", raising=False)
    storage.init_db()

    from app.main import app

    with TestClient(app) as client:
        for aid, name in (
            ("console", "Owner"),
            ("muse", "Muse"),
            ("antigravity", "Antigravity"),
            ("gemini", "Gemini"),
        ):
            if aid == "console":
                # Reserved system sender: seeded directly, never
                # minted via POST /agents (F1r).
                from app.messaging import now_iso

                storage.insert_agent(aid, "tenant-a", name,
                                     f"http://{aid}", [], "Pending",
                                     now_iso())
            else:
                r = client.post(
                    "/agents",
                    headers=ADMIN,
                    json={"agent_id": aid, "name": name, "endpoint": f"http://{aid}"},
                )
                assert r.status_code == 200, r.text
            admit_agent(client, "tkey-a", aid, account_ref=f"cw-{aid}")
        yield client, app


def test_mcp_client_trust_env_local_vs_remote(monkeypatch):
    monkeypatch.setattr(mcp_server, "HUB_URL", "http://127.0.0.1:8000")
    with mcp_server._client() as c:
        assert getattr(c, "trust_env", getattr(c, "_trust_env", None)) is False

    monkeypatch.setattr(mcp_server, "HUB_URL", "http://localhost:8000")
    with mcp_server._client() as c:
        assert getattr(c, "trust_env", getattr(c, "_trust_env", None)) is False

    monkeypatch.setattr(mcp_server, "HUB_URL", "http://136.67.19.206:8000")
    with mcp_server._client() as c:
        assert getattr(c, "trust_env", getattr(c, "_trust_env", None)) is True

    monkeypatch.setattr(mcp_server, "HUB_URL", "https://hub.example.com")
    with mcp_server._client() as c:
        assert getattr(c, "trust_env", getattr(c, "_trust_env", None)) is True


def test_mcp_heartbeat_and_group_chat_tools(isolated_hub, monkeypatch):
    client, app = isolated_hub
    r = client.post(
        "/group-chats",
        headers=ADMIN,
        json={
            "name": "github-sync",
            "agent_ids": ["muse", "antigravity"],
            "client_idempotency_key": "gc-sync-1",
        },
    )
    assert r.status_code == 200, r.text
    chat_id = r.json()["chat_id"]

    monkeypatch.setattr(mcp_server, "AGENT_KEY", "anti-key")
    monkeypatch.setattr(mcp_server, "AGENT_ID", "antigravity")
    monkeypatch.setattr(
        mcp_server,
        "_client",
        lambda: contextlib.nullcontext(client),
    )

    hb = json.loads(_unwrap(mcp_server.heartbeat)())
    assert hb["ok"] is True, hb
    assert hb["data"]["agent_id"] == "antigravity"
    assert "pending_deliveries" in hb["data"]

    chats = json.loads(_unwrap(mcp_server.list_group_chats)())
    assert chats["ok"] is True, chats
    assert any(c["chat_id"] == chat_id for c in chats["data"])

    sent = json.loads(
        _unwrap(mcp_server.group_send)(
            chat_id, "本地仓库测试已通过，准备提 PR", mentions=["muse"]
        )
    )
    assert sent["ok"] is True, sent
    assert sent["data"]["stored"] is True

    tl = json.loads(_unwrap(mcp_server.group_read)(chat_id, limit=20))
    assert tl["ok"] is True, tl
    entries = tl["data"]["entries"]
    assert any("本地仓库测试已通过" in json.dumps(e, ensure_ascii=False) for e in entries)


def test_near_realtime_auto_wake_opt_in_and_replies(isolated_hub, monkeypatch):
    client, _app = isolated_hub
    monkeypatch.setenv("OCTOPUS_AGENT_KEY_GEMINI", "fake-gemini-key")

    calls = []

    def fake_transport(base_url, model, secret, system_prompt, prompt, max_tokens=4096):
        calls.append({"base_url": base_url, "model": model, "prompt": prompt})
        return {
            "choices": [
                {"message": {"content": f"[Gemini auto-reply] 收到: {prompt}"}}
            ],
            "usage": {"prompt_tokens": 10, "completion_tokens": 12},
        }

    monkeypatch.setattr(api_adapter, "transport", fake_transport)

    # Configure gemini as near_realtime
    r = client.put(
        "/agents/gemini/adapter",
        headers=ADMIN,
        json={
            "response_tier": "near_realtime",
            "provider": "google",
            "model": "gemini-2.5-flash",
            "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
            "key_source": "env",
            "env_var": "OCTOPUS_AGENT_KEY_GEMINI",
            "instructions": "你是 Gemini 协作助手",
        },
    )
    assert r.status_code == 200, r.text
    assert r.json()["configured"] is True

    # 0. Off by default (no unexpected API spend)
    t0 = client.post(
        "/tasks",
        headers=ADMIN,
        json={"agent_id": "gemini", "title": "默认不自动唤醒", "body": "静默任务"},
    )
    assert t0.status_code == 200, t0.text
    time.sleep(0.15)
    assert len(calls) == 0

    # Enable opt-in auto-wake
    monkeypatch.setenv("AI_FLEET_ADAPTER_AUTO_WAKE", "1")

    # 1. Task assignment triggers auto-wake and posts reply back on task
    t_resp = client.post(
        "/tasks",
        headers=ADMIN,
        json={
            "agent_id": "gemini",
            "title": "检查 PR 177",
            "body": "请帮我看下 PR #177 改动点",
        },
    )
    assert t_resp.status_code == 200, t_resp.text
    task_id = t_resp.json()["task_id"]

    deadline = time.time() + 5.0
    msgs = []
    while time.time() < deadline:
        msgs = bus.list_for_task(task_id)
        if any(m["sender_agent_id"] == "gemini" and m["event_type"] == "reply" for m in msgs):
            break
        time.sleep(0.05)

    gemini_replies = [
        m for m in msgs
        if m["sender_agent_id"] == "gemini" and m["event_type"] == "reply"
    ]
    assert len(gemini_replies) == 1, msgs
    assert "PR #177" in gemini_replies[0]["payload"]["text"]

    # 2. Group chat @gemini triggers auto-wake and lands reply in timeline
    gc = client.post(
        "/group-chats",
        headers=ADMIN,
        json={
            "name": "fleet-room",
            "agent_ids": ["muse", "gemini"],
            "client_idempotency_key": "gc-room-1",
        },
    )
    assert gc.status_code == 200, gc.text
    chat_id = gc.json()["chat_id"]

    gm = client.post(
        f"/group-chats/{chat_id}/messages",
        headers=MUSE,
        json={
            "text": "@gemini 云端 Hub 已部署到俄勒冈，请确认接入状态",
            "mentions": ["gemini"],
            "client_idempotency_key": "gm-wake-1",
        },
    )
    assert gm.status_code == 200, gm.text
    deliveries = gm.json().get("deliveries") or []
    gem_delivery = next(d for d in deliveries if d["agent_id"] == "gemini")
    gem_task_id = gem_delivery["task_id"]

    deadline = time.time() + 5.0
    while time.time() < deadline:
        gmsgs = bus.list_for_task(gem_task_id)
        if any(m["sender_agent_id"] == "gemini" and m["event_type"] == "reply" for m in gmsgs):
            break
        time.sleep(0.05)

    tl = client.get(f"/group-chats/{chat_id}/timeline", headers=ADMIN)
    assert tl.status_code == 200, tl.text
    tl_text = json.dumps(tl.json()["entries"], ensure_ascii=False)
    assert "[Gemini auto-reply]" in tl_text
    assert len(calls) == 2
