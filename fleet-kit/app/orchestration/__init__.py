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
import uuid

from app import identity
from app.messaging import now_iso
from app import storage as db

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
) -> dict:
    agent = db.get_agent(agent_id, tenant_id=tenant_id)
    if not agent:
        raise ValueError(f"agent {agent_id} not found")
    if agent["status"] != "Active":
        raise ValueError(f"agent {agent_id} is {agent['status']}, not Active")
    if task_id is None:
        task_id = str(uuid.uuid4())
    now = now_iso()
    db.insert_task(
        task_id, tenant_id, agent_id, title, "submitted", now, now,
        created_by_agent_id=created_by_agent_id,
        # T09: one trace per task; messages on the task default to it.
        trace_id=str(uuid.uuid4()),
        # T10: task class fixed at creation; never changed afterwards.
        task_class=task_class,
        group_id=group_id,
        # S1C11: relay chain; None for tasks not created by a relay.
        relayed_from_task_id=relayed_from_task_id,
    )
    return get_task(task_id)


def get_task(task_id: str):
    return db.get_task(task_id)


def list_tasks(tenant_id: str | None = None, group_id: str | None = None):
    return db.list_tasks(tenant_id, group_id=group_id)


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
    may not send as any agent."""
    allowed = identity.tenant_send_as_map().get(tenant_id)
    if not allowed:
        return False
    return sender_agent_id in allowed


def can_delegate_task(tenant_id: str, creator_agent_id: str, assignee_agent_id: str) -> bool:
    """P1-1b (Q2): may `creator_agent_id` (an agent credential) create a task
    assigned to `assignee_agent_id`? Only consulted for auth_kind == "agent";
    tenant-key and operator callers are not subject to this whitelist.
    Fail-closed: a creator absent from AI_FLEET_TASK_DELEGATION for this
    tenant may not delegate to anyone, including itself."""
    tenant_map = identity.task_delegation_map().get(tenant_id)
    if not tenant_map:
        return False
    allowed_assignees = tenant_map.get(creator_agent_id)
    if not allowed_assignees:
        return False
    return assignee_agent_id in allowed_assignees


def set_status(task_id: str, status: str) -> dict:
    return transition(task_id, status)[1]


def transition(
    task_id: str, status: str, reason: str | None = None,
    acting_agent_id: str | None = None,
) -> tuple[str, dict]:
    """Like set_status, but also returns the status the compare-and-set
    actually moved from (what the audit entry must record as "from")."""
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
    if not db.set_task_status_atomic(
        task_id, current, status, now_iso(), acting_agent_id=acting_agent_id or "console",
    ):
        raise TransitionConflict(
            f"task {task_id} changed concurrently (was {current}); re-read and retry"
        )
    # S1C12: minimal retry primitive. Record the failure reason on a
    # successful move to "failed"; on a successful retry (failed ->
    # submitted) clear it and count one performed retry. The re-read
    # below then carries failure_reason and attempt_count.
    if status == "failed" and reason is not None:
        db.set_task_failure_reason(task_id, reason)
    if current == "failed" and status == "submitted":
        db.clear_failure_reason_and_bump_attempts(task_id)
    return current, get_task(task_id)
