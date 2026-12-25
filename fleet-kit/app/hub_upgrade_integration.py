"""Standalone helpers for Hub upgrade items 5/7/9 (yuse).
NOT yet wired into named_acks mirror / task create / vault / onboarding paths;
wiring into those real paths is a named follow-up for muse/guse acceptance to rule on.
Without touching production secrets:
- Item7: idempotency guard for mirror/task creation (named_acks.mirror, task create)
- Item5: tenant isolation check before vault access
- Item9: onboarding defaults to push connection, no watchdog install
"""
import hashlib, sqlite3, time, uuid

def idempotency_key(source_id, target, card_type):
    return hashlib.sha256(f"{source_id}|{target}|{card_type}".encode()).hexdigest()

def ensure_idempotency_table(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS idempotency_keys(
        idem_key TEXT PRIMARY KEY, result_id TEXT, owner TEXT, created_at REAL)""")
    cols = [r[1] for r in conn.execute("PRAGMA table_info(idempotency_keys)")]
    if "owner" not in cols:
        conn.execute("ALTER TABLE idempotency_keys ADD COLUMN owner TEXT")
    conn.commit()

def guard_create(conn, source_id, target, card_type, create_fn, wait_secs=5.0, lease_secs=60.0):
    """Atomic claim-first with owner token + created_at lease.
    Only INSERT winner creates; losers poll bounded wait and return pending
    (None, False) on timeout instead of stealing a live claim. A claim is
    stale only when its created_at age exceeds lease_secs (>> create budget).
    Winner updates/deletes only its own claim."""
    ensure_idempotency_table(conn)
    key = idempotency_key(source_id, target, card_type)
    owner = uuid.uuid4().hex
    deadline = time.time() + wait_secs
    while True:
        cur = conn.execute("INSERT OR IGNORE INTO idempotency_keys(idem_key,result_id,owner,created_at) VALUES(?,NULL,?,?)",
                           (key, owner, time.time()))
        conn.commit()
        if cur.rowcount == 1:
            try:
                result_id = create_fn()
            except Exception:
                conn.execute("DELETE FROM idempotency_keys WHERE idem_key=? AND owner=? AND result_id IS NULL", (key, owner))
                conn.commit()
                raise
            conn.execute("UPDATE idempotency_keys SET result_id=? WHERE idem_key=? AND owner=? AND result_id IS NULL",
                         (str(result_id), key, owner))
            conn.commit()
            return str(result_id), True
        row = conn.execute("SELECT result_id, created_at FROM idempotency_keys WHERE idem_key=?", (key,)).fetchone()
        if row and row[0] is not None:
            return row[0], False
        if row and row[1] is not None and time.time() - row[1] > lease_secs:
            conn.execute("DELETE FROM idempotency_keys WHERE idem_key=? AND result_id IS NULL AND created_at=?", (key, row[1]))
            conn.commit()
            continue
        if time.time() > deadline:
            return None, False
        time.sleep(0.01)

def check_tenant_access(owner_tenant, requester_tenant, audit_log=None):
    if not isinstance(owner_tenant, str) or not isinstance(requester_tenant, str) or not owner_tenant.strip() or not requester_tenant.strip():
        if audit_log is not None:
            audit_log.append({"event": "missing_tenant_reject", "owner": owner_tenant, "requester": requester_tenant})
        raise PermissionError("missing tenant rejected")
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
        if not isinstance(c, dict) or not c.get("source_id") or not c.get("target"):
            out.append({"id": c.get("id") if isinstance(c, dict) else None, "idem_key": None, "duplicate_of": None,
                        "action": "unknown_needs_identity"})
            continue
        key = idempotency_key(c.get("source_id",""), c.get("target",""), c.get("card_type","mirror"))
        dup = key in seen
        seen.setdefault(key, c.get("id"))
        out.append({"id": c.get("id"), "idem_key": key[:16],
                    "duplicate_of": seen[key] if dup else None,
                    "action": "review_duplicate" if dup else "keep_or_close_after_check"})
    return out
