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
    OPEN = "open"
    CLAIMED = "claimed"
    IN_PROGRESS = "in_progress"
    BLOCKED = "blocked"
    IN_REVIEW = "in_review"
    DONE = "done"
    SUSPENDED = "suspended"
    VOID = "void"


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
               "accept_done", "suspend", "void", "escalate", "action_card")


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
    version: int = 0   # bumped on every write; use as compare-and-swap in a DB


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


__all__ = ["AgentStatus", "TaskStatus", "AttemptStatus", "ActionKind", "CardStatus",
           "EVENT_VERBS", "Attempt", "Snapshot", "Event", "Task", "Heartbeat",
           "Question", "ActionCard"]
