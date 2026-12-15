"""Native Remote MCP (Streamable HTTP JSON-RPC 2.0) endpoint for Octopus Hub.

Exposes POST /mcp and GET /mcp directly on the Hub so Antigravity, Gemini CLI,
and cloud agents can connect over Tailscale Funnel HTTPS (or any HTTPS URL)
using only a URL and Bearer/API key -- zero local Python or repo setup needed.

Auth: accepts `Authorization: Bearer <key>` or `X-API-Key: <key>`, delegating
to Octopus's standard `identity.require_api_key` so tenant/agent isolation,
key hashing, and audit boundaries stay identical to REST endpoints.
"""
from datetime import datetime, timezone
import json
import uuid

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import JSONResponse

from app import api_adapter as adapter_service
from app import blackboard as blackboard_service
from app import group_chats as group_chat_service
from app import runners as runner_service
from app import storage as db
from app import wake_notify
from app.identity import require_api_key
from app.messaging.bus import bus
from app import orchestration as orchestrator
from app import registry

router = APIRouter(tags=["remote-mcp"])

PROTOCOL_VERSION = "2025-03-26"
SERVER_INFO = {"name": "octopus-remote-mcp", "version": "1.0.0"}


def _extract_api_key(request: Request) -> str | None:
    x_key = request.headers.get("x-api-key")
    if x_key:
        return x_key.strip()
    auth_hdr = request.headers.get("authorization") or ""
    if auth_hdr.lower().startswith("bearer "):
        return auth_hdr[7:].strip()
    return None


def _authenticate(request: Request) -> dict:
    return require_api_key(request, x_api_key=_extract_api_key(request))


def _require_agent(auth: dict) -> str:
    agent_id = auth.get("agent_id")
    if not agent_id:
        raise HTTPException(
            status_code=403,
            detail="agent credential required for this MCP tool",
        )
    return agent_id


def _s(args: dict, key: str, default: str = "") -> str:
    """String argument or a clean ValueError (never an AttributeError 500)."""
    val = args.get(key)
    if val is None:
        return default
    if not isinstance(val, str):
        raise ValueError(f"{key} must be a string")
    return val.strip()


def _i(args: dict, key: str, default: int) -> int:
    val = args.get(key, default)
    if val is None:
        return default
    if isinstance(val, bool) or not isinstance(val, int):
        raise ValueError(f"{key} must be an integer")
    return val


def _b(args: dict, key: str, default: bool = False) -> bool:
    val = args.get(key, default)
    if val is None:
        return default
    if not isinstance(val, bool):
        raise ValueError(f"{key} must be a boolean")
    return val


def _str_list(args: dict, key: str) -> list[str]:
    val = args.get(key)
    if val is None:
        return []
    if not isinstance(val, list) or not all(isinstance(x, str) for x in val):
        raise ValueError(f"{key} must be a list of strings")
    return [x.strip() for x in val if x.strip()]


def _task_for_caller(tenant_id: str, caller_agent: str | None, task_id: str) -> dict:
    """Tenant-scoped task lookup; an agent credential only sees tasks it
    participates in (assignee or creator), same boundary as REST."""
    task = db.get_task(task_id)
    if not task or task.get("tenant_id") != tenant_id:
        raise ValueError("task not found")
    if caller_agent and caller_agent not in (
        task.get("agent_id"), task.get("created_by_agent_id")
    ):
        raise ValueError("task not found")
    return task


