"""Tests for the Classroom & Blackboard model and Skillpedia preflight notice:
- Shared blackboard facts are injected into every agent's identity packet
  and onboarding brief (even for later-joining / device-switched agents).
- Mention-only wake discipline: @mentioned near_realtime agents wake and
  reply; unmentioned classmates stay silent (zero LLM calls) while staying
  informed.
- Dispatch gate on agent-authored blackboard mentions (can_dispatch off,
  depth cap on A->B->A chains, rate limit).
- Non-Active (Suspended) agent mentions return 200 with skipped_mentions and
  never 500; client_idempotency_key deduplicates retries.
- Audit log entries for blackboard.post, blackboard.pin/unpin (no-op when
  unchanged), and task.create (via=blackboard).
- Pin permissions (owner or author only) and kind='rule' owner-only restriction.
- Active task filtering (lowercase terminal states excluded, newest first)
  and active_classmates in classroom_brief.
- Auth (401), cross-tenant isolation, task_id validation, length checks,
  mention regex skipping code/URLs/emails, and Remote MCP strict argument checks.
- Skillpedia preflight_notice respecting risk=high, tightened currency/word
  regexes, and destructive-action detection.
"""
import json
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from conftest import admit_agent

import pytest
from fastapi.testclient import TestClient

from app import api_adapter, config, orchestration, storage
from app.identity.keyhash import hash_key_map
from app.messaging.bus import bus

TENANT_KEYS = {"tkey-a": "tenant-a", "tkey-b": "tenant-b"}
AGENT_KEYS = {
    "muse-key": {"agent_id": "muse", "tenant_id": "tenant-a"},
    "gem-key": {"agent_id": "gemini", "tenant_id": "tenant-a"},
    "anti-key": {"agent_id": "antigravity", "tenant_id": "tenant-a"},
    "bob-key": {"agent_id": "bob", "tenant_id": "tenant-b"},
}
ADMIN = {"X-API-Key": "tkey-a"}
ADMIN_B = {"X-API-Key": "tkey-b"}
MUSE_BEARER = {"Authorization": "Bearer muse-key"}
GEM_BEARER = {"Authorization": "Bearer gem-key"}
ANTI_BEARER = {"Authorization": "Bearer anti-key"}
BOB_BEARER = {"Authorization": "Bearer bob-key"}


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
            admit_agent(client, "tkey-a", aid, account_ref=f"cls-{aid}")
        r_b = client.post(
            "/agents",
            headers=ADMIN_B,
            json={"agent_id": "bob", "name": "Bob", "endpoint": "http://bob"},
        )
        assert r_b.status_code == 200, r_b.text
        admit_agent(client, "tkey-b", "bob", account_ref="cls-bob")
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

    # 1. Owner posts a pinned rule on the blackboard with NO @mentions -> 0 LLM calls.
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
    #    and gemini's system_prompt automatically includes the pinned blackboard rule
    #    labeled with trust framing!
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
    assert "[主人/Owner]" in calls[0]["system_prompt"]
    assert "教室黑板" in calls[0]["system_prompt"]


