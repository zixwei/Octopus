"""Native Remote MCP (Streamable HTTP JSON-RPC 2.0) endpoint for Octopus Hub.

ChatGPT and Codex connect here as MCP clients during a user session. They
are not generic Octopus members and do not poll an inbox to discover work.

Auth has two deliberately separate paths:

- ChatGPT/Codex plugin OAuth: `Authorization: Bearer <oct_at_...>` issued by
  app.oauth_mcp, bound to one tenant/agent/resource and enforced scopes.
- Local/self-hosted clients such as Codex config.toml: an existing Octopus
  agent key via `Authorization: Bearer <agent-key>` or `X-API-Key`, checked
  by identity.require_api_key. This legacy/local path is not presented as
  ChatGPT product authentication.
"""
from datetime import datetime, timezone
import json
import uuid

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import JSONResponse

from app import api_adapter as adapter_service
from app import blackboard as blackboard_service
from app import approvals as approvals_service
from app import budgets as budget_service
from app import group_chats as group_chat_service
from app import mcp_policy
from app import oauth_mcp
from app import policy_gate
from app import runners as runner_service
from app import storage as db
from app import wake_notify
from app.identity import require_api_key
from app.messaging import loads_stored_json
from app.messaging.bus import bus
from app import orchestration as orchestrator
from app import registry

router = APIRouter(tags=["remote-mcp"])

PROTOCOL_VERSION = "2025-03-26"
SERVER_INFO = {"name": "octopus-remote-mcp", "version": "1.0.0"}


def _bearer_token(request: Request) -> str | None:
    auth_hdr = request.headers.get("authorization") or ""
    if auth_hdr.lower().startswith("bearer "):
        return auth_hdr[7:].strip() or None
    return None


def _extract_api_key(request: Request) -> str | None:
    x_key = request.headers.get("x-api-key")
    if x_key:
        return x_key.strip()
    return _bearer_token(request)


def _unauthorized(request: Request, detail: str = "invalid or missing MCP credential"):
    return HTTPException(
        status_code=401,
        detail=detail,
        headers={"WWW-Authenticate": oauth_mcp.challenge_header(request)},
    )


def _authenticate(request: Request) -> dict:
    bearer = _bearer_token(request)
    if bearer and bearer.startswith(oauth_mcp.ACCESS_TOKEN_PREFIX):
        auth = oauth_mcp.authenticate_access_token(request, bearer)
        if auth is None:
            raise _unauthorized(request, "invalid, expired, or revoked OAuth access token")
        return auth
    presented = _extract_api_key(request)
    if not presented:
        raise _unauthorized(request)
    try:
        return require_api_key(request, x_api_key=presented)
    except HTTPException as exc:
        if exc.status_code == 401:
            raise _unauthorized(request, str(exc.detail)) from exc
        raise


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
                "level": {"type": "string", "enum": ["normal", "urgent", "notice"], "description": "Omitted resolves by sender: owner/console urgent, agent normal"},
                "acceptance_criteria": {"type": "string", "description": "What counts as done"},
                "parent_task_id": {"type": "string", "description": "Chain dispatch: task this was dispatched from"},
                "approval_id": {"type": "string", "description": "Granted human approval id; required when level=urgent (CONFIRM tier)"},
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
                    "approval_id": {"type": "string", "description": "Granted human approval id; required when status=cancelled (CONFIRM tier)"},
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
                "approval_id": {"type": "string", "description": "Granted human approval id; required for urgent mention dispatch (CONFIRM tier), otherwise mentions downgrade to normal"},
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
                "approval_id": {"type": "string", "description": "Granted human approval id; required for a pinned rule (CONFIRM tier)"},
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
    {
        "name": "get_profile",
        "description": "Return the stable opaque profile for the authenticated Octopus agent identity.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "_meta": {"openai/profile": True},
    },
]

