"""Hub upgrade items 5/7/9 helpers (yuse), wired into real paths:
guard_create -> named_acks.mirror, check_tenant_access -> secret_vault
get_for_agent/list_for_agent, onboarding_defaults -> named_acks.presence_view.
Without touching production secrets:
- Item7: idempotency guard for mirror/task creation (named_acks.mirror, task create)
- Item5: tenant isolation check before vault access
- Item9: onboarding defaults to push connection, no watchdog install
"""
import hashlib, sqlite3, threading, time, uuid

def idempotency_key(source_id, target, card_type):
    return hashlib.sha256(f"{source_id}|{target}|{card_type}".encode()).hexdigest()

def ensure_idempotency_table(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS idempotency_keys(
        idem_key TEXT PRIMARY KEY, result_id TEXT, owner TEXT, created_at REAL,
        heartbeat_at REAL, status TEXT NOT NULL DEFAULT 'claimed')""")
    cols = [r[1] for r in conn.execute("PRAGMA table_info(idempotency_keys)")]
    for col, ddl in (("owner", "ALTER TABLE idempotency_keys ADD COLUMN owner TEXT"),
                     ("heartbeat_at", "ALTER TABLE idempotency_keys ADD COLUMN heartbeat_at REAL"),
                     ("status", "ALTER TABLE idempotency_keys ADD COLUMN status TEXT NOT NULL DEFAULT 'claimed'")):
        if col not in cols:
            conn.execute(ddl)
    conn.commit()

def _db_now(conn):
    return conn.execute("SELECT (julianday('now')-2440587.5)*86400.0").fetchone()[0]

def _heartbeat_loop(db_path, key, owner, lease_secs, stop):
    # Own connection: sqlite connections are not shared across threads.
    # Owner-conditioned UPDATE: a stolen claim is never renewed by the
    # old winner. Process death stops the heartbeat, lease expiry then
    # allows takeover; create_fn must itself be idempotent downstream.
    try:
        c = sqlite3.connect(db_path, timeout=10)
    except Exception:
        return
    interval = max(0.05, min(lease_secs / 3.0, 5.0))
    while not stop.wait(interval):
        try:
            c.execute("UPDATE idempotency_keys SET heartbeat_at=(julianday('now')-2440587.5)*86400.0 "
                      "WHERE idem_key=? AND owner=? AND result_id IS NULL", (key, owner))
            c.commit()
        except Exception:
            break
    c.close()

def guard_create(conn, source_id, target, card_type, create_fn, wait_secs=5.0, lease_secs=60.0):
    """Atomic claim-first with owner token + heartbeat lease.
    Only INSERT winner creates; losers poll bounded wait and return pending
    (None, False) on timeout instead of stealing a live claim. Stale is
    judged by heartbeat_at (winner renews while create_fn runs, so a slow
    create past lease_secs is not stolen); takeover only after heartbeat
    stops and lease expires, via conditional delete on the seen heartbeat.
    Non-str/empty create result (0/False/None/bytes) deletes the claim and raises, never stored."""
    ensure_idempotency_table(conn)
    key = idempotency_key(source_id, target, card_type)
    owner = uuid.uuid4().hex
    deadline = time.time() + wait_secs
    while True:
        now = _db_now(conn)
        cur = conn.execute("INSERT OR IGNORE INTO idempotency_keys(idem_key,result_id,owner,created_at,heartbeat_at,status) VALUES(?,NULL,?,?,?,'claimed')",
                           (key, owner, now, now))
        conn.commit()
        if cur.rowcount == 1:
            stop = threading.Event(); hb = None
            row = conn.execute("PRAGMA database_list").fetchone()
            db_path = row[2] if row else ""
            if db_path:
                hb = threading.Thread(target=_heartbeat_loop, args=(db_path, key, owner, lease_secs, stop), daemon=True)
                hb.start()
            try:
                result_id = create_fn()
            except Exception:
                stop.set()
                conn.execute("DELETE FROM idempotency_keys WHERE idem_key=? AND owner=? AND result_id IS NULL", (key, owner))
                conn.commit()
                raise
            stop.set()
            if not isinstance(result_id, str) or not result_id.strip():
                # 0/False/None/bytes/empty: not a real id; never store
                # str(result) ("0"/"False"/"None") as a fake result.
                conn.execute("DELETE FROM idempotency_keys WHERE idem_key=? AND owner=? AND result_id IS NULL", (key, owner))
                conn.commit()
                raise ValueError(
                    f"create_fn must return a non-empty str id, got {type(result_id).__name__}; "
                    "claim released, nothing stored")
            cur = conn.execute("UPDATE idempotency_keys SET result_id=?, status='done' WHERE idem_key=? AND owner=? AND result_id IS NULL",
                               (result_id, key, owner))
            conn.commit()
            if cur.rowcount == 0:  # claim was taken over; report stored winner
                row = conn.execute("SELECT result_id FROM idempotency_keys WHERE idem_key=?", (key,)).fetchone()
                if row and row[0] is not None:
                    return row[0], False
                return None, False
            return result_id, True
        row = conn.execute("SELECT result_id, heartbeat_at, created_at FROM idempotency_keys WHERE idem_key=?", (key,)).fetchone()
        if row and row[0] is not None:
            return row[0], False
        seen_hb = (row[1] if row and row[1] is not None else row[2]) if row else None
        if seen_hb is not None and _db_now(conn) - seen_hb > lease_secs:
            conn.execute("DELETE FROM idempotency_keys WHERE idem_key=? AND result_id IS NULL AND COALESCE(heartbeat_at,created_at)=?", (key, seen_hb))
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
