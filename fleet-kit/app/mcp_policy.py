"""Three-tier approval policy for MCP tool calls (original Octopus design).

Tiers, evaluated in this order (fail closed at every step):

1. DENY (blacklist) - operations that must never run through MCP, even with
   a human approval: account/tenant/user deletion or closure, subscription
   cancellation, payments/charges/refunds, password change/reset,
   credential/secret export, data purge/wipe. Matching is on whole name
   tokens after stemming/plural folding, in either word order, so
   ``payment`` matches ``process_payment`` and ``payment.create`` but not
   ``repayment_report``, and ``password_reset``, ``export_credentials``,
   ``delete_users``, ``subscription_cancellation``, ``account_deletion``,
   ``charge_customer`` and ``close_account`` are all DENY.
2. Emergency stop - when the operator sets OCTOPUS_MCP_EMERGENCY_STOP to
   any non-empty value outside the explicit falsy set {0,false,no,off},
   every non-read MCP tool is denied and agent-credential REST writes are
   denied (see app.main). Read-only tools keep working so agents can
   still inspect state during an incident. The flag is read from the
   process environment on every call: flipping it needs operator (host)
   access and a Hub process restart/redeploy to change the environment;
   it never takes an MCP call to flip.
3. CONFIRM - high-risk variants of otherwise allowed tools need a granted,
   unused, single-use, unexpired human approval (app.approvals) bound to
   the exact operation, a full SHA-256 hash of the effective payload, and
   the exact requester. Without one, the call does not execute; a pending
   approval is requested (reused if an identical one is already pending,
   so retries cannot flood the approvals table) and its id is returned.
   Mention-driven urgent dispatch is the one downgrade variant: without a
   granted approval the post/message still lands, but mention dispatch
   and wake are capped at ``normal`` (the same effect as an ALLOW normal
   dispatch) and a pending approval for the urgent variant is returned.
4. ALLOW - everything else in the known tool table.

Unknown tools are DENY. Normal (non-high-risk) argument variants stay
ALLOW so everyday dispatch/messaging flows are unchanged; only the
variants in CONFIRM_TOOLS below are gated. Classification always uses
the *effective* arguments (for example an omitted send_task level that
resolves to urgent for a tenant/console caller is CONFIRM, exactly like
an explicit ``level=urgent``).
"""
import hashlib
import json
import os
import re
from datetime import datetime, timedelta, timezone

ALLOW = "allow"
CONFIRM = "confirm"
DENY = "deny"

EMERGENCY_STOP_ENV = "OCTOPUS_MCP_EMERGENCY_STOP"
# Fail closed: only these explicit values (or unset/empty) mean "off".
# A typo such as "ture", "enabled", "stop" or "2" activates the stop.
_FALSY = {"", "0", "false", "no", "off"}

# A granted CONFIRM approval is a short-lived bearer of one exact effect;
# it expires this long after the human decision.
APPROVAL_TTL = timedelta(minutes=30)

# Token stemming: plural folding plus the irregular stems that appear in
# operation names (cancellation/deletion/removal/closure/...). Applied to
# every token before sequence matching, so both word orders and plural
# forms of a blacklisted class match.
_STEMS = {
    "cancellation": "cancel", "cancelled": "cancel", "canceled": "cancel",
    "cancelling": "cancel", "canceling": "cancel",
    "deletion": "delete", "deleted": "delete", "deleting": "delete",
    "removal": "remove", "removed": "remove", "removing": "remove",
    "closure": "close", "closed": "close", "closing": "close",
    "destruction": "destroy", "destroyed": "destroy",
    "termination": "terminate", "terminated": "terminate",
    "exporting": "export", "exported": "export",
    "resetting": "reset", "changed": "change", "changing": "change",
    "charged": "charge", "charging": "charge",
    "refunded": "refund", "refunding": "refund",
    "credentials": "credential", "secrets": "secret",
    "users": "user", "accounts": "account", "tenants": "tenant",
    "subscriptions": "subscription", "passwords": "password",
    "payments": "payment", "charges": "charge", "refunds": "refund",
}


