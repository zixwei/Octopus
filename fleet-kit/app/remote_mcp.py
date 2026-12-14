"""Native Remote MCP endpoint (P1): Streamable HTTP at POST /mcp.

Stateless JSON-RPC 2.0 transport so any remote MCP client (Antigravity,
Gemini CLI, cloud clients) can connect with just a URL + agent key:

    POST https://<hub>/mcp
    Authorization: Bearer <agent key>      (or X-API-Key: <agent key>)

Identity is the agent credential only, exactly like the local stdio
facade (mcp_server.py): tenant/admin keys are refused, and the acting
agent is derived from the credential, never from tool arguments.
Tools dispatch through the Hub's own HTTP routes in-process (ASGI), so
every existing authorization/validation rule applies unchanged; this
module adds no new authority.

Supported methods: initialize, ping, tools/list, tools/call,
resources/list, resources/read (task://{task_id}), prompts/list,
prompts/get (task-brief), notifications/* (202, no body).
GET/DELETE return 405 (stateless: no server-initiated stream, no
session to terminate), per the Streamable HTTP transport spec.
"""
from __future__ import annotations

import json
import urllib.parse
import uuid
from typing import Any

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from app.identity import require_agent_auth

router = APIRouter()

_hub_app = None  # set by app.main via bind_hub_app()


def bind_hub_app(app) -> None:
    global _hub_app
    _hub_app = app


SUPPORTED_PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")
DEFAULT_PROTOCOL = "2025-03-26"

INSTRUCTIONS = (
    "Octopus Hub remote MCP. Dispatch with create_task and move on; "
    "results come back as events, never by waiting. Realtime means "
    "checking events on your next turn (one get_events call from your "
    "last latest_seq), not polling."
)


def _schema(properties: dict, required: list[str] | None = None) -> dict:
    return {
        "type": "object",
        "properties": properties,
        "required": required or [],
        "additionalProperties": False,
    }


_S = {"type": "string"}
_I = {"type": "integer"}

TOOLS: list[dict[str, Any]] = [
    {
        "name": "create_task",
        "description": "Dispatch a task to an Active agent in your tenant (async, fire-and-forget). Returns when accepted; results come back as events via get_events.",
        "inputSchema": _schema(
            {"agent_id": _S, "title": _S, "body": _S, "client_idempotency_key": _S},
            ["agent_id", "title"],
        ),
    },
    {
        "name": "post_message",
        "description": "Post a message on a task. Sender is the authenticated agent.",
        "inputSchema": _schema(
            {
                "task_id": _S, "event_type": _S, "payload_json": _S,
                "recipient_agent_id": _S, "idempotency_key": _S,
                "correlation_id": _S, "trace_id": _S,
            },
            ["task_id", "event_type"],
        ),
    },
    {
        "name": "get_task",
        "description": "Get task status and metadata.",
        "inputSchema": _schema({"task_id": _S}, ["task_id"]),
    },
    {
        "name": "list_messages",
        "description": "List messages (and receipts) for a task.",
        "inputSchema": _schema({"task_id": _S}, ["task_id"]),
    },
    {
        "name": "receipt",
        "description": "Confirm delivery of a message addressed to you.",
        "inputSchema": _schema({"task_id": _S, "message_id": _S}, ["task_id", "message_id"]),
    },
    {
        "name": "set_status",
        "description": "Move task status: submitted -> working -> completed|failed|cancelled.",
        "inputSchema": _schema({"task_id": _S, "status": _S}, ["task_id", "status"]),
    },
    {
        "name": "get_events",
        "description": "One-shot catch-up of Hub events since your last cursor (no waiting). tasks: comma-separated own task ids (required with an agent key).",
        "inputSchema": _schema({"since": _I, "tasks": _S, "limit": _I}),
    },
    {
        "name": "search_skills",
        "description": "Search the Skillpedia skill index through the Hub (read-only).",
        "inputSchema": _schema({"query": _S, "category": _S, "limit": _I}),
    },
    {
        "name": "get_skill",
        "description": "Fetch one Skillpedia skill's full SKILL.md text through the Hub (read-only).",
        "inputSchema": _schema({"slug": _S}, ["slug"]),
    },
    {
        "name": "heartbeat",
        "description": "Send one agent heartbeat to stay online and collect pending deliveries. Defaults to the authenticated agent.",
        "inputSchema": _schema({"agent_id": _S}),
    },
    {
        "name": "list_group_chats",
        "description": "List group chats this agent belongs to.",
        "inputSchema": _schema({}),
    },
    {
        "name": "group_send",
        "description": "Post a message to a group chat this agent belongs to. mentions: member agent_ids; level: urgent|normal|notice.",
        "inputSchema": _schema(
            {
                "chat_id": _S, "text": _S,
                "mentions": {"type": "array", "items": _S},
                "level": _S, "client_idempotency_key": _S,
            },
            ["chat_id", "text"],
        ),
    },
    {
        "name": "group_read",
        "description": "Read recent timeline entries of a group chat (1-500, default 50).",
        "inputSchema": _schema({"chat_id": _S, "limit": _I}, ["chat_id"]),
    },
]


