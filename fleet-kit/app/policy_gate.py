"""Shared CONFIRM-tier approval gate for MCP and agent-credential REST.

One implementation of the spend rules so the two surfaces cannot drift:
a grant is spendable only by the exact requester it was requested by
(no tenant fallback: a tenant-requested approval is not a bearer token
for every agent in the tenant), only for the exact operation + bound
payload target, only once (atomic consume), and only within
mcp_policy.APPROVAL_TTL of the human decision. Callers validate their
arguments before calling enforce_confirm, and refund_confirm if the
handler then fails, so a grant is never burned by a call that could
not execute.
"""
from app import approvals as approvals_service
from app import mcp_policy


class PolicyRefusal(Exception):
    """CONFIRM refusal carrying the structured payload for the caller."""

    def __init__(self, payload: dict):
        super().__init__(payload.get("error", "approval_required"))
        self.payload = payload


def _audit(tenant_id, event, tool, detail):
    from app import observability as audit
    audit.record(tenant_id, event, tool, detail)


def _principal(requested_by, tenant_id):
    if requested_by == tenant_id:
        return {"kind": "tenant", "agent_id": None}
    return {"kind": "agent", "agent_id": requested_by}


def _pending(tenant_id, operation, target, requested_by, reason):
    """Reuse an identical pending request (same operation, bound target
    and exact requester) instead of flooding the approvals table."""
    pending = next(
        (r for r in approvals_service.list_approvals(tenant_id=tenant_id)
         if r.get("operation") == operation and r.get("target") == target
         and r.get("requested_by") == requested_by
         and r.get("status") == "pending"),
        None)
    if pending is None:
        pending = approvals_service.request_approval(
            tenant_id, operation, target, requested_by, reason=reason)
    return pending


def _spendable(row, operation, target, requested_by) -> bool:
    return bool(
        row
        and row.get("operation") == operation
        and row.get("target") == target
        and row.get("status") == "granted"
        and not row.get("used")
        and row.get("requested_by") == requested_by
        and not mcp_policy.approval_expired(row)
        and not mcp_policy.is_blacklisted(row.get("operation"))
    )


def enforce_confirm(*, tenant_id, requested_by, tool, operation, target,
                    reason, approval_id) -> str:
    """Consume a granted approval for this exact effect, or raise
    PolicyRefusal with a (reused) pending approval id. Returns the
    consumed approval id; refund it if the handler then fails."""
    if isinstance(approval_id, str) and approval_id.strip():
        row = approvals_service.get_approval(
            approval_id.strip(), tenant_id=tenant_id)
        if (_spendable(row, operation, target, requested_by)
                and approvals_service.consume_approval(row["approval_id"])):
            _audit(tenant_id, "mcp.policy.confirm_consumed", tool, {
                "tool": tool, "tier": mcp_policy.CONFIRM,
                "operation": operation, "target": target,
                "approval_id": row["approval_id"],
                "principal": _principal(requested_by, tenant_id),
            })
            return row["approval_id"]
    pending = _pending(tenant_id, operation, target, requested_by, reason)
    _audit(tenant_id, "mcp.policy.approval_required", tool, {
        "tool": tool, "tier": mcp_policy.CONFIRM, "operation": operation,
        "target": target, "approval_id": pending["approval_id"],
        "principal": _principal(requested_by, tenant_id),
    })
    raise PolicyRefusal({
        "error": "approval_required", "tier": mcp_policy.CONFIRM,
        "tool": tool, "operation": operation, "target": target,
        "approval_id": pending["approval_id"],
        "detail": "a human must grant this approval "
                  "(POST /approvals/{id}/approve), then retry the same "
                  "call with approval_id set",
    })


def try_consume_confirm(*, tenant_id, requested_by, tool, operation,
                        target, reason, approval_id):
    """Downgrade variant (mention dispatch): consume a granted approval
    if one is presented and spendable; otherwise create/reuse the
    pending approval for the urgent variant and return
    (None, pending_id) so the caller can execute at normal level and
    tell the caller how to get the urgent variant approved."""
    if isinstance(approval_id, str) and approval_id.strip():
        row = approvals_service.get_approval(
            approval_id.strip(), tenant_id=tenant_id)
        if (_spendable(row, operation, target, requested_by)
                and approvals_service.consume_approval(row["approval_id"])):
            _audit(tenant_id, "mcp.policy.confirm_consumed", tool, {
                "tool": tool, "tier": mcp_policy.CONFIRM,
                "operation": operation, "target": target,
                "approval_id": row["approval_id"],
                "principal": _principal(requested_by, tenant_id),
            })
            return row["approval_id"], None
    pending = _pending(tenant_id, operation, target, requested_by, reason)
    _audit(tenant_id, "mcp.policy.approval_required", tool, {
        "tool": tool, "tier": mcp_policy.CONFIRM, "operation": operation,
        "target": target, "approval_id": pending["approval_id"],
        "downgraded_to": "normal",
        "principal": _principal(requested_by, tenant_id),
    })
    return None, pending["approval_id"]


def refund_confirm(*, tenant_id, tool, approval_id) -> None:
    """Give a consumed grant back when the handler failed after the
    gate, so validation/handler failures do not burn approvals. The
    grant stays single-use: it was held (used=1) for the whole handler
    execution, so no concurrent replay could spend it meanwhile."""
    if not approval_id:
        return
    if approvals_service.unconsume_approval(approval_id):
        _audit(tenant_id, "mcp.policy.confirm_refunded", tool, {
            "tool": tool, "approval_id": approval_id,
        })