def _stem(token: str) -> str:
    if token in _STEMS:
        return _STEMS[token]
    if len(token) > 3 and token.endswith("ies"):
        return token[:-3] + "y"
    if len(token) > 3 and token.endswith("s") and not token.endswith("ss"):
        return token[:-1]
    return token


def _tokens(name) -> list[str]:
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", str(name or ""))
    return [_stem(t) for t in re.split(r"[^a-z0-9]+", spaced.lower()) if t]


def _pairs(left, right):
    out = []
    for a in left:
        for b in right:
            out.append((a, b))
            out.append((b, a))
    return tuple(out)


# Token sequences that are blacklisted wherever they appear in an
# operation/tool name (tokens are split on non-alphanumerics and
# camelCase, then stemmed).
BLACKLIST_TOKEN_SEQUENCES = (
    _pairs(("delete", "remove", "close", "destroy", "terminate"),
           ("account", "tenant", "user"))
    + _pairs(("cancel",), ("subscription",))
    + _pairs(("password",), ("change", "reset"))
    + _pairs(("credential", "secret"), ("export",))
    + (("payment",), ("pay",), ("checkout",), ("charge",), ("refund",),
       ("purge",), ("wipe",))
)

# Concatenated spellings with no separator/camel boundary to split on.
_BLACKLIST_JOINED = frozenset({
    "passwordreset", "resetpassword", "passwordchange", "changepassword",
    "deleteaccount", "accountdelete", "deleteuser", "userdelete",
    "deletetenant", "tenantdelete", "cancelsubscription",
    "subscriptioncancel", "exportcredential", "credentialexport",
    "exportsecret", "secretexport", "closeaccount", "removeaccount",
})


def is_blacklisted(operation) -> bool:
    """True when an operation/tool name hits the DENY blacklist."""
    tokens = _tokens(operation)
    if "".join(tokens) in _BLACKLIST_JOINED:
        return True
    token_set = tuple(tokens)
    for seq in BLACKLIST_TOKEN_SEQUENCES:
        n = len(seq)
        if any(token_set[i:i + n] == seq
               for i in range(len(token_set) - n + 1)):
            return True
    return False


def emergency_stop_active() -> bool:
    """Fail closed: any non-empty value outside {0,false,no,off} stops."""
    raw = os.environ.get(EMERGENCY_STOP_ENV, "")
    return str(raw).strip().lower() not in _FALSY


def _clean(value) -> str:
    return value.strip() if isinstance(value, str) else ""


def _clean_list(value) -> list[str]:
    if not isinstance(value, list):
        return []
    return [v.strip() for v in value if isinstance(v, str) and v.strip()]


def payload_target(prefix: str, payload: dict) -> str:
    """Approval target binding one exact effective payload.

    Full SHA-256 (not truncated) of the canonical JSON payload, so a
    grant for one title/body/mentions set cannot be spent on another.
    """
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True,
                           separators=(",", ":"))
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return f"{prefix}:{digest}"


def effective_send_task_level(args: dict, caller_agent) -> str:
    """The level send_task will actually run at (mirrors the handler):
    explicit level wins; omitted resolves urgent for tenant/console
    callers, normal for an agent caller."""
    level = _clean(args.get("level")) if isinstance(args, dict) else ""
    if level:
        return level
    return "urgent" if caller_agent in (None, "console") else "normal"


_MENTION_RE = re.compile(r"(?:^|[\s(\[（【，。、：:,;])@([A-Za-z0-9_.-]+)")


def text_mentions(text) -> list[str]:
    """In-text @mentions (same boundary discipline as the blackboard)."""
    if not isinstance(text, str):
        return []
    return [m for m in _MENTION_RE.findall(text) if m]


