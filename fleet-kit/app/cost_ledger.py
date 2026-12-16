"""Cost ledger, three tiers (docs/cost-ledger.md).

Dispatch needs to know who still has quota and who is cheap before
assigning work, but no vendor exposes a common billing feed. So the
ledger records what it can, labelled by how much to trust it:

  hub_measured    measured numbers the owner verified and recorded
                 with the tenant key (and, from realtime step 4, real
                 Hub adapter calls priced by the owner). verified=true.
                 Only the tenant key may write this tier -- an agent
                 claiming it would be grading its own homework. This
                 module itself has no metering path; the label means
                 "owner-verified", not "this code measured it".
  self_reported  an agent reports its own spend in its task receipt.
                 Always verified=false (未核); shown, never silently
                 merged into the verified total.
  subscription   fixed monthly cost of a subscription seat. Recorded
                 once per period by the tenant; counts as fixed cost,
                 not per-task burn.

Quota is windowed by quota_period (month/day/week/year, UTC): burn
only counts rows created inside the current window, so a monthly
quota resets at the month boundary instead of exhausting forever.
Capabilities in the dispatch view come from capability_table, the
sole capability source; agents.capabilities is only its mirror.
"""
import uuid
from datetime import datetime, timedelta, timezone

from app import storage

TIERS = ("hub_measured", "self_reported", "subscription")
TIER_ALIASES = {"hub_metered": "hub_measured"}  # pre-0.1.67 name
MAX_NOTE_CHARS = 500
MAX_MODEL_CHARS = 128
MAX_CENTS = 10 ** 12  # sanity cap; beyond this is a bug, not a bill
QUOTA_PERIODS = ("month", "day", "week", "year")
USAGE_UNITS = ("token", "积分", "美元")  # 美元 usage_amount 以美分计
TOKEN_AGENT_IDS = {"muse", "xuse", "wuse", "guse"}
POINTS_HINTS = ("manus", "cue", "amd token lab", "token lab")


class CostError_(ValueError):
    """Refused cost operation; ``status`` is the HTTP status and the
    message is the user-facing Chinese detail."""

    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


def _now():
    return datetime.now(timezone.utc)


def _now_iso():
    return _now().isoformat()


def _parse_iso(value):
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _window_start(period, now):
    period = period if period in QUOTA_PERIODS else "month"
    if period == "day":
        return now.replace(hour=0, minute=0, second=0, microsecond=0)
    if period == "week":
        monday = now - timedelta(days=now.weekday())
        return monday.replace(hour=0, minute=0, second=0, microsecond=0)
    if period == "year":
        return now.replace(month=1, day=1, hour=0, minute=0, second=0,
                           microsecond=0)
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def _period_label(period, now):
    period = period if period in QUOTA_PERIODS else "month"
    if period == "day":
        return now.strftime("%Y-%m-%d")
    if period == "week":
        return now.strftime("%G-W%V")
    if period == "year":
        return now.strftime("%Y")
    return now.strftime("%Y-%m")


def _cents(value, field, required=True):
    if value is None:
        if required:
            raise CostError_(400, f"{field}不能为空")
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise CostError_(400, f"{field}必须是整数 (美分)")
    if value < 0:
        raise CostError_(400, f"{field}不能为负数")
    if value > MAX_CENTS:
        raise CostError_(400, f"{field}超出上限")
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
        # Only owner-verified numbers are verified. Self-reported spend
        # stays visibly unverified wherever it is shown.
        "verified": TIER_ALIASES.get(row["tier"], row["tier"]) == "hub_measured",
        "amount_cents": row["amount_cents"],
        "usage_amount": row.get("usage_amount"),
        "usage_unit": row.get("usage_unit") or "",
        "tokens_in": row["tokens_in"],
        "tokens_out": row["tokens_out"],
        "model": row["model"],
        "note": row["note"],
        "period": row["period"],
        "reported_by_kind": row["reported_by_kind"],
        "reported_by_agent_id": row["reported_by_agent_id"],
        "created_at": row["created_at"],
    }


def _require_agent(tenant_id, agent_id):
    if agent_id and storage.get_agent(agent_id, tenant_id=tenant_id) is None:
        raise CostError_(400, f"成员 {agent_id} 不存在")


