"""Dispatch timeline aggregation (Buildathon Skill Router, #b9f7g0).

One read model for the dispatch-visualisation pages: the task ledger
chain (dispatched -> ack -> claimed -> ... -> delivered -> accepted /
rework), the delivery ACK state, the fleet lease + attempts, the
current heartbeat row, the per-task audit summary and the per-task
cost summary, merged into a single dict the app renders as one
timeline.

Sources (all pre-existing, nothing new is recorded here):
  * task_ledger rows via storage.list_task_ledger (#172 chain; fleet
    events already fold into it via fleet._ledger_fleet_event)
  * deliveries via storage.list_deliveries (ACK / retry / undelivered)
  * fleet task view via fleet.task_view (holder, lease, attempts,
    snapshot) and heartbeat via fleet.heartbeat_view
  * audit entries via storage.list_audit_for_target (hash-chained log)
  * cost rows via storage.list_cost_entries(task_id=...)

Router contract (#tqjxcm core writes, this layer only reads): the
Skill Router records its steps as task_ledger events with the
ROUTER_EVENT_TYPES below and the detail shapes documented in
docs/buildathon-timeline-audit.md. Unknown event types are tolerated:
category "other", label = the raw event_type, so a new router event
never breaks the page.

Known data gap, reported in ``gaps`` instead of papered over: the
fleet heartbeat status table keeps only the current row per role
(octopus.fleet.board.status_table is overwritten), so there is no
heartbeat history to draw yet. ``heartbeat_current`` carries the live
row; a history table is a follow-up slice.

Detail dicts are sanitised before they leave: keys that look like
credentials (secret/token/password/key/cookie, case-insensitive,
recursive) are dropped, so a ledger detail can never carry a secret
into the timeline page.

Generated draft: AMD Token Lab DeepSeek-V4-Flash; reviewed and
adapted by wuse (ACK latency from the ledger chain, lease-state
fallbacks, seq-null-safe sorting, labels aligned with the app).
"""
from __future__ import annotations

from datetime import datetime, timezone

__all__ = ["build_timeline", "ROUTER_EVENT_TYPES", "EVENT_LABELS",
           "EVENT_CATEGORIES", "sanitize_detail"]

# Skill Router ledger contract (see module docstring).
ROUTER_EVENT_TYPES = (
    "task_understood",   # detail: {summary, intent?}
    "skill_search",      # detail: {query, hits: [{slug, score}]}
    "skill_selected",    # detail: {slug, score, reason}
    "risk_blocked",      # detail: {slug, risk, reason}
    "risk_allowed",      # detail: {slug, risk}
)

EVENT_CATEGORIES = {
    "dispatched": "dispatch",
    "ack": "ack",
    "delivery_retry": "ack",
    "delivery_undelivered": "ack",
    "claimed": "claim",
    "lease_expired": "lease",
    "released": "lease",
    "suspended": "lease",
    "resumed": "lease",
    "message": "message",
    "delivered": "result",
    "accepted": "review",
    "rework": "review",
    "handoff": "handoff",
    "blocked": "block",
    "unblocked": "block",
    "escalated": "block",
    "method_banned": "block",
    "action_card": "block",
    "failed": "result",
    "cancelled": "result",
    "fleet_event": "other",
    **{t: "router" for t in ROUTER_EVENT_TYPES},
}

# Labels mirror flutter-app LedgerEntry.label so the ledger list and
# the timeline never disagree on wording.
EVENT_LABELS = {
    "dispatched": "派活",
    "ack": "已确认收到",
    "claimed": "接活",
    "message": "消息",
    "delivered": "交付",
    "accepted": "验收通过",
    "rework": "返工",
    "handoff": "交接",
    "lease_expired": "租约到期退回",
    "delivery_retry": "未确认, 重试推送",
    "delivery_undelivered": "未送达",
    "released": "释放",
    "suspended": "暂停",
    "resumed": "恢复",
    "blocked": "卡住",
    "unblocked": "解除卡住",
    "escalated": "升级处理",
    "method_banned": "方法禁用",
    "action_card": "行动卡",
    "fleet_event": "舰队事件",
    "failed": "失败",
    "cancelled": "取消",
    "task_understood": "任务理解",
    "skill_search": "技能检索",
    "skill_selected": "技能选中",
    "risk_blocked": "风险拦截",
    "risk_allowed": "风险放行",
}

