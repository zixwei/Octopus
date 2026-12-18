#!/usr/bin/env python3
"""Minimal HTTP integration example: register, approve, create task, message, receipt, complete. Exit 0 + QUICKSTART PASS only when every step passes. Stdlib only.
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request

HUB = os.environ.get("FLEET_HUB_URL", "http://127.0.0.1:8000").rstrip("/")
TENANT_KEY = os.environ["FLEET_API_KEY"]
AGENT_A_KEY = os.environ["FLEET_AGENT_A_KEY"]
AGENT_B_KEY = os.environ["FLEET_AGENT_B_KEY"]


def req(method: str, path: str, key: str, body: dict | None = None) -> tuple[int, dict | list | str]:
    data = None if body is None else json.dumps(body).encode()
    r = urllib.request.Request(
        f"{HUB}{path}",
        data=data,
        method=method,
        headers={"X-API-Key": key, "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(r, timeout=30) as resp:
            raw = resp.read().decode()
            return resp.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        raw = e.read().decode(errors="replace")
        try:
            parsed = json.loads(raw)
        except Exception:
            parsed = raw
        return e.code, parsed


def must(cond: bool, msg: str) -> None:
    if not cond:
        print(f"FAIL: {msg}", file=sys.stderr)
        sys.exit(1)
    print(f"OK: {msg}")


def admit(agent_id: str) -> None:
    """#c98gun: full admission (subscription + verify + agent.admit
    confirmation + approve). Demo values only; the Hub never sees a raw
    account identifier, only its SHA-256."""
    import hashlib

    account_ref_hash = hashlib.sha256(
        f"demo-subscription-{agent_id}".encode()
    ).hexdigest()
    status, body = req(
        "POST",
        f"/agents/{agent_id}/subscription",
        TENANT_KEY,
        {
            "vendor": "muse",
            "plan_label": "Muse Pro",
            "account_ref_hash": account_ref_hash,
            "reference": "demo-receipt-001",
            "expires_at": "2030-01-01T00:00:00Z",
            "notes": "demo",
        },
    )
    must(status == 200, f"attach subscription {agent_id} -> 200 (got {status} {body})")
    status, body = req(
        "POST",
        f"/agents/{agent_id}/subscription/verify",
        TENANT_KEY,
        {"verified_by": "demo-admin", "notes": "demo verify"},
    )
    must(status == 200, f"verify subscription {agent_id} -> 200 (got {status} {body})")
    status, body = req(
        "POST",
        "/approvals",
        TENANT_KEY,
        {"operation": "agent.admit", "target": agent_id, "reason": "demo"},
    )
    must(status == 200, f"request agent.admit {agent_id} -> 200 (got {status} {body})")
    approval_id = body["approval_id"]
    status, body = req(
        "POST",
        f"/approvals/{approval_id}/approve",
        TENANT_KEY,
        {"reason": "demo"},
    )
    must(status == 200, f"grant agent.admit {agent_id} -> 200 (got {status} {body})")
    status, body = req(
        "POST",
        f"/agents/{agent_id}/approve",
        TENANT_KEY,
        {"approval_id": approval_id},
    )
    must(
        status == 200 and isinstance(body, dict) and body.get("status") == "Active",
        f"POST /agents/{agent_id}/approve -> 200 with status Active",
    )


def main() -> None:
    # 1. GET /health (any key) -> 200 and status ok.
    status, body = req("GET", "/health", TENANT_KEY)
    must(
        status == 200 and isinstance(body, dict) and body.get("status") == "ok",
        "GET /health -> 200 and status ok",
    )

    # 2. Register orchestrator + worker with the TENANT key, then approve each.
    # An agent key only works AFTER its agent is registered and approved
    # (a 401 before approval is expected behavior, not a bug).
    for agent_id, name in (("orchestrator-a", "Orchestrator"), ("worker-a", "Worker")):
        status, _body = req(
            "POST",
            "/agents",
            TENANT_KEY,
            {
                "agent_id": agent_id,
                "name": name,
                "endpoint": f"http://{agent_id}.local",
            },
        )
        must(status == 200, f"POST /agents {agent_id} -> 200")

        admit(agent_id)

    # 3. Create a task with the TENANT key on purpose: creating with an
    # agent key needs a delegation whitelist, which a new developer will
    # not have set up.
    status, body = req(
        "POST",
        "/tasks",
        TENANT_KEY,
        {"agent_id": "worker-a", "title": "quickstart: say ok"},
    )
    must(
        status == 200 and isinstance(body, dict) and body.get("task_id"),
        "POST /tasks -> 200 with a task_id",
    )
    task_id = body["task_id"]

    # 4. Worker (assignee, a participant) loops orchestrator in first:
    # only task participants may post messages (#axb1ea).
    status, body = req(
        "POST",
        f"/tasks/{task_id}/messages",
        AGENT_B_KEY,
        {
            "sender_agent_id": "worker-a",
            "recipient_agent_id": "orchestrator-a",
            "event_type": "task.note",
            "payload": {"instruction": "ready"},
        },
    )
    must(
        status == 200 and isinstance(body, dict) and body.get("stored") is True,
        "POST /tasks/{task_id}/messages (worker loop-in) -> 200",
    )

    # Orchestrator (FLEET_AGENT_A_KEY) posts a task.assign message.
    # The response nests the message under "message": {"stored": ..., "message": {...}}.
    status, body = req(
        "POST",
        f"/tasks/{task_id}/messages",
        AGENT_A_KEY,
        {
            "sender_agent_id": "orchestrator-a",
            "recipient_agent_id": "worker-a",
            "event_type": "task.assign",
            "payload": {"instruction": "reply with result ok"},
        },
    )
    must(
        status == 200
        and isinstance(body, dict)
        and body.get("stored") is True
        and isinstance(body.get("message"), dict)
        and body["message"].get("message_id"),
        "POST /tasks/{task_id}/messages -> 200 with stored true",
    )
    message_id = body["message"]["message_id"]

    # 5. Worker (FLEET_AGENT_B_KEY) receipts the message.
    # Receipt requires an AGENT key, not the tenant key; the recipient's key.
    status, body = req(
        "POST",
        f"/tasks/{task_id}/messages/{message_id}/receipt",
        AGENT_B_KEY,
        {},
    )
    must(
        status == 200 and isinstance(body, dict) and body.get("stored") is True,
        "POST /tasks/{task_id}/messages/{message_id}/receipt -> 200 with stored true",
    )

    # 6. Only the assignee (worker) may move the task to working/completed;
    # the creator agent (orchestrator) cannot (403, it may only cancel);
    # the tenant key can (tenant/operator principals are always allowed).
    status, _body = req(
        "POST",
        f"/tasks/{task_id}/status",
        AGENT_B_KEY,
        {"status": "working"},
    )
    must(status == 200, "POST /tasks/{task_id}/status working -> 200")

    status, body = req(
        "POST",
        f"/tasks/{task_id}/status",
        AGENT_B_KEY,
        {"status": "completed"},
    )
    must(
        status == 200 and isinstance(body, dict) and body.get("status") == "completed",
        "POST /tasks/{task_id}/status completed -> 200 with status completed",
    )

    # 7. Tenant reads the task back: completed.
    status, body = req("GET", f"/tasks/{task_id}", TENANT_KEY)
    must(
        status == 200 and isinstance(body, dict) and body.get("status") == "completed",
        "GET /tasks/{task_id} -> 200 and status completed",
    )

    print("QUICKSTART PASS")


if __name__ == "__main__":
    # Wait briefly for hub.
    for _ in range(30):
        try:
            status, _body = req("GET", "/health", TENANT_KEY)
            if status == 200:
                break
        except Exception:
            pass
        time.sleep(0.2)
    main()