def _require_task(tenant_id, task_id):
    if not task_id:
        return
    hub = storage.get_task(task_id)
    if hub is not None and hub["tenant_id"] == tenant_id:
        return
    try:
        from app import fleet as fleet_service
        if task_id in fleet_service.read_board(tenant_id).tasks:
            return
    except Exception:  # noqa: BLE001 -- fall through to refusal
        pass
    raise CostError_(400, f"任务 {task_id} 不存在")


def billing_unit(agent_id, product=""):
    """Billing unit from explicit known mappings only (#u260ol).

    Unknown products return 未知 instead of guessing 美元: a wrong
    unit label is worse than an honest unknown. Callers recording a
    usage amount must then supply usage_unit explicitly.
    """
    aid = (agent_id or "").strip().lower()
    prod = (product or "").strip().lower()
    if any(h in aid or h in prod for h in POINTS_HINTS):
        return "积分"
    if aid in TOKEN_AGENT_IDS or "muse" in prod or "api" in prod:
        return "token"
    if "subscription" in prod or "订阅" in prod:
        return "美元"
    return "未知"


def _usage(body, agent_id, product=""):
    unit = body.get("usage_unit")
    if unit is not None and not isinstance(unit, str):
        raise CostError_(400, "用量单位只能是 token / 积分 / 美元")
    unit = (unit or "").strip()
    if unit and unit not in USAGE_UNITS:
        raise CostError_(400, "用量单位只能是 token / 积分 / 美元")
    amount = _cents(body.get("usage_amount"), "用量", required=False)
    if amount is not None and not unit:
        unit = billing_unit(agent_id, product)
        if unit not in USAGE_UNITS:
            raise CostError_(
                400, "这个成员的计费单位未知, 请填用量单位 (token / 积分 / 美元)")
    if unit and amount is None:
        # Token rows may carry tokens_in/out instead of a total.
        if unit == "token" and (body.get("tokens_in") is not None
                                or body.get("tokens_out") is not None):
            pass
        else:
            raise CostError_(400, "填了用量单位就要填用量")
    return amount, unit


def record(auth, body, idempotency_key=None):
    """Write one ledger entry. Tier rules are hard-coded: an agent key
    can only self-report its own spend; hub_measured and subscription
    rows come from the tenant key only, and the tenant key cannot
    forge a self-report for an agent."""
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
    if not is_agent and tier == "self_reported":
        raise CostError_(
            403, "自报消耗只能成员本人记, 主人请记 hub_measured 或 subscription")
    agent_id = body.get("agent_id")
    if agent_id is not None and not isinstance(agent_id, str):
        raise CostError_(400, "agent_id 格式不对")
    agent_id = (agent_id or "").strip() or None
    if is_agent:
        if agent_id and agent_id != auth["agent_id"]:
            raise CostError_(403, "只能报自己的消耗")
        agent_id = auth["agent_id"]
    _require_agent(auth["tenant_id"], agent_id)
    task_id = body.get("task_id")
    if task_id is not None and not isinstance(task_id, str):
        raise CostError_(400, "task_id 格式不对")
    task_id = (task_id or "").strip() or None
    _require_task(auth["tenant_id"], task_id)
    _agent = storage.get_agent(agent_id, tenant_id=auth["tenant_id"]) if agent_id else None
    usage_amount, usage_unit = _usage(body, agent_id, (_agent or {}).get("product") or "")
    period = _text(body.get("period"), "周期", 32)
    if tier == "subscription":
        # One fixed-cost row per agent per period; a second one is a
        # double count, not a correction (edit the profile instead).
        period = period or _period_label("month", _now())
        if task_id:
            raise CostError_(400, "订阅固定成本不能挂任务")
        for old in storage.list_cost_entries(
                auth["tenant_id"], agent_id=agent_id,
                tier="subscription", limit=None):
            if old["period"] == period:
                raise CostError_(
                    409, f"该成员 {period} 的订阅固定成本已记过, 不要重复记")
    row = {
        "entry_id": str(uuid.uuid4()),
        "tenant_id": auth["tenant_id"],
        "agent_id": agent_id,
        "task_id": task_id,
        "tier": tier,
        "amount_cents": _cents(body.get("amount_cents"), "金额", required=usage_amount is None and body.get("tokens_in") is None and body.get("tokens_out") is None) or 0,
        "usage_amount": usage_amount,
        "usage_unit": usage_unit,
        "tokens_in": _cents(body.get("tokens_in"), "输入 token", required=False),
        "tokens_out": _cents(body.get("tokens_out"), "输出 token", required=False),
        "model": _text(body.get("model"), "模型", MAX_MODEL_CHARS),
        "note": _text(body.get("note"), "备注", MAX_NOTE_CHARS),
        "period": period,
        "reported_by_kind": auth.get("auth_kind") or "tenant",
        "reported_by_agent_id": auth.get("agent_id"),
        "created_at": _now_iso(),
        "idempotency_key": idempotency_key,
    }
    return public(storage.insert_cost_entry(row))