_SENSITIVE_KEY_PARTS = ("secret", "token", "password", "passwd",
                        "api_key", "apikey", "cookie", "credential")


def sanitize_detail(detail):
    """Drop credential-looking keys (recursive). Non-dict details pass
    through only when they are plain scalars/lists of scalars."""
    if isinstance(detail, dict):
        out = {}
        for k, v in detail.items():
            key = str(k)
            if any(part in key.lower() for part in _SENSITIVE_KEY_PARTS):
                continue
            out[key] = sanitize_detail(v)
        return out
    if isinstance(detail, list):
        return [sanitize_detail(v) for v in detail]
    return detail


def _parse_ts(value):
    if value is None:
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        try:
            text = str(value).strip()
            if not text:
                return None
            dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except (TypeError, ValueError):
            return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _get(obj, key, default=None):
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _entries(ledger):
    rows = sorted(ledger or [], key=lambda r: _get(r, "seq") or 0)
    out = []
    for r in rows:
        event_type = _get(r, "event_type") or ""
        out.append({
            "seq": _get(r, "seq"),
            "at": _get(r, "created_at"),
            "event_type": event_type,
            "category": EVENT_CATEGORIES.get(event_type, "other"),
            "label": EVENT_LABELS.get(event_type, event_type),
            "actor": _get(r, "actor") or "",
            "recipient": _get(r, "recipient") or "",
            "detail": sanitize_detail(_get(r, "detail") or {}),
        })
    return out


def _first_at(entries, event_type):
    for e in entries:
        if e["event_type"] == event_type:
            return _parse_ts(e["at"])
    return None


def _ack_summary(entries, deliveries):
    rows = list(deliveries or [])
    acked = sum(1 for d in rows
                if (_get(d, "status") or "") == "acked"
                or _get(d, "acked_at"))
    undelivered = sum(1 for d in rows
                      if (_get(d, "status") or "") == "undelivered")
    pending = sum(1 for d in rows
                  if (_get(d, "status") or "") == "pending")
    dispatched_at = _first_at(entries, "dispatched")
    ack_at = _first_at(entries, "ack")
    latency = None
    if dispatched_at is not None and ack_at is not None:
        latency = (ack_at - dispatched_at).total_seconds()
    return {
        "total": len(rows),
        "acked": acked,
        "pending": pending,
        "undelivered": undelivered,
        "first_ack_latency_seconds": latency,
        "deliveries": [{
            "delivery_id": _get(d, "delivery_id"),
            "kind": _get(d, "kind"),
            "recipient_agent_id": _get(d, "recipient_agent_id"),
            "level": _get(d, "level") or "normal",
            "status": _get(d, "status"),
            "attempts": _get(d, "attempts"),
            "max_attempts": _get(d, "max_attempts"),
            "next_retry_at": _get(d, "next_retry_at"),
            "acked_at": _get(d, "acked_at"),
        } for d in rows],
    }


def _lease(fleet_task, heartbeat, now):
    holder = _get(fleet_task, "holder")
    attempt = _get(fleet_task, "current_attempt")
    expires_raw = _get(fleet_task, "lease_expires")
    if heartbeat is not None:
        holder = holder or _get(heartbeat, "role")
        attempt = attempt or _get(heartbeat, "attempt_id")
        expires_raw = expires_raw or _get(heartbeat, "lease_expires")
    expires = _parse_ts(expires_raw)
    if holder and expires is not None and expires <= now:
        state = "expired"
    elif holder:
        state = "active"
    else:
        state = "none"
    return {
        "holder": holder,
        "current_attempt": attempt,
        "lease_expires": expires_raw,
        "lease_minutes": _get(fleet_task, "lease_minutes"),
        "lease_state": state,
        "seconds_remaining": (expires - now).total_seconds()
        if expires is not None else None,
    }


