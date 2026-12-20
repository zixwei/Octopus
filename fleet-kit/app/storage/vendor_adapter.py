"""Persistence for Grok/Cursor official runner ledgers.

Only external run/agent ids and redacted event payloads belong here.
Vendor API keys, MCP bearers, and OAuth tokens never enter these tables;
callers keep them in the Hub process environment only.
"""
import json

from app.messaging import loads_stored_json
from app.storage import connect


def _row(row):
    return dict(row) if row is not None else None


def get_vendor_thread(vendor, tenant_id, agent_id, task_id):
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM vendor_threads WHERE vendor = ? "
            "AND tenant_id = ? AND agent_id = ? AND task_id = ?",
            (vendor, tenant_id, agent_id, task_id),
        ).fetchone()
    return _row(row)


def upsert_vendor_thread(row):
    with connect() as conn:
        conn.execute(
            "INSERT INTO vendor_threads (vendor, tenant_id, agent_id, "
            "task_id, external_id, status, last_error, created_at, "
            "updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT (vendor, tenant_id, agent_id, task_id) DO UPDATE "
            "SET external_id = excluded.external_id, "
            "status = excluded.status, last_error = excluded.last_error, "
            "updated_at = excluded.updated_at",
            (
                row["vendor"], row["tenant_id"], row["agent_id"],
                row["task_id"], row["external_id"],
                row.get("status") or "idle", row.get("last_error") or "",
                row["created_at"], row["updated_at"],
            ),
        )
        conn.commit()
    return get_vendor_thread(
        row["vendor"], row["tenant_id"], row["agent_id"], row["task_id"]
    )


def update_vendor_thread(vendor, tenant_id, agent_id, task_id, fields):
    allowed = {"external_id", "status", "last_error", "updated_at"}
    updates = {k: v for k, v in fields.items() if k in allowed}
    if not updates:
        return get_vendor_thread(vendor, tenant_id, agent_id, task_id)
    assignments = ", ".join(f"{k} = ?" for k in updates)
    with connect() as conn:
        conn.execute(
            f"UPDATE vendor_threads SET {assignments} WHERE vendor = ? "
            "AND tenant_id = ? AND agent_id = ? AND task_id = ?",
            (*updates.values(), vendor, tenant_id, agent_id, task_id),
        )
        conn.commit()
    return get_vendor_thread(vendor, tenant_id, agent_id, task_id)


def insert_vendor_run(row):
    with connect() as conn:
        conn.execute(
            "INSERT INTO vendor_runs (run_id, vendor, tenant_id, agent_id, "
            "task_id, external_id, reason, status, final_response, error, "
            "created_at, updated_at, completed_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, '', '', ?, ?, NULL)",
            (
                row["run_id"], row["vendor"], row["tenant_id"],
                row["agent_id"], row["task_id"], row.get("external_id"),
                row["reason"], row.get("status") or "queued",
                row["created_at"], row["updated_at"],
            ),
        )
        conn.commit()
    return get_vendor_run(row["tenant_id"], row["run_id"])


def get_vendor_run(tenant_id, run_id):
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM vendor_runs WHERE tenant_id = ? AND run_id = ?",
            (tenant_id, run_id),
        ).fetchone()
    return _row(row)


def update_vendor_run(tenant_id, run_id, fields):
    allowed = {"external_id", "status", "final_response", "error",
               "updated_at", "completed_at"}
    updates = {k: v for k, v in fields.items() if k in allowed}
    if not updates:
        return get_vendor_run(tenant_id, run_id)
    assignments = ", ".join(f"{k} = ?" for k in updates)
    with connect() as conn:
        conn.execute(
            f"UPDATE vendor_runs SET {assignments} "
            "WHERE tenant_id = ? AND run_id = ?",
            (*updates.values(), tenant_id, run_id),
        )
        conn.commit()
    return get_vendor_run(tenant_id, run_id)


def claim_vendor_run(tenant_id, run_id, fields):
    """Atomically move a queued run to running; None if already claimed.

    A job-queue retry must not dispatch the same vendor turn twice
    (a Cursor run can push branches/PRs; a Grok run spends API credit).
    """
    allowed = {"external_id", "updated_at"}
    updates = {k: v for k, v in fields.items() if k in allowed}
    updates["status"] = "running"
    assignments = ", ".join(f"{k} = ?" for k in updates)
    with connect() as conn:
        cur = conn.execute(
            f"UPDATE vendor_runs SET {assignments} "
            "WHERE tenant_id = ? AND run_id = ? AND status = 'queued'",
            (*updates.values(), tenant_id, run_id),
        )
        conn.commit()
        if cur.rowcount != 1:
            return None
    return get_vendor_run(tenant_id, run_id)


def insert_vendor_event(row):
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO vendor_events (run_id, vendor, tenant_id, "
            "agent_id, task_id, event_type, payload_json, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                row["run_id"], row["vendor"], row["tenant_id"],
                row["agent_id"], row["task_id"], row["event_type"],
                json.dumps(row.get("payload") or {}, ensure_ascii=False),
                row["created_at"],
            ),
        )
        conn.commit()
        return cur.lastrowid


def list_vendor_events(tenant_id, run_id, limit=200):
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM vendor_events WHERE tenant_id = ? AND run_id = ? "
            "ORDER BY event_id LIMIT ?",
            (tenant_id, run_id, max(1, min(int(limit), 1000))),
        ).fetchall()
    out = []
    for row in rows:
        item = dict(row)
        item["payload"] = loads_stored_json(item.pop("payload_json"), {})
        out.append(item)
    return out
