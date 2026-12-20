"""Persistence for ChatGPT/Codex official adaptation.

Only hashes of OAuth codes/tokens are accepted by this layer. Callers must
hash secrets before calling it; raw tenant keys, agent keys, authorization
codes, access tokens, refresh tokens, and Codex credentials never belong in
these tables.
"""
import json

from app.messaging import loads_stored_json
from app.storage import connect


def _row(row):
    return dict(row) if row is not None else None


# --- OAuth clients -------------------------------------------------------

def insert_oauth_client(row):
    with connect() as conn:
        conn.execute(
            "INSERT INTO oauth_clients (client_id, client_name, "
            "redirect_uris_json, grant_types_json, response_types_json, "
            "token_endpoint_auth_method, scope, created_at, revoked_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL)",
            (
                row["client_id"],
                row.get("client_name") or "",
                json.dumps(row["redirect_uris"]),
                json.dumps(row["grant_types"]),
                json.dumps(row["response_types"]),
                row.get("token_endpoint_auth_method") or "none",
                row.get("scope") or "",
                row["created_at"],
            ),
        )
        conn.commit()
    return get_oauth_client(row["client_id"])


def get_oauth_client(client_id):
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM oauth_clients WHERE client_id = ?", (client_id,)
        ).fetchone()
    if row is None:
        return None
    out = dict(row)
    out["redirect_uris"] = loads_stored_json(out.pop("redirect_uris_json"), [], str)
    out["grant_types"] = loads_stored_json(out.pop("grant_types_json"), [], str)
    out["response_types"] = loads_stored_json(out.pop("response_types_json"), [], str)
    return out


# --- OAuth authorization codes ------------------------------------------

def insert_oauth_code(row):
    with connect() as conn:
        conn.execute(
            "INSERT INTO oauth_authorization_codes (code_hash, client_id, "
            "tenant_id, agent_id, redirect_uri, resource, scope, "
            "code_challenge, code_challenge_method, expires_at, used_at, "
            "created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'S256', ?, NULL, ?)",
            (
                row["code_hash"], row["client_id"], row["tenant_id"],
                row["agent_id"], row["redirect_uri"], row["resource"],
                row["scope"], row["code_challenge"], row["expires_at"],
                row["created_at"],
            ),
        )
        conn.commit()


def consume_oauth_code(code_hash, used_at):
    """Atomically mark a code used and return (row, already_used).

    Marking happens even if later validation fails, so a code cannot be
    probed repeatedly with different PKCE verifiers or redirect URIs.
    """
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT * FROM oauth_authorization_codes WHERE code_hash = ?",
            (code_hash,),
        ).fetchone()
        if row is None:
            conn.commit()
            return None, False
        already_used = row["used_at"] is not None
        if not already_used:
            conn.execute(
                "UPDATE oauth_authorization_codes SET used_at = ? "
                "WHERE code_hash = ? AND used_at IS NULL",
                (used_at, code_hash),
            )
        conn.commit()
        return dict(row), already_used


# --- OAuth tokens ---------------------------------------------------------

def insert_oauth_tokens(rows):
    with connect() as conn:
        conn.executemany(
            "INSERT INTO oauth_tokens (token_hash, token_type, client_id, "
            "tenant_id, agent_id, resource, scope, family_id, expires_at, "
            "revoked_at, created_at, last_used_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, NULL)",
            [
                (
                    r["token_hash"], r["token_type"], r["client_id"],
                    r["tenant_id"], r["agent_id"], r["resource"], r["scope"],
                    r["family_id"], r["expires_at"], r["created_at"],
                )
                for r in rows
            ],
        )
        conn.commit()


def get_oauth_token(token_hash):
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM oauth_tokens WHERE token_hash = ?", (token_hash,)
        ).fetchone()
    return _row(row)


def touch_oauth_token(token_hash, used_at):
    with connect() as conn:
        conn.execute(
            "UPDATE oauth_tokens SET last_used_at = ? WHERE token_hash = ?",
            (used_at, token_hash),
        )
        conn.commit()


def revoke_oauth_token(token_hash, revoked_at):
    with connect() as conn:
        cur = conn.execute(
            "UPDATE oauth_tokens SET revoked_at = ? "
            "WHERE token_hash = ? AND revoked_at IS NULL",
            (revoked_at, token_hash),
        )
        conn.commit()
        return cur.rowcount > 0


def revoke_oauth_family(family_id, revoked_at):
    with connect() as conn:
        cur = conn.execute(
            "UPDATE oauth_tokens SET revoked_at = ? "
            "WHERE family_id = ? AND revoked_at IS NULL",
            (revoked_at, family_id),
        )
        conn.commit()
        return cur.rowcount


def rotate_oauth_refresh(old_token_hash, revoked_at):
    """Atomically revoke a refresh token for rotation.

    Returns (row, already_revoked). Reuse of an already-revoked refresh
    token is a theft signal; the caller revokes the whole family.
    """
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT * FROM oauth_tokens WHERE token_hash = ?",
            (old_token_hash,),
        ).fetchone()
        if row is None:
            conn.commit()
            return None, False
        already_revoked = row["revoked_at"] is not None
        if not already_revoked:
            conn.execute(
                "UPDATE oauth_tokens SET revoked_at = ? "
                "WHERE token_hash = ? AND revoked_at IS NULL",
                (revoked_at, old_token_hash),
            )
        conn.commit()
        return dict(row), already_revoked


# --- Codex thread/run/event ledger ---------------------------------------

def get_codex_thread(tenant_id, agent_id, task_id):
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM codex_threads WHERE tenant_id = ? "
            "AND agent_id = ? AND task_id = ?",
            (tenant_id, agent_id, task_id),
        ).fetchone()
    return _row(row)


