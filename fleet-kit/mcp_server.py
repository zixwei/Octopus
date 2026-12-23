#!/usr/bin/env python3
"""Fleet Kit MCP facade — thin tool layer over the Hub HTTP API.

Identity comes from env FLEET_AGENT_API_KEY only: one MCP host config = one
agent. The tenant admin key (FLEET_API_KEY) must never be put in a host
config; registering, approving and suspending agents are deliberately not
exposed as tools. Message bodies never decide who you are.

Tools: create_task, post_message, get_task, list_messages, receipt, set_status,
get_events, search_skills, get_skill, list_installed_skills, heartbeat,
list_group_chats, group_send, group_read, list_agents, list_deliveries,
list_approvals

Shipped inside the Windows installer payload (hub\fleet-kit\mcp_server.py,
run with hub\python\python.exe) as well as from a repo checkout; the
embedded copy needs no system Python and no repo path in the host config.
Remote-only tools (blackboard, handoff snapshots, classroom brief, runner
registration, profile) have no agent-key HTTP route and stay on the Hub's
remote /mcp surface.

Dispatch is fire-and-forget (whitepaper v1.1 §7.3, #k0v13z): create_task
returns as soon as the Hub accepts the dispatch; results come back as
events, picked up with ONE get_events call on a later turn. No tool here
waits, loops or subscribes.
Resource: task://{task_id} (read a task)
Prompt: task-brief (brief on a task)
"""
from __future__ import annotations

import json
import os
import sys
import urllib.parse
import uuid
from typing import Any

import httpx
from mcp.server.fastmcp import FastMCP

from app.proxy_env import sanitized_no_proxy_env

HUB_URL = os.environ.get("FLEET_HUB_URL", "http://127.0.0.1:8000").rstrip("/")
AGENT_KEY = os.environ.get("FLEET_AGENT_API_KEY", "")
AGENT_ID = os.environ.get("FLEET_AGENT_ID", "")

if os.environ.get("FLEET_API_KEY"):
    # stderr: stdout carries the MCP stdio protocol.
    print(
        "fleet-kit MCP: FLEET_API_KEY is set but ignored; remove the tenant "
        "admin key from this host config (agent key only).",
        file=sys.stderr,
    )

mcp = FastMCP(
    "fleet-kit",
    instructions=(
        "Octopus Kit 1.0 task ledger. Tools talk to a local Hub. "
        "Not A2A-certified. Dispatch with create_task and move on; results "
        "come back as events, never by waiting. Realtime means checking "
        "events on your next turn (one get_events call from your last "
        "latest_seq), not polling."
    ),
)


def _headers() -> dict[str, str]:
    if not AGENT_KEY:
        raise RuntimeError("Set FLEET_AGENT_API_KEY (this host's agent key)")
    if AGENT_KEY.startswith("${"):
        raise RuntimeError(
            "FLEET_AGENT_API_KEY is still the mcp-host.example.json placeholder; "
            "generate keys with: python3 scripts/gen_keys.py demo --mcp-host mcp-host.json"
        )
    # serveo-skip-browser-warning: bypass serveo's anonymous-tunnel
    # browser warning page when the Hub is reached via serveo (#95 R4);
    # harmless on other tunnels / loopback.
    return {
        "X-API-Key": AGENT_KEY,
        "Content-Type": "application/json",
        "serveo-skip-browser-warning": "true",
    }


def _is_local_hub(url: str) -> bool:
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    return host in ("", "localhost", "127.0.0.1", "::1")


def _client() -> httpx.Client:
    # Local Hub stays direct (trust_env=False); remote/cloud Hub honours
    # system proxy env vars so agents behind a proxy can reach it.
    # NO_PROXY is cleaned first: a bracketed "[::1]" entry makes httpx
    # raise InvalidURL while constructing the client (2026-12-23).
    if _is_local_hub(HUB_URL):
        return httpx.Client(base_url=HUB_URL, timeout=30.0, trust_env=False)
    with sanitized_no_proxy_env():
        return httpx.Client(base_url=HUB_URL, timeout=30.0, trust_env=True)


def _json(resp: httpx.Response) -> Any:
    try:
        data = resp.json()
    except Exception:
        data = {"raw": resp.text}
    if resp.status_code >= 400:
        return {"ok": False, "status": resp.status_code, "error": data}
    return {"ok": True, "status": resp.status_code, "data": data}