TOOLS_SPEC = [
    {
        "name": "list_agents",
        "description": "List all agents registered in this tenant and their current online status.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "heartbeat",
        "description": "Send a heartbeat for this agent and return pending deliveries count and items.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "send_task",
        "description": "Assign a task to another agent. Returns immediately with task_id.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "agent_id": {"type": "string", "description": "Target agent ID"},
                "title": {"type": "string", "description": "Task title"},
                "body": {"type": "string", "description": "Optional task description/instructions"},
                "level": {"type": "string", "enum": ["normal", "urgent", "notice"], "default": "normal"},
                "acceptance_criteria": {"type": "string", "description": "What counts as done"},
                "parent_task_id": {"type": "string", "description": "Chain dispatch: task this was dispatched from"},
            },
            "required": ["agent_id", "title"],
        },
    },
    {
        "name": "get_task",
        "description": "Fetch full details and message history for a task by task_id.",
        "inputSchema": {
            "type": "object",
            "properties": {"task_id": {"type": "string"}},
            "required": ["task_id"],
        },
    },
    {
        "name": "send_message",
        "description": "Send a message to another agent on a task.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "recipient_agent_id": {"type": "string"},
                "task_id": {"type": "string"},
                "text": {"type": "string"},
                "event_type": {"type": "string", "default": "message"},
            },
            "required": ["recipient_agent_id", "task_id", "text"],
        },
    },
    {
        "name": "reply",
        "description": "Post a reply on a task back to the task sender or console.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task_id": {"type": "string"},
                "text": {"type": "string"},
            },
            "required": ["task_id", "text"],
        },
    },
    {
        "name": "update_task_status",
        "description": "Update a task's status (e.g. 'working' when starting to handle a message, or 'completed'/'failed').",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task_id": {"type": "string"},
                "status": {
                    "type": "string",
                    "enum": ["working", "completed", "failed", "cancelled"],
                },
                "reason": {"type": "string", "default": ""},
            },
            "required": ["task_id", "status"],
        },
    },
    {
        "name": "get_messages",
        "description": "List messages on a task.",
        "inputSchema": {
            "type": "object",
            "properties": {"task_id": {"type": "string"}},
            "required": ["task_id"],
        },
    },
    {
        "name": "get_events",
        "description": "Fetch Hub events after a cursor sequence number (non-blocking).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "after_seq": {"type": "integer", "default": 0},
                "limit": {"type": "integer", "default": 50},
            },
        },
    },
    {
        "name": "list_deliveries",
        "description": "List pending inbox deliveries addressed to this agent.",
        "inputSchema": {
            "type": "object",
            "properties": {"limit": {"type": "integer", "default": 50}},
        },
    },
    {
        "name": "list_approvals",
        "description": "List approval requests in this tenant.",
        "inputSchema": {
            "type": "object",
            "properties": {"status": {"type": "string", "default": "Pending"}},
        },
    },
    {
        "name": "list_group_chats",
        "description": "List group chats this agent belongs to.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "group_send",
        "description": "Send a message to a group chat (supports @mentions and auto-wakes near_realtime members).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "chat_id": {"type": "string"},
                "text": {"type": "string"},
                "mentions": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["chat_id", "text"],
        },
    },
    {
        "name": "group_read",
        "description": "Read recent timeline entries of a group chat.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "chat_id": {"type": "string"},
                "limit": {"type": "integer", "default": 30},
            },
            "required": ["chat_id"],
        },
    },
    {
        "name": "register_runner",
        "description": "Register or switch the active physical device (Mac/Windows/Linux) for this agent and fetch the latest handoff snapshot.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "runner_id": {"type": "string", "description": "Stable device runner ID (auto-generated if omitted)"},
                "device_name": {"type": "string", "description": "Human-friendly device name, e.g. MacBook-Pro"},
                "os_name": {"type": "string", "description": "OS name, e.g. macOS / Windows / Linux"},
                "workspace_path": {"type": "string"},
                "repo": {"type": "string", "description": "Current GitHub repo, e.g. zixwei/Octopus"},
                "branch": {"type": "string", "description": "Current git branch"},
                "commit_sha": {"type": "string", "description": "Current git commit SHA"},
                "takeover": {"type": "boolean", "default": True},
            },
        },
    },
    {
        "name": "save_handoff",
        "description": "Save a structured task handoff snapshot (repo, branch, commit, summary, next_steps) so another device can continue seamlessly.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task_id": {"type": "string"},
                "summary": {"type": "string"},
                "next_steps": {"type": "string"},
                "repo": {"type": "string"},
                "branch": {"type": "string"},
                "commit_sha": {"type": "string"},
                "runner_id": {"type": "string"},
                "device_name": {"type": "string"},
                "artifacts": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["task_id", "summary"],
        },
    },
    {
        "name": "get_handoff",
        "description": "Fetch the latest handoff snapshot for a specific task_id or for this agent across tasks.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task_id": {"type": "string"},
                "limit": {"type": "integer", "default": 5},
            },
        },
    },
    {
        "name": "post_blackboard",
        "description": "Write a shared fact, rule, or @mention notice onto the classroom blackboard visible to all agents.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "content": {"type": "string"},
                "title": {"type": "string"},
                "kind": {"type": "string", "enum": ["fact", "task_notice", "rule", "handoff_note"], "default": "fact"},
                "mentions": {"type": "array", "items": {"type": "string"}},
                "pinned": {"type": "boolean", "default": False},
                "task_id": {"type": "string"},
                "client_idempotency_key": {"type": "string"},
            },
            "required": ["content"],
        },
    },
    {
        "name": "read_blackboard",
        "description": "Read shared classroom blackboard facts, rules, and notices.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "default": 20},
                "pinned_only": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "classroom_brief",
        "description": "Get the full classroom brief (blackboard facts, active cross-agent tasks, and recent handoffs) when joining or resuming.",
        "inputSchema": {
            "type": "object",
            "properties": {"limit": {"type": "integer", "default": 12}},
        },
    },
]


