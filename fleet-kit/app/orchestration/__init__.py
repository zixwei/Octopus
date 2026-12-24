"""Module 3 - Orchestration Layer (task lifecycle).

Task states: submitted -> working -> completed | failed | cancelled.
A task is never silently lost (principle 6): every transition is recorded
and the audit log keeps the history. Only Active agents can be assigned.

Who may request a transition (least privilege, so MCP hosts never need the
tenant admin key):

- tenant/admin credential: any legal transition (operator override)
- the task's assigned agent: working, completed, failed, cancelled
- the agent that created the task: cancelled only
- any other agent credential: nothing (403)
"""
import logging
import os
import uuid
from datetime import datetime, timedelta, timezone

from app import identity
from app.messaging import clean_surrogates, now_iso
from app import storage as db

logger = logging.getLogger("agent_fleet_hub.orchestration")

VALID_TRANSITIONS = {
    "submitted": {"working", "cancelled"},
    "working": {"completed", "failed", "cancelled"},
    "completed": set(),
    "failed": {"submitted"},
    "cancelled": set(),
}

ASSIGNEE_TARGETS = {"working", "completed", "failed", "cancelled", "submitted"}
CREATOR_TARGETS = {"cancelled"}


class TransitionConflict(ValueError):
    """The task changed between our read and our conditional write: a
    concurrent transition won the compare-and-set. Surfaced as HTTP 409."""


class SessionEventRejected(ValueError):
    """A session lifecycle event arrived for a task that cannot take it
    (a late event on a task already in a terminal state). Carries the
    state the task was in so the caller can audit the rejection.
    Surfaced as HTTP 409."""

    def __init__(self, task_id: str, current: str, outcome: str):
        super().__init__(
            f"task {task_id} is {current}; late session event ({outcome}) rejected"
        )
        self.task_id = task_id
        self.current = current
        self.outcome = outcome


# #y8q360 (whitepaper §7.3 lifecycle auto-start): the Hub derives task
# status from the session itself. A session starting counts as in
# progress; a normal end counts as done and its last reply is the
# report; an abnormal end counts as failed/cancelled, never done.
SESSION_OUTCOMES = {"normal": "completed", "failed": "failed", "cancelled": "cancelled"}
TERMINAL_STATUSES = {"completed", "failed", "cancelled"}


def session_started(task_id: str, acting_agent_id: str | None = None) -> tuple[str | None, dict]:
    """Derive working from a session starting.

    submitted -> working via the same CAS path as a manual transition.
    Already working is idempotent: the session is already counted as in
    progress, so the call succeeds with no second transition and no
    audit entry. A terminal task rejects the late event (audited by the
    caller as task.status.derived.rejected).

    acting_agent_id is the agent whose session started (Codex P2, PR #49):
    without it the task.status.changed sender falls back to "console"
    even though an authenticated agent performed the action. None keeps
    the old "console" behaviour for tenant/operator callers.

    Returns (from_status, task): from_status is None when no transition
    happened (already working), so the caller audits only transitions
    it actually performed (#y8q360 rework, issue 4).
    """
    task = db.get_task(task_id)
    if not task:
        raise ValueError(f"task {task_id} not found")
    if task["status"] == "working":
        return None, task
    if task["status"] in TERMINAL_STATUSES:
        raise SessionEventRejected(task_id, task["status"], "started")
    return transition(task_id, "working", acting_agent_id=acting_agent_id)


