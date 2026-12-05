"""T10 budget limit / over-budget pause.

Unit: USD cents, integer. LIMIT is owner-set, never hardcoded.
Authoritative cost source: platform metering records
(storage.metering_records); internal token estimates are not a cost source.
Task class is fixed at creation: REQUIRED / NON_ESSENTIAL, and cannot
change afterwards.
"""
import uuid

from app import storage

TASK_CLASS_REQUIRED = "REQUIRED"
TASK_CLASS_NON_ESSENTIAL = "NON_ESSENTIAL"
TASK_CLASSES = (TASK_CLASS_REQUIRED, TASK_CLASS_NON_ESSENTIAL)

WORK_KIND_AUDIT = "audit"


class BudgetExceeded(Exception):
    """Over-budget refusal: main.py maps it to HTTP 403 + error code budget_exceeded."""

    def __init__(self, tenant_id, task_id=None, trace_id=None, usage_cents=0, limit_cents=None):
        super().__init__("budget_exceeded")
        self.tenant_id = tenant_id
        self.task_id = task_id
        self.trace_id = trace_id
        self.usage_cents = usage_cents
        self.limit_cents = limit_cents


def get_budget_summary(tenant_id):
    """GET /budgets/{tenant_id}: usage / limit / remaining (integer cents).
    limit/remaining are None when no LIMIT is set."""
    budget = storage.get_budget(tenant_id)
    usage = storage.get_usage_cents(tenant_id)
    limit_cents = budget["limit_cents"] if budget else None
    remaining = (limit_cents - usage) if limit_cents is not None else None
    return {"tenant_id": tenant_id, "usage_cents": usage,
            "limit_cents": limit_cents, "remaining_cents": remaining}


def set_limit(tenant_id, limit_cents):
    """PUT /budgets/{tenant_id}/limit: set LIMIT (ValueError -> 400 in main.py)."""
    return storage.set_budget_limit(tenant_id, limit_cents)


def record_cost(tenant_id, task_id, amount_cents, trace_id=None):
    """Record one platform metering cost, plus a budget_events cost row.
    Returns the usage (cents) after recording."""
    storage.record_metering(tenant_id, amount_cents, task_id=task_id)
    usage = storage.get_usage_cents(tenant_id)
    budget = storage.get_budget(tenant_id)
    storage.insert_budget_event(
        tenant_id, "cost", task_id=task_id, trace_id=trace_id,
        amount_cents=amount_cents, usage_after_cents=usage,
        limit_cents=budget["limit_cents"] if budget else None,
        detail={"task_id": task_id, "tenant_id": tenant_id, "trace_id": trace_id},
    )
    return usage


def record_pause(tenant_id, task_id, trace_id, usage_cents, limit_cents, reason="budget_exceeded"):
    """Pause event: a budget_events row with task_id / tenant_id / trace_id."""
    return storage.insert_budget_event(
        tenant_id, "pause", task_id=task_id, trace_id=trace_id,
        amount_cents=0, usage_after_cents=usage_cents, limit_cents=limit_cents,
        detail={"task_id": task_id, "tenant_id": tenant_id, "trace_id": trace_id, "reason": reason},
    )


def is_allowed(tenant_id, task_class, work_kind=None, cost_cents=0):
    """Allow / deny check (no side effects, returns a bool).

    - REQUIRED is always allowed; audit / data-integrity work
      (work_kind == "audit") is always allowed.
    - No LIMIT set: allowed.
    - NON_ESSENTIAL: allowed while usage < limit and usage + cost <= limit;
      exactly reaching the limit (usage + cost == limit) is allowed;
      usage already >= limit, or usage + cost > limit, is refused.
    """
    if task_class not in TASK_CLASSES:
        raise ValueError("task_class must be REQUIRED or NON_ESSENTIAL")
    if task_class == TASK_CLASS_REQUIRED or work_kind == WORK_KIND_AUDIT:
        return True
    budget = storage.get_budget(tenant_id)
    if budget is None:
        return True
    usage = storage.get_usage_cents(tenant_id)
    return usage < budget["limit_cents"] and usage + int(cost_cents) <= budget["limit_cents"]


def check_allowed_or_raise(tenant_id, task_class, work_kind=None, cost_cents=0,
                           task_id=None, trace_id=None):
    """Enforcing check: on refusal, write the pause event first, then raise
    BudgetExceeded. Do NOT call audit.record() here for the 403: the global
    StarletteHTTPException handler auto-audits 401/403/404/409/429."""
    if is_allowed(tenant_id, task_class, work_kind=work_kind, cost_cents=cost_cents):
        return True
    budget = storage.get_budget(tenant_id)
    usage = storage.get_usage_cents(tenant_id)
    limit_cents = budget["limit_cents"] if budget else None
    record_pause(tenant_id, task_id, trace_id, usage, limit_cents)
    raise BudgetExceeded(tenant_id, task_id=task_id, trace_id=trace_id,
                         usage_cents=usage, limit_cents=limit_cents)


def new_trace_id():
    return uuid.uuid4().hex
