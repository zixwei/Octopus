from __future__ import annotations
import math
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
               "return_expired", "escalate", "action_card",
               "handoff_remind", "handoff_check", "handoff_reassign",
               "category", "question_default", "question_escalate",
               "stocktake")



# --- F5r: lone-surrogate sanitation -------------------------------------
# A stored JSON string can carry an unpaired surrogate ("\ud800" in a
# legacy/hand-edited FileStore file, or a direct Board API string).
# Python holds it happily, but every UTF-8 encode of it (FileStore.save,
# sqlite state_json, JSONResponse) raises UnicodeEncodeError, so one
# poisoned string froze persistence for the whole board. Every string
# entering a model, decoded from storage, or encoded back out is
# cleaned here: a valid high+low pair combines into its astral
# character, a lone surrogate becomes U+FFFD. U+FFFD is in board's
# blank-glyph set, so a surrogate-only six field stays gate-closed,
# and trust fields (kind/source/verdict/head/ids) containing it no
# longer exact-match anything real -- degradation is fail-closed,
# never a silent rewrite into a valid-looking value (stripping would
# turn "orig\ud800inal" into "original").
def clean_surrogates(value):
    """Replace lone surrogates with U+FFFD; combine valid pairs."""
    if not isinstance(value, str) or isinstance(value, Enum):
        return value
    if not any(0xD800 <= ord(ch) <= 0xDFFF for ch in value):
        return value
    out = []
    i = 0
    while i < len(value):
        code = ord(value[i])
        if 0xD800 <= code <= 0xDBFF and i + 1 < len(value) \
                and 0xDC00 <= ord(value[i + 1]) <= 0xDFFF:
            out.append(chr(0x10000 + ((code - 0xD800) << 10)
                           + (ord(value[i + 1]) - 0xDC00)))
            i += 2
        elif 0xD800 <= code <= 0xDFFF:
            out.append("\ufffd")
            i += 1
        else:
            out.append(value[i])
            i += 1
    return "".join(out)


def clean_surrogates_deep(value):
    """clean_surrogates over str/dict keys+values/list/tuple, recursively.
    Other objects (enums, datetimes, models) pass through untouched.
    Dict keys that collide after cleaning keep the last value, the same
    degradation json.loads already applies to duplicate keys."""
    # Round 11 B1-R1 sibling: a non-finite float in board state
    # (stored NaN/Infinity/1e999) degrades to None here, the same
    # pipeline as surrogates, instead of 500ing board render/save.
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, str):
        return clean_surrogates(value)
    if isinstance(value, dict):
        return {(clean_surrogates(k) if isinstance(k, str)
                 else clean_surrogates_deep(k)):
                clean_surrogates_deep(v) for k, v in value.items()}
    if isinstance(value, list):
        return [clean_surrogates_deep(v) for v in value]
    if isinstance(value, tuple):
        return tuple(clean_surrogates_deep(v) for v in value)
    return value


class _CleanModel:
    """Dataclass base: every attribute assignment is surrogate-cleaned,
    so construction and later mutation (t.title = ..., conclusion.head
    = ...) can never arm a save/encode crash. List appends bypass
    __setattr__; board cleans those entry points explicitly, and
    store._enc_board deep-cleans the encoded doc as the final guard."""

    def __setattr__(self, name, value):
        super().__setattr__(name, clean_surrogates_deep(value))


@dataclass
class Attempt(_CleanModel):
    id: str
    role: str
    started_at: datetime
    status: AttemptStatus = AttemptStatus.ACTIVE
    ended_at: Optional[datetime] = None
    note: str = ""


@dataclass
class Snapshot(_CleanModel):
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
class Event(_CleanModel):
    at: datetime
    role: str
    verb: str
    ref: str
    detail: str = ""

    def line(self) -> str:
        s = f"- {self.at.isoformat(timespec='minutes')} | {self.role} | {self.verb} | {self.ref}"
        return s + (f" | {self.detail}" if self.detail else "")


@dataclass
class Instruction(_CleanModel):
    """原始指令: kind=original is the owner's verbatim words (source=user);
    kind=relay is a member's paraphrase and must name its source, so a
    relay is never judged as if it were the owner's words."""
    text: str = ""
    kind: str = "original"      # original | relay
    source: str = "user"        # user for original; member name for relay


@dataclass
class Conclusion(_CleanModel):
    """结论绑定: a review/accept conclusion is only valid for the exact
    instruction version + head it was made against; either changing
    invalidates it (stale=True) until re-review."""
    instruction_version: int = 0
    head: str = ""
    verdict: str = ""           # delivered | accepted | returned
    by: str = ""
    stale: bool = False


@dataclass
class Task(_CleanModel):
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
    # F3-residual: decode dropped a blank/malformed entry from a
    # gate list (deliverables/criteria/non_goals/unresolved);
    # the surviving entries must not pass gates alone.
    six_field_partial: bool = False
    # Taskflow step 1 (v3 N3/N4). category: "" ordinary | "payment" |
    # "r01". The mark only decides expiry/reassign behaviour; it is not
    # and never substitutes for R-01 consent (CI+review+accept / user).
    category: str = ""
    handoff_at: Optional[datetime] = None   # pending_handoff since (ACK ladder clock)
    handoff_from: Optional[str] = None
    ack_stage: int = 0          # 0 none, 1 reminded, 2 checked, 3 settled
    reassigned_from: list = field(default_factory=list)  # barred from claim (409)
    claim_frozen: bool = False  # stocktake freeze (N4 存量处置)


@dataclass
class Heartbeat(_CleanModel):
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
class Question(_CleanModel):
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
    expires_at: Optional[datetime] = None   # N1: every Q expires
    default_executed: bool = False          # N1: 按默认执行 marker
    escalated: bool = False                 # N1: irreversible expiry escalation, once


@dataclass
class ActionCard(_CleanModel):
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


__all__ = ["clean_surrogates", "clean_surrogates_deep",
           "AgentStatus", "TaskStatus", "TASK_STATUS_LABELS", "LEGACY_STATUS_MAP",
           "TASK_TRANSITIONS", "migrate_task_status",
           "AttemptStatus", "ActionKind", "CardStatus",
           "EVENT_VERBS", "Attempt", "Snapshot", "Event", "Task", "Heartbeat", "Instruction", "Conclusion",
           "Question", "ActionCard"]
