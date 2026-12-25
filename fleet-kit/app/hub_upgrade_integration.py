"""Real-path integration for Hub upgrade items 5/7/9 (yuse).
Wires drill layer into fleet-kit/app paths without touching production secrets:
- Item7: idempotency guard for mirror/task creation (named_acks.mirror, task create)
- Item5: tenant isolation check before vault access
- Item9: onboarding defaults to push connection, no watchdog install
"""
import hashlib, sqlite3

def idempotency_key(source_id, target, card_type):
    return hashlib.sha256(f"{source_id}|{target}|{card_type}".encode()).hexdigest()

def ensure_idempotency_table(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS idempotency_keys(
        idem_key TEXT PRIMARY KEY, result_id TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP)""")
    conn.commit()

def guard_create(conn, source_id, target, card_type, create_fn):
    """Run create_fn once per idempotency key; replays (incl. push replays)
    return the original result without creating a duplicate."""
    ensure_idempotency_table(conn)
    key = idempotency_key(source_id, target, card_type)
    row = conn.execute("SELECT result_id FROM idempotency_keys WHERE idem_key=?", (key,)).fetchone()
    if row:
        return row[0], False
    result_id = create_fn()
    conn.execute("INSERT OR IGNORE INTO idempotency_keys(idem_key,result_id) VALUES(?,?)", (key, str(result_id)))
    conn.commit()
    row = conn.execute("SELECT result_id FROM idempotency_keys WHERE idem_key=?", (key,)).fetchone()
    return row[0], True

def check_tenant_access(owner_tenant, requester_tenant, audit_log=None):
    if owner_tenant != requester_tenant:
        if audit_log is not None:
            audit_log.append({"event": "cross_tenant_reject", "owner": owner_tenant, "requester": requester_tenant})
        raise PermissionError("cross-tenant access rejected")
    return True

def onboarding_defaults(agent):
    """New agents join with push connection by default; no watchdog/polling."""
    return {"agent": agent, "connection": "push_sse", "watchdog": False,
            "polling": False, "wake_fallback": ["email", "webhook", "muse_network"],
            "ack_deadline_secs": 15, "substantive_deadline_secs": 60}

def reconcile_existing_mirrors(cards):
    """Per-card reconciliation for existing stock; never bulk-delete."""
    seen, out = {}, []
    for c in cards:
        key = idempotency_key(c.get("source_id",""), c.get("target",""), c.get("card_type","mirror"))
        dup = key in seen
        seen.setdefault(key, c.get("id"))
        out.append({"id": c.get("id"), "idem_key": key[:16],
                    "duplicate_of": seen[key] if dup else None,
                    "action": "review_duplicate" if dup else "keep_or_close_after_check"})
    return out