def session_ended(task_id: str, outcome: str, acting_agent_id: str | None = None) -> tuple[str, dict]:
    """Derive the terminal status from a session ending.

    outcome normal -> completed (the task agent's latest message, if any,
    is recorded as its report in the same atomic UPDATE; a message from
    anyone else is not the report, #cj8ni3); failed/cancelled ->
    failed/cancelled with no report. Only a working task can end, for any
    outcome; a submitted task never started (400), and a terminal task
    rejects the late event (audited by the caller as
    task.status.derived.rejected).

    acting_agent_id is the agent whose session ended (Codex P2, PR #49):
    the failed/cancelled path threads it into transition() so the
    task.status.changed sender is the acting agent, not "console". The
    normal path is unaffected -- complete_task_with_report already
    records the task's own agent as sender (D6).

    Returns (from_status, task): from_status is the state the CAS actually
    moved from, so the caller audits the real transition (#y8q360 rework,
    issue 2).
    """
    if outcome not in SESSION_OUTCOMES:
        raise ValueError(f"unknown session outcome {outcome}")
    task = db.get_task(task_id)
    if not task:
        raise ValueError(f"task {task_id} not found")
    if task["status"] in TERMINAL_STATUSES:
        raise SessionEventRejected(task_id, task["status"], outcome)
    if task["status"] != "working":
        # A session that never started cannot end, for any outcome; this
        # is an illegal transition (400), not a lost CAS race (409).
        raise ValueError(
            f"cannot end session for task {task_id} in status {task['status']}; "
            "only a working task can end"
        )
    target = SESSION_OUTCOMES[outcome]
    if target == "completed":
        if not db.complete_task_with_report(
            task_id, task["agent_id"], task["status"], now_iso()
        ):
            raise TransitionConflict(
                f"task {task_id} changed concurrently (was {task['status']}); re-read and retry"
            )
        return task["status"], get_task(task_id)
    return transition(task_id, target, acting_agent_id=acting_agent_id)


def create_task(
    tenant_id: str, agent_id: str, title: str, created_by_agent_id: str | None = None,
    task_class: str = "REQUIRED", task_id: str | None = None,
    group_id: str | None = None, relayed_from_task_id: str | None = None,
    body: str | None = None, client_idempotency_key: str | None = None,
    level: str = "normal", acceptance_criteria: str = "",
    parent_task_id: str | None = None, dispatch_depth: int = 0,
    project_id: str | None = None,
) -> dict:
    """Create (dispatch) a task. Returns the task dict plus "stored".

    #k0v13z (whitepaper v1.1 §7.3): this IS the async dispatch -- it
    returns as soon as the task is accepted (status submitted) and never
    waits for, or triggers, the assignee's work. With body, the task body
    message (event_type task.body) is written in the same transaction as
    the task. With client_idempotency_key, a retry within 7 days returns
    the original task with stored=False instead of creating a second one.
    """
    # F6r phase 2: clean at the creation boundary so the stored
    # row, envelope, audit detail and returned dict all agree
    # (pool bind cleaning is the backstop, not the echo fix).
    title = clean_surrogates(title)
    acceptance_criteria = clean_surrogates(acceptance_criteria or "")
    body = clean_surrogates(body) if body else body
    agent = db.get_agent(agent_id, tenant_id=tenant_id)
    if not agent:
        raise ValueError(f"agent {agent_id} not found")
    if agent["status"] != "Active":
        raise ValueError(f"agent {agent_id} is {agent['status']}, not Active")
    if task_id is None:
        task_id = str(uuid.uuid4())
    now = now_iso()
    # T09: one trace per task; messages on the task default to it.
    trace_id = str(uuid.uuid4())
    body_envelope = None
    if body:
        from app.messaging import build_envelope

        # Sender: the creating agent for an agent credential, else
        # "console" (tenant/operator; same rule as task.created). Written
        # by the Hub itself, so it does not go through the send-as
        # whitelist of POST /tasks/{id}/messages (design §2.2). The
        # message key is derived from the dispatch key, so a retried
        # dispatch can never yield a second body.
        body_envelope = build_envelope(
            tenant_id=tenant_id,
            sender_agent_id=created_by_agent_id or "console",
            recipient_agent_id=agent_id,
            task_id=task_id,
            event_type="task.body",
            payload={"text": body},
            client_idempotency_key=(
                f"dispatch:{client_idempotency_key}:body"
                if client_idempotency_key else None
            ),
            trace_id=trace_id,
            level=level,
        )
    stored_task_id, stored = db.insert_task(
        task_id, tenant_id, agent_id, title, "submitted", now, now,
        created_by_agent_id=created_by_agent_id,
        trace_id=trace_id,
        # T10: task class fixed at creation; never changed afterwards.
        task_class=task_class,
        group_id=group_id,
        # S1C11: relay chain; None for tasks not created by a relay.
        relayed_from_task_id=relayed_from_task_id,
        dispatch_key=client_idempotency_key,
        body_envelope=body_envelope,
        level=level,
        acceptance_criteria=acceptance_criteria or "",
        parent_task_id=parent_task_id,
        dispatch_depth=dispatch_depth,
        project_id=project_id,
    )
    task = dict(get_task(stored_task_id))
    if stored:
        from app import dispatch_score
        dispatch_score.record_task_event(task, "dispatched")
    # "stored" only appears for keyed dispatches, so responses of legacy
    # (un-keyed) callers keep exactly their previous shape.
    if client_idempotency_key:
        task["stored"] = stored
    return task


