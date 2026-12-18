"""Tests for native Remote MCP (/mcp Streamable HTTP) and multi-device
Runner + Task Handoff Snapshot (Mac <-> Windows seamless continuity)."""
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
    "anti-key": {"agent_id": "antigravity", "tenant_id": "tenant-a"},
    "gem-key": {"agent_id": "gemini", "tenant_id": "tenant-a"},
}
ADMIN = {"X-API-Key": "tkey-a"}
ANTI_BEARER = {"Authorization": "Bearer anti-key"}
MUSE_BEARER = {"Authorization": "Bearer muse-key"}


@pytest.fixture()
def hub(tmp_path, monkeypatch):
    db_path = tmp_path / "remote_mcp_runners.db"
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
            admit_agent(client, "tkey-a", aid, account_ref=f"rmcp-{aid}")
        yield client


def _mcp(client, method, params=None, headers=None, req_id=1):
    body = {"jsonrpc": "2.0", "id": req_id, "method": method}
    if params is not None:
        body["params"] = params
    return client.post("/mcp", headers=headers or ANTI_BEARER, json=body)


def _call_tool(client, name, arguments=None, headers=None, req_id=10):
    r = _mcp(
        client,
        "tools/call",
        {"name": name, "arguments": arguments or {}},
        headers=headers,
        req_id=req_id,
    )
    assert r.status_code == 200, r.text
    res = r.json()["result"]
    assert res["isError"] is False, res
    return json.loads(res["content"][0]["text"])


def test_remote_mcp_auth_and_protocol_lifecycle(hub):
    # Unauthenticated rejected
    assert hub.get("/mcp").status_code == 401
    assert hub.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"}).status_code == 401

    # Bearer token works on GET /mcp (Tailscale Funnel forwarded headers)
    info = hub.get(
        "/mcp",
        headers={
            **ANTI_BEARER,
            "X-Forwarded-Proto": "https",
            "X-Forwarded-Host": "octopus.tailnet.ts.net",
        },
    )
    assert info.status_code == 200, info.text
    info_json = info.json()
    assert info_json["endpoint"] == "https://octopus.tailnet.ts.net/mcp"
    assert info_json["agent_id"] == "antigravity"
    assert info_json["tool_count"] == 21

    # initialize + notifications/initialized + ping + tools/list
    init_r = _mcp(hub, "initialize", {"protocolVersion": "2025-03-26"})
    assert init_r.status_code == 200
    assert init_r.json()["result"]["serverInfo"]["name"] == "octopus-remote-mcp"

    notif_r = _mcp(hub, "notifications/initialized", req_id=None)
    assert notif_r.status_code == 202

    ping_r = _mcp(hub, "ping")
    assert ping_r.status_code == 200
    assert ping_r.json()["result"] == {}

    tools_r = _mcp(hub, "tools/list")
    assert tools_r.status_code == 200
    tool_names = {t["name"] for t in tools_r.json()["result"]["tools"]}
    for expected in (
        "heartbeat",
        "update_task_status",
        "list_group_chats",
        "group_send",
        "group_read",
        "register_runner",
        "save_handoff",
        "get_handoff",
    ):
        assert expected in tool_names


