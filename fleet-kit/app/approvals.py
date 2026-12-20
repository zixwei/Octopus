"""Module - Human approval for high-risk operations (Stage 1, item 15).

Approvals are tenant-scoped, single-use, and human-decided: an agent (or a
tenant) may request an approval, but only a tenant admin or the operator
may grant or deny it. The single, bounded exception is the workflow review
approval (workflow.step.review, spec §3): the engine names one reviewer
agent on it (reviewer_agent_id), and that agent, never the step's executor
or any other agent, may also decide it (workflows.is_designated_reviewer).
A granted approval authorizes exactly one execution
of the named operation; the operation's route consumes it. Without a
granted, unused approval the operation does not execute.
"""
import uuid

from app.messaging import now_iso
from app import mcp_policy
from app import storage as db


def request_approval(tenant_id, operation, target, requested_by, reason="",
                     reviewer_agent_id=None):
    """reviewer_agent_id is set only by the workflow engine (never from a
    request body): the one agent allowed to decide a workflow review."""
    approval_id = uuid.uuid4().hex
    created_at = now_iso()
    # F6r: reason excerpts caller text; a lone surrogate in it must
    # degrade, not crash the sqlite insert into HTTP 500.
    db.insert_approval(
        approval_id,
        tenant_id,
        mcp_policy.clean_surrogates(operation),
        mcp_policy.clean_surrogates(target),
        mcp_policy.clean_surrogates(requested_by),
        mcp_policy.clean_surrogates(reason),
        "pending",
        created_at,
        reviewer_agent_id=reviewer_agent_id,
    )
    return get_approval(approval_id)


def get_approval(approval_id, tenant_id=None):
    return db.get_approval(approval_id, tenant_id=tenant_id)


def list_approvals(tenant_id=None, status=None, limit=None, offset=0):
    return db.list_approvals(tenant_id=tenant_id, status=status,
                             limit=limit, offset=offset)


def approval_counts(tenant_id):
    return db.approval_counts(tenant_id)


def decide_approval(tenant_id, approval_id, granted, decided_by, reason=""):
    row = db.get_approval(approval_id, tenant_id=tenant_id)
    if row is None:
        raise ValueError("not found")
    if granted and mcp_policy.is_blacklisted(row.get("operation")):
        # DENY tier re-checked at decide time: a pre-existing or
        # internally created pending row for a blacklisted operation
        # (password_reset, export_credentials, charge, ...) can never
        # be granted, so no approval row can authorize one.
        raise ValueError("operation_blacklisted")
    if row["status"] != "pending":
        raise ValueError(
            f"cannot move approval {approval_id} from {row['status']}"
        )
    status = "granted" if granted else "denied"
    db.set_approval_decision(
        approval_id,
        status,
        mcp_policy.clean_surrogates(decided_by),
        now_iso(),
        mcp_policy.clean_surrogates(reason),
        tenant_id=tenant_id,
    )
    return get_approval(approval_id, tenant_id=tenant_id)


def consume_approval(approval_id):
    return db.consume_approval(approval_id)


def unconsume_approval(approval_id):
    """Refund a consumed grant after a proven no-effect duplicate
    (policy_gate.refund_no_effect_confirm). Handler failures never
    refund: the grant stays spent."""
    return db.unconsume_approval(approval_id)


# --- Standing "always allow" grants ---
#
# A tenant admin may pre-authorize a specific requester for a specific
# routine CONFIRM operation, so repeated calls stop requiring a human
# click per effect. Eligibility is deliberately narrow: only the
# messaging/status operations, never action cards, budget changes,
# workflow steps, or anything on the DENY blacklist (spend/delete).

ALWAYS_ALLOW_OPERATIONS = frozenset({
    "rest.send_task",
    "rest.send_message",
    "rest.group_send",
    "rest.post_blackboard",
    "rest.update_task_status",
    "mcp.send_task",
    "mcp.send_message",
    "mcp.group_send",
    "mcp.post_blackboard",
    "mcp.update_task_status",
})


def always_allow_eligible(operation) -> bool:
    """True when an operation may carry a standing grant: a normalized
    always-allow operation that is not on the DENY blacklist."""
    normalized = mcp_policy.normalize_operation(operation)
    return (normalized in ALWAYS_ALLOW_OPERATIONS
            and not mcp_policy.is_blacklisted(normalized))


def create_standing_grant(tenant_id, requested_by, operation, created_by):
    if not always_allow_eligible(operation):
        raise ValueError("operation_not_always_allow_eligible")
    if not isinstance(requested_by, str) or not requested_by.strip():
        # Malformed requester fails closed with ValueError, never a
        # NOT NULL crash at the storage layer (M4/M8).
        raise ValueError("requested_by_required")
    return db.insert_approval_grant(
        uuid.uuid4().hex,
        tenant_id,
        mcp_policy.clean_surrogates(requested_by),
        mcp_policy.normalize_operation(operation),
        mcp_policy.clean_surrogates(created_by),
        now_iso(),
    )