# OAuth scope + MCP annotation policy for every tool. Legacy local agent-key
# authentication is not scope-limited; OAuth tokens are. A missing entry is a
# programming error and tools/call fails closed for OAuth callers.
TOOL_POLICIES = {
    "list_agents": ("octopus:read", True, False, True, False),
    "heartbeat": ("octopus:write", False, False, True, False),
    "send_task": ("octopus:dispatch", False, False, False, True),
    "get_task": ("octopus:read", True, False, True, False),
    "send_message": ("octopus:write", False, False, False, True),
    "reply": ("octopus:write", False, False, False, True),
    "update_task_status": ("octopus:write", False, True, False, False),
    "get_messages": ("octopus:read", True, False, True, False),
    "get_events": ("octopus:read", True, False, True, False),
    "list_deliveries": ("octopus:read", True, False, True, False),
    "list_approvals": ("octopus:read", True, False, True, False),
    "list_group_chats": ("octopus:read", True, False, True, False),
    "group_send": ("octopus:write", False, False, False, True),
    "group_read": ("octopus:read", True, False, True, False),
    "register_runner": ("octopus:write", False, False, True, False),
    "save_handoff": ("octopus:write", False, False, False, False),
    "get_handoff": ("octopus:read", True, False, True, False),
    "post_blackboard": ("octopus:write", False, False, False, True),
    "read_blackboard": ("octopus:read", True, False, True, False),
    "classroom_brief": ("octopus:read", True, False, True, False),
    "get_profile": ("octopus:read", True, False, True, False),
}

_OUTPUT_PROPERTIES = {
    "list_agents": {"agents": {"type": "array", "items": {"type": "object"}}},
    "get_task": {
        "task": {"type": "object"},
        "messages": {"type": "array", "items": {"type": "object"}},
    },
    "update_task_status": {
        "previous_status": {"type": "string"},
        "task": {"type": "object"},
        "changed": {"type": "boolean"},
    },
    "get_messages": {"messages": {"type": "array", "items": {"type": "object"}}},
    "get_events": {
        "events": {"type": "array", "items": {"type": "object"}},
        "latest_seq": {"type": "integer"},
    },
    "list_deliveries": {
        "deliveries": {"type": "array", "items": {"type": "object"}},
        "count": {"type": "integer"},
    },
    "list_approvals": {"approvals": {"type": "array", "items": {"type": "object"}}},
    "list_group_chats": {"group_chats": {"type": "array", "items": {"type": "object"}}},
    "get_handoff": {
        "latest": {"type": ["object", "null"]},
        "handoffs": {"type": "array", "items": {"type": "object"}},
    },
    "read_blackboard": {
        "posts": {"type": "array", "items": {"type": "object"}},
        "count": {"type": "integer"},
    },
    "get_profile": {
        "id": {"type": "string"},
        "name": {"type": "string"},
        "agent_id": {"type": "string"},
    },
}

for _tool in TOOLS_SPEC:
    _scope, _read_only, _destructive, _idempotent, _open_world = TOOL_POLICIES[
        _tool["name"]
    ]
    _tool["annotations"] = {
        "title": _tool["name"].replace("_", " ").title(),
        "readOnlyHint": _read_only,
        "destructiveHint": _destructive,
        "idempotentHint": _idempotent,
        "openWorldHint": _open_world,
    }
    _tool.setdefault("_meta", {})["octopus/approvalTier"] = mcp_policy.base_tier(
        _tool["name"], read_only=_read_only, known=True)
    _tool["outputSchema"] = {
        "type": "object",
        "properties": _OUTPUT_PROPERTIES.get(_tool["name"], {}),
        "additionalProperties": True,
    }
    if _tool["name"] == "get_profile":
        _tool["outputSchema"]["required"] = ["id", "name", "agent_id"]



class PolicyDenied(Exception):
    """MCP policy refusal carrying a structured payload for the caller."""

    def __init__(self, payload: dict):
        super().__init__(payload.get("error", "policy_denied"))
        self.payload = payload


