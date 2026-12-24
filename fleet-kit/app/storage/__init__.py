"""Module 5 - Storage & Workspace (persistence).

Thin SQLite layer. Every table write goes through here so the PostgreSQL
adapter (planned, plan v0.2.6 §23) can replace this module without touching
the other five modules. No ORM: plain SQL, one connection per call.
"""
import base64
import hashlib
import json
import math
import os
import re
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path

from app import config, delivery_wake
from app.messaging import (clean_surrogates, clean_surrogates_deep,
                           loads_stored_json)
from app.storage import job_queue  # noqa: F401  (P2 split)
from app.storage import pool as _pool
from app.storage.pool import (  # noqa: F401  (re-exported for callers/tests)
    NestedPoolExhausted,
    PoolApiForbidden,
    PoolConnectionReturned,
    PoolExhausted,
    pool_stats,
)

# #malx5y F2: sane caps for agent-reported bubble meta. Unbounded
# huge ints (e.g. 10**400) decode as Infinity in Dart and crash the
# client's whole message list; above the cap we fall back to the
# Hub-derived value. Caps are generous (1M tool steps, 365 days)
# yet far below any client integer limit.
MAX_REPORTED_STEPS = 1_000_000
MAX_REPORTED_DURATION_SECONDS = 31_536_000

def _sanitize_nonfinite(value):
    """Replace non-finite floats (NaN/Inf) with None, recursively.

    #malx5y F3: stored payloads can carry NaN/Inf (JSON ``NaN`` /
    ``1e400`` parse to non-finite floats). Echoed raw, Starlette's
    ``json.dumps(..., allow_nan=False)`` raises and the whole
    message list 500s, even though meta already falls back. Clean
    on read so already-stored rows are covered too. Iterative so
    deeply nested payloads cannot exhaust the call stack here.
    """
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if not isinstance(value, (dict, list)):
        return value
    stack = [value]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            items = node.items()
        else:
            items = enumerate(node)
        for key, item in items:
            if isinstance(item, float):
                if not math.isfinite(item):
                    node[key] = None
            elif isinstance(item, (dict, list)):
                stack.append(item)
    return value


SCHEMA = """
CREATE TABLE IF NOT EXISTS agents (
    agent_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL DEFAULT 'default',
    name TEXT NOT NULL,
    endpoint TEXT NOT NULL,
    capabilities TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'Pending',
    created_at TEXT NOT NULL,
    last_seen_at TEXT,
    product TEXT NOT NULL DEFAULT '',
    role TEXT NOT NULL DEFAULT '',
    -- #qsbm6z: owner switch for agent-to-agent dispatch. Default ON:
    -- same-tenant agents may dispatch to each other unless the owner
    -- turns this off in the app (PATCH /agents/{id}).
    can_dispatch INTEGER NOT NULL DEFAULT 1,
    sort_order INTEGER,
    -- #jwwcpv: owner disconnected this agent (keys revoked, offline).
    -- NULL = never disconnected / reconnected since.
    disconnected_at TEXT,
    -- Auto-reconnect ledger: count of watch-loop recoveries, when the
    -- last one landed, and why the connection dropped before it.
    reconnect_count INTEGER NOT NULL DEFAULT 0,
    last_reconnect_at TEXT,
    last_disconnect_reason TEXT,
    last_reconnect_event_id TEXT,
    -- Member self-report (2026-12-18 merged nav): runtime location
    -- ('cloud' resident / 'local') and the member's own model. Octopus
    -- supports no model itself; these are display attributes only,
    -- '' = not reported. Additive: old clients never send them.
    runtime_location TEXT NOT NULL DEFAULT '',
    model_name TEXT NOT NULL DEFAULT '',
    model_provider TEXT NOT NULL DEFAULT ''
);
-- Per-episode reconnect dedupe (F1): every counted recovery event id,
-- not just the last one -- a retry of an older episode arriving after
-- a newer episode counted must still not double-count.
CREATE TABLE IF NOT EXISTS agent_reconnect_events (
    agent_id TEXT NOT NULL,
    event_id TEXT NOT NULL,
    recorded_at TEXT,
    PRIMARY KEY (agent_id, event_id)
);
-- Agent wake channels (app/wake_notify.py): how the Hub wakes an agent
-- when new work lands. One row per (tenant, agent). webhook_secret is
-- the HMAC signing secret; it is stored to sign deliveries and is never
-- returned by the API. email is registered only until a mail transport
-- exists (last_status then records email_not_configured honestly).
CREATE TABLE IF NOT EXISTS agent_wake_channels (
    tenant_id TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    email TEXT,
    webhook_url TEXT,
    webhook_secret TEXT,
    updated_at TEXT NOT NULL,
    last_wake_at TEXT,
    last_status TEXT,
    last_error TEXT,
    PRIMARY KEY (tenant_id, agent_id)
);
CREATE TABLE IF NOT EXISTS connectors (
    connector_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL DEFAULT 'default',
    vendor TEXT NOT NULL,
    api_type TEXT NOT NULL,
    protocol_version TEXT NOT NULL,
    sdk_version TEXT NOT NULL,
    connector_version TEXT NOT NULL,
    auth_method TEXT NOT NULL,
    endpoint TEXT NOT NULL,
    test_evidence TEXT NOT NULL DEFAULT '',
    known_limits TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'Pending',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS approvals (
    approval_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    operation TEXT NOT NULL,
    target TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending',
    requested_by TEXT NOT NULL DEFAULT '',
    decided_by TEXT NOT NULL DEFAULT '',
    reason TEXT NOT NULL DEFAULT '',
    used INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    decided_at TEXT,
    reviewer_agent_id TEXT
);
CREATE TABLE IF NOT EXISTS approval_grants (
    grant_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    requested_by TEXT NOT NULL,
    operation TEXT NOT NULL,
    created_by TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    UNIQUE(tenant_id, requested_by, operation)
);
CREATE TABLE IF NOT EXISTS tasks (
    task_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    title TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'submitted',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    created_by_agent_id TEXT,
    trace_id TEXT,
    task_class TEXT NOT NULL DEFAULT 'REQUIRED',
    group_id TEXT,
    relayed_from_task_id TEXT,
    failure_reason TEXT,
    attempt_count INTEGER NOT NULL DEFAULT 0,
    report_message_id TEXT,
    archived_at TEXT,
    -- #qsbm6z: agent dispatch chain. acceptance_criteria is what the
    -- dispatcher wrote for the assignee; parent_task_id + dispatch_depth
    -- bound A->B->A loops (root agent dispatch = depth 1).
    acceptance_criteria TEXT NOT NULL DEFAULT '',
    parent_task_id TEXT,
    dispatch_depth INTEGER NOT NULL DEFAULT 0
);
-- #qsbm6z: one row per agent dispatch (hub task / batch item / relay /
-- fleet card / remote MCP send_task). Backs the per-agent rate limit;
-- the audit log remains the full who->whom record.
CREATE TABLE IF NOT EXISTS agent_dispatch_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    creator_agent_id TEXT NOT NULL,
    assignee_agent_id TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL,
    ref_id TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_dispatch_log_creator
    ON agent_dispatch_log (tenant_id, creator_agent_id, created_at);
CREATE TABLE IF NOT EXISTS messages (
    idempotency_key TEXT PRIMARY KEY,
    message_id TEXT NOT NULL,
    event_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    sender_agent_id TEXT NOT NULL,
    recipient_agent_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    payload TEXT NOT NULL,
    created_at TEXT NOT NULL,
    context_id TEXT,
    correlation_id TEXT,
    trace_id TEXT,
    protocol TEXT,
    protocol_version TEXT
);
-- Read/unread inbox (#lag7yd): per-message read marks for the owner
-- console, Hub-side so every device agrees. A row = read; deleting
-- the latest row = manually marked unread again.
CREATE TABLE IF NOT EXISTS message_reads (
    tenant_id TEXT NOT NULL,
    reader_agent_id TEXT NOT NULL DEFAULT 'console',
    message_id TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    read_at TEXT NOT NULL,
    PRIMARY KEY (tenant_id, reader_agent_id, message_id)
);
CREATE INDEX IF NOT EXISTS idx_message_reads_agent
    ON message_reads (tenant_id, reader_agent_id, agent_id);
CREATE TABLE IF NOT EXISTS message_receipts (
    message_id TEXT NOT NULL,
    recipient_agent_id TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    received_at TEXT NOT NULL,
    PRIMARY KEY (message_id, recipient_agent_id)
);
CREATE TABLE IF NOT EXISTS audit_log (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    prev_hash TEXT NOT NULL,
    entry_hash TEXT NOT NULL,
    created_at TEXT NOT NULL,
    actor TEXT NOT NULL,
    action TEXT NOT NULL,
    target TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '{}'
);
-- T10 budgets: owner-set limit per tenant (USD cents, integer).
CREATE TABLE IF NOT EXISTS budgets (
    tenant_id TEXT PRIMARY KEY,
    limit_cents INTEGER NOT NULL CHECK (limit_cents >= 0),
    updated_at TEXT NOT NULL
);
-- T10 metering: authoritative cost source (platform metering records).
CREATE TABLE IF NOT EXISTS metering_records (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    task_id TEXT,
    amount_cents INTEGER NOT NULL CHECK (amount_cents >= 0),
    source TEXT NOT NULL DEFAULT 'platform_metering',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_metering_tenant ON metering_records (tenant_id);
CREATE INDEX IF NOT EXISTS idx_metering_task ON metering_records (task_id);
-- T10 budget events: cost and pause records (GET /budgets/{tenant_id}/events).
CREATE TABLE IF NOT EXISTS budget_events (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    task_id TEXT,
    trace_id TEXT,
    event_type TEXT NOT NULL,
    amount_cents INTEGER NOT NULL DEFAULT 0,
    usage_after_cents INTEGER NOT NULL DEFAULT 0,
    limit_cents INTEGER,
    detail TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_budget_events_tenant ON budget_events (tenant_id, created_at);
CREATE INDEX IF NOT EXISTS idx_budget_events_task ON budget_events (task_id);
-- T14 artifacts: chunked upload with integrity verification.
CREATE TABLE IF NOT EXISTS artifacts (
    artifact_id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    content_type TEXT NOT NULL,
    total_size INTEGER NOT NULL,
    received_size INTEGER NOT NULL DEFAULT 0,
    chunk_count INTEGER NOT NULL DEFAULT 0,
    last_chunk_received INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'UPLOADING',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    trace_id TEXT
);
CREATE INDEX IF NOT EXISTS idx_artifacts_task_id ON artifacts(task_id);
CREATE INDEX IF NOT EXISTS idx_artifacts_tenant_id ON artifacts(tenant_id);
CREATE TABLE IF NOT EXISTS artifact_chunks (
    chunk_id TEXT PRIMARY KEY,
    artifact_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    chunk_index INTEGER NOT NULL,
    sha256 TEXT NOT NULL,
    size INTEGER NOT NULL,
    content_type TEXT NOT NULL,
    is_last INTEGER NOT NULL DEFAULT 0,
    data BLOB NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(artifact_id, chunk_index)
);
CREATE INDEX IF NOT EXISTS idx_artifact_chunks_artifact_id ON artifact_chunks(artifact_id);
-- Shared file library: tenant-scoped files (app + agents). Bytes live on
-- disk under the Hub data directory (app/shared_files.py), never in git;
-- this table is the metadata. storage_name is the on-disk name (the file
-- id itself, no user-controlled path component ever reaches the disk).
CREATE TABLE IF NOT EXISTS shared_files (
    file_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    name TEXT NOT NULL,
    content_type TEXT NOT NULL DEFAULT 'application/octet-stream',
    size INTEGER NOT NULL CHECK (size >= 0),
    sha256 TEXT NOT NULL,
    storage_name TEXT NOT NULL,
    uploaded_by_kind TEXT NOT NULL DEFAULT 'tenant',
    uploaded_by_agent_id TEXT,
    project_id TEXT,
    source_url TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_shared_files_tenant
    ON shared_files(tenant_id, created_at);
-- Shared memory library (app/memory_store.py, docs/shared-memory.md):
-- three layers in one table, isolation enforced in the service layer.
-- layer: shared (whole tenant reads) / private (owner agent only, the
-- default) / ephemeral (one task's context, archived or destroyed at
-- task end). Every write is signed (author_kind/author_agent_id) with
-- source + verified_at + optional valid_until (expiry is computed, the
-- row is never silently deleted). Every shared-layer write by an
-- agent (create / edit / layer move / rollback / import) lands as
-- status='pending' in the confirmation queue until the tenant
-- confirms it (status='active') or rejects it (status='rejected',
-- or the pre-submit state is restored for an edit). Each update
-- snapshots the prior version into memory_revisions for rollback,
-- and every submit / confirm / reject / delete / undo is journaled
-- in memory_write_ops so an effective write can be undone in chain
-- order and the trace survives the undo (and the delete).
CREATE TABLE IF NOT EXISTS memories (
    memory_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    layer TEXT NOT NULL DEFAULT 'private'
        CHECK (layer IN ('shared', 'private', 'ephemeral')),
    owner_agent_id TEXT,
    category TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL,
    content TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT '',
    author_kind TEXT NOT NULL DEFAULT 'tenant',
    author_agent_id TEXT,
    important INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'pending', 'archived', 'rejected')),
    task_id TEXT,
    verified_at TEXT NOT NULL,
    valid_until TEXT,
    confirmed_by TEXT,
    confirmed_at TEXT,
    version INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_memories_tenant_layer
    ON memories(tenant_id, layer, updated_at);
CREATE INDEX IF NOT EXISTS idx_memories_owner
    ON memories(tenant_id, owner_agent_id, layer);
CREATE TABLE IF NOT EXISTS memory_revisions (
    memory_id TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    layer TEXT NOT NULL,
    -- Status the version held when snapshotted. A pending-era version
    -- was never confirmed, so other agents must not read it through
    -- the history channel after a later version is confirmed.
    -- Default 'pending' fails closed for pre-column snapshots.
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('active', 'pending', 'archived', 'rejected')),
    category TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL,
    content TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT '',
    editor_kind TEXT NOT NULL DEFAULT 'tenant',
    editor_agent_id TEXT,
    valid_until TEXT,
    created_at TEXT NOT NULL,
    PRIMARY KEY (memory_id, version)
);
-- Write journal for the confirmation queue + undo chain. One row per
-- submit (create/update/rollback/delete) and per decision
-- (confirm/reject/undo). before_json/after_json are full row
-- snapshots (null on create/delete) so undo restores the exact
-- pre-write state, including resurrecting a deleted row with its
-- revisions (kept in before_json under "_revisions"). Snapshots are
-- never returned through the API; the ops view strips them. Rows
-- are append-only except decision/undone markers: undo and delete
-- never remove journal rows, so the trace outlives the entry.
-- group_id ties the submits of one pending streak together (an
-- agent editing its own pending entry twice is one queue item:
-- reject restores the state before the streak, confirm makes the
-- streak effective, undo of the confirmed streak restores the
-- pre-streak state).
CREATE TABLE IF NOT EXISTS memory_write_ops (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    op_id TEXT NOT NULL UNIQUE,
    tenant_id TEXT NOT NULL,
    memory_id TEXT NOT NULL,
    kind TEXT NOT NULL
        CHECK (kind IN ('create', 'update', 'rollback', 'delete',
                        'confirm', 'reject', 'undo')),
    actor_kind TEXT NOT NULL DEFAULT 'tenant',
    actor_agent_id TEXT,
    decision TEXT NOT NULL DEFAULT 'effective'
        CHECK (decision IN ('pending', 'effective', 'rejected',
                            'undone', 'recorded')),
    group_id TEXT,
    undoes_op_id TEXT,
    undone_by_op_id TEXT,
    before_json TEXT,
    after_json TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_memory_write_ops_entry
    ON memory_write_ops(tenant_id, memory_id, seq);
-- T11 A2A push: per-task TaskPushNotificationConfig (Bearer/Basic).
CREATE TABLE IF NOT EXISTS push_configs (
    task_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    url TEXT NOT NULL,
    auth_scheme TEXT NOT NULL,
    credential_hash TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_push_configs_tenant_id ON push_configs (tenant_id);
-- T12 JWS webhook: trust store for webhook signing keys + idempotency.
CREATE TABLE IF NOT EXISTS webhook_keys (
    kid TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    alg TEXT NOT NULL,
    public_key_jwk TEXT NOT NULL,
    status TEXT NOT NULL,
    valid_from TEXT NOT NULL,
    valid_until TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_webhook_keys_tenant_id ON webhook_keys (tenant_id);
CREATE TABLE IF NOT EXISTS delivered_events (
    event_id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    delivered_at TEXT NOT NULL
);
-- T13 Agent Card: trust store for card signing keys + submitted cards.
CREATE TABLE IF NOT EXISTS agent_card_keys (
    kid TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    alg TEXT NOT NULL,
    public_key_jwk TEXT NOT NULL,
    status TEXT NOT NULL,
    valid_from TEXT NOT NULL,
    valid_until TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_agent_card_keys_tenant_agent ON agent_card_keys (tenant_id, agent_id);
CREATE TABLE IF NOT EXISTS agent_cards (
    agent_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    card_json TEXT NOT NULL,
    signature TEXT,
    verification_state TEXT NOT NULL,
    reason TEXT,
    verified_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
-- Query-path indexes. Every column below exists in the oldest schema, so
-- creating them on an existing database is safe; IF NOT EXISTS keeps
-- init_db idempotent.
-- GET /audit (actor = ? ORDER BY seq DESC LIMIT ?)
CREATE INDEX IF NOT EXISTS idx_audit_actor_seq ON audit_log (actor, seq);
-- correlate_task (actor = ? AND target = ? ORDER BY seq)
CREATE INDEX IF NOT EXISTS idx_audit_actor_target_seq ON audit_log (actor, target, seq);
-- list_messages (task_id = ? ORDER BY created_at), receipts by message_id
CREATE INDEX IF NOT EXISTS idx_messages_task_created ON messages (task_id, created_at);
CREATE INDEX IF NOT EXISTS idx_messages_sender_task ON messages (sender_agent_id, task_id);
CREATE INDEX IF NOT EXISTS idx_messages_recipient_task ON messages (recipient_agent_id, task_id);
CREATE INDEX IF NOT EXISTS idx_messages_message_id ON messages (message_id);
-- GET /tasks (tenant_id = ? ORDER BY created_at)
CREATE INDEX IF NOT EXISTS idx_tasks_tenant_created ON tasks (tenant_id, created_at);
CREATE TABLE IF NOT EXISTS hub_events (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    idempotency_key TEXT NOT NULL UNIQUE,
    tenant_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    envelope_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    tenant_seq INTEGER NOT NULL,
    UNIQUE (tenant_id, tenant_seq)
);
CREATE INDEX IF NOT EXISTS idx_hub_events_tenant_seq ON hub_events (tenant_id, tenant_seq);
-- Per-tenant event counters (Codex P2, PR #49, round 3). hub_events rows
-- are purged after 7 days, but this table is NEVER purged: if the
-- counter were derived from MAX(tenant_seq) over the surviving rows,
-- a tenant whose rows were all purged would restart at 1 and a client
-- reconnecting with an older cursor would silently miss the new events.
CREATE TABLE IF NOT EXISTS tenant_cursors (
    tenant_id TEXT PRIMARY KEY,
    last_tenant_seq INTEGER NOT NULL DEFAULT 0
);
-- #k0v13z (whitepaper v1.1 §7.3, design §2.4): task-level dispatch
-- idempotency. One row per (tenant, client key); written in the SAME
-- transaction as the task it maps to. Purged after 7 days (same window as
-- message dedup, §6.2); the purge never touches the tasks table.
CREATE TABLE IF NOT EXISTS task_dispatch_keys (
    client_idempotency_key TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (tenant_id, client_idempotency_key)
);
CREATE TABLE IF NOT EXISTS subscriptions (
    subscription_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    vendor TEXT NOT NULL,
    plan_label TEXT NOT NULL,
    account_ref_hash TEXT NOT NULL,
    reference TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending_verification',
    verified_by TEXT NOT NULL DEFAULT '',
    verified_at TEXT,
    expires_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT ''
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_sub_active_binding
    ON subscriptions (account_ref_hash) WHERE status = 'valid';
CREATE UNIQUE INDEX IF NOT EXISTS idx_sub_active_agent
    ON subscriptions (tenant_id, agent_id) WHERE status = 'valid';
CREATE INDEX IF NOT EXISTS idx_sub_agent_created
    ON subscriptions (tenant_id, agent_id, created_at);
-- Google sign-in (docs/google-login.md): the app owner's login identity
-- bound to a member's effective subscription row. Metadata only: vendor +
-- SHA-256 of the vendor's stable account id (Google `sub`); never a token,
-- never an email. Rows only change status ('bound' -> 'released').
CREATE TABLE IF NOT EXISTS identity_bindings (
    binding_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    subscription_id TEXT NOT NULL,
    vendor TEXT NOT NULL,
    account_ref_hash TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'bound',
    created_at TEXT NOT NULL,
    released_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_idb_bound_subscription
    ON identity_bindings (subscription_id) WHERE status = 'bound';
CREATE INDEX IF NOT EXISTS idx_idb_member
    ON identity_bindings (tenant_id, agent_id, status);
CREATE INDEX IF NOT EXISTS idx_idb_identity
    ON identity_bindings (vendor, account_ref_hash, status);
-- Workflow v0.1 (workflow-spec-v0.1): one row per run; group_id of every
-- task the run dispatches is run_id. (tenant_id, client_idempotency_key) is
-- unique so a retried create never yields a second run.
CREATE TABLE IF NOT EXISTS workflow_runs (
    run_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    workflow_id TEXT NOT NULL,
    workflow_version INTEGER NOT NULL,
    goal TEXT NOT NULL,
    bindings TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL,
    status_reason TEXT,
    current_step_index INTEGER NOT NULL DEFAULT 0,
    created_by TEXT NOT NULL DEFAULT '',
    client_idempotency_key TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_workflow_runs_key
    ON workflow_runs (tenant_id, client_idempotency_key);
CREATE INDEX IF NOT EXISTS idx_workflow_runs_tenant_created
    ON workflow_runs (tenant_id, created_at);
CREATE TABLE IF NOT EXISTS workflow_templates (
    template_id TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    name TEXT NOT NULL,
    definition TEXT NOT NULL,
    created_by TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (tenant_id, template_id)
);
CREATE TABLE IF NOT EXISTS workflow_steps (
    run_id TEXT NOT NULL,
    step_order INTEGER NOT NULL,
    name TEXT NOT NULL,
    role TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    attempt INTEGER NOT NULL DEFAULT 0,
    current_task_id TEXT,
    task_ids TEXT NOT NULL DEFAULT '[]',
    approval_id TEXT,
    acceptance TEXT NOT NULL DEFAULT '{}',
    artifacts TEXT NOT NULL DEFAULT '[]',
    failure_reason TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (run_id, step_order)
);
-- Group chat v0.1 (docs/group-chat-spec-v0.1.md §2). Four tables, only
-- status changes, never physical deletes. The chat timeline and Files
-- rely ONLY on group_chat_tasks, never on tasks.group_id (anyone can put
-- an arbitrary group_id on tasks through /tasks/batch).
CREATE TABLE IF NOT EXISTS group_chats (
    chat_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    name TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active',
    pinned_at TEXT,
    created_by TEXT NOT NULL DEFAULT '',
    client_idempotency_key TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    deleted_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_group_chats_key
    ON group_chats (tenant_id, client_idempotency_key);
CREATE INDEX IF NOT EXISTS idx_group_chats_tenant_status
    ON group_chats (tenant_id, status);
CREATE TABLE IF NOT EXISTS group_chat_members (
    chat_id TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'member',
    added_at TEXT NOT NULL,
    removed_at TEXT,
    PRIMARY KEY (chat_id, agent_id)
);
CREATE TABLE IF NOT EXISTS group_messages (
    group_message_id TEXT PRIMARY KEY,
    chat_id TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    sender_agent_id TEXT,
    text TEXT NOT NULL,
    mentions TEXT,
    client_idempotency_key TEXT NOT NULL,
    deliveries TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_group_messages_key
    ON group_messages (chat_id, client_idempotency_key);
CREATE INDEX IF NOT EXISTS idx_group_messages_chat_created
    ON group_messages (chat_id, created_at);
CREATE TABLE IF NOT EXISTS group_chat_tasks (
    chat_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    group_message_id TEXT,
    created_at TEXT NOT NULL,
    PRIMARY KEY (chat_id, task_id)
);
CREATE INDEX IF NOT EXISTS idx_group_chat_tasks_agent
    ON group_chat_tasks (chat_id, agent_id);
-- P0 fleet coordination (octopus.fleet, wired after PR #68). One board per
-- tenant: tasks, attempts, handoff snapshots, the heartbeat status table,
-- questions and action cards, serialised by octopus.fleet.store's JSON
-- codec. `version` is the compare-and-set token: every write is a
-- conditional UPDATE ... WHERE version = <the version that was read>, the
-- same pattern as _conditional_update, so two concurrent writers can never
-- both win (the loser re-reads and re-applies, see app/fleet.py). Each P0
-- Task inside the board keeps its own Task.version, which callers can pass
-- as expected_version when claiming.
CREATE TABLE IF NOT EXISTS fleet_boards (
    tenant_id TEXT PRIMARY KEY,
    version INTEGER NOT NULL,
    state_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
-- Action card -> approval link. An action card IS an approval in the
-- existing approvals table (operation fleet.action_card); this row only
-- says which card an approval belongs to, so a hand-made approval with
-- the same operation can never confirm a card.
-- Optional link from a P0 fleet task to the Hub task it tracks: when the
-- P0 task moves (claim, review accepted, void), the Hub task is moved
-- forward along orchestration.VALID_TRANSITIONS to the mapped state.
CREATE TABLE IF NOT EXISTS fleet_task_links (
    tenant_id TEXT NOT NULL,
    fleet_task_id TEXT NOT NULL,
    hub_task_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (tenant_id, fleet_task_id)
);
-- Heartbeat history (Buildathon #b9f7g0 attempt 2): append-only record
-- of every fleet status_table write. The Board keeps only the current
-- row per role (overwritten); this table keeps the sequence so the
-- dispatch timeline can draw heartbeat history. Rows land in the same
-- transaction as the board write (app/fleet.mutate diffs status_table),
-- so history and current row can never disagree. Beats recorded before
-- this table existed are absent and stay absent: the timeline reports
-- that as a gap instead of backfilling invented beats. Retention:
-- latest 1000 rows per (tenant, role), pruned on insert
-- (HEARTBEAT_HISTORY_KEEP_PER_ROLE in storage).
CREATE TABLE IF NOT EXISTS fleet_heartbeat_history (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    role TEXT NOT NULL,
    status TEXT NOT NULL,
    attempt_id TEXT,
    task_id TEXT,
    lease_expires TEXT,
    progress TEXT NOT NULL DEFAULT '',
    at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_fleet_hb_history_task
    ON fleet_heartbeat_history (tenant_id, task_id, seq);
CREATE INDEX IF NOT EXISTS idx_fleet_hb_history_role
    ON fleet_heartbeat_history (tenant_id, role, seq);
-- Taskflow step 2 (#zp39yv N5+N6, app/named_acks.py): named-mention
-- ack ledger, unique key carries channel so Hub and Crosswalk-mirror
-- post ids never collide; presence is per (tenant, role), separate
-- from the lease heartbeat. Both empty on deploy, no backfill.
CREATE TABLE IF NOT EXISTS named_acks (
    tenant_id TEXT NOT NULL,
    channel TEXT NOT NULL,
    message_ref TEXT NOT NULL,
    named_for TEXT NOT NULL,
    sender TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL DEFAULT 'open',
    ack_kind TEXT,
    late INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    acked_at TEXT,
    wake_sent_at TEXT,
    reminded_at TEXT,
    escalated_at TEXT,
    PRIMARY KEY (tenant_id, channel, message_ref, named_for)
);
CREATE INDEX IF NOT EXISTS idx_named_acks_open
    ON named_acks (tenant_id, state, created_at);
CREATE TABLE IF NOT EXISTS fleet_presence (
    tenant_id TEXT NOT NULL,
    role TEXT NOT NULL,
    state TEXT NOT NULL,
    at TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (tenant_id, role)
);
-- Tunnel connect codes (docs/tunnel-connect.md): owner-issued one-time
-- codes an external agent redeems for its own agent key. Only hashes of
-- the code and of the issued key are stored, never plaintext.
CREATE TABLE IF NOT EXISTS connect_codes (
    code_hash TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    name TEXT NOT NULL,
    vendor TEXT NOT NULL DEFAULT '',
    capabilities TEXT NOT NULL DEFAULT '[]',
    scopes TEXT,
    expires_at TEXT NOT NULL,
    used_at TEXT,
    revoked_at TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS issued_agent_keys (
    key_hash TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    scopes TEXT,
    created_at TEXT NOT NULL,
    revoked_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_issued_keys_agent
    ON issued_agent_keys (tenant_id, agent_id, revoked_at);
-- #fnhoki: Nexus proof registrations submitted by a connected agent
-- (restricted fields only; never a key or response body). One row per
-- (tenant, proof file sha256): re-registering the same proof is
-- idempotent. The local proof-file path stays as the demo fallback.
CREATE TABLE IF NOT EXISTS nexus_proof_records (
    tenant_id TEXT NOT NULL,
    proof_hash TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    endpoint_host TEXT NOT NULL DEFAULT '',
    status_code INTEGER,
    latency_ms INTEGER,
    response_sha256 TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT '',
    proof_size_bytes INTEGER,
    source_agent_id TEXT NOT NULL,
    registered_at TEXT NOT NULL,
    PRIMARY KEY (tenant_id, proof_hash)
);
CREATE TABLE IF NOT EXISTS fleet_action_approvals (
    approval_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    card_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (tenant_id, card_id)
);
-- Secret vault (docs/secret-vault.md): AES-256-GCM ciphertext only --
-- nonce + ciphertext + master-key fingerprint, never plaintext.
-- secret_grants is the per-agent read allowlist, tenant-scoped.
CREATE TABLE IF NOT EXISTS secrets (
    tenant_id TEXT NOT NULL,
    name TEXT NOT NULL,
    nonce TEXT NOT NULL,
    ciphertext TEXT NOT NULL,
    key_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    -- Expiry (owner-entered validity): expires_at NULL = never
    -- expires. reminded_* are the three pre-expiry reminder flags
    -- (7d / 3d / 1d before), each claimed at most once per expiry.
    validity_days INTEGER,
    expires_at TEXT,
    reminded_7d INTEGER NOT NULL DEFAULT 0,
    reminded_3d INTEGER NOT NULL DEFAULT 0,
    reminded_1d INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (tenant_id, name)
);
CREATE TABLE IF NOT EXISTS secret_grants (
    tenant_id TEXT NOT NULL,
    name TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    granted_at TEXT NOT NULL,
    PRIMARY KEY (tenant_id, name, agent_id)
);
CREATE INDEX IF NOT EXISTS idx_secret_grants_agent
    ON secret_grants (tenant_id, agent_id);
CREATE TABLE IF NOT EXISTS secret_vault_meta (
    tenant_id TEXT NOT NULL,
    key TEXT NOT NULL,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (tenant_id, key)
);
-- Static capability table (#164, same schema as PR #171): the SOLE
-- capability source (muse ruling). agents.capabilities is only a
-- mirror kept in sync for legacy readers; every write path
-- (registration, PATCH, adapter PUT) writes through here.
-- level: primary (擅长) / secondary (能做) / excluded (不接).
CREATE TABLE IF NOT EXISTS capability_table (
    tenant_id TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    capability TEXT NOT NULL,
    level TEXT NOT NULL DEFAULT 'secondary',
    note TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL,
    PRIMARY KEY (tenant_id, agent_id, capability)
);
CREATE INDEX IF NOT EXISTS idx_capability_table_lookup
    ON capability_table (tenant_id, capability, level);
-- Cost ledger, three tiers (app/cost_ledger.py, docs/cost-ledger.md):
-- hub_measured = Hub-measured real numbers (verified; legacy
-- hub_metered rows read as the same tier), self_reported =
-- agent-reported spend (always unverified), subscription = fixed
-- monthly seat cost. Tier rules are enforced in the service layer.
CREATE TABLE IF NOT EXISTS cost_ledger (
    entry_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    agent_id TEXT,
    task_id TEXT,
    tier TEXT NOT NULL
        CHECK (tier IN ('hub_measured', 'hub_metered', 'self_reported', 'subscription')),
    amount_cents INTEGER NOT NULL CHECK (amount_cents >= 0),
    usage_amount INTEGER,
    usage_unit TEXT NOT NULL DEFAULT '',
    tokens_in INTEGER,
    tokens_out INTEGER,
    model TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    period TEXT NOT NULL DEFAULT '',
    reported_by_kind TEXT NOT NULL DEFAULT 'tenant',
    reported_by_agent_id TEXT,
    created_at TEXT NOT NULL,
    idempotency_key TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_cost_ledger_idem
    ON cost_ledger (tenant_id, idempotency_key)
    WHERE idempotency_key IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_cost_ledger_tenant
    ON cost_ledger (tenant_id, created_at);
CREATE INDEX IF NOT EXISTS idx_cost_ledger_agent
    ON cost_ledger (tenant_id, agent_id, tier);
-- Per-agent quota profile: dispatch-time "who still has quota".
CREATE TABLE IF NOT EXISTS agent_cost_profiles (
    tenant_id TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    quota_cents INTEGER,
    quota_period TEXT NOT NULL DEFAULT 'month',
    subscription_cents INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (tenant_id, agent_id)
);

-- Realtime step 1 (0.1.65): one task ledger chain + delivery ACK/retry.
CREATE TABLE IF NOT EXISTS task_ledger (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    actor TEXT NOT NULL DEFAULT '',
    recipient TEXT NOT NULL DEFAULT '',
    detail_json TEXT NOT NULL DEFAULT '{}',
    idempotency_key TEXT UNIQUE,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_task_ledger_task ON task_ledger (tenant_id, task_id, seq);
CREATE TABLE IF NOT EXISTS deliveries (
    delivery_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    recipient_agent_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    ref_id TEXT NOT NULL,
    -- Realtime step 2 (0.1.66): wake level urgent/normal/notice. Notice
    -- rows carry status 'notice': ledger-only, never pushed/retried/watched.
    level TEXT NOT NULL DEFAULT 'normal',
    status TEXT NOT NULL DEFAULT 'pending',
    attempts INTEGER NOT NULL DEFAULT 1,
    max_attempts INTEGER NOT NULL DEFAULT 5,
    next_retry_at TEXT,
    last_attempt_at TEXT NOT NULL,
    acked_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    -- Item 6 (msg reliability): reply closure state machine, separate
    -- from status. awaiting -> acked -> replied | escalated (late
    -- reply still flips escalated -> replied). sender_agent_id is who
    -- may correct a misjudged reply_state and who gets the escalation
    -- notice. repush/second_channel/escalated _at are once-only CAS
    -- claim stamps for the urgent 20s/40s/60s ladder.
    sender_agent_id TEXT NOT NULL DEFAULT '',
    reply_state TEXT NOT NULL DEFAULT 'awaiting',
    reply_deadline TEXT,
    replied_at TEXT,
    reply_ref_id TEXT NOT NULL DEFAULT '',
    repush_at TEXT,
    second_channel_at TEXT,
    escalated_at TEXT,
    UNIQUE (tenant_id, kind, ref_id, recipient_agent_id)
);
CREATE INDEX IF NOT EXISTS idx_deliveries_due ON deliveries (status, next_retry_at);
-- idx_deliveries_reply_due is created in init_db's migration
-- section only: on a pre-item-6 DB the reply_state column does
-- not exist yet when this SCHEMA script runs (wuse B1).
CREATE INDEX IF NOT EXISTS idx_deliveries_recipient ON deliveries (tenant_id, recipient_agent_id, status);
-- Realtime step 4 (0.1.68): API adapter + identity feeding
-- (app/api_adapter.py). The agent identity (memory summary / static
-- capability table / permissions / task context / response tier)
-- lives in the Hub; secret_name / env_var are references only -- a
-- key value never enters this table.
CREATE TABLE IF NOT EXISTS agent_adapters (
    tenant_id TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    response_tier TEXT NOT NULL DEFAULT 'realtime'
        CHECK (response_tier IN ('realtime', 'near_realtime', 'daily')),
    provider TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT '',
    base_url TEXT NOT NULL DEFAULT '',
    key_source TEXT NOT NULL DEFAULT 'vault'
        CHECK (key_source IN ('vault', 'env')),
    secret_name TEXT NOT NULL DEFAULT '',
    env_var TEXT NOT NULL DEFAULT '',
    capabilities TEXT NOT NULL DEFAULT '[]',
    permissions TEXT NOT NULL DEFAULT '[]',
    instructions TEXT NOT NULL DEFAULT '',
    memory_summary TEXT NOT NULL DEFAULT '',
    task_context TEXT NOT NULL DEFAULT '',
    daily_batch_time TEXT NOT NULL DEFAULT '09:00',
    price_in_cents_per_1k INTEGER,
    price_out_cents_per_1k INTEGER,
    budget_cap_cents INTEGER,
    enabled INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (tenant_id, agent_id)
);
-- One adapter invocation. near_realtime runs complete synchronously
-- through the provider (cost_entry_id points at the hub_measured cost
-- row); daily runs sit in status=batched until the digest claim marks
-- them delivered, then the result comes back per run.
CREATE TABLE IF NOT EXISTS adapter_runs (
    run_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    task_id TEXT,
    response_tier TEXT NOT NULL,
    prompt TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued',
    result TEXT,
    error TEXT,
    usage TEXT NOT NULL DEFAULT '{}',
    cost_entry_id TEXT,
    cost_cents INTEGER,
    identity_memory_ids TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    delivered_at TEXT,
    completed_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_adapter_runs_agent
    ON adapter_runs (tenant_id, agent_id, status, created_at);

-- Multi-device physical runners for a logical agent_id (Mac / Windows / Linux).
CREATE TABLE IF NOT EXISTS agent_runners (
    runner_id TEXT NOT NULL,
    tenant_id TEXT NOT NULL DEFAULT 'default',
    agent_id TEXT NOT NULL,
    device_name TEXT NOT NULL DEFAULT '',
    os_name TEXT NOT NULL DEFAULT '',
    workspace_path TEXT NOT NULL DEFAULT '',
    repo TEXT NOT NULL DEFAULT '',
    branch TEXT NOT NULL DEFAULT '',
    commit_sha TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'online',
    is_active INTEGER NOT NULL DEFAULT 1,
    last_seen_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    account_id TEXT NOT NULL DEFAULT '',
    first_seen_at TEXT,
    confirmed_at TEXT,
    device_status TEXT NOT NULL DEFAULT 'active',
    device_token_hash TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (tenant_id, runner_id)
);
CREATE INDEX IF NOT EXISTS idx_agent_runners_tenant_agent
    ON agent_runners(tenant_id, agent_id, is_active, last_seen_at);

-- Anti-crack 4a audit trail: every device decision, unbind, suspend,
-- unfreeze (app/device_limit.py).
CREATE TABLE IF NOT EXISTS device_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    runner_id TEXT NOT NULL,
    event TEXT NOT NULL,
    reason_code TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_device_events_tenant_agent
    ON device_events(tenant_id, agent_id, id);

-- Structured task handoff snapshots so switching devices preserves code & task context.
CREATE TABLE IF NOT EXISTS task_handoffs (
    handoff_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL DEFAULT 'default',
    task_id TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    runner_id TEXT,
    device_name TEXT NOT NULL DEFAULT '',
    repo TEXT NOT NULL DEFAULT '',
    branch TEXT NOT NULL DEFAULT '',
    commit_sha TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL DEFAULT '',
    next_steps TEXT NOT NULL DEFAULT '',
    artifacts_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_task_handoffs_task
    ON task_handoffs(tenant_id, task_id, created_at);
CREATE INDEX IF NOT EXISTS idx_task_handoffs_agent
    ON task_handoffs(tenant_id, agent_id, created_at);

-- P3 GitHub native linkage (app/github_link.py, docs/github-link.md):
-- webhook deliveries (idempotency on the GitHub delivery id), PR ->
-- fleet-task links, and repo/branch edit locks with conflict warnings.
-- The webhook secret is env-only and never enters these tables.
CREATE TABLE IF NOT EXISTS github_events (
    delivery_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    action TEXT NOT NULL DEFAULT '',
    repo TEXT NOT NULL DEFAULT '',
    pr_number INTEGER,
    summary_json TEXT NOT NULL DEFAULT '{}',
    result_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS github_pr_links (
    tenant_id TEXT NOT NULL,
    repo TEXT NOT NULL,
    pr_number INTEGER NOT NULL,
    fleet_task_id TEXT,
    agent_id TEXT,
    branch TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL DEFAULT 'open',
    updated_at TEXT NOT NULL,
    PRIMARY KEY (tenant_id, repo, pr_number)
);
CREATE TABLE IF NOT EXISTS repo_locks (
    lock_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    repo TEXT NOT NULL,
    branch TEXT NOT NULL DEFAULT '',
    paths_json TEXT NOT NULL DEFAULT '[]',
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    released_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_repo_locks_tenant_repo
    ON repo_locks (tenant_id, repo, released_at);

-- Classroom Blackboard: shared facts, rules, and task notices visible to all agents.
-- Custom Projects & per-project Agent member rosters.
CREATE TABLE IF NOT EXISTS projects (
    project_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL DEFAULT 'default',
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    archived INTEGER NOT NULL DEFAULT 0,
    sort_order INTEGER,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_projects_tenant
    ON projects(tenant_id, archived, updated_at);

CREATE TABLE IF NOT EXISTS project_members (
    project_id TEXT NOT NULL,
    tenant_id TEXT NOT NULL DEFAULT 'default',
    agent_id TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT '',
    added_at TEXT NOT NULL,
    PRIMARY KEY (project_id, agent_id)
);
CREATE INDEX IF NOT EXISTS idx_project_members_tenant_agent
    ON project_members(tenant_id, agent_id);

CREATE TABLE IF NOT EXISTS blackboard_posts (
    post_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL DEFAULT 'default',
    author TEXT NOT NULL DEFAULT 'owner',
    kind TEXT NOT NULL DEFAULT 'fact',
    title TEXT NOT NULL DEFAULT '',
    content TEXT NOT NULL,
    mentions_json TEXT NOT NULL DEFAULT '[]',
    pinned INTEGER NOT NULL DEFAULT 0,
    task_id TEXT,
    project_id TEXT,
    client_idempotency_key TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_blackboard_tenant_pinned
    ON blackboard_posts(tenant_id, pinned, created_at);
CREATE UNIQUE INDEX IF NOT EXISTS idx_blackboard_tenant_idem
    ON blackboard_posts(tenant_id, client_idempotency_key)
    WHERE client_idempotency_key IS NOT NULL;

-- ChatGPT/Codex official MCP OAuth (app/oauth_mcp.py). Dynamic clients are
-- public clients: no client secret is issued or stored. Authorization codes
-- and access/refresh tokens are stored only as SHA-256 hashes. A token is
-- bound to one tenant + one registered agent + one MCP resource + scopes;
-- tenant/agent API keys never enter these tables.
CREATE TABLE IF NOT EXISTS oauth_clients (
    client_id TEXT PRIMARY KEY,
    client_name TEXT NOT NULL DEFAULT '',
    redirect_uris_json TEXT NOT NULL,
    grant_types_json TEXT NOT NULL,
    response_types_json TEXT NOT NULL,
    token_endpoint_auth_method TEXT NOT NULL DEFAULT 'none',
    scope TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    revoked_at TEXT
);
CREATE TABLE IF NOT EXISTS oauth_authorization_codes (
    code_hash TEXT PRIMARY KEY,
    client_id TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    redirect_uri TEXT NOT NULL,
    resource TEXT NOT NULL,
    scope TEXT NOT NULL,
    code_challenge TEXT NOT NULL,
    code_challenge_method TEXT NOT NULL CHECK (code_challenge_method = 'S256'),
    expires_at TEXT NOT NULL,
    used_at TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_oauth_codes_expiry
    ON oauth_authorization_codes(expires_at, used_at);
CREATE TABLE IF NOT EXISTS oauth_tokens (
    token_hash TEXT PRIMARY KEY,
    token_type TEXT NOT NULL CHECK (token_type IN ('access', 'refresh')),
    client_id TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    resource TEXT NOT NULL,
    scope TEXT NOT NULL,
    family_id TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    revoked_at TEXT,
    created_at TEXT NOT NULL,
    last_used_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_oauth_tokens_identity
    ON oauth_tokens(tenant_id, agent_id, token_type, revoked_at, expires_at);
CREATE INDEX IF NOT EXISTS idx_oauth_tokens_family
    ON oauth_tokens(family_id, revoked_at);

-- Hub-triggered Codex product runner (app/codex_runner.py). One persistent
-- Codex thread per Octopus task/agent; runs/events are the write-back ledger
-- for streamed app-server notifications and approval state. No Codex or
-- OpenAI credential is stored here.
CREATE TABLE IF NOT EXISTS codex_threads (
    tenant_id TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    thread_id TEXT NOT NULL,
    workspace_path TEXT NOT NULL DEFAULT '',
    sandbox TEXT NOT NULL DEFAULT 'read_only',
    approval_mode TEXT NOT NULL DEFAULT 'deny_all',
    status TEXT NOT NULL DEFAULT 'idle',
    last_error TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (tenant_id, agent_id, task_id),
    UNIQUE (tenant_id, thread_id)
);
CREATE TABLE IF NOT EXISTS codex_runs (
    run_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    thread_id TEXT,
    reason TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued',
    approval_state TEXT NOT NULL DEFAULT 'none',
    final_response TEXT NOT NULL DEFAULT '',
    error TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    completed_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_codex_runs_task
    ON codex_runs(tenant_id, agent_id, task_id, created_at);
CREATE TABLE IF NOT EXISTS codex_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    payload_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_codex_events_run
    ON codex_events(run_id, event_id);

-- Hub-triggered Grok (xAI API) / Cursor (Cloud Agents API) official runners
-- (app/vendor_runners.py). One persistent external thread/agent per Octopus
-- task/agent/vendor; runs/events are the write-back ledger. No vendor API
-- key, MCP bearer, or OAuth token is stored here.
CREATE TABLE IF NOT EXISTS vendor_threads (
    vendor TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    external_id TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'idle',
    last_error TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (vendor, tenant_id, agent_id, task_id),
    UNIQUE (vendor, tenant_id, external_id)
);
CREATE TABLE IF NOT EXISTS vendor_runs (
    run_id TEXT PRIMARY KEY,
    vendor TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    external_id TEXT,
    reason TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued',
    final_response TEXT NOT NULL DEFAULT '',
    error TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    completed_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_vendor_runs_task
    ON vendor_runs(vendor, tenant_id, agent_id, task_id, created_at);
CREATE TABLE IF NOT EXISTS vendor_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    vendor TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    payload_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_vendor_events_run
    ON vendor_events(run_id, event_id);

"""


# Envelope fields persisted for T09 (audit record correlation). Fixed list,
# so the column names interpolated into ALTER TABLE are never user input.
MESSAGE_TRACE_COLUMNS = (
    "context_id", "correlation_id", "trace_id", "protocol", "protocol_version",
)


def connect():
    """Borrow a pooled connection (#tm1ktj).

    Use as ``with connect() as conn:`` (exit commits/rolls back and
    returns the connection to the pool) or call ``conn.close()`` to
    return it. Using it after return raises PoolConnectionReturned.
    Raises PoolExhausted when the bounded pool stays contended past
    the borrow wait budget; that happens before any write through
    this connection, so callers may retry.
    """
    return _pool.connect(config.DATABASE_PATH)


def init_db() -> None:
    with connect() as conn:
        conn.executescript(SCHEMA)
        connect_code_cols = {
            r[1] for r in conn.execute(
                "PRAGMA table_info(connect_codes)").fetchall()
        }
        if "revoked_at" not in connect_code_cols:
            conn.execute("ALTER TABLE connect_codes ADD COLUMN revoked_at TEXT")
        # Secret expiry columns for databases created before validity
        # tracking existed; existing rows keep NULL expiry (never
        # expires) until the owner sets a validity on the next write.
        secret_cols = {
            r[1]
            for r in conn.execute("PRAGMA table_info(secrets)").fetchall()
        }
        for _col, _ddl in (
            ("validity_days",
             "ALTER TABLE secrets ADD COLUMN validity_days INTEGER"),
            ("expires_at",
             "ALTER TABLE secrets ADD COLUMN expires_at TEXT"),
            ("reminded_7d",
             "ALTER TABLE secrets ADD COLUMN reminded_7d "
             "INTEGER NOT NULL DEFAULT 0"),
            ("reminded_3d",
             "ALTER TABLE secrets ADD COLUMN reminded_3d "
             "INTEGER NOT NULL DEFAULT 0"),
            ("reminded_1d",
             "ALTER TABLE secrets ADD COLUMN reminded_1d "
             "INTEGER NOT NULL DEFAULT 0"),
        ):
            if _col not in secret_cols:
                conn.execute(_ddl)
        # agent_runners shipped briefly with a global runner_id PRIMARY KEY;
        # runner ids are only unique per tenant, so rebuild with the
        # composite (tenant_id, runner_id) key when the old shape is found.
        runner_sql_row = conn.execute(
            "SELECT sql FROM sqlite_master "
            "WHERE type = 'table' AND name = 'agent_runners'"
        ).fetchone()
        if runner_sql_row and "runner_id TEXT PRIMARY KEY" in (runner_sql_row[0] or ""):
            conn.executescript(
                """
                ALTER TABLE agent_runners RENAME TO agent_runners_old_pk;
                CREATE TABLE agent_runners (
                    runner_id TEXT NOT NULL,
                    tenant_id TEXT NOT NULL DEFAULT 'default',
                    agent_id TEXT NOT NULL,
                    device_name TEXT NOT NULL DEFAULT '',
                    os_name TEXT NOT NULL DEFAULT '',
                    workspace_path TEXT NOT NULL DEFAULT '',
                    repo TEXT NOT NULL DEFAULT '',
                    branch TEXT NOT NULL DEFAULT '',
                    commit_sha TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'online',
                    is_active INTEGER NOT NULL DEFAULT 1,
                    last_seen_at TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (tenant_id, runner_id)
                );
                INSERT OR IGNORE INTO agent_runners
                    SELECT * FROM agent_runners_old_pk;
                DROP TABLE agent_runners_old_pk;
                CREATE INDEX IF NOT EXISTS idx_agent_runners_tenant_agent
                    ON agent_runners(tenant_id, agent_id, is_active, last_seen_at);
                """
            )
        # Anti-crack 4a columns on pre-existing agent_runners.
        _runner_cols = {
            r[1] for r in conn.execute(
                "PRAGMA table_info(agent_runners)").fetchall()
        }
        for _col, _ddl in (
            ("account_id",
             "ALTER TABLE agent_runners ADD COLUMN account_id "
             "TEXT NOT NULL DEFAULT ''"),
            ("first_seen_at",
             "ALTER TABLE agent_runners ADD COLUMN first_seen_at TEXT"),
            ("confirmed_at",
             "ALTER TABLE agent_runners ADD COLUMN confirmed_at TEXT"),
            ("device_status",
             "ALTER TABLE agent_runners ADD COLUMN device_status "
             "TEXT NOT NULL DEFAULT 'active'"),
            ("device_token_hash",
             "ALTER TABLE agent_runners ADD COLUMN device_token_hash "
             "TEXT NOT NULL DEFAULT ''"),
        ):
            if _col not in _runner_cols:
                conn.execute(_ddl)
        # Legacy exemption (muse定版): explicit runner list only,
        # expiring DEVICE_LEGACY_EXEMPT_UNTIL (default 2027-01-21);
        # unlisted or expired legacy runners are not grandfathered.
        conn.execute(
            "UPDATE agent_runners SET first_seen_at=created_at "
            "WHERE first_seen_at IS NULL")
        _today = datetime.now(timezone.utc).date().isoformat()
        if config.DEVICE_LEGACY_EXEMPT_RUNNERS and \
                _today <= config.DEVICE_LEGACY_EXEMPT_UNTIL:
            _marks = ",".join(
                "?" * len(config.DEVICE_LEGACY_EXEMPT_RUNNERS))
            conn.execute(
                "UPDATE agent_runners SET confirmed_at=created_at, "
                "account_id=tenant_id WHERE confirmed_at IS NULL AND "
                "device_status='active' AND device_token_hash='' AND "
                f"runner_id IN ({_marks})",
                tuple(config.DEVICE_LEGACY_EXEMPT_RUNNERS))
        # Migrate older 6-column agents tables (no tenant_id).
        cols = {
            r[1] for r in conn.execute("PRAGMA table_info(agents)").fetchall()
        }
        if "tenant_id" not in cols:
            # Legacy rows belong to the tenant this deployment was running
            # as (AI_FLEET_TENANT), which is also the tenant their tasks
            # already carry; the literal 'default' would orphan them when
            # AI_FLEET_TENANT is set to something else. Fail closed on a
            # malformed tenant id instead of writing it into every row.
            from app.identity import valid_tenant_id

            tenant_id = config.DEFAULT_TENANT
            if not valid_tenant_id(tenant_id):
                raise RuntimeError(
                    f"cannot migrate agents: AI_FLEET_TENANT {tenant_id!r} is not a valid tenant id"
                )
            conn.execute(
                "ALTER TABLE agents ADD COLUMN tenant_id TEXT NOT NULL DEFAULT 'default'"
            )
            # Every existing row is a legacy row at this point (the column
            # was just added), so this touches nothing created later.
            conn.execute("UPDATE agents SET tenant_id = ?", (tenant_id,))
        # S1C02: agents carry the last heartbeat time; presence is derived
        # from it (online iff seen within ONLINE_THRESHOLD_SECONDS).
        if "last_seen_at" not in cols:
            conn.execute("ALTER TABLE agents ADD COLUMN last_seen_at TEXT")
        # Agent self-reported product (e.g. Muse / Cue) shown as a
        # subtitle next to the user-given name; '' = unknown, no subtitle.
        if "product" not in cols:
            conn.execute(
                "ALTER TABLE agents ADD COLUMN product TEXT NOT NULL DEFAULT ''"
            )
        # Owner-set duty/role shown next to the member name (e.g. 总协调).
        # '' = not set; the app falls back to its local role map.
        if "role" not in cols:
            conn.execute(
                "ALTER TABLE agents ADD COLUMN role TEXT NOT NULL DEFAULT ''"
            )
        # #qsbm6z: dispatch switch, default ON for existing members.
        if "can_dispatch" not in cols:
            conn.execute(
                "ALTER TABLE agents ADD COLUMN can_dispatch "
                "INTEGER NOT NULL DEFAULT 1"
            )
        # #yta086 owner drag-reorder: NULL = never ordered (falls back to
        # created_at, after every explicitly ordered row).
        if "sort_order" not in cols:
            conn.execute("ALTER TABLE agents ADD COLUMN sort_order INTEGER")
        for _col, _ddl in (
            ("reconnect_count",
             "ALTER TABLE agents ADD COLUMN reconnect_count "
             "INTEGER NOT NULL DEFAULT 0"),
            ("last_reconnect_at",
             "ALTER TABLE agents ADD COLUMN last_reconnect_at TEXT"),
            ("last_disconnect_reason",
             "ALTER TABLE agents ADD COLUMN last_disconnect_reason TEXT"),
            ("last_reconnect_event_id",
             "ALTER TABLE agents ADD COLUMN last_reconnect_event_id TEXT"),
        ):
            if _col not in cols:
                conn.execute(_ddl)
        # Seed per-episode dedupe from the last-event column written by
        # the previous shape, so an in-flight retry of that episode
        # still dedupes after upgrade.
        conn.execute(
            "INSERT OR IGNORE INTO agent_reconnect_events "
            "(agent_id, event_id, recorded_at) "
            "SELECT agent_id, last_reconnect_event_id, last_reconnect_at "
            "FROM agents WHERE last_reconnect_event_id IS NOT NULL"
        )
        if "disconnected_at" not in cols:
            conn.execute(
                "ALTER TABLE agents ADD COLUMN disconnected_at TEXT"
            )
        for _col in ("runtime_location", "model_name", "model_provider"):
            if _col not in cols:
                conn.execute(
                    f"ALTER TABLE agents ADD COLUMN {_col} "
                    "TEXT NOT NULL DEFAULT ''"
                )
        # Migrate older tasks tables (no creator column). NULL = created
        # with a tenant/admin credential.
        task_cols = {
            r[1] for r in conn.execute("PRAGMA table_info(tasks)").fetchall()
        }
        if "created_by_agent_id" not in task_cols:
            conn.execute("ALTER TABLE tasks ADD COLUMN created_by_agent_id TEXT")
        # T09: tasks carry the trace every message on them defaults to.
        if "trace_id" not in task_cols:
            conn.execute("ALTER TABLE tasks ADD COLUMN trace_id TEXT")
        # T10: task class fixed at creation (REQUIRED / NON_ESSENTIAL).
        # Existing rows predate classes; REQUIRED preserves their behaviour.
        if "task_class" not in task_cols:
            conn.execute(
                "ALTER TABLE tasks ADD COLUMN task_class TEXT NOT NULL DEFAULT 'REQUIRED'"
            )
        # S1C10: fan-out batch group. NULL = created by single POST /tasks.
        if "group_id" not in task_cols:
            conn.execute("ALTER TABLE tasks ADD COLUMN group_id TEXT")
        # S1C11: relay chain. NULL = not created by a relay; otherwise the
        # task_id of the completed source task this task relays from.
        if "relayed_from_task_id" not in task_cols:
            conn.execute("ALTER TABLE tasks ADD COLUMN relayed_from_task_id TEXT")
        # S1C12: minimal retry primitive. failure_reason is free text and
        # holds the most recent failure reason (NULL = not failed / cleared
        # on retry; the reason stays in the audit history). attempt_count
        # counts retries performed (0 at creation, +1 per successful retry).
        if "failure_reason" not in task_cols:
            conn.execute("ALTER TABLE tasks ADD COLUMN failure_reason TEXT")
        if "attempt_count" not in task_cols:
            conn.execute("ALTER TABLE tasks ADD COLUMN attempt_count INTEGER NOT NULL DEFAULT 0")
        # #y8q360 (§7.3 lifecycle auto-start): a normally-ended session
        # records its last message as the task's report.
        if "report_message_id" not in task_cols:
            conn.execute("ALTER TABLE tasks ADD COLUMN report_message_id TEXT")
        # #wff3cu: archive marker. NULL = not archived; archiving never
        # changes status, it only moves the task out of the active list.
        if "archived_at" not in task_cols:
            conn.execute("ALTER TABLE tasks ADD COLUMN archived_at TEXT")
        # #qsbm6z: dispatch chain fields (see SCHEMA comment).
        if "acceptance_criteria" not in task_cols:
            conn.execute(
                "ALTER TABLE tasks ADD COLUMN acceptance_criteria "
                "TEXT NOT NULL DEFAULT ''"
            )
        if "parent_task_id" not in task_cols:
            conn.execute("ALTER TABLE tasks ADD COLUMN parent_task_id TEXT")
        if "dispatch_depth" not in task_cols:
            conn.execute(
                "ALTER TABLE tasks ADD COLUMN dispatch_depth "
                "INTEGER NOT NULL DEFAULT 0"
            )
        if "project_id" not in task_cols:
            conn.execute("ALTER TABLE tasks ADD COLUMN project_id TEXT")
        project_cols = {
            r[1] for r in conn.execute("PRAGMA table_info(projects)").fetchall()
        }
        if project_cols and "sort_order" not in project_cols:
            # Owner drag-reorder of project pills: NULL = never ordered
            # (falls back to created_at, after explicitly ordered rows).
            conn.execute("ALTER TABLE projects ADD COLUMN sort_order INTEGER")
        sf_cols = {
            r[1] for r in conn.execute("PRAGMA table_info(shared_files)").fetchall()
        }
        if sf_cols and "project_id" not in sf_cols:
            conn.execute("ALTER TABLE shared_files ADD COLUMN project_id TEXT")
        if sf_cols and "source_url" not in sf_cols:
            conn.execute(
                "ALTER TABLE shared_files ADD COLUMN source_url "
                "TEXT NOT NULL DEFAULT ''")
        bb_cols = {
            r[1] for r in conn.execute("PRAGMA table_info(blackboard_posts)").fetchall()
        }
        if bb_cols and "project_id" not in bb_cols:
            conn.execute("ALTER TABLE blackboard_posts ADD COLUMN project_id TEXT")
        # T09: persist the envelope's correlation fields (they used to be
        # built and then dropped). Rows from before the migration keep
        # NULL and are reported as unattributed, never back-filled.
        msg_cols = {
            r[1] for r in conn.execute("PRAGMA table_info(messages)").fetchall()
        }
        for col in MESSAGE_TRACE_COLUMNS:
            if col not in msg_cols:
                conn.execute(f"ALTER TABLE messages ADD COLUMN {col} TEXT")
        # Workflow review (spec §3): a workflow.step.review approval names
        # the one reviewer agent that may decide it. NULL = none (every
        # other approval, and rows from before the migration).
        run_cols = {
            r[1] for r in conn.execute("PRAGMA table_info(workflow_runs)").fetchall()
        }
        if run_cols and "definition" not in run_cols:
            conn.execute(
                "ALTER TABLE workflow_runs ADD COLUMN definition TEXT NOT NULL DEFAULT ''"
            )
        approval_cols = {
            r[1] for r in conn.execute("PRAGMA table_info(approvals)").fetchall()
        }
        if "reviewer_agent_id" not in approval_cols:
            conn.execute("ALTER TABLE approvals ADD COLUMN reviewer_agent_id TEXT")
        # Agent group access: group_messages records which member sent a
        # message. NULL = sent with the tenant key (the owner / console),
        # which is also what every pre-migration row keeps.
        group_message_cols = {
            r[1] for r in conn.execute("PRAGMA table_info(group_messages)").fetchall()
        }
        if "sender_agent_id" not in group_message_cols:
            conn.execute("ALTER TABLE group_messages ADD COLUMN sender_agent_id TEXT")
        # Shared memory revisions record the status the version held
        # when snapshotted, so pending-era (never confirmed) versions
        # stay hidden from other agents. Snapshots from before the
        # column keep the 'pending' default: unknown status fails
        # closed, never published through the history channel.
        revision_cols = {
            r[1] for r in conn.execute(
                "PRAGMA table_info(memory_revisions)").fetchall()
        }
        # Realtime step 2: deliveries gain the wake level column.
        delivery_cols = {
            r[1] for r in conn.execute("PRAGMA table_info(deliveries)").fetchall()
        }
        if delivery_cols and "level" not in delivery_cols:
            conn.execute(
                "ALTER TABLE deliveries ADD COLUMN level TEXT "
                "NOT NULL DEFAULT 'normal'"
            )
        # Item 6: reply closure columns on pre-existing deliveries.
        for _col, _ddl in (
                ("sender_agent_id",
                 "TEXT NOT NULL DEFAULT ''"),
                ("reply_state", "TEXT NOT NULL DEFAULT 'awaiting'"),
                ("reply_deadline", "TEXT"),
                ("replied_at", "TEXT"),
                ("reply_ref_id", "TEXT NOT NULL DEFAULT ''"),
                ("repush_at", "TEXT"),
                ("second_channel_at", "TEXT"),
                ("escalated_at", "TEXT")):
            if delivery_cols and _col not in delivery_cols:
                conn.execute(
                    f"ALTER TABLE deliveries ADD COLUMN {_col} {_ddl}")
        if delivery_cols:
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_deliveries_reply_due "
                "ON deliveries (level, reply_state, reply_deadline)")
            # Stock rows predate reply closure (deadline NULL, not
            # notice): an already-acked row is not still awaiting.
            # Pending stock rows stay awaiting but carry no deadline,
            # so sweep/health exclude them (no permanent虚高).
            conn.execute(
                "UPDATE deliveries SET reply_state = 'acked' "
                "WHERE reply_deadline IS NULL AND level != 'notice' "
                "AND status = 'acked' AND reply_state = 'awaiting'")
        cost_cols = {
            r[1] for r in conn.execute(
                "PRAGMA table_info(cost_ledger)").fetchall()
        }
        if cost_cols and "usage_amount" not in cost_cols:
            conn.execute("ALTER TABLE cost_ledger ADD COLUMN usage_amount INTEGER")
        if cost_cols and "usage_unit" not in cost_cols:
            conn.execute(
                "ALTER TABLE cost_ledger ADD COLUMN usage_unit "
                "TEXT NOT NULL DEFAULT ''")
        if cost_cols and "idempotency_key" not in cost_cols:
            conn.execute(
                "ALTER TABLE cost_ledger ADD COLUMN idempotency_key TEXT")
            conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_cost_ledger_idem "
                "ON cost_ledger (tenant_id, idempotency_key) "
                "WHERE idempotency_key IS NOT NULL")
        # Capability sole-source backfill: agents registered before the
        # table existed keep their tags, once, as secondary entries.
        try:
            for a in conn.execute(
                    "SELECT tenant_id, agent_id, capabilities, created_at "
                    "FROM agents").fetchall():
                have = conn.execute(
                    "SELECT COUNT(*) AS n FROM capability_table "
                    "WHERE tenant_id = ? AND agent_id = ?",
                    (a["tenant_id"], a["agent_id"])).fetchone()["n"]
                if have:
                    continue
                caps = loads_stored_json(a["capabilities"], [], str)
                for cap in caps if isinstance(caps, list) else []:
                    cap = str(cap).strip()
                    if cap:
                        conn.execute(
                            "INSERT OR IGNORE INTO capability_table "
                            "(tenant_id, agent_id, capability, level, note, "
                            "updated_at) VALUES (?, ?, ?, 'secondary', '', ?)",
                            (a["tenant_id"], a["agent_id"], cap,
                             a["created_at"] or ""))
        except Exception:  # noqa: BLE001 -- backfill must not block boot
            pass
        if revision_cols and "status" not in revision_cols:
            conn.execute(
                "ALTER TABLE memory_revisions ADD COLUMN status TEXT "
                "NOT NULL DEFAULT 'pending'"
            )
        # Confirmation queue: 'rejected' joins the status CHECK on
        # memories / memory_revisions. SQLite cannot alter a CHECK,
        # so rebuild each table whose stored DDL predates it. Column
        # lists are explicit (never SELECT *) so a rebuild cannot
        # silently reshuffle fields.
        for _table, _cols, _ddl in (
            ("memories",
             "memory_id, tenant_id, layer, owner_agent_id, category, "
             "title, content, source, author_kind, author_agent_id, "
             "important, status, task_id, verified_at, valid_until, "
             "confirmed_by, confirmed_at, version, created_at, "
             "updated_at",
             """CREATE TABLE memories_new (
                    memory_id TEXT PRIMARY KEY,
                    tenant_id TEXT NOT NULL,
                    layer TEXT NOT NULL DEFAULT 'private'
                        CHECK (layer IN ('shared', 'private',
                                         'ephemeral')),
                    owner_agent_id TEXT,
                    category TEXT NOT NULL DEFAULT '',
                    title TEXT NOT NULL,
                    content TEXT NOT NULL,
                    source TEXT NOT NULL DEFAULT '',
                    author_kind TEXT NOT NULL DEFAULT 'tenant',
                    author_agent_id TEXT,
                    important INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL DEFAULT 'active'
                        CHECK (status IN ('active', 'pending',
                                           'archived', 'rejected')),
                    task_id TEXT,
                    verified_at TEXT NOT NULL,
                    valid_until TEXT,
                    confirmed_by TEXT,
                    confirmed_at TEXT,
                    version INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )"""),
            ("memory_revisions",
             "memory_id, tenant_id, version, layer, status, category, "
             "title, content, source, editor_kind, editor_agent_id, "
             "valid_until, created_at",
             """CREATE TABLE memory_revisions_new (
                    memory_id TEXT NOT NULL,
                    tenant_id TEXT NOT NULL,
                    version INTEGER NOT NULL,
                    layer TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending'
                        CHECK (status IN ('active', 'pending',
                                           'archived', 'rejected')),
                    category TEXT NOT NULL DEFAULT '',
                    title TEXT NOT NULL,
                    content TEXT NOT NULL,
                    source TEXT NOT NULL DEFAULT '',
                    editor_kind TEXT NOT NULL DEFAULT 'tenant',
                    editor_agent_id TEXT,
                    valid_until TEXT,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (memory_id, version)
                )"""),
        ):
            _sql_row = conn.execute(
                "SELECT sql FROM sqlite_master "
                "WHERE type = 'table' AND name = ?", (_table,)).fetchone()
            if _sql_row and "'rejected'" not in (_sql_row[0] or ""):
                conn.execute(_ddl)
                conn.execute(
                    f"INSERT INTO {_table}_new ({_cols}) "
                    f"SELECT {_cols} FROM {_table}")
                conn.execute(f"DROP TABLE {_table}")
                conn.execute(
                    f"ALTER TABLE {_table}_new RENAME TO {_table}")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_memories_tenant_layer "
            "ON memories(tenant_id, layer, updated_at)")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_memories_owner "
            "ON memories(tenant_id, owner_agent_id, layer)")
        # #a132nv tenant isolation: agent-key scopes ride the connect
        # code into the issued key. NULL = legacy key issued before
        # scopes existed; every new issuance stores an explicit set.
        for _table in ("connect_codes", "issued_agent_keys"):
            _cols = {r[1] for r in conn.execute(
                f"PRAGMA table_info({_table})").fetchall()}
            if _cols and "scopes" not in _cols:
                conn.execute(f"ALTER TABLE {_table} ADD COLUMN scopes TEXT")
        # #a132nv: (tenant_id, id) composite uniqueness on every
        # tenant-owned table, enumerated from the schema itself so a
        # new table gets it without a hand-maintained list; and
        # orphan rows (NULL/blank/malformed tenant_id, same format
        # identity enforces at auth) fail the boot closed instead of
        # serving tenant-less data.
        from app.tenant_isolation import TENANT_ID_RE as _tenant_re

        _orphan_tables = []
        for (_tname,) in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name NOT LIKE 'sqlite_%'").fetchall():
            _info = conn.execute(
                f'PRAGMA table_info("{_tname}")').fetchall()
            _cols = {r[1] for r in _info}
            if "tenant_id" not in _cols:
                continue
            _pk = [r[1] for r in _info if r[5]]
            if _pk and "tenant_id" not in _pk:
                _idx_cols = ", ".join(
                    f'"{c}"' for c in ["tenant_id"] + _pk)
                conn.execute(
                    f'CREATE UNIQUE INDEX IF NOT EXISTS '
                    f'"idx_tenant_pk_{_tname}" ON "{_tname}" ({_idx_cols})')
            _tenant_values = [r[0] for r in conn.execute(
                f'SELECT DISTINCT tenant_id FROM "{_tname}"').fetchall()]
            if any(not isinstance(v, str) or not _tenant_re.match(v)
                   for v in _tenant_values):
                _orphan_tables.append(_tname)
        if _orphan_tables:
            raise RuntimeError(
                "tenant isolation: orphan rows without tenant_id in "
                + ", ".join(sorted(_orphan_tables))
                + "; refusing to start (fail closed)")
        conn.commit()


def _replace_capabilities_in_txn(conn, tenant_id, agent_id, entries, now):
    """Replace one agent's capability_table rows and mirror the
    primary/secondary names into agents.capabilities, same txn.
    entries: [(capability, level, note)]."""
    conn.execute(
        "DELETE FROM capability_table WHERE tenant_id = ? AND agent_id = ?",
        (tenant_id, agent_id))
    for capability, level, note in entries:
        conn.execute(
            "INSERT INTO capability_table (tenant_id, agent_id, "
            "capability, level, note, updated_at) VALUES (?,?,?,?,?,?)",
            (tenant_id, agent_id, capability, level, note, now))
    names = [c for c, level, _ in entries if level != "excluded"]
    conn.execute(
        "UPDATE agents SET capabilities = ? "
        "WHERE agent_id = ? AND tenant_id = ?",
        (json.dumps(names, ensure_ascii=False), agent_id, tenant_id))
    return names


def replace_capabilities(tenant_id, agent_id, entries, now):
    with connect() as conn:
        names = _replace_capabilities_in_txn(
            conn, tenant_id, agent_id, entries, now)
        conn.commit()
        return names


def capability_rows(tenant_id, agent_id=None):
    sql = ("SELECT * FROM capability_table WHERE tenant_id = ?")
    params = [tenant_id]
    if agent_id is not None:
        sql += " AND agent_id = ?"
        params.append(agent_id)
    with connect() as conn:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]


def capability_names_map(tenant_id):
    """agent_id -> [capability names] from the sole source, primary
    first then secondary; excluded never listed as a capability."""
    order = {"primary": 0, "secondary": 1}
    grouped = {}
    for row in capability_rows(tenant_id):
        if row["level"] == "excluded":
            continue
        grouped.setdefault(row["agent_id"], []).append(row)
    return {
        agent_id: [r["capability"] for r in sorted(
            rows, key=lambda r: (order.get(r["level"], 9),
                                 r["capability"].casefold()))]
        for agent_id, rows in grouped.items()
    }


def insert_agent(agent_id, tenant_id, name, endpoint, capabilities, status, created_at):
    with connect() as conn:
        conn.execute(
            "INSERT INTO agents (agent_id, tenant_id, name, endpoint, capabilities, status, created_at) VALUES (?,?,?,?,?,?,?)",
            (agent_id, tenant_id, name, endpoint, json.dumps(capabilities), status, created_at),
        )
        _replace_capabilities_in_txn(
            conn, tenant_id, agent_id,
            [(str(c).strip(), "secondary", "") for c in capabilities
             if str(c).strip()],
            created_at)
        conn.commit()


def get_agent(agent_id, tenant_id=None):
    with connect() as conn:
        if tenant_id is None:
            row = conn.execute(
                "SELECT * FROM agents WHERE agent_id = ?", (agent_id,)
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT * FROM agents WHERE agent_id = ? AND tenant_id = ?",
                (agent_id, tenant_id),
            ).fetchone()
    return dict(row) if row else None


_AGENT_ORDER = ("ORDER BY (sort_order IS NULL), sort_order, "
                "created_at, agent_id")


def list_agents(tenant_id=None):
    with connect() as conn:
        if tenant_id is None:
            rows = conn.execute(
                f"SELECT * FROM agents {_AGENT_ORDER}").fetchall()
        else:
            rows = conn.execute(
                f"SELECT * FROM agents WHERE tenant_id = ? {_AGENT_ORDER}",
                (tenant_id,),
            ).fetchall()
    return [dict(r) for r in rows]


def set_agent_order(tenant_id, agent_ids):
    """Persist the owner's member order (#yta086): listed agents get
    sort_order 0..n-1 in the given sequence, in one transaction, with an
    agent.reordered hub event so other clients refresh. Agents not listed
    keep their previous sort_order. Returns the tenant's full ordered id
    list, or None when any listed id is not an agent of this tenant
    (nothing is written then -- a stale/foreign id must not half-apply)."""
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        known = {r[0] for r in conn.execute(
            "SELECT agent_id FROM agents WHERE tenant_id = ?",
            (tenant_id,)).fetchall()}
        if any(a not in known for a in agent_ids):
            return None
        for i, agent_id in enumerate(agent_ids):
            conn.execute(
                "UPDATE agents SET sort_order = ? "
                "WHERE agent_id = ? AND tenant_id = ?",
                (i, agent_id, tenant_id))
        from app.messaging import build_envelope

        envelope = build_envelope(
            tenant_id=tenant_id,
            sender_agent_id="console",
            recipient_agent_id="console",
            task_id="agents-order",
            event_type="agent.reordered",
            payload={"agent_ids": list(agent_ids)},
        )
        insert_hub_event(
            conn, tenant_id=tenant_id, task_id="agents-order",
            event_type="agent.reordered", envelope=envelope,
        )
        conn.commit()
    return [r["agent_id"] for r in list_agents(tenant_id=tenant_id)]


def _revoke_unused_connect_codes(conn, tenant_id, agent_id, revoked_at):
    """Revoke every unspent reconnect code inside the caller's transaction."""
    cur = conn.execute(
        "UPDATE connect_codes SET revoked_at=? WHERE tenant_id=? AND agent_id=?"
        " AND used_at IS NULL AND revoked_at IS NULL",
        (revoked_at, tenant_id, agent_id),
    )
    return cur.rowcount


def set_agent_status(agent_id, status, tenant_id=None):
    """Set an agent's status, emitting agent.status.changed in the same
    transaction when it actually changes.

    The status change is a CAS (Codex P2, PR #49 round 3): the UPDATE
    is conditional on the status read at the top of the attempt, and a
    lost race (rowcount 0) retries in a fresh transaction, up to 3
    attempts. Without this, overlapping approve/suspend calls could
    both read the same `from` status before either wrote, so the later
    event reported a stale `from` -- or emitted no event at all when
    the stale read already equalled the requested status, even though
    it overwrote the other request's state. With the retry, every
    emitted event reflects the transition actually committed.
    Returns True when the agent ends in `status` (including an idempotent
    no-op re-approve), False only when the agent does not exist in the
    tenant (or contention never settles within 3 attempts)."""
    for _attempt in range(3):
        with connect() as conn:
            # Read the pre-change status inside this same block so
            # "from" is exact and so a no-op call (status unchanged) can
            # be detected before deciding whether to emit anything.
            if tenant_id is None:
                before_row = conn.execute(
                    "SELECT status, tenant_id FROM agents WHERE agent_id = ?", (agent_id,)
                ).fetchone()
            else:
                before_row = conn.execute(
                    "SELECT status, tenant_id FROM agents WHERE agent_id = ? AND tenant_id = ?",
                    (agent_id, tenant_id),
                ).fetchone()
            if before_row is None:
                return False
            from_status = before_row["status"]
            if from_status == status:
                if status == "Suspended":
                    _revoke_unused_connect_codes(
                        conn, tenant_id or before_row["tenant_id"], agent_id,
                        now_iso(),
                    )
                    conn.commit()
                return True
            if tenant_id is None:
                cur = conn.execute(
                    "UPDATE agents SET status = ? WHERE agent_id = ? AND status = ?",
                    (status, agent_id, from_status),
                )
            else:
                cur = conn.execute(
                    "UPDATE agents SET status = ? WHERE agent_id = ? AND tenant_id = ? AND status = ?",
                    (status, agent_id, tenant_id, from_status),
                )
            if cur.rowcount == 0:
                # Another writer changed the status between our read and
                # our update: retry with a fresh read (new transaction).
                continue
            # agent.status.changed, same transaction, and only when the
            # status actually changed -- a no-op call (e.g. a seed
            # re-run or a repeated approve on an already-Active agent)
            # must not fabricate a from==to event.
            from app.messaging import build_envelope

            event_tenant_id = tenant_id or before_row["tenant_id"]
            if status == "Suspended":
                _revoke_unused_connect_codes(
                    conn, event_tenant_id, agent_id, now_iso())
            agent_envelope = build_envelope(
                tenant_id=event_tenant_id,
                sender_agent_id="console",
                recipient_agent_id="console",
                task_id=agent_id,
                event_type="agent.status.changed",
                payload={"agent_id": agent_id, "from": from_status, "to": status},
            )
            insert_hub_event(
                conn, tenant_id=event_tenant_id, task_id=agent_id,
                event_type="agent.status.changed", envelope=agent_envelope,
            )
            conn.commit()
            return True
    return False


def update_agent_profile(agent_id, tenant_id, name, role, capabilities=None,
                         can_dispatch=None):
    """Owner edits a member's display name / duty. agent_id and product
    never change here, so the agent's key and connection stay valid.
    Emits agent.updated in the same transaction when something actually
    changes. Returns False only when the agent is not in the tenant."""
    with connect() as conn:
        before = conn.execute(
            "SELECT name, role, capabilities, can_dispatch FROM agents WHERE agent_id = ? AND tenant_id = ?",
            (agent_id, tenant_id),
        ).fetchone()
        if before is None:
            return False
        import json as _json
        new_caps = (before["capabilities"] if capabilities is None
                    else _json.dumps(capabilities, ensure_ascii=False))
        new_can_dispatch = (
            before["can_dispatch"] if can_dispatch is None
            else (1 if can_dispatch else 0))
        if (before["name"] == name and before["role"] == role
                and before["capabilities"] == new_caps
                and before["can_dispatch"] == new_can_dispatch):
            return True
        conn.execute(
            "UPDATE agents SET name = ?, role = ?, capabilities = ?,"
            " can_dispatch = ?"
            " WHERE agent_id = ? AND tenant_id = ?",
            (name, role, new_caps, new_can_dispatch, agent_id, tenant_id),
        )
        if capabilities is not None:
            # Sole source: PATCH writes the table; the column above is
            # only its mirror (same transaction). Preserve owner
            # level/note by name and keep excluded rows the name list
            # does not mention -- the edit dialog always sends the
            # visible names, and a rename must not wipe metadata.
            from app.messaging import now_iso as _now_iso
            prior = {
                r["capability"]: (r["level"], r["note"])
                for r in conn.execute(
                    "SELECT capability, level, note FROM capability_table "
                    "WHERE tenant_id = ? AND agent_id = ?",
                    (tenant_id, agent_id)).fetchall()}
            entries = [(c, *prior.get(c, ("secondary", "")))
                       for c in capabilities]
            entries += [(c, level, note)
                        for c, (level, note) in prior.items()
                        if level == "excluded" and c not in capabilities]
            _replace_capabilities_in_txn(
                conn, tenant_id, agent_id, entries, _now_iso())
        from app.messaging import build_envelope

        envelope = build_envelope(
            tenant_id=tenant_id,
            sender_agent_id="console",
            recipient_agent_id="console",
            task_id=agent_id,
            event_type="agent.updated",
            payload={"agent_id": agent_id, "name": name, "role": role,
                         "capabilities": _json.loads(new_caps),
                         "can_dispatch": bool(new_can_dispatch)},
        )
        insert_hub_event(
            conn, tenant_id=tenant_id, task_id=agent_id,
            event_type="agent.updated", envelope=envelope,
        )
        conn.commit()
        return True


# --- #c98gun subscription admission (whitepaper v1.2 §3 principle 8, §5.3) ---
#
# Rows only ever change status; there is no DELETE anywhere (brief §4.8).
# account_ref_hash is the SHA-256 the admin computed outside the Hub; the
# raw account identifier never reaches this module.
#
# Every read-then-write function below opens its block with BEGIN
# IMMEDIATE: Python's sqlite3 only starts a transaction implicitly at the
# first INSERT/UPDATE, so the reads at the top of a plain `with connect()`
# block would run outside it and a concurrent revoke/verify could commit
# between our read and our write (append_audit_transaction guards the
# same race the same way). Inside those blocks every read goes through
# the block's own `conn` (private helpers taking conn); no function that
# opens its own connection is called there. The `with` block still
# commits on success and rolls back on any exception.
#
# "Effective subscription" (ruling 2, xuse 2026-12-08): a row with status
# 'valid' that has not expired. When a member has one, approve / derived
# status / release / revoke judge that row, even while a newer declaration
# is pending; only without one do they judge the member's latest row.

SUBSCRIPTION_FLIPPABLE_FROM = {
    "revoked": ("valid", "pending_verification"),
    "expired": ("valid",),
    "released": ("valid",),
}


def _sub_parse_ts(value):
    """ISO-8601 -> aware datetime for subscription comparisons. A trailing
    Z becomes +00:00 (registry._parse_iso); a value without an offset is
    taken as UTC (ruling 3; main._parse_iso_ts precedent), so comparing it
    with the aware Hub clock never raises TypeError. The stored string is
    never rewritten. None on failure."""
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _latest_subscription_row(conn, tenant_id, agent_id):
    row = conn.execute(
        "SELECT * FROM subscriptions WHERE tenant_id = ? AND agent_id = ? "
        "ORDER BY created_at DESC, rowid DESC LIMIT 1",
        (tenant_id, agent_id),
    ).fetchone()
    return dict(row) if row else None


def _valid_subscription_row(conn, tenant_id, agent_id):
    """The member's row marked 'valid' (at most one, by
    idx_sub_active_agent), expired or not. Used where the index itself is
    the concern (verify must supersede it) and by the expiry review (an
    old valid row follows the normal expiry path even while a newer
    declaration is pending, brief §4.2)."""
    row = conn.execute(
        "SELECT * FROM subscriptions WHERE tenant_id = ? AND agent_id = ? "
        "AND status = 'valid' ORDER BY created_at DESC, rowid DESC LIMIT 1",
        (tenant_id, agent_id),
    ).fetchone()
    return dict(row) if row else None


def _effective_or_latest_row(conn, tenant_id, agent_id, now_dt):
    """Ruling 2: the effective row (valid and not expired) when the member
    has one, else its latest row (None when it has no record)."""
    valid = _valid_subscription_row(conn, tenant_id, agent_id)
    if valid is not None:
        expires = _sub_parse_ts(valid["expires_at"])
        if expires is not None and expires >= now_dt:
            return valid
    return _latest_subscription_row(conn, tenant_id, agent_id)


def _subscription_row_by_id(conn, subscription_id):
    row = conn.execute(
        "SELECT * FROM subscriptions WHERE subscription_id = ?",
        (subscription_id,),
    ).fetchone()
    return dict(row) if row else None


def _write_agent_status_event(conn, tenant_id, agent_id, from_status, to_status):
    """agent.status.changed on an already-open transaction; envelope shape
    copied from set_agent_status (sender/recipient "console",
    task_id=agent_id, payload agent_id/from/to)."""
    from app.messaging import build_envelope

    envelope = build_envelope(
        tenant_id=tenant_id,
        sender_agent_id="console",
        recipient_agent_id="console",
        task_id=agent_id,
        event_type="agent.status.changed",
        payload={"agent_id": agent_id, "from": from_status, "to": to_status},
    )
    insert_hub_event(
        conn, tenant_id=tenant_id, task_id=agent_id,
        event_type="agent.status.changed", envelope=envelope,
    )


def _hash_bound_elsewhere(conn, tenant_id, agent_id, account_ref_hash):
    """True when another member -- any tenant -- holds this account hash
    valid (Codex P2, PR #50 round 2: one paid subscription backs at most
    one Active member in the whole Hub, not one per tenant). The member
    itself is excluded by (tenant_id, agent_id): the same agent_id in
    another tenant is a different member."""
    row = conn.execute(
        "SELECT 1 FROM subscriptions WHERE account_ref_hash = ? "
        "AND status = 'valid' AND NOT (tenant_id = ? AND agent_id = ?) LIMIT 1",
        (account_ref_hash, tenant_id, agent_id),
    ).fetchone()
    return row is not None


def is_subscription_hash_bound(tenant_id, agent_id, account_ref_hash):
    """Route-level pre-check for _hash_bound_elsewhere (same rule)."""
    with connect() as conn:
        return _hash_bound_elsewhere(conn, tenant_id, agent_id, account_ref_hash)


def _admission_refusal(conn, tenant_id, agent_id, sub, now_dt):
    """None when `sub` (the member's effective-or-latest row) admits the
    member, else the refusal outcome string (brief §5.1 item 7)."""
    if sub is None:
        return "subscription_missing"
    status = sub["status"]
    if status == "expired":
        return "subscription_expired"
    if status != "valid":
        # pending_verification / revoked / superseded / released
        return "subscription_missing"
    expires = _sub_parse_ts(sub["expires_at"])
    if expires is None or expires < now_dt:
        # Unparseable stored value fails closed. No grace at approve time
        # (brief §2.5): the grace only delays the review's suspension.
        return "subscription_expired"
    if _hash_bound_elsewhere(conn, tenant_id, agent_id, sub["account_ref_hash"]):
        return "subscription_bound"
    return None


def get_subscription(tenant_id, agent_id):
    """The member's latest subscription row (created_at DESC, rowid DESC),
    or None when it has no record at all."""
    with connect() as conn:
        return _latest_subscription_row(conn, tenant_id, agent_id)


def list_subscriptions(tenant_id=None):
    with connect() as conn:
        if tenant_id is None:
            rows = conn.execute(
                "SELECT * FROM subscriptions ORDER BY created_at"
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM subscriptions WHERE tenant_id = ? ORDER BY created_at",
                (tenant_id,),
            ).fetchall()
    return [dict(r) for r in rows]


def list_tenant_ids():
    """Tenants that have at least one agent (the review enumerates these)."""
    with connect() as conn:
        rows = conn.execute("SELECT DISTINCT tenant_id FROM agents").fetchall()
    return [r["tenant_id"] for r in rows]


def upsert_subscription_declaration(tenant_id, agent_id, vendor, plan_label,
                                    account_ref_hash, reference, expires_at, notes):
    """Attach or update a declaration. An existing pending_verification row
    is updated in place (same subscription_id / created_at); otherwise a
    new pending row is inserted. A valid row is never touched here (brief
    §4.2): it stays in force until the new row is verified."""
    from app.messaging import now_iso as _now_iso

    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        pending = conn.execute(
            "SELECT subscription_id FROM subscriptions WHERE tenant_id = ? AND agent_id = ? "
            "AND status = 'pending_verification' ORDER BY created_at DESC, rowid DESC LIMIT 1",
            (tenant_id, agent_id),
        ).fetchone()
        if pending is not None:
            subscription_id = pending["subscription_id"]
            conn.execute(
                "UPDATE subscriptions SET vendor = ?, plan_label = ?, account_ref_hash = ?, "
                "reference = ?, expires_at = ?, notes = ? WHERE subscription_id = ?",
                (vendor, plan_label, account_ref_hash, reference, expires_at, notes,
                 subscription_id),
            )
        else:
            subscription_id = uuid.uuid4().hex
            conn.execute(
                "INSERT INTO subscriptions (subscription_id, tenant_id, agent_id, vendor, "
                "plan_label, account_ref_hash, reference, status, expires_at, created_at, notes) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, 'pending_verification', ?, ?, ?)",
                (subscription_id, tenant_id, agent_id, vendor, plan_label,
                 account_ref_hash, reference, expires_at, _now_iso(), notes),
            )
        row = _subscription_row_by_id(conn, subscription_id)
        conn.commit()
        return row


def verify_subscription(tenant_id, agent_id, verified_by, notes):
    """Verify the member's latest (pending) row. Returns (row, superseded
    row or None). Statement order is fixed (brief §4.3): the member's old
    valid row moves to superseded FIRST, then this row moves to valid --
    reversed, the second UPDATE would hit idx_sub_active_agent on the row
    this same transaction still holds as valid. Another member already
    holding this account_ref_hash as valid makes the second UPDATE raise
    IntegrityError (idx_sub_active_binding): reported as
    ValueError("subscription_bound"), and the exception rolls back the
    superseded step too."""
    from app.messaging import now_iso as _now_iso

    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        latest = _latest_subscription_row(conn, tenant_id, agent_id)
        if latest is None:
            raise ValueError("not_found")
        if latest["status"] != "pending_verification":
            raise ValueError("not_pending")
        superseded = _valid_subscription_row(conn, tenant_id, agent_id)
        try:
            if superseded is not None:
                conn.execute(
                    "UPDATE subscriptions SET status = 'superseded' "
                    "WHERE subscription_id = ? AND status = 'valid'",
                    (superseded["subscription_id"],),
                )
            conn.execute(
                "UPDATE subscriptions SET status = 'valid', verified_by = ?, "
                "verified_at = ?, notes = ? "
                "WHERE subscription_id = ? AND status = 'pending_verification'",
                (verified_by, _now_iso(), notes, latest["subscription_id"]),
            )
        except sqlite3.IntegrityError:
            raise ValueError("subscription_bound") from None
        row = _subscription_row_by_id(conn, latest["subscription_id"])
        if superseded is not None:
            superseded = _subscription_row_by_id(conn, superseded["subscription_id"])
        conn.commit()
        return row, superseded


def transition_subscription_status(tenant_id, agent_id, to_status, *,
                                   suspend_if_active=True, subscription_id=None):
    """Move the member's subscription to revoked / expired / released and,
    when suspend_if_active and the member is Active, suspend it in the same
    transaction (agent.status.changed written there too). Returns
    (row_or_None, agent_suspended, outcome), outcome in
    {"ok", "not_found", "not_flippable", "race"}.

    Row acted on: for "expired", the row marked valid (expiry is about
    that row, even while a newer declaration is pending, brief §4.2); for
    "revoked" / "released", the effective-or-latest row (ruling 2). When
    subscription_id is given, that exact row is acted on instead (Codex
    P2, PR #50 round 1): a caller that observed a row must not expire or
    release a different row verified in the meantime. Does
    not call set_agent_status (that opens its own connection, i.e. a
    second transaction)."""
    from app.messaging import now_iso as _now_iso

    allowed = SUBSCRIPTION_FLIPPABLE_FROM.get(to_status, ())
    for _attempt in range(3):
        with connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if subscription_id is not None:
                row = _subscription_row_by_id(conn, subscription_id)
                if (row is None or row["tenant_id"] != tenant_id
                        or row["agent_id"] != agent_id):
                    return None, False, "not_found"
            elif to_status == "expired":
                row = (_valid_subscription_row(conn, tenant_id, agent_id)
                       or _latest_subscription_row(conn, tenant_id, agent_id))
            else:
                row = _effective_or_latest_row(
                    conn, tenant_id, agent_id, _sub_parse_ts(_now_iso())
                )
            if row is None:
                return None, False, "not_found"
            if row["status"] not in allowed:
                return row, False, "not_flippable"
            placeholders = ",".join("?" for _ in allowed)
            # rowcount 0 is treated as already flipped, not an error (brief
            # §5.1 item 6); under BEGIN IMMEDIATE the row cannot change
            # between the read above and this UPDATE.
            conn.execute(
                f"UPDATE subscriptions SET status = ? "
                f"WHERE subscription_id = ? AND status IN ({placeholders})",
                (to_status, row["subscription_id"], *allowed),
            )
            agent_suspended = False
            if suspend_if_active:
                agent = conn.execute(
                    "SELECT status FROM agents WHERE agent_id = ? AND tenant_id = ?",
                    (agent_id, tenant_id),
                ).fetchone()
                if agent is not None and agent["status"] == "Active":
                    cur = conn.execute(
                        "UPDATE agents SET status = 'Suspended' "
                        "WHERE agent_id = ? AND tenant_id = ? AND status = ?",
                        (agent_id, tenant_id, "Active"),
                    )
                    if cur.rowcount == 0:
                        # Lost the agent CAS: undo the subscription flip of
                        # this attempt too, then retry from a fresh read.
                        conn.rollback()
                        continue
                    _write_agent_status_event(conn, tenant_id, agent_id,
                                              "Active", "Suspended")
                    _revoke_unused_connect_codes(
                        conn, tenant_id, agent_id, _now_iso())
                    agent_suspended = True
            updated = _subscription_row_by_id(conn, row["subscription_id"])
            conn.commit()
            return updated, agent_suspended, "ok"
    return None, False, "race"


def suspend_agent_if_unrecorded(tenant_id, agent_id):
    """Suspend an Active member only if it still has no subscription row
    at all (Codex P2, PR #50 round 1): the check and the suspension run
    in one BEGIN IMMEDIATE transaction, so a record attached and verified
    between the review's read and this call is not suspended. "No record"
    means no row of any status, matching the review's get_subscription()
    is-None check. Returns True when the member was suspended, False when
    it already had a record, was not Active, or does not exist."""
    for _attempt in range(3):
        with connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            agent = conn.execute(
                "SELECT status FROM agents WHERE agent_id = ? AND tenant_id = ?",
                (agent_id, tenant_id),
            ).fetchone()
            if agent is None or agent["status"] != "Active":
                return False
            has_row = conn.execute(
                "SELECT 1 FROM subscriptions WHERE tenant_id = ? AND agent_id = ? LIMIT 1",
                (tenant_id, agent_id),
            ).fetchone()
            if has_row is not None:
                return False
            cur = conn.execute(
                "UPDATE agents SET status = 'Suspended' "
                "WHERE agent_id = ? AND tenant_id = ? AND status = 'Active'",
                (agent_id, tenant_id),
            )
            if cur.rowcount == 0:
                conn.rollback()
                continue
            _write_agent_status_event(conn, tenant_id, agent_id, "Active", "Suspended")
            _revoke_unused_connect_codes(conn, tenant_id, agent_id, _now_iso())
            conn.commit()
            return True
    return False


def _consume_approval_in_txn(conn, approval_id, tenant_id):
    """Mark an agent.admit confirmation used, inside the caller's
    transaction. Returns True when this call consumed it."""
    cur = conn.execute(
        "UPDATE approvals SET used = 1 "
        "WHERE approval_id = ? AND tenant_id = ? "
        "AND status = 'granted' AND used = 0",
        (approval_id, tenant_id),
    )
    return cur.rowcount > 0


def approve_agent_with_subscription(tenant_id, agent_id, consume_approval_id=None):
    """Pending/Suspended -> Active, re-checking the subscription inside the
    same transaction as the CAS (brief §3.3, §6.1): a revoke or expiry that
    commits after the route's read-only checks is seen here. When
    consume_approval_id is given, the owner confirmation is consumed in
    that same transaction (Codex P2, PR #50 round 1): a crash between the
    CAS commit and a separate consume used to leave the confirmation
    granted and reusable for a later admission without fresh owner
    confirmation. An already-Active member also consumes the presented
    confirmation (Codex P2, PR #50 round 2), so it cannot be reused for
    a later admission either. Returns (outcome, agent_row_or_None), outcome in {"ok",
    "not_found", "already_active", "subscription_missing",
    "subscription_expired", "subscription_bound", "confirmation_consumed",
    "race"}. Does not call set_agent_status."""
    from app.messaging import now_iso as _now_iso

    for _attempt in range(3):
        with connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            agent = conn.execute(
                "SELECT * FROM agents WHERE agent_id = ? AND tenant_id = ?",
                (agent_id, tenant_id),
            ).fetchone()
            if agent is None:
                return "not_found", None
            if agent["status"] == "Active":
                # No admission happens, but the presented confirmation is
                # still spent (Codex P2, PR #50 round 2): leaving it live
                # would let a later admission reuse it without fresh
                # owner approval. A confirmation already spent elsewhere
                # changes nothing here -- the member is Active either way.
                if consume_approval_id is not None:
                    _consume_approval_in_txn(conn, consume_approval_id, tenant_id)
                    conn.commit()
                return "already_active", dict(agent)
            now_dt = _sub_parse_ts(_now_iso())
            sub = _effective_or_latest_row(conn, tenant_id, agent_id, now_dt)
            refusal = _admission_refusal(conn, tenant_id, agent_id, sub, now_dt)
            if refusal is not None:
                return refusal, dict(agent)
            from_status = agent["status"]
            cur = conn.execute(
                "UPDATE agents SET status = 'Active' "
                "WHERE agent_id = ? AND tenant_id = ? AND status = ?",
                (agent_id, tenant_id, from_status),
            )
            if cur.rowcount == 0:
                conn.rollback()
                continue
            if consume_approval_id is not None:
                if not _consume_approval_in_txn(conn, consume_approval_id, tenant_id):
                    # The confirmation was consumed (or revoked) after the
                    # route's read-only check: roll the admission back
                    # too, so no admission happens on a dead confirmation.
                    conn.rollback()
                    return "confirmation_consumed", None
            _write_agent_status_event(conn, tenant_id, agent_id, from_status, "Active")
            updated = conn.execute(
                "SELECT * FROM agents WHERE agent_id = ? AND tenant_id = ?",
                (agent_id, tenant_id),
            ).fetchone()
            conn.commit()
            return "ok", dict(updated)
    return "race", None


def subscription_summary_for_agent(tenant_id, agent_id):
    """(derived status, expires_at|None) for GET /agents (#c98gun part 2).
    Same judging as subscription_status_for_agent; expiry is the judged
    row's expires_at so clients can show the date and 7-day reminder."""
    from app.messaging import now_iso as _now_iso

    now_dt = _sub_parse_ts(_now_iso())
    with connect() as conn:
        row = _effective_or_latest_row(conn, tenant_id, agent_id, now_dt)
    if row is None:
        return "missing", None
    status = row["status"]
    if status == "valid":
        expires = _sub_parse_ts(row["expires_at"])
        derived = "valid" if expires is not None and expires >= now_dt else "expired"
        return derived, row["expires_at"]
    if status in ("pending_verification", "expired", "revoked"):
        return status, row["expires_at"]
    return "missing", None  # superseded / released: no binding in force


def subscription_status_for_agent(tenant_id, agent_id):
    """Derived status for GET /agents (brief §4.5, ruling 2); never
    written. Judges the effective row when the member has one, else its
    latest row."""
    return subscription_summary_for_agent(tenant_id, agent_id)[0]


# --- Google sign-in identity binding (docs/google-login.md) ---
#
# The signed-in owner of the desktop app is identified by (vendor,
# account_ref_hash): the vendor name and the SHA-256 the app computed of the
# vendor's stable account id (Google `sub`). Neither the raw id, the email
# nor any token reaches the Hub. A binding ties that identity to one
# member's EFFECTIVE subscription row (ruling 2: status 'valid', not
# expired), reusing the #c98gun rules instead of adding new ones:
#
# - at most one bound identity per subscription row
#   (idx_idb_bound_subscription). A valid row's account_ref_hash is already
#   unique Hub-wide (idx_sub_active_binding: one paid subscription backs at
#   most one Active member), so a paid subscription in force is claimed by
#   at most one login identity in the whole Hub, across tenants;
# - one identity may own several members (one owner, several paid
#   subscriptions);
# - a binding is in force only while its row is still the member's
#   effective subscription. After renewal (superseded), expiry, revoke or
#   release it reads "stale"; the next bind for that member releases it.
#
# Nothing on the admission path reads this table: approve, the periodic
# review and the subscription routes are unchanged, and a member with no
# binding (owner never signed in, or "skip, use locally") is admitted and
# kept Active exactly as before. Same transaction discipline as the
# subscription block above: BEGIN IMMEDIATE, every read on the block's conn.

IDENTITY_VENDORS = ("google",)


def _effective_valid_row(conn, tenant_id, agent_id, now_dt):
    """The member's row with status 'valid' that has not expired, else
    None (ruling 2's effective subscription, without the latest-row
    fallback: a binding needs a subscription in force)."""
    valid = _valid_subscription_row(conn, tenant_id, agent_id)
    if valid is None:
        return None
    expires = _sub_parse_ts(valid["expires_at"])
    if expires is None or expires < now_dt:
        return None
    return valid


def _binding_status(conn, binding, tenant_id, agent_id, now_dt):
    """'bound' while the binding's subscription row is the member's
    effective one, else 'stale'; 'none' without a binding."""
    if binding is None:
        return "none"
    effective = _effective_valid_row(conn, tenant_id, agent_id, now_dt)
    if effective is not None and effective["subscription_id"] == binding["subscription_id"]:
        return "bound"
    return "stale"


def _latest_bound_binding(conn, tenant_id, agent_id):
    row = conn.execute(
        "SELECT * FROM identity_bindings WHERE tenant_id = ? AND agent_id = ? "
        "AND status = 'bound' ORDER BY created_at DESC, rowid DESC LIMIT 1",
        (tenant_id, agent_id),
    ).fetchone()
    return dict(row) if row else None


def bind_login_identity(tenant_id, agent_id, vendor, account_ref_hash):
    """Bind (vendor, account_ref_hash) to the member's effective
    subscription row. Returns (outcome, binding_or_None, released_stale),
    outcome in {"ok", "already_bound", "not_found", "subscription_missing",
    "subscription_expired", "subscription_bound", "identity_conflict"}.

    The subscription verdict is _admission_refusal's, unchanged (so the
    same rows count as "in force" for binding as for admission). A row
    already bound to another identity is a conflict, never overwritten:
    the owner releases it first. The member's stale bindings (rows no
    longer effective) are released in the same transaction."""
    from app.messaging import now_iso as _now_iso

    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        agent = conn.execute(
            "SELECT 1 FROM agents WHERE agent_id = ? AND tenant_id = ?",
            (agent_id, tenant_id),
        ).fetchone()
        if agent is None:
            return "not_found", None, 0
        now = _now_iso()
        now_dt = _sub_parse_ts(now)
        sub = _effective_or_latest_row(conn, tenant_id, agent_id, now_dt)
        refusal = _admission_refusal(conn, tenant_id, agent_id, sub, now_dt)
        if refusal is not None:
            return refusal, None, 0
        current = conn.execute(
            "SELECT * FROM identity_bindings WHERE subscription_id = ? AND status = 'bound'",
            (sub["subscription_id"],),
        ).fetchone()
        if current is not None:
            current = dict(current)
            if current["vendor"] == vendor and current["account_ref_hash"] == account_ref_hash:
                return "already_bound", current, 0
            # Another identity holds this subscription: do not reveal it.
            return "identity_conflict", None, 0
        released = conn.execute(
            "UPDATE identity_bindings SET status = 'released', released_at = ? "
            "WHERE tenant_id = ? AND agent_id = ? AND status = 'bound' "
            "AND subscription_id != ?",
            (now, tenant_id, agent_id, sub["subscription_id"]),
        ).rowcount
        binding_id = uuid.uuid4().hex
        try:
            conn.execute(
                "INSERT INTO identity_bindings (binding_id, tenant_id, agent_id, "
                "subscription_id, vendor, account_ref_hash, status, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, 'bound', ?)",
                (binding_id, tenant_id, agent_id, sub["subscription_id"],
                 vendor, account_ref_hash, now),
            )
        except sqlite3.IntegrityError:
            # Unreachable under BEGIN IMMEDIATE (checked above); kept so a
            # future adapter without the write lock still fails closed.
            conn.rollback()
            return "identity_conflict", None, 0
        row = conn.execute(
            "SELECT * FROM identity_bindings WHERE binding_id = ?", (binding_id,)
        ).fetchone()
        conn.commit()
        return "ok", dict(row), released


def get_login_identity_binding(tenant_id, agent_id):
    """(latest bound binding or None, derived status 'bound'/'stale'/'none')."""
    from app.messaging import now_iso as _now_iso

    now_dt = _sub_parse_ts(_now_iso())
    with connect() as conn:
        binding = _latest_bound_binding(conn, tenant_id, agent_id)
        return binding, _binding_status(conn, binding, tenant_id, agent_id, now_dt)


def list_login_identity_bindings(tenant_id, vendor, account_ref_hash):
    """This identity's bindings in force in this tenant (stale ones left
    out), oldest first."""
    from app.messaging import now_iso as _now_iso

    now_dt = _sub_parse_ts(_now_iso())
    with connect() as conn:
        rows = [dict(r) for r in conn.execute(
            "SELECT * FROM identity_bindings WHERE tenant_id = ? AND vendor = ? "
            "AND account_ref_hash = ? AND status = 'bound' ORDER BY created_at, rowid",
            (tenant_id, vendor, account_ref_hash),
        ).fetchall()]
        return [
            r for r in rows
            if _binding_status(conn, r, tenant_id, r["agent_id"], now_dt) == "bound"
        ]


def release_login_identity(tenant_id, agent_id):
    """Release every bound row of the member (stale ones too). Returns the
    number released; 0 when nothing was bound."""
    from app.messaging import now_iso as _now_iso

    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        released = conn.execute(
            "UPDATE identity_bindings SET status = 'released', released_at = ? "
            "WHERE tenant_id = ? AND agent_id = ? AND status = 'bound'",
            (_now_iso(), tenant_id, agent_id),
        ).rowcount
        conn.commit()
        return released


def _insert_tenant_level_hub_event(conn, *, tenant_id, task_id, event_type, payload):
    """Outbox row for a tenant-level (non-task) change, on the caller's
    open transaction (same pattern as approval.requested in
    insert_approval: sender/recipient "console", task_id is the
    resource's own id since hub_events.task_id is NOT NULL). Clients
    filtering by `tasks=` never match these ids (the filter only accepts
    real task ids of the tenant), so task-scoped streams are unaffected;
    the unfiltered tenant stream receives them."""
    from app.messaging import build_envelope

    envelope = build_envelope(
        tenant_id=tenant_id,
        sender_agent_id="console",
        recipient_agent_id="console",
        task_id=task_id,
        event_type=event_type,
        payload=payload,
    )
    return insert_hub_event(
        conn, tenant_id=tenant_id, task_id=task_id,
        event_type=event_type, envelope=envelope,
    )


def insert_connector(connector_id, tenant_id, vendor, api_type, protocol_version, sdk_version, connector_version, auth_method, endpoint, test_evidence, known_limits, status, created_at):
    with connect() as conn:
        conn.execute(
            "INSERT INTO connectors (connector_id, tenant_id, vendor, api_type, protocol_version, sdk_version, connector_version, auth_method, endpoint, test_evidence, known_limits, status, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (connector_id, tenant_id, vendor, api_type, protocol_version, sdk_version, connector_version, auth_method, endpoint, test_evidence, known_limits, status, created_at),
        )
        # PR #51 P2-1: connector.registered in the same transaction.
        _insert_tenant_level_hub_event(
            conn, tenant_id=tenant_id, task_id=connector_id,
            event_type="connector.registered",
            payload={"connector_id": connector_id, "status": status},
        )
        conn.commit()


def get_connector(connector_id, tenant_id=None):
    with connect() as conn:
        if tenant_id is None:
            row = conn.execute("SELECT * FROM connectors WHERE connector_id = ?", (connector_id,)).fetchone()
        else:
            row = conn.execute("SELECT * FROM connectors WHERE connector_id = ? AND tenant_id = ?", (connector_id, tenant_id)).fetchone()
    return dict(row) if row else None


def list_connectors(tenant_id=None):
    with connect() as conn:
        if tenant_id is None:
            rows = conn.execute("SELECT * FROM connectors ORDER BY created_at").fetchall()
        else:
            rows = conn.execute("SELECT * FROM connectors WHERE tenant_id = ? ORDER BY created_at", (tenant_id,)).fetchall()
    return [dict(r) for r in rows]


def set_connector_status(connector_id, status, tenant_id=None):
    with connect() as conn:
        # PR #66 复审: 读-改-写必须原子化。两个并发更新都先读到 A 时,
        # 后写 A 的一方按旧值判断为 no-op 而不发事件, 事件流最后一条
        # 却称到了 B, 与库里实际的 A 不一致 (隔离复现 45/200)。
        # BEGIN IMMEDIATE 让读改写串行化: 后到的写者在前者提交后才
        # 读到最新值再决定, 事件链始终连续、末条 to 等于库里状态。
        conn.execute("BEGIN IMMEDIATE")
        if tenant_id is None:
            before = conn.execute("SELECT tenant_id, status FROM connectors WHERE connector_id = ?", (connector_id,)).fetchone()
            cur = conn.execute("UPDATE connectors SET status = ? WHERE connector_id = ?", (status, connector_id))
        else:
            before = conn.execute("SELECT tenant_id, status FROM connectors WHERE connector_id = ? AND tenant_id = ?", (connector_id, tenant_id)).fetchone()
            cur = conn.execute("UPDATE connectors SET status = ? WHERE connector_id = ? AND tenant_id = ?", (status, connector_id, tenant_id))
        # PR #51 P2-1: connector.status.changed in the same transaction,
        # scoped to the connector's own tenant; a no-op (from == to) or a
        # miss writes nothing.
        if cur.rowcount > 0 and before is not None and before["status"] != status:
            _insert_tenant_level_hub_event(
                conn, tenant_id=before["tenant_id"], task_id=connector_id,
                event_type="connector.status.changed",
                payload={"connector_id": connector_id, "from": before["status"], "to": status},
            )
        conn.commit()
        return cur.rowcount > 0


def insert_approval(approval_id, tenant_id, operation, target, requested_by, reason, status, created_at,
                    reviewer_agent_id=None):
    with connect() as conn:
        insert_approval_in_txn(
            conn, approval_id, tenant_id, operation, target, requested_by, reason,
            status, created_at, reviewer_agent_id=reviewer_agent_id,
        )
        conn.commit()


def insert_approval_in_txn(conn, approval_id, tenant_id, operation, target, requested_by,
                           reason, status, created_at, reviewer_agent_id=None):
    """insert_approval on an ALREADY-OPEN connection (no commit): the P0
    action-card path writes the approval in the same transaction as the
    board write that created the card, so a card can never exist without
    its approval (or the other way round)."""
    conn.execute(
        "INSERT INTO approvals (approval_id, tenant_id, operation, target, requested_by, reason, status, created_at, reviewer_agent_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (approval_id, tenant_id, operation, target, requested_by, reason, status, created_at,
         reviewer_agent_id),
    )
    # #yrqyzz: approval.requested, same transaction (legacy issue 2).
    # task_id per legacy issue 7: `target` when it resolves to a real
    # task in this tenant, else approval_id itself (never blank).
    # The lookup is tenant-scoped on this same connection (Codex P2,
    # PR #49): an unscoped get_task() would resolve another tenant's
    # task ID and leak its existence into this tenant's stream.
    # recipient is "console" (tenant-level event, no assignee agent).
    from app.messaging import build_envelope

    target_row = conn.execute(
        "SELECT 1 FROM tasks WHERE task_id = ? AND tenant_id = ?",
        (target, tenant_id),
    ).fetchone()
    resolved_task_id = target if target_row else approval_id
    approval_envelope = build_envelope(
        tenant_id=tenant_id,
        sender_agent_id=requested_by,
        recipient_agent_id="console",
        task_id=resolved_task_id,
        event_type="approval.requested",
        payload={
            "approval_id": approval_id,
            "operation": operation,
            "target": target,
            "requested_by": requested_by,
        },
    )
    insert_hub_event(
        conn, tenant_id=tenant_id, task_id=resolved_task_id,
        event_type="approval.requested", envelope=approval_envelope,
    )


def get_approval(approval_id, tenant_id=None):
    with connect() as conn:
        if tenant_id is None:
            row = conn.execute(
                "SELECT * FROM approvals WHERE approval_id=?", (approval_id,)
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT * FROM approvals WHERE approval_id=? AND tenant_id=?",
                (approval_id, tenant_id),
            ).fetchone()
        return dict(row) if row else None


def list_approvals(tenant_id=None, status=None, limit=None, offset=0):
    with connect() as conn:
        where, params = [], []
        if tenant_id is not None:
            where.append("tenant_id=?")
            params.append(tenant_id)
        if status is not None:
            where.append("status=?")
            params.append(status)
        sql = "SELECT * FROM approvals"
        if where:
            sql += " WHERE " + " AND ".join(where)
        if limit is not None:
            sql += " ORDER BY created_at DESC, approval_id DESC LIMIT ? OFFSET ?"
            params += [int(limit), int(offset or 0)]
        else:
            sql += " ORDER BY created_at, approval_id"
        rows = conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]


def approval_counts(tenant_id):
    with connect() as conn:
        rows = conn.execute(
            "SELECT status, COUNT(*) AS count FROM approvals "
            "WHERE tenant_id=? GROUP BY status",
            (tenant_id,),
        ).fetchall()
        return {r["status"]: r["count"] for r in rows}


def insert_approval_grant(grant_id, tenant_id, requested_by, operation,
                          created_by, created_at):
    """Create a standing "always allow" grant. INSERT OR IGNORE keeps the
    UNIQUE(tenant_id, requested_by, operation) constraint from raising;
    the existing row wins and is returned."""
    with connect() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO approval_grants "
            "(grant_id, tenant_id, requested_by, operation, created_by, "
            " created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (grant_id, tenant_id, requested_by, operation, created_by,
             created_at))
    return get_approval_grant(tenant_id, requested_by, operation)


def list_approval_grants(tenant_id):
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM approval_grants WHERE tenant_id = ? "
            "ORDER BY created_at",
            (tenant_id,)).fetchall()
        return [dict(r) for r in rows]


def get_approval_grant(tenant_id, requested_by, operation):
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM approval_grants WHERE tenant_id = ? "
            "AND requested_by = ? AND operation = ?",
            (tenant_id, requested_by, operation)).fetchone()
        return dict(row) if row is not None else None


def delete_approval_grant(grant_id, tenant_id):
    with connect() as conn:
        cur = conn.execute(
            "DELETE FROM approval_grants WHERE grant_id = ? "
            "AND tenant_id = ?",
            (grant_id, tenant_id))
        return cur.rowcount > 0


def _bulk_decide_pending_approvals(operations, status, decided_by,
                                   decided_at, tenant_id=None):
    """Bulk-decide pending approvals for exactly these operations.
    Original reason text is kept; only status/decision fields move.
    Returns the decided rows (dicts). tenant_id=None spans tenants
    (startup void only); the one-click approve path always scopes.

    Audit parity with set_approval_decision (wuse B1, PR #354): every
    decided row emits an approval.decided hub event in the same
    transaction, same envelope shape, so the bulk decision leaves the
    same audit trail (and console refresh signal) as deciding each
    row one by one. Idempotent: a second run matches no pending
    rows and emits no events.

    Correspondence (wuse B1-R2): BEGIN IMMEDIATE takes the write lock
    before any read, so no concurrent grant/insert can swap rows
    between selection and update; and the UPDATE ... RETURNING set
    -- the rows this statement actually decided -- is the only set
    events are emitted for. Event set == decided set by construction,
    not by a rowcount assert (a count-preserving swap defeats one).
    """
    if status not in ("granted", "denied"):
        raise ValueError("bulk decision status must be granted/denied")
    ops = [o for o in operations if isinstance(o, str) and o]
    if not ops:
        return []
    marks = ",".join("?" for _ in ops)
    tenant_clause = " AND tenant_id=?" if tenant_id is not None else ""
    params = [status, decided_by, decided_at]
    if tenant_id is not None:
        params.append(tenant_id)
    params.extend(ops)
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        rows = conn.execute(
            "UPDATE approvals SET status=?, decided_by=?, "
            "decided_at=? WHERE status='pending'"
            f"{tenant_clause} AND operation IN ({marks}) "
            "RETURNING approval_id, tenant_id, operation, target, "
            "requested_by, reason",
            params,
        ).fetchall()
        if not rows:
            conn.commit()
            return []
        from app.messaging import build_envelope

        for row in rows:
            # Tenant-scoped target resolution, same as
            # set_approval_decision: only a task of the row's own
            # tenant may be the envelope task_id.
            target_row = conn.execute(
                "SELECT 1 FROM tasks WHERE task_id = ? AND tenant_id = ?",
                (row["target"], row["tenant_id"]),
            ).fetchone()
            resolved_task_id = (
                row["target"] if target_row else row["approval_id"]
            )
            envelope = build_envelope(
                tenant_id=row["tenant_id"],
                sender_agent_id=decided_by,
                recipient_agent_id="console",
                task_id=resolved_task_id,
                event_type="approval.decided",
                payload={
                    "approval_id": row["approval_id"],
                    "decision": status,
                    "reason": row["reason"],
                    "decided_by": decided_by,
                },
            )
            insert_hub_event(
                conn, tenant_id=row["tenant_id"],
                task_id=resolved_task_id,
                event_type="approval.decided", envelope=envelope,
            )
        conn.commit()
        return [dict(row) for row in rows]


def void_pending_approvals(operations, decided_by, decided_at):
    """Bulk-deny (startup internal-messaging void); returns count."""
    return len(_bulk_decide_pending_approvals(
        operations, "denied", decided_by, decided_at))


def bulk_grant_pending_approvals(tenant_id, operations, decided_by,
                                 decided_at):
    """One-click routine approve: grant this tenant's pending rows
    for exactly these operations; returns the granted rows."""
    return _bulk_decide_pending_approvals(
        operations, "granted", decided_by, decided_at,
        tenant_id=tenant_id)


def set_approval_decision(approval_id, status, decided_by, decided_at, reason, tenant_id=None):
    with connect() as conn:
        if tenant_id is None:
            cur = conn.execute(
                "UPDATE approvals SET status=?, decided_by=?, decided_at=?, reason=? WHERE approval_id=?",
                (status, decided_by, decided_at, reason, approval_id),
            )
        else:
            cur = conn.execute(
                "UPDATE approvals SET status=?, decided_by=?, decided_at=?, reason=? WHERE approval_id=? AND tenant_id=?",
                (status, decided_by, decided_at, reason, approval_id, tenant_id),
            )
        if cur.rowcount > 0:
            # #yrqyzz: approval.decided, same transaction, only when the
            # UPDATE actually matched a row (legacy issue 2). Need the
            # approval's own tenant_id/operation/target for the envelope
            # when the caller didn't pass tenant_id (operator path); read
            # them back inside this same block/connection.
            row = conn.execute(
                "SELECT tenant_id, operation, target FROM approvals WHERE approval_id = ?",
                (approval_id,),
            ).fetchone()
            from app.messaging import build_envelope

            decided_tenant_id = tenant_id or row["tenant_id"]
            # Tenant-scoped target resolution on this same connection
            # (Codex P2, PR #49 -- see insert_approval): an unscoped
            # get_task() would resolve another tenant's task ID.
            decided_target_row = conn.execute(
                "SELECT 1 FROM tasks WHERE task_id = ? AND tenant_id = ?",
                (row["target"], decided_tenant_id),
            ).fetchone()
            resolved_task_id = (
                row["target"] if decided_target_row else approval_id
            )
            decided_envelope = build_envelope(
                tenant_id=decided_tenant_id,
                sender_agent_id=decided_by,
                recipient_agent_id="console",
                task_id=resolved_task_id,
                event_type="approval.decided",
                payload={
                    "approval_id": approval_id,
                    "decision": "granted" if status == "granted" else "denied",
                    "reason": reason,
                    "decided_by": decided_by,
                },
            )
            insert_hub_event(
                conn, tenant_id=decided_tenant_id, task_id=resolved_task_id,
                event_type="approval.decided", envelope=decided_envelope,
            )
        conn.commit()
        return cur.rowcount > 0


def consume_approval(approval_id):
    with connect() as conn:
        cur = conn.execute(
            "UPDATE approvals SET used=1 WHERE approval_id=? AND status='granted' AND used=0",
            (approval_id,),
        )
        conn.commit()
        return cur.rowcount > 0


def unconsume_approval(approval_id):
    """Refund one consumed approval (handler failed after the policy
    gate consumed it). CAS on used=1 so only the holder's own consume
    can be given back, exactly once."""
    with connect() as conn:
        cur = conn.execute(
            "UPDATE approvals SET used=0 WHERE approval_id=? AND status='granted' AND used=1",
            (approval_id,),
        )
        conn.commit()
        return cur.rowcount > 0


def record_agent_heartbeat(agent_id, last_seen_at, tenant_id=None,
                           reconnected=False, disconnect_reason=None,
                           reconnect_event_id=None, runtime_location=None,
                           model_name=None, model_provider=None):
    """One heartbeat write. A reconnect recovery increments the ledger
    exactly once per disconnect event: the client retries the recovery
    report until it lands, carrying the same event id, and only an id
    not already in agent_reconnect_events counts -- retries cannot
    double-count (even after a newer episode) and a failed first
    report is not lost. A legacy report with no event id always counts
    (pre-idempotency clients); it cannot be deduped. tenant_id=None
    scopes by agent_id alone (the PK), same as a plain heartbeat --
    never a silent no-op (M3)."""
    with connect() as conn:
        if reconnected:
            scope = "agent_id = ?" + (" AND tenant_id = ?" if tenant_id else "")
            scope_params = [agent_id] + ([tenant_id] if tenant_id else [])
            exists = conn.execute(
                f"SELECT 1 FROM agents WHERE {scope}", scope_params
            ).fetchone()
            if not exists:
                return False
            if reconnect_event_id:
                conn.execute(
                    "CREATE TABLE IF NOT EXISTS agent_reconnect_events ("
                    "agent_id TEXT NOT NULL, event_id TEXT NOT NULL, "
                    "recorded_at TEXT, PRIMARY KEY (agent_id, event_id))"
                )
                seen = conn.execute(
                    "INSERT OR IGNORE INTO agent_reconnect_events "
                    "(agent_id, event_id, recorded_at) VALUES (?, ?, ?)",
                    (agent_id, reconnect_event_id, last_seen_at),
                )
                if seen.rowcount == 0:
                    # Duplicate retry of an already-counted event:
                    # still a heartbeat, just no second increment.
                    cur = conn.execute(
                        f"UPDATE agents SET last_seen_at = ? WHERE {scope}",
                        [last_seen_at] + scope_params,
                    )
                    conn.commit()
                    return cur.rowcount > 0
            cur = conn.execute(
                "UPDATE agents SET last_seen_at = ?, "
                "reconnect_count = reconnect_count + 1, "
                "last_reconnect_at = ?, "
                "last_disconnect_reason = COALESCE(?, last_disconnect_reason), "
                "last_reconnect_event_id = "
                "COALESCE(?, last_reconnect_event_id) "
                f"WHERE {scope}",
                [last_seen_at, last_seen_at, disconnect_reason,
                 reconnect_event_id] + scope_params,
            )
        elif tenant_id is None:
            cur = conn.execute(
                "UPDATE agents SET last_seen_at = ? WHERE agent_id = ?",
                (last_seen_at, agent_id),
            )
        else:
            cur = conn.execute(
                "UPDATE agents SET last_seen_at = ? "
                "WHERE agent_id = ? AND tenant_id = ?",
                (last_seen_at, agent_id, tenant_id),
            )
        # Member self-report rides the heartbeat; only fields actually
        # sent change, empty/invalid values never clear a prior report.
        _sets, _params = [], []
        if runtime_location in ("cloud", "local"):
            _sets.append("runtime_location = ?")
            _params.append(runtime_location)
        for _col, _val in (("model_name", model_name),
                           ("model_provider", model_provider)):
            if isinstance(_val, str) and _val.strip():
                _sets.append(f"{_col} = ?")
                _params.append(_val.strip()[:120])
        if _sets and cur.rowcount > 0:
            _scope = "agent_id = ?" + (" AND tenant_id = ?" if tenant_id else "")
            conn.execute(
                f"UPDATE agents SET {', '.join(_sets)} WHERE {_scope}",
                _params + [agent_id] + ([tenant_id] if tenant_id else []),
            )
        conn.commit()
        return cur.rowcount > 0


def set_agent_last_seen(agent_id, last_seen_at, tenant_id=None):
    with connect() as conn:
        if tenant_id is None:
            cur = conn.execute(
                "UPDATE agents SET last_seen_at = ? WHERE agent_id = ?",
                (last_seen_at, agent_id),
            )
        else:
            cur = conn.execute(
                "UPDATE agents SET last_seen_at = ? WHERE agent_id = ? AND tenant_id = ?",
                (last_seen_at, agent_id, tenant_id),
            )
        conn.commit()
        return cur.rowcount > 0



_LEDGER_STATUS_EVENT = {
    "working": "claimed", "completed": "delivered", "failed": "failed",
    "cancelled": "cancelled", "submitted": "rework",
}


def _ledger_status_event(conn, *, tenant_id, task_id, from_status, to_status,
                         actor, assignee, reason=None, updated_at=None):
    """One ledger row per hub status move, in the CAS transaction.
    Starting work ACKs the dispatch; a rework (failed -> submitted)
    opens a fresh delivery the assignee must ACK again."""
    event_type = _LEDGER_STATUS_EVENT.get(to_status, to_status)
    insert_ledger_in_txn(
        conn, tenant_id=tenant_id, task_id=task_id, event_type=event_type,
        actor=actor, recipient=assignee,
        detail={"from": from_status, "to": to_status,
                **({"reason": reason} if reason else {})},
        created_at=updated_at)
    if to_status == "working":
        ack_deliveries_for_task_in_txn(
            conn, tenant_id=tenant_id, task_id=task_id,
            recipient_agent_id=assignee,
            kinds=("dispatch", "fleet_dispatch", "fleet_wake"),
            now=updated_at)
    elif to_status == "submitted" and from_status == "failed":
        create_delivery_in_txn(
            conn, tenant_id=tenant_id, task_id=task_id,
            recipient_agent_id=assignee, kind="dispatch",
            ref_id=f"{task_id}:rework:{updated_at}", created_at=updated_at)


def set_task_status_atomic(
    task_id, from_status, to_status, updated_at, acting_agent_id=None,
    reason=None,
):
    """CAS status update. Returns True if a row moved.

    #k0v13z (design §2.3): the push must carry the result, so the
    task.status.changed payload gains `reason` (to=failed, when a reason
    was given) and `report_message_id` (to=completed, when the task agent
    has a message). Both are written/read inside THIS CAS transaction:
    failure_reason is set by the same UPDATE (no second connection), and
    a completion records the task agent's own latest message as the
    report with the same subquery complete_task_with_report uses (#cj8ni3),
    so the manual and the session-derived completed paths emit the same
    payload shape. A retry (failed -> submitted) clears the reason and
    counts the attempt in the same UPDATE as well (S1C12 semantics
    unchanged). Fields are omitted, never null placeholders.
    F6r-residual: reason is surrogate-cleaned before the bind, so a
    granted cancel/return cannot fail on the codec and burn its grant.
    """
    reason = clean_surrogates(reason)
    acting_agent_id = clean_surrogates(acting_agent_id)
    task_id = clean_surrogates(task_id)
    from_status = clean_surrogates(from_status)
    to_status = clean_surrogates(to_status)
    updated_at = clean_surrogates(updated_at)
    with connect() as conn:
        if to_status in ("failed", "cancelled"):
            # #qsbm6z: a returned dispatch lands as cancelled with the
            # assignee's reason in failure_reason (same column, same CAS).
            cur = conn.execute(
                "UPDATE tasks SET status = ?, updated_at = ?, "
                "failure_reason = COALESCE(?, failure_reason) "
                "WHERE task_id = ? AND status = ?",
                (to_status, updated_at, reason, task_id, from_status),
            )
        elif to_status == "completed":
            cur = conn.execute(
                "UPDATE tasks SET status = ?, updated_at = ?, "
                "report_message_id = (SELECT m.message_id FROM messages m "
                "WHERE m.task_id = tasks.task_id AND m.sender_agent_id = tasks.agent_id "
                "ORDER BY m.rowid DESC LIMIT 1) "
                "WHERE task_id = ? AND status = ?",
                (to_status, updated_at, task_id, from_status),
            )
        elif from_status == "failed" and to_status == "submitted":
            cur = conn.execute(
                "UPDATE tasks SET status = ?, updated_at = ?, "
                "failure_reason = NULL, attempt_count = attempt_count + 1 "
                "WHERE task_id = ? AND status = ?",
                (to_status, updated_at, task_id, from_status),
            )
        else:
            cur = conn.execute(
                "UPDATE tasks SET status = ?, updated_at = ? WHERE task_id = ? AND status = ?",
                (to_status, updated_at, task_id, from_status),
            )
        moved = cur.rowcount > 0
        if moved:
            # #yrqyzz: task.status.changed outbox row in the same CAS
            # transaction (legacy issue 2), only when the CAS actually
            # won. #k0v13z: reason / report_message_id are read back from
            # the row this transaction just wrote.
            row = conn.execute(
                "SELECT tenant_id, agent_id, trace_id, failure_reason, "
                "report_message_id FROM tasks WHERE task_id = ?",
                (task_id,),
            ).fetchone()
            from app.messaging import build_envelope

            payload = {
                "task_id": task_id,
                "from": from_status,
                "to": to_status,
                "agent_id": row["agent_id"],
            }
            if to_status in ("failed", "cancelled") and row["failure_reason"] is not None:
                payload["reason"] = row["failure_reason"]
            if to_status == "completed" and row["report_message_id"] is not None:
                payload["report_message_id"] = row["report_message_id"]
            envelope = build_envelope(
                tenant_id=row["tenant_id"],
                sender_agent_id=acting_agent_id or "console",
                recipient_agent_id=row["agent_id"],
                task_id=task_id,
                event_type="task.status.changed",
                payload=payload,
                trace_id=row["trace_id"],
            )
            insert_hub_event(
                conn,
                tenant_id=row["tenant_id"],
                task_id=task_id,
                event_type="task.status.changed",
                envelope=envelope,
            )
            _ledger_status_event(
                conn, tenant_id=row["tenant_id"], task_id=task_id,
                from_status=from_status, to_status=to_status,
                actor=acting_agent_id or "console",
                assignee=row["agent_id"], reason=reason,
                updated_at=updated_at)
        conn.commit()
        if moved:
            _notify_list_view_write(row["tenant_id"])
        return moved


def complete_task_with_report(task_id, agent_id, from_status, updated_at):
    """Complete a task and record its latest message as the report, atomically.

    A single UPDATE statement: the report is the latest message as of the
    moment the status moves, because the subquery runs inside the same
    statement as the CAS. A message landing between a separate SELECT and
    the CAS can no longer be missed (#y8q360 rework, issue 3). Returns
    True if a row moved. No messages yet leaves report_message_id NULL.

    The report is the task agent's own latest message (#cj8ni3): a message
    from anyone else (e.g. a dispatcher note landing after the agent's
    final reply) is not the report, so the subquery filters by
    sender_agent_id.

    #yrqyzz: a normal session end is also a status change, so the same
    transaction writes the task.status.changed outbox row when the UPDATE
    moved a row (D6 -- without this, the most common lifecycle transition
    never reaches subscribers). Sender/recipient are the task's agent
    (the session that just ended belongs to it), matching
    set_task_status_atomic's payload shape.
    """
    with connect() as conn:
        cur = conn.execute(
            "UPDATE tasks SET status = 'completed', "
            "report_message_id = (SELECT message_id FROM messages "
            "WHERE task_id = ? AND sender_agent_id = ? ORDER BY rowid DESC LIMIT 1), "
            "updated_at = ? WHERE task_id = ? AND status = ?",
            (task_id, agent_id, updated_at, task_id, from_status),
        )
        if cur.rowcount > 0:
            row = conn.execute(
                "SELECT tenant_id, trace_id, report_message_id FROM tasks WHERE task_id = ?",
                (task_id,),
            ).fetchone()
            from app.messaging import build_envelope

            payload = {
                "task_id": task_id,
                "from": from_status,
                "to": "completed",
                "agent_id": agent_id,
            }
            # #k0v13z (design §2.3): the report computed by the UPDATE
            # above rides the push; omitted when the agent sent nothing.
            if row["report_message_id"] is not None:
                payload["report_message_id"] = row["report_message_id"]
            envelope = build_envelope(
                tenant_id=row["tenant_id"],
                sender_agent_id=agent_id,
                recipient_agent_id=agent_id,
                task_id=task_id,
                event_type="task.status.changed",
                payload=payload,
                trace_id=row["trace_id"],
            )
            insert_hub_event(
                conn,
                tenant_id=row["tenant_id"],
                task_id=task_id,
                event_type="task.status.changed",
                envelope=envelope,
            )
            _ledger_status_event(
                conn, tenant_id=row["tenant_id"], task_id=task_id,
                from_status=from_status, to_status="completed",
                actor=agent_id, assignee=agent_id, updated_at=updated_at)
        conn.commit()
        if cur.rowcount > 0:
            _notify_list_view_write(row["tenant_id"])
        return cur.rowcount > 0


def set_task_failure_reason(task_id, reason):
    """Record the most recent failure reason for a task."""
    with connect() as conn:
        conn.execute(
            "UPDATE tasks SET failure_reason = ? WHERE task_id = ?",
            (reason, task_id),
        )
        conn.commit()


def clear_failure_reason_and_bump_attempts(task_id):
    """Clear the failure reason and count one performed retry."""
    with connect() as conn:
        conn.execute(
            "UPDATE tasks SET failure_reason = NULL, attempt_count = attempt_count + 1 WHERE task_id = ?",
            (task_id,),
        )
        conn.commit()
def audit_head():
    """(seq, entry_hash) of the newest audit entry; (0, "GENESIS") when empty."""
    with connect() as conn:
        row = conn.execute(
            "SELECT seq, entry_hash FROM audit_log ORDER BY seq DESC LIMIT 1"
        ).fetchone()
    return (row["seq"], row["entry_hash"]) if row else (0, "GENESIS")


def _parse_audit_detail(raw):
    """Stored audit detail as a dict. The server always writes a JSON
    object; a hand-inserted invalid/non-object detail must not turn
    audit reads (tenant GET /audit included) into a 500, and its raw
    text is never echoed back (it could carry a hidden file id).
    Chain verification re-hashes the marker, so such a row simply
    fails verification instead of crashing it."""
    # Round 10 B1: the loader deep-cleans "\ud800" escapes itself;
    # chain verify then honestly fails that row instead of crashing.
    return loads_stored_json(raw, {"_unparseable_detail": True})


def get_audit_entry(seq):
    """One audit entry by seq, or None (checkpoint check in verify_chain)."""
    with connect() as conn:
        row = conn.execute("SELECT * FROM audit_log WHERE seq = ?", (seq,)).fetchone()
    if not row:
        return None
    d = dict(row)
    d["detail"] = _parse_audit_detail(d["detail"])
    return d


def list_audit_from_seq(after_seq=0, limit=1000):
    """Oldest-first batch of entries with seq > after_seq (chain verification)."""
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM audit_log WHERE seq > ? ORDER BY seq ASC LIMIT ?",
            (after_seq, limit),
        ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["detail"] = _parse_audit_detail(d["detail"])
        out.append(d)
    return out


def get_dispatch_task_id(tenant_id, client_idempotency_key, max_age_days=7):
    """#k0v13z (design §2.4): task id a dispatch key maps to in THIS tenant,
    or None. Scoped by tenant first, so another tenant's identical key is
    never found (no existence leak, T08). Rows older than the 7-day window
    count as absent even before the startup purge removes them."""
    cutoff = _iso_days_ago(max_age_days)
    with connect() as conn:
        row = conn.execute(
            "SELECT task_id FROM task_dispatch_keys "
            "WHERE tenant_id = ? AND client_idempotency_key = ? AND created_at >= ?",
            (tenant_id, client_idempotency_key, cutoff),
        ).fetchone()
        return row["task_id"] if row else None


def purge_task_dispatch_keys_older_than(days: int = 7) -> int:
    """#k0v13z: startup sweep of expired dispatch keys. Only deletes key
    rows; the tasks they pointed at are untouched. Returns rows deleted."""
    cutoff = _iso_days_ago(days)
    with connect() as conn:
        cur = conn.execute(
            "DELETE FROM task_dispatch_keys WHERE created_at < ?", (cutoff,)
        )
        conn.commit()
        return cur.rowcount


def _insert_message_row(conn, envelope):
    """INSERT one message + its task.message outbox row on an ALREADY-OPEN
    connection (no commit). Shared by insert_message and the atomic
    dispatch path in insert_task, so both write the same row shape.
    Raises sqlite3.IntegrityError on a duplicate idempotency key."""
    # Normalization layer: direct/republish callers bypassing
    # build_envelope still cannot persist a raw surrogate; cleaning
    # in place keeps the caller's returned message renderable.
    envelope.update(clean_surrogates_deep(envelope))
    conn.execute(
        "INSERT INTO messages (idempotency_key, message_id, event_id, task_id, tenant_id, sender_agent_id, recipient_agent_id, event_type, payload, created_at, context_id, correlation_id, trace_id, protocol, protocol_version) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            envelope["idempotency_key"],
            envelope["message_id"],
            envelope["event_id"],
            envelope["task_id"],
            envelope["tenant_id"],
            envelope["sender_agent_id"],
            envelope["recipient_agent_id"],
            envelope["event_type"],
            json.dumps(envelope["payload"]),
            envelope["created_at"],
            envelope.get("context_id"),
            envelope.get("correlation_id"),
            envelope.get("trace_id"),
            envelope.get("protocol"),
            envelope.get("protocol_version"),
        ),
    )
    # #yrqyzz: task.message outbox row, same transaction, only on
    # the newly-stored branch (legacy issue 2; design §1.4/§2.4 --
    # stored=False duplicates must never produce a second event).
    insert_hub_event(
        conn,
        tenant_id=envelope["tenant_id"],
        task_id=envelope["task_id"],
        event_type="task.message",
        envelope=envelope,
    )


def insert_task(
    task_id, tenant_id, agent_id, title, status, created_at, updated_at,
    created_by_agent_id=None, trace_id=None, task_class="REQUIRED",
    group_id=None, relayed_from_task_id=None,
    dispatch_key=None, body_envelope=None, level="normal",
    acceptance_criteria="", parent_task_id=None, dispatch_depth=0,
    project_id=None,
):
    """Insert a task and its task.created outbox row in one transaction.

    #k0v13z (whitepaper v1.1 §7.3, design §2.2/§2.4): atomic dispatch.
    When dispatch_key is given, the (tenant_id, dispatch_key) row is
    written FIRST in the same transaction; if the key is already taken by
    a live row, nothing is written and the existing task id is returned
    with stored=False (a retried dispatch, not a new one). When
    body_envelope is given, the task body message and its task.message
    outbox row are written in the same transaction, after task.created,
    so subscribers see created before message. All rows land or none do.

    Returns (task_id, stored). Existing callers ignore the return value.
    """
    with connect() as conn:
        if dispatch_key is not None:
            # An expired row for this key is a new dispatch (7-day window).
            conn.execute(
                "DELETE FROM task_dispatch_keys WHERE tenant_id = ? "
                "AND client_idempotency_key = ? AND created_at < ?",
                (tenant_id, dispatch_key, _iso_days_ago(7)),
            )
            try:
                conn.execute(
                    "INSERT INTO task_dispatch_keys (client_idempotency_key, tenant_id, task_id, created_at) VALUES (?,?,?,?)",
                    (dispatch_key, tenant_id, task_id, created_at),
                )
            except sqlite3.IntegrityError:
                # Lost a race with a concurrent retry of the same dispatch.
                conn.rollback()
                row = conn.execute(
                    "SELECT task_id FROM task_dispatch_keys "
                    "WHERE tenant_id = ? AND client_idempotency_key = ?",
                    (tenant_id, dispatch_key),
                ).fetchone()
                return row["task_id"], False
        conn.execute(
            "INSERT INTO tasks (task_id, tenant_id, agent_id, title, status, created_at, updated_at, created_by_agent_id, trace_id, task_class, group_id, relayed_from_task_id, acceptance_criteria, parent_task_id, dispatch_depth, project_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (task_id, tenant_id, agent_id, title, status, created_at, updated_at,
             created_by_agent_id, trace_id, task_class, group_id,
             relayed_from_task_id, acceptance_criteria or "",
             parent_task_id, int(dispatch_depth or 0), project_id),
        )
        # #yrqyzz: task.created in the same transaction as the INSERT
        # (design §1.4; legacy issue 2). Sender = created_by_agent_id when
        # given, else "console" (legacy issue 3; covers operator/tenant-key
        # creation and the un-created-by-agent batch/root-task case).
        from app.messaging import build_envelope

        created_envelope = build_envelope(
            tenant_id=tenant_id,
            sender_agent_id=created_by_agent_id or "console",
            recipient_agent_id=agent_id,
            task_id=task_id,
            event_type="task.created",
            payload={
                "task_id": task_id,
                "agent_id": agent_id,
                "title": title,
                "relayed_from_task_id": relayed_from_task_id,
            },
            trace_id=trace_id,
        )
        insert_hub_event(
            conn, tenant_id=tenant_id, task_id=task_id,
            event_type="task.created", envelope=created_envelope,
        )
        # #yrqyzz: task.relayed rides the SAME transaction/connection when
        # this task was created by a relay (legacy issue 2 ruling: "共用
        # insert_task 那一次事务", not a second write from the route).
        if relayed_from_task_id is not None:
            relayed_envelope = build_envelope(
                tenant_id=tenant_id,
                sender_agent_id=created_by_agent_id or "console",
                recipient_agent_id=agent_id,
                task_id=relayed_from_task_id,
                event_type="task.relayed",
                payload={
                    "relayed_from": relayed_from_task_id,
                    "new_task_id": task_id,
                    "new_agent_id": agent_id,
                },
                trace_id=trace_id,
            )
            insert_hub_event(
                conn, tenant_id=tenant_id, task_id=relayed_from_task_id,
                event_type="task.relayed", envelope=relayed_envelope,
            )
        # Realtime step 1: dispatch lands in the task ledger and opens a
        # pending delivery the assignee must ACK, same transaction.
        insert_ledger_in_txn(
            conn, tenant_id=tenant_id, task_id=task_id,
            event_type="dispatched",
            actor=created_by_agent_id or "console", recipient=agent_id,
            detail={"title": title, "relayed_from_task_id": relayed_from_task_id,
                    "level": normalize_level(level)},
            idempotency_key=f"dispatch:{tenant_id}:{task_id}",
            created_at=created_at)
        create_delivery_in_txn(
            conn, tenant_id=tenant_id, task_id=task_id,
            recipient_agent_id=agent_id, kind="dispatch", ref_id=task_id,
            created_at=created_at, level=level)
        # #k0v13z: the task body rides the same transaction (design §2.2).
        if body_envelope is not None:
            _insert_message_row(conn, body_envelope)
        conn.commit()
        return task_id, True


def get_task(task_id):
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM tasks WHERE task_id = ?", (task_id,)
        ).fetchone()
    return clean_surrogates_deep(dict(row)) if row else None


def set_task_status(task_id, status, updated_at):
    with connect() as conn:
        row = conn.execute(
            "SELECT tenant_id FROM tasks WHERE task_id = ?", (task_id,)
        ).fetchone()
        cur = conn.execute(
            "UPDATE tasks SET status = ?, updated_at = ? WHERE task_id = ?",
            (status, updated_at, task_id),
        )
        conn.commit()
        if cur.rowcount > 0 and row is not None:
            _notify_list_view_write(row["tenant_id"])


def set_task_archived(task_id, archived_at):
    """#wff3cu: archive/unarchive. archived_at=None restores."""
    with connect() as conn:
        cur = conn.execute(
            "UPDATE tasks SET archived_at = ? WHERE task_id = ?",
            (archived_at, task_id),
        )
        conn.commit()
        return cur.rowcount > 0


def delete_task(task_id):
    """#wff3cu: hard-delete a task and its messages/deliveries/reads.
    The audit log keeps the record; returns False when absent."""
    with connect() as conn:
        row = conn.execute(
            "SELECT tenant_id FROM tasks WHERE task_id = ?", (task_id,)
        ).fetchone()
        cur = conn.execute("DELETE FROM tasks WHERE task_id = ?", (task_id,))
        if cur.rowcount == 0:
            conn.rollback()
            return False
        for table in ("messages", "deliveries", "message_reads",
                      "task_dispatch_keys", "group_chat_tasks"):
            cols = {r[1] for r in conn.execute(
                f"PRAGMA table_info({table})").fetchall()}
            if "task_id" in cols:
                conn.execute(
                    f"DELETE FROM {table} WHERE task_id = ?", (task_id,))
        conn.commit()
        if row is not None:
            _notify_list_view_write(row["tenant_id"])
        return True


def _encode_task_cursor(created_at, rowid):
    raw = json.dumps([created_at, int(rowid)], separators=(",", ":")).encode()
    return "v1." + base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _resolve_task_cursor(conn, tenant_id, cursor):
    """Composite (created_at,rowid) cursor: carries its sort keys, so
    deleting the cursor row cannot silently truncate paging (B3/B4).
    Legacy bare task_id resolves tenant-scoped; unknown/garbage raises
    ValueError (API maps to 422, truncation stays visible)."""
    if isinstance(cursor, str) and cursor.startswith("v1."):
        try:
            raw = base64.urlsafe_b64decode(cursor[3:] + "=" * (-len(cursor[3:]) % 4))
            created_at, rowid = json.loads(raw)
            if not isinstance(created_at, str) or not isinstance(rowid, int) \
                    or not -(2**63) <= rowid < 2**63:
                raise ValueError
            return created_at, rowid
        except Exception:
            raise ValueError("invalid cursor") from None
    if tenant_id:
        row = conn.execute(
            "SELECT created_at, rowid FROM tasks WHERE task_id = ? AND tenant_id = ?",
            (cursor, tenant_id)).fetchone()
    else:
        row = conn.execute(
            "SELECT created_at, rowid FROM tasks WHERE task_id = ?",
            (cursor,)).fetchone()
    if row is None:
        raise ValueError("invalid cursor")
    return row["created_at"], row["rowid"]


def _task_filter(tenant_id, group_id, participant_agent_id, project_id,
                 before_task_id, conn):
    conditions, params = [], []
    if tenant_id:
        conditions.append("tenant_id = ?"); params.append(tenant_id)
    if group_id is not None:
        conditions.append("group_id = ?"); params.append(group_id)
    if project_id is not None:
        conditions.append("project_id = ?"); params.append(project_id)
    if participant_agent_id is not None:
        conditions.append(_task_participant_clause("tasks"))
        params.extend([participant_agent_id] * 6)
    if before_task_id is not None:
        created_at, rowid = _resolve_task_cursor(conn, tenant_id, before_task_id)
        conditions.append("(created_at < ? OR (created_at = ? AND rowid < ?))")
        params.extend([created_at, created_at, rowid])
    where = f" WHERE {' AND '.join(conditions)}" if conditions else ""
    return where, params


_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


_TZ_COMPACT = re.compile(r"([+-]\d{2})(\d{2})$")
_TZ_HOUR = re.compile(r"([+-]\d{2})$")


def _iso_epoch_us(value):
    """Exact integer epoch microseconds for a stored ISO timestamp.

    Same normalization caliber as traffic._parse_instant_us (B3):
    surrounding whitespace, space separator, z/Z, +HHMM and +HH
    offsets parse by instant; naive reads as UTC. Unparseable
    -> None (row excluded from incremental pages, as before).
    Integer microseconds: float julianday() quantizes ~40us-1ms
    and cannot parse +HHMM/+HH/space-padded forms at all (NULL),
    which silently dropped rows (B2/B3 root family).
    """
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    if text[-1:] in ("z", "Z"):
        text = text[:-1] + "+00:00"
    elif len(text) > 10:
        text = _TZ_COMPACT.sub(r"\1:\2", text)
        text = _TZ_HOUR.sub(r"\1:00", text)
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    delta = parsed.astimezone(timezone.utc) - _EPOCH
    return (delta.days * 86400 + delta.seconds) * 1_000_000 \
        + delta.microseconds


# B4: epoch-microsecond value computed in SQL (see list_tasks)
# so incremental pages are bounded by LIMIT in the database,
# never fetched whole into Python. SQL caliber mirrors
# _iso_epoch_us: trim, z/Z, +HHMM, +HH normalization, then
# strftime('%s') seconds (tz-aware, naive=UTC) plus exact
# fractional microseconds. Unparseable -> NULL -> excluded.
_EPOCH_US_NORM_SQL = """
CASE
  WHEN substr(trim(updated_at), -1) IN ('z', 'Z')
    THEN substr(trim(updated_at), 1,
                length(trim(updated_at)) - 1) || '+00:00'
  WHEN length(trim(updated_at)) > 10
       AND trim(updated_at) GLOB '*[+-][0-9][0-9][0-9][0-9]'
    THEN substr(trim(updated_at), 1,
                length(trim(updated_at)) - 2) || ':' ||
         substr(trim(updated_at), -2)
  WHEN length(trim(updated_at)) > 10
       AND trim(updated_at) GLOB '*[+-][0-9][0-9]'
    THEN trim(updated_at) || ':00'
  ELSE trim(updated_at)
END
"""
_EPOCH_US_SQL = """
CASE WHEN strftime('%s', _norm) IS NULL THEN NULL ELSE
  CAST(strftime('%s', _norm) AS INTEGER) * 1000000 +
  CASE WHEN instr(_norm, '.') = 0 THEN 0 ELSE
    CAST(substr(_frac, 1, _digits) AS INTEGER) *
    CASE _digits WHEN 0 THEN 0 WHEN 1 THEN 100000
      WHEN 2 THEN 10000 WHEN 3 THEN 1000 WHEN 4 THEN 100
      WHEN 5 THEN 10 ELSE 1 END
  END
END
"""
_EPOCH_US_DIGITS_SQL = """
CASE
  WHEN substr(_frac, 1, 1) NOT GLOB '[0-9]' THEN 0
  WHEN substr(_frac, 2, 1) NOT GLOB '[0-9]' THEN 1
  WHEN substr(_frac, 3, 1) NOT GLOB '[0-9]' THEN 2
  WHEN substr(_frac, 4, 1) NOT GLOB '[0-9]' THEN 3
  WHEN substr(_frac, 5, 1) NOT GLOB '[0-9]' THEN 4
  WHEN substr(_frac, 6, 1) NOT GLOB '[0-9]' THEN 5
  ELSE 6
END
"""


def list_tasks(tenant_id=None, group_id=None, participant_agent_id=None, project_id=None, limit=200, before_task_id=None, with_cursor=False, updated_after=None):
    with connect() as conn:
        where, params = _task_filter(tenant_id, group_id, participant_agent_id,
                                     project_id, before_task_id, conn)
        if updated_after is not None:
            # #jty691 M2/B2/B4: (epoch_us, task_id) composite,
            # ascending; same-instant rows neither dropped nor
            # repeated, microsecond differences included. The
            # exact integer comparison, sort and LIMIT all run
            # in SQL: Python receives at most lim rows however
            # old the cursor is (no unbounded fetchall).
            first = updated_after[0]
            cursor_us = first if isinstance(first, int) \
                and not isinstance(first, bool) \
                else _iso_epoch_us(first)
            if cursor_us is None:
                raise ValueError("invalid updated_after cursor")
            lim = max(1, min(int(limit or 50), 1000))
            # Nested selects build _norm -> _frac -> _digits ->
            # _epoch_us in SQL; final LIMIT bounds rows fetched.
            sql = (
                "SELECT * FROM ("
                "SELECT *, "
                f"({_EPOCH_US_SQL}) AS _epoch_us FROM ("
                "SELECT *, "
                f"({_EPOCH_US_DIGITS_SQL}) AS _digits FROM ("
                "SELECT *, "
                "substr(_norm, instr(_norm, '.') + 1) AS _frac "
                "FROM ("
                "SELECT *, rowid AS _rowid, "
                f"({_EPOCH_US_NORM_SQL}) AS _norm "
                f"FROM tasks{where})))) "
                "WHERE _epoch_us IS NOT NULL AND "
                "(_epoch_us > ? OR "
                "(_epoch_us = ? AND task_id > ?)) "
                "ORDER BY _epoch_us, task_id LIMIT ?")
            rows = conn.execute(
                sql,
                tuple(params) + (cursor_us, cursor_us,
                                 updated_after[1], lim)).fetchall()
        elif limit is None:
            rows = conn.execute(
                f"SELECT *, rowid AS _rowid FROM tasks{where} ORDER BY created_at, rowid",
                tuple(params)).fetchall()
        else:
            limit = max(1, min(int(limit), 1000))
            rows = conn.execute(
                f"SELECT * FROM (SELECT *, rowid AS _rowid FROM tasks{where} "
                "ORDER BY created_at DESC, rowid DESC LIMIT ?) "
                "ORDER BY created_at, _rowid",
                tuple(params) + (limit,)).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        rowid = d.pop("_rowid", None)
        for _helper in ("_norm", "_frac", "_digits", "_epoch_us"):
            d.pop(_helper, None)
        if with_cursor:
            d["_cursor"] = _encode_task_cursor(d.get("created_at"), rowid)
        out.append(clean_surrogates_deep(d))
    return out


def count_tasks_filtered(tenant_id=None, group_id=None,
                         participant_agent_id=None, project_id=None,
                         before_task_id=None):
    """Total for GET /tasks contract; before cursor counts remaining."""
    with connect() as conn:
        where, params = _task_filter(tenant_id, group_id, participant_agent_id,
                                     project_id, before_task_id, conn)
        row = conn.execute(
            f"SELECT COUNT(*) AS n FROM tasks{where}", tuple(params)).fetchone()
    return int(row["n"])

def count_active_tasks(tenant_id=None, participant_agent_id=None):
    """Badge count without shipping the task list (latency fix).

    Same visibility口径 as list_tasks: tenant scope, plus the
    participant clause for agent credentials. Counts the whole
    table (list_tasks is capped at the most recent 200, so the
    old client-side badge undercounted beyond that). Active =
    unarchived submitted/working, matching the app badge.
    """
    conditions = ["archived_at IS NULL",
                  "status IN ('submitted', 'working')"]
    params = []
    if tenant_id:
        conditions.append("tenant_id = ?")
        params.append(tenant_id)
    if participant_agent_id is not None:
        conditions.append(_task_participant_clause("tasks"))
        params.extend([participant_agent_id] * 6)
    where = " WHERE " + " AND ".join(conditions)
    with connect() as conn:
        rows = conn.execute(
            f"SELECT status, COUNT(*) AS count FROM tasks{where} "
            "GROUP BY status",
            tuple(params),
        ).fetchall()
    counts = {r["status"]: r["count"] for r in rows}
    return {
        "active": counts.get("submitted", 0) + counts.get("working", 0),
        "submitted": counts.get("submitted", 0),
        "working": counts.get("working", 0),
    }


# --- Workflow v0.1 (workflow-spec-v0.1) ---

# Fixed lists, so the column names interpolated into the conditional
# UPDATEs below are never caller input.
WORKFLOW_RUN_COLUMNS = ("status", "status_reason", "current_step_index")
WORKFLOW_STEP_COLUMNS = (
    "status", "attempt", "current_task_id", "task_ids", "approval_id",
    "acceptance", "artifacts", "failure_reason",
)


def insert_workflow_run(run, steps):
    """Insert a run and all of its step rows in one transaction.

    Returns (run_id, stored). A (tenant_id, client_idempotency_key) that is
    already taken writes nothing and returns the existing run id with
    stored=False (a retried create, not a new run)."""
    with connect() as conn:
        try:
            conn.execute(
                "INSERT INTO workflow_runs (run_id, tenant_id, workflow_id, workflow_version, goal, bindings, status, current_step_index, created_by, client_idempotency_key, created_at, updated_at, definition) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (run["run_id"], run["tenant_id"], run["workflow_id"],
                 run["workflow_version"], run["goal"], run["bindings"],
                 run["status"], run["current_step_index"], run["created_by"],
                 run["client_idempotency_key"], run["created_at"], run["updated_at"],
                 run.get("definition", "")),
            )
        except sqlite3.IntegrityError:
            conn.rollback()
            row = conn.execute(
                "SELECT run_id FROM workflow_runs WHERE tenant_id = ? AND client_idempotency_key = ?",
                (run["tenant_id"], run["client_idempotency_key"]),
            ).fetchone()
            if row is None:
                raise
            return row["run_id"], False
        for step in steps:
            conn.execute(
                "INSERT INTO workflow_steps (run_id, step_order, name, role, agent_id, status, updated_at) VALUES (?,?,?,?,?,?,?)",
                (step["run_id"], step["step_order"], step["name"], step["role"],
                 step["agent_id"], step["status"], step["updated_at"]),
            )
        conn.commit()
        return run["run_id"], True


def insert_workflow_template(row):
    with connect() as conn:
        try:
            conn.execute(
                "INSERT INTO workflow_templates (template_id, tenant_id, name, definition, created_by, created_at, updated_at) VALUES (?,?,?,?,?,?,?)",
                (row["template_id"], row["tenant_id"], row["name"],
                 row["definition"], row["created_by"], row["created_at"],
                 row["updated_at"]),
            )
        except sqlite3.IntegrityError:
            conn.rollback()
            return False
        conn.commit()
        return True


def get_workflow_template(tenant_id, template_id):
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM workflow_templates WHERE tenant_id = ? AND template_id = ?",
            (tenant_id, template_id),
        ).fetchone()
    return dict(row) if row else None


def list_workflow_templates(tenant_id):
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM workflow_templates WHERE tenant_id = ? ORDER BY created_at, template_id",
            (tenant_id,),
        ).fetchall()
    return [dict(r) for r in rows]


def delete_workflow_template(tenant_id, template_id):
    with connect() as conn:
        cur = conn.execute(
            "DELETE FROM workflow_templates WHERE tenant_id = ? AND template_id = ?",
            (tenant_id, template_id),
        )
        conn.commit()
        return cur.rowcount > 0


def get_workflow_run(run_id):
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM workflow_runs WHERE run_id = ?", (run_id,)
        ).fetchone()
    return dict(row) if row else None


def get_workflow_run_by_key(tenant_id, client_idempotency_key):
    """Scoped by tenant first: another tenant's identical key is never found."""
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM workflow_runs WHERE tenant_id = ? AND client_idempotency_key = ?",
            (tenant_id, client_idempotency_key),
        ).fetchone()
    return dict(row) if row else None


def list_workflow_runs(tenant_id, limit=100):
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM workflow_runs WHERE tenant_id = ? ORDER BY created_at DESC, rowid DESC LIMIT ?",
            (tenant_id, int(limit)),
        ).fetchall()
    return [dict(r) for r in rows]


def get_workflow_step(run_id, step_order):
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM workflow_steps WHERE run_id = ? AND step_order = ?",
            (run_id, step_order),
        ).fetchone()
    return dict(row) if row else None


def list_workflow_steps(run_id):
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM workflow_steps WHERE run_id = ? ORDER BY step_order",
            (run_id,),
        ).fetchall()
    return [dict(r) for r in rows]


def _conditional_update(table, key_sql, key_params, allowed, expect, changes, now):
    """UPDATE ... SET changes WHERE key AND every expected column still has
    its expected value (None = IS NULL). Returns True if a row moved: the
    compare-and-set that keeps concurrent drivers of one run from both
    winning the same transition."""
    for col in list(expect) + list(changes):
        if col not in allowed:
            raise ValueError(f"column {col} not allowed for {table}")
    sets = [f"{col} = ?" for col in changes] + ["updated_at = ?"]
    params = list(changes.values()) + [now]
    where = [key_sql]
    params += list(key_params)
    for col, value in expect.items():
        if value is None:
            where.append(f"{col} IS NULL")
        else:
            where.append(f"{col} = ?")
            params.append(value)
    with connect() as conn:
        cur = conn.execute(
            f"UPDATE {table} SET {', '.join(sets)} WHERE {' AND '.join(where)}",
            tuple(params),
        )
        conn.commit()
        return cur.rowcount > 0


def update_workflow_run(run_id, expect, changes):
    return _conditional_update(
        "workflow_runs", "run_id = ?", (run_id,), WORKFLOW_RUN_COLUMNS,
        expect, changes, now_iso(),
    )


def update_workflow_step(run_id, step_order, expect, changes):
    return _conditional_update(
        "workflow_steps", "run_id = ? AND step_order = ?", (run_id, step_order),
        WORKFLOW_STEP_COLUMNS, expect, changes, now_iso(),
    )


def now_iso() -> str:
    from app.messaging import now_iso as _now_iso
    return _now_iso()


# --- Group chat v0.1 (docs/group-chat-spec-v0.1.md) ---
#
# Every mutator writes its group.* outbox row with insert_hub_event on the
# SAME connection, before the one commit (design §1.4), and writes it only
# when the business row actually changed, so a no-op never emits an event.

GROUP_CHAT_COLUMNS = ("name", "status", "pinned_at", "deleted_at")


def _group_chat_row(row):
    # F6r phase 2 read tolerance (stored-poison name etc.).
    return clean_surrogates_deep(dict(row)) if row else None


def _group_message_row(row):
    if not row:
        return None
    d = dict(row)
    d.setdefault("sender_agent_id", None)
    d["mentions"] = loads_stored_json(d["mentions"], None, str)
    d["deliveries"] = loads_stored_json(d["deliveries"], [], dict)
    # Stored poison in JSON columns revives on loads; degrade on read.
    return clean_surrogates_deep(d)



# List-view write hooks: group_chats registers its cache invalidator
# here so EVERY storage write that can change the group list view
# (chat row, members, group messages, task mappings, reply messages)
# invalidates through one pipeline, including bypass writers such as
# github_link that insert group messages directly.
_list_view_hooks = []


def register_list_view_hook(fn):
    if fn not in _list_view_hooks:
        _list_view_hooks.append(fn)


def _notify_list_view_write(tenant_id):
    if not tenant_id:
        return
    for fn in list(_list_view_hooks):
        try:
            fn(tenant_id)
        except Exception:
            pass


def insert_group_chat(chat, member_ids, envelope):
    """Insert a chat, its members (join order = list order) and its
    group.created event in one transaction. Returns (chat_id, stored): a
    (tenant_id, client_idempotency_key) already taken writes nothing and
    returns the existing chat id with stored=False."""
    with connect() as conn:
        try:
            conn.execute(
                "INSERT INTO group_chats (chat_id, tenant_id, name, status, pinned_at, created_by, client_idempotency_key, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
                (chat["chat_id"], chat["tenant_id"], chat["name"], chat["status"],
                 chat["pinned_at"], chat["created_by"], chat["client_idempotency_key"],
                 chat["created_at"], chat["updated_at"]),
            )
        except sqlite3.IntegrityError:
            conn.rollback()
            row = conn.execute(
                "SELECT chat_id FROM group_chats WHERE tenant_id = ? AND client_idempotency_key = ?",
                (chat["tenant_id"], chat["client_idempotency_key"]),
            ).fetchone()
            if row is None:
                raise
            return row["chat_id"], False
        for agent_id in member_ids:
            conn.execute(
                "INSERT INTO group_chat_members (chat_id, agent_id, status, added_at) VALUES (?,?,?,?)",
                (chat["chat_id"], agent_id, "member", chat["created_at"]),
            )
        insert_hub_event(conn, tenant_id=chat["tenant_id"], task_id=chat["chat_id"],
                         event_type="group.created", envelope=envelope)
        conn.commit()
        _notify_list_view_write(chat["tenant_id"])
        return chat["chat_id"], True


def get_group_chat(chat_id):
    with connect() as conn:
        row = conn.execute("SELECT * FROM group_chats WHERE chat_id = ?", (chat_id,)).fetchone()
    return _group_chat_row(row)


def get_group_chat_by_key(tenant_id, client_idempotency_key):
    """Scoped by tenant first: another tenant's identical key is never found."""
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM group_chats WHERE tenant_id = ? AND client_idempotency_key = ?",
            (tenant_id, client_idempotency_key),
        ).fetchone()
    return _group_chat_row(row)


def list_group_chats(tenant_id):
    """Not-deleted chats of one tenant (ordering is done by the service)."""
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM group_chats WHERE tenant_id = ? AND status = 'active' ORDER BY created_at, rowid",
            (tenant_id,),
        ).fetchall()
    return [clean_surrogates_deep(dict(r)) for r in rows]


def update_group_chat(chat_id, changes, event_type, envelope):
    """UPDATE the given chat columns (fixed allowlist) + updated_at and write
    the event in the same transaction, only on an active chat. Returns True
    if the row moved."""
    for col in changes:
        if col not in GROUP_CHAT_COLUMNS:
            raise ValueError(f"column {col} not allowed for group_chats")
    sets = [f"{col} = ?" for col in changes] + ["updated_at = ?"]
    params = list(changes.values()) + [now_iso(), chat_id]
    with connect() as conn:
        cur = conn.execute(
            f"UPDATE group_chats SET {', '.join(sets)} WHERE chat_id = ? AND status = 'active'",
            tuple(params),
        )
        moved = cur.rowcount > 0
        if moved:
            row = conn.execute(
                "SELECT tenant_id FROM group_chats WHERE chat_id = ?", (chat_id,)
            ).fetchone()
            insert_hub_event(conn, tenant_id=row["tenant_id"], task_id=chat_id,
                             event_type=event_type, envelope=envelope)
        conn.commit()
        if moved:
            _notify_list_view_write(row["tenant_id"])
        return moved


def list_group_chat_members(chat_id):
    """Members and removed members, in join order."""
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM group_chat_members WHERE chat_id = ? ORDER BY added_at, rowid",
            (chat_id,),
        ).fetchall()
    return [dict(r) for r in rows]


def add_group_chat_member(chat_id, agent_id, added_at, envelope, max_members):
    """Returns "added" (new or re-added; event written), "noop" (already a
    member; nothing written) or "full" (cap reached; nothing written). The
    count and the write share one transaction (BEGIN IMMEDIATE), so two
    concurrent adds cannot both pass the cap."""
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT status FROM group_chat_members WHERE chat_id = ? AND agent_id = ?",
            (chat_id, agent_id),
        ).fetchone()
        if row is not None and row["status"] == "member":
            conn.rollback()
            return "noop"
        count = conn.execute(
            "SELECT COUNT(*) AS n FROM group_chat_members WHERE chat_id = ? AND status = 'member'",
            (chat_id,),
        ).fetchone()["n"]
        if count >= max_members:
            conn.rollback()
            return "full"
        if row is None:
            conn.execute(
                "INSERT INTO group_chat_members (chat_id, agent_id, status, added_at) VALUES (?,?,?,?)",
                (chat_id, agent_id, "member", added_at),
            )
        else:
            # Coming back after a removal only flips the status (spec §2).
            conn.execute(
                "UPDATE group_chat_members SET status = 'member', added_at = ?, removed_at = NULL "
                "WHERE chat_id = ? AND agent_id = ?",
                (added_at, chat_id, agent_id),
            )
        conn.execute("UPDATE group_chats SET updated_at = ? WHERE chat_id = ?", (added_at, chat_id))
        tenant = conn.execute(
            "SELECT tenant_id FROM group_chats WHERE chat_id = ?", (chat_id,)
        ).fetchone()
        insert_hub_event(conn, tenant_id=tenant["tenant_id"], task_id=chat_id,
                         event_type="group.member.added", envelope=envelope)
        conn.commit()
        _notify_list_view_write(tenant["tenant_id"])
        return "added"


def remove_group_chat_member(chat_id, agent_id, removed_at, envelope):
    """Returns "removed" (event written), "noop" (already removed),
    "absent" (never a member) or "last" (the only member left; nothing
    written -- a chat always keeps at least one agent)."""
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT status FROM group_chat_members WHERE chat_id = ? AND agent_id = ?",
            (chat_id, agent_id),
        ).fetchone()
        if row is None:
            conn.rollback()
            return "absent"
        if row["status"] != "member":
            conn.rollback()
            return "noop"
        count = conn.execute(
            "SELECT COUNT(*) AS n FROM group_chat_members WHERE chat_id = ? AND status = 'member'",
            (chat_id,),
        ).fetchone()["n"]
        if count <= 1:
            conn.rollback()
            return "last"
        conn.execute(
            "UPDATE group_chat_members SET status = 'removed', removed_at = ? "
            "WHERE chat_id = ? AND agent_id = ?",
            (removed_at, chat_id, agent_id),
        )
        conn.execute("UPDATE group_chats SET updated_at = ? WHERE chat_id = ?", (removed_at, chat_id))
        tenant = conn.execute(
            "SELECT tenant_id FROM group_chats WHERE chat_id = ?", (chat_id,)
        ).fetchone()
        insert_hub_event(conn, tenant_id=tenant["tenant_id"], task_id=chat_id,
                         event_type="group.member.removed", envelope=envelope)
        conn.commit()
        _notify_list_view_write(tenant["tenant_id"])
        return "removed"


def insert_group_message(row, envelope):
    """Insert a group message (with its delivery plan) and its group.message
    event in one transaction. Returns (group_message_id, stored): a
    (chat_id, client_idempotency_key) already taken writes nothing."""
    row.update(clean_surrogates_deep(row))
    with connect() as conn:
        try:
            conn.execute(
                "INSERT INTO group_messages (group_message_id, chat_id, tenant_id, sender_agent_id, text, mentions, client_idempotency_key, deliveries, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                (row["group_message_id"], row["chat_id"], row["tenant_id"],
                 row.get("sender_agent_id"), row["text"],
                 json.dumps(row["mentions"]) if row["mentions"] else None,
                 row["client_idempotency_key"], json.dumps(row["deliveries"]),
                 row["created_at"]),
            )
        except sqlite3.IntegrityError:
            conn.rollback()
            existing = conn.execute(
                "SELECT group_message_id FROM group_messages WHERE chat_id = ? AND client_idempotency_key = ?",
                (row["chat_id"], row["client_idempotency_key"]),
            ).fetchone()
            if existing is None:
                raise
            return existing["group_message_id"], False
        conn.execute("UPDATE group_chats SET updated_at = ? WHERE chat_id = ?",
                     (row["created_at"], row["chat_id"]))
        insert_hub_event(conn, tenant_id=row["tenant_id"], task_id=row["chat_id"],
                         event_type="group.message", envelope=envelope)
        conn.commit()
        _notify_list_view_write(row["tenant_id"])
        return row["group_message_id"], True


def get_group_message(group_message_id):
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM group_messages WHERE group_message_id = ?", (group_message_id,)
        ).fetchone()
    return _group_message_row(row)


def get_group_message_by_key(chat_id, client_idempotency_key):
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM group_messages WHERE chat_id = ? AND client_idempotency_key = ?",
            (clean_surrogates(chat_id),
             clean_surrogates(client_idempotency_key)),
        ).fetchone()
    return _group_message_row(row)


def list_group_messages(chat_id):
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM group_messages WHERE chat_id = ? ORDER BY created_at, rowid",
            (chat_id,),
        ).fetchall()
    return [_group_message_row(r) for r in rows]


def update_group_message_deliveries(group_message_id, deliveries):
    """Record what a delivery run actually did (a planned dispatch that had
    to be skipped, or a task id resolved through the derived key)."""
    with connect() as conn:
        conn.execute(
            "UPDATE group_messages SET deliveries = ? WHERE group_message_id = ?",
            (json.dumps(clean_surrogates_deep(deliveries)),
             clean_surrogates(group_message_id)),
        )
        conn.commit()


def insert_group_chat_task(chat_id, task_id, agent_id, kind, group_message_id,
                           created_at, envelope=None):
    """Map a task to a chat (idempotent on (chat_id, task_id)). When an
    envelope is given (group.handoff), the event is written in the same
    transaction and only if the mapping row is new. Returns True if new."""
    with connect() as conn:
        cur = conn.execute(
            "INSERT OR IGNORE INTO group_chat_tasks (chat_id, task_id, agent_id, kind, group_message_id, created_at) VALUES (?,?,?,?,?,?)",
            (chat_id, task_id, agent_id, kind, group_message_id, created_at),
        )
        inserted = cur.rowcount > 0
        if inserted and envelope is not None:
            tenant = conn.execute(
                "SELECT tenant_id FROM group_chats WHERE chat_id = ?", (chat_id,)
            ).fetchone()
            insert_hub_event(conn, tenant_id=tenant["tenant_id"], task_id=chat_id,
                             event_type=envelope["event_type"], envelope=envelope)
        if inserted:
            conn.execute("UPDATE group_chats SET updated_at = ? WHERE chat_id = ?",
                         (created_at, chat_id))
        tenant_id = None
        if inserted:
            trow = conn.execute(
                "SELECT tenant_id FROM group_chats WHERE chat_id = ?", (chat_id,)
            ).fetchone()
            tenant_id = trow["tenant_id"] if trow else None
        conn.commit()
        if inserted:
            _notify_list_view_write(tenant_id)
        return inserted


def get_group_chat_task(chat_id, task_id):
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM group_chat_tasks WHERE chat_id = ? AND task_id = ?",
            (chat_id, task_id),
        ).fetchone()
    return dict(row) if row else None


def is_group_chat_task(task_id):
    with connect() as conn:
        row = conn.execute(
            "SELECT 1 FROM group_chat_tasks WHERE task_id = ? LIMIT 1",
            (task_id,)).fetchone()
    return row is not None


def is_group_chat_task_member(task_id, agent_id):
    """True when task_id is mapped to a group chat (group_chat_tasks,
    the trusted mapping) and agent_id is a current member of it."""
    with connect() as conn:
        row = conn.execute(
            "SELECT 1 FROM group_chat_tasks gct "
            "JOIN group_chat_members gcm ON gcm.chat_id = gct.chat_id "
            "WHERE gct.task_id = ? AND gcm.agent_id = ? "
            "AND gcm.status = 'member' LIMIT 1",
            (task_id, agent_id),
        ).fetchone()
    return row is not None


def list_group_chat_tasks(chat_id):
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM group_chat_tasks WHERE chat_id = ? ORDER BY created_at, rowid",
            (chat_id,),
        ).fetchall()
    return [dict(r) for r in rows]


def list_group_chat_members_for(chat_ids):
    if not chat_ids:
        return []
    ids = list(dict.fromkeys(chat_ids))
    rows = []
    with connect() as conn:
        for i in range(0, len(ids), 400):
            chunk = ids[i:i + 400]
            placeholders = ",".join("?" for _ in chunk)
            cur = conn.execute(
                f"SELECT rowid AS _rowid, * FROM group_chat_members "
                f"WHERE chat_id IN ({placeholders}) "
                f"ORDER BY added_at, rowid",
                chunk,
            )
            for row in cur.fetchall():
                rows.append(dict(row))
    rows.sort(
        key=lambda r: (
            r.get("added_at") is not None,
            r.get("added_at"),
            r["_rowid"],
        )
    )
    for r in rows:
        r.pop("_rowid", None)
    return rows


def list_group_chat_tasks_for(chat_ids):
    if not chat_ids:
        return []
    ids = list(dict.fromkeys(chat_ids))
    rows = []
    with connect() as conn:
        for i in range(0, len(ids), 400):
            chunk = ids[i:i + 400]
            placeholders = ",".join("?" for _ in chunk)
            cur = conn.execute(
                f"SELECT rowid AS _rowid, * FROM group_chat_tasks "
                f"WHERE chat_id IN ({placeholders}) "
                f"ORDER BY created_at, rowid",
                chunk,
            )
            for row in cur.fetchall():
                rows.append(dict(row))
    rows.sort(
        key=lambda r: (
            r.get("created_at") is not None,
            r.get("created_at"),
            r["_rowid"],
        )
    )
    for r in rows:
        r.pop("_rowid", None)
    return rows


def get_agents_for(agent_ids):
    if not agent_ids:
        return {}
    ids = list(dict.fromkeys(agent_ids))
    result = {}
    with connect() as conn:
        for i in range(0, len(ids), 400):
            chunk = ids[i:i + 400]
            placeholders = ",".join("?" for _ in chunk)
            cur = conn.execute(
                f"SELECT * FROM agents WHERE agent_id IN ({placeholders})",
                chunk,
            )
            for row in cur.fetchall():
                d = dict(row)
                result[d["agent_id"]] = d
    return result


def get_tasks_for(task_ids):
    if not task_ids:
        return {}
    ids = list(dict.fromkeys(task_ids))
    result = {}
    with connect() as conn:
        for i in range(0, len(ids), 400):
            chunk = ids[i:i + 400]
            placeholders = ",".join("?" for _ in chunk)
            cur = conn.execute(
                f"SELECT * FROM tasks WHERE task_id IN ({placeholders})",
                chunk,
            )
            for row in cur.fetchall():
                d = dict(row)
                result[d["task_id"]] = clean_surrogates_deep(d)
    return result


def list_assignee_reply_messages_for(task_ids):
    """Assignee replies for many tasks in O(1) pool borrows.

    The group timeline used to call list_messages(task) once per mapped
    task (plus get_task per mapping): a 55-task chat borrowed ~110+
    pool connections and parsed every payload + receipt per poll,
    taking 6-36s live (2026-12-20) and starving every other pane.
    This returns only the rows the timeline renders -- messages whose
    sender is the task's assignee -- grouped by task_id, payload parsed
    exactly as list_messages parses it, without receipts/meta (the
    timeline never reads them). Order per task: created_at, rowid.
    """
    if not task_ids:
        return {}
    ids = list(dict.fromkeys(task_ids))
    result = {}
    with connect() as conn:
        for i in range(0, len(ids), 400):
            chunk = ids[i:i + 400]
            placeholders = ",".join("?" for _ in chunk)
            cur = conn.execute(
                "SELECT m.task_id, m.message_id, m.created_at, "
                "m.sender_agent_id, m.event_type, m.payload "
                "FROM messages m JOIN tasks t ON t.task_id = m.task_id "
                f"WHERE m.task_id IN ({placeholders}) "
                "AND m.sender_agent_id = t.agent_id "
                "ORDER BY m.task_id, m.created_at, m.rowid",
                chunk,
            )
            for row in cur.fetchall():
                d = clean_surrogates_deep(dict(row))
                # Keep the raw payload text alongside the parsed form:
                # callers rendering only a tail window parse lazily via
                # parse_message_payload, so a long history does not pay
                # JSON parsing for entries outside the window.
                d["payload_raw"] = d.pop("payload")
                result.setdefault(d["task_id"], []).append(d)
    return result


def parse_message_payload(raw):
    """Payload parse identical to list_messages (poison-tolerant)."""
    return _sanitize_nonfinite(
        clean_surrogates_deep(loads_stored_json(
            raw, {"_unparseable_payload": True})))


def last_group_entries_for(chat_ids):
    if not chat_ids:
        return {}
    ids = list(dict.fromkeys(chat_ids))
    best = {}

    with connect() as conn:
        conn.execute("DROP TABLE IF EXISTS temp._last_entry_chat_ids")
        conn.execute(
            "CREATE TEMP TABLE _last_entry_chat_ids (chat_id PRIMARY KEY)"
        )
        conn.executemany(
            "INSERT OR IGNORE INTO _last_entry_chat_ids (chat_id) VALUES (?)",
            [(cid,) for cid in ids],
        )

        message_rows = conn.execute(
            """
            SELECT chat_id, created_at, sender_agent_id, text
            FROM (
                SELECT
                    gm.chat_id AS chat_id,
                    gm.created_at AS created_at,
                    gm.sender_agent_id AS sender_agent_id,
                    gm.text AS text,
                    ROW_NUMBER() OVER (
                        PARTITION BY gm.chat_id
                        ORDER BY gm.created_at DESC, gm.rowid DESC
                    ) AS rn
                FROM group_messages gm
                JOIN temp._last_entry_chat_ids ci
                  ON ci.chat_id = gm.chat_id
            )
            WHERE rn = 1
            """
        ).fetchall()

        for row in message_rows:
            d = dict(row)
            entry = {
                "kind": "message",
                "created_at": d["created_at"],
                "sender_agent_id": d["sender_agent_id"],
                "text": d["text"],
            }
            key = (
                d["created_at"] is not None,
                d["created_at"],
                0,
            )
            cid = d["chat_id"]
            prev = best.get(cid)
            if prev is None or key > prev[0]:
                best[cid] = (key, entry)

        reply_rows = conn.execute(
            """
            SELECT chat_id, created_at, agent_id, payload
            FROM (
                SELECT
                    gct.chat_id AS chat_id,
                    m.created_at AS created_at,
                    t.agent_id AS agent_id,
                    m.payload AS payload,
                    ROW_NUMBER() OVER (
                        PARTITION BY gct.chat_id
                        ORDER BY m.created_at DESC, gct.created_at DESC, gct.rowid DESC, m.rowid DESC
                    ) AS rn
                FROM messages m
                JOIN group_chat_tasks gct
                  ON gct.task_id = m.task_id
                JOIN tasks t
                  ON t.task_id = m.task_id
                JOIN temp._last_entry_chat_ids ci
                  ON ci.chat_id = gct.chat_id
                WHERE m.sender_agent_id = t.agent_id
            )
            WHERE rn = 1
            """
        ).fetchall()

        for row in reply_rows:
            d = dict(row)
            payload = _sanitize_nonfinite(clean_surrogates_deep(
                loads_stored_json(d["payload"], {"_unparseable_payload": True})))
            entry = {
                "kind": "reply",
                "created_at": d["created_at"],
                "agent_id": d["agent_id"],
                "payload": payload,
            }
            key = (
                d["created_at"] is not None,
                d["created_at"],
                1,
            )
            cid = d["chat_id"]
            prev = best.get(cid)
            if prev is None or key > prev[0]:
                best[cid] = (key, entry)

        system_rows = conn.execute(
            """
            SELECT chat_id, updated_at, agent_id, status
            FROM (
                SELECT
                    gct.chat_id AS chat_id,
                    t.updated_at AS updated_at,
                    t.agent_id AS agent_id,
                    t.status AS status,
                    ROW_NUMBER() OVER (
                        PARTITION BY gct.chat_id
                        ORDER BY t.updated_at DESC, gct.created_at DESC, gct.rowid DESC, t.rowid DESC
                    ) AS rn
                FROM tasks t
                JOIN group_chat_tasks gct
                  ON gct.task_id = t.task_id
                JOIN temp._last_entry_chat_ids ci
                  ON ci.chat_id = gct.chat_id
                WHERE t.status IN ('failed', 'cancelled')
            )
            WHERE rn = 1
            """
        ).fetchall()

        for row in system_rows:
            d = dict(row)
            entry = {
                "kind": "system",
                "created_at": d["updated_at"],
                "agent_id": d["agent_id"],
                "status": d["status"],
            }
            key = (
                d["updated_at"] is not None,
                d["updated_at"],
                2,
            )
            cid = d["chat_id"]
            prev = best.get(cid)
            if prev is None or key > prev[0]:
                best[cid] = (key, entry)

        conn.execute("DROP TABLE IF EXISTS temp._last_entry_chat_ids")
    return {cid: value[1] for cid, value in best.items()}


def find_open_group_chat_task(chat_id, agent_id):
    """The member's latest mapped task in this chat that is still
    submitted/working, or None (spec §3.2: append instead of dispatch)."""
    with connect() as conn:
        row = conn.execute(
            "SELECT t.* FROM group_chat_tasks g JOIN tasks t ON t.task_id = g.task_id "
            "WHERE g.chat_id = ? AND g.agent_id = ? AND t.agent_id = ? "
            "AND t.status IN ('submitted', 'working') "
            "ORDER BY t.created_at DESC, g.rowid DESC LIMIT 1",
            (chat_id, agent_id, agent_id),
        ).fetchone()
    return dict(row) if row else None



# ---------- task ledger + delivery ACK (realtime step 1) ----------

def _ledger_now():
    return datetime.now(timezone.utc).isoformat()


def ack_retry_base_seconds():
    try:
        return max(0, int(os.environ.get("AI_FLEET_ACK_RETRY_BASE_SECONDS", "30")))
    except ValueError:
        return 30


def ack_max_attempts():
    try:
        return max(1, int(os.environ.get("AI_FLEET_ACK_MAX_ATTEMPTS", "5")))
    except ValueError:
        return 5


def ack_backoff_seconds(attempt):
    """Exponential backoff for the retry after `attempt` (1-based)."""
    return min(ack_retry_base_seconds() * (2 ** max(0, attempt - 1)), 900)


def _plus_seconds(iso, seconds):
    from datetime import timedelta
    try:
        base = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except ValueError:
        base = datetime.now(timezone.utc)
    if base.tzinfo is None:
        base = base.replace(tzinfo=timezone.utc)
    return (base + timedelta(seconds=seconds)).isoformat()


def insert_ledger_in_txn(conn, *, tenant_id, task_id, event_type, actor="",
                         recipient="", detail=None, idempotency_key=None,
                         created_at=None):
    """Append one ledger row on an open transaction. Idempotent when a
    key is given (INSERT OR IGNORE); returns True if a row landed."""
    cur = conn.execute(
        "INSERT OR IGNORE INTO task_ledger "
        "(tenant_id, task_id, event_type, actor, recipient, detail_json, "
        "idempotency_key, created_at) VALUES (?,?,?,?,?,?,?,?)",
        (clean_surrogates(tenant_id), clean_surrogates(task_id),
         clean_surrogates(event_type),
         clean_surrogates(actor or ""), clean_surrogates(recipient or ""),
         json.dumps(clean_surrogates_deep(detail or {}),
                    ensure_ascii=False),
         clean_surrogates(idempotency_key),
         created_at or _ledger_now()),
    )
    return cur.rowcount > 0


def record_ledger(*, tenant_id, task_id, event_type, actor="", recipient="",
                  detail=None, idempotency_key=None, created_at=None):
    with connect() as conn:
        landed = insert_ledger_in_txn(
            conn, tenant_id=tenant_id, task_id=task_id, event_type=event_type,
            actor=actor, recipient=recipient, detail=detail,
            idempotency_key=idempotency_key, created_at=created_at)
        conn.commit()
        return landed


def list_task_ledger(tenant_id, task_id, limit=500):
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM task_ledger WHERE tenant_id = ? AND task_id = ? "
            "ORDER BY seq LIMIT ?",
            (tenant_id, task_id, limit)).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["detail"] = clean_surrogates_deep(
            loads_stored_json(d.pop("detail_json"),
                              {"_unparseable_detail": True}))
        d.pop("idempotency_key", None)
        out.append(clean_surrogates_deep(d))
    return out


def delivery_id_for(tenant_id, kind, ref_id, recipient_agent_id):
    raw = clean_surrogates(
        f"{tenant_id}|{kind}|{ref_id}|{recipient_agent_id}").encode()
    return "dlv-" + hashlib.sha256(raw).hexdigest()[:32]


WAKE_LEVELS = ("urgent", "normal", "notice")


def normalize_level(level):
    """Wake level, default normal (dispatch default). Raises ValueError
    on anything outside urgent/normal/notice -- callers at the API edge
    validate with a pattern too, this is the storage-side guard."""
    level = (level or "normal").strip().lower()
    if level not in WAKE_LEVELS:
        raise ValueError(f"invalid level {level!r}")
    return level


REPLY_DEADLINE_SECONDS = {"urgent": 60, "normal": 900}
REPLY_STATES = ("awaiting", "acked", "replied", "escalated")


def create_delivery_in_txn(conn, *, tenant_id, task_id, recipient_agent_id,
                           kind, ref_id, created_at=None, level="normal",
                           sender_agent_id=""):
    """Create (or fold into) the delivery for one push. Attempt 1 is the
    original push; the first retry is due after one backoff. A notice
    delivery is ledger-only: status 'notice', no retry is ever due and
    the long-poll watch never returns it."""
    level = normalize_level(level)
    now = created_at or _ledger_now()
    did = delivery_id_for(tenant_id, kind, ref_id, recipient_agent_id)
    status = "notice" if level == "notice" else "pending"
    next_retry = None if level == "notice" else _plus_seconds(
        now, ack_backoff_seconds(1))
    reply_deadline = None if level == "notice" else _plus_seconds(
        now, REPLY_DEADLINE_SECONDS[level])
    conn.execute(
        "INSERT OR IGNORE INTO deliveries "
        "(delivery_id, tenant_id, task_id, recipient_agent_id, kind, ref_id, "
        "level, status, attempts, max_attempts, next_retry_at, "
        "last_attempt_at, created_at, updated_at, sender_agent_id, "
        "reply_state, reply_deadline) "
        "VALUES (?,?,?,?,?,?,?,?,1,?,?,?,?,?,?,?,?)",
        (did, tenant_id, task_id, recipient_agent_id, kind, ref_id, level,
         status, ack_max_attempts(), next_retry, now, now, now,
         sender_agent_id or "", "awaiting", reply_deadline))
    if status == "pending":
        # Wake the recipient's long-poll once this row is visible:
        # after commit when the connection supports it, else now
        # (watch fallback recheck bounds any early-wake miss).
        wake = lambda: delivery_wake.notify(tenant_id, recipient_agent_id)
        on_commit = getattr(conn, "on_commit", None)
        if on_commit is not None:
            on_commit(wake)
        else:
            wake()
    return did


def create_delivery(**kw):
    with connect() as conn:
        did = create_delivery_in_txn(conn, **kw)
        conn.commit()
        return did


def get_delivery(tenant_id, delivery_id):
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM deliveries WHERE tenant_id = ? AND delivery_id = ?",
            (tenant_id, delivery_id)).fetchone()
    return dict(row) if row else None


_INT64_MIN, _INT64_MAX = -(2**63), 2**63 - 1


def _int64_cursor(value):
    """Cursor integers outside sqlite int64 raise ValueError (422),
    never OverflowError 500 (B4')."""
    value = int(value)
    if not _INT64_MIN <= value <= _INT64_MAX:
        raise ValueError("invalid cursor")
    return value


def list_deliveries(tenant_id, recipient_agent_id=None, status=None,
                    task_id=None, limit=200, before_cursor=None,
                    since_cursor=None):
    """Newest first (2026-12-19: oldest-first hid new deliveries
    behind 200 stale rows). Each row carries `cursor` (rowid); pass
    the last row's cursor as before_cursor for the next older page."""
    sql = "SELECT rowid AS cursor, * FROM deliveries WHERE tenant_id = ?"
    params = [tenant_id]
    if task_id:
        sql += " AND task_id = ?"
        params.append(task_id)
    if recipient_agent_id:
        sql += " AND recipient_agent_id = ?"
        params.append(recipient_agent_id)
    if status:
        sql += " AND status = ?"
        params.append(status)
    if before_cursor is not None:
        sql += " AND rowid < ?"
        params.append(_int64_cursor(before_cursor))
    if since_cursor is not None:
        # #jty691 M2: incremental, ascending from the cursor.
        sql += " AND rowid > ?"
        params.append(_int64_cursor(since_cursor))
        sql += " ORDER BY rowid ASC LIMIT ?"
    else:
        sql += " ORDER BY rowid DESC LIMIT ?"
    params.append(max(1, min(int(limit), 500)))
    with connect() as conn:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]


def count_deliveries_filtered(tenant_id, recipient_agent_id=None,
                              status=None, before_cursor=None):
    """Total for the GET /deliveries/mine pagination contract."""
    sql = "SELECT COUNT(*) AS n FROM deliveries WHERE tenant_id = ?"
    params = [tenant_id]
    if recipient_agent_id:
        sql += " AND recipient_agent_id = ?"; params.append(recipient_agent_id)
    if status:
        sql += " AND status = ?"; params.append(status)
    if before_cursor is not None:
        sql += " AND rowid < ?"; params.append(_int64_cursor(before_cursor))
    with connect() as conn:
        return int(conn.execute(sql, params).fetchone()["n"])


def prune_deliveries(acked_days=30, notice_days=30, undelivered_days=90):
    """Delete terminal delivery rows past retention so the table (and
    every list/watch scan) stays small. Pending rows are never
    pruned. Returns deleted count."""
    with connect() as conn:
        cur = conn.execute(
            "DELETE FROM deliveries WHERE "
            "(status = 'acked' AND acked_at IS NOT NULL AND acked_at < ?) "
            "OR (status = 'notice' AND created_at < ?) "
            "OR (status = 'undelivered' AND updated_at < ?)",
            (_iso_days_ago(acked_days), _iso_days_ago(notice_days),
             _iso_days_ago(undelivered_days)))
        conn.commit()
        return cur.rowcount


def watch_deliveries(tenant_id, recipient_agent_id, since=0, limit=50):
    """Pending push deliveries for one agent past a rowid cursor, oldest
    first -- the long-poll (GET /deliveries/watch) event source. Notice
    rows never appear (status 'notice', not 'pending'). Each row carries
    `cursor` (its rowid): pass the last one back as `since` so an
    un-ACKed batch is not re-delivered by the next watch, while the
    delivery itself stays pending until ACK (at-least-once)."""
    with connect() as conn:
        # Explicit legacy column set: item-6 reply columns stay off the
        # long-poll wire so watch traffic does not grow (sender reads
        # reply_state via the ETag-cached list endpoint instead).
        rows = conn.execute(
            "SELECT rowid AS cursor, delivery_id, tenant_id, task_id, "
            "recipient_agent_id, kind, ref_id, level, status, attempts, "
            "max_attempts, next_retry_at, last_attempt_at, acked_at, "
            "created_at, updated_at FROM deliveries "
            "WHERE tenant_id = ? AND recipient_agent_id = ? "
            "AND status = 'pending' AND rowid > ? "
            "ORDER BY rowid LIMIT ?",
            (tenant_id, recipient_agent_id, int(since or 0), limit)).fetchall()
    return [dict(r) for r in rows]


def count_pending_deliveries(tenant_id, recipient_agent_id):
    """True pending total for heartbeat pending_count (the delivered
    batch itself stays capped at 50)."""
    with connect() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM deliveries WHERE tenant_id = ? "
            "AND recipient_agent_id = ? AND status = 'pending'",
            (tenant_id, recipient_agent_id)).fetchone()
    return int(row["n"])


def ack_delivery(tenant_id, delivery_id, recipient_agent_id, now=None):
    """Idempotent ACK. Returns (delivery, first) or (None, False) when the
    delivery is unknown in this tenant; raises ValueError('recipient
    mismatch') when another agent tries to ack it. A late ACK after the
    retry cap still counts (status undelivered -> acked)."""
    now = now or _ledger_now()
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM deliveries WHERE tenant_id = ? AND delivery_id = ?",
            (tenant_id, delivery_id)).fetchone()
        if row is None:
            return None, False
        if row["recipient_agent_id"] != recipient_agent_id:
            raise ValueError("recipient mismatch")
        if row["status"] == "acked":
            return dict(row), False
        cur = conn.execute(
            "UPDATE deliveries SET status = 'acked', acked_at = ?, "
            "next_retry_at = NULL, updated_at = ?, "
            "reply_state = CASE WHEN reply_state IN "
            "('awaiting') THEN 'acked' ELSE reply_state END "
            "WHERE delivery_id = ? AND status != 'acked'",
            (now, now, delivery_id))
        if cur.rowcount == 0:
            # Lost a concurrent ACK race: the other writer flipped it and
            # wrote the one ledger ack row; we are the duplicate.
            fresh = conn.execute(
                "SELECT * FROM deliveries WHERE delivery_id = ?",
                (delivery_id,)).fetchone()
            return dict(fresh), False
        insert_ledger_in_txn(
            conn, tenant_id=tenant_id, task_id=row["task_id"],
            event_type="ack", actor=recipient_agent_id,
            recipient=recipient_agent_id,
            detail={"delivery_id": delivery_id, "kind": row["kind"],
                    "ref_id": row["ref_id"], "attempts": row["attempts"],
                    "late": row["status"] == "undelivered"},
            idempotency_key=f"ack:{delivery_id}", created_at=now)
        conn.commit()
        fresh = conn.execute(
            "SELECT * FROM deliveries WHERE delivery_id = ?",
            (delivery_id,)).fetchone()
        return dict(fresh), True


def ack_deliveries_for_task_in_txn(conn, *, tenant_id, task_id,
                                   recipient_agent_id, kinds=None, now=None,
                                   via="claim"):
    """Claiming / starting a task is itself the ACK for its dispatch and
    wake deliveries. Returns how many flipped pending -> acked."""
    now = now or _ledger_now()
    sql = ("SELECT * FROM deliveries WHERE tenant_id = ? AND task_id = ? "
           "AND recipient_agent_id = ? AND status = 'pending'")
    params = [tenant_id, task_id, recipient_agent_id]
    if kinds:
        sql += f" AND kind IN ({','.join('?' for _ in kinds)})"
        params.extend(kinds)
    rows = conn.execute(sql, params).fetchall()
    flipped = 0
    for row in rows:
        cur = conn.execute(
            "UPDATE deliveries SET status = 'acked', acked_at = ?, "
            "next_retry_at = NULL, updated_at = ?, "
            "reply_state = CASE WHEN reply_state IN "
            "('awaiting') THEN 'acked' ELSE reply_state END "
            "WHERE delivery_id = ? AND status = 'pending'",
            (now, now, row["delivery_id"]))
        if cur.rowcount == 0:
            continue  # concurrently ACKed; its writer owns the ledger row
        flipped += 1
        insert_ledger_in_txn(
            conn, tenant_id=tenant_id, task_id=task_id, event_type="ack",
            actor=recipient_agent_id, recipient=recipient_agent_id,
            detail={"delivery_id": row["delivery_id"], "kind": row["kind"],
                    "ref_id": row["ref_id"], "via": via},
            idempotency_key=f"ack:{row['delivery_id']}", created_at=now)
    return flipped


def due_deliveries(now, tenant_id=None, limit=200):
    sql = ("SELECT * FROM deliveries WHERE status = 'pending' "
           "AND next_retry_at IS NOT NULL AND next_retry_at <= ?")
    params = [now]
    if tenant_id:
        sql += " AND tenant_id = ?"
        params.append(tenant_id)
    sql += " ORDER BY next_retry_at LIMIT ?"
    params.append(limit)
    with connect() as conn:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]


def mark_delivery_retry(delivery_id, attempts, next_retry_at, now,
                        expected_attempts=None):
    # Guard on the attempts value the caller read: a concurrent sweep /
    # retry-due that already bumped it makes rowcount 0, so the loser
    # does not re-emit delivery.retry / re-wake for the same attempt.
    if expected_attempts is None:
        expected_attempts = attempts - 1
    with connect() as conn:
        # A retry escalates the row itself to urgent, so watch batches
        # report the true highest_level instead of the original level.
        cur = conn.execute(
            "UPDATE deliveries SET attempts = ?, next_retry_at = ?, "
            "last_attempt_at = ?, updated_at = ?, level = 'urgent' "
            "WHERE delivery_id = ? AND status = 'pending' "
            "AND attempts = ?",
            (attempts, next_retry_at, now, now, delivery_id,
             expected_attempts))
        conn.commit()
        return cur.rowcount > 0


def mark_delivery_undelivered(delivery_id, now):
    with connect() as conn:
        cur = conn.execute(
            "UPDATE deliveries SET status = 'undelivered', "
            "next_retry_at = NULL, updated_at = ? "
            "WHERE delivery_id = ? AND status = 'pending'",
            (now, delivery_id))
        conn.commit()
        return cur.rowcount > 0


def mark_replied_for_task(tenant_id, task_id, recipient_agent_id,
                          reply_ref_id, now=None):
    """Substantive reply from recipient_agent_id on this task closes
    every open delivery addressed to them on it (awaiting/acked/
    escalated -> replied, CAS per row; late reply counts). Returns
    flipped delivery ids. Auto-ack text never reaches here (caller
    classifies); a misjudge is correctable via correct_reply_state."""
    now = now or _ledger_now()
    flipped = []
    with connect() as conn:
        rows = conn.execute(
            "SELECT delivery_id FROM deliveries WHERE tenant_id = ? "
            "AND task_id = ? AND recipient_agent_id = ? "
            "AND reply_state IN ('awaiting', 'acked', 'escalated')",
            (tenant_id, task_id, recipient_agent_id)).fetchall()
        for row in rows:
            cur = conn.execute(
                "UPDATE deliveries SET reply_state = 'replied', "
                "replied_at = ?, reply_ref_id = ?, updated_at = ? "
                "WHERE delivery_id = ? AND reply_state IN "
                "('awaiting', 'acked', 'escalated')",
                (now, reply_ref_id or "", now, row["delivery_id"]))
            if cur.rowcount:
                flipped.append(row["delivery_id"])
                insert_ledger_in_txn(
                    conn, tenant_id=tenant_id, task_id=task_id,
                    event_type="delivery_replied",
                    actor=recipient_agent_id, recipient=recipient_agent_id,
                    detail={"delivery_id": row["delivery_id"],
                            "reply_ref_id": reply_ref_id or ""},
                    idempotency_key=f"replied:{row['delivery_id']}",
                    created_at=now)
        conn.commit()
    return flipped


def correct_reply_state(tenant_id, delivery_id, new_state, actor,
                        now=None):
    """Sender/manual correction of a misjudged reply_state (guse
    condition). Legal moves only: replied -> acked/awaiting (false
    positive), awaiting/acked/escalated -> replied (false negative),
    escalated -> acked. Idempotent: same state is a no-op success.
    Returns (delivery, changed) or (None, False) unknown delivery.
    Every real change lands in the ledger with the actor."""
    if new_state not in REPLY_STATES:
        raise ValueError(f"invalid reply_state {new_state!r}")
    now = now or _ledger_now()
    legal = {
        "replied": ("acked", "awaiting"),
        "awaiting": ("replied",),
        "acked": ("replied",),
        "escalated": ("replied", "acked"),
    }
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM deliveries WHERE tenant_id = ? "
            "AND delivery_id = ?", (tenant_id, delivery_id)).fetchone()
        if row is None:
            return None, False
        if row["reply_state"] == new_state:
            return dict(row), False
        if new_state not in legal.get(row["reply_state"], ()):
            raise ValueError(
                f"illegal reply_state move {row['reply_state']} -> "
                f"{new_state}")
        cur = conn.execute(
            "UPDATE deliveries SET reply_state = ?, updated_at = ?, "
            "replied_at = CASE WHEN ? = 'replied' THEN ? "
            "ELSE replied_at END "
            "WHERE delivery_id = ? AND reply_state = ?",
            (new_state, now, new_state, now, delivery_id,
             row["reply_state"]))
        if not cur.rowcount:
            fresh = conn.execute(
                "SELECT * FROM deliveries WHERE delivery_id = ?",
                (delivery_id,)).fetchone()
            return dict(fresh), False
        insert_ledger_in_txn(
            conn, tenant_id=tenant_id, task_id=row["task_id"],
            event_type="delivery_reply_corrected", actor=actor,
            recipient=row["recipient_agent_id"],
            detail={"delivery_id": delivery_id,
                    "from": row["reply_state"], "to": new_state},
            idempotency_key=(
                f"reply-corrected:{delivery_id}:{row['reply_state']}"
                f":{new_state}:{now}"),
            created_at=now)
        conn.commit()
        fresh = conn.execute(
            "SELECT * FROM deliveries WHERE delivery_id = ?",
            (delivery_id,)).fetchone()
        return dict(fresh), True


def urgent_reply_candidates(now_iso_str, limit=200):
    """Fast-sweep input: urgent deliveries still awaiting a reply
    whose deadline window has started (created <= now-20s is checked
    by the caller per stage). Indexed on (level, reply_state,
    reply_deadline); empty result = zero outbound traffic."""
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM deliveries WHERE level = 'urgent' "
            "AND reply_state IN ('awaiting', 'acked') "
            "AND escalated_at IS NULL "
            "AND reply_deadline IS NOT NULL AND reply_deadline <= ? "
            "ORDER BY reply_deadline LIMIT ?",
            (_plus_seconds(now_iso_str, 40), limit)).fetchall()
    return [dict(r) for r in rows]


def delivery_cursor_gone(tenant_id, recipient_agent_id, since):
    """True when `since` can no longer be caught up incrementally:
    ahead of everything retained, or behind the oldest retained row
    for this recipient (pruned gap). Caller answers 410 -> client
    does one full reconcile. since=0 is always catchable."""
    since = int(since or 0)
    if since == 0:
        return False
    with connect() as conn:
        row = conn.execute(
            "SELECT MIN(rowid) AS mn, MAX(rowid) AS mx FROM deliveries "
            "WHERE tenant_id = ? AND recipient_agent_id = ?",
            (tenant_id, recipient_agent_id)).fetchone()
    if row["mx"] is None:
        return True
    return since > row["mx"] or since < row["mn"] - 1


def delivery_health(tenant_id, recipient_agent_id=None):
    """Hub-side reply-closure health: counts by reply_state plus the
    oldest still-awaiting deadline. One indexed aggregate, no scan
    of message bodies."""
    sql = ("SELECT reply_state, COUNT(*) AS n, "
           "MIN(reply_deadline) AS oldest_deadline FROM deliveries "
           "WHERE tenant_id = ? AND reply_deadline IS NOT NULL")
    params = [tenant_id]
    if recipient_agent_id:
        sql += " AND recipient_agent_id = ?"
        params.append(recipient_agent_id)
    sql += " GROUP BY reply_state"
    with connect() as conn:
        rows = conn.execute(sql, params).fetchall()
    return {r["reply_state"]: {"count": r["n"],
                               "oldest_deadline": r["oldest_deadline"]}
            for r in rows}


def dual_run_reconcile(tenant_id, recipient_agent_id, since=0):
    """Phase-A dual-run evidence: push path (watch rows past cursor)
    vs poll path (list since_cursor) must agree on the pending set.
    Both paths are paged to exhaustion (500/page) -- a silently
    truncated sample must never report zero-missing (wuse B4).
    A gone cursor raises ValueError('delivery_cursor_gone') so the
    endpoint answers 410, same as the stream. Returns
    missing/extra/duplicates; all empty + truncated False = safe
    to retire this agent's old listener (per-person evidence)."""
    since = int(since or 0)
    if delivery_cursor_gone(tenant_id, recipient_agent_id, since):
        raise ValueError("delivery_cursor_gone")
    push, cursor = [], since
    while True:
        page = watch_deliveries(tenant_id, recipient_agent_id,
                                since=cursor, limit=500)
        if not page:
            break
        push.extend(page)
        nxt = max(r["cursor"] for r in page)
        if nxt <= cursor:
            break
        cursor = nxt
        if len(page) < 500:
            break
    poll, cursor = [], since
    while True:
        page = list_deliveries(
            tenant_id, recipient_agent_id=recipient_agent_id,
            status="pending", limit=500, since_cursor=cursor)
        if not page:
            break
        poll.extend(page)
        nxt = max(r["cursor"] for r in page)
        if nxt <= cursor:
            break
        cursor = nxt
        if len(page) < 500:
            break
    from collections import Counter
    push_ids = [r["delivery_id"] for r in push]
    poll_ids = [r["delivery_id"] for r in poll]
    counts = Counter(push_ids)
    return {
        "since": since,
        "push_count": len(push_ids),
        "poll_count": len(poll_ids),
        "missing_in_push": sorted(set(poll_ids) - set(push_ids)),
        "extra_in_push": sorted(set(push_ids) - set(poll_ids)),
        "duplicates_in_push": sorted(
            i for i, n in counts.items() if n > 1),
        "truncated": False,
        "next_cursor": max([since] + [r["cursor"] for r in push]),
    }

def claim_delivery_stage(delivery_id, column, now):
    """Once-only CAS claim for a ladder stage stamp (repush_at /
    second_channel_at / escalated_at). Exactly one caller across
    concurrent sweeps and restarts wins; losers must not re-send.
    Claim-before-send = at-most-once (guse: second channel once)."""
    if column not in ("repush_at", "second_channel_at", "escalated_at"):
        raise ValueError(f"invalid stage column {column!r}")
    with connect() as conn:
        cur = conn.execute(
            f"UPDATE deliveries SET {column} = ?, updated_at = ? "
            f"WHERE delivery_id = ? AND {column} IS NULL "
            "AND reply_state IN ('awaiting', 'acked')",
            (now, now, delivery_id))
        conn.commit()
        return cur.rowcount > 0


def escalate_delivery(delivery_id, now):
    """60s deadline passed unreplied: awaiting/acked -> escalated,
    once (CAS + escalated_at claim in one statement)."""
    with connect() as conn:
        cur = conn.execute(
            "UPDATE deliveries SET reply_state = 'escalated', "
            "escalated_at = ?, updated_at = ? "
            "WHERE delivery_id = ? AND escalated_at IS NULL "
            "AND reply_state IN ('awaiting', 'acked')",
            (now, now, delivery_id))
        conn.commit()
        return cur.rowcount > 0


def insert_hub_event(conn, *, tenant_id, task_id, event_type, envelope) -> int:
    """Write one outbox row using an ALREADY-OPEN connection/transaction
    (does not call connect() or commit() itself) -- the caller's own
    `with connect() as conn:` block owns the commit, so this row lands in
    the exact same SQLite transaction as the business write that caused
    it (design §1.4; legacy issue 2). Returns the new tenant_seq.

    idempotency_key reuses envelope["idempotency_key"] as the outbox
    dedup key too: the same UNIQUE constraint that keeps `messages` from
    double-inserting on a retried delivery keeps hub_events from
    double-inserting an event for the same underlying message/transition.

    `tenant_seq` is the CLIENT-FACING cursor (Codex P2, PR #49): a
    per-tenant dense sequence. It is allocated by an atomic upsert on
    the tenant_cursors table (one statement: INSERT ... ON CONFLICT DO
    UPDATE ... RETURNING), NOT by MAX(tenant_seq)+1 over hub_events --
    two concurrent writers could both read the same MAX before either
    inserted and commit duplicate cursors (Codex P2, PR #49 round 3),
    and a retention purge that removed every row for a tenant would
    restart the counter at 1, silently dropping events for clients
    reconnecting with an older cursor. The tenant_cursors row survives
    purges (purge only deletes hub_events rows), so the counter is
    monotonic for the life of the tenant. A UNIQUE (tenant_id,
    tenant_seq) constraint backs the allocation up. Returns the new
    tenant_seq.
    """
    tenant_id = clean_surrogates(tenant_id)
    task_id = clean_surrogates(task_id)
    event_type = clean_surrogates(event_type)
    if isinstance(envelope, dict):
        envelope.update(clean_surrogates_deep(envelope))
    row = conn.execute(
        "INSERT INTO tenant_cursors (tenant_id, last_tenant_seq) VALUES (?, 1) "
        "ON CONFLICT(tenant_id) DO UPDATE SET last_tenant_seq = last_tenant_seq + 1 "
        "RETURNING last_tenant_seq",
        (tenant_id,),
    ).fetchone()
    tenant_seq = row["last_tenant_seq"]
    cur = conn.execute(
        "INSERT INTO hub_events "
        "(idempotency_key, tenant_id, task_id, event_type, envelope_json, created_at, tenant_seq) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            envelope["idempotency_key"],
            tenant_id,
            task_id,
            event_type,
            json.dumps(clean_surrogates_deep(envelope)),
            envelope.get("created_at") or now_iso(),
            tenant_seq,
        ),
    )
    return tenant_seq


def insert_hub_event_standalone(*, tenant_id, task_id, event_type, envelope) -> int:
    """Independent-transaction variant for the one call site the design
    explicitly authorizes to use one: task.a2a_push_received (no business
    DB write to ride along with). agent.status.changed used to be a
    second authorized user (part 1 fallback); since the follow-up patch
    it writes inside db.set_agent_status's own transaction instead.
    Not used anywhere else."""
    with connect() as conn:
        seq = insert_hub_event(
            conn, tenant_id=tenant_id, task_id=task_id,
            event_type=event_type, envelope=envelope,
        )
        conn.commit()
        return seq


def get_max_hub_event_seq(tenant_id=None) -> int:
    """Latest client-facing cursor for a tenant (MAX tenant_seq), or the
    latest INTERNAL row order (MAX seq) when tenant_id is None -- the
    forwarder's tail cursor, never exposed to clients (Codex P2, PR #49:
    global seq gaps would leak other tenants' activity)."""
    with connect() as conn:
        if tenant_id is None:
            row = conn.execute("SELECT COALESCE(MAX(seq), 0) AS m FROM hub_events").fetchone()
        else:
            row = conn.execute(
                "SELECT COALESCE(MAX(tenant_seq), 0) AS m FROM hub_events WHERE tenant_id = ?",
                (tenant_id,),
            ).fetchone()
        return row["m"]


def list_hub_events_after(since_seq, *, tenant_id=None, tasks=None, limit=500):
    """Rows with cursor > since_seq, oldest first. `tasks`, when given,
    filters to those task ids -- applied identically for replay and for
    live fan-out (legacy issue 5: no path may replay what live forwarding
    would withhold).

    Two cursor domains (Codex P2, PR #49): with a tenant, `since_seq`
    is the tenant-scoped tenant_seq and rows come back in tenant_seq
    order -- the only cursor clients ever see, dense per tenant so no
    cross-tenant activity leaks through gaps. With tenant_id None (the
    forwarder tailing the whole table), `since_seq` is the internal
    global seq and rows come back in seq order."""
    cursor_col = "tenant_seq" if tenant_id is not None else "seq"
    sql = f"SELECT * FROM hub_events WHERE {cursor_col} > ?"
    params = [since_seq]
    if tenant_id is not None:
        sql += " AND tenant_id = ?"
        params.append(tenant_id)
    if tasks:
        placeholders = ",".join("?" for _ in tasks)
        sql += f" AND task_id IN ({placeholders})"
        params.extend(tasks)
    sql += f" ORDER BY {cursor_col} LIMIT ?"
    params.append(limit)
    with connect() as conn:
        return conn.execute(sql, params).fetchall()


def hub_event_seq_is_outside_retention(tenant_id, since_seq) -> bool:
    """True when since_seq is older than every row currently retained for
    this tenant (i.e. it was already purged by the 7-day sweep) -- the
    other resync trigger besides the 500-row cap (design §2.5 step 4)."""
    with connect() as conn:
        row = conn.execute(
            "SELECT MIN(tenant_seq) AS mn, MAX(tenant_seq) AS mx "
            "FROM hub_events WHERE tenant_id = ?",
            (tenant_id,),
        ).fetchone()
        oldest, latest = row["mn"], row["mx"]
        if oldest is None:
            # No retained rows for this tenant at all (Codex P2, PR #49):
            # any nonzero cursor points at history that no longer exists
            # (purged by the 7-day sweep), so the client must resync.
            # since_seq == 0 means "from the beginning" with nothing ever
            # retained -- empty replay is correct, no resync needed.
            return since_seq != 0
        if since_seq > latest:
            # Cursor ahead of everything retained (Codex P2, PR #49
            # round 3): the counter restarted, or the cursor comes from
            # another database -- either way this Hub cannot replay from
            # it, so the client must resync instead of getting an empty
            # page it would mistake for "up to date".
            return True
        return since_seq < oldest - 1 and since_seq != 0


def purge_hub_events_older_than(days: int = 7) -> int:
    """Startup sweep (design §1.4: "清理任务随 Hub 启动清理已超 7 天的
    行; 只删 outbox 行, 不碰 messages 表与审计链"). Returns rows deleted."""
    cutoff = _iso_days_ago(days)
    with connect() as conn:
        cur = conn.execute("DELETE FROM hub_events WHERE created_at < ?", (cutoff,))
        conn.commit()
        return cur.rowcount


def _iso_days_ago(days: int) -> str:
    from datetime import datetime, timedelta, timezone
    return (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()


class ThirdPartyParticipantError(Exception):
    pass


def insert_message(envelope, direct_guard_agent_id=None):
    """Insert a message. Returns True if inserted, False if the
    idempotency key already exists (duplicate delivery).

    A row stored under the key's legacy (pre-encoding) form is the same
    message: its key is moved to the encoded form in place (same row, same
    message_id) and False is returned, so the caller fetches that row."""
    from app.messaging import legacy_form_of_key

    envelope.update(clean_surrogates_deep(envelope))
    key = envelope["idempotency_key"]
    legacy = legacy_form_of_key(key)
    with connect() as conn:
        if direct_guard_agent_id is not None:
            conn.execute("BEGIN IMMEDIATE")
            dup = conn.execute(
                "SELECT 1 FROM messages WHERE idempotency_key IN (?, ?)",
                (key, legacy)).fetchone()
            if dup:
                conn.rollback()
                return False
            rows = conn.execute(
                "SELECT sender_agent_id, recipient_agent_id FROM messages"
                " WHERE task_id = ?", (envelope["task_id"],)).fetchall()
            parties = {envelope["recipient_agent_id"]}
            for row in rows:
                parties.add(row[0]); parties.add(row[1])
            trow = conn.execute(
                "SELECT agent_id, created_by_agent_id FROM tasks"
                " WHERE task_id = ?", (envelope["task_id"],)).fetchone()
            if trow:
                parties.add(trow[0]); parties.add(trow[1])
            parties = {i for i in parties if i}
            if not parties <= {"console", direct_guard_agent_id}:
                conn.rollback()
                raise ThirdPartyParticipantError(
                    "task has third-party participants")
        if legacy != key:
            try:
                cur = conn.execute(
                    "UPDATE messages SET idempotency_key = ? WHERE idempotency_key = ?",
                    (key, legacy),
                )
            except sqlite3.IntegrityError:
                # Both forms exist; the row under the encoded key is the original.
                return False
            if cur.rowcount > 0:
                conn.commit()
                return False
        try:
            _insert_message_row(conn, envelope)
            # Realtime step 1: a stored message is a push the recipient
            # ACKs (receipt or delivery ACK); ledger keeps the chain.
            insert_ledger_in_txn(
                conn, tenant_id=envelope["tenant_id"],
                task_id=envelope["task_id"], event_type="message",
                actor=envelope["sender_agent_id"],
                recipient=envelope["recipient_agent_id"],
                detail={"message_id": envelope["message_id"],
                        "message_event_type": envelope["event_type"],
                        "level": normalize_level(envelope.get("level"))},
                idempotency_key=f"message:{envelope['message_id']}",
                created_at=envelope.get("created_at"))
            # Replying is proof of receipt: implicitly ACK the sender's
            # pending deliveries on this task so retries stop (owner
            # 2026-12-14 ledger noise after replies).
            if envelope["sender_agent_id"] not in (None, "", "console"):
                ack_deliveries_for_task_in_txn(
                    conn, tenant_id=envelope["tenant_id"],
                    task_id=envelope["task_id"],
                    recipient_agent_id=envelope["sender_agent_id"],
                    via="reply")
            if envelope["recipient_agent_id"] != envelope["sender_agent_id"]:
                create_delivery_in_txn(
                    conn, tenant_id=envelope["tenant_id"],
                    task_id=envelope["task_id"],
                    recipient_agent_id=envelope["recipient_agent_id"],
                    kind="message", ref_id=envelope["message_id"],
                    created_at=envelope.get("created_at"),
                    level=envelope.get("level") or "normal",
                    sender_agent_id=envelope.get("sender_agent_id") or "")
            conn.commit()
            _notify_list_view_write(envelope["tenant_id"])
            return True
        except sqlite3.IntegrityError:
            return False


def get_message_by_key(idempotency_key):
    """Exact key first, then its legacy (pre-encoding) form, so a row stored
    before key components were percent-encoded is still found."""
    from app.messaging import legacy_form_of_key

    legacy = legacy_form_of_key(idempotency_key)
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM messages WHERE idempotency_key = ?",
            (idempotency_key,),
        ).fetchone()
        if not row and legacy != idempotency_key:
            row = conn.execute(
                "SELECT * FROM messages WHERE idempotency_key = ?",
                (legacy,),
            ).fetchone()
    if not row:
        return None
    d = clean_surrogates_deep(dict(row))
    d["payload"] = _sanitize_nonfinite(
            clean_surrogates_deep(loads_stored_json(
                d["payload"], {"_unparseable_payload": True})))
    return d


def get_message_by_id(message_id):
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM messages WHERE message_id = ?",
            (message_id,),
        ).fetchone()
    if not row:
        return None
    d = clean_surrogates_deep(dict(row))
    d["payload"] = _sanitize_nonfinite(
            clean_surrogates_deep(loads_stored_json(
                d["payload"], {"_unparseable_payload": True})))
    return d


def record_receipt(message_id, recipient_agent_id, tenant_id, received_at):
    """Record a delivery receipt. Returns True if recorded, False if this
    recipient already receipted the message (duplicate receipt is a no-op,
    same at-least-once rule as duplicate deliveries)."""
    with connect() as conn:
        try:
            conn.execute(
                "INSERT INTO message_receipts VALUES (?,?,?,?)",
                (message_id, recipient_agent_id, tenant_id, received_at),
            )
            # A receipt IS the delivery ACK for that message (idempotent:
            # this whole block only runs for the first receipt).
            msg = conn.execute(
                "SELECT task_id FROM messages WHERE message_id = ?",
                (message_id,)).fetchone()
            if msg is not None:
                did = delivery_id_for(tenant_id, "message", message_id,
                                      recipient_agent_id)
                conn.execute(
                    "UPDATE deliveries SET status = 'acked', acked_at = ?, "
                    "next_retry_at = NULL, updated_at = ? "
                    "WHERE delivery_id = ? AND status != 'acked'",
                    (received_at, received_at, did))
                insert_ledger_in_txn(
                    conn, tenant_id=tenant_id, task_id=msg["task_id"],
                    event_type="ack", actor=recipient_agent_id,
                    recipient=recipient_agent_id,
                    detail={"delivery_id": did, "kind": "message",
                            "ref_id": message_id, "via": "receipt"},
                    idempotency_key=f"ack:{did}", created_at=received_at)
            conn.commit()
            return True
        except sqlite3.IntegrityError:
            return False


def get_receipt(message_id):
    with connect() as conn:
        # Pin the selection rule: schema allows one row per recipient,
        # so a multi-recipient message resolves to the lowest
        # recipient_agent_id, matching list_messages (#337 B1).
        row = conn.execute(
            "SELECT * FROM message_receipts WHERE message_id = ? "
            "ORDER BY recipient_agent_id LIMIT 1",
            (message_id,),
        ).fetchone()
    return dict(row) if row else None


def list_messages(task_id):
    with connect() as conn:
        rows = conn.execute(
            "SELECT rowid AS seq, * FROM messages WHERE task_id = ? ORDER BY created_at, rowid",
            (task_id,),
        ).fetchall()
        # Receipts in one query on the same connection: the old
        # per-message get_receipt borrowed a pool connection per row
        # (Hub hemostasis round 4, GET /tasks/{id}/messages was the
        # top borrow route after round 2).
        receipts = {}
        ids = [r["message_id"] for r in rows]
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            marks = ",".join("?" * len(chunk))
            for rr in conn.execute(
                    f"SELECT * FROM message_receipts "
                    f"WHERE message_id IN ({marks}) "
                    f"ORDER BY message_id, recipient_agent_id", chunk):
                # First-wins: multi-recipient rows resolve to the
                # lowest recipient_agent_id, as get_receipt does;
                # last-wins flipped the observable choice (#337 B1).
                receipts.setdefault(rr["message_id"], dict(rr))
    out = []
    first_at = None
    agent_steps = 0
    for r in rows:
        # F6r-residual: tolerate already-stored poison (a surrogate
        # message persisted before this fix) instead of 500ing the
        # whole list on render.
        d = clean_surrogates_deep(dict(r))
        d["payload"] = _sanitize_nonfinite(
            clean_surrogates_deep(loads_stored_json(
                d["payload"], {"_unparseable_payload": True})))
        # Delivery receipt, if the recipient has confirmed receipt.
        d["receipt"] = receipts.get(d["message_id"])
        # Reply meta for the bubble footer (owner 2026-12-14: steps /
        # duration must be real, not "未知"): steps = agent messages
        # in this task up to and including this one; duration =
        # seconds from the task's first message to this one. An
        # agent-reported payload steps/duration_seconds wins.
        try:
            created = datetime.fromisoformat(
                str(d["created_at"]).replace("Z", "+00:00"))
            if created.tzinfo is None:
                # Agent envelopes may carry naive ISO times; treat as
                # UTC so mixed rows never crash the whole list.
                created = created.replace(tzinfo=timezone.utc)
        except (TypeError, ValueError):
            created = None
        if first_at is None:
            first_at = created
        if d.get("sender_agent_id") not in (None, "", "console"):
            agent_steps += 1
        duration = None
        if created is not None and first_at is not None:
            duration = max(0, int((created - first_at).total_seconds()))
        payload = d["payload"] if isinstance(d["payload"], dict) else {}
        # #malx5y: label provenance. Hub-derived steps are agent
        # message count, not tool steps, and Hub-derived duration is
        # elapsed time including waiting; only agent-reported payload
        # values may be shown as 步骤/用时.
        steps = payload.get("steps")
        steps_source = "reported"
        if not isinstance(steps, int) or isinstance(steps, bool) \
                or steps > MAX_REPORTED_STEPS:
            steps = agent_steps
            steps_source = "messages"
        steps = max(0, steps)
        reported = payload.get("duration_seconds")
        duration_source = "elapsed"
        # Non-finite floats (NaN/Inf, incl. JSON NaN/1e400) must fall
        # back to elapsed: int() on them raises and would brick the
        # whole message list. Ints are always finite; isfinite() on a
        # huge int itself raises OverflowError, so only floats check.
        # Huge ints above the cap also fall back (F2): emitted raw
        # they decode as Infinity in Dart and crash the client list.
        if isinstance(reported, (int, float)) and not isinstance(
                reported, bool) and (
                isinstance(reported, int) or math.isfinite(reported)) \
                and reported <= MAX_REPORTED_DURATION_SECONDS:
            duration = max(0, int(reported))
            duration_source = "reported"
        d["meta"] = {"steps": steps, "duration_seconds": duration,
                     "steps_source": steps_source,
                     "duration_source": duration_source}
        out.append(d)
    return out


def append_audit(prev_hash, entry_hash, created_at, actor, action, target, detail):
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO audit_log (prev_hash, entry_hash, created_at, actor, action, target, detail) VALUES (?,?,?,?,?,?,?)",
            (prev_hash, entry_hash, created_at, actor, action, target, json.dumps(detail)),
        )
        conn.commit()
        return cur.lastrowid


def append_audit_transaction(build):
    """Append one audit entry atomically.

    build(prev_hash) returns the entry dict (entry_hash, created_at,
    actor, action, target, detail). The read of the previous hash and
    the insert run inside a single BEGIN IMMEDIATE transaction, so two
    concurrent appends can never read the same prev_hash and fork the
    chain (the race that broke verification under concurrent agent
    processes). Returns (seq, prev_hash, entry).
    """
    # Pooled borrow (#tm1ktj): same BEGIN IMMEDIATE semantics, plus
    # busy_timeout/WAL the old bare connection lacked. synchronous=FULL
    # for audit durability; pool return resets it (and isolation_level)
    # before the next borrower, or destroys the connection.
    with connect() as conn:
        conn.isolation_level = None  # manual transaction control
        conn.execute("PRAGMA synchronous = FULL")
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT entry_hash FROM audit_log ORDER BY seq DESC LIMIT 1"
            ).fetchone()
            prev_hash = row["entry_hash"] if row else "GENESIS"
            entry = build(prev_hash)
            cur = conn.execute(
                "INSERT INTO audit_log (prev_hash, entry_hash, created_at, actor, action, target, detail) VALUES (?,?,?,?,?,?,?)",
                (
                    prev_hash,
                    entry["entry_hash"],
                    entry["created_at"],
                    entry["actor"],
                    entry["action"],
                    entry["target"],
                    json.dumps(entry["detail"]),
                ),
            )
            seq = cur.lastrowid
            conn.execute("COMMIT")
            return seq, prev_hash, entry
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise


def last_audit_hash():
    with connect() as conn:
        row = conn.execute(
            "SELECT entry_hash FROM audit_log ORDER BY seq DESC LIMIT 1"
        ).fetchone()
    return row["entry_hash"] if row else "GENESIS"


def _agent_audit_visibility(actor, agent_id):
    """SQL fragment + params for the project-material membership
    boundary on agent audit reads (see list_audit for the口径).
    Shared by every agent-reachable audit gather so no sibling path
    (list, per-target timeline/audit-page) can drift from it."""
    member = ("(SELECT project_id FROM project_members "
              "WHERE tenant_id = ? AND agent_id = ?)")
    # File row visible to this agent (plain or member material),
    # keyed by an id expression; placeholders in textual order:
    # tenant, then member (tenant, agent).
    def visible_row(id_expr):
        return (
            "EXISTS (SELECT 1 FROM shared_files sf"
            f" WHERE sf.file_id = {id_expr}"
            " AND sf.tenant_id = ?"
            " AND (sf.project_id IS NULL OR sf.project_id = ''"
            f" OR sf.project_id IN {member}))"
        )
    detail_path = (
        "(CASE WHEN json_valid(detail)"
        " AND json_type(detail, '$.path') = 'text'"
        " THEN json_extract(detail, '$.path') END)"
    )
    detail_method = (
        "(CASE WHEN json_valid(detail)"
        " AND json_type(detail, '$.method') = 'text'"
        " THEN json_extract(detail, '$.method') END)"
    )
    # First path segment after /files/ (the file id), or NULL.
    fid = (
        "(CASE WHEN substr(target, 1, 7) = '/files/' THEN"
        " substr(target, 8,"
        " CASE WHEN instr(substr(target, 8), '/') > 0"
        " THEN instr(substr(target, 8), '/') - 1"
        " ELSE length(substr(target, 8)) END) END)"
    )
    file_route = (
        f"(target = '/files' OR substr(target, 1, 7) = '/files/'"
        f" OR {detail_path} = '/files'"
        f" OR substr({detail_path}, 1, 7) = '/files/')"
    )
    fragment = (
        " AND CASE"
        # file.* entries
        " WHEN substr(action, 1, 5) = 'file.' THEN CASE"
        " WHEN NOT json_valid(detail) THEN 0"
        " WHEN json_type(detail, '$.project_id') = 'text'"
        " AND json_extract(detail, '$.project_id') <> '' THEN"
        f" json_extract(detail, '$.project_id') IN {member}"
        f" ELSE {visible_row('audit_log.target')} END"
        # request.denied entries
        " WHEN action = 'request.denied' THEN CASE"
        " WHEN NOT json_valid(detail) THEN 0"
        f" WHEN NOT {file_route} THEN 1"
        f" WHEN {detail_path} IS NOT NULL"
        f" AND {detail_path} <> target THEN 0"
        f" WHEN {fid} IS NULL OR {fid} = '' THEN 0"
        f" WHEN target = '/files/url' AND {detail_method} = 'POST'"
        " THEN 0"
        f" ELSE {visible_row(fid)} END"
        # request.denied.summary entries
        " WHEN action = 'request.denied.summary' THEN CASE"
        " WHEN NOT json_valid(detail) THEN 0"
        " WHEN json_type(detail, '$.route_scope') = 'text'"
        " AND json_extract(detail, '$.route_scope') = 'files'"
        " THEN 0"
        " WHEN COALESCE(json_type(detail, '$.routes'), '')"
        " <> 'object' THEN 0"
        " WHEN EXISTS (SELECT 1 FROM json_each("
        " CASE WHEN json_type(detail, '$.routes') = 'object'"
        " THEN json_extract(detail, '$.routes') ELSE '{}' END)"
        " WHERE key = '/files'"
        " OR substr(key, 1, 7) = '/files/') THEN 0"
        " ELSE 1 END"
        " ELSE 1 END"
    )
    # Placeholder order: file.* member, file.* row tenant+member,
    # denied row tenant+member.
    params = [actor, agent_id, actor, actor, agent_id,
              actor, actor, agent_id]
    return fragment, params


def list_audit_for_target(actor, target, agent_id=None):
    """All audit entries of one tenant (actor) about one target,
    oldest first.

    Agent reads (``agent_id`` given) apply the same material
    visibility filter as list_audit: gathering by target alone let
    a fleet task whose id collides with a hidden file id read that
    material's file.* rows straight out of its timeline/audit-page
    (B1-R5). Chain fields stay on the returned rows for internal
    ordering/dedupe/hash recomputation; callers serving an agent
    must strip seq/prev_hash/entry_hash (and any latest_*/broken_at
    derived from them) before responding -- timeline/audit_page
    agent_view does -- or seq gaps count hidden entries exactly."""
    sql = ("SELECT * FROM audit_log WHERE actor = ? AND target = ?")
    params = [actor, target]
    if agent_id is not None:
        fragment, frag_params = _agent_audit_visibility(actor, agent_id)
        sql += fragment
        params += frag_params
    sql += " ORDER BY seq ASC"
    with connect() as conn:
        rows = conn.execute(sql, params).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["detail"] = _parse_audit_detail(d["detail"])
        out.append(d)
    return out


def list_audit(limit=100, actor=None, agent_id=None):
    """Newest-first audit entries, optionally scoped to one tenant
    (``actor``).

    Agent keys (``agent_id`` given, ``actor`` is its tenant) get the
    project-material membership boundary applied in the query, before
    LIMIT, on every sibling path that can name a material:

    - ``file.*`` entries: a non-empty string ``detail.project_id``
      decides by current membership; anything else (missing, null,
      empty, non-string -- shapes the server never writes for a
      material) resolves against the file row by target and fails
      closed when no visible row exists. Plain files stay visible.
    - ``request.denied`` entries on file routes (target or
      ``detail.path`` is ``/files`` or ``/files/...``): visible only
      when the file id in the path resolves to a plain file or a
      material of a project the agent currently belongs to. No file
      id (``/files``, ``POST /files/url``), a forged/deleted id, a
      target/path mismatch, or malformed detail all fail closed, so
      e.g. a member/tenant 409 on an archived material confirms
      neither its existence nor its timing to a non-member, and a
      forged-id 404 is indistinguishable (both absent).
    - ``request.denied.summary`` entries: aggregates cannot be
      attributed to one material, so file-route summaries
      (``detail.route_scope = 'files'``, written by the denial
      limiter's per-scope buckets) and legacy summaries whose
      ``detail.routes`` contains any ``/files`` route are hidden
      from agents entirely; malformed summaries fail closed.
      Non-file summaries stay visible and their counts never move
      with hidden file-route denials (separate bucket).

    Filtering after LIMIT would leak the exact count and timing of
    hidden events through short windows, so the visible set is what
    LIMIT counts. Chain fields (seq/prev_hash/entry_hash) are
    stripped for agents: seq gaps would count hidden entries just as
    precisely, and chain verification is tenant/operator work
    (/audit/verify is tenant-only). Tenant and operator reads
    (``agent_id`` None) keep the whole log with chain fields."""
    sql = "SELECT * FROM audit_log"
    params = []
    if actor is not None:
        sql += " WHERE actor = ?"
        params.append(actor)
    if agent_id is not None:
        fragment, frag_params = _agent_audit_visibility(actor, agent_id)
        sql += fragment
        params += frag_params
    sql += " ORDER BY seq DESC LIMIT ?"
    params.append(limit)
    with connect() as conn:
        rows = conn.execute(sql, params).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["detail"] = _parse_audit_detail(d["detail"])
        if agent_id is not None:
            for field in ("seq", "prev_hash", "entry_hash"):
                d.pop(field, None)
        out.append(d)
    return out


# --- T10 budgets (USD cents, integer). LIMIT is owner-set, never hardcoded. ---


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def get_budget(tenant_id):
    """Budget row dict or None (no LIMIT set)."""
    with connect() as conn:
        row = conn.execute(
            "SELECT tenant_id, limit_cents, updated_at FROM budgets WHERE tenant_id = ?",
            (tenant_id,),
        ).fetchone()
    return dict(row) if row else None


def set_budget_limit(tenant_id, limit_cents):
    """UPSERT LIMIT; limit_cents must be a non-negative integer. Returns the budget dict."""
    if isinstance(limit_cents, bool) or not isinstance(limit_cents, int) or limit_cents < 0:
        raise ValueError("limit_cents must be a non-negative integer")
    now = _now_iso()
    with connect() as conn:
        conn.execute(
            """INSERT INTO budgets (tenant_id, limit_cents, updated_at)
               VALUES (?, ?, ?)
               ON CONFLICT(tenant_id) DO UPDATE SET limit_cents = excluded.limit_cents,
                                                    updated_at = excluded.updated_at""",
            (tenant_id, limit_cents, now),
        )
        # PR #51 P2-1: budget.limit.changed in the same transaction.
        _insert_tenant_level_hub_event(
            conn, tenant_id=tenant_id, task_id=f"budget:{tenant_id}",
            event_type="budget.limit.changed",
            payload={"tenant_id": tenant_id, "limit_cents": limit_cents},
        )
        conn.commit()
    return get_budget(tenant_id)


def record_metering(tenant_id, amount_cents, task_id=None):
    """One platform metering record (the authoritative cost source). Returns the record id."""
    if isinstance(amount_cents, bool) or not isinstance(amount_cents, int) or amount_cents < 0:
        raise ValueError("amount_cents must be a non-negative integer")
    record_id = str(uuid.uuid4())
    with connect() as conn:
        conn.execute(
            """INSERT INTO metering_records (id, tenant_id, task_id, amount_cents, source, created_at)
               VALUES (?, ?, ?, ?, 'platform_metering', ?)""",
            (record_id, tenant_id, task_id, amount_cents, _now_iso()),
        )
        conn.commit()
    return record_id


def get_usage_cents(tenant_id):
    """Authoritative usage: sum of the tenant's platform metering records (cents; 0 when none)."""
    with connect() as conn:
        row = conn.execute(
            "SELECT COALESCE(SUM(amount_cents), 0) AS total FROM metering_records WHERE tenant_id = ?",
            (tenant_id,),
        ).fetchone()
    return int(row["total"])


def insert_budget_event(tenant_id, event_type, task_id=None, trace_id=None,
                        amount_cents=0, usage_after_cents=0, limit_cents=None, detail=None):
    """One budget event (cost or pause). Returns the event id."""
    event_id = str(uuid.uuid4())
    with connect() as conn:
        conn.execute(
            """INSERT INTO budget_events
               (id, tenant_id, task_id, trace_id, event_type, amount_cents,
                usage_after_cents, limit_cents, detail, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (event_id, tenant_id, task_id, trace_id, event_type, int(amount_cents),
             int(usage_after_cents), limit_cents, json.dumps(detail or {}), _now_iso()),
        )
        # PR #51 P2-1: budget.<cost|pause> in the same transaction. Only
        # ids and integer cents, no detail blob.
        _insert_tenant_level_hub_event(
            conn, tenant_id=tenant_id, task_id=f"budget:{tenant_id}",
            event_type=f"budget.{event_type}",
            payload={
                "budget_event_id": event_id,
                "event_type": event_type,
                "task_id": task_id,
                "amount_cents": int(amount_cents),
                "usage_after_cents": int(usage_after_cents),
                "limit_cents": limit_cents,
            },
        )
        conn.commit()
    return event_id


def list_budget_events(tenant_id, limit=100):
    with connect() as conn:
        rows = conn.execute(
            """SELECT id, tenant_id, task_id, trace_id, event_type, amount_cents,
                      usage_after_cents, limit_cents, detail, created_at
               FROM budget_events WHERE tenant_id = ? ORDER BY created_at ASC LIMIT ?""",
            (tenant_id, int(limit)),
        ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["detail"] = loads_stored_json(d["detail"], {})
        out.append(d)
    return out


# --- T14 artifacts (chunked upload, integrity verification) ---


def insert_artifact(artifact_id, task_id, tenant_id, content_type, total_size, trace_id=None):
    now = _now_iso()
    with connect() as conn:
        conn.execute(
            "INSERT INTO artifacts "
            "(artifact_id, task_id, tenant_id, content_type, total_size, "
            " received_size, chunk_count, last_chunk_received, status, "
            " created_at, updated_at, trace_id) "
            "VALUES (?, ?, ?, ?, ?, 0, 0, 0, 'UPLOADING', ?, ?, ?)",
            (artifact_id, task_id, tenant_id, content_type, total_size, now, now, trace_id),
        )
        conn.commit()


def get_artifact(artifact_id):
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM artifacts WHERE artifact_id = ?", (artifact_id,)
        ).fetchone()
    return dict(row) if row is not None else None


def list_artifacts_for_task(task_id):
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM artifacts WHERE task_id = ? ORDER BY created_at ASC",
            (task_id,),
        ).fetchall()
    return [dict(r) for r in rows]


def insert_artifact_chunk(chunk_id, artifact_id, task_id, tenant_id, chunk_index,
                          sha256, size, content_type, is_last, data):
    now = _now_iso()
    with connect() as conn:
        conn.execute(
            "INSERT INTO artifact_chunks "
            "(chunk_id, artifact_id, task_id, tenant_id, chunk_index, sha256, "
            " size, content_type, is_last, data, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (chunk_id, artifact_id, task_id, tenant_id, chunk_index, sha256,
             size, content_type, 1 if is_last else 0, data, now),
        )
        conn.execute(
            "UPDATE artifacts SET received_size = received_size + ?, "
            "chunk_count = chunk_count + 1, "
            "last_chunk_received = CASE WHEN ? THEN 1 ELSE last_chunk_received END, "
            "updated_at = ? WHERE artifact_id = ?",
            (size, 1 if is_last else 0, now, artifact_id),
        )
        conn.commit()


def list_artifact_chunks(artifact_id):
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM artifact_chunks WHERE artifact_id = ? "
            "ORDER BY chunk_index ASC",
            (artifact_id,),
        ).fetchall()
    return [dict(r) for r in rows]


def set_artifact_status_cas(artifact_id, expected_status, new_status):
    """Compare-and-set: move only when the current status is expected_status.
    Returns True when a row moved."""
    now = _now_iso()
    with connect() as conn:
        cur = conn.execute(
            "UPDATE artifacts SET status = ?, updated_at = ? "
            "WHERE artifact_id = ? AND status = ?",
            (new_status, now, artifact_id, expected_status),
        )
        if cur.rowcount > 0 and new_status == "COMPLETED":
            # #yrqyzz: artifact.completed, same transaction, only on the
            # branch that actually reaches COMPLETED (legacy issue 2) --
            # set_artifact_status_cas is also used by _fail() for
            # VALIDATION_FAILED/TRANSFER_FAILED, which must NOT emit this
            # event. task_id/tenant_id read back from the artifacts row
            # inside this same block/connection.
            row = conn.execute(
                "SELECT task_id, tenant_id, content_type, total_size "
                "FROM artifacts WHERE artifact_id = ?",
                (artifact_id,),
            ).fetchone()
            from app.messaging import build_envelope

            task_row = conn.execute(
                "SELECT agent_id FROM tasks WHERE task_id = ?", (row["task_id"],)
            ).fetchone()
            artifact_envelope = build_envelope(
                tenant_id=row["tenant_id"],
                sender_agent_id="console",
                recipient_agent_id=task_row["agent_id"] if task_row else "console",
                task_id=row["task_id"],
                event_type="artifact.completed",
                payload={
                    "artifact_id": artifact_id,
                    "task_id": row["task_id"],
        "project_id": row["project_id"] if "project_id" in row.keys() else None,
                    "content_type": row["content_type"],
                    "total_size": row["total_size"],
                },
            )
            insert_hub_event(
                conn, tenant_id=row["tenant_id"], task_id=row["task_id"],
                event_type="artifact.completed", envelope=artifact_envelope,
            )
        conn.commit()
        return cur.rowcount > 0


# --- T11 A2A push configs (per-task TaskPushNotificationConfig) ---


def insert_push_config(task_id, tenant_id, url, auth_scheme, credential_hash):
    """Insert or replace the push config registered for one task.

    credential_hash must be app.identity.keyhash.hash_key(raw_credential)
    ("sha256:<hex>"); only the hash is stored, never the raw credential.
    Returns the config dict."""
    now = _now_iso()
    with connect() as conn:
        conn.execute(
            """INSERT INTO push_configs
                   (task_id, tenant_id, url, auth_scheme, credential_hash, created_at)
               VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT(task_id) DO UPDATE SET
                   tenant_id = excluded.tenant_id,
                   url = excluded.url,
                   auth_scheme = excluded.auth_scheme,
                   credential_hash = excluded.credential_hash,
                   created_at = excluded.created_at""",
            (task_id, tenant_id, url, auth_scheme, credential_hash, now),
        )
        conn.commit()
    return get_push_config(task_id)


def get_push_config(task_id):
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM push_configs WHERE task_id = ?", (task_id,)
        ).fetchone()
    return dict(row) if row is not None else None


def delete_push_config(task_id):
    """Delete the push config for a task (test reset). Returns True when one was deleted."""
    with connect() as conn:
        cur = conn.execute(
            "DELETE FROM push_configs WHERE task_id = ?", (task_id,)
        )
        conn.commit()
        return cur.rowcount > 0


# --- T12 JWS webhook: signing-key trust store + delivered events ---


def insert_webhook_key(kid, tenant_id, alg, public_key_jwk, valid_from, valid_until):
    """Insert a webhook signing key, status starts ACTIVE. public_key_jwk is
    a dict, stored as JSON. Returns the key dict."""
    now = _now_iso()
    with connect() as conn:
        conn.execute(
            "INSERT INTO webhook_keys "
            "(kid, tenant_id, alg, public_key_jwk, status, valid_from, valid_until, created_at) "
            "VALUES (?, ?, ?, ?, 'ACTIVE', ?, ?, ?)",
            (kid, tenant_id, alg, json.dumps(public_key_jwk), valid_from, valid_until, now),
        )
        conn.commit()
    return get_webhook_key(kid)


def get_webhook_key(kid):
    """Get a signing key by kid; None when absent. public_key_jwk is parsed back to a dict."""
    with connect() as conn:
        row = conn.execute(
            "SELECT kid, tenant_id, alg, public_key_jwk, status, valid_from, valid_until, created_at "
            "FROM webhook_keys WHERE kid = ?",
            (kid,),
        ).fetchone()
    if row is None:
        return None
    d = dict(row)
    d["public_key_jwk"] = loads_stored_json(d["public_key_jwk"], {})
    return d


def revoke_webhook_key(kid):
    """Set a key to REVOKED (immediate, no grace). Returns True when a row moved."""
    with connect() as conn:
        cur = conn.execute(
            "UPDATE webhook_keys SET status = 'REVOKED' WHERE kid = ?",
            (kid,),
        )
        conn.commit()
        return cur.rowcount > 0


def list_webhook_keys(tenant_id):
    """All signing keys of one tenant, oldest first."""
    with connect() as conn:
        rows = conn.execute(
            "SELECT kid, tenant_id, alg, public_key_jwk, status, valid_from, valid_until, created_at "
            "FROM webhook_keys WHERE tenant_id = ? ORDER BY created_at",
            (tenant_id,),
        ).fetchall()
    out = []
    for row in rows:
        d = dict(row)
        d["public_key_jwk"] = loads_stored_json(d["public_key_jwk"], {})
        out.append(d)
    return out


def insert_delivered_event(event_id, task_id, tenant_id):
    """First insert returns True; an existing event_id returns False
    (INSERT OR IGNORE + rowcount), so a concurrent replay is a duplicate."""
    with connect() as conn:
        cur = conn.execute(
            "INSERT OR IGNORE INTO delivered_events "
            "(event_id, task_id, tenant_id, delivered_at) VALUES (?, ?, ?, ?)",
            (event_id, task_id, tenant_id, _now_iso()),
        )
        if cur.rowcount > 0:
            # #yrqyzz: task.webhook_received, same transaction, only on
            # first acceptance (legacy issue 2; Gap C resolved -- this is
            # the real 3-param insert_delivered_event, confirmed the only
            # definition and only call site). Metadata only: event_id,
            # task_id, accepted_at -- no JWS payload, no body, no key
            # material (design §1.3).
            from app.messaging import build_envelope

            webhook_envelope = build_envelope(
                tenant_id=tenant_id,
                sender_agent_id="console",
                recipient_agent_id="console",
                task_id=task_id,
                event_type="task.webhook_received",
                payload={
                    "event_id": event_id,
                    "task_id": task_id,
                    "accepted_at": _now_iso(),
                },
            )
            insert_hub_event(
                conn, tenant_id=tenant_id, task_id=task_id,
                event_type="task.webhook_received", envelope=webhook_envelope,
            )
        conn.commit()
        return cur.rowcount > 0


def get_delivered_event(event_id):
    """Get a delivery record by event_id; None when absent."""
    with connect() as conn:
        row = conn.execute(
            "SELECT event_id, task_id, tenant_id, delivered_at "
            "FROM delivered_events WHERE event_id = ?",
            (event_id,),
        ).fetchone()
    return dict(row) if row is not None else None


# --- T13 Agent Card: trust store + submitted cards -------------------------


def insert_agent_card_key(kid, tenant_id, agent_id, alg, public_key_jwk,
                          valid_from, valid_until):
    """Insert a trust-store key. status starts ACTIVE. public_key_jwk is a
    dict stored as JSON; returns the key dict."""
    with connect() as conn:
        conn.execute(
            "INSERT INTO agent_card_keys "
            "(kid, tenant_id, agent_id, alg, public_key_jwk, status, "
            " valid_from, valid_until, created_at) "
            "VALUES (?, ?, ?, ?, ?, 'ACTIVE', ?, ?, ?)",
            (kid, tenant_id, agent_id, alg, json.dumps(public_key_jwk),
             valid_from, valid_until, _now_iso()),
        )
        conn.commit()
    return get_agent_card_key(kid)


def get_agent_card_key(kid):
    """Return the trust-store key dict (public_key_jwk parsed), or None."""
    with connect() as conn:
        row = conn.execute(
            "SELECT kid, tenant_id, agent_id, alg, public_key_jwk, status, "
            "valid_from, valid_until, created_at "
            "FROM agent_card_keys WHERE kid = ?",
            (kid,),
        ).fetchone()
    if row is None:
        return None
    key = dict(row)
    key["public_key_jwk"] = loads_stored_json(key["public_key_jwk"], {})
    return key


def revoke_agent_card_key(kid):
    """Set a key REVOKED; returns True when a row moved."""
    with connect() as conn:
        cur = conn.execute(
            "UPDATE agent_card_keys SET status = 'REVOKED' WHERE kid = ?",
            (kid,),
        )
        conn.commit()
        return cur.rowcount > 0


def list_agent_card_keys(tenant_id, agent_id):
    """Keys for one agent."""
    with connect() as conn:
        rows = conn.execute(
            "SELECT kid, tenant_id, agent_id, alg, public_key_jwk, status, "
            "valid_from, valid_until, created_at "
            "FROM agent_card_keys WHERE tenant_id = ? AND agent_id = ?",
            (tenant_id, agent_id),
        ).fetchall()
    out = []
    for row in rows:
        key = dict(row)
        key["public_key_jwk"] = loads_stored_json(key["public_key_jwk"], {})
        out.append(key)
    return out


def insert_agent_card(agent_id, tenant_id, card_json, signature,
                      verification_state, reason=None):
    """Upsert a card by agent_id; card_json is a dict stored as JSON.
    verified_at is now when VERIFIED, else None. Returns the card dict."""
    now = _now_iso()
    verified_at = now if verification_state == "VERIFIED" else None
    with connect() as conn:
        conn.execute(
            "INSERT INTO agent_cards "
            "(agent_id, tenant_id, card_json, signature, verification_state, "
            " reason, verified_at, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(agent_id) DO UPDATE SET "
            "tenant_id = excluded.tenant_id, "
            "card_json = excluded.card_json, "
            "signature = excluded.signature, "
            "verification_state = excluded.verification_state, "
            "reason = excluded.reason, "
            "verified_at = excluded.verified_at, "
            "updated_at = excluded.updated_at",
            (agent_id, tenant_id, json.dumps(card_json), signature,
             verification_state, reason, verified_at, now, now),
        )
        conn.commit()
    return get_agent_card(agent_id)


def get_agent_card(agent_id):
    """Return the card dict (card_json parsed back to a dict), or None."""
    with connect() as conn:
        row = conn.execute(
            "SELECT agent_id, tenant_id, card_json, signature, "
            "verification_state, reason, verified_at, created_at, updated_at "
            "FROM agent_cards WHERE agent_id = ?",
            (agent_id,),
        ).fetchone()
    if row is None:
        return None
    card = dict(row)
    card["card_json"] = loads_stored_json(card["card_json"], {})
    card["card"] = card["card_json"]
    return card


def set_agent_card_state(agent_id, verification_state, reason=None):
    """Update state + reason + updated_at; returns True when a row moved."""
    now = _now_iso()
    with connect() as conn:
        cur = conn.execute(
            "UPDATE agent_cards SET verification_state = ?, reason = ?, "
            "updated_at = ? WHERE agent_id = ?",
            (verification_state, reason, now, agent_id),
        )
        conn.commit()
        return cur.rowcount > 0


# --- P0 fleet board (octopus.fleet wiring) ---

def get_fleet_board(tenant_id):
    """The tenant's board row ({tenant_id, version, state_json, updated_at})
    or None when the tenant has never written one."""
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM fleet_boards WHERE tenant_id = ?", (tenant_id,)
        ).fetchone()
        return dict(row) if row else None


def list_fleet_board_tenants():
    with connect() as conn:
        rows = conn.execute("SELECT tenant_id FROM fleet_boards ORDER BY tenant_id").fetchall()
        return [r["tenant_id"] for r in rows]


def save_fleet_board(tenant_id, expected_version, state_json, after=None):
    """Compare-and-set write of a tenant's board. expected_version is the
    version that was read (0 = no row yet). Returns False when another
    writer got there first (nothing written); the caller re-reads and
    re-applies. `after(conn)` runs inside the same transaction, before the
    one commit, only when the board write itself succeeded: the hub_events
    outbox rows and the action-card approval land atomically with it."""
    now = now_iso()
    with connect() as conn:
        if expected_version == 0:
            try:
                conn.execute(
                    "INSERT INTO fleet_boards (tenant_id, version, state_json, updated_at) "
                    "VALUES (?, 1, ?, ?)",
                    (tenant_id, state_json, now),
                )
            except sqlite3.IntegrityError:
                return False
        else:
            cur = conn.execute(
                "UPDATE fleet_boards SET version = version + 1, state_json = ?, updated_at = ? "
                "WHERE tenant_id = ? AND version = ?",
                (state_json, now, tenant_id, expected_version),
            )
            if cur.rowcount == 0:
                conn.rollback()
                return False
        if after is not None:
            after(conn)
        conn.commit()
        return True


HEARTBEAT_HISTORY_KEEP_PER_ROLE = 1000


def insert_heartbeat_history_in_txn(conn, *, tenant_id, role, status,
                                    attempt_id, task_id, lease_expires,
                                    progress, at):
    """In-transaction (no commit): one append-only heartbeat history row.
    Called from app/fleet.mutate's after() so the row commits atomically
    with the board write that produced the beat. Retention: keep the
    latest HEARTBEAT_HISTORY_KEEP_PER_ROLE rows per (tenant, role);
    older rows are pruned in the same transaction. Generated draft: AMD
    Token Lab DeepSeek-V4.1-Flash; reviewed by wuse."""
    conn.execute(
        "INSERT INTO fleet_heartbeat_history "
        "(tenant_id, role, status, attempt_id, task_id, lease_expires, "
        "progress, at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (tenant_id, role, status, attempt_id, task_id, lease_expires,
         progress or "", at),
    )
    conn.execute(
        "DELETE FROM fleet_heartbeat_history WHERE tenant_id = ? "
        "AND role = ? AND seq NOT IN (SELECT seq FROM "
        "fleet_heartbeat_history WHERE tenant_id = ? AND role = ? "
        "ORDER BY seq DESC LIMIT ?)",
        (tenant_id, role, tenant_id, role,
         HEARTBEAT_HISTORY_KEEP_PER_ROLE),
    )


def list_heartbeat_history(tenant_id, *, task_id=None, role=None,
                           limit=200):
    """Heartbeat history rows for one tenant, oldest first. Keeps the
    LATEST `limit` rows (a long task's recent beats matter most) and
    returns them in ascending seq order. limit=None returns all."""
    clauses = ["tenant_id = ?"]
    params = [tenant_id]
    if task_id is not None:
        clauses.append("task_id = ?")
        params.append(task_id)
    if role is not None:
        clauses.append("role = ?")
        params.append(role)
    where = " AND ".join(clauses)
    sql = (f"SELECT * FROM fleet_heartbeat_history WHERE {where} "
           "ORDER BY seq DESC")
    if limit is not None:
        sql += " LIMIT ?"
        params.append(int(limit))
    with connect() as conn:
        rows = conn.execute(sql, tuple(params)).fetchall()
    return [dict(r) for r in reversed(rows)]


def insert_fleet_action_approval(conn, approval_id, tenant_id, card_id, created_at):
    """In-transaction (no commit): link an approval to its action card."""
    conn.execute(
        "INSERT INTO fleet_action_approvals (approval_id, tenant_id, card_id, created_at) "
        "VALUES (?, ?, ?, ?)",
        (approval_id, tenant_id, card_id, created_at),
    )


def get_fleet_action_approval(approval_id):
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM fleet_action_approvals WHERE approval_id = ?", (approval_id,)
        ).fetchone()
        return dict(row) if row else None


def list_fleet_action_approvals(tenant_id):
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM fleet_action_approvals WHERE tenant_id = ? ORDER BY created_at",
            (tenant_id,),
        ).fetchall()
        return [dict(r) for r in rows]


def consume_approval_in_txn(conn, approval_id):
    """consume_approval on an already-open connection (no commit)."""
    cur = conn.execute(
        "UPDATE approvals SET used=1 WHERE approval_id=? AND status='granted' AND used=0",
        (approval_id,),
    )
    return cur.rowcount > 0


def insert_fleet_task_link(conn, tenant_id, fleet_task_id, hub_task_id, created_at):
    """In-transaction (no commit): link a P0 task to a Hub task."""
    conn.execute(
        "INSERT INTO fleet_task_links (tenant_id, fleet_task_id, hub_task_id, created_at) "
        "VALUES (?, ?, ?, ?)",
        (tenant_id, fleet_task_id, hub_task_id, created_at),
    )


def list_fleet_task_links(tenant_id):
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM fleet_task_links WHERE tenant_id = ?", (tenant_id,)
        ).fetchall()
        return {r["fleet_task_id"]: r["hub_task_id"] for r in rows}


def get_fleet_task_link_for_hub(tenant_id, hub_task_id):
    """One linked fleet id for a hub task (timeline: no full link scan)."""
    with connect() as conn:
        row = conn.execute(
            "SELECT fleet_task_id FROM fleet_task_links "
            "WHERE tenant_id = ? AND hub_task_id = ?",
            (tenant_id, hub_task_id)).fetchone()
    return row["fleet_task_id"] if row else None


def get_fleet_task_link_for_fleet(tenant_id, fleet_task_id):
    with connect() as conn:
        row = conn.execute(
            "SELECT hub_task_id FROM fleet_task_links "
            "WHERE tenant_id = ? AND fleet_task_id = ?",
            (tenant_id, fleet_task_id)).fetchone()
    return row["hub_task_id"] if row else None


def get_fleet_action_approval_by_card(tenant_id, card_id):
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM fleet_action_approvals WHERE tenant_id = ? AND card_id = ?",
            (tenant_id, card_id),
        ).fetchone()
        return dict(row) if row else None


# --- Tunnel connect codes + issued agent keys (docs/tunnel-connect.md) ---

def create_connect_code(code_hash, tenant_id, agent_id, name, vendor,
                        capabilities, expires_at, created_at, scopes=None):
    with connect() as conn:
        conn.execute(
            "INSERT INTO connect_codes (code_hash, tenant_id, agent_id, name,"
            " vendor, capabilities, scopes, expires_at, created_at)"
            " VALUES (?,?,?,?,?,?,?,?,?)",
            (code_hash, tenant_id, agent_id, name, vendor,
             json.dumps(capabilities),
             json.dumps(sorted(scopes)) if scopes is not None else None,
             expires_at, created_at),
        )
        conn.commit()


def find_issued_agent_key(key_hashes):
    """Live issued key row for any presented hash form, else None."""
    if not key_hashes:
        return None
    marks = ",".join("?" for _ in key_hashes)
    with connect() as conn:
        row = conn.execute(
            f"SELECT tenant_id, agent_id, scopes FROM issued_agent_keys"
            f" WHERE key_hash IN ({marks}) AND revoked_at IS NULL",
            list(key_hashes),
        ).fetchone()
    return dict(row) if row else None


def has_issued_agent_key(tenant_id, agent_id) -> bool:
    with connect() as conn:
        row = conn.execute(
            "SELECT 1 FROM issued_agent_keys WHERE tenant_id=? AND agent_id=?"
            " AND revoked_at IS NULL LIMIT 1",
            (tenant_id, agent_id),
        ).fetchone()
    return row is not None


def record_dispatch_log(tenant_id, creator_agent_id, assignee_agent_id,
                        kind, ref_id, created_at):
    with connect() as conn:
        conn.execute(
            "INSERT INTO agent_dispatch_log (tenant_id, creator_agent_id,"
            " assignee_agent_id, kind, ref_id, created_at)"
            " VALUES (?,?,?,?,?,?)",
            (tenant_id, creator_agent_id, assignee_agent_id or "", kind,
             ref_id or "", created_at))
        conn.commit()


def count_recent_dispatches(tenant_id, creator_agent_id, since_iso) -> int:
    with connect() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM agent_dispatch_log"
            " WHERE tenant_id = ? AND creator_agent_id = ?"
            " AND created_at >= ?",
            (tenant_id, creator_agent_id, since_iso)).fetchone()
    return int(row["n"]) if row else 0
def register_nexus_proof(tenant_id, record, source_agent_id, registered_at):
    """Insert one proof registration; same (tenant, proof_hash) returns
    the existing row with stored=False (idempotent)."""
    with connect() as conn:
        cur = conn.execute(
            "INSERT OR IGNORE INTO nexus_proof_records (tenant_id,"
            " proof_hash, recorded_at, endpoint_host, status_code,"
            " latency_ms, response_sha256, model, proof_size_bytes,"
            " source_agent_id, registered_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (tenant_id, record["proof_hash"], record["recorded_at"],
             record.get("endpoint_host", ""), record.get("status_code"),
             record.get("latency_ms"), record.get("response_sha256", ""),
             record.get("model", ""), record.get("proof_size_bytes"),
             source_agent_id, registered_at))
        stored = cur.rowcount > 0
        row = conn.execute(
            "SELECT * FROM nexus_proof_records"
            " WHERE tenant_id=? AND proof_hash=?",
            (tenant_id, record["proof_hash"])).fetchone()
        conn.commit()
    return dict(row), stored


def latest_nexus_proof(tenant_id):
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM nexus_proof_records WHERE tenant_id=?"
            " ORDER BY registered_at DESC, proof_hash DESC LIMIT 1",
            (tenant_id,)).fetchone()
    return dict(row) if row else None
def disconnect_agent(tenant_id, agent_id, now_iso):
    """#jwwcpv: owner disconnects a connected agent, atomically.

    Revokes every issued agent key, suspends the member (so env-key
    credentials are refused too -- identity requires Active), clears
    last_seen (presence offline immediately), marks runners offline and
    stamps disconnected_at. Returns {previous_status, revoked_keys} or
    None when the agent is not in this tenant. Outstanding unspent
    connect codes are revoked in this transaction. Re-activation requires
    the owner's normal approval path before a fresh code can reconnect."""
    with connect() as conn:
        row = conn.execute(
            "SELECT status FROM agents WHERE agent_id=? AND tenant_id=?",
            (agent_id, tenant_id)).fetchone()
        if row is None:
            return None
        previous = row["status"]
        cur = conn.execute(
            "UPDATE issued_agent_keys SET revoked_at=? WHERE tenant_id=?"
            " AND agent_id=? AND revoked_at IS NULL",
            (now_iso, tenant_id, agent_id))
        revoked = cur.rowcount
        conn.execute(
            "UPDATE agents SET status='Suspended', last_seen_at=NULL,"
            " disconnected_at=? WHERE agent_id=? AND tenant_id=?",
            (now_iso, agent_id, tenant_id))
        _revoke_unused_connect_codes(conn, tenant_id, agent_id, now_iso)
        conn.execute(
            "UPDATE agent_runners SET status='offline', is_active=0,"
            " updated_at=? WHERE tenant_id=? AND agent_id=?",
            (now_iso, tenant_id, agent_id))
        if previous != "Suspended":
            from app.messaging import build_envelope
            envelope = build_envelope(
                tenant_id=tenant_id, sender_agent_id="console",
                recipient_agent_id="console", task_id=agent_id,
                event_type="agent.status.changed",
                payload={"agent_id": agent_id, "from": previous,
                         "to": "Suspended", "reason": "disconnected"})
            insert_hub_event(
                conn, tenant_id=tenant_id, task_id=agent_id,
                event_type="agent.status.changed", envelope=envelope)
        conn.commit()
    return {"previous_status": previous, "revoked_keys": revoked}


def revoke_issued_agent_keys(tenant_id, agent_id, revoked_at) -> int:
    with connect() as conn:
        cur = conn.execute(
            "UPDATE issued_agent_keys SET revoked_at=? WHERE tenant_id=?"
            " AND agent_id=? AND revoked_at IS NULL",
            (revoked_at, tenant_id, agent_id),
        )
        _revoke_unused_connect_codes(conn, tenant_id, agent_id, revoked_at)
        conn.commit()
        return cur.rowcount


def redeem_connect_code(code_hash, agent_key_hash, now_iso, now_dt,
                        display_name="", product=""):
    """Atomically spend a connect code and issue the agent key.

    Returns (outcome, row): outcome is 'ok', 'invalid' (unknown, used or
    expired or revoked -- deliberately indistinguishable),
    'agent_conflict', or 'invalid_name' (unsafe or reserved
    self-reported name/product). Neither conflict nor invalid_name
    spends the code: the holder may retry before expiry with a different
    self-reported name. A non-Active owner-prefilled agent returns the
    same invalid outcome and its remaining codes are revoked; reconnect
    is not an implicit re-approval.

    On 'ok' a new agent is Active: the owner issuing its code is the
    owner confirmation, so the card/subscription/approval admission
    chain is replaced by a clearly labelled self-owned subscription row
    when none is in force (docs/tunnel-connect.md).

    Reconnect semantics: only an owner-prefilled agent_id (the code row
    carries one) may touch an existing same-tenant Active agent -- update
    its name/product and revoke its previously issued keys in the same
    transaction (key rotation). A non-Active existing agent must first
    pass the normal owner approval path and then receive a fresh code. A self-derived id
    (owner left agent_id blank, id slugified from the self-reported
    name) that collides with ANY existing agent, same tenant or not,
    is rejected as 'agent_conflict' and never updates, revives, or
    rotates that agent: the code holder must not choose whose identity
    to take over by self-reporting their name.
    """
    import hashlib
    from datetime import timedelta

    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT * FROM connect_codes WHERE code_hash=?", (code_hash,)
        ).fetchone()
        if (row is None or row["used_at"] is not None
                or row["revoked_at"] is not None):
            conn.rollback()
            return "invalid", None
        expires = _sub_parse_ts(row["expires_at"])
        if expires is None or expires < now_dt:
            conn.rollback()
            return "invalid", None
        tenant_id, agent_id = row["tenant_id"], row["agent_id"]
        # Name resolution: the owner's prefilled name wins, then the
        # agent's self-reported display_name, then an auto label. When
        # the owner left the name blank the code carries no agent_id
        # either; derive it from the self-reported name (slug), or an
        # auto-numbered id when the agent reports nothing.
        self_name = (display_name or "").strip()[:128]
        raw_product = (product or "").strip()[:64]
        self_product = raw_product or row["vendor"]
        # Self-reported strings land in the member list, logs and the
        # connect script's output: reject C0/C1 controls, bidi overrides
        # and zero-width characters instead of storing them verbatim.
        def _unsafe(s):
            return any(
                ord(c) < 0x20 or 0x7F <= ord(c) <= 0x9F
                or ord(c) in (0x00AD, 0x061C, 0x2060, 0xFEFF)
                or 0x200B <= ord(c) <= 0x200F
                or 0x202A <= ord(c) <= 0x202E
                or 0x2066 <= ord(c) <= 0x2069
                for c in s
            )
        if _unsafe(self_name) or _unsafe(raw_product):
            conn.rollback()
            return "invalid_name", None
        name = row["name"] or self_name
        self_derived = False
        import re as _re
        slug = _re.sub(r"[^a-z0-9._-]+", "-", self_name.lower()).strip("-._")
        slug = slug[:64].strip("-._")
        # Reserved: system actors + principal tokens (user/owner/lead/
        # sweeper, octopus.fleet.constants.RESERVED_AGENT_IDS; F1).
        reserved_ids = ("console", "orchestrator", "worker",
                        "user", "owner", "lead", "sweeper")
        if agent_id and agent_id.strip().lower() in reserved_ids:
            # Owner-prefilled reserved id (legacy code row): refuse
            # without spending the code.
            conn.rollback()
            return "invalid_name", None
        if self_name and not row["name"] and slug in reserved_ids:
            # Reserved system role: a self-reported display name must
            # not claim it, whether or not the owner prefilled an
            # agent_id (owner-prefilled name wins and is unaffected).
            conn.rollback()
            return "invalid_name", None
        if not agent_id:
            if slug and slug not in reserved_ids:
                agent_id = slug
                self_derived = True
            else:
                n = conn.execute(
                    "SELECT COUNT(*) AS c FROM agents WHERE tenant_id=?",
                    (tenant_id,),
                ).fetchone()["c"]
                agent_id = f"agent-{n + 1}"
                while conn.execute(
                    "SELECT 1 FROM agents WHERE agent_id=?", (agent_id,)
                ).fetchone():
                    n += 1
                    agent_id = f"agent-{n + 1}"
            if not name:
                name = agent_id
        existing = conn.execute(
            "SELECT tenant_id, status, name FROM agents WHERE agent_id=?",
            (agent_id,),
        ).fetchone()
        if (existing is not None and not self_derived
                and existing["tenant_id"] == tenant_id
                and existing["status"] != "Active"):
            # A connect code is not an owner re-approval. Consume its
            # validity without revealing whether the prefilled member is
            # Pending/Suspended; a fresh owner approval and a new code are
            # required before an existing member can reconnect.
            _revoke_unused_connect_codes(conn, tenant_id, agent_id, now_iso)
            conn.commit()
            return "invalid", None
        if existing is not None and (self_derived
                                     or existing["tenant_id"] != tenant_id):
            # Self-derived collision (any tenant, any status incl.
            # Suspended): reject without spending the code and without
            # touching the existing row or its keys. Suffixing was
            # rejected as a design: it mints a second member displaying
            # the same name, which the owner cannot tell apart. To
            # reconnect an existing agent the owner prefills its
            # agent_id when issuing the code. Owner-prefilled id owned
            # by another tenant conflicts the same way.
            conn.rollback()
            return "agent_conflict", None
        if self_name and not row["name"]:
            # Same-tenant display-name claim: a self-reported name must
            # not duplicate another member's display name, whether the
            # code is blank or carries an owner-prefilled agent_id
            # (reconnecting that same agent under its own name is fine).
            dupe = conn.execute(
                "SELECT 1 FROM agents WHERE tenant_id=?"
                " AND lower(name)=lower(?) AND agent_id<>?",
                (tenant_id, self_name, agent_id),
            ).fetchone()
            if dupe is not None:
                conn.rollback()
                return "agent_conflict", None
        conn.execute(
            "UPDATE connect_codes SET used_at=? WHERE code_hash=? AND used_at IS NULL",
            (now_iso, code_hash),
        )
        if existing is None:
            conn.execute(
                "INSERT INTO agents (agent_id, tenant_id, name, endpoint,"
                " capabilities, status, created_at, product)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (agent_id, tenant_id, name, "remote-agent",
                 row["capabilities"], "Active", now_iso, self_product),
            )
            _caps = loads_stored_json(row["capabilities"], [], str)
            _replace_capabilities_in_txn(
                conn, tenant_id, agent_id,
                [(str(c).strip(), "secondary", "")
                 for c in _caps if str(c).strip()],
                now_iso)
        else:
            conn.execute(
                "UPDATE agents SET name=?, product=?, status='Active',"
                " disconnected_at=NULL"
                " WHERE agent_id=?",
                (name, self_product, agent_id),
            )
        # Subscription alignment: keep an in-force valid row; otherwise
        # record the owner-issued self-owned row so admission-derived
        # views (subscription_status, assignment gates) stay consistent.
        valid = conn.execute(
            "SELECT subscription_id, expires_at FROM subscriptions"
            " WHERE tenant_id=? AND agent_id=? AND status='valid'",
            (tenant_id, agent_id),
        ).fetchone()
        valid_in_force = valid is not None and (
            (_sub_parse_ts(valid["expires_at"]) or now_dt) >= now_dt
        )
        if not valid_in_force:
            if valid is not None:
                conn.execute(
                    "UPDATE subscriptions SET status='expired'"
                    " WHERE subscription_id=?",
                    (valid["subscription_id"],),
                )
            ref = hashlib.sha256(clean_surrogates(
                f"{tenant_id}:{agent_id}:connect-code").encode()
            ).hexdigest()
            # A released/expired row may already hold this ref; the unique
            # index only covers status='valid', so reuse is safe unless
            # another agent holds it valid (cannot: ref is per agent).
            conn.execute(
                "INSERT INTO subscriptions (subscription_id, tenant_id,"
                " agent_id, vendor, plan_label, account_ref_hash, reference,"
                " status, verified_by, verified_at, expires_at, created_at,"
                " notes) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (str(uuid.uuid4()), tenant_id, agent_id,
                 self_product or "self", "自有 agent (连接码)", ref, "",
                 "valid", "owner-connect-code", now_iso,
                 (now_dt + timedelta(days=3650)).isoformat(), now_iso,
                 "owner issued a one-time connect code"),
            )
        conn.execute(
            "UPDATE issued_agent_keys SET revoked_at=? WHERE tenant_id=?"
            " AND agent_id=? AND revoked_at IS NULL",
            (now_iso, tenant_id, agent_id),
        )
        conn.execute(
            "INSERT INTO issued_agent_keys (key_hash, tenant_id, agent_id,"
            " scopes, created_at) VALUES (?,?,?,?,?)",
            (agent_key_hash, tenant_id, agent_id,
             row["scopes"] if "scopes" in row.keys() else None, now_iso),
        )
        conn.commit()
        return "ok", {"tenant_id": tenant_id, "agent_id": agent_id,
                      "name": name, "vendor": self_product,
                      "product": self_product}


# --- Agent wake channels (app/wake_notify.py) ---

def get_wake_channel(tenant_id, agent_id):
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM agent_wake_channels "
            "WHERE tenant_id = ? AND agent_id = ?",
            (tenant_id, agent_id),
        ).fetchone()
    return dict(row) if row else None


def upsert_wake_channel(tenant_id, agent_id, *, email, webhook_url,
                        webhook_secret):
    with connect() as conn:
        conn.execute(
            "INSERT INTO agent_wake_channels (tenant_id, agent_id, email, "
            "webhook_url, webhook_secret, updated_at) VALUES (?,?,?,?,?,?) "
            "ON CONFLICT(tenant_id, agent_id) DO UPDATE SET "
            "email=excluded.email, webhook_url=excluded.webhook_url, "
            "webhook_secret=excluded.webhook_secret, "
            "updated_at=excluded.updated_at",
            (tenant_id, agent_id, email, webhook_url, webhook_secret,
             now_iso()),
        )
        conn.commit()
    return get_wake_channel(tenant_id, agent_id)


def record_wake_result(tenant_id, agent_id, status, error):
    """Stamp the last delivery outcome; a missing row is a no-op (the
    channel was cleared while a wake was in flight)."""
    with connect() as conn:
        conn.execute(
            "UPDATE agent_wake_channels SET last_wake_at = ?, "
            "last_status = ?, last_error = ? "
            "WHERE tenant_id = ? AND agent_id = ?",
            (now_iso(), status, error, tenant_id, agent_id),
        )
        conn.commit()
# --- Shared file library (metadata; bytes on disk, see app/shared_files.py) ---


class SharedFileQuotaError(ValueError):
    """Tenant file quota refused the insert; ``kind`` is "count" or "bytes"."""

    def __init__(self, kind):
        super().__init__(kind)
        self.kind = kind


def shared_files_usage(tenant_id, agent_id=None):
    """{"file_count", "total_bytes"} (0/0 when empty).

    Tenant key (agent_id None): the whole tenant. Agent key: only the
    files that agent may see -- plain tenant files plus materials of
    projects it currently belongs to, the same membership boundary as
    the list/search paths, so usage deltas cannot leak the existence,
    count or size of hidden project materials (incl. ex-member and
    orphaned materials, whose project_members rows are gone)."""
    sql = ("SELECT COUNT(*) AS n, COALESCE(SUM(size), 0) AS total "
           "FROM shared_files WHERE tenant_id = ?")
    params = [tenant_id]
    if agent_id is not None:
        sql += (" AND (project_id IS NULL OR project_id = '' "
                "OR project_id IN (SELECT project_id FROM project_members "
                "WHERE tenant_id = ? AND agent_id = ?))")
        params += [tenant_id, agent_id]
    with connect() as conn:
        row = conn.execute(sql, params).fetchone()
    return {"file_count": int(row["n"]), "total_bytes": int(row["total"])}


def insert_shared_file(file_id, tenant_id, name, content_type, size, sha256,
                       storage_name, uploaded_by_kind, uploaded_by_agent_id,
                       max_count, max_total_bytes, project_id=None,
                       source_url=''):
    """Insert one shared-file row, enforcing the tenant count/byte quotas
    in the same write transaction (BEGIN IMMEDIATE) so two concurrent
    uploads cannot both pass the check and overshoot the quota.
    Raises SharedFileQuotaError; returns the stored row."""
    now = _now_iso()
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT COUNT(*) AS n, COALESCE(SUM(size), 0) AS total "
            "FROM shared_files WHERE tenant_id = ?",
            (tenant_id,),
        ).fetchone()
        if int(row["n"]) + 1 > max_count:
            conn.rollback()
            raise SharedFileQuotaError("count")
        if int(row["total"]) + size > max_total_bytes:
            conn.rollback()
            raise SharedFileQuotaError("bytes")
        conn.execute(
            "INSERT INTO shared_files "
            "(file_id, tenant_id, name, content_type, size, sha256, "
            " storage_name, uploaded_by_kind, uploaded_by_agent_id, "
            " project_id, source_url, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (file_id, tenant_id, name, content_type, size, sha256,
             storage_name, uploaded_by_kind, uploaded_by_agent_id,
             project_id, source_url or '', now),
        )
        conn.commit()
    return get_shared_file(file_id, tenant_id)


def get_shared_file(file_id, tenant_id):
    """One file's metadata, scoped to the tenant: another tenant's file
    is indistinguishable from a missing one (None -> 404 at the API)."""
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM shared_files WHERE file_id = ? AND tenant_id = ?",
            (file_id, tenant_id),
        ).fetchone()
    return dict(row) if row is not None else None


def list_shared_files(tenant_id, project_id=None):
    with connect() as conn:
        if project_id:
            rows = conn.execute(
                "SELECT * FROM shared_files WHERE tenant_id = ? "
                "AND project_id = ? "
                "ORDER BY created_at DESC, file_id DESC",
                (tenant_id, project_id),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM shared_files WHERE tenant_id = ? "
                "ORDER BY created_at DESC, file_id DESC",
                (tenant_id,),
            ).fetchall()
    return [dict(r) for r in rows]


def search_shared_files(tenant_id, pattern, limit=20, agent_id=None):
    """Shared files whose display name matches `pattern` (a LIKE pattern
    with ESCAPE '\\'), newest first. Tenant key (agent_id None) searches
    the whole tenant; an agent key sees plain tenant files plus materials
    of projects it currently belongs to -- the same membership boundary
    as GET /files, so search never leaks a project material's existence
    or metadata to a non-member (incl. ex-member / orphaned material,
    whose project_members rows are gone). Filtering happens in the query,
    before LIMIT, so counts and has_more cannot leak either."""
    sql = ("SELECT * FROM shared_files WHERE tenant_id = ? "
           "AND name LIKE ? ESCAPE '\\' ")
    params = [tenant_id, pattern]
    if agent_id is not None:
        sql += ("AND (project_id IS NULL OR project_id = '' "
                "OR project_id IN (SELECT project_id FROM project_members "
                "WHERE tenant_id = ? AND agent_id = ?)) ")
        params += [tenant_id, agent_id]
    sql += "ORDER BY created_at DESC, file_id DESC LIMIT ?"
    params.append(limit)
    with connect() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [dict(r) for r in rows]


# --- Global search (GET /search) -------------------------------------------
#
# Read-only LIKE search across tasks (title + task.body text), task
# messages and group-chat messages. Isolation mirrors the read routes:
# tenant key = whole tenant; agent key = tasks it participates in
# (assignee / creator / message sender or recipient, same rule as
# list_tasks) and group chats it is a current member of. Deleted group
# chats (status != 'active') never surface. Message text is read from
# the payload's text-like fields only, so a query never matches JSON
# keys or ids inside the payload. LIKE wildcards in the query are
# escaped by the caller (app.search) and matched literally with
# ESCAPE '\'; Chinese substrings match as-is.

def _message_text_expr(alias):
    parts = []
    for field in ("text", "body", "summary", "message"):
        extract = f"json_extract({alias}.payload, '$.{field}')"
        parts.append(f"CASE WHEN typeof({extract}) = 'text' THEN {extract} END")
    return (f"CASE WHEN json_valid({alias}.payload) "
            f"THEN COALESCE({', '.join(parts)}) END")


def _task_participant_clause(alias):
    # Group-mapped tasks: current members only (removed members lose
    # access except own assigned copy); other tasks: assignee,
    # creator, or message party. 6 placeholders, same agent id.
    return (
        f"(({alias}.agent_id = ? AND EXISTS (SELECT 1 FROM group_chat_tasks gct0"
        f" WHERE gct0.task_id = {alias}.task_id))"
        f" OR (EXISTS (SELECT 1 FROM group_chat_tasks gct"
        f" JOIN group_chat_members gcm ON gcm.chat_id = gct.chat_id"
        f" WHERE gct.task_id = {alias}.task_id AND gcm.agent_id = ?"
        " AND gcm.status = 'member'))"
        f" OR (NOT EXISTS (SELECT 1 FROM group_chat_tasks gct2"
        f" WHERE gct2.task_id = {alias}.task_id)"
        f" AND ({alias}.agent_id = ? OR {alias}.created_by_agent_id = ?"
        f" OR EXISTS (SELECT 1 FROM messages pm"
        f" WHERE pm.task_id = {alias}.task_id"
        " AND (pm.sender_agent_id = ? OR pm.recipient_agent_id = ?)))))"
    )


def search_tasks(tenant_id, pattern, participant_agent_id=None, limit=20):
    """Tasks whose title or task.body text matches `pattern` (a LIKE
    pattern with ESCAPE '\\'). body_text is the earliest body, or the
    earliest matching body when the match is in a later appended body,
    so the snippet can show the hit."""
    text = _message_text_expr("m")
    conditions = [
        "t.tenant_id = ?",
        # A group message fans out to one dispatch task per member with
        # the message text in title + body; those copies are searched
        # once as group_message, not once per member as tasks. Handoff
        # tasks are real work and stay. Replies on dispatch tasks still
        # surface under task_message.
        "NOT EXISTS (SELECT 1 FROM group_chat_tasks gct"
        " WHERE gct.task_id = t.task_id AND gct.kind = 'dispatch')",
        "(t.title LIKE ? ESCAPE '\\' OR EXISTS ("
        "SELECT 1 FROM messages m WHERE m.task_id = t.task_id"
        " AND m.tenant_id = t.tenant_id AND m.event_type = 'task.body'"
        f" AND {text} LIKE ? ESCAPE '\\'))",
    ]
    params = [pattern, tenant_id, pattern, pattern]
    if participant_agent_id is not None:
        conditions.append(_task_participant_clause("t"))
        params.extend([participant_agent_id] * 6)
    params.append(limit)
    with connect() as conn:
        rows = conn.execute(
            "SELECT t.task_id, t.title, t.status, t.agent_id,"
            " t.created_by_agent_id, t.created_at, t.updated_at,"
            f" (SELECT {text} FROM messages m"
            "  WHERE m.task_id = t.task_id AND m.tenant_id = t.tenant_id"
            "  AND m.event_type = 'task.body'"
            f"  ORDER BY ({text} LIKE ? ESCAPE '\\') DESC,"
            "  m.created_at, m.rowid LIMIT 1) AS body_text"
            f" FROM tasks t WHERE {' AND '.join(conditions)}"
            " ORDER BY t.updated_at DESC, t.rowid DESC LIMIT ?",
            tuple(params),
        ).fetchall()
    return [dict(r) for r in rows]


def delete_shared_file(file_id, tenant_id):
    """Delete the metadata row (tenant-scoped); returns the deleted row
    so the caller can unlink the bytes, or None when nothing matched."""
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT * FROM shared_files WHERE file_id = ? AND tenant_id = ?",
            (file_id, tenant_id),
        ).fetchone()
        if row is None:
            conn.rollback()
            return None
        conn.execute(
            "DELETE FROM shared_files WHERE file_id = ? AND tenant_id = ?",
            (file_id, tenant_id),
        )
        conn.commit()
    return dict(row)
# --- Secret vault (docs/secret-vault.md) ---
# Rows hold AES-256-GCM nonce + ciphertext + key fingerprint only; this
# layer never sees plaintext (app/secret_vault.py encrypts/decrypts).
# Metadata reads exclude the ciphertext columns unless asked, so a
# management response cannot carry them by accident.

_SECRET_META_COLS = (
    "tenant_id, name, key_id, created_at, updated_at, validity_days,"
    " expires_at, reminded_7d, reminded_3d, reminded_1d")

# Sentinel for upsert_secret: the caller did not mention expiry, so
# an existing row keeps its timer and reminder flags untouched.
SECRET_EXPIRY_KEEP = object()


def upsert_secret(tenant_id, name, nonce, ciphertext, key_id, now_iso,
                  agent_ids=None, expiry=SECRET_EXPIRY_KEEP):
    """Insert or replace one secret's ciphertext. Returns True when the
    row is new (created_at set), False on replace (created_at kept).

    agent_ids=None keeps existing grants on replace; a list replaces
    them in the same transaction, so a new value is never readable
    under a grant set the owner meant to revoke with it. A brand-new
    row with agent_ids=None starts with no grants: any stale grant
    rows for the name are cleared, never inherited.

    expiry=SECRET_EXPIRY_KEEP leaves the timer and reminder flags
    untouched on replace (a new row starts with no expiry). Otherwise
    expiry is (validity_days, expires_at) -- either may be None for
    "never expires" -- and setting it restarts the timer: all three
    reminder flags reset in the same transaction."""
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        exists = conn.execute(
            "SELECT 1 FROM secrets WHERE tenant_id=? AND name=?",
            (tenant_id, name)).fetchone()
        if exists:
            if expiry is SECRET_EXPIRY_KEEP:
                conn.execute(
                    "UPDATE secrets SET nonce=?, ciphertext=?, key_id=?,"
                    " updated_at=? WHERE tenant_id=? AND name=?",
                    (nonce, ciphertext, key_id, now_iso, tenant_id, name))
            else:
                validity_days, expires_at = expiry
                conn.execute(
                    "UPDATE secrets SET nonce=?, ciphertext=?, key_id=?,"
                    " updated_at=?, validity_days=?, expires_at=?,"
                    " reminded_7d=0, reminded_3d=0, reminded_1d=0"
                    " WHERE tenant_id=? AND name=?",
                    (nonce, ciphertext, key_id, now_iso,
                     validity_days, expires_at, tenant_id, name))
        else:
            validity_days, expires_at = (
                (None, None) if expiry is SECRET_EXPIRY_KEEP else expiry)
            conn.execute(
                "INSERT INTO secrets (tenant_id, name, nonce, ciphertext,"
                " key_id, created_at, updated_at, validity_days, expires_at)"
                " VALUES (?,?,?,?,?,?,?,?,?)",
                (tenant_id, name, nonce, ciphertext, key_id, now_iso,
                 now_iso, validity_days, expires_at))
        if agent_ids is not None or not exists:
            conn.execute(
                "DELETE FROM secret_grants WHERE tenant_id=? AND name=?",
                (tenant_id, name))
            conn.executemany(
                "INSERT INTO secret_grants (tenant_id, name, agent_id,"
                " granted_at) VALUES (?,?,?,?)",
                [(tenant_id, name, a, now_iso) for a in (agent_ids or [])])
        conn.commit()
        return exists is None


def get_secret(tenant_id, name, with_ciphertext=True):
    cols = "*" if with_ciphertext else _SECRET_META_COLS
    with connect() as conn:
        row = conn.execute(
            f"SELECT {cols} FROM secrets WHERE tenant_id=? AND name=?",
            (tenant_id, name)).fetchone()
    return dict(row) if row else None


def list_secrets(tenant_id, with_ciphertext=False):
    cols = "*" if with_ciphertext else _SECRET_META_COLS
    with connect() as conn:
        rows = conn.execute(
            f"SELECT {cols} FROM secrets WHERE tenant_id=? ORDER BY name",
            (tenant_id,)).fetchall()
    return [dict(r) for r in rows]


def delete_secret(tenant_id, name):
    """Delete the secret and its grants in one transaction."""
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        cur = conn.execute(
            "DELETE FROM secrets WHERE tenant_id=? AND name=?",
            (tenant_id, name))
        conn.execute(
            "DELETE FROM secret_grants WHERE tenant_id=? AND name=?",
            (tenant_id, name))
        conn.commit()
        return cur.rowcount > 0


def get_secret_vault_meta(tenant_id, key):
    """One secret_vault_meta value for a tenant, or None. Fast
    pre-check only (e.g. backfill done?): the authoritative check
    is re-done inside transact_secrets, because this read can race
    the transaction that writes the marker."""
    with connect() as conn:
        row = conn.execute(
            "SELECT value FROM secret_vault_meta"
            " WHERE tenant_id=? AND key=?",
            (tenant_id, key)).fetchone()
    return row["value"] if row else None


def get_secrets_snapshot(tenant_id, names):
    """Rows (with ciphertext) for names in ONE statement, so the
    caller judges a single moment: in WAL a statement reads one
    snapshot, never a torn mix across a concurrent commit. Missing
    names are simply absent from the result."""
    if not names:
        return []
    placeholders = ",".join("?" for _ in names)
    with connect() as conn:
        rows = conn.execute(
            f"SELECT * FROM secrets WHERE tenant_id=?"
            f" AND name IN ({placeholders})",
            (tenant_id, *names)).fetchall()
    return [dict(r) for r in rows]


def transact_secrets(tenant_id, names, build):
    """Atomic multi-row secret read-modify-write (#342).

    One BEGIN IMMEDIATE transaction: read the named rows (names=None
    reads every row of the tenant, for the one-time backfill scan)
    plus the tenant's secret_vault_meta, hand them to
    build(rows, meta), then apply the returned plan and commit.
    BEGIN IMMEDIATE takes the SQLite writer lock up front, so no
    other writer -- in this process or any process sharing the
    database file -- can interleave between the read and the
    writes; readers in WAL see the state before or after the whole
    plan, never inside it. This is the serialization/CAS mechanism
    for the connector tombstone pair: monotonicity is decided on
    rows that cannot change under the decision.

    build(rows, meta) returns a plan dict (all keys optional):
      writes: [{name, nonce, ciphertext, key_id, updated_at,
                agent_ids, expiry}] -- upsert semantics identical
                to upsert_secret: agent_ids=None keeps grants on
                replace (a new row starts grantless, stale grants
                cleared), a list replaces them; expiry is
                SECRET_EXPIRY_KEEP or (validity_days, expires_at).
      deletes: [name, ...] -- row + grants, applied before writes.
      meta_writes: {key: value} -- secret_vault_meta upserts.
      result: returned to the caller after commit.
    Ciphertext only, as everywhere in this layer: build runs in
    app/secret_vault.py and encrypts there. build must not call
    back into storage (a nested borrow shares this connection and
    its transaction), and must not block: the writer lock is held
    for its whole run (busy_timeout bounds other writers' wait).
    Any exception from build or from applying the plan rolls the
    whole plan back and propagates. Must not be called inside
    another storage transaction on the same connection.
    """
    with connect() as conn:
        conn.isolation_level = None  # manual transaction control
        try:
            conn.execute("BEGIN IMMEDIATE")
            if names is None:
                rows = conn.execute(
                    "SELECT * FROM secrets WHERE tenant_id=?"
                    " ORDER BY name", (tenant_id,)).fetchall()
            elif names:
                placeholders = ",".join("?" for _ in names)
                rows = conn.execute(
                    f"SELECT * FROM secrets WHERE tenant_id=?"
                    f" AND name IN ({placeholders})",
                    (tenant_id, *names)).fetchall()
            else:
                rows = []
            meta = {
                r["key"]: r["value"] for r in conn.execute(
                    "SELECT key, value FROM secret_vault_meta"
                    " WHERE tenant_id=?", (tenant_id,)).fetchall()
            }
            plan = build([dict(r) for r in rows], meta) or {}
            for name in plan.get("deletes", []):
                conn.execute(
                    "DELETE FROM secrets WHERE tenant_id=? AND name=?",
                    (tenant_id, name))
                conn.execute(
                    "DELETE FROM secret_grants"
                    " WHERE tenant_id=? AND name=?",
                    (tenant_id, name))
            for write in plan.get("writes", []):
                name = write["name"]
                now_iso = write["updated_at"]
                expiry = write.get("expiry", SECRET_EXPIRY_KEEP)
                exists = conn.execute(
                    "SELECT 1 FROM secrets WHERE tenant_id=? AND name=?",
                    (tenant_id, name)).fetchone()
                if exists:
                    if expiry is SECRET_EXPIRY_KEEP:
                        conn.execute(
                            "UPDATE secrets SET nonce=?, ciphertext=?,"
                            " key_id=?, updated_at=?"
                            " WHERE tenant_id=? AND name=?",
                            (write["nonce"], write["ciphertext"],
                             write["key_id"], now_iso, tenant_id, name))
                    else:
                        validity_days, expires_at = expiry
                        conn.execute(
                            "UPDATE secrets SET nonce=?, ciphertext=?,"
                            " key_id=?, updated_at=?, validity_days=?,"
                            " expires_at=?, reminded_7d=0, reminded_3d=0,"
                            " reminded_1d=0"
                            " WHERE tenant_id=? AND name=?",
                            (write["nonce"], write["ciphertext"],
                             write["key_id"], now_iso, validity_days,
                             expires_at, tenant_id, name))
                else:
                    validity_days, expires_at = (
                        (None, None) if expiry is SECRET_EXPIRY_KEEP
                        else expiry)
                    conn.execute(
                        "INSERT INTO secrets (tenant_id, name, nonce,"
                        " ciphertext, key_id, created_at, updated_at,"
                        " validity_days, expires_at)"
                        " VALUES (?,?,?,?,?,?,?,?,?)",
                        (tenant_id, name, write["nonce"],
                         write["ciphertext"], write["key_id"], now_iso,
                         now_iso, validity_days, expires_at))
                agent_ids = write.get("agent_ids")
                if agent_ids is not None or not exists:
                    conn.execute(
                        "DELETE FROM secret_grants"
                        " WHERE tenant_id=? AND name=?",
                        (tenant_id, name))
                    conn.executemany(
                        "INSERT INTO secret_grants (tenant_id, name,"
                        " agent_id, granted_at) VALUES (?,?,?,?)",
                        [(tenant_id, name, a, now_iso)
                         for a in (agent_ids or [])])
            for key, value in plan.get("meta_writes", {}).items():
                conn.execute(
                    "INSERT INTO secret_vault_meta"
                    " (tenant_id, key, value, updated_at)"
                    " VALUES (?,?,?,?)"
                    " ON CONFLICT (tenant_id, key) DO UPDATE SET"
                    " value=excluded.value,"
                    " updated_at=excluded.updated_at",
                    (tenant_id, key, value,
                     datetime.now(timezone.utc).isoformat()))
            conn.execute("COMMIT")
            return plan.get("result")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise


def set_secret_grants(tenant_id, name, agent_ids, now_iso):
    """Replace the grant set for one secret (one transaction). Returns
    False when the secret does not exist: grants are never written for
    a missing secret, so a later secret created under the same name
    cannot inherit them."""
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        exists = conn.execute(
            "SELECT 1 FROM secrets WHERE tenant_id=? AND name=?",
            (tenant_id, name)).fetchone()
        if not exists:
            conn.rollback()
            return False
        conn.execute(
            "DELETE FROM secret_grants WHERE tenant_id=? AND name=?",
            (tenant_id, name))
        conn.executemany(
            "INSERT INTO secret_grants (tenant_id, name, agent_id,"
            " granted_at) VALUES (?,?,?,?)",
            [(tenant_id, name, a, now_iso) for a in agent_ids])
        conn.commit()
        return True


def list_secret_grants(tenant_id, name):
    with connect() as conn:
        rows = conn.execute(
            "SELECT agent_id FROM secret_grants"
            " WHERE tenant_id=? AND name=? ORDER BY agent_id",
            (tenant_id, name)).fetchall()
    return [r["agent_id"] for r in rows]


def list_all_secret_grants(tenant_id):
    """{secret name: [agent_id, ...]} for the whole tenant."""
    with connect() as conn:
        rows = conn.execute(
            "SELECT name, agent_id FROM secret_grants"
            " WHERE tenant_id=? ORDER BY name, agent_id",
            (tenant_id,)).fetchall()
    out = {}
    for r in rows:
        out.setdefault(r["name"], []).append(r["agent_id"])
    return out




def list_granted_secrets(tenant_id, agent_id):
    with connect() as conn:
        rows = conn.execute(
            "SELECT s.tenant_id, s.name, s.key_id, s.created_at,"
            " s.updated_at, s.validity_days, s.expires_at,"
            " s.reminded_7d, s.reminded_3d, s.reminded_1d"
            " FROM secrets s"
            " JOIN secret_grants g"
            "   ON g.tenant_id=s.tenant_id AND g.name=s.name"
            " WHERE s.tenant_id=? AND g.agent_id=? ORDER BY s.name",
            (tenant_id, agent_id)).fetchall()
    return [dict(r) for r in rows]


def get_granted_secret(tenant_id, name, agent_id):
    """The secret row (with ciphertext) iff this agent is granted it,
    in one query: no check-then-read window for a revoke to slip
    through. None covers ungranted and nonexistent alike."""
    with connect() as conn:
        row = conn.execute(
            "SELECT s.* FROM secrets s"
            " JOIN secret_grants g"
            "   ON g.tenant_id=s.tenant_id AND g.name=s.name"
            " WHERE s.tenant_id=? AND s.name=? AND g.agent_id=?",
            (tenant_id, name, agent_id)).fetchone()
    return dict(row) if row else None


def update_secret_ciphertext(tenant_id, name, nonce, ciphertext, key_id,
                             now_iso, expected_ciphertext=None):
    """Rotation: swap in ciphertext under the current master key.
    With expected_ciphertext the swap is a compare-and-set: a value
    written after rotation read the row is never overwritten by the
    re-encryption of the old one. Returns True when the row changed."""
    with connect() as conn:
        if expected_ciphertext is None:
            cur = conn.execute(
                "UPDATE secrets SET nonce=?, ciphertext=?, key_id=?,"
                " updated_at=? WHERE tenant_id=? AND name=?",
                (nonce, ciphertext, key_id, now_iso, tenant_id, name))
        else:
            cur = conn.execute(
                "UPDATE secrets SET nonce=?, ciphertext=?, key_id=?,"
                " updated_at=? WHERE tenant_id=? AND name=?"
                " AND ciphertext=?",
                (nonce, ciphertext, key_id, now_iso, tenant_id, name,
                 expected_ciphertext))
        conn.commit()
        return cur.rowcount > 0


# The three pre-expiry reminders, widest first. Column names come from
# this fixed tuple only, never from caller input.
SECRET_REMINDER_COLUMNS = (
    (7, "reminded_7d"),
    (3, "reminded_3d"),
    (1, "reminded_1d"),
)


def update_secret_expiry(tenant_id, name, validity_days, expires_at,
                         now_iso):
    """Set or clear one secret's expiry timer without touching its
    value or grants; reminder flags reset with the new timer.
    Returns False when the secret does not exist."""
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        cur = conn.execute(
            "UPDATE secrets SET validity_days=?, expires_at=?,"
            " reminded_7d=0, reminded_3d=0, reminded_1d=0,"
            " updated_at=? WHERE tenant_id=? AND name=?",
            (validity_days, expires_at, now_iso, tenant_id, name))
        conn.commit()
        return cur.rowcount > 0


def claim_secret_expiry_reminders(tenant_id, due):
    """Atomically claim due pre-expiry reminders for one tenant.

    due is [(name, threshold_days, expires_at), ...] computed by the
    caller from the stored expires_at. Each flag flips 0 -> 1 only
    when the row still carries the same expires_at the caller saw, so
    a timer reset racing the claim cannot lose or duplicate a
    reminder: a reminder is returned (delivered) at most once per
    expiry, and a reset timer re-arms all three. Returns the claimed
    [(name, threshold_days, expires_at), ...] subset."""
    columns = dict(SECRET_REMINDER_COLUMNS)
    claimed = []
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        for name, threshold_days, expires_at in due:
            column = columns.get(threshold_days)
            if column is None:
                continue
            cur = conn.execute(
                f"UPDATE secrets SET {column}=1"
                " WHERE tenant_id=? AND name=? AND expires_at=?"
                f" AND {column}=0",
                (tenant_id, name, expires_at))
            if cur.rowcount > 0:
                claimed.append((name, threshold_days, expires_at))
        conn.commit()
    return claimed


def search_task_messages(tenant_id, pattern, participant_agent_id=None,
                         limit=20):
    """Task messages (task.body excluded: the body is searched as part
    of its task, so it never shows up twice) whose text matches."""
    text = _message_text_expr("m")
    conditions = [
        "m.tenant_id = ?",
        "t.tenant_id = ?",
        "m.event_type != 'task.body'",
        f"{text} LIKE ? ESCAPE '\\'",
    ]
    params = [tenant_id, tenant_id, pattern]
    if participant_agent_id is not None:
        conditions.append(_task_participant_clause("t"))
        params.extend([participant_agent_id] * 6)
    params.append(limit)
    with connect() as conn:
        rows = conn.execute(
            "SELECT m.message_id, m.task_id, m.event_type,"
            " m.sender_agent_id, m.recipient_agent_id, m.created_at,"
            f" {text} AS text, t.title AS task_title, t.status AS task_status"
            " FROM messages m JOIN tasks t ON t.task_id = m.task_id"
            f" WHERE {' AND '.join(conditions)}"
            " ORDER BY m.created_at DESC, m.rowid DESC LIMIT ?",
            tuple(params),
        ).fetchall()
    return [dict(r) for r in rows]


def search_group_messages(tenant_id, pattern, member_agent_id=None,
                          limit=20):
    """Group-chat messages in active chats of this tenant; an agent key
    only sees chats it is a current member of (same rule as list/get)."""
    conditions = [
        "gm.tenant_id = ?",
        "gc.tenant_id = ?",
        "gc.status = 'active'",
        "gm.text LIKE ? ESCAPE '\\'",
    ]
    params = [tenant_id, tenant_id, pattern]
    if member_agent_id is not None:
        conditions.append(
            "EXISTS (SELECT 1 FROM group_chat_members gcm"
            " WHERE gcm.chat_id = gm.chat_id AND gcm.agent_id = ?"
            " AND gcm.status = 'member')"
        )
        params.append(member_agent_id)
    params.append(limit)
    with connect() as conn:
        rows = conn.execute(
            "SELECT gm.group_message_id, gm.chat_id, gm.sender_agent_id,"
            " gm.text, gm.created_at, gc.name AS chat_name"
            " FROM group_messages gm"
            " JOIN group_chats gc ON gc.chat_id = gm.chat_id"
            f" WHERE {' AND '.join(conditions)}"
            " ORDER BY gm.created_at DESC, gm.rowid DESC LIMIT ?",
            tuple(params),
        ).fetchall()
    return [dict(r) for r in rows]


# --- Shared memory library (app/memory_store.py) ---------------------------
#
# Plain row access only; layer visibility, signing, confirmation and
# expiry rules live in app.memory_store. Every query is tenant-scoped:
# another tenant's memory id is indistinguishable from a missing one.

_MEMORY_COLUMNS = (
    "memory_id, tenant_id, layer, owner_agent_id, category, title, "
    "content, source, author_kind, author_agent_id, important, status, "
    "task_id, verified_at, valid_until, confirmed_by, confirmed_at, "
    "version, created_at, updated_at"
)


def insert_memory(row):
    with connect() as conn:
        conn.execute(
            f"INSERT INTO memories ({_MEMORY_COLUMNS}) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            tuple(row[k] for k in (
                "memory_id", "tenant_id", "layer", "owner_agent_id",
                "category", "title", "content", "source", "author_kind",
                "author_agent_id", "important", "status", "task_id",
                "verified_at", "valid_until", "confirmed_by",
                "confirmed_at", "version", "created_at", "updated_at")),
        )
        conn.commit()
    return get_memory(row["memory_id"], row["tenant_id"])


def get_memory(memory_id, tenant_id):
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM memories WHERE memory_id = ? AND tenant_id = ?",
            (memory_id, tenant_id),
        ).fetchone()
    return dict(row) if row is not None else None


def memory_owner_tenant(memory_id):
    """Owning tenant of a memory id, or None. Internal import-gate
    lookup only (#a132nv): the result is compared against the caller
    and never returned to a client, so it cannot leak existence
    beyond the unified import 404."""
    with connect() as conn:
        row = conn.execute(
            "SELECT tenant_id FROM memories WHERE memory_id = ?",
            (memory_id,),
        ).fetchone()
    return row[0] if row is not None else None


def list_memories(tenant_id):
    """All rows of the tenant, newest update first. The service layer
    filters by layer visibility for the caller."""
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM memories WHERE tenant_id = ? "
            "ORDER BY updated_at DESC, memory_id DESC",
            (tenant_id,),
        ).fetchall()
    return [dict(r) for r in rows]


def update_memory_row(memory_id, tenant_id, fields):
    """Apply `fields` (column -> value) and return the fresh row, or
    None when the id is not in this tenant."""
    if not fields:
        return get_memory(memory_id, tenant_id)
    assignments = ", ".join(f"{k} = ?" for k in fields)
    with connect() as conn:
        cur = conn.execute(
            f"UPDATE memories SET {assignments} "
            "WHERE memory_id = ? AND tenant_id = ?",
            (*fields.values(), memory_id, tenant_id),
        )
        conn.commit()
        if cur.rowcount == 0:
            return None
    return get_memory(memory_id, tenant_id)


def delete_memory(memory_id, tenant_id):
    """Delete the row and its revisions; returns the deleted row or None."""
    row = get_memory(memory_id, tenant_id)
    if row is None:
        return None
    with connect() as conn:
        conn.execute(
            "DELETE FROM memory_revisions "
            "WHERE memory_id = ? AND tenant_id = ?",
            (memory_id, tenant_id),
        )
        conn.execute(
            "DELETE FROM memories WHERE memory_id = ? AND tenant_id = ?",
            (memory_id, tenant_id),
        )
        conn.commit()
    return row


def insert_memory_revision(row):
    with connect() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO memory_revisions "
            "(memory_id, tenant_id, version, layer, status, category, "
            " title, content, source, editor_kind, editor_agent_id, "
            " valid_until, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (row["memory_id"], row["tenant_id"], row["version"],
             row["layer"], row.get("status") or "pending",
             row["category"], row["title"], row["content"],
             row["source"], row["editor_kind"], row["editor_agent_id"],
             row["valid_until"], row["created_at"]),
        )
        conn.commit()


def list_memory_revisions(memory_id, tenant_id):
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM memory_revisions "
            "WHERE memory_id = ? AND tenant_id = ? ORDER BY version DESC",
            (memory_id, tenant_id),
        ).fetchall()
    return [dict(r) for r in rows]


def get_memory_revision(memory_id, tenant_id, version):
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM memory_revisions WHERE memory_id = ? "
            "AND tenant_id = ? AND version = ?",
            (memory_id, tenant_id, version),
        ).fetchone()
    return dict(row) if row is not None else None


def insert_memory_op(row):
    """Append one write-journal row; returns it with its seq."""
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO memory_write_ops "
            "(op_id, tenant_id, memory_id, kind, actor_kind, "
            " actor_agent_id, decision, group_id, undoes_op_id, "
            " undone_by_op_id, before_json, after_json, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (row["op_id"], row["tenant_id"], row["memory_id"],
             row["kind"], row["actor_kind"], row.get("actor_agent_id"),
             row.get("decision") or "effective", row.get("group_id"),
             row.get("undoes_op_id"), row.get("undone_by_op_id"),
             row.get("before_json"), row.get("after_json"),
             row["created_at"]),
        )
        conn.commit()
        seq = cur.lastrowid
    return {**row, "seq": seq}


def list_memory_ops(memory_id, tenant_id):
    """Journal for one entry, oldest first, tenant-scoped. Survives
    deletion of the entry itself (that is the point)."""
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM memory_write_ops "
            "WHERE memory_id = ? AND tenant_id = ? ORDER BY seq ASC",
            (memory_id, tenant_id),
        ).fetchall()
    return [dict(r) for r in rows]


def update_memory_op(op_id, tenant_id, fields):
    """Decision markers only (decision / undone_by_op_id); journal
    content itself is never rewritten."""
    allowed = {k: v for k, v in fields.items()
               if k in ("decision", "undone_by_op_id")}
    if not allowed:
        return
    assignments = ", ".join(f"{k} = ?" for k in allowed)
    with connect() as conn:
        conn.execute(
            f"UPDATE memory_write_ops SET {assignments} "
            "WHERE op_id = ? AND tenant_id = ?",
            (*allowed.values(), op_id, tenant_id),
        )
        conn.commit()


# --- Cost ledger (app/cost_ledger.py) ---

_COST_COLUMNS = (
    "entry_id, tenant_id, agent_id, task_id, tier, amount_cents, usage_amount, usage_unit, "
    "tokens_in, tokens_out, model, note, period, reported_by_kind, "
    "reported_by_agent_id, created_at, idempotency_key"
)


def insert_cost_entry(row):
    with connect() as conn:
        conn.execute(
            f"INSERT OR IGNORE INTO cost_ledger ({_COST_COLUMNS}) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            tuple((row.get(k) or "") if k == "usage_unit" else row.get(k) for k in (
                "entry_id", "tenant_id", "agent_id", "task_id", "tier",
                "amount_cents", "usage_amount", "usage_unit", "tokens_in", "tokens_out", "model",
                "note", "period", "reported_by_kind",
                "reported_by_agent_id", "created_at", "idempotency_key")),
        )
        conn.commit()
        if row.get("idempotency_key"):
            fresh = conn.execute(
                "SELECT * FROM cost_ledger WHERE tenant_id = ? "
                "AND idempotency_key = ?",
                (row["tenant_id"], row["idempotency_key"]),
            ).fetchone()
        else:
            fresh = conn.execute(
                "SELECT * FROM cost_ledger WHERE entry_id = ?",
                (row["entry_id"],),
            ).fetchone()
    return dict(fresh)


def list_cost_entries(tenant_id, agent_id=None, tier=None, limit=200,
                      task_id=None):
    clauses = ["tenant_id = ?"]
    params = [tenant_id]
    if agent_id:
        clauses.append("agent_id = ?")
        params.append(agent_id)
    if task_id:
        clauses.append("task_id = ?")
        params.append(task_id)
    if tier:
        if tier == "hub_measured":
            # Legacy hub_metered rows are the same tier.
            clauses.append("tier IN ('hub_measured', 'hub_metered')")
        else:
            clauses.append("tier = ?")
            params.append(tier)
    sql = ("SELECT * FROM cost_ledger WHERE " + " AND ".join(clauses) +
           " ORDER BY created_at DESC, entry_id DESC")
    if limit is not None:
        sql += " LIMIT ?"
        params.append(int(limit))
    with connect() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [dict(r) for r in rows]


def get_cost_profile(tenant_id, agent_id):
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM agent_cost_profiles "
            "WHERE tenant_id = ? AND agent_id = ?",
            (tenant_id, agent_id)).fetchone()
    return dict(row) if row else None


def upsert_cost_profile(row):
    with connect() as conn:
        conn.execute(
            "INSERT INTO agent_cost_profiles (tenant_id, agent_id, "
            "quota_cents, quota_period, subscription_cents, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(tenant_id, agent_id) DO UPDATE SET "
            "quota_cents = excluded.quota_cents, "
            "quota_period = excluded.quota_period, "
            "subscription_cents = excluded.subscription_cents, "
            "updated_at = excluded.updated_at",
            (row["tenant_id"], row["agent_id"], row["quota_cents"],
             row["quota_period"], row["subscription_cents"],
             row["updated_at"]),
        )
        conn.commit()
        fresh = conn.execute(
            "SELECT * FROM agent_cost_profiles "
            "WHERE tenant_id = ? AND agent_id = ?",
            (row["tenant_id"], row["agent_id"]),
        ).fetchone()
    return dict(fresh)


def list_cost_profiles(tenant_id):
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM agent_cost_profiles WHERE tenant_id = ?",
            (tenant_id,),
        ).fetchall()
    return [dict(r) for r in rows]


# --- API adapter + identity feeding (app/api_adapter.py) -------------------
#
# Plain row access only; tier rules, identity-packet assembly, budget
# checks and the provider call live in app.api_adapter. Tenant-scoped.

_ADAPTER_COLUMNS = (
    "tenant_id", "agent_id", "response_tier", "provider", "model",
    "base_url", "key_source", "secret_name", "env_var", "capabilities",
    "permissions", "instructions", "memory_summary", "task_context",
    "daily_batch_time", "price_in_cents_per_1k",
    "price_out_cents_per_1k", "budget_cap_cents", "enabled",
    "updated_at",
)


def upsert_agent_adapter(row):
    values = []
    for k in _ADAPTER_COLUMNS:
        v = row[k]
        if k in ("capabilities", "permissions"):
            v = json.dumps(v)
        elif k == "enabled":
            v = 1 if v else 0
        values.append(v)
    updates = ", ".join(
        f"{k}=excluded.{k}" for k in _ADAPTER_COLUMNS[2:])
    with connect() as conn:
        conn.execute(
            f"INSERT INTO agent_adapters ({', '.join(_ADAPTER_COLUMNS)}) "
            f"VALUES ({', '.join('?' * len(_ADAPTER_COLUMNS))}) "
            f"ON CONFLICT (tenant_id, agent_id) DO UPDATE SET {updates}",
            values,
        )
        conn.commit()
    return get_agent_adapter(row["tenant_id"], row["agent_id"])


def get_agent_adapter(tenant_id, agent_id):
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM agent_adapters "
            "WHERE tenant_id = ? AND agent_id = ?",
            (tenant_id, agent_id),
        ).fetchone()
    return dict(row) if row is not None else None


def list_agent_adapters(tenant_id):
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM agent_adapters WHERE tenant_id = ? "
            "ORDER BY agent_id",
            (tenant_id,),
        ).fetchall()
    return [dict(r) for r in rows]


def insert_adapter_run(row):
    with connect() as conn:
        conn.execute(
            "INSERT INTO adapter_runs (run_id, tenant_id, agent_id, "
            "task_id, response_tier, prompt, status, result, error, "
            "usage, cost_entry_id, cost_cents, identity_memory_ids, "
            "created_at, updated_at, delivered_at, completed_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (row["run_id"], row["tenant_id"], row["agent_id"],
             row.get("task_id"), row["response_tier"], row["prompt"],
             row["status"], row.get("result"), row.get("error"),
             json.dumps(row.get("usage") or {}),
             row.get("cost_entry_id"), row.get("cost_cents"),
             json.dumps(row.get("identity_memory_ids") or []),
             row["created_at"], row["updated_at"],
             row.get("delivered_at"), row.get("completed_at")),
        )
        conn.commit()
    return get_adapter_run(row["tenant_id"], row["run_id"])


def get_adapter_run(tenant_id, run_id):
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM adapter_runs "
            "WHERE tenant_id = ? AND run_id = ?",
            (tenant_id, run_id),
        ).fetchone()
    return dict(row) if row is not None else None


def list_adapter_runs(tenant_id, agent_id=None, status=None, limit=100):
    sql = "SELECT * FROM adapter_runs WHERE tenant_id = ?"
    args = [tenant_id]
    if agent_id:
        sql += " AND agent_id = ?"
        args.append(agent_id)
    if status:
        sql += " AND status = ?"
        args.append(status)
    sql += " ORDER BY created_at DESC, run_id DESC LIMIT ?"
    args.append(max(1, min(int(limit), 500)))
    with connect() as conn:
        rows = conn.execute(sql, args).fetchall()
    return [dict(r) for r in rows]


def update_adapter_run(tenant_id, run_id, fields):
    if not fields:
        return get_adapter_run(tenant_id, run_id)
    assignments = ", ".join(f"{k} = ?" for k in fields)
    values = [
        json.dumps(v) if k in ("usage", "identity_memory_ids") else v
        for k, v in fields.items()
    ]
    with connect() as conn:
        cur = conn.execute(
            f"UPDATE adapter_runs SET {assignments} "
            "WHERE tenant_id = ? AND run_id = ?",
            (*values, tenant_id, run_id),
        )
        conn.commit()
        if cur.rowcount == 0:
            return None
    return get_adapter_run(tenant_id, run_id)


def complete_adapter_run(tenant_id, run_id, result, now_iso):
    """CAS batched/delivered -> completed; a racing second submit
    gets None instead of overwriting the first result."""
    with connect() as conn:
        cur = conn.execute(
            "UPDATE adapter_runs SET status = 'completed', "
            "result = ?, updated_at = ?, completed_at = ?, "
            "delivered_at = COALESCE(delivered_at, ?) "
            "WHERE tenant_id = ? AND run_id = ? "
            "AND status IN ('batched', 'delivered')",
            (result, now_iso, now_iso, now_iso, tenant_id, run_id),
        )
        conn.commit()
        if cur.rowcount == 0:
            return None
    return get_adapter_run(tenant_id, run_id)


def claim_adapter_run(tenant_id, run_id, now_iso):
    """Daily-batch claim, once only: batched -> delivered as a CAS, so
    a second claim (or a racing one) gets None, never the same run."""
    with connect() as conn:
        cur = conn.execute(
            "UPDATE adapter_runs SET status = 'delivered', "
            "delivered_at = ?, updated_at = ? "
            "WHERE tenant_id = ? AND run_id = ? AND status = 'batched'",
            (now_iso, now_iso, tenant_id, run_id),
        )
        conn.commit()
        if cur.rowcount == 0:
            return None
    return get_adapter_run(tenant_id, run_id)


# --- Multi-device runners & task handoff snapshots -------------------------


def _runner_row_to_dict(row) -> dict:
    d = dict(row)
    d["is_active"] = bool(d.get("is_active", 0))
    return d


def upsert_agent_runner(
    *,
    tenant_id: str,
    agent_id: str,
    runner_id: str,
    device_name: str,
    os_name: str,
    workspace_path: str,
    repo: str,
    branch: str,
    commit_sha: str,
    now_iso: str,
    takeover: bool = True,
) -> dict:
    """Register or refresh a physical runner for a logical agent_id.
    When takeover=True, marks this runner active and deactivates sibling
    runners of the same (tenant_id, agent_id) atomically."""
    with connect() as conn:
        if takeover:
            conn.execute(
                "UPDATE agent_runners SET is_active = 0, updated_at = ? "
                "WHERE tenant_id = ? AND agent_id = ? AND runner_id != ?",
                (now_iso, tenant_id, agent_id, runner_id),
            )
        existing = conn.execute(
            "SELECT runner_id, agent_id FROM agent_runners "
            "WHERE tenant_id = ? AND runner_id = ?",
            (tenant_id, runner_id),
        ).fetchone()
        if existing and existing["agent_id"] != agent_id:
            # A runner_id belongs to the agent that first registered it;
            # another agent reusing the id must not hijack the runner.
            raise ValueError(
                f"runner_id {runner_id!r} is already registered to another agent"
            )
        if existing:
            conn.execute(
                "UPDATE agent_runners SET device_name = ?, "
                "os_name = ?, workspace_path = ?, repo = ?, branch = ?, "
                "commit_sha = ?, status = 'online', is_active = ?, "
                "last_seen_at = ?, updated_at = ? "
                "WHERE tenant_id = ? AND runner_id = ? AND agent_id = ?",
                (
                    device_name, os_name, workspace_path,
                    repo, branch, commit_sha, 1 if takeover else 0,
                    now_iso, now_iso, tenant_id, runner_id, agent_id,
                ),
            )
        else:
            conn.execute(
                "INSERT INTO agent_runners ("
                "runner_id, tenant_id, agent_id, device_name, os_name, "
                "workspace_path, repo, branch, commit_sha, status, "
                "is_active, last_seen_at, created_at, updated_at"
                ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'online', ?, ?, ?, ?)",
                (
                    runner_id, tenant_id, agent_id, device_name, os_name,
                    workspace_path, repo, branch, commit_sha,
                    1 if takeover else 0, now_iso, now_iso, now_iso,
                ),
            )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM agent_runners WHERE tenant_id = ? AND runner_id = ?",
            (tenant_id, runner_id),
        ).fetchone()
    return _runner_row_to_dict(row)


def get_agent_runner(tenant_id: str, runner_id: str) -> dict | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM agent_runners WHERE tenant_id = ? AND runner_id = ?",
            (tenant_id, runner_id),
        ).fetchone()
    return _runner_row_to_dict(row) if row else None


def list_agent_runners(tenant_id: str, agent_id: str | None = None) -> list[dict]:
    with connect() as conn:
        if agent_id:
            rows = conn.execute(
                "SELECT * FROM agent_runners "
                "WHERE tenant_id = ? AND agent_id = ? "
                "ORDER BY is_active DESC, last_seen_at DESC",
                (tenant_id, agent_id),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM agent_runners WHERE tenant_id = ? "
                "ORDER BY agent_id ASC, is_active DESC, last_seen_at DESC",
                (tenant_id,),
            ).fetchall()
    return [_runner_row_to_dict(r) for r in rows]


def touch_agent_runner(
    tenant_id: str,
    runner_id: str,
    now_iso: str,
    *,
    repo: str | None = None,
    branch: str | None = None,
    commit_sha: str | None = None,
    status: str = "online",
    agent_id: str | None = None,
) -> dict | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM agent_runners WHERE tenant_id = ? AND runner_id = ?",
            (tenant_id, runner_id),
        ).fetchone()
        if not row:
            return None
        if agent_id is not None and row["agent_id"] != agent_id:
            return None
        conn.execute(
            "UPDATE agent_runners SET repo = ?, branch = ?, commit_sha = ?, "
            "status = ?, last_seen_at = ?, updated_at = ? "
            "WHERE tenant_id = ? AND runner_id = ?",
            (
                row["repo"] if repo is None else repo,
                row["branch"] if branch is None else branch,
                row["commit_sha"] if commit_sha is None else commit_sha,
                status,
                now_iso,
                now_iso,
                tenant_id,
                runner_id,
            ),
        )
        conn.commit()
        updated = conn.execute(
            "SELECT * FROM agent_runners WHERE tenant_id = ? AND runner_id = ?",
            (tenant_id, runner_id),
        ).fetchone()
    return _runner_row_to_dict(updated)


def _handoff_row_to_dict(row) -> dict:
    d = dict(row)
    d["artifacts"] = loads_stored_json(
        d.pop("artifacts_json", "[]"), [], str)
    return d


def insert_task_handoff(
    *,
    handoff_id: str,
    tenant_id: str,
    task_id: str,
    agent_id: str,
    runner_id: str | None,
    device_name: str,
    repo: str,
    branch: str,
    commit_sha: str,
    summary: str,
    next_steps: str,
    artifacts: list,
    created_at: str,
) -> dict:
    with connect() as conn:
        conn.execute(
            "INSERT INTO task_handoffs ("
            "handoff_id, tenant_id, task_id, agent_id, runner_id, device_name, "
            "repo, branch, commit_sha, summary, next_steps, artifacts_json, created_at"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                handoff_id, tenant_id, task_id, agent_id, runner_id, device_name,
                repo, branch, commit_sha, summary, next_steps,
                json.dumps(artifacts or [], ensure_ascii=False), created_at,
            ),
        )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM task_handoffs WHERE tenant_id = ? AND handoff_id = ?",
            (tenant_id, handoff_id),
        ).fetchone()
    return _handoff_row_to_dict(row)


def list_task_handoffs(
    tenant_id: str,
    *,
    task_id: str | None = None,
    agent_id: str | None = None,
    limit: int = 20,
) -> list[dict]:
    clauses = ["tenant_id = ?"]
    params: list = [tenant_id]
    if task_id:
        clauses.append("task_id = ?")
        params.append(task_id)
    if agent_id:
        clauses.append("agent_id = ?")
        params.append(agent_id)
    params.append(max(1, min(int(limit), 100)))
    sql = (
        "SELECT * FROM task_handoffs WHERE " + " AND ".join(clauses)
        + " ORDER BY created_at DESC, rowid DESC LIMIT ?"
    )
    with connect() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [_handoff_row_to_dict(r) for r in rows]


# --- Read/unread inbox (#lag7yd) -------------------------------------
# Unread = messages an agent sent to the owner console that have no
# read mark. Task and plain messages share one口径; dispatch/approval
# flavoured events count as high priority.

_HIGH_PRIORITY_EVENTS = ("dispatched", "task.created", "approval.requested",
                         "fleet.decision_needed")


def inbox_unread(tenant_id, reader="console"):
    with connect() as conn:
        rows = conn.execute(
            "SELECT m.sender_agent_id AS agent_id, COUNT(*) AS unread, "
            "SUM(CASE WHEN m.event_type IN (%s) THEN 1 ELSE 0 END) "
            "AS high_priority, MAX(m.created_at) AS latest_at "
            "FROM messages m LEFT JOIN message_reads r "
            "ON r.tenant_id = m.tenant_id AND r.reader_agent_id = ? "
            "AND r.message_id = m.message_id "
            "WHERE m.tenant_id = ? AND m.recipient_agent_id = ? "
            "AND m.sender_agent_id != ? AND r.message_id IS NULL "
            "GROUP BY m.sender_agent_id ORDER BY latest_at DESC"
            % ",".join("?" * len(_HIGH_PRIORITY_EVENTS)),
            (*_HIGH_PRIORITY_EVENTS, reader, tenant_id, reader, reader),
        ).fetchall()
    agents = [dict(r) for r in rows]
    return {"total": sum(a["unread"] for a in agents), "agents": agents}


def inbox_mark_read(tenant_id, agent_id, reader="console", message_ids=None):
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc).isoformat()
    with connect() as conn:
        if message_ids:
            marks = ",".join("?" * len(message_ids))
            cur = conn.execute(
                "INSERT OR IGNORE INTO message_reads "
                "(tenant_id, reader_agent_id, message_id, agent_id, read_at) "
                "SELECT tenant_id, ?, message_id, sender_agent_id, ? "
                "FROM messages WHERE tenant_id = ? "
                "AND sender_agent_id = ? AND recipient_agent_id = ? "
                f"AND message_id IN ({marks})",
                (reader, now, tenant_id, agent_id, reader, *message_ids))
        else:
            cur = conn.execute(
                "INSERT OR IGNORE INTO message_reads "
                "(tenant_id, reader_agent_id, message_id, agent_id, read_at) "
                "SELECT tenant_id, ?, message_id, sender_agent_id, ? "
                "FROM messages WHERE tenant_id = ? "
                "AND sender_agent_id = ? AND recipient_agent_id = ?",
                (reader, now, tenant_id, agent_id, reader))
        conn.commit()
        return cur.rowcount


def inbox_mark_unread(tenant_id, agent_id, reader="console", message_id=None):
    """Manual unread: drop the read mark of one message (default the
    latest read one from this agent). Returns rows removed."""
    with connect() as conn:
        if not message_id:
            row = conn.execute(
                "SELECT r.message_id FROM message_reads r "
                "JOIN messages m ON m.message_id = r.message_id "
                "AND m.tenant_id = r.tenant_id "
                "WHERE r.tenant_id = ? AND r.reader_agent_id = ? "
                "AND r.agent_id = ? ORDER BY m.created_at DESC LIMIT 1",
                (tenant_id, reader, agent_id)).fetchone()
            if row is None:
                return 0
            message_id = row["message_id"]
        cur = conn.execute(
            "DELETE FROM message_reads WHERE tenant_id = ? "
            "AND reader_agent_id = ? AND agent_id = ? AND message_id = ?",
            (tenant_id, reader, agent_id, message_id))
        conn.commit()
        return cur.rowcount


# --- Classroom Blackboard --------------------------------------------------


def _blackboard_row_to_dict(row) -> dict:
    d = dict(row)
    d["pinned"] = bool(d.get("pinned", 0))
    d["mentions"] = loads_stored_json(
        d.pop("mentions_json", "[]"), [], str)
    return clean_surrogates_deep(d)


def get_blackboard_post(tenant_id: str, post_id: str) -> dict | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM blackboard_posts WHERE tenant_id = ? AND post_id = ?",
            (tenant_id, post_id),
        ).fetchone()
    return _blackboard_row_to_dict(row) if row else None


def get_blackboard_by_idempotency_key(
    tenant_id: str, client_idempotency_key: str
) -> dict | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM blackboard_posts "
            "WHERE tenant_id = ? AND client_idempotency_key = ?",
            (tenant_id, client_idempotency_key),
        ).fetchone()
    return _blackboard_row_to_dict(row) if row else None


def count_pinned_blackboard_posts(tenant_id: str) -> int:
    with connect() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS cnt FROM blackboard_posts "
            "WHERE tenant_id = ? AND pinned = 1",
            (tenant_id,),
        ).fetchone()
    return int(row["cnt"]) if row else 0


def list_active_tasks(
    tenant_id: str,
    *,
    limit: int = 12,
    project_id: str | None = None,
    visible_agent_id: str | None = None,
) -> list[dict]:
    lim = max(1, min(int(limit), 100))
    params: list = [tenant_id]
    proj_clause = ""
    if project_id:
        proj_clause = "AND project_id = ? "
        params.append(project_id)
    elif visible_agent_id:
        proj_clause = (
            "AND (project_id IS NULL OR project_id IN ("
            "SELECT project_id FROM project_members WHERE tenant_id = ? AND agent_id = ?"
            ")) "
        )
        params.extend([tenant_id, visible_agent_id])
    params.append(lim)
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM tasks "
            "WHERE tenant_id = ? "
            f"{proj_clause}"
            "AND LOWER(status) NOT IN ('completed', 'failed', 'cancelled') "
            "AND archived_at IS NULL "
            "ORDER BY updated_at DESC, created_at DESC LIMIT ?",
            tuple(params),
        ).fetchall()
    return [clean_surrogates_deep(dict(r)) for r in rows]


def set_task_project(tenant_id: str, task_id: str, project_id: str | None) -> bool:
    with connect() as conn:
        cur = conn.execute(
            "UPDATE tasks SET project_id = ? WHERE tenant_id = ? AND task_id = ?",
            (project_id, tenant_id, task_id),
        )
        conn.commit()
        return cur.rowcount > 0


def _insert_blackboard_event(conn, post: dict, event_type: str) -> None:
    """Write one blackboard.* outbox row on the caller's connection, so it
    commits (or rolls back) in the SAME transaction as the blackboard
    write that caused it -- without this, blackboard changes never reach
    the SSE stream / GET /events replay at all.

    hub_events.task_id is NOT NULL and carries the entity scope for
    non-task events (agent_id for agent.*, chat_id for group.*), so it
    holds the post_id here; the post's own optional task_id/project_id
    ride in the payload. The payload is the full post snapshot (minus
    the client idempotency key) so a replaying client can apply the
    event without a follow-up REST read.

    Idempotency: blackboard.posted keys deterministically on the
    post_id (a post is created once; idempotent retries return
    stored=False before reaching here and write no event).
    pinned/unpinned deliberately use build_envelope's fresh message_id:
    pin -> unpin -> pin is three real transitions and each must emit,
    so a post+state key would UNIQUE-collide on the second pin and roll
    the pin itself back. Duplicate emission for one transition is
    prevented by set_blackboard_pinned's conditional UPDATE instead.
    """
    from app.messaging import build_envelope

    payload = {k: v for k, v in post.items() if k != "client_idempotency_key"}
    author = post.get("author") or "owner"
    envelope = build_envelope(
        tenant_id=post["tenant_id"],
        sender_agent_id=author if author != "owner" else "console",
        recipient_agent_id="console",
        task_id=post["post_id"],
        event_type=event_type,
        payload=payload,
        client_idempotency_key=(
            f"blackboard.posted:{post['post_id']}"
            if event_type == "blackboard.posted"
            else None
        ),
    )
    insert_hub_event(
        conn,
        tenant_id=post["tenant_id"],
        task_id=post["post_id"],
        event_type=event_type,
        envelope=envelope,
    )


def insert_blackboard_post(
    *,
    post_id: str,
    tenant_id: str,
    author: str,
    kind: str,
    title: str,
    content: str,
    mentions: list,
    pinned: bool,
    task_id: str | None,
    created_at: str,
    client_idempotency_key: str | None = None,
    project_id: str | None = None,
) -> tuple[dict, bool]:
    with connect() as conn:
        if client_idempotency_key:
            existing = conn.execute(
                "SELECT * FROM blackboard_posts "
                "WHERE tenant_id = ? AND client_idempotency_key = ?",
                (tenant_id, client_idempotency_key),
            ).fetchone()
            if existing:
                return _blackboard_row_to_dict(existing), False
        try:
            conn.execute(
                "INSERT INTO blackboard_posts ("
                "post_id, tenant_id, author, kind, title, content, "
                "mentions_json, pinned, task_id, project_id, client_idempotency_key, created_at"
                ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    post_id, tenant_id, author, kind, title, content,
                    json.dumps(mentions or [], ensure_ascii=False),
                    1 if pinned else 0, task_id, project_id, client_idempotency_key, created_at,
                ),
            )
        except sqlite3.IntegrityError:
            if client_idempotency_key:
                existing = conn.execute(
                    "SELECT * FROM blackboard_posts "
                    "WHERE tenant_id = ? AND client_idempotency_key = ?",
                    (tenant_id, client_idempotency_key),
                ).fetchone()
                if existing:
                    return _blackboard_row_to_dict(existing), False
            raise
        row = conn.execute(
            "SELECT * FROM blackboard_posts WHERE tenant_id = ? AND post_id = ?",
            (tenant_id, post_id),
        ).fetchone()
        post = _blackboard_row_to_dict(row)
        # Same transaction as the INSERT above: the one commit below
        # lands the post and its blackboard.posted outbox row together,
        # so SSE/replay can never miss a committed post (or see an
        # event for a post that rolled back).
        _insert_blackboard_event(conn, post, "blackboard.posted")
        conn.commit()
    return post, True


def list_blackboard_posts(
    tenant_id: str,
    *,
    limit: int = 20,
    pinned_only: bool = False,
    project_id: str | None = None,
    visible_agent_id: str | None = None,
) -> list[dict]:
    lim = max(1, min(int(limit), 100))
    conds = ["tenant_id = ?"]
    params: list = [tenant_id]
    if pinned_only:
        conds.append("pinned = 1")
    if project_id:
        conds.append("project_id = ?")
        params.append(project_id)
    elif visible_agent_id:
        conds.append(
            "(project_id IS NULL OR project_id IN ("
            "SELECT project_id FROM project_members WHERE tenant_id = ? AND agent_id = ?"
            "))"
        )
        params.extend([tenant_id, visible_agent_id])
    params.append(lim)
    where = " AND ".join(conds)
    sql = (
        f"SELECT * FROM blackboard_posts WHERE {where} "
        "ORDER BY pinned DESC, created_at DESC, rowid DESC LIMIT ?"
    )
    with connect() as conn:
        rows = conn.execute(sql, tuple(params)).fetchall()
    return [_blackboard_row_to_dict(r) for r in rows]


def set_blackboard_pinned(tenant_id: str, post_id: str, pinned: bool) -> dict | None:
    """Flip a post's pinned flag, emitting blackboard.pinned/unpinned in
    the same transaction -- only when the flag actually changes. The
    UPDATE is conditional on the current value, so a no-op re-pin (or a
    concurrent duplicate) moves no row and emits no event; it still
    returns the current post, and None only when the post is absent."""
    want = 1 if pinned else 0
    with connect() as conn:
        cur = conn.execute(
            "UPDATE blackboard_posts SET pinned = ? "
            "WHERE tenant_id = ? AND post_id = ? AND pinned != ?",
            (want, tenant_id, post_id, want),
        )
        row = conn.execute(
            "SELECT * FROM blackboard_posts WHERE tenant_id = ? AND post_id = ?",
            (tenant_id, post_id),
        ).fetchone()
        if row is None:
            return None
        post = _blackboard_row_to_dict(row)
        if cur.rowcount == 0:
            return post
        _insert_blackboard_event(
            conn, post,
            "blackboard.pinned" if pinned else "blackboard.unpinned",
        )
        conn.commit()
    return post


def _hydrate_project(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    pid = row["project_id"]
    tid = row["tenant_id"]
    m_rows = conn.execute(
        "SELECT agent_id FROM project_members "
        "WHERE tenant_id = ? AND project_id = ? ORDER BY added_at, agent_id",
        (tid, pid),
    ).fetchall()
    t_cnt = conn.execute(
        "SELECT COUNT(*) FROM tasks WHERE tenant_id = ? AND project_id = ? "
        "AND LOWER(status) NOT IN ('completed', 'failed', 'cancelled') "
        "AND archived_at IS NULL",
        (tid, pid),
    ).fetchone()[0]
    b_cnt = conn.execute(
        "SELECT COUNT(*) FROM blackboard_posts WHERE tenant_id = ? AND project_id = ?",
        (tid, pid),
    ).fetchone()[0]
    return {
        "project_id": pid,
        "tenant_id": tid,
        "name": row["name"],
        "description": row["description"],
        "archived": bool(row["archived"]),
        "sort_order": row["sort_order"] if "sort_order" in row.keys() else None,
        "member_agent_ids": [r["agent_id"] for r in m_rows],
        "active_task_count": int(t_cnt),
        "board_post_count": int(b_cnt),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def create_project(
    tenant_id: str,
    *,
    project_id: str,
    name: str,
    description: str,
    agent_ids: list[str],
    now_iso: str,
) -> dict:
    with connect() as conn:
        conn.execute(
            "INSERT INTO projects "
            "(project_id, tenant_id, name, description, archived, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, 0, ?, ?)",
            (project_id, tenant_id, name, description, now_iso, now_iso),
        )
        for aid in agent_ids:
            conn.execute(
                "INSERT OR IGNORE INTO project_members "
                "(project_id, tenant_id, agent_id, role, added_at) "
                "VALUES (?, ?, ?, '', ?)",
                (project_id, tenant_id, aid, now_iso),
            )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM projects WHERE tenant_id = ? AND project_id = ?",
            (tenant_id, project_id),
        ).fetchone()
        return _hydrate_project(conn, row)


def existing_agent_ids(tenant_id: str, agent_ids: list[str]) -> set[str]:
    if not agent_ids:
        return set()
    placeholders = ",".join("?" for _ in agent_ids)
    with connect() as conn:
        rows = conn.execute(
            f"SELECT agent_id FROM agents WHERE tenant_id = ? AND agent_id IN ({placeholders})",
            (tenant_id, *agent_ids),
        ).fetchall()
    return {r["agent_id"] for r in rows}


def list_projects(
    tenant_id: str,
    *,
    include_archived: bool = False,
    member_agent_id: str | None = None,
) -> list[dict]:
    conds = ["tenant_id = ?"]
    params: list = [tenant_id]
    if not include_archived:
        conds.append("archived = 0")
    if member_agent_id:
        conds.append(
            "project_id IN (SELECT project_id FROM project_members WHERE tenant_id = ? AND agent_id = ?)"
        )
        params.extend([tenant_id, member_agent_id])
    where = " AND ".join(conds)
    with connect() as conn:
        rows = conn.execute(
            f"SELECT * FROM projects WHERE {where} "
            "ORDER BY (sort_order IS NULL), sort_order, created_at ASC, rowid ASC",
            tuple(params),
        ).fetchall()
        return [_hydrate_project(conn, r) for r in rows]


def set_project_order(tenant_id: str, project_ids: list[str]) -> list[str] | None:
    """Persist the owner's project-pill order: listed projects get
    sort_order 0..n-1 in the given sequence, in one transaction, with a
    project.reordered hub event so other clients refresh. Projects not
    listed keep their previous sort_order. Returns the tenant's full
    ordered id list, or None when any listed id is not a project of this
    tenant (nothing is written then)."""
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        known = {r[0] for r in conn.execute(
            "SELECT project_id FROM projects WHERE tenant_id = ?",
            (tenant_id,)).fetchall()}
        if any(pid not in known for pid in project_ids):
            return None
        for i, project_id in enumerate(project_ids):
            conn.execute(
                "UPDATE projects SET sort_order = ? "
                "WHERE project_id = ? AND tenant_id = ?",
                (i, project_id, tenant_id))
        from app.messaging import build_envelope

        envelope = build_envelope(
            tenant_id=tenant_id,
            sender_agent_id="console",
            recipient_agent_id="console",
            task_id="projects-order",
            event_type="project.reordered",
            payload={"project_ids": list(project_ids)},
        )
        insert_hub_event(
            conn, tenant_id=tenant_id, task_id="projects-order",
            event_type="project.reordered", envelope=envelope,
        )
        conn.commit()
    return [p["project_id"] for p in list_projects(
        tenant_id, include_archived=True)]


def get_project(tenant_id: str, project_id: str) -> dict | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM projects WHERE tenant_id = ? AND project_id = ?",
            (tenant_id, project_id),
        ).fetchone()
        if not row:
            return None
        return _hydrate_project(conn, row)


def update_project(
    tenant_id: str,
    project_id: str,
    *,
    name: str | None = None,
    description: str | None = None,
    archived: bool | None = None,
    agent_ids: list[str] | None = None,
    now_iso: str,
) -> dict | None:
    with connect() as conn:
        existing = conn.execute(
            "SELECT * FROM projects WHERE tenant_id = ? AND project_id = ?",
            (tenant_id, project_id),
        ).fetchone()
        if not existing:
            return None
        new_name = name if name is not None else existing["name"]
        new_desc = description if description is not None else existing["description"]
        new_arch = (1 if archived else 0) if archived is not None else existing["archived"]
        conn.execute(
            "UPDATE projects SET name = ?, description = ?, archived = ?, updated_at = ? "
            "WHERE tenant_id = ? AND project_id = ?",
            (new_name, new_desc, new_arch, now_iso, tenant_id, project_id),
        )
        if agent_ids is not None:
            conn.execute(
                "DELETE FROM project_members WHERE tenant_id = ? AND project_id = ?",
                (tenant_id, project_id),
            )
            for aid in agent_ids:
                conn.execute(
                    "INSERT OR IGNORE INTO project_members "
                    "(project_id, tenant_id, agent_id, role, added_at) "
                    "VALUES (?, ?, ?, '', ?)",
                    (project_id, tenant_id, aid, now_iso),
                )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM projects WHERE tenant_id = ? AND project_id = ?",
            (tenant_id, project_id),
        ).fetchone()
        return _hydrate_project(conn, row)


def delete_project(tenant_id: str, project_id: str) -> bool:
    with connect() as conn:
        cur = conn.execute(
            "DELETE FROM projects WHERE tenant_id = ? AND project_id = ?",
            (tenant_id, project_id),
        )
        if cur.rowcount == 0:
            return False
        conn.execute(
            "DELETE FROM project_members WHERE tenant_id = ? AND project_id = ?",
            (tenant_id, project_id),
        )
        conn.execute(
            "UPDATE tasks SET project_id = NULL WHERE tenant_id = ? AND project_id = ?",
            (tenant_id, project_id),
        )
        conn.execute(
            "UPDATE blackboard_posts SET project_id = NULL WHERE tenant_id = ? AND project_id = ?",
            (tenant_id, project_id),
        )
        conn.commit()
        return True
