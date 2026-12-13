"""Hub event push for agents: long-poll wait instead of high-frequency polling.

An agent with a process (the realtime tier) holds one
``GET /agents/me/wait?since=<seq>&timeout=<seconds>`` request open. The
Hub parks it on a condition variable -- zero tokens, zero requests --
until a wake addressed to that agent lands, then returns immediately.
On timeout it returns an empty batch and the agent re-waits; that is
one request per timeout window (default 25s, max 55s), not a poll loop.

Wake priority tiers (唤醒权分级) decide what may break the wait:

- ``urgent``  急活: task assignment, group @mention. Returns at once.
- ``normal``  普通: a task message addressed to the agent. Returns at
  once (the coalescing for webhook delivery lives in wake_notify).
- ``notice``  通知: group message without @. Ledger only -- it never
  breaks a wait by itself; it rides along (piggyback) on the next
  urgent/normal batch, and stays readable via inbox/ledger meanwhile.
  全推等于没推: notices must not flush an agent's context.

Dedup/merge (防唤醒风暴): repeated signals with the same
(reason, task_id, group_chat_id) inside ``DEDUP_WINDOW_SECONDS`` merge
into one ring entry with an incremented ``count`` instead of waking
the agent once per message. The per-agent hourly wake budget that
caps webhook dispatch lives in wake_notify; this module caps memory
with a bounded ring per agent.

State is process-local on purpose (single uvicorn worker, same
assumption as app/events.py): the ring is a wake accelerator, not the
ledger. The durable record of work remains tasks/messages/hub_events;
an agent that misses a wake (Hub restart, ring eviction) recovers by
reading its inbox, exactly like a missed webhook today.
"""
import threading
import time
from collections import deque
from datetime import datetime, timezone

PRIORITIES = ("notice", "normal", "urgent")
WAKEABLE = frozenset({"urgent", "normal"})
DEDUP_WINDOW_SECONDS = 60
RING_MAX = 200
MAX_TIMEOUT_SECONDS = 55


def _rank(priority):
    return PRIORITIES.index(priority) if priority in PRIORITIES else 1


class _AgentBox:
    __slots__ = ("cond", "ring", "next_seq")

    def __init__(self):
        self.cond = threading.Condition()
        self.ring = deque(maxlen=RING_MAX)
        self.next_seq = 1


_lock = threading.Lock()
_boxes = {}  # (tenant_id, agent_id) -> _AgentBox


def _box(tenant_id, agent_id):
    key = (tenant_id, agent_id)
    with _lock:
        box = _boxes.get(key)
        if box is None:
            box = _AgentBox()
            _boxes[key] = box
        return box


def reset_for_tests():
    with _lock:
        _boxes.clear()


def signal(tenant_id, agent_id, priority, reason, *, task_id=None,
           group_chat_id=None, sender_agent_id=None):
    """Record one wake signal and break any parked wait it may break.

    Returns the ring entry (merged entries keep their original seq).
    Never raises into the caller: push is an accelerator, the ledger
    write that triggered it has already happened."""
    if priority not in PRIORITIES:
        priority = "normal"
    box = _box(tenant_id, agent_id)
    now = time.monotonic()
    with box.cond:
        for entry in reversed(box.ring):
            if now - entry["_mono"] > DEDUP_WINDOW_SECONDS:
                break
            if (entry["reason"] == reason
                    and entry["task_id"] == task_id
                    and entry["group_chat_id"] == group_chat_id):
                entry["count"] += 1
                if _rank(priority) > _rank(entry["priority"]):
                    entry["priority"] = priority
                entry["sender_agent_id"] = sender_agent_id
                entry["_mono"] = now
                entry["occurred_at"] = datetime.now(timezone.utc).isoformat()
                if entry["priority"] in WAKEABLE:
                    box.cond.notify_all()
                return _public(entry)
        entry = {
            "seq": box.next_seq,
            "priority": priority,
            "reason": reason,
            "task_id": task_id,
            "group_chat_id": group_chat_id,
            "sender_agent_id": sender_agent_id,
            "count": 1,
            "occurred_at": datetime.now(timezone.utc).isoformat(),
            "_mono": now,
        }
        box.next_seq += 1
        box.ring.append(entry)
        if priority in WAKEABLE:
            box.cond.notify_all()
        return _public(entry)


def _public(entry):
    return {k: v for k, v in entry.items() if not k.startswith("_")}


def wait(tenant_id, agent_id, since=0, timeout=25):
    """Park until a wakeable signal newer than ``since`` lands.

    Returns {"wakes": [...], "latest_seq": int, "timed_out": bool}.
    Notice-only signals never break the wait and are not returned on
    timeout (latest_seq stays at ``since`` so they piggyback on the
    next wakeable batch). timeout is clamped to [0, 55]."""
    timeout = max(0, min(int(timeout), MAX_TIMEOUT_SECONDS))
    since = max(0, int(since or 0))
    box = _box(tenant_id, agent_id)
    deadline = time.monotonic() + timeout
    with box.cond:
        while True:
            fresh = [e for e in box.ring if e["seq"] > since]
            if any(e["priority"] in WAKEABLE for e in fresh):
                return {
                    "wakes": [_public(e) for e in fresh],
                    "latest_seq": fresh[-1]["seq"],
                    "timed_out": False,
                }
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return {"wakes": [], "latest_seq": since, "timed_out": True}
            box.cond.wait(timeout=remaining)


def pending(tenant_id, agent_id, since=0):
    """Non-blocking snapshot (tests / status): entries newer than since."""
    box = _box(tenant_id, agent_id)
    with box.cond:
        return [_public(e) for e in box.ring if e["seq"] > (since or 0)]