def _validate_confirm_args(name: str, args: dict, auth: dict) -> None:
    """Handler-equivalent validation run BEFORE any approval is
    consumed or requested, so an invalid call (unknown status spelling,
    missing title, non-member mention, ...) can neither burn a grant
    nor create a pending approval for an effect that cannot execute."""
    tenant_id = auth["tenant_id"]
    caller_agent = auth.get("agent_id")
    if name == "send_task":
        target = _s(args, "agent_id")
        title = _s(args, "title")
        _s(args, "body")
        level = _s(args, "level")
        _s(args, "acceptance_criteria")
        _s(args, "parent_task_id")
        if not target or not title:
            raise ValueError("agent_id and title are required")
        if level and level not in ("normal", "urgent", "notice"):
            raise ValueError("level must be normal, urgent, or notice")
    elif name == "update_task_status":
        task_id = _s(args, "task_id")
        status = _s(args, "status")
        _s(args, "reason")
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
        if status not in orchestrator.VALID_TRANSITIONS.get(
                task.get("status"), set()):
            raise ValueError(
                f"cannot move task {task_id} from {task.get('status')} "
                f"to {status}")
    elif name == "post_blackboard":
        content = _s(args, "content")
        title = _s(args, "title")
        kind = _s(args, "kind", "fact") or "fact"
        _str_list(args, "mentions")
        pinned = _b(args, "pinned", False)
        task_id = _s(args, "task_id")
        _s(args, "client_idempotency_key")
        if not content:
            raise ValueError("content is required")
        if len(content) > blackboard_service.MAX_CONTENT_LEN:
            raise ValueError("content exceeds maximum length")
        if len(title) > blackboard_service.MAX_TITLE_LEN:
            raise ValueError("title exceeds maximum length")
        if kind not in blackboard_service.VALID_KINDS:
            raise ValueError(
                f"kind must be one of {', '.join(blackboard_service.VALID_KINDS)}")
        if task_id:
            ref = db.get_task(task_id)
            if ref is None or ref.get("tenant_id") != tenant_id:
                raise ValueError("referenced task not found")
        if pinned and db.count_pinned_blackboard_posts(tenant_id) >= \
                blackboard_service.MAX_PINNED_POSTS:
            raise ValueError("pinned blackboard post limit reached")
    elif name == "group_send":
        chat_id = _s(args, "chat_id")
        text = _s(args, "text")
        mentions = args.get("mentions") or []
        if not isinstance(mentions, list) or not all(
                isinstance(m, str) for m in mentions):
            raise ValueError("mentions must be a list of strings")
        if not chat_id or not text:
            raise ValueError("chat_id and text are required")
        try:
            group_chat_service._get_chat_or_404(
                tenant_id, chat_id, caller_agent)
            members = group_chat_service._current_member_ids(chat_id)
        except group_chat_service.GroupChatNotFound:
            raise ValueError("group chat not found")
        for mention in mentions:
            clean = mention.strip()
            if clean and clean.lower().lstrip("@") not in (
                    "all", "everyone", "全体") and clean not in members:
                raise ValueError(
                    f"agent {clean} is not a member of this group chat")


