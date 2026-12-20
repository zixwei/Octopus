"""5. Wake discipline: whitelist wakes, decision-only user notifications,
model tier per step. Pure functions for the app's A2A/MCP message router."""
from __future__ import annotations
from typing import Optional

WAKE_REASONS = frozenset({
    "mentioned",            # @role in Crosswalk
    "own_task_changed",     # a task card this role holds changed
    "own_q_or_card_reply",  # reply on a Q / action card this role raised
    "reminder_due",         # reminder the role set itself
    "dependency_done",      # a task this role waits on completed
})

USER_NOTIFY_REASONS = frozenset({
    "question_for_user",      # a Q whose resolver is the user
    "action_card_for_user",   # an action card whose confirmer is the user
    "escalation_unresolved",  # breaker escalation the lead could not solve
    "awaiting_user_review",   # task in review with the user as acceptor
})


def should_wake(role: str, reason: str, *, channel: Optional[str] = None,
                own_channels: frozenset = frozenset(), muted: frozenset = frozenset()) -> bool:
    """Anything off the whitelist (e.g. 'see what others are doing') never wakes.
    A mention always wakes, even in a muted channel; other traffic in a muted
    channel or outside the role's own topics does not."""
    if reason not in WAKE_REASONS:
        return False
    if reason == "mentioned":
        return True
    if channel and (channel in muted or (own_channels and channel not in own_channels)):
        return False
    return True


def should_notify_user(reason: str) -> bool:
    """Progress is never pushed to the user."""
    return reason in USER_NOTIFY_REASONS


TIER_OF_KIND = {
    "light": {"heartbeat", "status", "format", "fill_template", "lookup"},
    "medium": {"code", "write", "organize", "research"},
    "heavy": {"interface", "split", "ruling", "review", "reroute"},
}
ORDER = ["light", "medium", "heavy"]


def choose_model_tier(step_kind: str, failures: int = 0) -> str:
    """Start at the step's tier (unknown kinds: medium), +1 tier per failure, capped at heavy."""
    base = next((t for t, kinds in TIER_OF_KIND.items() if step_kind in kinds), "medium")
    return ORDER[min(ORDER.index(base) + max(failures, 0), len(ORDER) - 1)]


def event_wake_targets(board, event) -> list:
    """Map a board event to the (role, reason) pairs allowed to wake."""
    from .constants import LEAD_ROLE
    out = []
    task_id = event.ref.split("#")[0]
    t = board.tasks.get(task_id)
    if t and t.holder and t.holder != event.role:
        out.append((t.holder, "own_task_changed"))
    if event.verb in ("handoff_remind", "handoff_check") and t \
            and t.assignee and t.assignee != event.role:
        out.append((t.assignee, "own_task_changed"))
    if event.verb in ("handoff_reassign", "mark_lost_and_return",
                      "return_expired", "stocktake",
                      "question_escalate", "question_default"):
        detail = event.detail or ""
        q = None
        for word in detail.replace("(", " ").replace(")", " ").split():
            if word.startswith("Q-"):
                q = board.questions.get(word)
                break
        if q is None and (event.ref or "").startswith("Q-"):
            q = board.questions.get(event.ref)
        if q is not None and q.resolver not in ("user", "owner"):
            out.append((q.resolver, "own_q_or_card_reply"))
        elif t and t.assignee and t.assignee != event.role:
            out.append((t.assignee, "own_task_changed"))
    if event.verb == "handoff" and t and t.assignee and t.assignee != event.role:
        # G-20: the designated next holder is woken to ACK (claim) the card.
        out.append((t.assignee, "own_task_changed"))
    if event.ref.startswith("Q-"):
        q = board.questions.get(event.ref)
        if q and q.raised_by != event.role:
            out.append((q.raised_by, "own_q_or_card_reply"))
    if event.ref.startswith("A-"):
        # B6: an action-card decision wakes its proposer.
        c = board.cards.get(event.ref)
        if c and c.proposed_by != event.role:
            out.append((c.proposed_by, "own_q_or_card_reply"))
    if event.verb == "accept_done":
        for other in board.tasks.values():
            if task_id in other.depends_on:
                # B6: wake the dependent task's current holder; if it has
                # none, wake the lead instead of a stale last-attempt role.
                out.append(((other.holder or LEAD_ROLE), "dependency_done"))
    return out