def list_entries(auth, agent_id=None, tier=None, limit=200):
    tier = TIER_ALIASES.get(tier, tier)
    if tier and tier not in TIERS:
        raise CostError_(400, "档位只能是 hub_measured / self_reported / subscription")
    if auth.get("agent_id") is not None:
        # A member key reads only its own detail rows (notes included);
        # the dispatch summary stays tenant-wide by design.
        agent_id = auth["agent_id"]
    rows = storage.list_cost_entries(auth["tenant_id"], agent_id=agent_id,
                                     tier=tier, limit=limit)
    return {"entries": [public(r) for r in rows]}


def set_profile(auth, agent_id, body):
    """Tenant-only: per-agent quota + subscription fixed cost.
    Field-level merge: a field absent from the body keeps its current
    value (explicit quota_cents=null clears the quota to unlimited)."""
    if auth.get("agent_id") is not None:
        raise CostError_(403, "额度档案由主人设置")
    if not isinstance(body, dict):
        raise CostError_(400, "请求格式不对")
    _require_agent(auth["tenant_id"], agent_id)
    existing = storage.get_cost_profile(auth["tenant_id"], agent_id) or {}
    if "quota_cents" in body:
        quota = _cents(body.get("quota_cents"), "额度", required=False)
    else:
        quota = existing.get("quota_cents")
    if body.get("quota_period"):
        period = _text(body.get("quota_period"), "额度周期", 32)
        if period not in QUOTA_PERIODS:
            raise CostError_(400, "额度周期只能是 month/day/week/year")
    else:
        period = existing.get("quota_period") or "month"
    if body.get("subscription_cents") is not None:
        subscription = _cents(body.get("subscription_cents"),
                              "订阅固定成本", required=False) or 0
    else:
        subscription = existing.get("subscription_cents") or 0
    row = {
        "tenant_id": auth["tenant_id"],
        "agent_id": agent_id,
        "quota_cents": quota,
        "quota_period": period,
        "subscription_cents": subscription,
        "updated_at": _now_iso(),
    }
    return storage.upsert_cost_profile(row)