def has_mentions(args: dict, *, text_key: str) -> bool:
    """True when a post/message carries explicit or in-text mentions
    (including @all/@everyone/@全体), i.e. mention-driven dispatch."""
    if _clean_list(args.get("mentions")):
        return True
    return bool(text_mentions(args.get(text_key)))


def _send_task_payload(args: dict, caller_agent) -> dict:
    return {
        "agent_id": _clean(args.get("agent_id")),
        "title": _clean(args.get("title")),
        "body": _clean(args.get("body")),
        "level": effective_send_task_level(args, caller_agent),
        "acceptance_criteria": _clean(args.get("acceptance_criteria")),
        "parent_task_id": _clean(args.get("parent_task_id")),
    }


def _blackboard_payload(args: dict) -> dict:
    return {
        "content": _clean(args.get("content")),
        "title": _clean(args.get("title")),
        "kind": _clean(args.get("kind")) or "fact",
        "pinned": args.get("pinned") is True,
        "mentions": _clean_list(args.get("mentions")),
        "task_id": _clean(args.get("task_id")),
        "project_id": _clean(args.get("project_id")),
    }


def _group_payload(args: dict) -> dict:
    return {
        "chat_id": _clean(args.get("chat_id")),
        "text": _clean(args.get("text")),
        "mentions": _clean_list(args.get("mentions")),
    }


def confirm_target(tool_name: str, args: dict, caller_agent=None) -> str:
    """The bound approval target for a CONFIRM variant of a tool."""
    if tool_name == "send_task":
        return payload_target(
            "task", _send_task_payload(args, caller_agent))
    if tool_name == "update_task_status":
        return payload_target("cancel", {
            "task_id": _clean(args.get("task_id")),
            "status": _clean(args.get("status")),
            "reason": _clean(args.get("reason")),
        })
    if tool_name == "post_blackboard":
        return payload_target("rule", _blackboard_payload(args))
    if tool_name == "group_send":
        return payload_target("group", _group_payload(args))
    return payload_target(tool_name, {})


def _excerpt(text: str, limit: int = 200) -> str:
    text = " ".join(str(text or "").split())
    return text[:limit] + ("..." if len(text) > limit else "")


def confirm_reason(tool_name: str, args: dict, caller_agent=None) -> str:
    """Human-readable approval reason: the approver sees what they grant
    (title/content/text excerpt), never a bare hash. This text lives on
    the approval row for the tenant approver; audit entries keep only
    the bound target hash."""
    if tool_name == "send_task":
        p = _send_task_payload(args, caller_agent)
        parts = [f"urgent task to {p['agent_id'] or '(no agent)'}",
                 f"title: {_excerpt(p['title']) or '(no title)'}"]
        if p["body"]:
            parts.append(f"body: {_excerpt(p['body'])}")
        if p["acceptance_criteria"]:
            parts.append(f"acceptance: {_excerpt(p['acceptance_criteria'])}")
        if p["parent_task_id"]:
            parts.append(f"parent_task_id: {p['parent_task_id']}")
        return "MCP CONFIRM tier: " + " | ".join(parts)
    if tool_name == "update_task_status":
        return (f"MCP CONFIRM tier: cancel task "
                f"{_clean(args.get('task_id')) or '(no task)'}"
                + (f" | reason: {_excerpt(_clean(args.get('reason')))}"
                   if _clean(args.get("reason")) else ""))
    if tool_name == "post_blackboard":
        p = _blackboard_payload(args)
        label = ("pinned rule" if p["kind"] == "rule" and p["pinned"]
                 else "mention dispatch (urgent)")
        parts = [label,
                 f"title: {_excerpt(p['title']) or '(no title)'}",
                 f"content: {_excerpt(p['content'])}"]
        if p["mentions"]:
            parts.append(f"mentions: {', '.join(p['mentions'])}")
        if p["task_id"]:
            parts.append(f"task_id: {p['task_id']}")
        return "MCP CONFIRM tier: " + " | ".join(parts)
    if tool_name == "group_send":
        p = _group_payload(args)
        parts = [f"group mention dispatch (urgent) in chat "
                 f"{p['chat_id'] or '(no chat)'}",
                 f"text: {_excerpt(p['text'])}"]
        if p["mentions"]:
            parts.append(f"mentions: {', '.join(p['mentions'])}")
        return "MCP CONFIRM tier: " + " | ".join(parts)
    return f"MCP CONFIRM tier: {tool_name} needs human approval"


