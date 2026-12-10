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
from app import storage as db


def request_approval(tenant_id, operation, target, requested_by, reason="",
                     reviewer_agent_id=None):
    """reviewer_agent_id is set only by the workflow engine (never from a
    request body): the one agent allowed to decide a workflow review."""
    approval_id = uuid.uuid4().hex
    created_at = now_iso()
    db.insert_approval(
        approval_id,
        tenant_id,
        operation,
        target,
        requested_by,
        reason,
        "pending",
        created_at,
        reviewer_agent_id=reviewer_agent_id,
    )
    return get_approval(approval_id)


def get_approval(approval_id, tenant_id=None):
    return db.get_approval(approval_id, tenant_id=tenant_id)


def list_approvals(tenant_id=None):
    return db.list_approvals(tenant_id=tenant_id)


def decide_approval(tenant_id, approval_id, granted, decided_by, reason=""):
    row = db.get_approval(approval_id, tenant_id=tenant_id)
    if row is None:
        raise ValueError("not found")
    if row["status"] != "pending":
        raise ValueError(
            f"cannot move approval {approval_id} from {row['status']}"
        )
    status = "granted" if granted else "denied"
    db.set_approval_decision(
        approval_id,
        status,
        decided_by,
        now_iso(),
        reason,
        tenant_id=tenant_id,
    )
    return get_approval(approval_id, tenant_id=tenant_id)


def consume_approval(approval_id):
    return db.consume_approval(approval_id)