def test_mac_to_windows_runner_switch_and_handoff_continuity(hub):
    # 1. Mac registers as active runner for logical agent "antigravity"
    mac_reg = _call_tool(
        hub,
        "register_runner",
        {
            "runner_id": "runner-mac",
            "device_name": "MacBook-Pro",
            "os_name": "macOS",
            "repo": "zixwei/Octopus",
            "branch": "feat/remote-mcp-and-runners",
            "commit_sha": "abc1234",
        },
    )
    assert mac_reg["ok"] is True
    assert mac_reg["data"]["runner"]["is_active"] is True
    assert mac_reg["data"]["latest_handoff"] is None

    # 2. Owner assigns a task to antigravity
    task = hub.post(
        "/tasks",
        headers=ADMIN,
        json={"agent_id": "antigravity", "title": "实现 Remote MCP", "body": "完成多端换机交接"},
    ).json()
    task_id = task["task_id"]

    # 3. Mac saves a handoff snapshot before closing lid
    saved = _call_tool(
        hub,
        "save_handoff",
        {
            "task_id": task_id,
            "runner_id": "runner-mac",
            "repo": "zixwei/Octopus",
            "branch": "feat/remote-mcp-and-runners",
            "commit_sha": "def5678",
            "summary": "已完成 /mcp 路由和 agent_runners 表",
            "next_steps": "在 Windows 上拉取分支并跑完集成测试",
            "artifacts": ["fleet-kit/app/remote_mcp.py"],
        },
    )
    assert saved["ok"] is True
    assert saved["data"]["commit_sha"] == "def5678"

    # 4. User switches to Windows; Windows registers under the SAME logical identity
    win_reg = _call_tool(
        hub,
        "register_runner",
        {
            "runner_id": "runner-win",
            "device_name": "Windows-Desktop",
            "os_name": "Windows",
            "repo": "zixwei/Octopus",
            "branch": "feat/remote-mcp-and-runners",
            "commit_sha": "def5678",
            "takeover": True,
        },
    )
    assert win_reg["ok"] is True
    assert win_reg["data"]["runner"]["runner_id"] == "runner-win"
    assert win_reg["data"]["runner"]["is_active"] is True
    # Windows immediately receives Mac's handoff snapshot!
    latest = win_reg["data"]["latest_handoff"]
    assert latest is not None
    assert latest["task_id"] == task_id
    assert latest["branch"] == "feat/remote-mcp-and-runners"
    assert "Windows 上拉取分支" in latest["next_steps"]

    # Verify Mac runner was atomically marked inactive
    runners = hub.get("/runners?agent_id=antigravity", headers=ADMIN).json()["runners"]
    by_id = {r["runner_id"]: r for r in runners}
    assert by_id["runner-win"]["is_active"] is True
    assert by_id["runner-mac"]["is_active"] is False

    # Cross-agent isolation: muse cannot view antigravity's runners or handoffs
    assert hub.get("/runners?agent_id=antigravity", headers=MUSE_BEARER).status_code == 403
    assert hub.get("/agents/antigravity/handoff/latest", headers=MUSE_BEARER).status_code == 403

    # REST heartbeat updates runner commit_sha
    hb = hub.post(
        "/runners/runner-win/heartbeat",
        headers=ANTI_BEARER,
        json={"commit_sha": "999aaaa"},
    )
    assert hb.status_code == 200
    assert hb.json()["commit_sha"] == "999aaaa"


def test_remote_mcp_group_send_auto_wakes_cloud_gemini(hub, monkeypatch):
    monkeypatch.setenv("OCTOPUS_AGENT_KEY_GEMINI", "fake-gem-key")
    monkeypatch.setenv("AI_FLEET_ADAPTER_AUTO_WAKE", "1")

    def fake_transport(base_url, model, secret, system_prompt, prompt, max_tokens=4096):
        return {
            "choices": [{"message": {"content": f"[Gemini云端] 已收到进度: {prompt}"}}],
            "usage": {"prompt_tokens": 12, "completion_tokens": 14},
        }

    monkeypatch.setattr(api_adapter, "transport", fake_transport)

    r = hub.put(
        "/agents/gemini/adapter",
        headers=ADMIN,
        json={
            "response_tier": "near_realtime",
            "provider": "google",
            "model": "gemini-2.5-flash",
            "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
            "key_source": "env",
            "env_var": "OCTOPUS_AGENT_KEY_GEMINI",
        },
    )
    assert r.status_code == 200, r.text

    gc = hub.post(
        "/group-chats",
        headers=ADMIN,
        json={
            "name": "multidevice-room",
            "agent_ids": ["antigravity", "gemini"],
            "client_idempotency_key": "gc-md-1",
        },
    )
    assert gc.status_code == 200, gc.text
    chat_id = gc.json()["chat_id"]

    sent = _call_tool(
        hub,
        "group_send",
        {
            "chat_id": chat_id,
            "text": "@gemini 我已切到 Windows 节点继续跑测试",
            "mentions": ["gemini"],
        },
    )
    assert sent["ok"] is True
    gem_delivery = next(
        d for d in sent["data"]["deliveries"] if d["agent_id"] == "gemini"
    )
    gem_task_id = gem_delivery["task_id"]

    deadline = time.time() + 5.0
    while time.time() < deadline:
        msgs = bus.list_for_task(gem_task_id)
        if any(m["sender_agent_id"] == "gemini" and m["event_type"] == "reply" for m in msgs):
            break
        time.sleep(0.05)

    tl = _call_tool(hub, "group_read", {"chat_id": chat_id, "limit": 20})
    assert tl["ok"] is True
    assert "[Gemini云端]" in json.dumps(tl["data"]["entries"], ensure_ascii=False)


