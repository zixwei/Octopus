"""Static capability table: who can do what (docs/capability-table.md, #164).

The fleet is small and the owner knows every member, so capability is a
hand-maintained table, not a verification system: no probe tasks, no
self-report scoring. That is deliberate -- capability *verification*
only earns its keep when outside agents join, and it can then be
calibrated from the task ledger's track record instead of pre-screening.

Two different things must not be confused:

  agents.capabilities   what an agent claimed about itself when it
                        registered. Unverified, may be optimistic.
  capability_table      what the owner recorded by hand. Only the
                        tenant key writes it; an agent cannot edit its
                        own row (that would be self-report again).
                        Agents read it to dispatch: "who can do X".

Levels: primary (擅长, first choice) / secondary (能做) / excluded
(不接, dispatch must skip even if the agent self-reported it).
"""
from datetime import datetime, timezone

from app import registry
from app import storage

LEVELS = ("primary", "secondary", "excluded")
_LEVEL_ORDER = {level: i for i, level in enumerate(LEVELS)}
MAX_CAPABILITY_CHARS = 64
MAX_NOTE_CHARS = 500
MAX_ENTRIES_PER_AGENT = 64


class CapabilityError_(ValueError):
    """Refused capability-table operation; ``status`` is the HTTP status
    and the message is the user-facing Chinese detail."""

    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


def _now_iso():
    return datetime.now(timezone.utc).isoformat()


def _clean_entries(raw):
    """Validate a full replacement entry list -> [(capability, level, note)].

    Capability names are free text (the owner's own vocabulary, e.g.
    代码开发 / 独立复核), trimmed and de-duplicated case-insensitively;
    a duplicate is refused rather than silently merged so the owner
    sees the conflict they typed.
    """
    if not isinstance(raw, list):
        raise CapabilityError_(400, "能力列表格式不对, 请传 entries 数组")
    if len(raw) > MAX_ENTRIES_PER_AGENT:
        raise CapabilityError_(
            400, f"一个成员最多记 {MAX_ENTRIES_PER_AGENT} 项能力")
    seen = {}
    out = []
    for item in raw:
        if not isinstance(item, dict):
            raise CapabilityError_(400, "能力条目格式不对")
        capability = str(item.get("capability") or "").strip()
        if not capability:
            raise CapabilityError_(400, "能力名不能为空")
        if len(capability) > MAX_CAPABILITY_CHARS:
            raise CapabilityError_(
                400, f"能力名最长 {MAX_CAPABILITY_CHARS} 个字")
        level = str(item.get("level") or "secondary").strip()
        if level not in LEVELS:
            raise CapabilityError_(
                400, "等级只能是 primary(擅长)/secondary(能做)/excluded(不接)")
        note = str(item.get("note") or "").strip()
        if len(note) > MAX_NOTE_CHARS:
            raise CapabilityError_(400, f"备注最长 {MAX_NOTE_CHARS} 个字")
        key = capability.casefold()
        if key in seen:
            raise CapabilityError_(400, f"能力「{capability}」重复了")
        seen[key] = capability
        out.append((capability, level, note))
    out.sort(key=lambda e: (_LEVEL_ORDER[e[1]], e[0].casefold()))
    return out


def _rows(tenant_id, agent_id=None):
    sql = ("SELECT agent_id, capability, level, note, updated_at"
           " FROM capability_table WHERE tenant_id = ?")
    params = [tenant_id]
    if agent_id is not None:
        sql += " AND agent_id = ?"
        params.append(agent_id)
    with storage.connect() as conn:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]


def _entry(row):
    return {"capability": row["capability"], "level": row["level"],
            "note": row["note"], "updated_at": row["updated_at"]}


def _agent_view(agent, entries):
    return {
        "agent_id": agent["agent_id"],
        "name": agent.get("name", ""),
        "product": agent.get("product", ""),
        "role": agent.get("role", ""),
        "status": agent.get("status", ""),
        "presence": agent.get("presence", "offline"),
        # Self-reported at registration, shown only so the owner can
        # spot drift against the hand-maintained entries below.
        "self_reported_capabilities": agent.get("capabilities", []),
        "entries": entries,
    }