def _enforce_mcp_policy(name: str, args: dict, auth: dict) -> dict:
    """Three-tier gate (app.mcp_policy) run before every tools/call.

    DENY and emergency-stop refusals never execute. Blocking CONFIRM
    variants (urgent send_task, cancel, pinned rule) need a granted,
    unused, unexpired approval bound to (operation, exact payload
    target, exact requester); the approval is consumed here, exactly
    once, after argument validation and before execution, and stays
    spent if the handler then fails (it may have landed a partial
    effect; refunding would duplicate it on retry). Mention variants
    (post_blackboard/group_send) downgrade to normal without a grant
    and return the pending approval for the urgent variant in the
    context. Returns the policy context for _call_tool.
    """
    ctx = {"consumed_approval_id": None, "downgrade": None,
           "mention_level": "urgent", "allow_urgent": True}
    policy = TOOL_POLICIES.get(name)
    read_only = bool(policy and policy[1])
    caller_agent = auth.get("agent_id")
    tier, operation, target = mcp_policy.classify(
        name, args, read_only=read_only, known=policy is not None,
        caller_agent=caller_agent)
    tenant_id = auth["tenant_id"]
    requested_by = caller_agent or tenant_id
    from app import observability as audit
    if tier == mcp_policy.DENY:
        reason = ("emergency_stop" if mcp_policy.emergency_stop_active()
                  and not read_only and policy is not None
                  and not mcp_policy.is_blacklisted(name)
                  else "blacklisted_or_unknown_tool")
        audit.record(tenant_id, "mcp.policy.deny", name, {
            "tool": name, "tier": tier, "reason": reason,
            "principal": {"kind": "agent" if caller_agent else "tenant",
                          "agent_id": caller_agent},
        })
        raise PolicyDenied({"error": "policy_denied", "tier": tier,
                            "tool": name, "reason": reason})
    if name == "post_blackboard" and caller_agent is not None and \
            (_s(args, "kind", "fact") or "fact") == "rule":
        # Pinned/unpinned rule posts are owner-only. Refuse at policy
        # time, before any pending approval exists, so an agent flow
        # can never dead-end at a downstream 403 with a burned grant.
        audit.record(tenant_id, "mcp.policy.deny", name, {
            "tool": name, "tier": mcp_policy.DENY,
            "reason": "owner_only_rule",
            "principal": {"kind": "agent", "agent_id": caller_agent},
        })
        raise PolicyDenied({"error": "policy_denied",
                            "tier": mcp_policy.DENY, "tool": name,
                            "reason": "owner_only_rule",
                            "detail": "only the owner may post kind='rule' "
                                      "blackboard entries"})
    if tier == mcp_policy.ALLOW:
        return ctx
    # CONFIRM: validate first so invalid calls burn nothing.
    _validate_confirm_args(name, args, auth)
    reason = mcp_policy.confirm_reason(name, args, caller_agent)
    pinned_rule = (
        name == "post_blackboard"
        and (_s(args, "kind", "fact") or "fact") == "rule"
        and args.get("pinned") is True)
    if name in ("post_blackboard", "group_send") and not pinned_rule:
        consumed, pending_id = policy_gate.try_consume_confirm(
            tenant_id=tenant_id, requested_by=requested_by, tool=name,
            operation=operation, target=target, reason=reason,
            approval_id=args.get("approval_id"))
        ctx["consumed_approval_id"] = consumed
        if consumed is None:
            ctx["mention_level"] = "normal"
            ctx["allow_urgent"] = False
            ctx["downgrade"] = {
                "policy_downgraded_to": "normal",
                "approval_id": pending_id,
                "detail": "mention dispatch downgraded to normal; a "
                          "human may grant this approval, then retry "
                          "the same call with approval_id (and a new "
                          "client_idempotency_key) for urgent dispatch",
            }
        return ctx
    try:
        ctx["consumed_approval_id"] = policy_gate.enforce_confirm(
            tenant_id=tenant_id, requested_by=requested_by, tool=name,
            operation=operation, target=target, reason=reason,
            approval_id=args.get("approval_id"))
    except policy_gate.PolicyRefusal as exc:
        raise PolicyDenied(exc.payload)
    return ctx

def _call_tool(name: str, args: dict, auth: dict, policy_ctx: dict | None = None) -> dict:
    policy_ctx = policy_ctx or {}
    tenant_id = auth["tenant_id"]
    caller_agent = auth.get("agent_id")

    if name == "get_profile":
        agent_id = _require_agent(auth)
        agent = registry.get_agent(agent_id, tenant_id=tenant_id) or {}
        return {
            "id": oauth_mcp.profile_id(tenant_id, agent_id),
            "name": agent.get("name") or agent_id,
            "agent_id": agent_id,
        }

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
        level = _s(args, "level")
        if not target or not title:
            raise ValueError("agent_id and title are required")
        if level and level not in ("normal", "urgent", "notice"):
            raise ValueError("level must be normal, urgent, or notice")
        # Gap 3, same rule as REST _resolve_wake_level: an omitted
        # level resolves by sender -- tenant/operator (console)
        # urgent, an agent caller normal; explicit level wins.
        if not level:
            level = "urgent" if caller_agent in (None, "console") else "normal"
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
        # Clamp both ends: SQLite binds signed 64-bit ints only, so an
        # after_seq above 2^63-1 would OverflowError into a 500
        # instead of a clean empty page (#306 B2-R2).
        after_seq = min(max(0, _i(args, "after_seq", 0)), 9223372036854775807)
        limit = max(1, min(_i(args, "limit", 50), 200))
        if caller_agent:
            # D16 boundary: an agent-bound credential (OAuth or agent key)
            # only sees events for tasks it participates in. Tenant
            # credentials keep whole-tenant visibility.
            task_ids = [
                t["task_id"]
                for t in db.list_tasks(
                    tenant_id=tenant_id,
                    participant_agent_id=caller_agent,
                    limit=None,
                )
            ]
            if not task_ids:
                return {"events": [], "latest_seq": after_seq}
            rows = db.list_hub_events_after(
                after_seq, tenant_id=tenant_id, tasks=task_ids, limit=limit
            )
        else:
            rows = db.list_hub_events_after(
                after_seq, tenant_id=tenant_id, limit=limit
            )
        events = [
            {
                "seq": r["tenant_seq"],
                "event_type": r["event_type"],
                "envelope": mcp_policy.clean_surrogates_deep(
                    loads_stored_json(r["envelope_json"],
                    {"_unparseable_envelope": True})),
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
        status = (_s(args, "status") or "").strip().lower() or None
        rows = db.list_approvals(tenant_id=tenant_id)
        if caller_agent:
            rows = [
                r for r in rows
                if caller_agent in (r.get("requested_by"), r.get("reviewer_agent_id"))
            ]
        if status:
            rows = [r for r in rows if str(r.get("status") or "").lower() == status]
        return {"approvals": rows}

    if name == "list_group_chats":
        # 与 REST GET /group-chats 同路: 服务层按当前成员过滤并返回
        # chat_view 形状。原始行无 agent_ids 列 (成员在
        # group_chat_members 表), 按它过滤会让 agent 钥匙恒空 (#306 B2-R4)。
        return {
            "group_chats": group_chat_service.list_chats(
                tenant_id, caller_agent
            )
        }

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
        try:
            message, stored = group_chat_service.send_message(
                tenant_id,
                chat_id,
                text,
                mentions,
                f"rmcp-gc:{uuid.uuid4().hex}",
                auth,
                allow_urgent=policy_ctx.get("allow_urgent", True),
            )
        except group_chat_service.GroupChatNotFound:
            raise ValueError("group chat not found")
        except group_chat_service.GroupChatConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc))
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
        result = {**message, "stored": stored}
        if policy_ctx.get("downgrade"):
            result.update(policy_ctx["downgrade"])
        return result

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
            takeover=_b(args, "takeover", True),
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
        result = blackboard_service.post_to_blackboard(
            tenant_id,
            author=author,
            content=_s(args, "content"),
            title=_s(args, "title"),
            kind=_s(args, "kind", "fact") or "fact",
            mentions=_str_list(args, "mentions"),
            pinned=_b(args, "pinned", False),
            task_id=_s(args, "task_id") or None,
            client_idempotency_key=_s(args, "client_idempotency_key") or None,
            mention_level=policy_ctx.get("mention_level", "urgent"),
        )
        if policy_ctx.get("downgrade"):
            result = {**result, **policy_ctx["downgrade"]}
        return result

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