# High-risk argument variants. The approval operation is "mcp.<tool>";
# the target binds the approval to one concrete effective payload.
# post_blackboard/group_send mention variants are CONFIRM for the
# *urgent* dispatch: without a grant they downgrade to normal instead
# of blocking the post/message (see module docstring).
CONFIRM_TOOLS = frozenset({
    "send_task", "update_task_status", "post_blackboard", "group_send",
})


def _is_confirm_variant(tool_name: str, args: dict, caller_agent) -> bool:
    if tool_name == "send_task":
        return effective_send_task_level(args, caller_agent) == "urgent"
    if tool_name == "update_task_status":
        # Exact handler spelling only: "Cancelled" is rejected by the
        # handler as an unknown status and must never reach the gate
        # (it would otherwise burn a grant on a call that cannot run).
        return args.get("status") == "cancelled"
    if tool_name == "post_blackboard":
        kind = _clean(args.get("kind")) or "fact"
        if kind == "rule" and args.get("pinned") is True:
            return True
        return has_mentions(args, text_key="content")
    if tool_name == "group_send":
        if has_mentions(args, text_key="text"):
            return True
        # A plain group message from the tenant/console identity is
        # delivered urgent to every member (owner-sent default), so it
        # is the same urgent-dispatch variant with no explicit mention.
        return caller_agent in (None, "console")
    return False


def classify(tool_name: str, args, *, read_only: bool, known: bool,
             caller_agent=None) -> tuple[str, str, str]:
    """Return (tier, operation, target). operation/target are set for
    CONFIRM (the approval binding) and empty otherwise.

    Non-dict arguments fail closed (DENY) at this layer too, even
    though the RPC layer rejects them first.
    """
    if not known or is_blacklisted(tool_name):
        return DENY, "", ""
    if not isinstance(args, dict):
        return DENY, "", ""
    if emergency_stop_active() and not read_only:
        return DENY, "", ""
    if tool_name in CONFIRM_TOOLS:
        try:
            if _is_confirm_variant(tool_name, args, caller_agent):
                return (CONFIRM, f"mcp.{tool_name}",
                        confirm_target(tool_name, args, caller_agent))
        except Exception:
            # A malformed argument set must not slip past the gate; the
            # tool handler will reject it, but classify fail-closed first.
            return CONFIRM, f"mcp.{tool_name}", ""
    return ALLOW, "", ""


def base_tier(tool_name: str, *, read_only: bool, known: bool) -> str:
    """Tier shown in tools/list: CONFIRM when the tool has a gated
    variant, DENY for blacklisted/unknown or (while the emergency stop
    is active) any non-read tool, otherwise ALLOW."""
    if not known or is_blacklisted(tool_name):
        return DENY
    if emergency_stop_active() and not read_only:
        return DENY
    if tool_name in CONFIRM_TOOLS:
        return CONFIRM
    return ALLOW


def approval_expired(row: dict, *, now: datetime | None = None) -> bool:
    """True when a granted approval is past its TTL (or has no usable
    decision time: fail closed)."""
    decided_at = (row or {}).get("decided_at")
    if not decided_at:
        return True
    try:
        decided = datetime.fromisoformat(str(decided_at))
    except ValueError:
        return True
    if decided.tzinfo is None:
        decided = decided.replace(tzinfo=timezone.utc)
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    return current > decided + APPROVAL_TTL
