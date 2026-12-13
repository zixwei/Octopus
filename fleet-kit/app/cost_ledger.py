"""Cost ledger, three tiers (docs/cost-ledger.md).

Dispatch needs to know who still has quota and who is cheap before
assigning work, but no vendor exposes a common billing feed. So the
ledger records what it can, labelled by how much to trust it:

  hub_measured    the Hub itself called the API and measured the cost.
                 Real numbers, verified=true. Only the tenant key (the
                 Hub / the user in the app) may write this tier -- an
                 agent claiming it would be grading its own homework.
  self_reported  an agent reports its own spend in its task receipt.
                 Always verified=false (未核); shown, never silently
                 merged into the verified total.
  subscription   fixed monthly cost of a subscription seat. Recorded
                 once per period by the tenant; counts as fixed cost,
                 not per-task burn.

Per-agent quota profiles (quota_cents per period + subscription fixed
cost) sit next to the ledger so GET /costs/summary can answer, before
dispatch: remaining quota, burn by tier, average cost per task, and
the cheapest-first ranking. Estimates are fine for dispatch; pretending
an estimate is a measurement is not, hence the tier labels everywhere.
"""
import uuid
from datetime import datetime, timezone

from app import storage

TIERS = ("hub_measured", "self_reported", "subscription")
TIER_ALIASES = {"hub_metered": "hub_measured"}  # pre-0.1.67 name
MAX_NOTE_CHARS = 500
MAX_MODEL_CHARS = 128


class CostError_(ValueError):
    """Refused cost operation; ``status`` is the HTTP status and the
    message is the user-facing Chinese detail."""

    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


def _now_iso():
    return datetime.now(timezone.utc).isoformat()


def _cents(value, field, required=True):
    if value is None:
        if required:
            raise CostError_(400, f"{field}不能为空")
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise CostError_(400, f"{field}必须是整数 (美分)")
    if value < 0:
        raise CostError_(400, f"{field}不能为负数")
    return value


def _text(value, field, max_chars):
    if value is not None and not isinstance(value, str):
        raise CostError_(400, f"{field}格式不对")
    text = (value or "").strip()
    if len(text) > max_chars:
        raise CostError_(400, f"{field}太长, 最多 {max_chars} 个字符")
    return text


def public(row):
    return {
        "entry_id": row["entry_id"],
        "agent_id": row["agent_id"],
        "task_id": row["task_id"],
        "tier": TIER_ALIASES.get(row["tier"], row["tier"]),
        "source": TIER_ALIASES.get(row["tier"], row["tier"]),
        # Only Hub-measured numbers are verified. Self-reported spend
        # stays visibly unverified wherever it is shown.
        "verified": TIER_ALIASES.get(row["tier"], row["tier"]) == "hub_measured",
        "amount_cents": row["amount_cents"],
        "tokens_in": row["tokens_in"],
        "tokens_out": row["tokens_out"],
        "model": row["model"],
        "note": row["note"],
        "period": row["period"],
        "reported_by_kind": row["reported_by_kind"],
        "reported_by_agent_id": row["reported_by_agent_id"],
        "created_at": row["created_at"],
    }


def record(auth, body):
    """Write one ledger entry. Tier rules are hard-coded: an agent key
    can only self-report its own spend; hub_measured and subscription
    rows come from the tenant key only."""
    if not isinstance(body, dict):
        raise CostError_(400, "请求格式不对")
    is_agent = auth.get("agent_id") is not None
    tier = body.get("tier")
    if tier is not None and not isinstance(tier, str):
        raise CostError_(400, "档位只能是 hub_measured / self_reported / subscription")
    tier = (tier or ("self_reported" if is_agent else "")).strip().lower()
    tier = TIER_ALIASES.get(tier, tier)
    if tier not in TIERS:
        raise CostError_(400, "档位只能是 hub_measured / self_reported / subscription")
    if is_agent and tier != "self_reported":
        raise CostError_(
            403, "成员只能自报消耗 (未核), Hub 实测和订阅固定成本由主人记")
    agent_id = body.get("agent_id")
    if agent_id is not None and not isinstance(agent_id, str):
        raise CostError_(400, "agent_id 格式不对")
    agent_id = (agent_id or "").strip() or None
    if is_agent:
        if agent_id and agent_id != auth["agent_id"]:
            raise CostError_(403, "只能报自己的消耗")
        agent_id = auth["agent_id"]
    task_id = body.get("task_id")
    if task_id is not None and not isinstance(task_id, str):
        raise CostError_(400, "task_id 格式不对")
    row = {
        "entry_id": str(uuid.uuid4()),
        "tenant_id": auth["tenant_id"],
        "agent_id": agent_id,
        "task_id": (task_id or "").strip() or None,
        "tier": tier,
        "amount_cents": _cents(body.get("amount_cents"), "金额"),
        "tokens_in": _cents(body.get("tokens_in"), "输入 token", required=False),
        "tokens_out": _cents(body.get("tokens_out"), "输出 token", required=False),
        "model": _text(body.get("model"), "模型", MAX_MODEL_CHARS),
        "note": _text(body.get("note"), "备注", MAX_NOTE_CHARS),
        "period": _text(body.get("period"), "周期", 32),
        "reported_by_kind": auth.get("auth_kind") or "tenant",
        "reported_by_agent_id": auth.get("agent_id"),
        "created_at": _now_iso(),
    }
    return public(storage.insert_cost_entry(row))