def _tool_error(req_id, detail: str):
    """Tool-level failure as an MCP isError result (HTTP 200), never a 500."""
    return JSONResponse(
        _jsonrpc_ok(
            req_id,
            {
                "content": [
                    {
                        "type": "text",
                        "text": json.dumps(
                            {"ok": False, "error": detail},
                            ensure_ascii=False,
                        ),
                    }
                ],
                "isError": True,
            },
        )
    )


@router.get("/mcp")
def remote_mcp_info(request: Request):
    auth = _authenticate(request)
    endpoint = oauth_mcp.resource_url(request)
    if not endpoint:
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
        "emergency_stop": mcp_policy.emergency_stop_active(),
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
    raw_params = payload.get("params")
    if raw_params is None:
        params = {}
    elif not isinstance(raw_params, dict):
        return JSONResponse(_jsonrpc_err(req_id, -32602, "Invalid params"))
    else:
        params = raw_params

    if method == "notifications/initialized":
        return Response(status_code=202)

    if method == "ping":
        return JSONResponse(_jsonrpc_ok(req_id, {}))

    if method == "initialize":
        requested_version = params.get("protocolVersion")
        supported_versions = {"2024-11-05", "2025-03-26", "2025-06-18"}
        negotiated_version = (
            requested_version
            if isinstance(requested_version, str)
            and requested_version in supported_versions
            else PROTOCOL_VERSION
        )
        return JSONResponse(
            _jsonrpc_ok(
                req_id,
                {
                    "protocolVersion": negotiated_version,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": SERVER_INFO,
                    "instructions": (
                        "Octopus tools act as the authenticated agent identity. "
                        "ChatGPT/Codex call these tools during a session; do not "
                        "poll an inbox waiting for Octopus to wake this session."
                    ),
                },
            )
        )

    if method == "tools/list":
        tools = TOOLS_SPEC
        if auth.get("auth_kind") == "oauth":
            granted = set(auth.get("scopes") or [])
            tools = [
                t for t in TOOLS_SPEC
                if TOOL_POLICIES[t["name"]][0] in granted
            ]
        # Reflect a live emergency stop in the advertised tier instead
        # of the import-time base tier.
        tools = [
            {**t, "_meta": {**t.get("_meta", {}),
                            "octopus/approvalTier": mcp_policy.base_tier(
                                t["name"],
                                read_only=TOOL_POLICIES[t["name"]][1],
                                known=True)}}
            for t in tools
        ]
        return JSONResponse(_jsonrpc_ok(req_id, {"tools": tools}))

    if method == "tools/call":
        tool_name = params.get("name")
        raw_args = params.get("arguments")
        # Only a missing/null arguments means "no arguments"; a falsy
        # non-object ([], "", 0, false) is invalid params, not {}.
        tool_args = {} if raw_args is None else raw_args
        if not isinstance(tool_name, str) or not isinstance(tool_args, dict):
            return JSONResponse(_jsonrpc_err(req_id, -32602, "Invalid params"))
        if auth.get("auth_kind") == "oauth":
            policy = TOOL_POLICIES.get(tool_name)
            if policy is None:
                return JSONResponse(
                    _jsonrpc_err(req_id, -32601, f"unknown tool: {tool_name}")
                )
            required_scope = policy[0]
            if required_scope not in set(auth.get("scopes") or []):
                return JSONResponse(
                    _jsonrpc_err(
                        req_id, -32003,
                        f"insufficient OAuth scope: {required_scope} is required",
                    ),
                    status_code=403,
                    headers={
                        "WWW-Authenticate": oauth_mcp.challenge_header(
                            request, required_scope,
                            error="insufficient_scope",
                        )
                    },
                )
        policy_ctx = {}
        try:
            policy_ctx = _enforce_mcp_policy(tool_name, tool_args, auth)
            data = _call_tool(tool_name, tool_args, auth, policy_ctx)
            if (tool_name == "post_blackboard"
                    and isinstance(data, dict)
                    and data.get("stored") is False
                    and policy_ctx.get("consumed_approval_id")):
                # Duplicate folded into the existing post: no new
                # dispatch happened, so the grant was not spent on
                # any effect and can be retried with a new
                # client_idempotency_key.
                policy_gate.refund_no_effect_confirm(
                    tenant_id=auth["tenant_id"], tool=tool_name,
                    approval_id=policy_ctx["consumed_approval_id"])
            structured = data if isinstance(data, dict) else {"value": data}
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
                        "structuredContent": structured,
                        "isError": False,
                    },
                )
            )
        except PolicyDenied as exc:
            return JSONResponse(
                _jsonrpc_ok(
                    req_id,
                    {
                        "content": [
                            {
                                "type": "text",
                                "text": json.dumps(
                                    {"ok": False, **exc.payload},
                                    ensure_ascii=False,
                                ),
                            }
                        ],
                        "structuredContent": {"ok": False, **exc.payload},
                        "isError": True,
                    },
                )
            )
        except KeyError as exc:
            policy_gate.burn_confirm(
                tenant_id=auth["tenant_id"], tool=tool_name,
                approval_id=policy_ctx.get("consumed_approval_id"))
            return JSONResponse(_jsonrpc_err(req_id, -32601, str(exc)))
        except group_chat_service.GroupChatNotFound:
            # Unknown, deleted, other-tenant and (for an agent key)
            # non-member chats all read the same, exactly like REST's
            # 404: existence is never leaked, and it is a tool-level
            # isError, not a 500 (#306 B2-R3).
            return _tool_error(req_id, "group chat not found")
        except (
            group_chat_service.GroupChatConflict,
            budget_service.BudgetExceeded,
        ) as exc:
            # Caller-visible state conflicts (nothing deliverable,
            # over budget) mirror REST 409/403 as isError, not 500.
            return _tool_error(req_id, str(exc))
        except (ValueError, HTTPException) as exc:
            policy_gate.burn_confirm(
                tenant_id=auth["tenant_id"], tool=tool_name,
                approval_id=policy_ctx.get("consumed_approval_id"))
            detail = exc.detail if isinstance(exc, HTTPException) else str(exc)
            return _tool_error(req_id, str(detail))
        except Exception:
            policy_gate.burn_confirm(
                tenant_id=auth["tenant_id"], tool=tool_name,
                approval_id=policy_ctx.get("consumed_approval_id"))
            raise

    return JSONResponse(_jsonrpc_err(req_id, -32601, f"Method not found: {method}"))
