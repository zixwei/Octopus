#!/usr/bin/env python3
"""fleet-kit Docker 冒烟测试（仅使用 Python 标准库）。

用法：
    FLEET_HUB_URL=http://127.0.0.1:8000 \
    FLEET_API_KEY="$FLEET_API_KEY" \
    python3 scripts/docker_smoke.py

    python3 scripts/docker_smoke.py --persist-only

完整模式会创建并批准一个 agent、创建一个任务并读取它；
--persist-only 只检查健康接口和已持久化的 agent。
"""

import hashlib
import json
import os
import sys
import urllib.error
import urllib.request


BASE_URL = os.environ.get("FLEET_HUB_URL", "http://127.0.0.1:8000").rstrip("/")
AGENT_ID = "smoke-worker"


def fail(step, message):
    print(f"SMOKE FAIL [{step}]: {message}", file=sys.stderr)
    sys.exit(1)


def request(method, path, body=None, headers=None):
    url = f"{BASE_URL}{path}"
    data = None
    req_headers = {"Content-Type": "application/json"}
    if headers:
        req_headers.update(headers)
    if body is not None:
        data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, json.loads(raw) if raw else None
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        return exc.code, raw
    except Exception as exc:  # noqa: BLE001 - 冒烟测试需要把任何失败归因到步骤
        return None, str(exc)


def check(step, method, path, expected_status, body=None, headers=None):
    print(f"[*] {step}: {method} {path}")
    status, payload = request(method, path, body=body, headers=headers)
    if status != expected_status:
        fail(step, f"期望 HTTP {expected_status}，实际为 {status}，响应：{payload!r}")
    return payload


def tenant_headers(api_key):
    return {"X-API-Key": api_key}


def admit(api_key, agent_id):
    """#c98gun: full admission (subscription + verify + agent.admit
    confirmation + approve). Demo values only; the Hub never sees a raw
    account identifier, only its SHA-256."""
    headers = tenant_headers(api_key)
    account_ref_hash = hashlib.sha256(
        f"demo-subscription-{agent_id}".encode()
    ).hexdigest()
    check(
        "attach-subscription",
        "POST",
        f"/agents/{agent_id}/subscription",
        200,
        body={
            "vendor": "muse",
            "plan_label": "Muse Pro",
            "account_ref_hash": account_ref_hash,
            "reference": "demo-receipt-001",
            "expires_at": "2030-01-01T00:00:00Z",
            "notes": "demo",
        },
        headers=headers,
    )
    check(
        "verify-subscription",
        "POST",
        f"/agents/{agent_id}/subscription/verify",
        200,
        body={"verified_by": "demo-admin", "notes": "demo verify"},
        headers=headers,
    )
    approval = check(
        "request-admission",
        "POST",
        "/approvals",
        200,
        body={"operation": "agent.admit", "target": agent_id, "reason": "demo"},
        headers=headers,
    )
    approval_id = approval["approval_id"]
    check(
        "grant-admission",
        "POST",
        f"/approvals/{approval_id}/approve",
        200,
        body={"reason": "demo"},
        headers=headers,
    )
    check(
        "approve-agent",
        "POST",
        f"/agents/{agent_id}/approve",
        200,
        body={"approval_id": approval_id},
        headers=headers,
    )
    print(f"[+] admit: agent_id={agent_id!r}")


def check_health():
    payload = check("health", "GET", "/health", 200)
    if not isinstance(payload, dict) or payload.get("status") != "ok":
        fail("health", f"健康响应中缺少 status=ok：{payload!r}")
    print(f"[+] health: {payload!r}")


def check_agents_contains_smoke_worker(api_key):
    payload = check(
        "agents-contains-smoke-worker",
        "GET",
        "/agents",
        200,
        headers=tenant_headers(api_key),
    )
    if not isinstance(payload, list):
        fail("agents-contains-smoke-worker", f"GET /agents 应返回 JSON 列表，实际为：{payload!r}")
    if not any(
        isinstance(item, dict) and item.get("agent_id") == AGENT_ID for item in payload
    ):
        fail(
            "agents-contains-smoke-worker",
            f"GET /agents 中未找到 agent_id={AGENT_ID!r} 的 agent：{payload!r}",
        )
    print(f"[+] agents: 已找到 agent_id={AGENT_ID!r}")


def main(argv):
    persist_only = "--persist-only" in argv

    api_key = os.environ.get("FLEET_API_KEY")
    if not api_key:
        print(
            "SMOKE FAIL [env]: 未设置 FLEET_API_KEY。"
            "请先运行 python3 scripts/gen_keys.py demo --shell 并导出 FLEET_API_KEY。",
            file=sys.stderr,
        )
        return 2

    headers = tenant_headers(api_key)
    check_health()

    if persist_only:
        check_agents_contains_smoke_worker(api_key)
        print("PERSIST PASS")
        return 0

    check(
        "create-agent",
        "POST",
        "/agents",
        200,
        body={
            "agent_id": AGENT_ID,
            "name": "smoke",
            "endpoint": "http://127.0.0.1:9/x",
        },
        headers=headers,
    )
    print(f"[+] create-agent: agent_id={AGENT_ID!r}")

    admit(api_key, AGENT_ID)

    task = check(
        "create-task",
        "POST",
        "/tasks",
        200,
        body={
            "agent_id": AGENT_ID,
            "title": "smoke",
            "task_class": "REQUIRED",
        },
        headers=headers,
    )
    if not isinstance(task, dict):
        fail("create-task", f"POST /tasks 应返回任务对象，实际为：{task!r}")
    if "task_id" not in task:
        print(f"POST /tasks 响应体：{json.dumps(task, ensure_ascii=False)}")
        fail("create-task", "POST /tasks 响应中缺少 task_id 字段")
    task_id = task["task_id"]
    print(f"[+] create-task: task_id={task_id!r}")

    check(
        "get-task",
        "GET",
        f"/tasks/{task_id}",
        200,
        headers=headers,
    )
    print(f"[+] get-task: task_id={task_id!r}")

    check_agents_contains_smoke_worker(api_key)

    print("SMOKE PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