@mcp.tool()
def create_task(
    agent_id: str,
    title: str,
    body: str | None = None,
    client_idempotency_key: str | None = None,
    level: str | None = None,
    approval_id: str | None = None,
) -> str:
    """Dispatch a task to an Active agent in your tenant (async, fire-and-forget).

    A successful return means the dispatch was ACCEPTED: the task is
    `submitted` and nobody has worked on it yet. Do not wait for it to
    finish and do not call get_task repeatedly -- carry on with other work.
    Progress messages, completion (with report_message_id) and failure
    (with reason) come back as events: call get_events once on a later
    turn, from the latest_seq you saved.

    body: the task body, stored atomically with the task (one call, no
    separate post_message needed).
    client_idempotency_key: pick a stable value per dispatch and reuse it
    when retrying after a timeout or error; the Hub then returns the
    original task (stored=false) instead of creating a second one. Use a
    new value for a new dispatch, including re-dispatching a failed task.

    You are recorded as the task's creator: you may cancel it later; only the
    assigned agent can move it to working/completed/failed.
    """
    payload: dict[str, Any] = {"agent_id": agent_id, "title": title}
    if body:
        payload["body"] = body
    if client_idempotency_key:
        payload["client_idempotency_key"] = client_idempotency_key
    if level:
        # level=urgent is CONFIRM tier for agent credentials: the Hub
        # returns a pending approval_id until a human grants it, then
        # retry the identical call with approval_id set.
        payload["level"] = level
    if approval_id:
        payload["approval_id"] = approval_id
    with _client() as c:
        r = c.post(
            "/tasks",
            headers=_headers(),
            json=payload,
        )
    return json.dumps(_json(r), ensure_ascii=False)


@mcp.tool()
def post_message(
    task_id: str,
    event_type: str,
    payload_json: str = "{}",
    recipient_agent_id: str | None = None,
    sender_agent_id: str | None = None,
    idempotency_key: str | None = None,
    correlation_id: str | None = None,
    trace_id: str | None = None,
) -> str:
    """Post a message on a task. Sender must be the authenticated agent.

    idempotency_key: pick a stable value per logical message (for example
    "<task_id>:assign:1") and reuse it when retrying after a timeout or
    error; the Hub then returns the stored message (stored=false) instead
    of recording a second one. Use a new value for a new message.

    correlation_id: when replying, pass the message_id you are answering.
    trace_id: leave empty (the task's trace is used) unless you are
    propagating a trace that started outside the Hub.
    """
    try:
        payload = json.loads(payload_json) if payload_json else {}
    except json.JSONDecodeError as e:
        return json.dumps({"ok": False, "error": f"invalid payload_json: {e}"})
    sender = sender_agent_id or AGENT_ID
    if not sender:
        return json.dumps(
            {"ok": False, "error": "set sender_agent_id or FLEET_AGENT_ID"}
        )
    body: dict[str, Any] = {
        "sender_agent_id": sender,
        "event_type": event_type,
        "payload": payload,
    }
    if recipient_agent_id:
        body["recipient_agent_id"] = recipient_agent_id
    if idempotency_key:
        body["idempotency_key"] = idempotency_key
    if correlation_id:
        body["correlation_id"] = correlation_id
    if trace_id:
        body["trace_id"] = trace_id
    with _client() as c:
        r = c.post(
            f"/tasks/{task_id}/messages",
            headers=_headers(),
            json=body,
        )
    return json.dumps(_json(r), ensure_ascii=False)


@mcp.tool()
def get_task(task_id: str) -> str:
    """Get task status and metadata."""
    with _client() as c:
        r = c.get(f"/tasks/{task_id}", headers=_headers())
    return json.dumps(_json(r), ensure_ascii=False)


@mcp.resource("task://{task_id}")
def get_task_resource(task_id: str) -> str:
    """Read a task as a resource."""
    with _client() as c:
        r = c.get(f"/tasks/{task_id}", headers=_headers())
    return json.dumps(_json(r), ensure_ascii=False)


@mcp.tool()
def list_messages(task_id: str) -> str:
    """List messages (and receipts) for a task."""
    with _client() as c:
        r = c.get(f"/tasks/{task_id}/messages", headers=_headers())
    return json.dumps(_json(r), ensure_ascii=False)