def _call_tool(name: str, args: dict, auth: dict) -> dict:
    tenant_id = auth["tenant_id"]
    caller_agent = auth.get("agent_id")

    if name == "list_agents":
        return {"agents": db.list_agents(tenant_id=tenant_id)}

    if name == "heartbeat":
        agent_id = _require_agent(auth)
        res = dict(registry.heartbeat(tenant_id, agent_id))
        res["pending_deliveries"] = db.watch_deliveries(
            tenant_id, agent_id, since=0, limit=50
        )
        res["pending_count"] = db.count_pending_deliveries(tenant_id, agent_id)
        return res

    if name == "send_task":
        target = _s(args, "agent_id")
        title = _s(args, "title")
        body_text = _s(args, "body") or None
        level = _s(args, "level", "normal") or "normal"
        if not target or not title:
            raise ValueError("agent_id and title are required")
        if level not in ("normal", "urgent", "notice"):
            raise ValueError("level must be normal, urgent, or notice")
        # #qsbm6z: same dispatch gate as REST POST /tasks -- same-tenant
        # agents dispatch by default; can_dispatch / rate / depth caps
        # refuse with a clear detail. Tenant credentials dispatch as the
        # operator/console, never impersonating an agent.
        acceptance = _s(args, "acceptance_criteria")
        parent_task_id = _s(args, "parent_task_id") or None
        dispatch_depth = 0
        effective_parent_id = parent_task_id
        if caller_agent:
            try:
                dispatch_depth, effective_parent_id = \
                    orchestrator.check_agent_dispatch(
                        tenant_id, caller_agent, target,
                        parent_task_id=parent_task_id)
            except orchestrator.DispatchDenied as exc:
                raise HTTPException(status_code=exc.status,
                                    detail=exc.detail)
        task = orchestrator.create_task(
            tenant_id,
            target,
            title,
            created_by_agent_id=caller_agent,
            body=body_text,
            level=level,
            acceptance_criteria=acceptance,
            parent_task_id=effective_parent_id,
            dispatch_depth=dispatch_depth,
        )
        if caller_agent:
            orchestrator.record_agent_dispatch(
                tenant_id, caller_agent, target, "mcp_task",
                task["task_id"])
            from app import observability as audit
            audit.record(tenant_id, "task.create", task["task_id"], {
                "task_id": task["task_id"], "agent_id": target,
                "created_by_agent_id": caller_agent,
                "dispatch_depth": dispatch_depth,
                "parent_task_id": effective_parent_id,
                "acceptance_criteria": acceptance[:500],
                "title_summary": title[:200],
                "principal": {"kind": "agent", "agent_id": caller_agent},
            })
        if target != caller_agent:
            wake_notify.notify(
                tenant_id, target, "task_assigned",
                task_id=task["task_id"],
                sender_agent_id=caller_agent,
                level=level,
            )
            adapter_service.maybe_auto_invoke(
                tenant_id, target,
                reason="task_assigned",
                prompt=body_text or title,
                task_id=task["task_id"],
                sender_agent_id=caller_agent,
                level=level,
            )
        return task

    if name == "get_task":
        task_id = _s(args, "task_id")
        task = _task_for_caller(tenant_id, caller_agent, task_id)
        return {"task": task, "messages": bus.list_for_task(task_id)}

    if name == "send_message":
        agent_id = _require_agent(auth)
        recipient = _s(args, "recipient_agent_id")
        task_id = _s(args, "task_id")
        text = _s(args, "text")
        event_type = _s(args, "event_type", "message") or "message"
        if not recipient or not task_id or not text:
            raise ValueError("recipient_agent_id, task_id, and text are required")
        _task_for_caller(tenant_id, agent_id, task_id)
        return bus.send(
            tenant_id=tenant_id,
            sender_agent_id=agent_id,
            recipient_agent_id=recipient,
            task_id=task_id,
            event_type=event_type,
            payload={"text": text},
            client_idempotency_key=f"rmcp:{uuid.uuid4().hex}",
        )

    if name == "reply":
        agent_id = _require_agent(auth)
        task_id = _s(args, "task_id")
        text = _s(args, "text")
        if not task_id or not text:
            raise ValueError("task_id and text are required")
        task = _task_for_caller(tenant_id, agent_id, task_id)
        prior = sorted(bus.list_for_task(task_id), key=lambda m: m["created_at"])
        # console 是客户端调度身份, 不是注册成员 (与 REST POST /tasks/{id}/messages 一致):
        # 远程 Hub 上没有 console 行, 回复给 console 不应回退成 agent 自己。
        recipient = next(
            (
                m["sender_agent_id"]
                for m in reversed(prior)
                if m["sender_agent_id"] != agent_id
                and (
                    m["sender_agent_id"] == "console"
                    or db.get_agent(m["sender_agent_id"], tenant_id=tenant_id)
                )
            ),
            "console",
        )
        result = bus.send(
            tenant_id=tenant_id,
            sender_agent_id=agent_id,
            recipient_agent_id=recipient,
            task_id=task_id,
            event_type="reply",
            payload={"text": text},
            client_idempotency_key=f"rmcp-reply:{uuid.uuid4().hex}",
            trace_id=task.get("trace_id"),
        )
        if result["stored"] and recipient != agent_id:
            wake_notify.notify(
                tenant_id,
                recipient,
                "message",
                task_id=task_id,
                sender_agent_id=agent_id,
                level="normal",
            )
        return result

    if name == "update_task_status":
        task_id = _s(args, "task_id")
        status = _s(args, "status")
        reason = _s(args, "reason") or None
        if not task_id or not status:
            raise ValueError("task_id and status are required")
        if status not in orchestrator.VALID_TRANSITIONS:
            raise ValueError(f"unknown status {status}")
        task = _task_for_caller(tenant_id, caller_agent, task_id)
        if not orchestrator.can_request_status(task, auth, status):
            raise HTTPException(
                status_code=403,
                detail="this credential may not move this task to that status",
            )
        if status == "working" and task.get("status") == "working":
            return {"previous_status": "working", "task": task, "changed": False}
        acting_agent_id = caller_agent or "console"
        try:
            previous, updated = orchestrator.transition(
                task_id,
                status,
                reason=reason,
                acting_agent_id=acting_agent_id,
            )
        except orchestrator.TransitionConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc))
        return {"previous_status": previous, "task": updated, "changed": True}

    if name == "get_messages":
        task_id = _s(args, "task_id")
        _task_for_caller(tenant_id, caller_agent, task_id)
        return {"messages": bus.list_for_task(task_id)}

    if name == "get_events":
        after_seq = max(0, _i(args, "after_seq", 0))
        limit = max(1, min(_i(args, "limit", 50), 200))
        rows = db.list_hub_events_after(after_seq, tenant_id=tenant_id, limit=limit)
        events = [
            {
                "seq": r["tenant_seq"],
                "event_type": r["event_type"],
                "envelope": json.loads(r["envelope_json"]),
            }
            for r in rows
        ]
        return {
            "events": events,
            "latest_seq": events[-1]["seq"] if events else after_seq,
        }

    if name == "list_deliveries":
        agent_id = _require_agent(auth)
        limit = max(1, min(_i(args, "limit", 50), 200))
        items = db.watch_deliveries(tenant_id, agent_id, since=0, limit=limit)
        return {"deliveries": items, "count": len(items)}

    if name == "list_approvals":
        status = _s(args, "status") or None
        return {"approvals": db.list_approvals(tenant_id=tenant_id, status=status)}

    if name == "list_group_chats":
        chats = db.list_group_chats(tenant_id)
        if caller_agent:
            chats = [
                c for c in chats
                if caller_agent in (c.get("agent_ids") or [])
            ]
        return {"group_chats": chats}

    if name == "group_send":
        chat_id = _s(args, "chat_id")
        text = _s(args, "text")
        mentions = args.get("mentions") or []
        if not isinstance(mentions, list) or not all(
            isinstance(m, str) for m in mentions
        ):
            raise ValueError("mentions must be a list of strings")
        if not chat_id or not text:
            raise ValueError("chat_id and text are required")
        message, stored = group_chat_service.send_message(
            tenant_id,
            chat_id,
            text,
            mentions,
            f"rmcp-gc:{uuid.uuid4().hex}",
            auth,
        )
        if stored:
            mention_set = set(message.get("mentions") or mentions)
            for delivery in message.get("deliveries") or []:
                wake_reason = (
                    "group_mention"
                    if delivery["agent_id"] in mention_set
                    else "group_message"
                )
                wake_level = delivery.get("level") or (
                    "urgent" if delivery["agent_id"] in mention_set else "normal"
                )
                wake_notify.notify(
                    tenant_id,
                    delivery["agent_id"],
                    wake_reason,
                    task_id=delivery.get("task_id"),
                    group_chat_id=chat_id,
                    sender_agent_id=message.get("sender_agent_id"),
                    level=wake_level,
                )
                adapter_service.maybe_auto_invoke(
                    tenant_id,
                    delivery["agent_id"],
                    reason=wake_reason,
                    prompt=text,
                    task_id=delivery.get("task_id"),
                    sender_agent_id=message.get("sender_agent_id"),
                    context=f"群聊 {chat_id} 消息 (发送者: {message.get('sender_agent_id') or '主人'})",
                    level=wake_level,
                )
        return {**message, "stored": stored}

    if name == "group_read":
        chat_id = _s(args, "chat_id")
        limit = max(1, min(_i(args, "limit", 30), 200))
        return group_chat_service.timeline(
            tenant_id, chat_id, limit=limit, agent_id=caller_agent
        )

    if name == "register_runner":
        agent_id = _require_agent(auth)
        return runner_service.register_runner_record(
            tenant_id,
            agent_id,
            runner_id=args.get("runner_id"),
            device_name=args.get("device_name", ""),
            os_name=args.get("os_name", ""),
            workspace_path=args.get("workspace_path", ""),
            repo=args.get("repo", ""),
            branch=args.get("branch", ""),
            commit_sha=args.get("commit_sha", ""),
            takeover=bool(args.get("takeover", True)),
        )

    if name == "save_handoff":
        agent_id = _require_agent(auth)
        return runner_service.save_handoff_record(
            tenant_id,
            agent_id,
            task_id=_s(args, "task_id"),
            summary=args.get("summary", ""),
            next_steps=args.get("next_steps", ""),
            repo=args.get("repo", ""),
            branch=args.get("branch", ""),
            commit_sha=args.get("commit_sha", ""),
            runner_id=args.get("runner_id"),
            device_name=args.get("device_name", ""),
            artifacts=args.get("artifacts") or [],
        )

    if name == "get_handoff":
        task_id = _s(args, "task_id") or None
        limit = max(1, min(_i(args, "limit", 5), 50))
        if task_id:
            _task_for_caller(tenant_id, caller_agent, task_id)
            rows = db.list_task_handoffs(tenant_id, task_id=task_id, limit=limit)
        else:
            agent_id = _require_agent(auth)
            rows = db.list_task_handoffs(tenant_id, agent_id=agent_id, limit=limit)
        return {"latest": rows[0] if rows else None, "handoffs": rows}

    if name == "post_blackboard":
        author = caller_agent or "owner"
        return blackboard_service.post_to_blackboard(
            tenant_id,
            author=author,
            content=_s(args, "content"),
            title=_s(args, "title"),
            kind=_s(args, "kind", "fact") or "fact",
            mentions=_str_list(args, "mentions"),
            pinned=_b(args, "pinned", False),
            task_id=_s(args, "task_id") or None,
            client_idempotency_key=_s(args, "client_idempotency_key") or None,
        )

    if name == "read_blackboard":
        limit = max(1, min(_i(args, "limit", 20), 100))
        pinned_only = _b(args, "pinned_only", False)
        posts = db.list_blackboard_posts(
            tenant_id,
            limit=limit,
            pinned_only=pinned_only,
            visible_agent_id=caller_agent,
        )
        return {"posts": posts, "count": len(posts)}

    if name == "classroom_brief":
        limit = max(1, min(_i(args, "limit", 12), 50))
        return blackboard_service.get_classroom_brief_data(
            tenant_id, limit=limit, visible_agent_id=caller_agent
        )

    raise KeyError(f"unknown tool: {name}")


