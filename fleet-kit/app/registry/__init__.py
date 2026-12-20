"""Module 2 - Fleet Control Plane (Agent Registry).

Agents are tenant-scoped. Admin approve/suspend requires the caller's tenant
to own the agent.
"""
import json
import logging
from datetime import datetime, timezone

from app import _p0_path  # noqa: F401  (repo-root octopus on sys.path)
from octopus.fleet.constants import RESERVED_AGENT_IDS

from app.messaging import now_iso
from app import native_agents
from app import storage as db

logger = logging.getLogger("agent_fleet_hub.registry")


# 360s, not 60s (2026-12-16): muse/guse run minutes-scale loops
# (5-minute patrol / heartbeat), so a 60s window showed them offline
# (red dot) while actively working -- measured guse last_seen 109s
# old and already "offline", muse flickering. 360s covers a 5-minute
# loop plus jitter; a truly dead agent still goes offline within
# 6 minutes, and lease_expired stays a separate, stricter signal.
ONLINE_THRESHOLD_SECONDS = 360
# Watch-loop heartbeat cadence. The client caps each long-poll segment
# at this interval and heartbeats every segment, so a live watcher is
# seen at least every ~30s -- 12x inside the offline threshold, no
# false offline while polling; a dead agent still flips offline at
# 360s. Keep client HEARTBEAT_INTERVAL_SECONDS in agent_connect.py in
# sync with this value.
HEARTBEAT_INTERVAL_SECONDS = 30
# Small tolerance for clock skew between the writer of last_seen_at and
# this reader. Beyond it, a future timestamp is not "seen recently": a
# dead agent with a future last_seen_at (or a large server clock
# rollback) must not stay online until wall time catches up (wuse
# review of PR #279, F1). Presence means seen within the last
# ONLINE_THRESHOLD_SECONDS, allowing at most this much future skew.
FUTURE_SKEW_SECONDS = 30


