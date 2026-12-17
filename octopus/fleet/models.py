from __future__ import annotations
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Optional


class AgentStatus(str, Enum):
    WORKING = "working"   # holds a lease, progressing
    BLOCKED = "blocked"   # holds a lease, waiting on a registered Q
    IDLE = "idle"         # no lease, no token spend, no heartbeat needed
    DONE = "done"         # just delivered, waiting for review / next task
    LOST = "lost"         # lease expired; set by others only


class TaskStatus(str, Enum):
    # The nine task-card states (RULES G-05), English enum + Chinese label.
    OPEN = "open"                          # 待领
    PENDING_HANDOFF = "pending_handoff"    # 待接手 (designated next holder only)
    CLAIMED = "claimed"                    # 已领
    IN_PROGRESS = "in_progress"
    BLOCKED = "blocked"                    # 卡住
    IN_REVIEW = "in_review"                # 待审
    DONE = "done"                          # 完成
    SUSPENDED = "suspended"                # 挂起
    VOID = "void"                          # 作废


TASK_STATUS_LABELS = {
    TaskStatus.OPEN: "待领",
    TaskStatus.PENDING_HANDOFF: "待接手",
    TaskStatus.CLAIMED: "已领",
    TaskStatus.IN_PROGRESS: "进行中",
    TaskStatus.BLOCKED: "卡住",
    TaskStatus.IN_REVIEW: "待审",
    TaskStatus.DONE: "完成",
    TaskStatus.SUSPENDED: "挂起",
    TaskStatus.VOID: "作废",
}

# Legacy status migration (old Hub / board vocabularies -> nine states).
# Hub tasks keep their own submitted/working/completed/failed/cancelled
# lifecycle; this map is only for reading old fleet-board JSON and for
# labelling a Hub status in nine-state terms. "failed" is an attempt
# outcome, not a card state: the card goes back to 待领 for a new attempt.
LEGACY_STATUS_MAP = {
    "submitted": TaskStatus.OPEN,
    "working": TaskStatus.IN_PROGRESS,
    "completed": TaskStatus.DONE,
    "failed": TaskStatus.OPEN,
    "cancelled": TaskStatus.VOID,
    "canceled": TaskStatus.VOID,
    "pending": TaskStatus.OPEN,
    "todo": TaskStatus.OPEN,
    "待领": TaskStatus.OPEN,
    "待接手": TaskStatus.PENDING_HANDOFF,
    "已领": TaskStatus.CLAIMED,
    "进行中": TaskStatus.IN_PROGRESS,
    "卡住": TaskStatus.BLOCKED,
    "待审": TaskStatus.IN_REVIEW,
    "完成": TaskStatus.DONE,
    "挂起": TaskStatus.SUSPENDED,
    "作废": TaskStatus.VOID,
}


def migrate_task_status(value) -> "TaskStatus":
    """Nine-state value, legacy English, or Chinese label -> TaskStatus."""
    if isinstance(value, TaskStatus):
        return value
    key = str(value).strip()
    try:
        return TaskStatus(key.lower())
    except ValueError:
        pass
    if key in LEGACY_STATUS_MAP:
        return LEGACY_STATUS_MAP[key]
    if key.lower() in LEGACY_STATUS_MAP:
        return LEGACY_STATUS_MAP[key.lower()]
    raise ValueError(f"unknown task status {value!r}")


