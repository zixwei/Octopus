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


def transition(task_id: str, status: str, reason: str | None = None) -> tuple[str, dict]:
    """Like set_status, but also returns the status the compare-and-set
    actually moved from (what the audit entry must record as "from")."""
    task = db.get_task(task_id)
    if not task:
        raise ValueError(f"task {task_id} not found")
    current = task["status"]
    if status not in VALID_TRANSITIONS.get(current, set()):
        raise ValueError(f"cannot move task {task_id} from {current} to {status}")
    # Atomic CAS: concurrent transitions cannot both succeed from the same state.
    if not db.set_task_status_atomic(task_id, current, status, now_iso()):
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