def list_standing_grants(tenant_id):
    return db.list_approval_grants(tenant_id)


def revoke_standing_grant(tenant_id, grant_id) -> bool:
    return db.delete_approval_grant(grant_id, tenant_id)


def standing_grant_for(tenant_id, requested_by, operation):
    """The standing grant matching this exact requester+operation, or
    None. Ineligible operations never match, even if a row exists."""
    if not always_allow_eligible(operation):
        return None
    if not isinstance(requested_by, str) or not requested_by:
        return None
    # M8: clean symmetrically with create (which stores cleaned), so a
    # surrogate-bearing requester matches its own grant instead of
    # silently never matching.
    return db.get_approval_grant(
        tenant_id, mcp_policy.clean_surrogates(requested_by),
        mcp_policy.normalize_operation(operation))


# --- P0 action cards (octopus.fleet) ride on this approval flow ---
#
# An action card is an approval with operation fleet.action_card, target =
# the card id, requested_by = the proposing agent. It is written in the
# same transaction as the board write that created the card and linked in
# fleet_action_approvals, so a hand-made approval with that operation can
# never confirm a card. It is decided through the normal
# POST /approvals/{id}/approve|deny routes, by the tenant's own key only
# (the user; never an agent, never the operator), and consumed exactly
# once by POST /fleet/action-cards/{card_id}/execute.

ACTION_CARD_OPERATION = "fleet.action_card"
RESERVED_OPERATIONS = frozenset({ACTION_CARD_OPERATION})


def is_action_card(row) -> bool:
    return bool(row) and row.get("operation") == ACTION_CARD_OPERATION


def action_card_reason(card) -> str:
    """Plain-language request line shown on the approvals page."""
    parts = [f"[{card.kind.value}] {card.action}"]
    if card.impact:
        parts.append(f"impact: {card.impact}")
    if card.if_not_done:
        parts.append(f"if not done: {card.if_not_done}")
    if card.rollback:
        parts.append(f"rollback: {card.rollback}")
    parts.append(f"attempt: {card.attempt_id}")
    return " | ".join(parts)


def request_action_card_approval_in_txn(conn, tenant_id, card):
    """Create the card's approval and its link on an open connection
    (no commit; the caller's board write owns the transaction)."""
    approval_id = uuid.uuid4().hex
    created_at = now_iso()
    db.insert_approval_in_txn(
        conn, approval_id, tenant_id, ACTION_CARD_OPERATION, card.id,
        card.proposed_by, action_card_reason(card), "pending", created_at,
    )
    db.insert_fleet_action_approval(conn, approval_id, tenant_id, card.id, created_at)
    return approval_id


def approval_for_card(tenant_id, card_id):
    link = db.get_fleet_action_approval_by_card(tenant_id, card_id)
    if link is None:
        return None
    return db.get_approval(link["approval_id"], tenant_id=tenant_id)


def card_for_approval(row):
    """The card id a decided approval confirms, or None when the approval
    is not a linked action card of its own tenant."""
    if not is_action_card(row):
        return None
    link = db.get_fleet_action_approval(row["approval_id"])
    if link is None or link["tenant_id"] != row["tenant_id"]:
        return None
    return link["card_id"]


# --- Internal-messaging backlog void ---
# Owner decision 2026-12-19: internal agent communication never needs
# human approval. Approvals requested before that exemption landed
# (rest.send_message / rest.group_send urgent variants) are stale:
# the message already landed at normal level, so granting now would
# authorize nothing useful and denying one by one is pure toil
# (2647 pending rows on 2026-12-20). Void them in bulk at startup;
# only these internal messaging operations, only while pending.
INTERNAL_MESSAGING_OPERATIONS = frozenset({
    "rest.send_message", "mcp.send_message",
    "rest.group_send", "mcp.group_send",
    "rest.send_task", "mcp.send_task",
})


def approve_all_routine(tenant_id, decided_by):
    """One-click approve: grant every pending routine approval of
    this tenant in one transaction (docs/decision-inbox-one-click-
    approval.md). Only ALWAYS_ALLOW_OPERATIONS exact spellings;
    action cards, budget, workflow, blacklist and spelling variants
    stay pending for individual review. Returns the granted rows
    plus the pending count left behind (all of it individual)."""
    ops = sorted(
        op for op in ALWAYS_ALLOW_OPERATIONS
        if not mcp_policy.is_blacklisted(op))
    rows = db.bulk_grant_pending_approvals(
        tenant_id, ops, decided_by, now_iso())
    remaining = approval_counts(tenant_id).get("pending", 0)
    return {"approved": len(rows), "rows": rows,
            "remaining_pending": remaining}


def void_pending_internal_messaging() -> int:
    """Deny every still-pending internal-messaging approval; returns
    the number voided. Idempotent: a second run voids zero."""
    return db.void_pending_approvals(
        sorted(INTERNAL_MESSAGING_OPERATIONS),
        decided_by="system:internal-messaging-void",
        decided_at=now_iso(),
    )