def _presented_key(request: Request) -> str | None:
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        token = auth[7:].strip()
        if token:
            return token
    return request.headers.get("x-api-key")


def _rpc_error(req_id, code: int, message: str, status: int = 200) -> JSONResponse:
    return JSONResponse(
        {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}},
        status_code=status,
    )


def _rpc_result(req_id, result: Any) -> JSONResponse:
    return JSONResponse({"jsonrpc": "2.0", "id": req_id, "result": result})


def _wrap(resp: httpx.Response) -> dict:
    try:
        data = resp.json()
    except Exception:
        data = {"raw": resp.text}
    if resp.status_code >= 400:
        return {"ok": False, "status": resp.status_code, "error": data}
    return {"ok": True, "status": resp.status_code, "data": data}


async def _call_tool(name: str, args: dict, auth: dict, key: str) -> dict:
    """Dispatch one tool through the Hub's own routes (in-process ASGI)."""
    agent_id = auth["agent_id"]
    headers = {"X-API-Key": key, "Content-Type": "application/json"}
    q = urllib.parse.quote
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=_hub_app),
        base_url="http://hub.internal",
        timeout=30.0,
    ) as c:
        if name == "create_task":
            payload = {"agent_id": args["agent_id"], "title": args["title"]}
            if args.get("body"):
                payload["body"] = args["body"]
            if args.get("client_idempotency_key"):
                payload["client_idempotency_key"] = args["client_idempotency_key"]
            r = await c.post("/tasks", headers=headers, json=payload)
        elif name == "post_message":
            try:
                payload = json.loads(args.get("payload_json") or "{}")
            except json.JSONDecodeError as e:
                return {"ok": False, "error": f"invalid payload_json: {e}"}
            body: dict[str, Any] = {
                "sender_agent_id": agent_id,
                "event_type": args["event_type"],
                "payload": payload,
            }
            for field in ("recipient_agent_id", "idempotency_key", "correlation_id", "trace_id"):
                if args.get(field):
                    body[field] = args[field]
            r = await c.post(f"/tasks/{q(args['task_id'], safe='')}/messages", headers=headers, json=body)
        elif name == "get_task":
            r = await c.get(f"/tasks/{q(args['task_id'], safe='')}", headers=headers)
        elif name == "list_messages":
            r = await c.get(f"/tasks/{q(args['task_id'], safe='')}/messages", headers=headers)
        elif name == "receipt":
            r = await c.post(
                f"/tasks/{q(args['task_id'], safe='')}/messages/{q(args['message_id'], safe='')}/receipt",
                headers=headers, json={},
            )
        elif name == "set_status":
            r = await c.post(
                f"/tasks/{q(args['task_id'], safe='')}/status",
                headers=headers, json={"status": args["status"]},
            )
        elif name == "get_events":
            params: dict[str, Any] = {
                "since": max(0, int(args.get("since") or 0)),
                "limit": max(1, min(int(args.get("limit") or 100), 500)),
            }
            if args.get("tasks"):
                params["tasks"] = args["tasks"]
            r = await c.get("/events", headers=headers, params=params)
        elif name == "search_skills":
            params = {"q": args.get("query") or "", "limit": max(1, min(int(args.get("limit") or 20), 100))}
            if args.get("category"):
                params["category"] = args["category"]
            r = await c.get("/skills/search", headers=headers, params=params)
        elif name == "get_skill":
            r = await c.get(f"/skills/{q(args['slug'], safe='')}", headers=headers)
        elif name == "heartbeat":
            target = (args.get("agent_id") or agent_id).strip()
            r = await c.post(f"/agents/{q(target, safe='')}/heartbeat", headers=headers, json={})
        elif name == "list_group_chats":
            r = await c.get("/group-chats", headers=headers)
        elif name == "group_send":
            body = {
                "text": args["text"],
                "client_idempotency_key": args.get("client_idempotency_key") or f"mcp-grp:{uuid.uuid4().hex}",
            }
            if args.get("mentions"):
                body["mentions"] = [m.strip() for m in args["mentions"] if str(m).strip()]
            if args.get("level"):
                body["level"] = args["level"]
            r = await c.post(f"/group-chats/{q(args['chat_id'], safe='')}/messages", headers=headers, json=body)
        elif name == "group_read":
            r = await c.get(
                f"/group-chats/{q(args['chat_id'], safe='')}/timeline",
                headers=headers,
                params={"limit": max(1, min(int(args.get("limit") or 50), 500))},
            )
        else:
            return {"ok": False, "error": f"unknown tool: {name}"}
    return _wrap(r)