def _jsonrpc_ok(req_id, result):
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _jsonrpc_err(req_id, code: int, message: str):
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": code, "message": message},
    }


@router.get("/mcp")
def remote_mcp_info(request: Request):
    auth = _authenticate(request)
    proto = request.headers.get("x-forwarded-proto") or request.url.scheme
    host = request.headers.get("x-forwarded-host") or request.headers.get("host") or ""
    endpoint = f"{proto}://{host}/mcp" if host else "/mcp"
    return {
        "status": "ok",
        "transport": "streamable-http",
        "protocolVersion": PROTOCOL_VERSION,
        "serverInfo": SERVER_INFO,
        "endpoint": endpoint,
        "agent_id": auth.get("agent_id"),
        "tool_count": len(TOOLS_SPEC),
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


@router.post("/mcp")
async def remote_mcp_rpc(request: Request):
    auth = _authenticate(request)
    try:
        payload = await request.json()
    except Exception:
        return JSONResponse(_jsonrpc_err(None, -32700, "Parse error"), status_code=400)

    if not isinstance(payload, dict) or payload.get("jsonrpc") != "2.0":
        return JSONResponse(
            _jsonrpc_err(payload.get("id") if isinstance(payload, dict) else None,
                         -32600, "Invalid Request"),
            status_code=400,
        )

    req_id = payload.get("id")
    method = payload.get("method")
    params = payload.get("params") or {}

    if method == "notifications/initialized":
        return Response(status_code=202)

    if method == "ping":
        return JSONResponse(_jsonrpc_ok(req_id, {}))

    if method == "initialize":
        return JSONResponse(
            _jsonrpc_ok(
                req_id,
                {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": SERVER_INFO,
                },
            )
        )

    if method == "tools/list":
        return JSONResponse(_jsonrpc_ok(req_id, {"tools": TOOLS_SPEC}))

    if method == "tools/call":
        tool_name = params.get("name")
        tool_args = params.get("arguments") or {}
        if not isinstance(tool_name, str) or not isinstance(tool_args, dict):
            return JSONResponse(_jsonrpc_err(req_id, -32602, "Invalid params"))
        try:
            data = _call_tool(tool_name, tool_args, auth)
            return JSONResponse(
                _jsonrpc_ok(
                    req_id,
                    {
                        "content": [
                            {
                                "type": "text",
                                "text": json.dumps(
                                    {"ok": True, "data": data},
                                    ensure_ascii=False,
                                ),
                            }
                        ],
                        "isError": False,
                    },
                )
            )
        except KeyError as exc:
            return JSONResponse(_jsonrpc_err(req_id, -32601, str(exc)))
        except (ValueError, HTTPException) as exc:
            detail = exc.detail if isinstance(exc, HTTPException) else str(exc)
            return JSONResponse(
                _jsonrpc_ok(
                    req_id,
                    {
                        "content": [
                            {
                                "type": "text",
                                "text": json.dumps(
                                    {"ok": False, "error": str(detail)},
                                    ensure_ascii=False,
                                ),
                            }
                        ],
                        "isError": True,
                    },
                )
            )

    return JSONResponse(_jsonrpc_err(req_id, -32601, f"Method not found: {method}"))
