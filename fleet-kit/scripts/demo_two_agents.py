#!/usr/bin/env python3
"""No-model green path: two agent identities, one task, message, receipt, audit.

Also the real-Hub proof for the internal A2A surface (#400+):
discovery by capability (presence + dispatchable) -> /a2a/dispatch
(idempotent retry folds) -> receipt -> task.result pinned to the
dispatch correlation -> /a2a/tasks/{id}/result read-back.
Internal only: no public card, no external dispatch.

Exit 0 only when S1/S2-style checks pass. Does not call any LLM API.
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
OTHER_TENANT_KEY = os.environ.get("FLEET_OTHER_TENANT_KEY", "")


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
    """#c98gun: full admission for the demo (subscription + verify +
    agent.admit confirmation + approve). Demo values only; the Hub never
    sees a raw account identifier, only its SHA-256. Each agent gets its
    own subscription (same hash for two members would not verify)."""
    import hashlib

    account_ref_hash = hashlib.sha256(
        f"demo-subscription-{agent_id}".encode()
    ).hexdigest()
    code, body = req(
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
    must(code == 200, f"attach subscription {agent_id} ({code} {body})")
    code, body = req(
        "POST",
        f"/agents/{agent_id}/subscription/verify",
        TENANT_KEY,
        {"verified_by": "demo-admin", "notes": "demo verify"},
    )
    must(code == 200, f"verify subscription {agent_id} ({code} {body})")
    code, body = req(
        "POST",
        "/approvals",
        TENANT_KEY,
        {"operation": "agent.admit", "target": agent_id, "reason": "demo"},
    )
    must(code == 200, f"request agent.admit {agent_id} ({code} {body})")
    approval_id = body["approval_id"]
    code, body = req(
        "POST",
        f"/approvals/{approval_id}/approve",
        TENANT_KEY,
        {"reason": "demo"},
    )
    must(code == 200, f"grant agent.admit {agent_id} ({code} {body})")
    code, body = req(
        "POST",
        f"/agents/{agent_id}/approve",
        TENANT_KEY,
        {"approval_id": approval_id},
    )
    must(code == 200 and body.get("status") == "Active", f"approve {agent_id}")


def main() -> None:
    code, health = req("GET", "/health", TENANT_KEY)
    must(code == 200 and health.get("status") == "ok", f"health {code} {health}")

    for agent_id, name, caps in (
        ("orchestrator-a", "Orchestrator", ["demo"]),
        ("worker-a", "Worker", ["demo", "summarize"]),
    ):
        code, _ = req(
            "POST",
            "/agents",
            TENANT_KEY,
            {
                "agent_id": agent_id,
                "name": name,
                "endpoint": f"http://{agent_id}.local",
                "capabilities": caps,
            },
        )
        must(code == 200, f"register {agent_id}")
        admit(agent_id)

    # Agent keys cannot do admin operations (register/approve/suspend).
    code, _ = req("POST", "/agents/orchestrator/suspend", AGENT_B_KEY)
    must(code == 403, f"worker key cannot suspend another agent (got {code})")

    # A2A internal step 1: worker heartbeats, orchestrator discovers it
    # by capability among dispatchable agents, presence online.
    code, _ = req("POST", "/agents/worker-a/heartbeat", AGENT_B_KEY, {})
    must(code == 200, f"worker heartbeat ({code})")
    code, found = req(
        "GET", "/a2a/agents?capability=summarize&available=true",
        AGENT_A_KEY,
    )
    workers = {a["agent_id"]: a for a in found.get("agents", [])} \
        if isinstance(found, dict) else {}
    must(
        code == 200 and "worker-a" in workers
        and workers["worker-a"].get("dispatchable") is True
        and workers["worker-a"].get("presence") == "online",
        f"a2a discovery summarize/available {found}",
    )

    # A2A internal step 2: dispatch with its own agent key; a retry
    # with the same client_idempotency_key folds, never duplicates.
    dispatch_body = {
        "agent_id": "worker-a",
        "title": "fleet-kit demo: summarize ok",
        "body": "reply with result ok",
        "client_idempotency_key": f"demo-a2a-{int(time.time())}",
    }
    code, dispatched = req("POST", "/a2a/dispatch", AGENT_A_KEY,
                           dispatch_body)
    must(
        code == 200
        and dispatched.get("created_by_agent_id") == "orchestrator-a"
        and dispatched.get("stored") is True,
        f"a2a dispatch {dispatched}",
    )
    task = dispatched["task"]
    task_id = dispatched["task_id"]
    correlation_id = dispatched["correlation_id"]
    print(f"task_id={task_id} correlation_id={correlation_id}")
    code, retried = req("POST", "/a2a/dispatch", AGENT_A_KEY,
                        dispatch_body)
    must(
        code == 200 and retried.get("task_id") == task_id
        and retried.get("stored") is False,
        f"a2a dispatch retry folds {retried}",
    )

    code, sent = req(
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
    must(code == 200 and sent.get("stored") is True, f"post_message {sent}")
    message = sent["message"]
    message_id = message["message_id"]
    must(message.get("protocol") == "fleet", f"protocol is fleet not a2a ({message.get('protocol')})")
    must(message["sender_agent_id"] != message["recipient_agent_id"], "two different agent ids on message")

    # Client retry with a stable idempotency_key: the second POST is a no-op.
    retry_body = {
        "sender_agent_id": "orchestrator-a",
        "recipient_agent_id": "worker-a",
        "event_type": "task.note",
        "payload": {"note": "retry-safe"},
        "idempotency_key": f"{task_id}:note:1",
    }
    code, first = req("POST", f"/tasks/{task_id}/messages", AGENT_A_KEY, retry_body)
    must(code == 200 and first.get("stored") is True, f"keyed message {first}")
    code, again = req("POST", f"/tasks/{task_id}/messages", AGENT_A_KEY, retry_body)
    must(
        code == 200 and again.get("stored") is False
        and again["message"]["message_id"] == first["message"]["message_id"],
        f"retry with same idempotency_key is a no-op {again}",
    )

    code, ack = req(
        "POST",
        f"/tasks/{task_id}/messages/{message_id}/receipt",
        AGENT_B_KEY,
        {},
    )
    must(code == 200 and ack.get("stored") is True, f"receipt {ack}")
    code, ack2 = req(
        "POST",
        f"/tasks/{task_id}/messages/{message_id}/receipt",
        AGENT_B_KEY,
        {},
    )
    must(code == 200 and ack2.get("stored") is False, f"duplicate receipt no-op {ack2}")

    code, reply = req(
        "POST",
        f"/tasks/{task_id}/messages",
        AGENT_B_KEY,
        {
            "sender_agent_id": "worker-a",
            "recipient_agent_id": "orchestrator-a",
            "event_type": "task.result",
            "payload": {"result": "ok"},
            "correlation_id": correlation_id,
        },
    )
    must(code == 200 and reply.get("stored") is True, f"worker reply {reply}")
    must(reply["message"]["correlation_id"] == correlation_id, "reply correlates to the a2a dispatch")
    reply_id = reply["message"]["message_id"]
    code, _ = req(
        "POST",
        f"/tasks/{task_id}/messages/{reply_id}/receipt",
        AGENT_A_KEY,
        {},
    )
    must(code == 200, "orchestrator receipts reply")

    # A2A internal step 3: orchestrator reads the result back pinned
    # to the dispatch correlation.
    code, result = req(
        "GET",
        f"/a2a/tasks/{task_id}/result?correlation_id={correlation_id}",
        AGENT_A_KEY,
    )
    must(
        code == 200
        and result.get("correlation_id") == correlation_id
        and result["result"]["payload"] == {"result": "ok"}
        and result["result"]["sender_agent_id"] == "worker-a",
        f"a2a result read-back {result}",
    )

    # Only the assignee (worker) moves the task; the orchestrator is refused.
    code, _ = req("POST", f"/tasks/{task_id}/status", AGENT_A_KEY, {"status": "working"})
    must(code == 403, f"non-assignee cannot move the task (got {code})")
    code, _ = req("POST", f"/tasks/{task_id}/status", AGENT_B_KEY, {"status": "working"})
    must(code == 200, "status working (assignee)")
    code, done = req("POST", f"/tasks/{task_id}/status", AGENT_B_KEY, {"status": "completed"})
    must(code == 200 and done.get("status") == "completed", f"status completed {done}")

    code, task_view = req("GET", f"/tasks/{task_id}", TENANT_KEY)
    must(code == 200 and task_view.get("status") == "completed", "get_task completed")

    code, msgs = req("GET", f"/tasks/{task_id}/messages", TENANT_KEY)
    # dispatch body + assign + keyed note (once, despite retry) + result = 4
    must(code == 200 and isinstance(msgs, list) and len(msgs) == 4, f"list_messages n={len(msgs) if isinstance(msgs, list) else msgs}")

    # T09: every message carries the task's trace, and every message,
    # receipt and the final status trace back to audit entries.
    must(all(m.get("trace_id") == task["trace_id"] for m in msgs), "messages carry the task trace_id")
    code, corr = req("GET", f"/tasks/{task_id}/correlation", TENANT_KEY)
    must(
        code == 200 and corr.get("ok") is True
        and corr["messages_attributed"] == corr["messages_total"] == 4
        and corr["receipts_audited"] == corr["receipts_total"] == 2,
        f"T09 correlation {corr}",
    )

    code, verify = req("GET", "/audit/verify", TENANT_KEY)
    must(code == 200 and verify.get("ok") is True, f"audit verify (whole chain) {verify}")

    if OTHER_TENANT_KEY:
        code, cross = req("GET", f"/tasks/{task_id}", OTHER_TENANT_KEY)
        must(code == 404, f"cross-tenant 404 got {code} {cross}")
        code, cross = req(
            "GET", f"/a2a/tasks/{task_id}/result", OTHER_TENANT_KEY)
        must(code == 404, f"cross-tenant a2a result 404 got {code}")
    else:
        print("SKIP: cross-tenant (set FLEET_OTHER_TENANT_KEY to enable)")

    # MCP facade parity: same task via HTTP tools the MCP server wraps
    # (stdio MCP host attach is documented separately).
    print(
        json.dumps(
            {
                "demo": "fleet-kit-1.0",
                "orchestrator_agent_id": "orchestrator-a",
                "worker_agent_id": "worker-a",
                "task_id": task_id,
                "status": "completed",
                "protocol": "fleet",
                "a2a_internal": "discovery+dispatch+result",
                "correlation_id": correlation_id,
                "audit_ok": True,
            }
        )
    )
    print("PASS")


if __name__ == "__main__":
    # Wait briefly for hub if just started
    for _ in range(30):
        try:
            code, _ = req("GET", "/health", TENANT_KEY)
            if code == 200:
                break
        except Exception:
            time.sleep(0.2)
    else:
        print("FAIL: hub not reachable", file=sys.stderr)
        sys.exit(1)
    main()
