#!/usr/bin/env python3
"""Buildathon 12-17 demo: dispatch timeline end to end (#b9f7g0).

Walks one fleet task through the full chain the timeline page draws --
dispatch -> claim (the claim is the ACK) -> lease -> heartbeat history
(working -> blocked -> working) -> snapshot -> deliver -> review
accept -> audit/cost summaries -- and asserts the timeline read model
at every checkpoint, printing the narration a presenter reads aloud.

Run against a fresh demo Hub (same env contract as demo_two_agents.py):

    FLEET_HUB_URL=http://127.0.0.1:8765 \
    FLEET_API_KEY=... FLEET_AGENT_A_KEY=... FLEET_AGENT_B_KEY=... \
    python3 scripts/demo_timeline.py

Agent A key plays the reviewer (orchestrator), agent B key the
executor (worker). Exit 0 only when every checkpoint passes. Router
events (skill_search/skill_selected/...) are written by the router
core in-process; until that integration lands this demo honestly
shows the no_router_events gap instead of faking router rows.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import urllib.error
import urllib.request
from urllib.parse import quote

HUB = os.environ.get("FLEET_HUB_URL", "http://127.0.0.1:8000").rstrip("/")
TENANT_KEY = os.environ["FLEET_API_KEY"]
REVIEWER_KEY = os.environ["FLEET_AGENT_A_KEY"]
WORKER_KEY = os.environ["FLEET_AGENT_B_KEY"]
TASK_ID = os.environ.get("FLEET_DEMO_TASK_ID", "T-DEMO-1217")


def req(method: str, path: str, key: str,
        body: dict | None = None) -> tuple[int, dict | list | str]:
    data = None if body is None else json.dumps(body).encode()
    r = urllib.request.Request(
        f"{HUB}{path}", data=data, method=method,
        headers={"X-API-Key": key, "Content-Type": "application/json"})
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


def checkpoint(title: str, tl: dict) -> None:
    print(f"\n== {title} ==")
    for e in tl["entries"]:
        print(f"  [{e['at']}] {e['label']} ({e['event_type']})"
              f"{' by ' + e['actor'] if e['actor'] else ''}")
    lease = tl["lease"]
    print(f"  lease: holder={lease['holder']} attempt="
          f"{lease['current_attempt']} state={lease['lease_state']}")
    print(f"  heartbeat_history: {len(tl['heartbeat_history'])} beats; "
          f"gaps={tl['gaps']}")


def timeline() -> dict:
    code, tl = req("GET", f"/fleet/tasks/{TASK_ID}/timeline", TENANT_KEY)
    must(code == 200, f"GET timeline ({code} {tl})")
    return tl


def admit(agent_id: str) -> None:
    """Same admission walk as demo_two_agents.py (demo values only)."""
    account_ref_hash = hashlib.sha256(
        f"demo-subscription-{agent_id}".encode()).hexdigest()
    code, body = req("POST", f"/agents/{agent_id}/subscription", TENANT_KEY, {
        "vendor": "muse", "plan_label": "Muse Pro",
        "account_ref_hash": account_ref_hash,
        "reference": "demo-receipt-001",
        "expires_at": "2030-01-01T00:00:00Z", "notes": "demo"})
    must(code == 200, f"attach subscription {agent_id} ({code} {body})")
    code, body = req("POST", f"/agents/{agent_id}/subscription/verify",
                     TENANT_KEY, {"verified_by": "demo-admin",
                                  "notes": "demo verify"})
    must(code == 200, f"verify subscription {agent_id} ({code} {body})")
    code, body = req("POST", "/approvals", TENANT_KEY,
                     {"operation": "agent.admit", "target": agent_id,
                      "reason": "demo"})
    must(code == 200, f"request agent.admit {agent_id} ({code} {body})")
    approval_id = body["approval_id"]
    code, body = req("POST", f"/approvals/{approval_id}/approve",
                     TENANT_KEY, {"reason": "demo"})
    must(code == 200, f"grant agent.admit {agent_id} ({code} {body})")
    code, body = req("POST", f"/agents/{agent_id}/approve", TENANT_KEY,
                     {"approval_id": approval_id})
    must(code == 200 and body.get("status") == "Active",
         f"approve {agent_id}")


def att(attempt_id: str, action: str) -> str:
    return f"/fleet/attempts/{quote(attempt_id, safe='')}/{action}"


def main() -> None:
    code, health = req("GET", "/health", TENANT_KEY)
    must(code == 200 and health.get("status") == "ok",
         f"health {code} {health}")

    for agent_id, name in (("orchestrator-a", "Orchestrator"),
                           ("worker-a", "Worker")):
        code, _ = req("POST", "/agents", TENANT_KEY, {
            "agent_id": agent_id, "name": name,
            "endpoint": f"http://{agent_id}.local",
            "capabilities": ["demo"]})
        must(code == 200, f"register {agent_id}")
        admit(agent_id)

    # 1. Dispatch: tenant creates the fleet task for the worker.
    code, body = req("POST", "/fleet/tasks", TENANT_KEY, {
        "task_id": TASK_ID, "title": "Buildathon demo: timeline walk",
        "reviewer": "orchestrator-a", "assignee": "worker-a"})
    must(code == 200, f"dispatch {TASK_ID} ({code} {body})")
    tl = timeline()
    checkpoint("1. dispatched (delivery pending ACK)", tl)
    must(tl["ack_summary"]["pending"] >= 1, "dispatch delivery pending")
    must(tl["heartbeat_history"] == [], "no beats before claim")

    # 2. Claim = ACK + lease + first heartbeat beat.
    code, body = req("POST", f"/fleet/tasks/{TASK_ID}/claim", WORKER_KEY,
                     {"lease_minutes": 240})
    must(code == 200, f"claim ({code} {body})")
    attempt = body["attempt_id"]
    tl = timeline()
    checkpoint("2. claimed: ACK landed, lease active, first beat", tl)
    must(tl["ack_summary"]["acked"] >= 1, "claim ACKed the dispatch")
    must(tl["lease"]["holder"] == "worker-a"
         and tl["lease"]["lease_state"] == "active", "lease active")
    must([b["progress"] for b in tl["heartbeat_history"]] == ["claimed"],
         "claim beat in history")
    must("heartbeat_history_missing" not in tl["gaps"],
         "history gap gone once beats exist")
    latency = tl["ack_summary"]["first_ack_latency_seconds"]
    print(f"  first ACK latency: {latency}s")

    # 3. Heartbeats: working -> blocked -> working (lease renews).
    for status, progress in (("working", "building the timeline view"),
                             ("blocked", "waiting on a review slot"),
                             ("working", "resumed after the slot opened")):
        code, body = req("POST", "/fleet/heartbeat", WORKER_KEY, {
            "status": status, "attempt_id": attempt,
            "progress": progress})
        must(code == 200, f"heartbeat {status} ({code} {body})")
    code, body = req("POST", att(attempt, "snapshot"), WORKER_KEY, {
        "goal": "show the dispatch chain live",
        "acceptance": ["timeline draws every step"],
        "done": ["claim", "heartbeats"],
        "next_steps": ["deliver", "review"]})
    must(code == 200, f"snapshot ({code} {body})")
    tl = timeline()
    checkpoint("3. heartbeat history: working/blocked/working", tl)
    must([b["status"] for b in tl["heartbeat_history"]] == [
        "working", "working", "blocked", "working"], "beat sequence")
    kinds = [e["event_type"] for e in tl["entries"]]
    must(kinds.count("heartbeat") == 4, "beats merged into the flow")
    must(tl["result"]["snapshot"]["goal"] == "show the dispatch chain live",
         "snapshot on the timeline")

    # 4. Deliver with a self-reported cost row, then reviewer accepts.
    code, body = req("POST", att(attempt, "deliver"), WORKER_KEY, {
        "output_ref": "demo-output-1217", "cost_cents": 120,
        "model": "demo-model"})
    must(code == 200, f"deliver ({code} {body})")
    tl = timeline()
    checkpoint("4. delivered: result + cost on the timeline", tl)
    must(tl["result"]["event_type"] == "delivered", "result delivered")
    must(tl["heartbeat_history"][-1]["status"] == "done", "DONE beat")
    must(tl["cost_summary"]["total_cents"] == 120, "cost row merged")

    code, body = req("POST", f"/fleet/tasks/{TASK_ID}/review",
                     REVIEWER_KEY, {"accept": True, "note": "demo ok"})
    must(code == 200, f"review accept ({code} {body})")
    tl = timeline()
    checkpoint("5. accepted: audit chain closes the story", tl)
    must(tl["result"]["event_type"] == "accepted", "result accepted")
    must(tl["result"]["status"] == "done", "task done")
    must(tl["audit_summary"]["count"] > 0
         and tl["audit_summary"]["latest_hash"], "audit summary present")
    must("heartbeat_history_missing" not in tl["gaps"],
         "no history gap at the end")
    if "no_router_events" in tl["gaps"]:
        print("  note: router events not integrated yet "
              "(no_router_events gap is the honest state)")

    # 6. Result + audit page (12-18 slice): same task, audit read model.
    code, page = req("GET", f"/fleet/tasks/{TASK_ID}/audit-page", TENANT_KEY)
    must(code == 200, f"GET audit-page ({code} {page})")
    print("\n== 6. audit page: chain verdict + attempts + export ==")
    print(f"  chain ok: {page['chain']['ok']} "
          f"(scope {page['chain']['scope']}, "
          f"entries {page['chain']['task_entry_count']}, "
          f"hashes all-ok: {page['chain']['entries_hash_ok']})")
    print(f"  attempts: {[a['attempt_id'] for a in page['attempts']]}")
    print(f"  deliveries acked: {page['deliveries']['acked']}"
          f"/{page['deliveries']['total']}")
    print(f"  costs: {page['costs']['total_cents']} cents, "
          f"tiers: {[(t['tier'], t['total_cents'], t['verified']) for t in page['costs']['tiers'] if t['count']]}")
    print(f"  nexus: {page['nexus']} (coupon pending is the honest state)")
    must(page["chain"]["ok"] is True, "audit chain intact")
    must(page["chain"]["entries_hash_ok"] is True,
         "task audit entries re-hash clean")
    must(page["attempts"] and page["attempts"][0]["attempt_id"] == attempt,
         "attempt on the audit page")
    must(page["deliveries"]["acked"] >= 1, "ACK end state on the page")
    must(page["costs"]["total_cents"] == 120, "cost detail on the page")
    must("Audit chain: OK" in page["export_text"],
         "export text carries the verdict")
    must("nexus_not_configured" in page["gaps"],
         "nexus gap is honest until the coupon lands")

    print("\nDEMO PASS: dispatch -> claim/ACK -> lease -> heartbeat "
          "history -> deliver -> accept -> audit page, one chain.")


if __name__ == "__main__":
    main()