@router.get("/mcp")
@router.delete("/mcp")
def mcp_no_stream():
    # Stateless transport: no server-initiated SSE stream, no session.
    return JSONResponse(
        {"jsonrpc": "2.0", "id": None,
         "error": {"code": -32000, "message": "stateless endpoint: POST only"}},
        status_code=405,
        headers={"Allow": "POST"},
    )


@router.post("/mcp")
async def mcp_endpoint(request: Request):
    key = _presented_key(request)
    # Agent credential only; tenant/admin keys refused (same rule as the
    # local stdio facade). Raises HTTPException 401 on failure.
    auth = require_agent_auth(request, key)

    try:
        payload = await request.json()
    except Exception:
        return _rpc_error(None, -32700, "parse error", status=400)
    if not isinstance(payload, dict) or payload.get("jsonrpc") != "2.0":
        return _rpc_error(None, -32600, "invalid request", status=400)

    method = payload.get("method")
    req_id = payload.get("id")
    params = payload.get("params") or {}

    if req_id is None:
        # Notification (e.g. notifications/initialized): accept, no body.
        return Response(status_code=202)

    if method == "initialize":
        wanted = params.get("protocolVersion")
        version = wanted if wanted in SUPPORTED_PROTOCOLS else DEFAULT_PROTOCOL
        return _rpc_result(req_id, {
            "protocolVersion": version,
            "capabilities": {"tools": {}, "resources": {}, "prompts": {}},
            "serverInfo": {"name": "octopus-hub", "version": "1.0.0-fleet-kit"},
            "instructions": INSTRUCTIONS,
        })
    if method == "ping":
        return _rpc_result(req_id, {})
    if method == "tools/list":
        return _rpc_result(req_id, {"tools": TOOLS})
    if method == "tools/call":
        name = params.get("name") or ""
        args = params.get("arguments") or {}
        if name not in {t["name"] for t in TOOLS}:
            return _rpc_error(req_id, -32602, f"unknown tool: {name}")
        missing = [
            f for f in next(t for t in TOOLS if t["name"] == name)["inputSchema"]["required"]
            if not args.get(f)
        ]
        if missing:
            return _rpc_error(req_id, -32602, f"missing required arguments: {', '.join(missing)}")
        try:
            outcome = await _call_tool(name, args, auth, key)
        except Exception as e:  # tool failure is a result, not a transport error
            outcome = {"ok": False, "error": f"{type(e).__name__}: {e}"}
        return _rpc_result(req_id, {
            "content": [{"type": "text", "text": json.dumps(outcome, ensure_ascii=False)}],
            "isError": not outcome.get("ok", False),
        })
    if method == "resources/list":
        return _rpc_result(req_id, {"resources": []})
    if method == "resources/templates/list":
        return _rpc_result(req_id, {"resourceTemplates": [{
            "uriTemplate": "task://{task_id}",
            "name": "task",
            "description": "Read a task",
            "mimeType": "application/json",
        }]})
    if method == "resources/read":
        uri = params.get("uri") or ""
        if not uri.startswith("task://"):
            return _rpc_error(req_id, -32602, f"unknown resource: {uri}")
        outcome = await _call_tool("get_task", {"task_id": uri[len("task://"):]}, auth, key)
        return _rpc_result(req_id, {"contents": [{
            "uri": uri, "mimeType": "application/json",
            "text": json.dumps(outcome, ensure_ascii=False),
        }]})
    if method == "prompts/list":
        return _rpc_result(req_id, {"prompts": [{
            "name": "task-brief",
            "description": "Brief on one task: status, latest message, next step.",
            "arguments": [{"name": "task_id", "required": True}],
        }]})
    if method == "prompts/get":
        if params.get("name") != "task-brief":
            return _rpc_error(req_id, -32602, f"unknown prompt: {params.get('name')}")
        task_id = (params.get("arguments") or {}).get("task_id", "")
        text = (
            f"Brief on task {task_id}: first call get_events once (from your "
            f"last latest_seq, tasks={task_id}) to pick up what happened since "
            "your last turn; only if needed, read the task once with get_task "
            "or list_messages. Then report its status, its latest message, "
            "and the next step. Do not wait or poll for it to finish."
        )
        return _rpc_result(req_id, {
            "description": "Brief on one task",
            "messages": [{"role": "user", "content": {"type": "text", "text": text}}],
        })
    return _rpc_error(req_id, -32601, f"method not found: {method}")