def upsert_codex_thread(row):
    with connect() as conn:
        conn.execute(
            "INSERT INTO codex_threads (tenant_id, agent_id, task_id, "
            "thread_id, workspace_path, sandbox, approval_mode, status, "
            "last_error, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT (tenant_id, agent_id, task_id) DO UPDATE SET "
            "thread_id = excluded.thread_id, "
            "workspace_path = excluded.workspace_path, "
            "sandbox = excluded.sandbox, "
            "approval_mode = excluded.approval_mode, "
            "status = excluded.status, last_error = excluded.last_error, "
            "updated_at = excluded.updated_at",
            (
                row["tenant_id"], row["agent_id"], row["task_id"],
                row["thread_id"], row.get("workspace_path") or "",
                row.get("sandbox") or "read_only",
                row.get("approval_mode") or "deny_all",
                row.get("status") or "idle", row.get("last_error") or "",
                row["created_at"], row["updated_at"],
            ),
        )
        conn.commit()
    return get_codex_thread(row["tenant_id"], row["agent_id"], row["task_id"])


def update_codex_thread(tenant_id, agent_id, task_id, fields):
    allowed = {"thread_id", "workspace_path", "sandbox", "approval_mode",
               "status", "last_error", "updated_at"}
    updates = {k: v for k, v in fields.items() if k in allowed}
    if not updates:
        return get_codex_thread(tenant_id, agent_id, task_id)
    assignments = ", ".join(f"{k} = ?" for k in updates)
    with connect() as conn:
        conn.execute(
            f"UPDATE codex_threads SET {assignments} WHERE tenant_id = ? "
            "AND agent_id = ? AND task_id = ?",
            (*updates.values(), tenant_id, agent_id, task_id),
        )
        conn.commit()
    return get_codex_thread(tenant_id, agent_id, task_id)


def insert_codex_run(row):
    with connect() as conn:
        conn.execute(
            "INSERT INTO codex_runs (run_id, tenant_id, agent_id, task_id, "
            "thread_id, reason, status, approval_state, final_response, "
            "error, created_at, updated_at, completed_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, '', '', ?, ?, NULL)",
            (
                row["run_id"], row["tenant_id"], row["agent_id"],
                row["task_id"], row.get("thread_id"), row["reason"],
                row.get("status") or "queued",
                row.get("approval_state") or "none",
                row["created_at"], row["updated_at"],
            ),
        )
        conn.commit()
    return get_codex_run(row["tenant_id"], row["run_id"])


def get_codex_run(tenant_id, run_id):
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM codex_runs WHERE tenant_id = ? AND run_id = ?",
            (tenant_id, run_id),
        ).fetchone()
    return _row(row)


def list_codex_runs(tenant_id, agent_id=None, task_id=None, limit=50):
    sql = "SELECT * FROM codex_runs WHERE tenant_id = ?"
    args = [tenant_id]
    if agent_id:
        sql += " AND agent_id = ?"
        args.append(agent_id)
    if task_id:
        sql += " AND task_id = ?"
        args.append(task_id)
    sql += " ORDER BY created_at DESC, run_id DESC LIMIT ?"
    args.append(max(1, min(int(limit), 200)))
    with connect() as conn:
        rows = conn.execute(sql, args).fetchall()
    return [dict(r) for r in rows]


def update_codex_run(tenant_id, run_id, fields):
    allowed = {"thread_id", "status", "approval_state", "final_response",
               "error", "updated_at", "completed_at"}
    updates = {k: v for k, v in fields.items() if k in allowed}
    if not updates:
        return get_codex_run(tenant_id, run_id)
    assignments = ", ".join(f"{k} = ?" for k in updates)
    with connect() as conn:
        conn.execute(
            f"UPDATE codex_runs SET {assignments} "
            "WHERE tenant_id = ? AND run_id = ?",
            (*updates.values(), tenant_id, run_id),
        )
        conn.commit()
    return get_codex_run(tenant_id, run_id)


def claim_codex_run(tenant_id, run_id, fields):
    """Atomically move a queued run to running; None if already claimed.

    A job-queue retry (lease expiry while a long turn is still running,
    or a duplicate delivery) must not execute the same Codex turn twice,
    so only the caller that wins queued -> running may call the backend.
    """
    allowed = {"thread_id", "approval_state", "updated_at"}
    updates = {k: v for k, v in fields.items() if k in allowed}
    updates["status"] = "running"
    assignments = ", ".join(f"{k} = ?" for k in updates)
    with connect() as conn:
        cur = conn.execute(
            f"UPDATE codex_runs SET {assignments} "
            "WHERE tenant_id = ? AND run_id = ? AND status = 'queued'",
            (*updates.values(), tenant_id, run_id),
        )
        conn.commit()
        if cur.rowcount != 1:
            return None
    return get_codex_run(tenant_id, run_id)


def insert_codex_event(row):
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO codex_events (run_id, tenant_id, agent_id, task_id, "
            "event_type, payload_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                row["run_id"], row["tenant_id"], row["agent_id"],
                row["task_id"], row["event_type"],
                json.dumps(row.get("payload") or {}, ensure_ascii=False),
                row["created_at"],
            ),
        )
        conn.commit()
        return cur.lastrowid


def list_codex_events(tenant_id, run_id, limit=200):
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM codex_events WHERE tenant_id = ? AND run_id = ? "
            "ORDER BY event_id LIMIT ?",
            (tenant_id, run_id, max(1, min(int(limit), 1000))),
        ).fetchall()
    out = []
    for row in rows:
        item = dict(row)
        item["payload"] = loads_stored_json(item.pop("payload_json"), {})
        out.append(item)
    return out