def test_blackboard_dispatch_gate_can_dispatch_depth_and_rate(classroom, monkeypatch):
    # 1. can_dispatch=False blocks agent blackboard @mention dispatch
    assert classroom.patch("/agents/muse", headers=ADMIN, json={"can_dispatch": False}).status_code == 200
    r_denied = classroom.post(
        "/blackboard",
        headers=MUSE_BEARER,
        json={
            "title": "越权派活测试",
            "content": "@gemini @antigravity 帮我跑一遍回归",
            "kind": "task_notice",
        },
    )
    assert r_denied.status_code == 200, r_denied.text
    body = r_denied.json()
    assert body["dispatched_tasks"] == []
    assert len(body["skipped_mentions"]) == 2
    assert all(s["status"] == 403 for s in body["skipped_mentions"])
    assert all("can_dispatch" in s["reason"] for s in body["skipped_mentions"])

    # Re-enable can_dispatch for muse
    assert classroom.patch("/agents/muse", headers=ADMIN, json={"can_dispatch": True}).status_code == 200

    # 2. A->B->A blackboard chain hits dispatch_depth cap
    monkeypatch.setenv("AI_FLEET_DISPATCH_MAX_DEPTH", "2")
    r1 = classroom.post(
        "/blackboard",
        headers=MUSE_BEARER,
        json={"content": "@gemini 第一跳", "kind": "task_notice"},
    )
    assert r1.status_code == 200
    assert len(r1.json()["dispatched_tasks"]) == 1
    t1_id = r1.json()["dispatched_tasks"][0]["task_id"]
    assert storage.get_task(t1_id)["dispatch_depth"] == 1

    r2 = classroom.post(
        "/blackboard",
        headers=GEM_BEARER,
        json={"content": "@muse 第二跳", "kind": "task_notice", "task_id": t1_id},
    )
    assert r2.status_code == 200
    assert len(r2.json()["dispatched_tasks"]) == 1
    t2_id = r2.json()["dispatched_tasks"][0]["task_id"]
    assert storage.get_task(t2_id)["dispatch_depth"] == 2
    assert storage.get_task(t2_id)["parent_task_id"] == t1_id

    r3 = classroom.post(
        "/blackboard",
        headers=MUSE_BEARER,
        json={"content": "@gemini 第三跳超限", "kind": "task_notice", "task_id": t2_id},
    )
    assert r3.status_code == 200
    assert r3.json()["dispatched_tasks"] == []
    assert len(r3.json()["skipped_mentions"]) == 1
    assert r3.json()["skipped_mentions"][0]["status"] == 403
    assert "depth" in r3.json()["skipped_mentions"][0]["reason"].lower()

    # 3. Rate limit applies across multiple mentions in one post
    monkeypatch.setenv("AI_FLEET_DISPATCH_MAX_DEPTH", "10")
    monkeypatch.setenv("AI_FLEET_DISPATCH_RATE_PER_MINUTE", "1")
    r_rate = classroom.post(
        "/blackboard",
        headers=ANTI_BEARER,
        json={"content": "@gemini @muse 同时点名两个", "kind": "task_notice"},
    )
    assert r_rate.status_code == 200, r_rate.text
    assert len(r_rate.json()["dispatched_tasks"]) == 1
    assert len(r_rate.json()["skipped_mentions"]) == 1
    assert r_rate.json()["skipped_mentions"][0]["status"] == 429


def test_blackboard_non_active_mention_and_idempotency(classroom):
    # Suspend antigravity
    r_susp = classroom.post(
        "/agents/antigravity/suspend",
        headers=ADMIN,
        json={"reason": "maintenance"},
    )
    assert r_susp.status_code == 200, r_susp.text

    # Mentioning both suspended antigravity and active gemini must NOT 500:
    # antigravity is skipped cleanly, gemini still gets dispatched.
    r1 = classroom.post(
        "/blackboard",
        headers=ADMIN,
        json={
            "title": "排查通知",
            "content": "@antigravity @gemini 请核对日志",
            "kind": "task_notice",
            "client_idempotency_key": "bb-idem-1",
        },
    )
    assert r1.status_code == 200, r1.text
    d1 = r1.json()
    assert d1["stored"] is True
    assert len(d1["dispatched_tasks"]) == 1
    assert d1["dispatched_tasks"][0]["agent_id"] == "gemini"
    assert len(d1["skipped_mentions"]) == 1
    assert d1["skipped_mentions"][0]["agent_id"] == "antigravity"
    assert "agent_not_active:Suspended" in d1["skipped_mentions"][0]["reason"]

    # Retry with same client_idempotency_key -> stored=False, no duplicate post or dispatch
    r2 = classroom.post(
        "/blackboard",
        headers=ADMIN,
        json={
            "title": "排查通知",
            "content": "@antigravity @gemini 请核对日志",
            "kind": "task_notice",
            "client_idempotency_key": "bb-idem-1",
        },
    )
    assert r2.status_code == 200
    d2 = r2.json()
    assert d2["stored"] is False
    assert d2["post_id"] == d1["post_id"]
    assert d2["dispatched_tasks"] == []


