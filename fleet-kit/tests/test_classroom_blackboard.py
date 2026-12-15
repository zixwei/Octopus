"""Tests for the Classroom & Blackboard model:
- Shared blackboard facts are injected into every agent's identity packet
  and onboarding brief (even for later-joining / device-switched agents).
- Mention-only wake discipline: @mentioned near_realtime agents wake and
  reply; unmentioned classmates stay silent (zero LLM calls) while staying
  informed.
- Remote MCP exposes post_blackboard, read_blackboard, classroom_brief.
"""
import json
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from conftest import admit_agent

import pytest
from fastapi.testclient import TestClient

from app import api_adapter, config, storage
from app.identity.keyhash import hash_key_map
from app.messaging.bus import bus

TENANT_KEYS = {"tkey-a": "tenant-a"}
AGENT_KEYS = {
    "muse-key": {"agent_id": "muse", "tenant_id": "tenant-a"},
    "gem-key": {"agent_id": "gemini", "tenant_id": "tenant-a"},
    "anti-key": {"agent_id": "antigravity", "tenant_id": "tenant-a"},
}
ADMIN = {"X-API-Key": "tkey-a"}
MUSE_BEARER = {"Authorization": "Bearer muse-key"}
ANTI_BEARER = {"Authorization": "Bearer anti-key"}


@pytest.fixture()
def classroom(tmp_path, monkeypatch):
    db_path = tmp_path / "classroom.db"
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
    monkeypatch.delenv("AI_FLEET_AUTO_WAKE_UNMENTIONED", raising=False)
    storage.init_db()

    from app.main import app

    with TestClient(app) as client:
        for aid, name in (
            ("console", "Owner"),
            ("muse", "Muse"),
            ("gemini", "Gemini"),
            ("antigravity", "Antigravity"),
        ):
            r = client.post(
                "/agents",
                headers=ADMIN,
                json={"agent_id": aid, "name": name, "endpoint": f"http://{aid}"},
            )
            assert r.status_code == 200, r.text
            admit_agent(client, "tkey-a", aid, account_ref=f"cls-{aid}")
        yield client


def _configure_near_realtime(client, agent_id, env_var):
    r = client.put(
        f"/agents/{agent_id}/adapter",
        headers=ADMIN,
        json={
            "response_tier": "near_realtime",
            "provider": "fake",
            "model": "fake-model",
            "base_url": "https://api.example.test/v1",
            "key_source": "env",
            "env_var": env_var,
            "instructions": f"你是 {agent_id}",
        },
    )
    assert r.status_code == 200, r.text


def test_blackboard_silent_inform_and_mention_only_wake(classroom, monkeypatch):
    monkeypatch.setenv("OCTOPUS_AGENT_KEY_GEM", "gem-secret")
    monkeypatch.setenv("OCTOPUS_AGENT_KEY_MUSE", "muse-secret")
    monkeypatch.setenv("AI_FLEET_ADAPTER_AUTO_WAKE", "1")

    _configure_near_realtime(classroom, "gemini", "OCTOPUS_AGENT_KEY_GEM")
    _configure_near_realtime(classroom, "muse", "OCTOPUS_AGENT_KEY_MUSE")

    calls = []

    def fake_transport(base_url, model, secret, system_prompt, prompt, max_tokens=4096):
        calls.append({"system_prompt": system_prompt, "prompt": prompt})
        return {
            "choices": [{"message": {"content": f"收到黑板点名: {prompt}"}}],
            "usage": {"prompt_tokens": 20, "completion_tokens": 10},
        }

    monkeypatch.setattr(api_adapter, "transport", fake_transport)

    # 1. Owner posts a pinned fact on the blackboard with NO @mentions.
    #    Neither gemini nor muse should be woken (0 LLM calls).
    bb1 = classroom.post(
        "/blackboard",
        headers=ADMIN,
        json={
            "title": "本周发布规范",
            "content": "所有 PR 合并前必须跑通 pytest，俄勒冈 Hub 地址是 https://octopus-hub.tail0ac420.ts.net",
            "kind": "rule",
            "pinned": True,
        },
    )
    assert bb1.status_code == 200, bb1.text
    assert bb1.json()["pinned"] is True
    assert bb1.json()["dispatched_tasks"] == []
    time.sleep(0.15)
    assert len(calls) == 0

    # 2. Group chat message WITHOUT @mention -> stays silent (0 wake, 0 cost)
    gc = classroom.post(
        "/group-chats",
        headers=ADMIN,
        json={
            "name": "classroom",
            "agent_ids": ["muse", "gemini"],
            "client_idempotency_key": "gc-cls-1",
        },
    ).json()
    chat_id = gc["chat_id"]
    gm_silent = classroom.post(
        f"/group-chats/{chat_id}/messages",
        headers=ADMIN,
        json={
            "text": "大家先了解一下发布规范，不用回复。",
            "mentions": [],
            "client_idempotency_key": "gm-silent-1",
        },
    )
    assert gm_silent.status_code == 200
    time.sleep(0.15)
    assert len(calls) == 0

    # 3. Owner writes a @gemini notice on the blackboard -> ONLY gemini wakes,
    #    and gemini's system_prompt automatically includes the pinned blackboard fact!
    bb2 = classroom.post(
        "/blackboard",
        headers=ADMIN,
        json={
            "title": "接口巡检",
            "content": "@gemini 请确认 /mcp 端点已经部署上线",
            "kind": "task_notice",
        },
    )
    assert bb2.status_code == 200, bb2.text
    dispatched = bb2.json()["dispatched_tasks"]
    assert len(dispatched) == 1
    assert dispatched[0]["agent_id"] == "gemini"
    gem_task_id = dispatched[0]["task_id"]

    deadline = time.time() + 5.0
    while time.time() < deadline:
        msgs = bus.list_for_task(gem_task_id)
        if any(m["sender_agent_id"] == "gemini" and m["event_type"] == "reply" for m in msgs):
            break
        time.sleep(0.05)

    assert len(calls) == 1
    assert "本周发布规范" in calls[0]["system_prompt"]
    assert "octopus-hub.tail0ac420.ts.net" in calls[0]["system_prompt"]
    assert "教室黑板" in calls[0]["system_prompt"]