# Legal card transitions (G-05/G-20/G-36/G-37). Anything not listed is
# rejected: e.g. open -> done (must claim, deliver, be reviewed),
# done/void -> anything (terminal), in_review -> claimed.
TASK_TRANSITIONS = {
    TaskStatus.OPEN: {TaskStatus.PENDING_HANDOFF, TaskStatus.CLAIMED,
                      TaskStatus.SUSPENDED, TaskStatus.VOID},
    TaskStatus.PENDING_HANDOFF: {TaskStatus.CLAIMED, TaskStatus.OPEN,
                                 TaskStatus.SUSPENDED, TaskStatus.VOID},
    TaskStatus.CLAIMED: {TaskStatus.IN_PROGRESS, TaskStatus.BLOCKED,
                         TaskStatus.PENDING_HANDOFF, TaskStatus.OPEN,
                         TaskStatus.IN_REVIEW, TaskStatus.SUSPENDED,
                         TaskStatus.VOID},
    TaskStatus.IN_PROGRESS: {TaskStatus.BLOCKED, TaskStatus.PENDING_HANDOFF,
                             TaskStatus.OPEN, TaskStatus.IN_REVIEW,
                             TaskStatus.SUSPENDED, TaskStatus.VOID},
    TaskStatus.BLOCKED: {TaskStatus.IN_PROGRESS, TaskStatus.PENDING_HANDOFF,
                         TaskStatus.OPEN, TaskStatus.IN_REVIEW,
                         TaskStatus.SUSPENDED, TaskStatus.VOID},
    TaskStatus.IN_REVIEW: {TaskStatus.DONE, TaskStatus.OPEN, TaskStatus.VOID},
    TaskStatus.SUSPENDED: {TaskStatus.OPEN, TaskStatus.PENDING_HANDOFF,
                           TaskStatus.VOID},
    TaskStatus.DONE: set(),
    TaskStatus.VOID: set(),
}


class AttemptStatus(str, Enum):
    ACTIVE = "active"
    EXPIRED = "expired"
    RELEASED = "released"
    FAILED = "failed"
    DELIVERED = "delivered"
    STALE_DELIVERY = "stale"   # delivered after losing the lease -> reference only


class ActionKind(str, Enum):
    IRREVERSIBLE = "irreversible"  # delete, force-push, merge main, publish/send out
    SPEND = "spend"                # paid API, purchase, over quota
    OVERREACH = "overreach"        # permissions, settings, others' content


class CardStatus(str, Enum):
    PENDING = "pending"
    CONFIRMED = "confirmed"
    REJECTED = "rejected"
    EXECUTED = "executed"


EVENT_VERBS = ("claim", "release", "mark_lost_and_return", "block", "unblock",
               "breaker_switch", "split", "deliver", "return_for_changes",
               "accept_done", "suspend", "resume", "void", "handoff",
               "return_expired", "escalate", "action_card")


@dataclass
class Attempt:
    id: str
    role: str
    started_at: datetime
    status: AttemptStatus = AttemptStatus.ACTIVE
    ended_at: Optional[datetime] = None
    note: str = ""


@dataclass
class Snapshot:
    goal: str = ""
    acceptance: list = field(default_factory=list)
    done: list = field(default_factory=list)
    failed: list = field(default_factory=list)      # "[method] what -> why (#n)"
    decisions: list = field(default_factory=list)
    blocker: str = "none"
    next_steps: list = field(default_factory=list)
    cautions: list = field(default_factory=list)
    updated_at: Optional[datetime] = None
    updated_by: str = ""
    attempt_id: str = ""


@dataclass
class Event:
    at: datetime
    role: str
    verb: str
    ref: str
    detail: str = ""

    def line(self) -> str:
        s = f"- {self.at.isoformat(timespec='minutes')} | {self.role} | {self.verb} | {self.ref}"
        return s + (f" | {self.detail}" if self.detail else "")


@dataclass
class Instruction:
    """原始指令: kind=original is the owner's verbatim words (source=user);
    kind=relay is a member's paraphrase and must name its source, so a
    relay is never judged as if it were the owner's words."""
    text: str = ""
    kind: str = "original"      # original | relay
    source: str = "user"        # user for original; member name for relay


@dataclass
class Conclusion:
    """结论绑定: a review/accept conclusion is only valid for the exact
    instruction version + head it was made against; either changing
    invalidates it (stale=True) until re-review."""
    instruction_version: int = 0
    head: str = ""
    verdict: str = ""           # delivered | accepted | returned
    by: str = ""
    stale: bool = False