def find_dispatched_task(tenant_id: str, client_idempotency_key: str):
    """#k0v13z (design §2.4): the task an earlier dispatch with this key
    created in this tenant (7-day window), or None. Cross-tenant keys are
    never visible."""
    task_id = db.get_dispatch_task_id(tenant_id, client_idempotency_key)
    if task_id is None:
        return None
    task = get_task(task_id)
    if not task or task["tenant_id"] != tenant_id:
        return None
    return task


def get_task(task_id: str):
    return db.get_task(task_id)


def list_tasks(tenant_id: str | None = None, group_id: str | None = None,
               participant_agent_id: str | None = None, project_id: str | None = None,
               limit: int | None = 200, before_task_id: str | None = None,
               with_cursor: bool = False, updated_after=None):
    return db.list_tasks(tenant_id, group_id=group_id,
                         participant_agent_id=participant_agent_id,
                         project_id=project_id, limit=limit,
                         before_task_id=before_task_id, with_cursor=with_cursor,
                         updated_after=updated_after)


def count_tasks_filtered(tenant_id=None, group_id=None,
                         participant_agent_id=None, project_id=None,
                         before_task_id=None):
    return db.count_tasks_filtered(
        tenant_id, group_id=group_id,
        participant_agent_id=participant_agent_id, project_id=project_id,
        before_task_id=before_task_id)


def count_active_tasks(tenant_id: str | None = None,
                       participant_agent_id: str | None = None):
    return db.count_active_tasks(
        tenant_id, participant_agent_id=participant_agent_id)


def can_request_status(task: dict, auth: dict, status: str) -> bool:
    """Authorization only; legality of the transition is checked in set_status."""
    agent_id = auth.get("agent_id")
    if agent_id is None:
        return True
    if agent_id == task["agent_id"] and status in ASSIGNEE_TARGETS:
        return True
    if agent_id == task.get("created_by_agent_id") and status in CREATOR_TARGETS:
        return True
    return False


def can_send_as(tenant_id: str, sender_agent_id: str) -> bool:
    """P1-1a (Q1): may a tenant-key principal of `tenant_id` send a message
    on behalf of `sender_agent_id`? Only consulted for auth_kind == "tenant";
    agent-credential callers keep the "sender must equal self" rule in
    main.py. Fail-closed: a tenant absent from AI_FLEET_TENANT_SEND_AS
    may not send as any agent. Exception: "console" is the tenant
    owner's own client identity (not a registered agent), so a tenant
    key may always send as console; the whitelist only gates sending
    as real agents."""
    if sender_agent_id == "console":
        return True
    allowed = identity.tenant_send_as_map().get(tenant_id)
    if not allowed:
        return False
    return sender_agent_id in allowed


