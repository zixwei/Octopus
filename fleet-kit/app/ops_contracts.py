"""Ops contracts for recovery drills, alerting, A2A envelope, MCP writes,
cost ledger and model routing (items 2 and 12).

Pure functions only: no I/O, no production access, no secret handling.
Private keys never pass through chat or files; drills reference a key
custody path by name only and run isolated, never overwriting production.
"""
from __future__ import annotations

# --- Item 2: alert mapping (fixed) ---
# level: info (log only) / warning (aggregate) / critical (immediate)
def alert_level(event: str, *, recovered_seconds: float | None = None,
                cert_days_left: float | None = None) -> str:
    if event == "listener_killed":
        # watchdog self-heals within 60s -> downgrade to info
        if recovered_seconds is not None and recovered_seconds <= 60:
            return "info"
        return "warning"
    if event == "db_disconnected":
        return "critical"
    if event in ("queue_oldest_wait_over_threshold", "backup_overdue"):
        return "warning"
    if event == "cert_expiring":
        if cert_days_left is None:
            return "warning"
        if cert_days_left <= 3:
            return "critical"
        if cert_days_left <= 14:
            return "info"
        return "info"
    return "warning"


def dedup_alerts(alerts: list[dict]) -> list[dict]:
    """Same cause merges to one; unchanged repeats are dropped (anti-spam)."""
    seen: dict[str, dict] = {}
    for a in alerts:
        key = f"{a.get('cause')}|{a.get('level')}"
        if key not in seen:
            seen[key] = dict(a, count=1)
        else:
            seen[key]["count"] += 1
    return list(seen.values())


# --- Item 2: restore drill verdict ---
CORE_TABLES = ("tasks", "agents", "secrets_meta")

def verify_restore(manifest_counts: dict, actual_counts: dict,
                   sample_pairs: list[tuple], *, isolated: bool,
                   overwrites_production: bool) -> dict:
    """PASS only if isolated, no production overwrite, core counts exact,
    and 20 sampled tasks match verbatim. Any mismatch is FAIL."""
    reasons = []
    if not isolated:
        reasons.append("not_isolated")
    if overwrites_production:
        reasons.append("overwrites_production")
    for t in CORE_TABLES:
        if manifest_counts.get(t) != actual_counts.get(t):
            reasons.append(f"count_mismatch:{t}")
    if len(sample_pairs) < 20:
        reasons.append("sample_lt_20")
    elif any(a != b for a, b in sample_pairs[:20]):
        reasons.append("sample_mismatch")
    return {"verdict": "PASS" if not reasons else "FAIL", "reasons": reasons}


# --- Item 12: A2A task envelope ---
ENVELOPE_REQUIRED = ("version", "task_id", "attempt", "holder", "lease_until",
                     "acceptance", "deliverables")
SUPPORTED_MAJORS = (1, 2)  # old version tested alongside current

def validate_envelope(env) -> dict:
    if not isinstance(env, dict):
        return {"ok": False, "error": "envelope_not_object"}
    missing = [f for f in ENVELOPE_REQUIRED if f not in env]
    if missing:
        return {"ok": False, "error": "missing_fields", "missing": missing}
    try:
        major = int(str(env["version"]).split(".")[0])
    except (ValueError, IndexError):
        return {"ok": False, "error": "bad_version"}
    if major not in SUPPORTED_MAJORS:
        return {"ok": False, "error": "unsupported_major", "major": major}
    # unknown fields are ignored (additive-only compatibility)
    return {"ok": True, "major": major}


# --- Item 12: MCP write confirmation ---
def mcp_write_decision(*, registered: bool, is_write: bool, confirmer,
                       acceptor, confirmed: bool, timed_out: bool) -> dict:
    if not registered:
        return {"allow": False, "reason": "unregistered_tool"}
    if not is_write:
        return {"allow": True, "reason": "read_only"}
    if timed_out:
        return {"allow": False, "reason": "confirm_timeout_auto_reject"}
    if not confirmed:
        return {"allow": False, "reason": "not_confirmed"}
    if confirmer != acceptor:
        return {"allow": False, "reason": "confirmer_not_acceptor"}
    return {"allow": True, "reason": "confirmed_by_acceptor",
            "record_event": True}


# --- Item 12: cost ledger, per-unit, never converted ---
COST_UNITS = ("tokens", "points", "usd", "gpu_hours")

def cost_reconcile(entries: list[dict]) -> dict:
    """Totals per unit and per view; units never converted into each other.
    Unknown amounts (None) are counted, never estimated."""
    totals = {u: 0 for u in COST_UNITS}
    unknown = {u: 0 for u in COST_UNITS}
    by_agent: dict = {}
    for e in entries:
        for u in COST_UNITS:
            v = e.get(u)
            if v is None:
                unknown[u] += 1
            else:
                totals[u] += v
                by_agent.setdefault(e.get("agent"), {x: 0 for x in COST_UNITS})
                by_agent[e.get("agent")][u] += v
    return {"totals": totals, "unknown_counts": unknown, "by_agent": by_agent,
            "entries": len(entries)}


# --- Item 12: model routing, AMD whitelist first ---
AMD_WHITELIST = ("Qwen4-35B-A3B", "DeepSeek-V4.1-Flash", "Gemma-4-31B-IT")
ROUTES = {
    "review_second_read": AMD_WHITELIST,
    "summary": AMD_WHITELIST,
    "code": AMD_WHITELIST,
    "longform": AMD_WHITELIST,
}

def route_model(task_type: str, failed: tuple = ()) -> dict:
    chain = ROUTES.get(task_type, AMD_WHITELIST)
    for m in chain:
        if m not in failed:
            return {"model": m, "chain": list(chain), "fallback_used": bool(failed)}
    return {"model": None, "chain": list(chain), "fallback_used": True,
            "reason": "whitelist_exhausted_own_token_last"}