def list_entries(auth, agent_id=None, tier=None, limit=200):
    tier = TIER_ALIASES.get(tier, tier)
    if tier and tier not in TIERS:
        raise CostError_(400, "档位只能是 hub_measured / self_reported / subscription")
    rows = storage.list_cost_entries(auth["tenant_id"], agent_id=agent_id,
                                     tier=tier, limit=limit)
    return {"entries": [public(r) for r in rows]}


def set_profile(auth, agent_id, body):
    """Tenant-only: per-agent quota + subscription fixed cost, the
    dispatch-time 'who still has quota' input."""
    if auth.get("agent_id") is not None:
        raise CostError_(403, "额度档案由主人设置")
    if not isinstance(body, dict):
        raise CostError_(400, "请求格式不对")
    row = {
        "tenant_id": auth["tenant_id"],
        "agent_id": agent_id,
        "quota_cents": _cents(body.get("quota_cents"), "额度", required=False),
        "quota_period": _text(body.get("quota_period"), "额度周期", 32) or "month",
        "subscription_cents": _cents(
            body.get("subscription_cents"), "订阅固定成本", required=False) or 0,
        "updated_at": _now_iso(),
    }
    return storage.upsert_cost_profile(row)


def _capabilities(agent):
    """Static capability tags, owner-maintained (no probe verification)."""
    if not agent:
        return []
    caps = agent.get("capabilities")
    if isinstance(caps, str):
        import json
        try:
            caps = json.loads(caps)
        except ValueError:
            return []
    return caps if isinstance(caps, list) else []


def summary(auth):
    """Per-agent dispatch view: burn by tier (verified kept apart from
    unverified), quota remaining, average cost per task, cheapest
    first. Agents with no ledger rows still appear (quota may be set
    before any spend)."""
    tenant_id = auth["tenant_id"]
    agents = {a["agent_id"]: a for a in storage.list_agents(tenant_id)}
    profiles = {p["agent_id"]: p
                for p in storage.list_cost_profiles(tenant_id)}
    per_agent = {}

    def bucket(agent_id):
        return per_agent.setdefault(agent_id, {
            "agent_id": agent_id,
            "name": (agents.get(agent_id) or {}).get("name") or agent_id,
            "hub_measured_cents": 0,
            "self_reported_cents": 0,
            "subscription_cents": 0,
            "entries": 0,
            "tasks": set(),
        })

    for agent_id in list(agents) + list(profiles):
        bucket(agent_id)
    for row in storage.list_cost_entries(tenant_id, limit=100000):
        if not row["agent_id"]:
            continue
        b = bucket(row["agent_id"])
        b[f"{TIER_ALIASES.get(row['tier'], row['tier'])}_cents"] += row["amount_cents"]
        b["entries"] += 1
        if row["task_id"]:
            b["tasks"].add(row["task_id"])

    out = []
    for agent_id, b in per_agent.items():
        profile = profiles.get(agent_id) or {}
        quota = profile.get("quota_cents")
        # Quota burn counts measured + self-reported spend; the
        # subscription seat is fixed cost, not quota burn.
        burn = b["hub_measured_cents"] + b["self_reported_cents"]
        task_count = len(b["tasks"])
        out.append({
            "agent_id": agent_id,
            "name": b["name"],
            "hub_measured_cents": b["hub_measured_cents"],
            "self_reported_cents": b["self_reported_cents"],
            "subscription_cents": b["subscription_cents"],
            "subscription_fixed_cents": profile.get("subscription_cents") or 0,
            "quota_cents": quota,
            "quota_period": profile.get("quota_period") or "month",
            "quota_remaining_cents": (quota - burn) if quota is not None else None,
            "quota_used_cents": burn,
            "used_cents": burn,
            "has_quota": quota is None or quota - burn > 0,
            # Dispatch pre-check: quota left AND not suspended/pending.
            "can_accept": (quota is None or quota - burn > 0)
            and (agents.get(agent_id) or {}).get("status") not in
            ("Suspended", "Pending"),
            "accept_block_reason": (
                "额度已用完" if quota is not None and quota - burn <= 0
                else "成员已停用" if (agents.get(agent_id) or {}).get("status") == "Suspended"
                else "成员待批准" if (agents.get(agent_id) or {}).get("status") == "Pending"
                else None),
            "capabilities": _capabilities(agents.get(agent_id)),
            "entries": b["entries"],
            "task_count": task_count,
            "avg_cents_per_task": (burn // task_count) if task_count else None,
        })
    # Cheapest first for dispatch; no task history sorts last, and an
    # exhausted quota never outranks an agent that can still take work.
    out.sort(key=lambda a: (
        not a["has_quota"],
        a["avg_cents_per_task"] is None,
        a["avg_cents_per_task"] or 0,
        a["agent_id"],
    ))
    return {
        "agents": out,
        "totals": {
            "hub_measured_cents": sum(a["hub_measured_cents"] for a in out),
            "self_reported_cents": sum(a["self_reported_cents"] for a in out),
            "subscription_cents": sum(a["subscription_cents"] for a in out),
        },
    }