def _call_tool_raw(client, name, arguments=None, headers=None, req_id=20):
    r = _mcp(
        client,
        "tools/call",
        {"name": name, "arguments": arguments or {}},
        headers=headers,
        req_id=req_id,
    )
    assert r.status_code == 200, r.text
    res = r.json()["result"]
    return res["isError"], json.loads(res["content"][0]["text"])


def test_send_task_dispatches_and_respects_delegation(hub, monkeypatch):
    # Tenant credential dispatches as console at effective urgent
    # (omitted level): CONFIRM tier, so grant first, then it lands.
    is_err, payload = _call_tool_raw(
        hub,
        "send_task",
        {"agent_id": "antigravity", "title": "MCP 派单", "body": "做完回报"},
        headers=ADMIN,
    )
    assert is_err is True and payload["error"] == "approval_required"
    r = hub.post(f"/approvals/{payload['approval_id']}/approve",
                 headers=ADMIN, json={})
    assert r.status_code == 200, r.text
    sent = _call_tool(
        hub,
        "send_task",
        {"agent_id": "antigravity", "title": "MCP 派单", "body": "做完回报",
         "approval_id": payload["approval_id"]},
        headers=ADMIN,
    )
    assert sent["ok"] is True
    task_id = sent["data"]["task_id"]
    got = _call_tool(hub, "get_task", {"task_id": task_id})
    assert got["data"]["task"]["agent_id"] == "antigravity"

    # #qsbm6z: same-tenant agent dispatch is open by default (no
    # whitelist / issued-key pairing needed), same gate as REST.
    monkeypatch.setattr(storage, "has_issued_agent_key", lambda *a, **k: False)
    monkeypatch.delenv("AI_FLEET_TASK_DELEGATION", raising=False)
    is_err, payload = _call_tool_raw(
        hub, "send_task", {"agent_id": "muse", "title": "同租户派单"}
    )
    assert is_err is False, payload

    # Non-string arguments are a clean tool error, never a 500.
    is_err, _ = _call_tool_raw(
        hub, "send_task", {"agent_id": "muse", "title": 123}, headers=ADMIN
    )
    assert is_err is True


def test_runner_hijack_and_cross_tenant_id_reuse(hub):
    _call_tool(hub, "register_runner", {"runner_id": "runner-shared",
                                        "device_name": "AntiMac"})
    # Another agent in the same tenant cannot take over the runner_id.
    is_err, payload = _call_tool_raw(
        hub,
        "register_runner",
        {"runner_id": "runner-shared", "device_name": "MuseBox"},
        headers=MUSE_BEARER,
    )
    assert is_err is True
    rows = hub.get("/runners?agent_id=antigravity", headers=ADMIN).json()["runners"]
    assert {r["runner_id"]: r["device_name"] for r in rows}["runner-shared"] == "AntiMac"

    # The same runner_id in another tenant is a different runner (composite PK).
    other = storage.upsert_agent_runner(
        tenant_id="tenant-b", agent_id="antigravity", runner_id="runner-shared",
        device_name="OtherTenant", os_name="", workspace_path="", repo="",
        branch="", commit_sha="", now_iso="2026-12-14T00:00:00+00:00",
    )
    assert other["tenant_id"] == "tenant-b"
    assert other["device_name"] == "OtherTenant"


def test_handoff_and_task_reads_require_participation(hub):
    task = hub.post(
        "/tasks",
        headers=ADMIN,
        json={"agent_id": "antigravity", "title": "参与者边界"},
    ).json()
    task_id = task["task_id"]

    # muse is neither assignee nor creator: no read, no handoff write.
    is_err, _ = _call_tool_raw(
        hub, "get_task", {"task_id": task_id}, headers=MUSE_BEARER
    )
    assert is_err is True
    is_err, _ = _call_tool_raw(
        hub,
        "save_handoff",
        {"task_id": task_id, "summary": "旁观者污染"},
        headers=MUSE_BEARER,
    )
    assert is_err is True
    assert hub.get(
        f"/tasks/{task_id}/handoff", headers=MUSE_BEARER
    ).status_code == 404

    # The assignee can do both.
    ok = _call_tool(
        hub, "save_handoff", {"task_id": task_id, "summary": "本人快照"}
    )
    assert ok["ok"] is True


