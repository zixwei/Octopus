"""Module 2 - Fleet Control Plane (Agent Registry).

Agents are tenant-scoped. Admin approve/suspend requires the caller's tenant
to own the agent.
"""
import json
from datetime import datetime, timezone

from app.messaging import now_iso
from app import storage as db


ONLINE_THRESHOLD_SECONDS = 60


def _parse_iso(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


def presence_for(row):
    """Derived online presence: online iff the agent's last heartbeat is
    within ONLINE_THRESHOLD_SECONDS, else offline. Never seen -> offline.
    Independent of the admin lifecycle status (Pending/Active/Suspended)."""
    last_seen_at = row.get("last_seen_at")
    if not last_seen_at:
        return "offline"
    last_seen = _parse_iso(last_seen_at)
    now = _parse_iso(now_iso())
    if last_seen is None or now is None:
        return "offline"
    elapsed = (now - last_seen).total_seconds()
    if elapsed <= ONLINE_THRESHOLD_SECONDS:
        return "online"
    return "offline"


def register_agent(
    tenant_id: str, agent_id: str, name: str, endpoint: str, capabilities: list
) -> dict:
    existing = db.get_agent(agent_id)
    if existing:
        raise ValueError(f"agent {agent_id} already registered")
    created_at = now_iso()
    db.insert_agent(
        agent_id, tenant_id, name, endpoint, capabilities, "Pending", created_at
    )
    return get_agent(agent_id, tenant_id)


def get_agent(agent_id: str, tenant_id: str | None = None):
    row = db.get_agent(agent_id, tenant_id=tenant_id)
    if not row:
        return None
    row["capabilities"] = json.loads(row["capabilities"])
    row["presence"] = presence_for(row)
    row["subscription_status"], row["subscription_expires_at"] = db.subscription_summary_for_agent(row["tenant_id"], row["agent_id"])
    row["is_demo"] = row["tenant_id"] == "demo-tenant"
    return row


def list_agents(tenant_id: str | None = None):
    out = []
    for row in db.list_agents(tenant_id=tenant_id):
        row["capabilities"] = json.loads(row["capabilities"])
        row["presence"] = presence_for(row)
        row["subscription_status"], row["subscription_expires_at"] = db.subscription_summary_for_agent(row["tenant_id"], row["agent_id"])
        row["is_demo"] = row["tenant_id"] == "demo-tenant"
        out.append(row)
    return out


def approve_agent(tenant_id: str, agent_id: str) -> dict:
    if not db.get_agent(agent_id, tenant_id=tenant_id):
        raise ValueError(f"agent {agent_id} not found")
    if not db.set_agent_status(agent_id, "Active", tenant_id=tenant_id):
        raise ValueError(f"agent {agent_id} not found")
    return get_agent(agent_id, tenant_id)


def suspend_agent(tenant_id: str, agent_id: str) -> dict:
    if not db.get_agent(agent_id, tenant_id=tenant_id):
        raise ValueError(f"agent {agent_id} not found")
    if not db.set_agent_status(agent_id, "Suspended", tenant_id=tenant_id):
        raise ValueError(f"agent {agent_id} not found")
    return get_agent(agent_id, tenant_id)


def heartbeat(tenant_id: str, agent_id: str) -> dict:
    if not db.get_agent(agent_id, tenant_id=tenant_id):
        raise ValueError(f"agent {agent_id} not found")
    db.set_agent_last_seen(agent_id, now_iso(), tenant_id=tenant_id)
    return get_agent(agent_id, tenant_id)


def _unsafe_text(s):
    return any(
        ord(c) < 0x20 or 0x7F <= ord(c) <= 0x9F
        or ord(c) in (0x00AD, 0x061C, 0x2060, 0xFEFF)
        or 0x200B <= ord(c) <= 0x200F
        or 0x202A <= ord(c) <= 0x202E
        or 0x2066 <= ord(c) <= 0x2069
        for c in s
    )


def update_agent_profile(tenant_id: str, agent_id: str, name, role) -> dict:
    """Owner edits display name / duty. None = leave unchanged; name may
    not become empty; role may be cleared to ''. Chinese names allowed.
    agent_id/product untouched, so the connection stays valid."""
    current = db.get_agent(agent_id, tenant_id=tenant_id)
    if not current:
        raise ValueError(f"agent {agent_id} not found")
    new_name = current["name"] if name is None else name.strip()
    new_role = current.get("role", "") if role is None else role.strip()
    if not new_name or len(new_name) > 128 or _unsafe_text(new_name):
        raise ValueError("invalid_name")
    if len(new_role) > 128 or _unsafe_text(new_role):
        raise ValueError("invalid_role")
    if not db.update_agent_profile(agent_id, tenant_id, new_name, new_role):
        raise ValueError(f"agent {agent_id} not found")
    return get_agent(agent_id, tenant_id)