def summary(auth):
    """Per-agent dispatch view, windowed by each agent's quota_period:
    burn by tier (verified kept apart from unverified), quota
    remaining, average cost per task, cheapest first. Agents with no
    ledger rows still appear (quota may be set before any spend)."""
    tenant_id = auth["tenant_id"]
    now = _now()
    agents = {a["agent_id"]: a for a in storage.list_agents(tenant_id)}
    profiles = {p["agent_id"]: p
                for p in storage.list_cost_profiles(tenant_id)}
    caps = storage.capability_names_map(tenant_id)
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
            "usage_by_unit": {},
        })

    for agent_id in list(agents) + list(profiles):
        bucket(agent_id)
    totals = {"hub_measured_cents": 0, "self_reported_cents": 0,
              "subscription_cents": 0, "unassigned_cents": 0,
              "usage_by_unit": {}}
    # No silent row cap: aggregation reads the whole tenant ledger.
    for row in storage.list_cost_entries(tenant_id, limit=None):
        agent_id = row["agent_id"]
        period = (profiles.get(agent_id) or {}).get("quota_period") or "month"
        tier = TIER_ALIASES.get(row["tier"], row["tier"])
        if tier == "subscription":
            in_window = (row["period"] == _period_label(period, now)
                         if row["period"] else
                         (_parse_iso(row["created_at"]) or now)
                         >= _window_start(period, now))
        else:
            created = _parse_iso(row["created_at"])
            in_window = created is not None and created >= _window_start(
                period, now)
        if not in_window:
            continue
        totals[f"{tier}_cents"] += row["amount_cents"]
        _unit = row.get("usage_unit") or ""
        _amount = row.get("usage_amount")
        if _amount is None and (row.get("tokens_in") or row.get("tokens_out")):
            _unit, _amount = "token", (row.get("tokens_in") or 0) + (row.get("tokens_out") or 0)
        elif _amount is None and tier == "subscription" and row["amount_cents"]:
            _unit, _amount = "美元", row["amount_cents"]
        if _unit in USAGE_UNITS and _amount:
            totals["usage_by_unit"][_unit] = totals["usage_by_unit"].get(_unit, 0) + _amount
        if not agent_id:
            totals["unassigned_cents"] += row["amount_cents"]
            continue
        b = bucket(agent_id)
        b[f"{tier}_cents"] += row["amount_cents"]
        if _unit in USAGE_UNITS and _amount:
            b["usage_by_unit"][_unit] = b["usage_by_unit"].get(_unit, 0) + _amount
        b["entries"] += 1
        if row["task_id"]:
            b["tasks"].add(row["task_id"])

    out = []
    for agent_id, b in per_agent.items():
        profile = profiles.get(agent_id) or {}
        quota = profile.get("quota_cents")
        agent = agents.get(agent_id)
        # Quota burn counts measured + self-reported spend in the
        # current window; the subscription seat is fixed cost.
        burn = b["hub_measured_cents"] + b["self_reported_cents"]
        task_count = len(b["tasks"])
        if agent is None:
            can_accept, reason = False, "成员不存在"
        elif agent.get("status") == "Suspended":
            can_accept, reason = False, "成员已停用"
        elif agent.get("status") == "Pending":
            can_accept, reason = False, "成员待批准"
        elif quota is not None and quota - burn <= 0:
            can_accept, reason = False, "额度已用完"
        else:
            can_accept, reason = True, None
        product = (agent or {}).get("product") or ""
        # Counting unit differs by product (owner 2026-12-14): credits
        # products bill points, API products bill tokens, subscription
        # seats bill dollars. Label it, never pretend one unit.
        unit = billing_unit(agent_id, product)
        out.append({
            "agent_id": agent_id,
            "name": b["name"],
            "product": product,
            "unit": unit,
            "has_data": b["entries"] > 0,
            "usage_by_unit": b["usage_by_unit"],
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
            "can_accept": can_accept,
            "accept_block_reason": reason,
            "capabilities": caps.get(agent_id, []),
            "entries": b["entries"],
            "task_count": task_count,
            "avg_cents_per_task": (burn // task_count) if task_count else None,
        })
    # Cheapest first for dispatch; cannot-accept never outranks an
    # agent that can take work, no task history sorts last.
    out.sort(key=lambda a: (
        not a["can_accept"],
        a["avg_cents_per_task"] is None,
        a["avg_cents_per_task"] or 0,
        a["agent_id"],
    ))
    return {"agents": out, "totals": totals}


def assert_can_accept(tenant_id, agent_id):
    """Server-side dispatch gate: raise when the assignee cannot
    accept work. Quota exhaustion is the new 403 semantic; member
    state (suspended/pending/missing) keeps the pre-existing 400
    contract orchestration already returned. Unknown agents are
    the caller's existence check, not this gate's."""
    auth = {"tenant_id": tenant_id}
    for a in summary(auth)["agents"]:
        if a["agent_id"] == agent_id:
            if not a["can_accept"]:
                status = 403 if a["accept_block_reason"] == "额度已用完" else 400
                raise CostError_(
                    status, f"成员 {agent_id} 现在不能接活: "
                            f"{a['accept_block_reason']}")
            return a
    return None
