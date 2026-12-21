"""Tests for Phase 1 Mobile & Desktop PWA console routes."""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest
from fastapi.testclient import TestClient

from app import config, storage
from app.identity.keyhash import hash_key_map


@pytest.fixture()
def pwa_client(tmp_path, monkeypatch):
    db_path = tmp_path / "pwa.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv(
        "AI_FLEET_TENANT_API_KEYS",
        json.dumps(hash_key_map({"tkey-a": "tenant-a"})),
    )
    monkeypatch.setattr(config, "DATABASE_PATH", str(db_path))
    storage.init_db()
    from app.main import app

    with TestClient(app) as client:
        yield client


def test_pwa_shell_manifest_sw_and_icon(pwa_client):
    r_app = pwa_client.get("/app")
    assert r_app.status_code == 200
    assert "text/html" in r_app.headers["content-type"]
    assert "/manifest.json" in r_app.text
    assert "/events/stream?since=" in r_app.text
    assert "serviceWorker" in r_app.text

    r_slash = pwa_client.get("/app/")
    assert r_slash.status_code == 200

    r_manifest = pwa_client.get("/manifest.json")
    assert r_manifest.status_code == 200
    manifest = r_manifest.json()
    assert manifest["start_url"] == "/app"
    assert manifest["display"] == "standalone"
    assert manifest["icons"][0]["src"] == "/app/icon.svg"

    r_sw = pwa_client.get("/sw.js")
    assert r_sw.status_code == 200
    assert "javascript" in r_sw.headers["content-type"]
    assert r_sw.headers.get("service-worker-allowed") == "/"
    assert "SHELL_ASSETS" in r_sw.text

    r_icon = pwa_client.get("/app/icon.svg")
    assert r_icon.status_code == 200
    assert "image/svg+xml" in r_icon.headers["content-type"]
    assert "<svg" in r_icon.text


def test_agent_status_dot_colors(pwa_client):
    # 状态灯两端一致 (2026-12-21): 空闲绿, 运行中黄, 等批准橙, 离线红。
    text = pwa_client.get("/app").text
    assert ".agent-dot.idle { background: #22c55e; }" in text
    assert ".agent-dot.running { background: #facc15; }" in text
    assert ".agent-dot.waiting { background: #f59e0b; }" in text
    assert ".agent-dot.offline { background: #ef4444; }" in text
    assert "function agentDotState(a, tasks, approvals, nowMs)" in text
    assert 'dot.className = "agent-dot " + dotState;' in text
    assert 'api("/approvals")' in text
    assert "tasksCache = tasks;" in text
    # NaN 守卫行为上与比较短路等价, 静态锚钉住防删 (wuse 六变异之一)。
    assert "!Number.isNaN(hbAt)" in text
    assert "!Number.isNaN(leaseEnd)" in text


def test_agent_dot_state_behavior_matrix(pwa_client):
    # B-TEST (wuse #371): JS 派生行为钉, 与桌面 deriveAgentState 同序。
    # 抽出 agentDotState 原文用 node 跑矩阵, 变异 (删 presence/心跳窗放大/
    # 租约反转/删 status 门/删 NaN 守卫/running 改 idle/删 waiting/
    # 删 working-task) 必须红。
    import shutil
    import subprocess

    node = shutil.which("node")
    assert node, "node required for JS derivation behavior test"
    text = pwa_client.get("/app").text
    start = text.index("function agentDotState")
    end = text.index("\n  }\n", start) + len("\n  }\n")
    fn = text[start:end]
    script = (
        "let tasksCache = []; let approvalsCache = [];\n"
        + fn
        + """
const NOW = Date.parse("2026-12-21T06:00:00Z");
const iso = (minAgo) => new Date(NOW - minAgo * 60000).toISOString();
const base = { agent_id: "guse", status: "Active" };
const pend = [{ status: "pending", target: "guse" }];
const work = [{ agent_id: "guse", status: "working" }];
const cases = [
  // 四态基本例
  [{ ...base }, [], [], "idle"],
  [{ ...base, heartbeat_status: "working", heartbeat_at: iso(5) }, [], [], "running"],
  [{ ...base, status: "Pending" }, [], [], "waiting"],
  [{ ...base, presence_state: "offline" }, [], [], "offline"],
  // B-WAIT 四例 (含交叉态: waiting 优先于 running)
  [{ ...base, status: "Pending", heartbeat_status: "working", heartbeat_at: iso(5) }, [], [], "waiting"],
  [{ ...base }, [], pend, "waiting"],
  [{ ...base, heartbeat_status: "working", heartbeat_at: iso(5) }, [], pend, "waiting"],
  [{ ...base, status: "Suspended" }, [], pend, "offline"],
  // B-WORK 两例
  [{ ...base }, work, [], "running"],
  [{ ...base, heartbeat_status: "working", heartbeat_at: iso(120) }, work, [], "running"],
  // presence/status 门
  [{ ...base, presence_state: "lease_expired" }, work, [], "offline"],
  [{ ...base, presence: "offline" }, [], [], "offline"],
  [{ agent_id: "guse" }, [], [], "offline"],
  [{ ...base, status: "Disabled" }, [], [], "offline"],
  // 心跳窗 [-5,35] 与坏时间降级
  [{ ...base, heartbeat_status: "blocked", heartbeat_at: iso(35) }, [], [], "running"],
  [{ ...base, heartbeat_status: "working", heartbeat_at: iso(36) }, [], [], "idle"],
  [{ ...base, heartbeat_status: "working", heartbeat_at: iso(-5) }, [], [], "running"],
  [{ ...base, heartbeat_status: "working", heartbeat_at: iso(-6) }, [], [], "idle"],
  [{ ...base, heartbeat_status: "working", heartbeat_at: "not-a-date" }, [], [], "idle"],
  [{ ...base, heartbeat_status: "idle", heartbeat_at: iso(5) }, [], [], "idle"],
  // 租约
  [{ ...base, lease_task_id: "t1", lease_expires_at: iso(-10) }, [], [], "running"],
  [{ ...base, lease_task_id: "t1", lease_expires_at: iso(10) }, [], [], "idle"],
  [{ ...base, lease_task_id: "t1", lease_expires_at: "junk" }, [], [], "idle"],
  [{ ...base, lease_expires_at: iso(-10) }, [], [], "idle"],
  // 他人任务/已决批准不误判
  [{ ...base }, [{ agent_id: "wuse", status: "working" }], [], "idle"],
  [{ ...base }, [], [{ status: "approved", target: "guse" }], "idle"],
  [{ ...base }, [], [{ status: "pending", target: "wuse" }], "idle"],
];
let bad = 0;
cases.forEach(([a, t, ap, want], i) => {
  const got = agentDotState(a, t, ap, NOW);
  if (got !== want) { bad++; console.log(`case ${i}: got ${got} want ${want}`); }
});
if (bad) process.exit(1);
console.log(`matrix ${cases.length}/${cases.length}`);
"""
    )
    r = subprocess.run([node, "-e", script], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stdout + r.stderr