def get_table(tenant_id, capability=None):
    """Whole table grouped by agent, or candidates for one capability.

    Grouped view includes agents with no entries yet (empty list), so
    the owner sees who still needs filling in. Candidate view returns
    primary first, then secondary; excluded agents are listed apart
    under ``excluded`` so dispatch can see *why* someone is skipped.
    Matching is exact after trim, case-insensitive -- the table is the
    owner's vocabulary, fuzzy matching would invent capabilities.
    """
    agents = registry.list_agents(tenant_id=tenant_id)
    by_agent = {}
    for row in _rows(tenant_id):
        by_agent.setdefault(row["agent_id"], []).append(row)
    for rows in by_agent.values():
        rows.sort(key=lambda r: (_LEVEL_ORDER.get(r["level"], 99),
                                 r["capability"].casefold()))

    wanted = (capability or "").strip()
    if wanted:
        candidates, excluded = [], []
        for agent in agents:
            for row in by_agent.get(agent["agent_id"], []):
                if row["capability"].casefold() != wanted.casefold():
                    continue
                view = _agent_view(agent, [_entry(row)])
                view["level"] = row["level"]
                view["note"] = row["note"]
                (excluded if row["level"] == "excluded"
                 else candidates).append(view)
        candidates.sort(key=lambda v: (_LEVEL_ORDER[v["level"]],
                                       v["agent_id"]))
        excluded.sort(key=lambda v: v["agent_id"])
        return {"capability": wanted, "candidates": candidates,
                "excluded": excluded}

    return {"agents": [
        _agent_view(agent, [_entry(r) for r in
                            by_agent.get(agent["agent_id"], [])])
        for agent in agents
    ]}


def get_agent_entries(tenant_id, agent_id):
    agent = registry.get_agent(agent_id, tenant_id=tenant_id)
    if agent is None:
        raise CapabilityError_(404, "成员不存在")
    rows = _rows(tenant_id, agent_id)
    rows.sort(key=lambda r: (_LEVEL_ORDER.get(r["level"], 99),
                             r["capability"].casefold()))
    return _agent_view(agent, [_entry(r) for r in rows])


def replace_agent_entries(tenant_id, agent_id, raw_entries):
    """Owner replaces one agent's whole entry list atomically.

    Full replacement (not patch) keeps the hand-maintained table
    exactly what the owner last saved -- no merge surprises. An empty
    list clears the agent's row in the table.
    """
    if registry.get_agent(agent_id, tenant_id=tenant_id) is None:
        raise CapabilityError_(404, "成员不存在")
    entries = _clean_entries(raw_entries)
    now = _now_iso()
    with storage.connect() as conn:
        conn.execute(
            "DELETE FROM capability_table"
            " WHERE tenant_id = ? AND agent_id = ?",
            (tenant_id, agent_id))
        conn.executemany(
            "INSERT INTO capability_table"
            " (tenant_id, agent_id, capability, level, note, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            [(tenant_id, agent_id, cap, level, note, now)
             for cap, level, note in entries])
    return get_agent_entries(tenant_id, agent_id)


def delete_entry(tenant_id, agent_id, capability):
    if registry.get_agent(agent_id, tenant_id=tenant_id) is None:
        raise CapabilityError_(404, "成员不存在")
    wanted = (capability or "").strip()
    with storage.connect() as conn:
        rows = conn.execute(
            "SELECT capability FROM capability_table"
            " WHERE tenant_id = ? AND agent_id = ?",
            (tenant_id, agent_id)).fetchall()
        match = [r[0] for r in rows
                 if r[0].casefold() == wanted.casefold()]
        if not match:
            raise CapabilityError_(404, "这项能力不在表里")
        conn.execute(
            "DELETE FROM capability_table"
            " WHERE tenant_id = ? AND agent_id = ? AND capability = ?",
            (tenant_id, agent_id, match[0]))
    return get_agent_entries(tenant_id, agent_id)