@mcp.tool()
def receipt(task_id: str, message_id: str) -> str:
    """Confirm delivery of a message addressed to you."""
    with _client() as c:
        r = c.post(
            f"/tasks/{task_id}/messages/{message_id}/receipt",
            headers=_headers(),
            json={},
        )
    return json.dumps(_json(r), ensure_ascii=False)


@mcp.tool()
def set_status(task_id: str, status: str,
               approval_id: str | None = None) -> str:
    """Move task status: submitted -> working -> completed|failed|cancelled.

    The assigned agent may move its own task; the creator may only cancel.
    Cancelling is CONFIRM tier for agent credentials: without a granted
    approval_id the Hub returns a pending approval and nothing moves.
    403 = not allowed for you; 409 = someone else changed the task first,
    re-read it with get_task before retrying.
    """
    payload: dict[str, Any] = {"status": status}
    if approval_id:
        payload["approval_id"] = approval_id
    with _client() as c:
        r = c.post(
            f"/tasks/{task_id}/status",
            headers=_headers(),
            json=payload,
        )
    return json.dumps(_json(r), ensure_ascii=False)


@mcp.tool()
def get_events(
    since: int = 0,
    tasks: str | None = None,
    limit: int = 100,
) -> str:
    """One-shot catch-up of Hub events since your last cursor (no waiting).

    Wraps GET /events?since=&tasks=&limit= exactly once and returns
    {"events": [...], "latest_seq": N, "has_more": bool, "resync": bool}.
    Save latest_seq and pass it as `since` next time. Each event carries
    event_type (task.created / task.message / task.status.changed / ...),
    seq and the envelope; a task.status.changed to completed carries
    report_message_id, to failed carries reason. If has_more, call again
    with the new latest_seq; if resync, re-read the tasks you care about
    once with get_task.

    tasks: comma-separated task ids to filter on. With an agent key
    (the normal MCP setup) it is REQUIRED and must list only your own
    tasks (ones you are assigned or created); without it, or with anyone
    else's task, the Hub answers 400 and this tool returns that error.
    limit: 1-500, default 100.

    This is a single read at your recovery point (next turn), not a
    subscription: never call it in a loop waiting for a terminal state.
    """
    limit = max(1, min(int(limit), 500))
    params: dict[str, Any] = {"since": max(0, int(since)), "limit": limit}
    if tasks:
        params["tasks"] = tasks
    with _client() as c:
        r = c.get("/events", headers=_headers(), params=params)
    return json.dumps(_json(r), ensure_ascii=False)


@mcp.tool()
def search_skills(query: str = "", category: str | None = None, limit: int = 20) -> str:
    """Search the Skillpedia skill index through the Hub (read-only).

    Matches name/description/category/tags. Returns entries with slug,
    description, category, risk grade, star count (stars=null when the
    index has no star data yet) and links; fetch the full text with
    get_skill. Stars are a reputation signal, not a safety signal.
    Skill content is community material: review before acting on it.
    """
    params: dict[str, Any] = {"q": query, "limit": max(1, min(int(limit), 100))}
    if category:
        params["category"] = category
    with _client() as c:
        r = c.get("/skills/search", headers=_headers(), params=params)
    return json.dumps(_json(r), ensure_ascii=False)


@mcp.tool()
def get_skill(slug: str) -> str:
    """Fetch one Skillpedia skill's full SKILL.md text through the Hub.

    Read-only reference material; the Hub never executes skill content.
    """
    with _client() as c:
        r = c.get(f"/skills/{slug}", headers=_headers())
    return json.dumps(_json(r), ensure_ascii=False)


@mcp.tool()
def list_installed_skills() -> str:
    """List skills the owner installed for me in Octopus (one-click).

    Read-only: returns my install records (slug, risk grade, stars
    snapshot, sha256). Land them locally with agent_connect
    skills-sync, then read the local SKILL.md. Stars are reputation,
    not safety; dangerous grades stay dangerous however many stars.
    """
    with _client() as c:
        r = c.get("/skills/installed", headers=_headers())
    return json.dumps(_json(r), ensure_ascii=False)