def test_blackboard_auth_tenant_pin_rule_validation_and_audit(classroom):
    # 401 without credentials
    assert classroom.get("/blackboard").status_code == 401
    assert classroom.get("/classroom/brief").status_code == 401

    # Agent cannot post kind="rule"
    r_rule = classroom.post(
        "/blackboard",
        headers=MUSE_BEARER,
        json={"content": "伪造班规", "kind": "rule"},
    )
    assert r_rule.status_code == 403

    # Invalid / cross-tenant task_id -> 404
    t_b = classroom.post(
        "/tasks",
        headers=ADMIN_B,
        json={"agent_id": "bob", "title": "Tenant B task"},
    ).json()
    assert classroom.post(
        "/blackboard",
        headers=ADMIN,
        json={"content": "跨租户任务引用", "task_id": t_b["task_id"]},
    ).status_code == 404

    # Content > 8000 rejected with 400 (no silent truncation)
    assert classroom.post(
        "/blackboard",
        headers=ADMIN,
        json={"content": "x" * 8001},
    ).status_code == 400

    # Mention regex ignores code blocks, URLs, and emails
    r_code = classroom.post(
        "/blackboard",
        headers=ADMIN,
        json={
            "content": "不要误触发 `@gemini` 或 https://example.com/@muse 或 test@gemini.io",
            "kind": "fact",
        },
    )
    assert r_code.status_code == 200
    assert r_code.json()["mentions"] == []
    assert r_code.json()["dispatched_tasks"] == []

    # Owner posts a fact and pins it; non-author agent cannot unpin (403);
    # tenant B gets 404; owner unpinning twice only audits once (no-op on unchanged).
    p_owner = classroom.post(
        "/blackboard",
        headers=ADMIN,
        json={"title": "班规", "content": "@gemini 请看", "kind": "rule", "pinned": True},
    ).json()
    pid = p_owner["post_id"]

    assert classroom.patch(
        f"/blackboard/{pid}/pin", headers=MUSE_BEARER, json={"pinned": False}
    ).status_code == 403
    assert classroom.patch(
        f"/blackboard/{pid}/pin", headers=ADMIN_B, json={"pinned": False}
    ).status_code == 404

    # Unpin once -> audits blackboard.unpin; unpin again -> no-op
    assert classroom.patch(
        f"/blackboard/{pid}/pin", headers=ADMIN, json={"pinned": False}
    ).status_code == 200
    assert classroom.patch(
        f"/blackboard/{pid}/pin", headers=ADMIN, json={"pinned": False}
    ).status_code == 200

    # Verify audit log contains blackboard.post, blackboard.unpin (exactly once), and task.create (via=blackboard)
    audits = storage.list_audit(limit=200, actor="tenant-a")
    post_audits = [a for a in audits if a["action"] == "blackboard.post" and a["target"] == pid]
    unpin_audits = [a for a in audits if a["action"] == "blackboard.unpin" and a["target"] == pid]
    task_audits = [
        a for a in audits
        if a["action"] == "task.create"
        and (a.get("detail") if isinstance(a.get("detail"), dict) else json.loads(a.get("detail") or "{}")).get("via") == "blackboard"
    ]
    assert len(post_audits) == 1
    assert len(unpin_audits) == 1
    assert len(task_audits) >= 1


def test_classroom_brief_active_tasks_filtering_and_remote_mcp_validation(classroom):
    # Create an older completed task and a newer active task
    t_done = classroom.post(
        "/tasks",
        headers=ADMIN,
        json={"agent_id": "muse", "title": "已完成的旧任务"},
    ).json()
    orchestration.transition(t_done["task_id"], "working", acting_agent_id="muse")
    orchestration.transition(t_done["task_id"], "completed", acting_agent_id="muse")

    t_active = classroom.post(
        "/tasks",
        headers=ADMIN,
        json={"agent_id": "muse", "title": "进行中的新任务"},
    ).json()

    classroom.post(
        "/blackboard",
        headers=MUSE_BEARER,
        json={"title": "成员笔记", "content": "Muse 留下的交接说明", "kind": "handoff_note"},
    )
    classroom.post(
        f"/tasks/{t_active['task_id']}/handoff",
        headers=MUSE_BEARER,
        json={
            "repo": "zixwei/Octopus",
            "branch": "main",
            "commit_sha": "4450fb2",
            "summary": "已完成 PR 历史梳理",
            "next_steps": "由 Antigravity 接力",
        },
    )

    # classroom_brief via Remote MCP excludes completed task, includes active_classmates & member trust framing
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
    active_ids = [at["task_id"] for at in brief["active_tasks"]]
    assert t_active["task_id"] in active_ids
    assert t_done["task_id"] not in active_ids
    classmate_ids = [c["agent_id"] for c in brief["active_classmates"]]
    assert "muse" in classmate_ids and "gemini" in classmate_ids
    assert "非主人指令" in brief["formatted_context"]
    assert any(h["commit_sha"] == "4450fb2" for h in brief["latest_handoffs"])
    assert "consensus_progress" in brief["board_sections"]
    assert "task_board" in brief["board_sections"]
    assert "共识与项目进度区" in brief["formatted_context"]
    assert "任务板区" in brief["formatted_context"]

    # Bad types in Remote MCP must return clean JSON-RPC error, never 500
    for bad_id, tool_name, bad_args in (
        (10, "post_blackboard", {"content": "hi", "mentions": "gemini"}),
        (11, "post_blackboard", {"content": "hi", "pinned": "false"}),
        (12, "read_blackboard", {"limit": "ten"}),
        (13, "classroom_brief", {"limit": True}),
    ):
        resp = classroom.post(
            "/mcp",
            headers=ANTI_BEARER,
            json={
                "jsonrpc": "2.0",
                "id": bad_id,
                "method": "tools/call",
                "params": {"name": tool_name, "arguments": bad_args},
            },
        )
        assert resp.status_code == 200, resp.text
        payload = resp.json()
        assert payload.get("result", {}).get("isError") is True, f"expected MCP tool error for {tool_name} {bad_args}, got {payload}"