def can_delegate_task(tenant_id: str, creator_agent_id: str, assignee_agent_id: str) -> bool:
    """Legacy P1-1b (Q2) whitelist helper, kept for compatibility only.

    #qsbm6z superseded it: same-tenant agent dispatch is allowed by
    default and gated by check_agent_dispatch (can_dispatch switch +
    rate/depth caps), NOT by AI_FLEET_TASK_DELEGATION. Nothing on the
    dispatch path consults this helper any more."""
    tenant_map = identity.task_delegation_map().get(tenant_id)
    if not tenant_map:
        return False
    allowed_assignees = tenant_map.get(creator_agent_id)
    if not allowed_assignees:
        return False
    return assignee_agent_id in allowed_assignees


# --- #qsbm6z: agent-to-agent dispatch (owner order 2026-12-15) ---
# Same-tenant agents may dispatch to each other by default; the old
# AI_FLEET_TASK_DELEGATION whitelist no longer gates same-tenant pairs
# (can_delegate_task above stays as a legacy helper). The owner's
# per-agent can_dispatch switch (default ON, app-editable) is the gate,
# plus a rate limit and a dispatch-chain depth cap. R-01 approvals are
# untouched: dispatching never approves anything.

class DispatchDenied(Exception):
    """Agent dispatch refused; carries the HTTP status + clear detail."""

    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status = status
        self.detail = detail


def _dispatch_limit(env_name: str, default: int) -> int:
    try:
        value = int(os.environ.get(env_name, "") or default)
    except ValueError:
        return default
    return value if value > 0 else default


def dispatch_rate_per_minute() -> int:
    return _dispatch_limit("AI_FLEET_DISPATCH_RATE_PER_MINUTE", 30)


def dispatch_max_depth() -> int:
    return _dispatch_limit("AI_FLEET_DISPATCH_MAX_DEPTH", 5)


def _inferred_parent(tenant_id: str, creator_agent_id: str):
    """#qsbm6z review F2: the task a parent-less dispatch is chained
    from, inferred server-side. If the dispatcher is currently working
    an agent-dispatched task (dispatch_depth >= 1), dispatching onward
    -- to anyone, with or without parent_task_id -- is a chain
    dispatch from the deepest such held task. Without this, omitting
    parent_task_id reset every hop to depth 1 and an A->B->A->B loop
    never hit the depth cap. Tenant/operator-created work (depth 0)
    does not chain: dispatching out of owner-assigned work is a root
    dispatch (depth 1)."""
    held = [
        t for t in db.list_tasks(tenant_id, limit=None)
        if t.get("agent_id") == creator_agent_id
        and t.get("status") == "working"
        and int(t.get("dispatch_depth") or 0) >= 1
    ]
    if not held:
        return None
    return max(held, key=lambda t: (int(t.get("dispatch_depth") or 0),
                                    t.get("created_at") or ""))