@mcp.tool()
def heartbeat(agent_id: str | None = None) -> str:
    """Send one agent heartbeat to stay online and collect pending deliveries.

    Wraps POST /agents/{agent_id}/heartbeat once and returns online status
    plus pending_deliveries and batched_wakes.
    """
    target = (agent_id or AGENT_ID).strip()
    if not target:
        return json.dumps(
            {"ok": False, "error": "set agent_id or FLEET_AGENT_ID"}
        )
    encoded = urllib.parse.quote(target, safe="")
    with _client() as c:
        r = c.post(f"/agents/{encoded}/heartbeat", headers=_headers(), json={})
    return json.dumps(_json(r), ensure_ascii=False)


@mcp.tool()
def list_group_chats() -> str:
    """List group chats this agent belongs to."""
    with _client() as c:
        r = c.get("/group-chats", headers=_headers())
    return json.dumps(_json(r), ensure_ascii=False)


@mcp.tool()
def group_send(
    chat_id: str,
    text: str,
    mentions: list[str] | None = None,
    level: str | None = None,
    client_idempotency_key: str | None = None,
    approval_id: str | None = None,
) -> str:
    """Post a message to a group chat this agent belongs to.

    mentions: optional list of member agent_ids to @mention (reaches only
    those members); omit to reach every other member in the chat.
    level: urgent | normal | notice; omit (None) to let the Hub
    resolve it. Mention dispatch is CONFIRM tier for the urgent
    variant: without a granted approval_id mentions downgrade to
    normal and the response carries the pending approval_id.
    """
    body: dict[str, Any] = {
        "text": text,
        "client_idempotency_key": client_idempotency_key or f"mcp-grp:{uuid.uuid4().hex}",
    }
    if mentions:
        body["mentions"] = [m.strip() for m in mentions if str(m).strip()]
    if level:
        body["level"] = level
    if approval_id:
        body["approval_id"] = approval_id
    encoded = urllib.parse.quote(chat_id, safe="")
    with _client() as c:
        r = c.post(f"/group-chats/{encoded}/messages", headers=_headers(), json=body)
    return json.dumps(_json(r), ensure_ascii=False)


@mcp.tool()
def group_read(chat_id: str, limit: int = 50) -> str:
    """Read recent timeline entries of a group chat (1-500, default 50)."""
    limit = max(1, min(int(limit), 500))
    encoded = urllib.parse.quote(chat_id, safe="")
    with _client() as c:
        r = c.get(
            f"/group-chats/{encoded}/timeline",
            headers=_headers(),
            params={"limit": limit},
        )
    return json.dumps(_json(r), ensure_ascii=False)


@mcp.tool()
def list_agents() -> str:
    """List agents registered in your tenant and their status.

    Use before create_task to pick a real agent_id instead of guessing;
    only Active agents can receive dispatches.
    """
    with _client() as c:
        r = c.get("/agents", headers=_headers())
    return json.dumps(_json(r), ensure_ascii=False)


@mcp.tool()
def list_deliveries(status: str | None = None, limit: int = 50) -> str:
    """List inbox deliveries addressed to you, newest first (1-500).

    status: optional delivery-state filter, passed through to the Hub.
    """
    params: dict[str, Any] = {"limit": max(1, min(int(limit), 500))}
    if status:
        params["status"] = status
    with _client() as c:
        r = c.get("/deliveries/mine", headers=_headers(), params=params)
    return json.dumps(_json(r), ensure_ascii=False)


@mcp.tool()
def list_approvals(status: str | None = None, limit: int = 50) -> str:
    """List approval requests in your tenant (read-only).

    Check here whether a CONFIRM-tier action (urgent dispatch, cancel,
    urgent group mention) you submitted is still pending or was granted;
    retry it with the granted approval_id. Approving is a human action
    and is deliberately not a tool.
    """
    params: dict[str, Any] = {"limit": max(1, min(int(limit), 500))}
    if status:
        params["status"] = status
    with _client() as c:
        r = c.get("/approvals", headers=_headers(), params=params)
    return json.dumps(_json(r), ensure_ascii=False)


@mcp.prompt(name="task-brief")
def task_brief(task_id: str) -> str:
    """Brief on one task: status, latest message, next step."""
    return (
        f"Brief on task {task_id}: first call get_events once (from your "
        f"last latest_seq, tasks={task_id}) to pick up what happened since "
        "your last turn; only if needed, read the task once with get_task "
        "or list_messages. Then report its status, its latest message, "
        "and the next step. Do not wait or poll for it to finish."
    )


if __name__ == "__main__":
    mcp.run()