def test_classroom_brief_and_remote_mcp_blackboard_tools(classroom):
    # Post a pinned rule + create a task + save a handoff from muse
    classroom.post(
        "/blackboard",
        headers=ADMIN,
        json={
            "title": "仓库主分支",
            "content": "zixwei/Octopus main 分支已到 v0.1.75",
            "kind": "fact",
            "pinned": True,
        },
    )
    t = classroom.post(
        "/tasks",
        headers=ADMIN,
        json={"agent_id": "muse", "title": "同步白皮书", "body": "补全演进历史"},
    ).json()
    classroom.post(
        f"/tasks/{t['task_id']}/handoff",
        headers=MUSE_BEARER,
        json={
            "repo": "zixwei/Octopus",
            "branch": "main",
            "commit_sha": "4450fb2",
            "summary": "已完成 PR 历史梳理",
            "next_steps": "由 Antigravity 接力补充本地验证",
        },
    )

    # Newcomer / device-switched Antigravity calls classroom_brief via Remote MCP
    r = classroom.post(
        "/mcp",
        headers=ANTI_BEARER,
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "classroom_brief", "arguments": {"limit": 10}},
        },
    )
    assert r.status_code == 200, r.text
    res = json.loads(r.json()["result"]["content"][0]["text"])
    assert res["ok"] is True
    brief = res["data"]
    assert any("v0.1.75" in p["content"] for p in brief["blackboard"])
    assert any(at["task_id"] == t["task_id"] for at in brief["active_tasks"])
    assert any(h["commit_sha"] == "4450fb2" for h in brief["latest_handoffs"])
    assert "教室黑板" in brief["formatted_context"]

    # Antigravity posts a progress note back onto the blackboard via MCP
    r2 = classroom.post(
        "/mcp",
        headers=ANTI_BEARER,
        json={
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": "post_blackboard",
                "arguments": {
                    "title": "交接进度",
                    "content": "Antigravity 已接手并完成本地验证",
                    "kind": "handoff_note",
                },
            },
        },
    )
    assert r2.status_code == 200
    assert json.loads(r2.json()["result"]["content"][0]["text"])["ok"] is True

    # Read blackboard via MCP
    r3 = classroom.post(
        "/mcp",
        headers=ANTI_BEARER,
        json={
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "read_blackboard", "arguments": {"limit": 10}},
        },
    )
    posts = json.loads(r3.json()["result"]["content"][0]["text"])["data"]["posts"]
    assert any("Antigravity 已接手" in p["content"] for p in posts)


def test_skillpedia_teacher_preflight_notice():
    from app import skillpedia as sp

    notice = sp._build_preflight_notice(
        {"slug": "paid-deploy", "risk": "high"},
        "Set your API_KEY and run bash deploy.sh. Billing applies per request ($0.05).",
    )
    assert notice["teacher"] == "Skillpedia"
    assert notice["risk"] == "high"
    assert notice["requires_credentials"] is True
    assert notice["may_incur_cost"] is True
    assert "credentials_or_api_key" in notice["permissions"]
    assert "paid_api_or_cost" in notice["permissions"]
    assert "shell_or_filesystem" in notice["permissions"]
    assert "API Key" in notice["consequences"]
    assert "费用" in notice["consequences"]