def check_agent_dispatch(tenant_id: str, creator_agent_id: str,
                         assignee_agent_id: str | None = None,
                         parent_task_id: str | None = None,
                         extra_pending: int = 0) -> tuple[int, str | None]:
    """Gate one agent dispatch. Returns (dispatch_depth,
    effective_parent_task_id): depth 1 for a root dispatch, parent
    depth + 1 down a chain. The effective parent is the explicit
    parent_task_id, or -- when that is omitted (or shallower than the
    work the dispatcher is holding) -- the inferred parent from
    _inferred_parent, so the depth cap cannot be bypassed by leaving
    parent_task_id out. Callers must store the effective parent.

    Raises DispatchDenied: 403 can_dispatch off / assignee not in this
    tenant (unknown and cross-tenant are indistinguishable) / depth
    cap; 429 rate limit; 400 unknown parent task."""
    creator = db.get_agent(creator_agent_id, tenant_id=tenant_id)
    if creator is None:
        raise DispatchDenied(
            403,
            f"agent '{creator_agent_id}' not permitted to create task "
            f"for agent '{assignee_agent_id}'")
    if not creator.get("can_dispatch", 1):
        raise DispatchDenied(
            403,
            f"agent '{creator_agent_id}' can_dispatch is disabled by "
            f"the owner; dispatch to '{assignee_agent_id}' refused "
            f"(派活权限已关闭, 请主人在 app 里打开 can_dispatch)")
    if assignee_agent_id:
        if db.get_agent(assignee_agent_id, tenant_id=tenant_id) is None:
            raise DispatchDenied(
                403,
                f"agent '{creator_agent_id}' not permitted to create "
                f"task for agent '{assignee_agent_id}'")
    since = (datetime.now(timezone.utc) - timedelta(seconds=60)).isoformat()
    recent = db.count_recent_dispatches(tenant_id, creator_agent_id, since)
    if recent + extra_pending >= dispatch_rate_per_minute():
        raise DispatchDenied(
            429,
            f"agent '{creator_agent_id}' dispatch rate limit reached "
            f"({dispatch_rate_per_minute()}/minute); retry later")
    depth = 1
    effective_parent_id = None
    if parent_task_id:
        parent = db.get_task(parent_task_id)
        if parent is None or parent["tenant_id"] != tenant_id:
            raise DispatchDenied(400, "parent task not found")
        depth = int(parent.get("dispatch_depth") or 0) + 1
        effective_parent_id = parent_task_id
    inferred = _inferred_parent(tenant_id, creator_agent_id)
    if inferred is not None:
        inferred_depth = int(inferred.get("dispatch_depth") or 0) + 1
        if inferred_depth > depth:
            depth = inferred_depth
            effective_parent_id = inferred["task_id"]
    if depth > dispatch_max_depth():
        raise DispatchDenied(
            403,
            f"dispatch depth limit reached ({dispatch_max_depth()}); "
            f"chain dispatch refused (循环派活深度上限)")
    return depth, effective_parent_id


def record_agent_dispatch(tenant_id: str, creator_agent_id: str,
                          assignee_agent_id: str | None, kind: str,
                          ref_id: str) -> None:
    db.record_dispatch_log(tenant_id, creator_agent_id,
                           assignee_agent_id or "", kind, ref_id,
                           now_iso())


def set_status(task_id: str, status: str) -> dict:
    return transition(task_id, status)[1]


def transition(
    task_id: str, status: str, reason: str | None = None,
    acting_agent_id: str | None = None,
) -> tuple[str, dict]:
    """Like set_status, but also returns the status the compare-and-set
    actually moved from (what the audit entry must record as "from")."""
    # F6r-residual: clean before the CAS bind + ledger/outbox writes;
    # a raw lone surrogate 400s on the sqlite codec after the grant
    # was consumed, burning it. Binding already hashes the cleaned
    # form (payload_target/confirm_target), so this is unchanged.
    reason = clean_surrogates(reason)
    task_id = clean_surrogates(task_id)
    status = clean_surrogates(status)
    acting_agent_id = clean_surrogates(acting_agent_id)
    task = db.get_task(task_id)
    if not task:
        raise ValueError(f"task {task_id} not found")
    current = task["status"]
    if status not in VALID_TRANSITIONS.get(current, set()):
        raise ValueError(f"cannot move task {task_id} from {current} to {status}")
    # Atomic CAS: concurrent transitions cannot both succeed from the same state.
    # #yrqyzz: acting_agent_id (the push event's sender_agent_id, legacy
    # issue 3 -- "console" when the caller has no agent credential) rides
    # into the same CAS write so the outbox row is written in the same
    # transaction as the status change (legacy issue 2), not a second one.
    # #k0v13z (design §2.3): the failure reason is written by the SAME CAS
    # UPDATE (not a second connection), so the task.status.changed push
    # can carry it. S1C12 semantics unchanged: a move to "failed" records
    # the reason; a retry (failed -> submitted) clears it and counts one
    # performed retry -- both now inside set_task_status_atomic. The
    # re-read below carries failure_reason and attempt_count.
    if not db.set_task_status_atomic(
        task_id, current, status, now_iso(), acting_agent_id=acting_agent_id or "console",
        reason=reason if status in ("failed", "cancelled") else None,
    ):
        raise TransitionConflict(
            f"task {task_id} changed concurrently (was {current}); re-read and retry"
        )
    updated = get_task(task_id)
    from app import dispatch_score
    if status in ("completed", "failed"):
        dispatch_score.record_task_event(updated, status)
    elif current == "failed" and status == "submitted":
        dispatch_score.record_task_event(updated, "rework")
    return current, updated