@dataclass
class Task:
    id: str
    title: str
    depends_on: list = field(default_factory=list)   # task ids or Q ids
    status: TaskStatus = TaskStatus.OPEN
    holder: Optional[str] = None
    current_attempt: Optional[str] = None
    lease_expires: Optional[datetime] = None
    lease_length: Optional[object] = None
    attempts: list = field(default_factory=list)
    snapshot: Snapshot = field(default_factory=Snapshot)
    events: list = field(default_factory=list)
    method_failures: dict = field(default_factory=dict)
    banned_methods: list = field(default_factory=list)
    reference_outputs: list = field(default_factory=list)
    parent: Optional[str] = None
    dispatcher: Optional[str] = None   # 派单方: may accept/complete
    reviewer: Optional[str] = None     # 验收方: may accept/complete
    assignee: Optional[str] = None     # 待接手人 while PENDING_HANDOFF
    version: int = 0   # bumped on every write; use as compare-and-swap in a DB
    # Six-field card (2026-12-17 fleet consensus). Empty = legacy card.
    instruction: Instruction = field(default_factory=Instruction)
    deliverables: list = field(default_factory=list)        # [str]
    acceptance_criteria: list = field(default_factory=list) # [{text, check}] check=可测方法
    non_goals: list = field(default_factory=list)           # [{text, judge}] judge=可判定方法
    change_log: list = field(default_factory=list)          # [{at, by, change, impact, version}]
    instruction_version: int = 1
    priority: int = 0               # higher = claimed first
    blocking_release: bool = False  # 堵版: blocks claiming lower-priority cards
    unresolved: list = field(default_factory=list)  # 未决项: blocks claim/deliver/accept
    conclusion: Optional[Conclusion] = None
    claimed_instruction_version: Optional[int] = None  # version locked at claim
    restatement: str = ""           # executor restatement at claim
    # F3r: True once the card has carried six-field content. A seen
    # card whose fields later read all-empty was wiped, not legacy;
    # gates fail closed. Legacy cards never set it.
    six_field_seen: bool = False


@dataclass
class Heartbeat:
    role: str
    status: AgentStatus
    attempt_id: Optional[str]
    at: datetime
    lease_expires: Optional[datetime]
    progress: str = ""

    def line(self) -> str:
        f = lambda d: d.isoformat(timespec="minutes") if d else "-"
        return (f"HB | {self.role} | {self.status.value} | {self.attempt_id or '-'} | "
                f"{f(self.at)} | {f(self.lease_expires)} | {self.progress or '-'}")


@dataclass
class Question:
    id: str
    attempt_id: str
    raised_by: str
    text: str
    options: dict
    recommendation: str
    resolver: str
    reversible: bool
    default_option: Optional[str]
    default_at: Optional[datetime]
    raised_at: Optional[datetime] = None
    switched_to: Optional[str] = None
    resolution: Optional[str] = None
    resolved_by: Optional[str] = None


@dataclass
class ActionCard:
    id: str
    attempt_id: str
    proposed_by: str
    action: str
    kind: ActionKind
    impact: str
    if_not_done: str
    rollback: str
    confirmer: str
    status: CardStatus = CardStatus.PENDING
    decided_by: Optional[str] = None
    decided_at: Optional[datetime] = None
    reason: str = ""


__all__ = ["AgentStatus", "TaskStatus", "TASK_STATUS_LABELS", "LEGACY_STATUS_MAP",
           "TASK_TRANSITIONS", "migrate_task_status",
           "AttemptStatus", "ActionKind", "CardStatus",
           "EVENT_VERBS", "Attempt", "Snapshot", "Event", "Task", "Heartbeat", "Instruction", "Conclusion",
           "Question", "ActionCard"]