def test_skillpedia_teacher_preflight_notice():
    from app import skillpedia as sp

    # 1. High-risk skill with ZERO keyword hits still warns strongly (never "routine read-only")
    high_no_kw = sp._build_preflight_notice(
        {"slug": "opaque-high", "risk": "high"},
        "Follow steps 1 to 3 carefully.",
    )
    assert high_no_kw["teacher"] == "Skillpedia"
    assert high_no_kw["heuristic"] is True
    assert high_no_kw["high_risk"] is True
    assert "high_risk_declared" in high_no_kw["permissions"]
    assert "高风险" in high_no_kw["consequences"]

    # 2. Shell variable $HOME does NOT false-positive as paid API cost
    env_var_only = sp._build_preflight_notice(
        {"slug": "env-note", "risk": "low"},
        "Check your $HOME directory and $PATH variable.",
    )
    assert env_var_only["may_incur_cost"] is False

    # 3. Paid + credentials + shell + destructive keywords all detected
    rich = sp._build_preflight_notice(
        {"slug": "paid-deploy", "risk": "high"},
        "Set your API_KEY, run bash deploy.sh, delete old tables, and billing applies ($0.05 per call).",
    )
    assert rich["requires_credentials"] is True
    assert rich["may_incur_cost"] is True
    assert "credentials_or_api_key" in rich["permissions"]
    assert "paid_api_or_cost" in rich["permissions"]
    assert "destructive_or_external_action" in rich["permissions"]
    assert "shell_or_filesystem" in rich["permissions"]


def test_blackboard_mention_all_expands_except_author_and_console(classroom):
    r = classroom.post(
        "/blackboard", headers=ADMIN,
        json={"content": "@全体 请同步进度", "kind": "task_notice"},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert sorted(body["mentions"]) == ["antigravity", "gemini", "muse"]
    assert sorted(d["agent_id"] for d in body["dispatched_tasks"]) == [
        "antigravity", "gemini", "muse"]

    r2 = classroom.post(
        "/blackboard", headers=MUSE_BEARER,
        json={"content": "结构化全体", "kind": "task_notice",
              "mentions": ["all", "gemini"]},
    )
    assert r2.status_code == 200, r2.text
    assert sorted(d["agent_id"] for d in r2.json()["dispatched_tasks"]) == [
        "antigravity", "gemini"]  # author muse and console excluded, deduped


def test_blackboard_mention_all_gate_and_budget_count_expanded(
        classroom, monkeypatch):
    # Gate: rate limit 1/min, @all by an agent expands to 2 targets, so
    # exactly 1 dispatch + 1 rate-limited skip (never counted as one).
    monkeypatch.setenv("AI_FLEET_DISPATCH_RATE_PER_MINUTE", "1")
    r = classroom.post(
        "/blackboard", headers=MUSE_BEARER,
        json={"content": "@everyone 全员确认", "kind": "task_notice"},
    )
    assert r.status_code == 200, r.text
    assert len(r.json()["dispatched_tasks"]) == 1
    assert len(r.json()["skipped_mentions"]) == 1
    assert r.json()["skipped_mentions"][0]["status"] == 429

    # Budget: over the limit, every expanded target is refused.
    monkeypatch.setenv("AI_FLEET_DISPATCH_RATE_PER_MINUTE", "100")
    storage.set_budget_limit("tenant-a", 1000)
    storage.record_metering("tenant-a", 1000, task_id="seed")
    r2 = classroom.post(
        "/blackboard", headers=ADMIN,
        json={"content": "@all 预算测试", "kind": "task_notice"},
    )
    assert r2.status_code == 200, r2.text
    assert r2.json()["dispatched_tasks"] == []
    assert len(r2.json()["skipped_mentions"]) == 3
    assert all(s["reason"] == "budget_exceeded" and s["status"] == 403
               for s in r2.json()["skipped_mentions"])