def _parse_iso(value):
    """Total parser: any malformed last_seen_at -> None (-> offline),
    never an exception. Writers always store aware UTC ISO strings, so
    a naive / date-only value is corrupt data, not UTC to assume: it
    must read offline, not crash the agents list on naive-vs-aware
    subtraction and not guess its way online (PR #279 review, F2)."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    if text[-1] in ("Z", "z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except (AttributeError, TypeError, ValueError, OverflowError):
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed


def presence_for(row):
    """Derived online presence: online iff the agent's last heartbeat is
    within ONLINE_THRESHOLD_SECONDS, else offline. Never seen -> offline.
    Independent of the admin lifecycle status (Pending/Active/Suspended)."""
    if not isinstance(row, dict):
        return "offline"
    last_seen = _parse_iso(row.get("last_seen_at"))
    now = _parse_iso(now_iso())
    if last_seen is None or now is None:
        return "offline"
    elapsed = (now - last_seen).total_seconds()
    if -FUTURE_SKEW_SECONDS <= elapsed <= ONLINE_THRESHOLD_SECONDS:
        return "online"
    return "offline"


def validate_capabilities(capabilities) -> list:
    """One validation for every capability write path (registration,
    connect code, PATCH): <=32 tags, each non-empty, <=64 chars, no
    unsafe text, de-duplicated keeping order."""
    if capabilities is None:
        return []
    if not isinstance(capabilities, list) or len(capabilities) > 32:
        raise ValueError("invalid_capability")
    out = []
    for cap in capabilities:
        if not isinstance(cap, str):
            raise ValueError("invalid_capability")
        tag = cap.strip()
        if not tag or len(tag) > 64 or _unsafe_text(tag):
            raise ValueError("invalid_capability")
        if tag not in out:
            out.append(tag)
    return out


def register_agent(
    tenant_id: str, agent_id: str, name: str, endpoint: str, capabilities: list,
    *, allow_reserved: bool = False
) -> dict:
    # F1r: reserved system/principal ids (console/orchestrator/worker +
    # user/owner/lead/sweeper) are never mintable agents on any creation
    # path. allow_reserved exists only to seed a pre-existing legacy row
    # in tests/migrations; HTTP creation never passes it.
    if not allow_reserved and isinstance(agent_id, str) \
            and agent_id.strip().lower() in RESERVED_AGENT_IDS:
        raise ValueError("reserved_agent_id")
    capabilities = validate_capabilities(capabilities)
    existing = db.get_agent(agent_id)
    if existing:
        raise ValueError(f"agent {agent_id} already registered")
    created_at = now_iso()
    db.insert_agent(
        agent_id, tenant_id, name, endpoint, capabilities, "Pending", created_at
    )
    return get_agent(agent_id, tenant_id)


def _enrich_presence(row, board="unset"):
    """Realtime step 1: online / offline / lease_expired in one place.
    presence keeps its old online|offline contract; presence_state adds
    lease_expired when the agent holds a fleet lease past its expiry,
    with the lease task/attempt/expiry the Agents page shows."""
    try:
        row["presence"] = presence_for(row)
    except Exception:  # noqa: BLE001 -- one bad row must not 500 the list
        logger.warning("presence derivation failed; reporting offline",
                       exc_info=True)
        row["presence"] = "offline"
    row["presence_state"] = row["presence"]
    row["lease_expires_at"] = None
    row["lease_task_id"] = None
    row["lease_attempt_id"] = None
    row["heartbeat_status"] = None
    row["heartbeat_at"] = None
    if board == "unset":
        try:
            from app import fleet as fleet_service
            board = fleet_service.read_board(row["tenant_id"])
        except Exception:  # noqa: BLE001 -- presence must never break listing
            return row
    if board is None:
        return row
    hb = board.status_table.get(row["agent_id"].lower())
    if hb is not None:
        row["heartbeat_status"] = hb.status.value
        row["heartbeat_at"] = hb.at.isoformat() if hb.at else None
    now = datetime.now(timezone.utc)
    # Holding several cards: report the earliest-expiring lease, so an
    # expired one is never masked by a later-expiring card listed first.
    held = [t for t in board.tasks.values()
            if (t.holder or "").lower() == row["agent_id"].lower()
            and t.lease_expires]
    if held:
        t = min(held, key=lambda x: x.lease_expires)
        row["lease_expires_at"] = t.lease_expires.isoformat()
        row["lease_task_id"] = t.id
        row["lease_attempt_id"] = t.current_attempt
        if t.lease_expires <= now:
            row["presence_state"] = "lease_expired"
    return row


def _enrich_native(row):
    """Native-product handshake axis (app.native_agents): a ChatGPT/
    Codex/Grok/Grok Bot/Cursor member with no OAuth/runner evidence
    is pending -- a fake entry if shown as connected. Ordinary
    members get not_native. Never breaks listing."""
    try:
        row["native_handshake"] = native_agents.handshake(
            row["tenant_id"], row["agent_id"], row.get("product"))
    except Exception:  # noqa: BLE001
        row["native_handshake"] = {
            "state": "pending" if native_agents.is_native_product(
                row.get("product")) else "not_native",
            "product_key": native_agents.native_product_key(
                row.get("product")),
            "evidence": [], "last_handshake_at": None,
            "hub_can_wake": native_agents.hub_can_wake(row.get("product")),
        }
    return row

def get_agent(agent_id: str, tenant_id: str | None = None):
    row = db.get_agent(agent_id, tenant_id=tenant_id)
    if not row:
        return None
    # Sole source: capability_table; agents.capabilities is a mirror.
    row["capabilities"] = db.capability_names_map(
        row["tenant_id"]).get(row["agent_id"], [])
    _enrich_presence(row)
    _enrich_connection(row)
    row["subscription_status"], row["subscription_expires_at"] = db.subscription_summary_for_agent(row["tenant_id"], row["agent_id"])
    row["is_demo"] = row["tenant_id"] == "demo-tenant"
    # #qsbm6z: dispatch switch as a real bool (default ON).
    row["can_dispatch"] = bool(row.get("can_dispatch", 1))
    _enrich_native(row)
    return row


def list_agents(tenant_id: str | None = None):
    out = []
    boards = {}  # one board read per tenant, not one per agent row
    caps_by_tenant = {}
    for row in db.list_agents(tenant_id=tenant_id):
        if row["tenant_id"] not in caps_by_tenant:
            caps_by_tenant[row["tenant_id"]] = db.capability_names_map(
                row["tenant_id"])
        row["capabilities"] = caps_by_tenant[row["tenant_id"]].get(
            row["agent_id"], [])
        tid = row["tenant_id"]
        if tid not in boards:
            try:
                from app import fleet as fleet_service
                boards[tid] = fleet_service.read_board(tid)
            except Exception:  # noqa: BLE001 -- presence must never break listing
                boards[tid] = None
        _enrich_presence(row, board=boards[tid])
        _enrich_connection(row)
        row["subscription_status"], row["subscription_expires_at"] = db.subscription_summary_for_agent(row["tenant_id"], row["agent_id"])
        row["is_demo"] = row["tenant_id"] == "demo-tenant"
        row["can_dispatch"] = bool(row.get("can_dispatch", 1))
        _enrich_native(row)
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


def heartbeat(tenant_id: str, agent_id: str, reconnected: bool = False,
              disconnect_reason=None, reconnect_event_id=None,
              runtime_location=None, model_name=None,
              model_provider=None) -> dict:
    if not db.get_agent(agent_id, tenant_id=tenant_id):
        raise ValueError(f"agent {agent_id} not found")
    reason = None
    if reconnected and isinstance(disconnect_reason, str):
        reason = "".join(
            c for c in disconnect_reason.strip()[:200]
            if ord(c) >= 0x20 and not 0x7F <= ord(c) <= 0x9F) or None
    event_id = None
    if reconnected and isinstance(reconnect_event_id, str):
        event_id = "".join(
            c for c in reconnect_event_id.strip()[:64]
            if c.isalnum() or c in "-_") or None
    db.record_agent_heartbeat(
        agent_id, now_iso(), tenant_id=tenant_id,
        reconnected=bool(reconnected), disconnect_reason=reason,
        reconnect_event_id=event_id, runtime_location=runtime_location,
        model_name=model_name, model_provider=model_provider)
    return get_agent(agent_id, tenant_id)


def _enrich_connection(row):
    """Queryable connection ledger on every agent row."""
    try:
        count = int(row.get("reconnect_count") or 0)
    except (TypeError, ValueError, OverflowError):
        count = 0
    row["connection"] = {
        "reconnect_count": max(count, 0),
        "last_heartbeat_at": row.get("last_seen_at"),
        "last_reconnect_at": row.get("last_reconnect_at"),
        "last_disconnect_reason": row.get("last_disconnect_reason"),
        "heartbeat_interval_seconds": HEARTBEAT_INTERVAL_SECONDS,
        "online_threshold_seconds": ONLINE_THRESHOLD_SECONDS,
    }
    return row


def _unsafe_text(s):
    return any(
        ord(c) < 0x20 or 0x7F <= ord(c) <= 0x9F
        or ord(c) in (0x00AD, 0x061C, 0x2060, 0xFEFF)
        or 0x200B <= ord(c) <= 0x200F
        or 0x202A <= ord(c) <= 0x202E
        or 0x2066 <= ord(c) <= 0x2069
        for c in s
    )


def update_agent_profile(tenant_id: str, agent_id: str, name, role, capabilities=None,
                         can_dispatch=None) -> dict:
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
    # Static capability table: owner-maintained tags, no probe
    # verification (realtime step 3). None = leave unchanged.
    new_caps = None
    if capabilities is not None:
        new_caps = validate_capabilities(capabilities)
    if not db.update_agent_profile(agent_id, tenant_id, new_name, new_role, new_caps,
                                   can_dispatch=can_dispatch):
        raise ValueError(f"agent {agent_id} not found")
    return get_agent(agent_id, tenant_id)
