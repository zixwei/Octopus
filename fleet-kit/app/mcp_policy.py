"""Three-tier approval policy for MCP tool calls (original Octopus design).

Tiers, evaluated in this order (fail closed at every step):

1. DENY (blacklist) - operations that must never run through MCP, even with
   a human approval: account/tenant deletion, subscription cancellation,
   payments, password changes, credential/secret export, data purge/wipe.
   Matching is on whole name tokens, so ``payment`` matches
   ``process_payment`` and ``payment.create`` but not ``repayment_report``.
2. Emergency stop - when the operator sets OCTOPUS_MCP_EMERGENCY_STOP to a
   truthy value, every non-read tool is denied. Read-only tools keep
   working so agents can still inspect state during an incident. The flag
   is read from the process environment on every call: flipping it needs
   operator (host) access, never an MCP call, and takes effect without a
   code change.
3. CONFIRM - high-risk variants of otherwise allowed tools need a granted,
   unused, single-use human approval (app.approvals) bound to the exact
   operation and target before they execute. Without one, the call does
   not execute; a pending approval is requested (reused if an identical
   one is already pending, so retries cannot flood the approvals table)
   and its id is returned to the caller.
4. ALLOW - everything else in the known tool table.

Unknown tools are DENY. Normal (non-high-risk) argument variants stay
ALLOW so everyday dispatch/messaging flows are unchanged; only the
variants in CONFIRM_RULES below are gated.
"""
import hashlib
import os
import re

ALLOW = "allow"
CONFIRM = "confirm"
DENY = "deny"

EMERGENCY_STOP_ENV = "OCTOPUS_MCP_EMERGENCY_STOP"
_TRUTHY = {"1", "true", "yes", "on"}

# Token sequences that are blacklisted wherever they appear in an
# operation/tool name (tokens are split on non-alphanumerics and camelCase).
BLACKLIST_TOKEN_SEQUENCES = (
    ("delete", "account"), ("account", "delete"), ("delete", "tenant"),
    ("tenant", "delete"), ("delete", "user"), ("user", "delete"),
    ("cancel", "subscription"), ("subscription", "cancel"),
    ("payment",), ("pay",), ("checkout",), ("charge", "card"),
    ("password", "change"), ("change", "password"), ("reset", "password"),
    ("credential", "export"), ("export", "credential"),
    ("secret", "export"), ("export", "secret"),
    ("purge",), ("wipe",),
)


def _tokens(name: str) -> list[str]:
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", str(name or ""))
    return [t for t in re.split(r"[^a-z0-9]+", spaced.lower()) if t]


def is_blacklisted(operation: str) -> bool:
    """True when an operation/tool name hits the DENY blacklist."""
    tokens = _tokens(operation)
    for seq in BLACKLIST_TOKEN_SEQUENCES:
        n = len(seq)
        if any(tuple(tokens[i:i + n]) == seq
               for i in range(len(tokens) - n + 1)):
            return True
    return False


def emergency_stop_active() -> bool:
    return os.environ.get(EMERGENCY_STOP_ENV, "").strip().lower() in _TRUTHY


def _content_target(prefix: str, text: str) -> str:
    digest = hashlib.sha256(str(text or "").encode("utf-8")).hexdigest()[:16]
    return f"{prefix}:{digest}"


# High-risk argument variants: tool -> (predicate(args), target(args)).
# The approval operation is "mcp.<tool>"; the target binds the approval to
# one concrete object so a grant for one task/agent/post cannot be spent
# on another.
CONFIRM_RULES = {
    # Cancelling a task is destructive and irreversible for its assignee.
    "update_task_status": (
        lambda a: str(a.get("status") or "").strip().lower() == "cancelled",
        lambda a: str(a.get("task_id") or ""),
    ),
    # Urgent dispatch wakes the target and may auto-invoke its adapter.
    "send_task": (
        lambda a: str(a.get("level") or "").strip().lower() == "urgent",
        lambda a: str(a.get("agent_id") or ""),
    ),
    # A pinned fleet-wide rule steers every agent that reads the board.
    "post_blackboard": (
        lambda a: (str(a.get("kind") or "").strip().lower() == "rule"
                   and a.get("pinned") is True),
        lambda a: _content_target("rule", a.get("content") or ""),
    ),
}


def classify(tool_name: str, args: dict, *, read_only: bool,
             known: bool) -> tuple[str, str, str]:
    """Return (tier, operation, target). operation/target are set for
    CONFIRM (the approval binding) and empty otherwise."""
    if not known or is_blacklisted(tool_name):
        return DENY, "", ""
    if emergency_stop_active() and not read_only:
        return DENY, "", ""
    rule = CONFIRM_RULES.get(tool_name)
    if rule is not None:
        predicate, target_of = rule
        try:
            if predicate(args or {}):
                return CONFIRM, f"mcp.{tool_name}", target_of(args or {})
        except Exception:
            # A malformed argument set must not slip past the gate; the
            # tool handler will reject it, but classify fail-closed first.
            return CONFIRM, f"mcp.{tool_name}", ""
    return ALLOW, "", ""


def base_tier(tool_name: str, *, read_only: bool, known: bool) -> str:
    """Tier shown in tools/list: CONFIRM when the tool has a gated variant,
    DENY for blacklisted/unknown, otherwise ALLOW."""
    if not known or is_blacklisted(tool_name):
        return DENY
    if tool_name in CONFIRM_RULES:
        return CONFIRM
    return ALLOW