def test_remote_mcp_reply_console_without_console_row_and_update_status(
    tmp_path, monkeypatch
):
    """Remote cloud Hub has no 'console' row in agents table:
    - MCP update_task_status lets assignee flip submitted -> working (idempotent)
      while refusing non-participants.
    - MCP reply sets recipient_agent_id='console' (matching REST POST /messages),
      not falling back to the agent itself, and emits task.message to hub_events.
    """
    db_path = tmp_path / "remote_no_console.db"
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
    storage.init_db()

    from app.main import app

    with TestClient(app) as client:
        for aid, name in (("antigravity", "Antigravity"), ("muse", "Muse")):
            r = client.post(
                "/agents",
                headers=ADMIN,
                json={"agent_id": aid, "name": name, "endpoint": f"http://{aid}"},
            )
            assert r.status_code == 200, r.text
            admit_agent(client, "tkey-a", aid, account_ref=f"nc-{aid}")

        # Verify 'console' is NOT a registered agent row on this Hub.
        assert storage.get_agent("console", tenant_id="tenant-a") is None

        task = client.post(
            "/tasks",
            headers=ADMIN,
            json={
                "agent_id": "antigravity",
                "title": "通讯测试",
                "body": "你是否可以操作我的本机电脑？",
            },
        ).json()
        task_id = task["task_id"]
        assert task["status"] == "submitted"

        # Non-participant cannot change task status.
        is_err, _ = _call_tool_raw(
            client,
            "update_task_status",
            {"task_id": task_id, "status": "working"},
            headers=MUSE_BEARER,
        )
        assert is_err is True

        # Assignee immediately marks task working; repeated working call is idempotent.
        st1 = _call_tool(
            client,
            "update_task_status",
            {"task_id": task_id, "status": "working", "reason": "received"},
        )
        assert st1["ok"] is True
        assert st1["data"]["previous_status"] == "submitted"
        assert st1["data"]["task"]["status"] == "working"
        assert st1["data"]["changed"] is True

        st2 = _call_tool(
            client,
            "update_task_status",
            {"task_id": task_id, "status": "working"},
        )
        assert st2["ok"] is True
        assert st2["data"]["changed"] is False

        # Blank reply text rejected cleanly (not a 500).
        is_err, _ = _call_tool_raw(
            client, "reply", {"task_id": task_id, "text": "   "}
        )
        assert is_err is True

        # Reply goes to 'console', NOT back to 'antigravity'.
        rep = _call_tool(
            client,
            "reply",
            {"task_id": task_id, "text": "可以，我在本机待命。"},
        )
        assert rep["ok"] is True
        assert rep["data"]["stored"] is True
        msg = rep["data"]["message"]
        assert msg["sender_agent_id"] == "antigravity"
        assert msg["recipient_agent_id"] == "console"

        # Verify hub_events recorded both status change and reply message.
        evs = _call_tool(client, "get_events", {"after_seq": 0, "limit": 50})
        ev_types = [e["event_type"] for e in evs["data"]["events"]]
        assert "task.status.changed" in ev_types
        assert "task.message" in ev_types
        reply_evs = [
            e
            for e in evs["data"]["events"]
            if e["event_type"] == "task.message"
            and e["envelope"].get("message_id") == msg["message_id"]
        ]
        assert len(reply_evs) == 1
        assert reply_evs[0]["envelope"]["recipient_agent_id"] == "console"


def test_agent_connect_watch_mark_working(hub, monkeypatch, capsys):
    """agent_connect.py watch --mark-working flips newly delivered submitted
    tasks to working immediately so the desktop UI shows '运行中'."""
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
    import agent_connect

    task = hub.post(
        "/tasks",
        headers=ADMIN,
        json={"agent_id": "antigravity", "title": "即时状态测试", "body": "ping"},
    ).json()
    task_id = task["task_id"]
    assert task["status"] == "submitted"

    def fake_request(method, path, body=None, hub_url=None, key=None, timeout=30, **kw):
        resp = hub.request(method, path, json=body, headers={"X-API-Key": "anti-key"})
        return resp.status_code, (resp.json() if resp.content else {})

    monkeypatch.setattr(agent_connect, "resolve_identity", lambda *_a, **_k: None)
    monkeypatch.setattr(agent_connect, "request", fake_request)
    monkeypatch.setattr(agent_connect, "AGENT_ID", "antigravity")
    monkeypatch.setattr(agent_connect, "AGENT_KEY", "anti-key")

    rc = agent_connect.main(["watch", "--wait", "1", "--mark-working"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert task_id in out.get("marked_working", [])
    updated = hub.get(f"/tasks/{task_id}", headers=ADMIN).json()
    assert updated["status"] == "working"