# --- P0 fleet coordination (octopus.fleet) <-> Hub task lifecycle ---
#
# The P0 board (app/fleet.py) has its own task states. A Hub task linked to
# a P0 task (POST /fleet/tasks with hub_task_id) is moved FORWARD along
# VALID_TRANSITIONS to the mapped state; it is never moved backwards (a P0
# task returned to open after a lost lease leaves its Hub task working, the
# backup claims it and finishes it) and P0 states are never written into
# the Hub tasks table.
P0_TO_HUB_STATUS = {
    "open": "submitted",
    "pending_handoff": "submitted",
    "claimed": "working",
    "in_progress": "working",
    "blocked": "working",
    "in_review": "working",
    "done": "completed",
    "suspended": "submitted",
    "void": "cancelled",
}

# Legacy Hub status -> nine-state card label, for display/migration only.
# The Hub lifecycle itself is unchanged; a failed Hub task is an attempt
# outcome, so its card reads 待领 (open) again, never a tenth state.
HUB_TO_CARD_STATUS = {
    "submitted": "open",
    "working": "in_progress",
    "completed": "done",
    "failed": "open",
    "cancelled": "void",
}

# Forward paths only, each step a VALID_TRANSITIONS edge.
_FORWARD_PATHS = {
    ("submitted", "working"): ["working"],
    ("submitted", "completed"): ["working", "completed"],
    ("working", "completed"): ["completed"],
    ("submitted", "cancelled"): ["cancelled"],
    ("working", "cancelled"): ["cancelled"],
}


def hub_status_for(p0_status: str):
    return P0_TO_HUB_STATUS.get(p0_status)


def sync_hub_task_from_fleet(hub_task_id: str, p0_status: str, acting_agent_id: str | None = None):
    """Move one linked Hub task forward to the state its P0 task maps to.
    Returns the list of (from, to) transitions performed. A lost CAS race
    stops quietly (the winner already moved it); nothing here raises."""
    target = hub_status_for(p0_status)
    done = []
    if target is None:
        return done
    task = db.get_task(hub_task_id)
    if not task:
        return done
    for step in _FORWARD_PATHS.get((task["status"], target), []):
        try:
            previous, task = transition(hub_task_id, step, acting_agent_id=acting_agent_id)
        except (TransitionConflict, ValueError):
            break
        done.append((previous, step))
    return done


def fleet_lease_sweep():
    """No-AI routine pass over every tenant's P0 board: expired leases are
    returned (holder lost, attempt expired, task back to open), due
    defaults of reversible questions are applied, and action cards whose
    approval was decided but whose board write was lost are reconciled.
    Called from the Hub's background loop (main._start_fleet_sweep) and
    from POST /fleet/sweep."""
    from app import fleet, ledger

    result = fleet.sweep_all()
    # Delivery retries also cover tenants with no fleet board yet.
    ledger.retry_due()
    _prune_deliveries_hourly()
    return result


_last_delivery_prune = -3600.0  # first sweep prunes at once


def _prune_deliveries_hourly():
    # Terminal delivery rows past retention (acked/notice 30d,
    # undelivered 90d); hourly is plenty and keeps sweep cheap.
    global _last_delivery_prune
    import time as _time

    from app import storage as _db

    now = _time.monotonic()
    if now - _last_delivery_prune < 3600:
        return
    _last_delivery_prune = now
    try:
        _db.prune_deliveries()
    except Exception:
        # Never silent (M3): with savepoint semantics the failure
        # rolls back only prune's own writes, but it must be visible.
        logger.exception("hourly delivery prune failed")