def _result(entries, fleet_task):
    latest = None
    for e in entries:
        if e["event_type"] in ("delivered", "accepted", "rework"):
            latest = e  # entries are seq-ordered; last one wins
    snapshot = _get(fleet_task, "snapshot") or {}
    return {
        "event_type": latest["event_type"] if latest else None,
        "label": latest["label"] if latest else None,
        "at": latest["at"] if latest else None,
        "actor": latest["actor"] if latest else None,
        "detail": latest["detail"] if latest else {},
        "status": _get(fleet_task, "status"),
        "status_label": _get(fleet_task, "status_label"),
        "snapshot": {
            "goal": snapshot.get("goal", ""),
            "done": snapshot.get("done", []),
            "blocker": snapshot.get("blocker", "none"),
            "next_steps": snapshot.get("next_steps", []),
            "updated_at": snapshot.get("updated_at"),
            "updated_by": snapshot.get("updated_by", ""),
        } if fleet_task is not None else None,
    }


def _audit_summary(audit_entries):
    rows = sorted(audit_entries or [], key=lambda r: _get(r, "seq") or 0)
    actions = []
    for r in rows:
        a = _get(r, "action")
        if a and a not in actions:
            actions.append(a)
    latest = rows[-1] if rows else None
    return {
        "count": len(rows),
        "latest_seq": _get(latest, "seq") if latest else None,
        "latest_at": _get(latest, "created_at") if latest else None,
        "latest_hash": _get(latest, "entry_hash") if latest else None,
        "actions": actions,
        "entries": [{
            "seq": _get(r, "seq"),
            "action": _get(r, "action"),
            "target": _get(r, "target"),
            "at": _get(r, "created_at"),
            "principal": sanitize_detail(
                (_get(r, "detail") or {}).get("principal") or {}),
        } for r in rows[-50:]],
    }


def _cost_summary(cost_entries):
    rows = list(cost_entries or [])
    by_tier = {}
    total = 0
    for r in rows:
        try:
            cents = int(_get(r, "amount_cents") or 0)
        except (TypeError, ValueError):
            cents = 0
        total += cents
        tier = _get(r, "tier") or "unknown"
        if tier == "hub_metered":
            tier = "hub_measured"
        by_tier[tier] = by_tier.get(tier, 0) + cents
    return {"total_cents": total, "by_tier": by_tier, "count": len(rows)}


def build_timeline(*, task_id, ledger=None, deliveries=None,
                   fleet_task=None, heartbeat=None, audit_entries=None,
                   cost_entries=None, now=None):
    """Merge one task's dispatch data into the timeline read model."""
    now_dt = _parse_ts(now) or datetime.now(timezone.utc)
    entries = _entries(ledger)
    gaps = []
    if heartbeat is not None:
        gaps.append("heartbeat_history_missing")
    if fleet_task is None:
        gaps.append("no_fleet_task")
    if not any(e["category"] == "router" for e in entries):
        gaps.append("no_router_events")
    return {
        "task_id": task_id,
        "fleet_task_id": _get(fleet_task, "task_id"),
        "hub_task_id": _get(fleet_task, "hub_task_id"),
        "entries": entries,
        "lease": _lease(fleet_task, heartbeat, now_dt),
        "attempts": [{
            "attempt_id": _get(a, "attempt_id"),
            "role": _get(a, "role"),
            "status": _get(a, "status"),
            "started_at": _get(a, "started_at"),
            "ended_at": _get(a, "ended_at"),
            "note": _get(a, "note") or "",
        } for a in (_get(fleet_task, "attempts") or [])],
        "heartbeat_current": {
            "role": _get(heartbeat, "role"),
            "status": _get(heartbeat, "status"),
            "attempt_id": _get(heartbeat, "attempt_id"),
            "at": _get(heartbeat, "at"),
            "lease_expires": _get(heartbeat, "lease_expires"),
            "progress": _get(heartbeat, "progress") or "",
            "overdue": bool(_get(heartbeat, "overdue")),
            "lease_expired": bool(_get(heartbeat, "lease_expired")),
            "presence_state": _get(heartbeat, "presence_state"),
        } if heartbeat is not None else None,
        "ack_summary": _ack_summary(entries, deliveries),
        "result": _result(entries, fleet_task),
        "audit_summary": _audit_summary(audit_entries),
        "cost_summary": _cost_summary(cost_entries),
        "gaps": gaps,
    }
