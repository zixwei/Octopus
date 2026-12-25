"""Octopus Hub - Core API (modular monolith, Stage 0 deliverable #1).

Endpoints (all except /health require X-API-Key; /ops/* take the operator key):
  POST /agents              register an agent (manual registration, Pending)
  GET  /agents              list agents
  POST /agents/{id}/approve approve an agent (Pending -> Active; requires card + valid subscription + owner confirmation agent.admit)
  POST /agents/{id}/suspend suspend an agent
  POST /agents/{id}/disconnect owner disconnects a connected agent
                            (keys revoked, offline now, audited; re-approval
                            required before a fresh code can reconnect)
  POST /agents/{id}/subscription        attach/update a subscription declaration (tenant admin)
  POST /agents/{id}/subscription/verify verify a subscription declaration (tenant admin)
  POST /agents/{id}/subscription/revoke revoke a subscription; suspends the member if Active
  GET  /agents/{id}/subscription        read a member's subscription status (tenant admin or self)
  POST /agents/{id}/identity            bind the app owner's login identity (vendor + SHA-256 of
                                        the account id) to the member's effective subscription (tenant admin)
  GET  /agents/{id}/identity            read the member's identity binding (tenant admin or self)
  POST /agents/{id}/identity/release    release the member's identity binding (tenant admin)
  GET  /agents/{id}/wake       read the member's wake channel (tenant admin or self;
                               secret never returned, email_delivery honest)
  PUT  /agents/{id}/wake       register/update wake email and/or webhook (tenant
                               admin or self; null clears a field)
  GET  /identity/bindings               one login identity's bindings in force in this tenant (tenant admin)
  POST /tasks               create a task for an Active agent (agent keys:
                            same-tenant dispatch by default, #qsbm6z;
                            can_dispatch switch + rate/depth caps)
  POST /tasks/{id}/return   assignee returns a dispatched task with a reason
  GET  /tasks               list tasks
  GET  /tasks/{id}          get task status
  GET  /search?q=&types=&limit=
                            global search: tasks (title + body), task
                            messages, group-chat messages and shared
                            files by name (type=file); tenant key sees
                            its tenant, an agent key only tasks it
                            participates in and group chats it is a
                            member of (files mirror GET /files);
                            limit is per type
  POST /tasks/{id}/status   move a task (submitted->working->completed/failed/cancelled;
                            agent keys: assignee, or creator for cancel; 409 on a lost race)
  POST /tasks/{id}/session/started  #y8q360 §7.3: session start derives working (idempotent)
  POST /tasks/{id}/session/ended    #y8q360 §7.3: session end derives completed/failed/
                            cancelled; a normal end records the last message as the report
  POST /tasks/{id}/messages send a message (idempotent on idempotency_key)
  POST /tasks/{id}/messages/{message_id}/receipt
       recipient confirms delivery (formal T01 acceptance; idempotent)
  GET  /tasks/{id}/messages list messages for a task (each carries its receipt, if any)
  GET  /tasks/{id}/correlation T09: messages/receipts/status vs. audit entries
  GET  /budgets/{tenant_id}    T10: usage / limit / remaining (USD cents)
  PUT  /budgets/{tenant_id}/limit
       T10: set the tenant's budget LIMIT (tenant admin or operator)
  GET  /budgets/{tenant_id}/events
       T10: cost and pause records
  GET  /costs/summary       cost ledger dispatch view: per-agent burn
                            by tier (hub_measured verified / self_reported
                            unverified / subscription fixed), quota
                            remaining, avg per task, cheapest first
  GET  /costs               ledger entries (filter agent_id / tier)
  POST /costs               record one entry; agent keys may only
                            self-report their own spend (unverified),
                            hub_measured/subscription are tenant-only
  PUT  /costs/agents/{id}/profile
                            tenant sets quota + subscription fixed cost
  GET  /capabilities        static capability table + response tier
                            (realtime/near_realtime/daily) per member
  GET  /agents/{id}/hub-identity
                            identity stored in the Hub (memory summary,
                            capabilities, permissions, task context) +
                            assembled identity packet preview
  PUT  /agents/{id}/adapter tenant sets identity/adapter config; key is
                            a vault reference or env var name, never a value
  POST /agents/{id}/invoke  tenant: near_realtime = Hub calls the
                            OpenAI-compatible API as that agent (identity
                            packet fed in, hub_measured cost, result to
                            the task ledger, budget cap stops); daily =
                            batched digest; realtime = refused (push)
  GET  /agents/{id}/digest  daily-tier batched summary + due flag
  POST /agents/{id}/digest/collect
                            claim the batch once (batched -> delivered)
  GET  /adapter/runs        adapter run records (filter agent_id/status)
  POST /adapter/runs/{id}/result
                            post a daily-batch result back per run
  POST /tasks/{task_id}/artifacts
       T14: create an artifact (content-type / task_id / total size fixed)
  POST /tasks/{task_id}/artifacts/{artifact_id}/chunks
       T14: upload one chunk (index from 0 sequential, sha256 + size +
       lastChunk; bytes as base64 "data")
  POST /tasks/{task_id}/artifacts/{artifact_id}/complete
       T14: finalize (COMPLETED only after final chunk + integrity pass)
  GET  /a2a/agents?capability=  internal discovery (tenant scoped,
       merged Agent Card verification state)
  POST /a2a/dispatch        internal dispatch (thin wrapper, same
       gates as POST /tasks)
  GET  /a2a/tasks/{id}/result  internal result (latest task.result)
  POST /a2a/push/{task_id}
       T11: accept an A2A TaskPushNotificationConfig push (auth is the
       per-task config's Authorization scheme, 202 accepted; no JWS)
  POST /webhooks/platform
       T12: platform webhook, body is a JWS compact string (alg allowlist
       exactly [ES256, EdDSA], kid required, ±300s window, event id in
       X-Fleet-Event-Id covered by signature; first 202, replay 200)
  POST /agents/{id}/card
       T13: submit an agent card (detached JWS RFC 7797 over canonical
       JSON; VERIFIED / UNVERIFIED / INVALID; only VERIFIED -> Active)
  GET  /agents/{id}/card/verification
       T13: read the card's verification state
  POST /tasks/{task_id}/approvals
       T15: sandbox approval — policy decision for one operation
       (fs only /workspace/<task_id>, network deny-by-default,
       env never visible, subprocess only allowlisted, resource
       limits owner-set; every denial audited; no runner is not
       a safety pass, default is deny)
  GET  /audit               append-only audit log (hash-chained)
  GET  /audit/verify        tenant admin: is the whole audit chain intact ({"ok"} only)
  GET  /ops/audit/verify    operator: full / incremental verification with checkpoint
  GET  /ops/audit           operator: audit log across tenants (actor filter)
  GET  /health              health check (no auth)
  GET  /workflows           workflow: built-in + this tenant user templates
  GET  /workflows/{id}      workflow v0.1: one template
  POST /workflows/{id}/runs workflow v0.1: start a run (tenant admin; idempotent
                            on client_idempotency_key); step 1 is dispatched via
                            the normal task path with group_id = run id
  GET  /workflow-runs       workflow v0.1: this tenant's runs with per-step state
  GET  /workflow-runs/{id}  workflow v0.1: one run (404 cross-tenant)
  POST /workflow-runs/{id}/reconcile
                            workflow v0.1: re-drive a run (tenant admin;
                            idempotent, never dispatches a step twice)
  POST /group-chats          group chat v0.1: create (tenant admin, or an agent
                            key -- the creator joins automatically; idempotent
                            on client_idempotency_key; members = Active agents)
  GET  /group-chats          group chat v0.1: this tenant's chats (pinned first;
                            an agent key sees only chats it is a member of)
  GET  /group-chats/{id}     group chat v0.1: one chat (404 deleted / cross-tenant
                            / agent key not a member)
  POST /group-chats/{id}/rename | /pin | /unpin   (tenant admin only)
  POST /group-chats/{id}/members              add a member (max 8, tenant only)
  POST /group-chats/{id}/members/{agent_id}/remove  remove (never the last one)
  POST /group-chats/{id}/delete               soft delete (cancel_open_tasks=false)
  POST /group-chats/{id}/messages             fan a message out as ordinary tasks
                            (tenant, or a member agent -- never to the sender)
  GET  /group-chats/{id}/timeline?limit=      merged timeline (default 100, max 500)
  GET  /group-chats/{id}/files                COMPLETED artifacts of the chat's tasks
  GET  /files               shared file library: this tenant's files +
                            usage + limits (tenant key or agent key)
  POST /files?name=<name>   upload one file (raw body; <=25 MiB, type
                            allowlist, tenant quota 500 MiB / 1000 files;
                            over-limit refusals are Chinese, 400/409/413)
  GET  /files/{id}          one file's metadata (404 cross-tenant)
  GET  /files/{id}/download download by id (attachment, nosniff)
  DELETE /files/{id}        delete metadata + bytes (404 cross-tenant)
  GET  /memories            shared memory library (docs/shared-memory.md):
                            shared layer for the whole tenant, private
                            layer owner-only (default), ephemeral per task;
                            expired marked + sorted last
  POST /memories            write one memory (signed, source + verified_at;
                            every agent shared-layer write -> pending queue
                            until the tenant confirms; secrets refused)
  POST /memories/import   bulk import items/markdown (idempotent by
                            memory_id, falling back to layer+title)
  GET  /memories/export   export visible memories as items + markdown
  GET|PATCH|DELETE /memories/{id}  read / edit (author or tenant) / delete
  POST /memories/{id}/confirm   tenant confirms a pending shared write
                            (idempotent on an already-active entry)
  POST /memories/{id}/reject    tenant rejects a pending shared write
                            (edit restores pre-submit state; create ->
                            status rejected; idempotent)
  POST /memories/{id}/undo      undo latest effective write in chain
                            order (optional {op_id} must name it, else
                            409); tenant any, agent own writes only
  GET  /memories/{id}/ops       write journal trace (tenant/author only,
                            snapshots stripped, never content)
  POST /memories/{id}/archive   archive one ephemeral entry
  POST /memories/archive-task   archive/destroy a task's ephemeral context
  GET  /memories/{id}/revisions version history; POST .../rollback restores
  POST /group-chats/{id}/handoffs             owner-started handoff (relay rules)
  GET  /group-chats/{id}/shared-context       versioned shared context (tenant/member)
  POST /group-chats/{id}/shared-context/ops   append/clear op (idempotency key +
                                              expected_version optimistic lock; 409 stale)
  POST /group-chats/{id}/shared-context/sync  fingerprint incremental sync:
                                              known {entry_id: sha256} -> delta
                                              entries + removed ids; malformed /
                                              stale / ACL-changed cache state
                                              falls back to full sync
  POST /group-chats/{id}/collab-runs          collaboration run: parallel | review
                                              (executors + lead reviewer closes) |
                                              relay (A2A chain) | commander (six-field
                                              card assignments + commander closes) |
                                              review_flow (draft/review/finalize gate);
                                              idempotent on key
  GET  /group-chats/{id}/collab-runs          runs (reconcile-on-read progression)
  GET  /group-chats/{id}/collab-runs/{run_id} one run (reconciles; dispatches due steps)
  POST /group-chats/{id}/collab-runs/{run_id}/advance  explicit reconcile (idempotent)
  GET  /needs-you            owner attention queue: pending approvals >
                             failed deliveries > unacked room finals >
                             unread, plus working-now open tasks (tenant)
  POST /group-chats/{id}/goal  room goal strip text (tenant/member)
  GET  /group-chats/{id}/room-strip  goal + final + relay policy +
                             member states + artifacts gallery
  POST /group-chats/{id}/final  seal [FINAL] consensus (idempotent;
                             different text while sealed is 409)
  GET  /group-chats/{id}/final | /final/export  sealed final / Markdown
  POST /group-chats/{id}/final/ack | /final/unseal  owner ack / unseal
  POST /group-chats/{id}/relay-policy  round cap + stop switch (tenant)
  POST /group-chats/{id}/collab-runs/{run_id}/stop  one-click stop:
                             run stopped, pending steps cancelled, room
                             relay policy stopped (tenant)
  POST /deliveries/{id}/resend  idempotent resend of a failed delivery
                             (tenant; acked/pending are no-ops); every
                             delivery row carries send_state
                             sending|accepted|failed
  GET  /fleet/board          P0 fleet (octopus.fleet): tasks + leases + snapshots,
                            heartbeat table, questions, action cards, in-review list
  POST /fleet/tasks          add a P0 task (tenant admin, or an agent key
                            dispatching a card; optional hub_task_id link)
  POST /fleet/tasks/{id}/claim       claim (agent key; lease 60 min default, max 4 h)
  POST /fleet/heartbeat              heartbeat (agent key; renews the lease it holds)
  POST /fleet/attempts/{id}/release | /deliver | /snapshot | /failure | /fail
  POST /fleet/tasks/{id}/review      accept / return (dispatcher/reviewer only)
  POST /fleet/tasks/{id}/complete    验收完成 = review accept (same guard)
  POST /fleet/tasks/{id}/handoff     交接 -> pending_handoff 待接手 (snapshot required)
  POST /fleet/tasks/{id}/transition  validated move: suspended/void/open (挂起/作废/恢复)
  POST /fleet/tasks/{id}/return-expired  租约过期退回待领 (attempt record kept)
  POST /fleet/questions              raise a Q (blocked handling: split, move on)
  POST /fleet/questions/{id}/resolve answer a Q (only the principal it names)
  POST /fleet/action-cards           propose an action card -> an approval
                                     (decided via /approvals/{id}/approve|deny)
  POST /fleet/action-cards/{id}/execute  one-use guard before the action
  GET  /fleet/wakes                  an agent's own fleet.wake rows (five wake reasons only)
  POST /fleet/sweep                  run the no-AI lease/default sweep now (tenant admin)
  GET  /tasks/{id}/ledger            one task ledger chain: dispatched -> claimed ->
                                     delivered -> accepted/rework + ack/retry rows
  GET  /fleet/tasks/{id}/ledger      same chain for a P0 fleet task
  GET  /tasks/{id}/timeline          dispatch timeline: ledger + ACK +
                                     fleet lease/attempts + heartbeat +
                                     audit/cost summaries (Buildathon)
  GET  /fleet/tasks/{id}/timeline    same read model for a fleet task
  GET  /tasks/{id}/audit-page        result + audit page: result events,
                                     attempts, deliveries, chain status,
                                     cost tiers, event export, Nexus proof
  GET  /fleet/tasks/{id}/audit-page  same read model for a fleet task
  GET  /nexus/status                 Nexus proof plug-in status (no secrets)
  POST /nexus/proof                  connected agent registers a Nexus
                                     proof record (restricted fields,
                                     never a key/response body; idempotent)
  GET  /deliveries/mine              my pending deliveries to ACK (agent key)
  GET  /deliveries/watch?wait=&since= long-poll: hang until my next pending
                                     deliveries land (urgent/normal merged,
                                     notice never pushed) or wait times out
                                     empty; replaces high-frequency inbox
                                     polling. Levels: urgent wakes now,
                                     normal batches to heartbeat/watch,
                                     notice is ledger-only
  POST /deliveries/{id}/ack          ACK a delivery (agent key, idempotent)
  POST /deliveries/retry-due         retry due un-ACKed deliveries now (tenant admin)
  POST /secrets                      secret vault (docs/secret-vault.md): create/replace,
                                     optional validity_days starts the expiry timer
                                     a secret (tenant admin; sensitive values write-only,
                                     never returned; optional agent_ids replaces grants;
                                     keep_sensitive_fields=true carries stored sensitive
                                     fields over a structured update left blank, #r9bsit)
  GET  /secrets                      list secret names + grants + expiry countdown
                                     (tenant admin, no values)
  GET  /secrets/expiry/reminders     claim due pre-expiry reminders (7d/3d/1d,
                                     each at most once per expiry; tenant admin)
  GET  /secrets/{name}               redacted detail (tenant admin): allowlisted
                                     non-sensitive fields of a structured value only,
                                     password/unknown fields never echoed (#r9bsit)
  DELETE /secrets/{name}             delete a secret and its grants (tenant admin)
  PUT  /secrets/{name}/grants        replace which agents may read it (tenant admin)
  POST /secrets/rotate               re-encrypt all secrets under the current master
                                     key (tenant admin; master-key rotation)
  GET  /agent/secrets                names granted to the calling agent (agent key)
  GET  /agent/secrets/{name}         read one granted secret (agent key; 403 when not
                                     granted or nonexistent; audited by name only)

  POST /webhooks/github     P3 GitHub webhook (HMAC X-Hub-Signature-256,
                            env secret; pull_request/issue_comment/
                            check_run -> group timeline + task ledger,
                            CI failure @responsible, merged PR closes
                            linked in-review fleet task; idempotent)
  POST /github/locks        register repo+branch+paths edit lock
                            (conflicts warned, never blocking)
  GET  /github/locks        live locks (optional ?repo=)
  POST /github/locks/{id}/release  release own lock (tenant: any)
  POST /github/pr-links     link PR -> fleet task / responsible agent

Run:  uvicorn app.main:app --host 127.0.0.1 --port 8000
"""
import asyncio
import hashlib
import json
import logging
import os
import math
import random
import re
import secrets
import sqlite3
import time
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import Body, Depends, FastAPI, HTTPException, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exception_handlers import http_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import (FileResponse, JSONResponse,
                               PlainTextResponse, StreamingResponse)
from pydantic import BaseModel, Field, StrictBool, StrictInt, field_validator
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.routing import Match

from app import config
from app import identity
from app.identity import (
    UNAUTHENTICATED_ACTOR,
    require_agent_auth,
    require_api_key,
    require_operator_auth,
    require_task_auth,
    require_tenant_auth,
)
from app import a2a_push
from app import agent_card
from app import artifacts as artifact_service
from app import sandbox as sandbox_service
from app import budgets as budget_service
from app import jws as jws_lib
from app import observability as audit
from app.observability.denials import DenialLimiter
from app import registry
from app import connectors
from app import approvals as approvals_service
from app import mcp_policy
from app import policy_gate
from app.messaging import loads_stored_json
from app.messaging.envelope_schema import EnvelopeError
from app.messaging.bus import bus
from app import orchestration
from app import traffic as traffic_service
from app.observability import metrics as metrics_service
from app import storage as db
from app import events as events_service
from app import outbox as outbox_service
from app import subscriptions
from app import billing as billing_service
from app import entitlement as entitlement_service
from app import workflows as workflow_service
from app import group_chats as group_chat_service
from app import group_collab as group_collab_service
from app import room_ops as room_ops_service
from app import fleet as fleet_service
from app import cards_wiring
from app import ledger as ledger_service
from app import timeline as timeline_service
from app import audit_page as audit_page_service
from app import nexus_proof as nexus_service
from app import shared_files as shared_file_service
from app import secret_vault as vault_service
from app import oauth_hub as oauth_service
from app import search as search_service
from app import memory_store as memory_service
from app import cost_ledger as cost_service
from app import api_adapter as adapter_service
from app import auto_skill
from app import skillpedia as skillpedia_service
from app import skill_installs as skill_install_service
from app import github_link as github_service
from app import wake_notify
from app import thin_client as thin_client_service
from app import delivery_wake
from app import tenant_isolation
from app.storage import pool as _db_pool
from octopus.fleet import FleetError  # importable via app._p0_path (imported by app.fleet)
from octopus.fleet.constants import RESERVED_AGENT_IDS

app = FastAPI(title="Octopus Hub", version="1.0.0-fleet-kit")


def _route_template_label(request):
    """Route template (e.g. /deliveries/{delivery_id}/ack) for hold
    attribution, resolved by matching the app route table ourselves:
    middleware runs before routing, so scope["route"] is always None
    here and falling back to the raw path leaked raw ids into
    /health and grew hold stats per id (B1, 2026-12-19). Unmatched
    paths get one fixed label, never the raw path."""
    partial = None
    for route in request.app.routes:
        try:
            match, _child = route.matches(request.scope)
        except Exception:
            continue
        if match == Match.FULL:
            return getattr(route, "path", None) or "(unmatched)"
        if match == Match.PARTIAL and partial is None:
            # Path matched, method did not (405): template still
            # identifies the route family without leaking ids.
            partial = getattr(route, "path", None)
    return partial or "(unmatched)"


@app.middleware("http")
async def _tag_db_route(request, call_next):
    # Borrow hold-time attribution (pool.hold_stats): which route
    # keeps pool connections longest. Path template, never raw ids.
    label = _route_template_label(request)
    token = _db_pool.set_route(f"{request.method} {label}")
    try:
        return await call_next(request)
    finally:
        _db_pool.reset_route(token)

# 远程 Hub 经 Funnel/隧道中继, 大响应中途被掐截断的概率随字节数
# 上升 (2026-12-15 实测: 9KB inbox 截断率最高, 2B 响应从不截断)。
# 响应 gzip 后小一个量级, 截断概率大降。客户端不带 Accept-Encoding
# 时不压 (urllib 脚本不受影响); SSE 流永不压缩, 免得被缓冲。
from starlette.middleware.gzip import GZipMiddleware as _GZipMiddleware


class _HubGZipMiddleware(_GZipMiddleware):
    async def __call__(self, scope, receive, send):
        if scope.get("path", "").endswith("/events/stream"):
            await self.app(scope, receive, send)
            return
        await super().__call__(scope, receive, send)


# Traffic (ETag/304, polling rate limit, counters) sits INSIDE
# gzip: it must see the identity body; gzip stays outermost so
# 304 empty bodies never gain Content-Encoding (#jty691 D1/D4).
app.add_middleware(traffic_service.TrafficMiddleware)
app.add_middleware(metrics_service.MetricsMiddleware,
                   route_template=traffic_service.route_template)
app.add_middleware(_HubGZipMiddleware, minimum_size=256)


# These routes mint or authorize credentials. Emergency stop denies them
# based on their side effect, regardless of whether the caller is anonymous,
# tenant, operator, or agent. OAuth revocation remains available for response.
_EMERGENCY_STOP_CREDENTIAL_MINTS = frozenset({
    ("POST", "/connect-codes"),
    ("POST", "/connect/redeem"),
    ("POST", "/oauth/register"),
    ("POST", "/oauth/authorize"),
    ("POST", "/oauth/token"),
    # P2 (#q4hrx1): session creation/exchange are credential mints (M-2 set).
    ("POST", "/auth/session"),
    ("POST", "/auth/session/exchange"),
    ("POST", "/auth/session/rotate"),
})


class _EmergencyStopMiddleware:
    """Emergency stop on REST and MCP surfaces.

    It denies every non-read MCP tool and every agent-credential REST
    write. Credential minting/authorization endpoints are denied by
    side effect regardless of caller type; reads, credential revocation,
    and other tenant/operator recovery actions remain available. /mcp is
    excluded here because its policy gate handles every caller.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        method = (scope.get("method") or "").upper()
        path = (scope.get("path") or "/").rstrip("/") or "/"
        if (scope.get("type") == "http" and method == "GET"
                and path.startswith("/oauth/")
                and path.endswith("/callback")
                and mcp_policy.emergency_stop_active()):
            # Callback mints a binding; deny before the handler so
            # the one-time state is not consumed. Disconnect
            # (DELETE binding) stays available for response.
            response = JSONResponse(
                {"detail": "emergency_stop",
                 "error": "policy_denied", "tier": mcp_policy.DENY,
                 "reason": "emergency_stop"},
                status_code=403,
                headers={"Cache-Control": "no-store",
                         "Referrer-Policy": "no-referrer"})
            await response(scope, receive, send)
            return
        if (scope.get("type") == "http"
                and method not in ("GET", "HEAD", "OPTIONS")
                and path != "/mcp"
                and mcp_policy.emergency_stop_active()):
            if (method, path) in _EMERGENCY_STOP_CREDENTIAL_MINTS or (
                    method == "POST" and path.startswith("/oauth/")
                    and path.rsplit("/", 1)[-1] in (
                        "start", "paste-token", "refresh")):
                response = JSONResponse(
                    {"detail": "emergency_stop",
                     "error": "policy_denied", "tier": mcp_policy.DENY,
                     "reason": "emergency_stop"},
                    status_code=403)
                await response(scope, receive, send)
                return
            headers = {k.decode("latin-1").lower(): v.decode("latin-1")
                       for k, v in scope.get("headers") or []}
            key = headers.get("x-api-key")
            if not key:
                hdr = headers.get("authorization") or ""
                if hdr.lower().startswith("bearer "):
                    candidate = hdr[7:].strip()
                    if candidate and not candidate.startswith("oct_at_"):
                        key = candidate
            auth = None
            if key:
                try:
                    auth = identity.require_api_key(
                        Request(scope), x_api_key=key)
                except Exception:
                    auth = None  # route auth will refuse it properly
            if auth and auth.get("auth_kind") == "agent":
                try:
                    audit.record(auth["tenant_id"], "mcp.policy.deny",
                                 scope.get("path") or "", {
                                     "tool": scope.get("path"),
                                     "tier": mcp_policy.DENY,
                                     "reason": "emergency_stop",
                                     "principal": {
                                         "kind": "agent",
                                         "agent_id": auth.get("agent_id")},
                                 })
                except Exception:
                    pass
                response = JSONResponse(
                    {"detail": "emergency_stop",
                     "error": "policy_denied", "tier": mcp_policy.DENY,
                     "reason": "emergency_stop"},
                    status_code=403)
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)


app.add_middleware(_EmergencyStopMiddleware)


class _SessionCsrfMiddleware:
    """P2 (#q4hrx1): cookie writes need the CSRF triple; mixed
    cookie+key credentials are refused, never guessed. Key-only
    (agent/tenant API) writes are not browser writes and skip CSRF.
    Login/exchange bootstrap: Origin/Host + custom header required."""

    _BOOTSTRAP = frozenset({("POST", "/auth/session"),
                            ("POST", "/auth/session/exchange")})

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        from app import browser_sessions as _bs

        method = (scope.get("method") or "").upper()
        path = (scope.get("path") or "/").rstrip("/") or "/"
        headers = {k.decode("latin-1").lower(): v.decode("latin-1")
                   for k, v in scope.get("headers") or []}
        # Single normalization pipeline (#381 B-CSRF-DESYNC): parse the
        # raw cookie header(s) once, store in scope; routes/identity
        # read only scope. Ambiguous shapes are refused everywhere.
        cookie, ambiguous = _bs.parse_session_cookie(scope.get("headers"))
        scope["octopus_session_cookie"] = (cookie, ambiguous)
        cookie = cookie or ""
        has_key = bool(headers.get("x-api-key")) or (
            (headers.get("authorization") or "").lower().startswith("bearer "))

        async def deny(detail):
            resp = JSONResponse({"detail": detail}, status_code=403)
            await resp(scope, receive, send)

        # P1 (#szsi4m): CSP reports are public observation only (see
        # tenant_isolation allowlist); a session cookie riding along
        # must not 403 the browser's report. Exact route only.
        if (method, path) == ("POST", "/csp-report"):
            await self.app(scope, receive, send)
            return
        if ambiguous:
            await deny("ambiguous_credentials")
            return
        if cookie and any(path == p or path.startswith(p + "/")
                          for p in _bs.COOKIE_FORBIDDEN_PREFIXES):
            resp = JSONResponse(
                {"detail": "session cookie not accepted here"},
                status_code=401)
            await resp(scope, receive, send)
            return

        if cookie and has_key and (method, path) not in self._BOOTSTRAP:
            await deny("mixed_credentials")
            return
        if method in ("GET", "HEAD", "OPTIONS"):
            await self.app(scope, receive, send)
            return
        if (method, path) in self._BOOTSTRAP:
            if not headers.get(_bs.CSRF_HEADER) or not _bs.check_origin_host(headers):
                await deny("csrf_check_failed")
                return
            await self.app(scope, receive, send)
            return
        if cookie and not has_key:
            sess = _bs.validate_session(cookie, touch=False)
            if sess is None:
                await self.app(scope, receive, send)  # route auth 401s
                return
            if not _bs.check_csrf(headers, sess):
                await deny("csrf_check_failed")
                return
        await self.app(scope, receive, send)


class _TenantIsolationMiddleware:
    """#a132nv: tenant identity comes only from the authenticated
    principal. A tenant_id query parameter is rejected on every route
    (design default-reject, exception list empty; the budgets tenant
    is a path segment checked against auth with a unified 404).
    Also enforces the per-endpoint kill switch
    (OCTOPUS_DISABLED_ROUTES) so one leaking endpoint can be closed
    without stopping the Hub."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") == "http":
            from urllib.parse import parse_qs

            query = parse_qs(
                scope.get("query_string", b"").decode("latin-1"),
                keep_blank_values=True)
            if any(key.casefold() == "tenant_id" for key in query):
                response = JSONResponse(
                    {"detail": "tenant_id_not_allowed"}, status_code=400)
                await response(scope, receive, send)
                return
            if tenant_isolation.route_disabled(
                    scope.get("method") or "", scope.get("path") or ""):
                response = JSONResponse(
                    {"detail": "endpoint_disabled"}, status_code=503)
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)

class _OAuthHeadersMiddleware:
    """P3 (#b3lnso) B-HEADERS: oauth no-store/no-referrer converge
    at one outermost layer. Every /oauth response -- handler,
    middleware refusal (emergency stop, tenant isolation, CSRF,
    kill switch), 404, or unhandled 500 -- carries both heads, so
    no error branch can leak them by constructing its own response
    below this layer. Non-oauth paths are untouched."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        path = scope.get("path") or ""
        if scope.get("type") != "http" or not (
                path == "/oauth" or path.startswith("/oauth/")):
            await self.app(scope, receive, send)
            return
        started = False

        async def send_with_heads(message):
            nonlocal started
            if message.get("type") == "http.response.start":
                started = True
                headers = [
                    (k, v) for k, v in message.get("headers") or []
                    if k.lower() not in (b"cache-control",
                                         b"referrer-policy")]
                headers.append((b"cache-control", b"no-store"))
                headers.append((b"referrer-policy", b"no-referrer"))
                message = {**message, "headers": headers}
            await send(message)

        try:
            await self.app(scope, receive, send_with_heads)
        except Exception:
            if started:
                raise
            response = JSONResponse(
                {"detail": "internal_error"}, status_code=500,
                headers={"Cache-Control": "no-store",
                         "Referrer-Policy": "no-referrer"})
            await response(scope, receive, send)


# Middleware order (Starlette: last added = outermost), outer -> inner:
# _OAuthHeadersMiddleware (oauth heads on every /oauth response,
# incl. refusals/500 below) -> _TenantIsolationMiddleware
# (tenant_id query 400 + kill switch 503, before any session
# touch) -> _SessionCsrfMiddleware (cookie single parse + CSRF
# triple) -> _EmergencyStopMiddleware -> gzip -> router.
# #381 B-MERGE: both middlewares retained, order pinned by tests
# (kill switch closes session writes 503, ?tenant_id= with session
# cookie 400).
app.add_middleware(_SessionCsrfMiddleware)
app.add_middleware(_TenantIsolationMiddleware)
# P7 (#x892lb): old embedded-Hub clients must not sync-write into
# the cloud Hub: a sync write from a too-old client gets 426
# before routing/auth (inside the oauth-headers layer only).
app.add_middleware(thin_client_service.ThinClientGateMiddleware)
# 1a entitlement gate (app/entitlement.py): per-request
# subscription decision, default off until public beta.
app.add_middleware(entitlement_service.EntitlementGateMiddleware)


# P1 #szsi4m: security headers are installed OUTERMOST at the end
# of this module (install_security_headers wraps the whole built
# middleware stack, outside ServerErrorMiddleware) so error
# handlers, static files, API errors and unhandled-500 responses
# all carry them without swallowing downstream exceptions.
# CSP starts report-only; the only switch (OCTOPUS_CSP_MODE)
# toggles CSP mode, core headers stay on.
from app import security_headers as _security_headers

_csp_report_store = _security_headers.CSPReportStore()


@app.post("/csp-report", include_in_schema=False)
async def _csp_report(request: Request):
    # Stream with a hard cap; Content-Length is not trusted.
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > _security_headers.CSP_REPORT_MAX_BYTES:
            break
    tenant_key = "anon"
    origin = request.headers.get("origin") or ""
    if origin:
        from urllib.parse import urlsplit as _urlsplit

        tenant_key = (_urlsplit(origin).hostname or "anon")[:128]
    status, payload = _csp_report_store.ingest(
        body,
        client_ip=request.client.host if request.client else "unknown",
        tenant_key=tenant_key)
    return JSONResponse(payload, status_code=status)


app.add_middleware(_OAuthHeadersMiddleware)
from app.routers import adapters as _adapters_router
from app.routers import costs as _costs_router
from app.routers import dispatch_score as _dispatch_score_router
from app.routers import inbox as _inbox_router
from app.routers import plugins as _plugins_router

app.include_router(_costs_router.router)
app.include_router(_inbox_router.router)
app.include_router(_dispatch_score_router.router)
app.include_router(_adapters_router.router)
app.include_router(_plugins_router.router)
from app.routers.costs import _cost_call  # noqa: E402,F401  (fleet deliver path)
logger = logging.getLogger("agent_fleet_hub")

# #yahj8m B1 wiring: JSON log formatter installed (sanitize in
# formatter), alert sender = audit system.notice record + wake
# attempt, background probe loop reports all four checks.
metrics_service.install_json_logging()


def _alert_wake_targets():
    """Real operator wake targets: the configured fleet lead agent
    per tenant (AI_FLEET_FLEET_LEAD_AGENT {tenant: agent_id}).
    No agents live in sys:operator, so waking there was a dead leg
    (always no_channel). Malformed config = no targets, fail
    closed, never a guessed recipient."""
    raw = os.environ.get(fleet_service.LEAD_AGENT_ENV, "")
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        return []
    if not isinstance(parsed, dict):
        return []
    targets = []
    for tenant_id, agent_id in sorted(parsed.items()):
        if (isinstance(tenant_id, str) and tenant_id.strip()
                and isinstance(agent_id, str) and agent_id.strip()):
            targets.append((tenant_id.strip(),
                            agent_id.strip().lower()))
    return targets


def _alert_sender(rule, severity, detail):
    """Alert exit (design: Hub system.notice + wake). Success =
    system.notice audit record stored AND at least one real lead
    wake queued/coalesced. Audit-only (no_channel / downgraded /
    batched / ignored / no configured lead) is failure: the dedup
    window is not committed and health degrades, never a silent
    audit line nobody is woken by. Per-target outcomes counted."""
    try:
        audit.record("sys:operator", "system.notice", str(rule)[:128],
                     {"severity": str(severity),
                      "detail": metrics_service.sanitize_log_text(detail)})
    except Exception:
        logger.exception("alert system.notice record failed")
        return False
    targets = _alert_wake_targets()
    if not targets:
        metrics_service.REGISTRY.inc(
            "hub_alert_wake_total",
            {"channel": "wake", "result": "fail"})
        logger.warning(
            "alert wake: no fleet lead configured (%s unset/empty)",
            fleet_service.LEAD_AGENT_ENV)
        return False
    woken = False
    for tenant_id, agent_id in targets:
        try:
            result = wake_notify.notify(
                tenant_id, agent_id, "fleet_urgent",
                sender_agent_id="system", level="urgent")
        except Exception:
            logger.exception("alert wake attempt failed")
            result = "ignored"
        ok = result in ("queued", "coalesced")
        woken = woken or ok
        metrics_service.REGISTRY.inc(
            "hub_alert_wake_total",
            {"channel": "wake", "result": "ok" if ok else "fail"})
    return woken


metrics_service.ALERTS.sender = _alert_sender
_AUDIT_CHECKPOINT = {"seq": 0, "hash": None}


def _probe_tick():
    """One probe round (threadpool): db/audit_chain/outbox/sse.
    Failures report down/degraded and fire deduped alerts; a probe
    error is itself a degraded check, never silent ok."""
    probes = metrics_service.PROBES
    # db
    try:
        pool = db.pool_stats()
        down = isinstance(pool, dict) and bool(pool.get("error"))
        probes.report("db", "down" if down else "ok",
                      "pool error" if down else "")
        waiting = pool.get("waiting") if isinstance(pool, dict) else None
        if isinstance(waiting, (int, float)) \
                and not isinstance(waiting, bool):
            metrics_service.REGISTRY.set_gauge(
                "hub_db_pool_waiting", waiting)
    except Exception:
        probes.report("db", "down", "pool_stats failed")
    # audit_chain: incremental verify from kept checkpoint anchor
    try:
        result = audit.verify_chain(
            after_seq=_AUDIT_CHECKPOINT["seq"],
            anchor_hash=_AUDIT_CHECKPOINT["hash"])
        if result.get("ok"):
            _AUDIT_CHECKPOINT["seq"] = result.get("head_seq") or 0
            _AUDIT_CHECKPOINT["hash"] = result.get("head_hash")
            probes.report("audit_chain", "ok")
            metrics_service.REGISTRY.set_gauge(
                "hub_audit_head_seq", _AUDIT_CHECKPOINT["seq"])
            metrics_service.REGISTRY.inc(
                "hub_audit_verify_total", {"result": "ok"})
        else:
            probes.report("audit_chain", "down",
                          "chain verify failed")
            metrics_service.REGISTRY.inc(
                "hub_audit_verify_total", {"result": "fail"})
            metrics_service.ALERTS.fire(
                "audit_chain", "p0", "audit chain verify failed")
    except Exception:
        probes.report("audit_chain", "degraded", "verify error")
        metrics_service.ALERTS.fire(
            "audit_chain", "p1", "audit chain verify error")
    # outbox + sse from forwarder status
    try:
        status = events_service.forwarder_status()
        head = db.get_max_hub_event_seq()
        pending = max(0, (head or 0) - (status.get("last_seen_seq") or 0))
        metrics_service.REGISTRY.set_gauge("hub_outbox_pending", pending)
        metrics_service.REGISTRY.set_gauge(
            "hub_sse_connections", status.get("subscribers") or 0)
        metrics_service.REGISTRY.set_gauge(
            "hub_events_unknown_schema_version_total",
            events_service.unknown_version_skipped_count())
        stale = status.get("last_poll_age_seconds")
        if pending > 1000:
            probes.report("outbox", "degraded",
                          f"backlog {pending} over 1000")
            metrics_service.ALERTS.fire(
                "outbox_backlog", "p1", f"pending={pending}")
        elif stale is not None and stale > 60:
            probes.report("outbox", "degraded", "forwarder stale")
            metrics_service.ALERTS.fire(
                "outbox_stale", "p1", f"stale={int(stale)}s")
        else:
            probes.report("outbox", "ok")
        if status.get("last_error"):
            probes.report("sse", "degraded", "forwarder poll error")
        else:
            probes.report("sse", "ok")
    except Exception:
        probes.report("outbox", "degraded", "probe error")
        probes.report("sse", "degraded", "probe error")


async def _probe_loop():
    interval = 15.0
    try:
        interval = float(os.environ.get(
            "AI_FLEET_PROBE_INTERVAL_SECONDS", "15"))
    except ValueError:
        interval = 15.0
    while True:
        try:
            await run_in_threadpool(_probe_tick)
        except Exception:
            logger.exception("probe tick failed")
        await asyncio.sleep(max(1.0, interval))


_PROBE_TASK = None

# #e4rha2/#dr55ju production wiring singletons (cards_wiring).
_CARDS_HEALTH, _CARDS_CONFIRM = cards_wiring.make_production(
    approvals_service, logger)


@app.on_event("startup")
def startup():
    # Refuse to start on a malformed key configuration (e.g. a tenant id that
    # collides with a reserved system actor, or a weak/reused operator key).
    problems = identity.validate_key_config()
    if problems:
        raise RuntimeError("invalid key configuration: " + "; ".join(problems))
    db.init_db()
    with db.connect() as _conn:
        thin_client_service.ensure_tables(_conn)
    # Internal-messaging approval backlog void (owner 2026-12-19:
    # internal communication never needs approval). Rows requested
    # before the exemption are stale; deny them in bulk so the
    # approvals page does not carry thousands of dead items.
    try:
        _voided = approvals_service.void_pending_internal_messaging()
    except Exception:
        # Cleanup must never take Hub startup down (wuse M1, PR #354);
        # the backlog simply stays pending for the next start.
        logger.exception(
            "internal-messaging approval void failed at startup")
        _voided = 0
    if _voided:
        logger.info("voided %d stale internal-messaging approvals",
                    _voided)
    # P2: persistent job queue worker (adapter auto-wake etc.);
    # recovers expired leases from before a restart/release.
    from app import job_runner as _job_runner

    adapter_service.register_job_handlers()
    from app import codex_runner as _codex_runner

    _codex_runner.register_job_handlers()
    from app import vendor_runners as _vendor_runners

    _vendor_runners.register_job_handlers()
    _job_runner.start()
    # #c98gun: log (never refuse) Active members without a valid
    # subscription. The periodic review is NOT started here -- no running
    # event loop in this sync hook (D1); see _start_subscription_review.
    subscriptions.warn_active_agents_without_subscription()
    # #yrqyzz Stage 1 (Hub side): hub_events retention is 7 days (design
    # §1.4); sweep once at startup, same cadence the rest of the schema
    # bootstraps at. Only deletes outbox rows -- messages/audit untouched.
    db.purge_hub_events_older_than(days=7)
    # #k0v13z: dispatch keys share the 7-day window (design §2.4); only
    # key rows are deleted, never tasks.
    db.purge_task_dispatch_keys_older_than(days=7)
    # NOTE (D1): the in-process forwarder is NOT started here. This sync
    # hook runs in a threadpool thread with no running event loop, so
    # create_task() here could never execute (the task was never
    # awaited and live push was dead). It is started by the async
    # _start_event_forwarder handler below, which runs in the loop.


_FORWARDER_TASK: asyncio.Task | None = None


@app.on_event("startup")
async def _raise_threadpool_limit():
    """Sync endpoints share anyio's threadpool (default 40 tokens).
    Fleet polling saturates it: /health alone took 7.7s queued behind
    sync handlers while pool connections sat idle (2026-12-19).
    Raise to AI_FLEET_THREADPOOL_TOKENS (default 128), capped at the
    DB pool borrow capacity (size + queue_max): sync handlers borrow
    pool connections, so tokens above capacity convert graceful
    threadpool queueing into PoolExhausted under burst (#337 B2)."""
    import os as _os

    import anyio

    try:
        requested = int(_os.environ.get("AI_FLEET_THREADPOOL_TOKENS", "128"))
    except ValueError:
        requested = 128
    tokens = _db_pool.clamp_threadpool_tokens(requested)
    anyio.to_thread.current_default_thread_limiter().total_tokens = tokens


@app.on_event("startup")
async def _start_event_forwarder():
    """Start (or restart) the single in-process hub_events forwarder.

    Runs in the event loop, so asyncio.create_task() actually schedules
    the loop (D1). Restart-on-startup keeps the tail cursor fresh: a
    forwarder started against an earlier database (e.g. a previous
    TestClient portal's tmp DB) tails a seq cursor the current database
    will never reach, so the old task is cancelled first. In production
    (one uvicorn worker, one startup) this is just a plain start.
    """
    global _FORWARDER_TASK
    if _FORWARDER_TASK is not None and not _FORWARDER_TASK.done():
        _FORWARDER_TASK.cancel()
    _FORWARDER_TASK = asyncio.create_task(events_service.forwarder_loop())


_REVIEW_TASK: asyncio.Task | None = None


@app.on_event("startup")
async def _start_subscription_review():
    """#c98gun D5: start (or restart) the subscription review loop. Same
    shape as _start_event_forwarder: runs in the event loop so
    create_task() actually schedules it; a task left over from an earlier
    startup (e.g. a previous TestClient portal) is cancelled first. The
    loop reviews once immediately, then every
    AI_FLEET_SUBSCRIPTION_REVIEW_INTERVAL_HOURS."""
    global _REVIEW_TASK
    if _REVIEW_TASK is not None and not _REVIEW_TASK.done():
        _REVIEW_TASK.cancel()
    _REVIEW_TASK = asyncio.create_task(subscriptions.review_loop())


_ENTITLEMENT_SYNC_TASK: asyncio.Task | None = None


@app.on_event("startup")
async def _start_entitlement_sync():
    """1b: Neon->Hub entitlement pull every minute + daily reconcile.
    Idle when Neon is unconfigured (local records only). Same restart
    shape as _start_subscription_review."""
    global _ENTITLEMENT_SYNC_TASK
    if _ENTITLEMENT_SYNC_TASK is not None and not _ENTITLEMENT_SYNC_TASK.done():
        _ENTITLEMENT_SYNC_TASK.cancel()
    _ENTITLEMENT_SYNC_TASK = asyncio.create_task(
        entitlement_service.sync_loop())


_FLEET_SWEEP_TASK: asyncio.Task | None = None


@app.on_event("startup")
async def _start_fleet_sweep():
    """P0 fleet: start (or restart) the no-AI sweep loop (lease expiry ->
    holder lost + task back to open; due defaults of reversible questions;
    lost action-card decisions). Same shape as _start_event_forwarder. It
    only runs inside the Hub process; no external scheduler is configured."""
    global _FLEET_SWEEP_TASK
    if _FLEET_SWEEP_TASK is not None and not _FLEET_SWEEP_TASK.done():
        _FLEET_SWEEP_TASK.cancel()
    _FLEET_SWEEP_TASK = asyncio.create_task(fleet_service.sweep_loop())


_CARDS_CONFIRM_TASK: asyncio.Task | None = None


@app.on_event("startup")
async def _start_cards_confirm():
    """#dr55ju: 4h reminders / 24h timeout tick loop, same restart
    shape as _start_fleet_sweep. Interval via
    AI_FLEET_CARDS_CONFIRM_INTERVAL_SECONDS (300s default)."""
    global _CARDS_CONFIRM_TASK
    if _CARDS_CONFIRM_TASK is not None and not _CARDS_CONFIRM_TASK.done():
        _CARDS_CONFIRM_TASK.cancel()
    _CARDS_CONFIRM_TASK = asyncio.create_task(_CARDS_CONFIRM.confirm_loop())


@app.on_event("startup")
async def _start_probes():
    """#yahj8m B1: background probe loop (same restart shape)."""
    global _PROBE_TASK
    if _PROBE_TASK is not None and not _PROBE_TASK.done():
        _PROBE_TASK.cancel()
    _PROBE_TASK = asyncio.create_task(_probe_loop())


@app.on_event("shutdown")
def shutdown():
    # Close the current denial window so its counts reach the audit log.
    _flush_denials(force=True)


# T09 / whitepaper §8.3 "security anomalies": requests our code refuses are
# audited. Only fastapi.HTTPException raised by this app counts; Starlette's
# own 404/405 for unknown routes are not recorded (scanner noise). 429 is the
# brute-force backoff (app/identity/attempts.py); like every denial it goes
# through denial_limiter, so a guessing flood cannot grow the log either.
AUDITED_DENIALS = {401, 403, 404, 409, 429}

# Flood protection: only the first few denials per source/principal and
# window get their own entry; the rest are counted into summaries. See
# app/observability/denials.py for the bound.
denial_limiter = DenialLimiter(
    window_seconds=config.DENIAL_WINDOW_SECONDS,
    per_source=config.DENIAL_PER_SOURCE,
    per_principal=config.DENIAL_PER_PRINCIPAL,
    max_sources=config.DENIAL_MAX_SOURCES,
    max_individual=config.DENIAL_MAX_INDIVIDUAL,
)

# Path and reason are partly caller-controlled (path parameters); keep the
# individual entries bounded in size.
MAX_LOGGED_TEXT = 256


def _clip(text: str) -> str:
    return text if len(text) <= MAX_LOGGED_TEXT else text[:MAX_LOGGED_TEXT]


def _route_template(request: Request) -> str:
    """Route pattern such as /tasks/{task_id}: a bounded set of values, unlike
    the raw path, so it is safe to count by."""
    route = request.scope.get("route")
    if route is not None and getattr(route, "path", None):
        return route.path
    for candidate in request.app.router.routes:
        match, _ = candidate.matches(request.scope)
        if match == Match.FULL:
            return getattr(candidate, "path", "<unmatched>")
    return "<unmatched>"


def _source(request: Request) -> str:
    # The direct peer. Behind a reverse proxy this is the proxy for every
    # client; X-Forwarded-For is not trusted (spoofable). The bound holds
    # either way, only the per-source detail gets coarser.
    return request.client.host if request.client else "unknown"


def _write_summaries(summaries: list) -> None:
    for s in summaries:
        audit.record(s["actor"], "request.denied.summary", s["target"], s["detail"])


def _flush_denials(force: bool = False) -> None:
    try:
        _write_summaries(denial_limiter.flush(force=force))
    except Exception:
        logger.exception("failed to write denial summaries")


def _record_denial(request: Request, exc: HTTPException) -> None:
    try:
        _write_denial(request, exc)
    except Exception:
        # The request is refused either way; an audit write failure must
        # not turn a 401/403 into a 500. It is logged, not swallowed.
        logger.exception("failed to audit denied request %s %s", request.method, request.url.path)


def _write_denial(request: Request, exc: HTTPException) -> None:
    auth = getattr(request.state, "auth", None)
    claimed = getattr(request.state, "claimed", None)
    if auth is not None:
        actor, who = auth["tenant_id"], audit.principal(auth)
    elif claimed is not None:
        # A refused agent key: file it under the tenant the key names, so
        # that tenant sees a suspended/unregistered agent still trying.
        actor = claimed["tenant_id"]
        who = {"kind": "refused_agent_key", "agent_id": claimed["agent_id"]}
    else:
        actor, who = UNAUTHENTICATED_ACTOR, {"kind": None, "agent_id": None}
    source = _source(request)
    route = _route_template(request)
    write, summaries = denial_limiter.decide(
        actor=actor,
        principal=who,
        source=source,
        status=exc.status_code,
        route=route,
        # File routes bucket separately so denial summaries never
        # mix hidden-material refusals into agent-visible counts
        # (storage.list_audit hides file-scope summaries from agents).
        scope="files" if route == "/files"
        or route.startswith("/files/") else "other",
    )
    _write_summaries(summaries)
    if not write:
        return
    path = request.url.path
    detail = {
        "status": exc.status_code,
        "method": request.method,
        "path": _clip(path),
        "reason": _clip(exc.detail) if isinstance(exc.detail, str) else "denied",
        "principal": who,
        "source": source,
    }
    if len(path) > MAX_LOGGED_TEXT:
        detail["path_truncated"] = True
    audit.record(actor, "request.denied", _clip(path), detail)


@app.exception_handler(StarletteHTTPException)
async def audited_http_exception_handler(request: Request, exc: StarletteHTTPException):
    if isinstance(exc, HTTPException) and exc.status_code in AUDITED_DENIALS:
        await run_in_threadpool(_record_denial, request, exc)
    # F6r-residual: a detail echoing caller text must never 500 the
    # render on a lone surrogate.
    exc.detail = mcp_policy.clean_surrogates_deep(exc.detail)
    if request.url.path.startswith("/oauth/"):
        # Every OAuth error branch (incl. auth-layer refusals)
        # carries no-store + no-referrer.
        exc.headers = {**(exc.headers or {}),
                       "Cache-Control": "no-store",
                       "Referrer-Policy": "no-referrer"}
    return await http_exception_handler(request, exc)


def _json_safe(value):
    """Validation-error payloads echo caller input; non-finite floats
    (1e999 / Infinity / NaN in a JSON body) are not JSON-serializable
    and used to turn the 422 into a 500 while rendering. Replace them
    (and other non-JSON values) with their text form, recursively."""
    if isinstance(value, float) and not math.isfinite(value):
        return repr(value)
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request,
                                       exc: RequestValidationError):
    # F6r-residual: constrained str fields reject lone surrogates
    # (string_unicode) and the default handler echoes the raw input,
    # so rendering the 422 itself 500d. Degrade the echoed input
    # (surrogates -> U+FFFD, non-finite floats -> text).
    headers = ({"Cache-Control": "no-store",
                "Referrer-Policy": "no-referrer"}
               if request.url.path.startswith("/oauth/") else None)
    return JSONResponse(
        status_code=422,
        content={"detail": mcp_policy.clean_surrogates_deep(
            _json_safe(jsonable_encoder(exc.errors())))},
        headers=headers,
    )


@app.exception_handler(db.PoolExhausted)
async def pool_exhausted_handler(request: Request, exc: db.PoolExhausted):
    # Backpressure (#tm1ktj): PoolExhausted is raised only at borrow
    # time, before this request wrote through that connection (nested
    # borrows roll the outer transaction back), so a bounded 503 with
    # jittered Retry-After is safe for idempotent/retrying clients and
    # replaces the old fd-exhaustion 500 storm.
    return JSONResponse(
        status_code=503,
        content={"detail": {"code": "pool_exhausted",
                            "message": "服务繁忙, 请稍后重试"}},
        headers={"Retry-After": str(random.choice((2, 3)))},
    )


@app.exception_handler(sqlite3.OperationalError)
async def sqlite_operational_handler(request: Request,
                                     exc: sqlite3.OperationalError):
    # database is locked/busy: the handler cannot tell whether the
    # failure happened before commit (retryable) or during commit
    # (uncertain state), so it must not blanket-map to retryable 503.
    # Surface a distinct code at 500; pool_exhausted is the retryable
    # backpressure signal.
    msg = str(exc).lower()
    if "locked" in msg or "busy" in msg:
        return JSONResponse(
            status_code=500,
            content={"detail": {"code": "db_locked",
                                "message": "数据库忙, 请稍后重试"}},
        )
    return JSONResponse(
        status_code=500,
        content={"detail": {"code": "db_error", "message": "数据库错误"}},
    )


@app.get("/health")
async def health():
    # Additive deploy identity: rolling deploy injects the main sha;
    # absent (local dev) reports unknown, never another env value.
    payload = {"status": "ok", "service": "agent-fleet-hub",
               "version": "1.0.0-fleet-kit",
               "commit": (os.environ.get("OCTOPUS_COMMIT")
                          if re.fullmatch(r"[0-9a-f]{40}",
                                          os.environ.get("OCTOPUS_COMMIT") or "")
                          else "unknown"),
               "db_pool": db.pool_stats()}
    # #yahj8m: itemized checks from cached probes (no DB query on
    # this path beyond pool_stats); unknown probe = degraded check,
    # only a down check flips status. Public face: conclusions only.
    try:
        _pool = payload["db_pool"]
        metrics_service.PROBES.report(
            "db", "down" if (isinstance(_pool, dict)
                             and _pool.get("error")) else "ok")
        _checks = metrics_service.PROBES.snapshot()
        payload["checks"] = _checks
        if metrics_service.PROBES.overall(_checks) == "down":
            payload["status"] = "degraded"
    except Exception:
        logger.exception("health checks failed")
    # #e4rha2: feed the real health payload into alert grading/dedup.
    # Alerting must never take /health down.
    try:
        _CARDS_HEALTH.health_tick(dict(payload, db_ok=not (isinstance(payload["db_pool"], dict) and payload["db_pool"].get("error"))))
    except Exception:
        logger.exception("cards health_tick failed")
    return payload


# --- P2 (#q4hrx1) browser sessions -------------------------------------
def _session_response(tenant_id, token, csrf, kicked):
    resp = JSONResponse({"tenant_id": tenant_id, "role": "tenant_admin",
                         "csrf_token": csrf, "kicked_sessions": len(kicked)})
    from app import browser_sessions as _bs
    resp.headers["set-cookie"] = _bs.cookie_header(token)
    return resp


def _mint_session(request, auth):
    from app import browser_sessions as _bs
    token, csrf, kicked = _bs.create_session(
        auth["tenant_id"], ua=request.headers.get("user-agent", ""))
    try:
        audit.record(auth["tenant_id"], "session.created", auth["tenant_id"],
                     {"kicked": len(kicked)})
    except Exception:
        pass
    return _session_response(auth["tenant_id"], token, csrf, kicked)


@app.post("/auth/session")
def create_browser_session(request: Request, auth=Depends(require_tenant_auth)):
    """Login: tenant key (header, never stored by PWA) -> session cookie."""
    if auth.get("auth_kind") == "session":
        raise HTTPException(status_code=403, detail="already a session")
    return _mint_session(request, auth)


@app.post("/auth/session/exchange")
def exchange_browser_session(request: Request,
                             auth=Depends(require_tenant_auth)):
    """Migration: valid unrevoked tenant key -> session, then the old
    key is tombstoned. Rate: IP 10/min, tenant 30/min; over-limit
    creates no session and does not revoke the key."""
    from app import browser_sessions as _bs
    from app.identity import keyhash as _kh

    if auth.get("auth_kind") == "session":
        raise HTTPException(status_code=403, detail="already a session")
    ip = request.client.host if request.client else "unknown"
    if not _bs.exchange_limiter.allow(f"ip:{ip}", _bs.EXCHANGE_IP_LIMIT):
        raise HTTPException(status_code=429, detail="exchange rate limited")
    if not _bs.exchange_limiter.allow(
            f"tenant:{auth['tenant_id']}", _bs.EXCHANGE_TENANT_LIMIT):
        raise HTTPException(status_code=429, detail="exchange rate limited")
    resp = _mint_session(request, auth)
    presented = request.headers.get("x-api-key") or ""
    hashes = list(_kh.presented_hashes(
        presented, os.environ.get(_kh.PEPPER_ENV, "")).values()) \
        if presented else []
    _bs.tombstone_tenant_key(hashes, auth["tenant_id"])
    try:
        audit.record(auth["tenant_id"], "session.exchanged",
                     auth["tenant_id"], {"old_key_revoked": bool(hashes)})
    except Exception:
        pass
    return resp


@app.get("/auth/session")
def current_browser_session(request: Request):
    from app import browser_sessions as _bs
    from app.identity import _session_auth
    # Same layer as every session route: stop revokes + 401, no touch
    # during stop (#381 B-STOP-SSE).
    if _session_auth(request) is None:
        raise HTTPException(status_code=401, detail="invalid or expired session")
    token = _bs.session_token_from_scope(request.scope) or ""
    sess = request.state.session
    return {"tenant_id": sess["tenant_id"], "role": sess["role"],
            "csrf_token": _bs.csrf_for(token),
            "session_epoch": sess["session_epoch"],
            "role_epoch": sess["role_epoch"],
            "absolute_deadline": sess["absolute_deadline"]}


@app.delete("/auth/session")
def delete_browser_session(request: Request):
    from app import browser_sessions as _bs
    token = _bs.session_token_from_scope(request.scope) or ""
    sess = _bs.validate_session(token, touch=False)
    _bs.revoke_session(token, reason="logout")
    if sess:
        try:
            audit.record(sess["tenant_id"], "session.revoked",
                         sess["tenant_id"], {"reason": "logout"})
        except Exception:
            pass
    resp = JSONResponse({"revoked": True})
    resp.headers["set-cookie"] = _bs.clear_cookie_header()
    return resp


@app.post("/auth/session/rotate")
def rotate_browser_session(request: Request):
    from app import browser_sessions as _bs
    token = _bs.session_token_from_scope(request.scope) or ""
    out = _bs.rotate_session(token, ua=request.headers.get("user-agent", ""))
    if out is None:
        raise HTTPException(status_code=401, detail="invalid or expired session")
    new_token, csrf, kicked = out
    sess = _bs.validate_session(new_token, touch=False)
    return _session_response(sess["tenant_id"], new_token, csrf, kicked)


@app.post("/admin/sessions/revoke-all")
def revoke_all_browser_sessions(auth=Depends(require_tenant_auth)):
    from app import browser_sessions as _bs
    n = _bs.revoke_all(auth["tenant_id"], reason="admin_revoke_all")
    try:
        audit.record(auth["tenant_id"], "session.revoke_all",
                     auth["tenant_id"], {"revoked": n})
    except Exception:
        pass
    return {"revoked": n}


@app.post("/import")
def import_thin_client_package(body: dict = Body(...),
                               auth=Depends(require_tenant_auth)):
    """P7 (#x892lb): import one retired embedded-Hub export package.

    Tenant-auth only; the version/sync-protocol gate middleware has
    already refused too-old clients with 426. Manifest validation
    (seven categories, counts, sha256) runs before any write, so a
    mismatch aborts with no half import. Re-importing the same
    package is idempotent; imported agents land Pending (non-Active)
    awaiting re-redeem. The import event joins the cloud audit chain
    linked to the source package sha256; if recording it fails, an
    idempotent retry records it then.
    """
    try:
        package = thin_client_service.validate_package(
            body, tenant_id=auth["tenant_id"],
            reserved_agent_ids=RESERVED_AGENT_IDS)
    except thin_client_service.ThinClientError as e:
        raise HTTPException(status_code=422, detail=e.code)
    with db.connect() as conn:
        result = thin_client_service.import_package(
            conn, tenant_id=auth["tenant_id"], package=package,
            now_iso=db.now_iso())
    if result.pop("needs_audit"):
        audit.record(
            auth["tenant_id"], "thin_client.import",
            result["package_sha256"],
            {"package_sha256": result["package_sha256"],
             "counts": result["counts"], "status": result["status"],
             "principal": audit.principal(auth)})
        with db.connect() as conn:
            thin_client_service.mark_audit_recorded(
                conn, tenant_id=auth["tenant_id"],
                package_sha256=result["package_sha256"])
    return result


class AgentIn(BaseModel):
    agent_id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    # 连接流程: 先在 Hub 挂名, agent 真连上时才有 endpoint, 故可空/可省略。
    # 此前 min_length=1 让桌面端表单 (endpoint 传空串) 每次连接都 422。
    endpoint: str = ""
    capabilities: list[str] = []


@app.post("/agents")
def create_agent(body: AgentIn, auth=Depends(require_tenant_auth)):
    # F1/F1r: reserved ids (console/orchestrator/worker system senders +
    # user/owner/lead/sweeper principal tokens) name a system/caller
    # kind, never an agent; registering one (console above all) would
    # hand an external agent the system-sender identity.
    if body.agent_id.strip().lower() in RESERVED_AGENT_IDS:
        raise HTTPException(status_code=400, detail="reserved_agent_id")
    try:
        agent = registry.register_agent(
            auth["tenant_id"], body.agent_id, body.name, body.endpoint, body.capabilities
        )
    except ValueError as e:
        code = 400 if str(e) in ("invalid_capability", "reserved_agent_id") else 409
        raise HTTPException(status_code=code, detail=str(e))
    audit.record(
        auth["tenant_id"], "agent.register", body.agent_id,
        {"name": body.name, "principal": audit.principal(auth)},
    )
    return agent


class AgentProfileIn(BaseModel):
    # None = leave unchanged. name may not become empty; role may be
    # cleared. agent_id and product are not editable here.
    name: str | None = Field(default=None, max_length=256)
    role: str | None = Field(default=None, max_length=256)
    # Static capability tags, owner-maintained; None = unchanged.
    capabilities: list[str] | None = Field(default=None, max_length=32)
    # Response tier (realtime/near_realtime/daily); None = unchanged.
    response_tier: str | None = Field(default=None, max_length=32)
    # #qsbm6z: owner switch for agent-to-agent dispatch; None = unchanged,
    # default ON for every member.
    can_dispatch: bool | None = None


@app.patch("/agents/{agent_id}")
def update_agent_profile(agent_id: str, body: AgentProfileIn,
                         auth=Depends(require_tenant_auth)):
    if body.response_tier is not None:
        # Validate before any write: a bad tier must not leave the
        # profile half-landed.
        try:
            adapter_service.validate_tier_for_agent(
                auth["tenant_id"], agent_id, body.response_tier)
        except adapter_service.AdapterError as exc:
            raise HTTPException(status_code=exc.status, detail=exc.message)
    try:
        agent = registry.update_agent_profile(
            auth["tenant_id"], agent_id, body.name, body.role, body.capabilities,
            can_dispatch=body.can_dispatch,
        )
    except ValueError as e:
        detail = str(e)
        code = 404 if detail.endswith("not found") else 400
        raise HTTPException(status_code=code, detail=detail)
    if body.response_tier is not None:
        try:
            adapter_service.set_response_tier(
                auth["tenant_id"], agent_id, body.response_tier)
        except adapter_service.AdapterError as exc:
            raise HTTPException(status_code=exc.status, detail=exc.message)
    audit.record(
        auth["tenant_id"], "agent.update_profile", agent_id,
        {"name": agent["name"], "role": agent.get("role", ""),
         "capabilities": agent.get("capabilities", []),
         "response_tier": body.response_tier,
         "can_dispatch": agent.get("can_dispatch", True),
         "principal": audit.principal(auth)},
    )
    return _with_response_tier(auth["tenant_id"], agent)


def _with_response_tier(tenant_id, agent):
    tier = adapter_service.tier_of(tenant_id, agent["agent_id"])
    agent["response_tier"] = tier
    agent["response_tier_label"] = adapter_service.TIER_LABELS[tier]
    return agent


class AgentOrderIn(BaseModel):
    # Full visible member sequence after a drag (#yta086). Bounded so a
    # malformed client cannot write an unbounded order list.
    agent_ids: list[str] = Field(default_factory=list, max_length=512)


@app.put("/agents/order")
def reorder_agents(body: AgentOrderIn, auth=Depends(require_tenant_auth)):
    """Owner drag-reorder: persist member order on the Hub so every
    client (and a restart) shows the same sequence. Tenant-key only --
    an agent key must not reshuffle the owner's list."""
    ids = [a.strip() for a in body.agent_ids]
    if not ids or any(not a for a in ids) or len(set(ids)) != len(ids):
        raise HTTPException(status_code=400, detail="invalid_agent_ids")
    ordered = db.set_agent_order(auth["tenant_id"], ids)
    if ordered is None:
        raise HTTPException(status_code=404, detail="agent not found")
    audit.record(
        auth["tenant_id"], "agent.reorder", "agents-order",
        {"agent_ids": ids, "principal": audit.principal(auth)},
    )
    return {"agent_ids": ordered}


@app.get("/agents")
def list_agents(auth=Depends(require_api_key)):
    return [_with_response_tier(auth["tenant_id"], agent)
            for agent in registry.list_agents(tenant_id=auth["tenant_id"])]


# First-screen aggregate: one request instead of four (agents,
# group-chats, tasks, needs-you). Tenant auth only, same shapes
# as the individual endpoints.
@app.get("/bootstrap")
def bootstrap(
    tasks_limit: int = Query(200, ge=1, le=1000),
    needs_limit: int = Query(50, ge=1, le=200),
    tenant: dict = Depends(require_tenant_auth),
):
    # Partition isolation: one failing section must not 500 the
    # whole first screen. Failed section -> None + errors[section]
    # = exception class name only (no message leak). Client falls
    # back to the single endpoint for a None section.
    tenant_id = tenant["tenant_id"]
    agent_id = tenant.get("agent_id")
    errors: dict[str, str] = {}
    sections: dict[str, object] = {}
    builders = {
        "agents": lambda: [
            _with_response_tier(tenant_id, agent)
            for agent in registry.list_agents(tenant_id=tenant_id)
        ],
        "group_chats": lambda: group_chat_service.list_chats(
            tenant_id, agent_id),
        "tasks": lambda: _with_participants_batch(
            orchestration.list_tasks(tenant_id, limit=tasks_limit)),
        "needs_you": lambda: room_ops_service.needs_you(
            tenant_id, limit=needs_limit),
    }
    for name, build in builders.items():
        try:
            sections[name] = build()
        except Exception as exc:  # noqa: BLE001 - partition degrade
            sections[name] = None
            errors[name] = type(exc).__name__
    return {**sections, "errors": errors}


# --- Tunnel connect codes (docs/tunnel-connect.md) ---
# The owner (tenant key, from the app) issues a one-time, short-lived
# code; the external agent redeems it over the tunnel for its own agent
# key and is Active immediately. The tenant key itself never leaves the
# owner's machine. Only hashes of code and issued key are stored.

class ConnectCodeIn(BaseModel):
    # Both optional: leave blank and the agent self-reports its name
    # (and product) when it redeems; the owner's prefill wins if given.
    agent_id: str = Field(default="", max_length=64)
    name: str = Field(default="", max_length=128)
    vendor: str = Field(default="", max_length=64)
    capabilities: list[str] = []
    # #a132nv: scopes the issued agent key will be bound to; None =
    # default explicit set (all but admin). Out-of-enum is refused
    # at creation, never silently widened.
    scopes: list[str] | None = None
    ttl_minutes: int = Field(default=15, ge=1, le=60)


class ConnectRedeemIn(BaseModel):
    code: str = Field(min_length=1, max_length=256)
    # Self-reported identity: display_name is the name the user gave
    # this agent (e.g. xuse), product the agent product (e.g. Muse).
    display_name: str = Field(default="", max_length=128)
    product: str = Field(default="", max_length=64)


@app.post("/connect-codes")
def create_connect_code(body: ConnectCodeIn, auth=Depends(require_tenant_auth)):
    agent_id = body.agent_id.strip().lower()
    if agent_id:
        if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,63}", agent_id):
            raise HTTPException(status_code=400, detail="invalid_agent_id")
        if agent_id in RESERVED_AGENT_IDS:
            raise HTTPException(status_code=400, detail="reserved_agent_id")
        existing = db.get_agent(agent_id)
        if existing is not None and existing["tenant_id"] != auth["tenant_id"]:
            raise HTTPException(status_code=409, detail="agent_id_taken")
    try:
        body.capabilities = registry.validate_capabilities(body.capabilities)
    except ValueError:
        raise HTTPException(status_code=400, detail="invalid_capability")
    try:
        scopes = (tenant_isolation.validate_scopes(body.scopes)
                  if body.scopes is not None
                  else tenant_isolation.DEFAULT_AGENT_SCOPES)
    except ValueError:
        raise HTTPException(status_code=400, detail="invalid_scope")
    code = secrets.token_urlsafe(32)
    now = datetime.now(timezone.utc)
    expires = now + timedelta(minutes=body.ttl_minutes)
    db.create_connect_code(
        identity.keyhash.hash_key(code), auth["tenant_id"], agent_id,
        body.name.strip(), body.vendor.strip(), body.capabilities,
        expires.isoformat(), now.isoformat(), scopes=scopes,
    )
    audit.record(auth["tenant_id"], "connect_code.create", agent_id,
                 {"ttl_minutes": body.ttl_minutes,
                  "principal": audit.principal(auth)})
    return {"code": code, "agent_id": agent_id,
            "expires_at": expires.isoformat()}


@app.post("/connect/redeem")
def redeem_connect_code(body: ConnectRedeemIn):
    # No API key: the one-time code (256-bit, <=60 min, single use) is
    # the credential. Unknown / used / expired / revoked outcomes are
    # intentionally indistinguishable so redemption does not leak code state.
    agent_key = "oct_" + secrets.token_urlsafe(32)
    now = datetime.now(timezone.utc)
    outcome, row = db.redeem_connect_code(
        identity.keyhash.hash_key(body.code.strip()),
        identity.keyhash.hash_key(agent_key, identity._pepper()),
        now.isoformat(), now,
        display_name=body.display_name, product=body.product,
    )
    if outcome == "agent_conflict":
        # Self-reported name collides with an existing agent (or the
        # owner-prefilled id belongs to another tenant). The code is
        # NOT spent: retry with a different name, or have the owner
        # prefill the existing agent_id to reconnect/rotate it.
        raise HTTPException(status_code=409, detail="agent_id_taken")
    if outcome == "invalid_name":
        raise HTTPException(status_code=400,
                            detail="invalid_display_name_or_product")
    if outcome != "ok":
        raise HTTPException(status_code=401, detail="invalid_connect_code")
    audit.record(row["tenant_id"], "connect_code.redeem", row["agent_id"],
                 {"principal": {"kind": "connect_code"}})
    return {"agent_id": row["agent_id"], "tenant_id": row["tenant_id"],
            "name": row["name"], "vendor": row["vendor"],
            "product": row.get("product", ""),
            "agent_key": agent_key, "status": "Active"}


@app.post("/agents/{agent_id}/disconnect")
def disconnect_agent(agent_id: str, auth=Depends(require_tenant_auth)):
    """#jwwcpv: disconnect a connected agent (owner action, app confirms
    twice before calling). Immediately offline, agent_key/session
    invalid (issued keys revoked + member suspended so env keys are
    refused too), audited with who/when/whom. Re-approval through the
    normal owner admission path is required before a fresh connect code
    can reconnect the same agent_id."""
    tenant_id = auth["tenant_id"]
    now = datetime.now(timezone.utc).isoformat()
    outcome = db.disconnect_agent(tenant_id, agent_id, now)
    if outcome is None:
        raise HTTPException(status_code=404, detail="agent not found")
    audit.record(tenant_id, "agent.disconnect", agent_id, {
        "agent_id": agent_id,
        "disconnected_at": now,
        "previous_status": outcome["previous_status"],
        "revoked_keys": outcome["revoked_keys"],
        "principal": audit.principal(auth),
    })
    agent = registry.get_agent(agent_id, tenant_id)
    agent["disconnected"] = True
    agent["revoked_keys"] = outcome["revoked_keys"]
    return agent


@app.post("/agents/{agent_id}/connect/revoke")
def revoke_connect_keys(agent_id: str, auth=Depends(require_tenant_auth)):
    _agent_in_tenant_or_404(agent_id, auth["tenant_id"])
    revoked = db.revoke_issued_agent_keys(
        auth["tenant_id"], agent_id, datetime.now(timezone.utc).isoformat())
    audit.record(auth["tenant_id"], "connect_code.revoke", agent_id,
                 {"revoked": revoked, "principal": audit.principal(auth)})
    return {"agent_id": agent_id, "revoked": revoked}


# --- Secret vault (docs/secret-vault.md) ---
# Owner (tenant key) writes secrets and grants; only a granted agent,
# with its own agent credential, can read a value back. The tenant key
# never reads a sensitive value back; the detail endpoint echoes only
# allowlisted non-sensitive fields of a structured value (#r9bsit).
# Body fields are untyped on purpose: a pydantic
# 422 echoes the offending input, and a secret value must never be
# echoed in any response -- validation is manual and error details are
# fixed codes (app/secret_vault.py).

_VAULT_ERROR_STATUS = {
    "invalid_secret_name": 400,
    "invalid_secret_value": 400,
    "invalid_agent_id": 400,
    "invalid_validity_days": 400,
    "unknown_agent": 400,
    "secret_value_too_large": 413,
    "secret_not_found": 404,
    "secret_not_granted": 403,
    "hub_only_secret": 400,
    # #342 connector tombstone pair write layer: monotonicity and
    # managed-record protections are client errors, never 404s that
    # would pretend the waterline record does not exist.
    "cleared_stamp_regression": 409,
    "managed_secret": 400,
    "managed_secret_expiry": 400,
    "managed_secret_delete_protected": 409,
    "secret_vault_unavailable": 503,
    "secret_decrypt_failed": 503,
}


def _vault_http(exc: vault_service.VaultError) -> HTTPException:
    code = str(exc)
    return HTTPException(
        status_code=_VAULT_ERROR_STATUS.get(code, 400), detail=code)


class SecretIn(BaseModel):
    name: object = None
    value: object = None
    # None = keep existing grants (create: grant nobody); a list
    # replaces the grant set.
    agent_ids: object = None
    # True = structured update: sensitive fields left blank keep the
    # stored values (#r9bsit). Only literal True counts.
    keep_sensitive_fields: object = None
    # Owner-entered validity in days. Absent = keep the running
    # expiry timer; null = never expires; a positive int restarts
    # the countdown from this write. model_fields_set tells absent
    # apart from explicit null.
    validity_days: object = None


class SecretGrantsIn(BaseModel):
    agent_ids: object = None


def _agent_id_list(raw):
    if raw is None:
        return None
    if not isinstance(raw, list):
        raise HTTPException(status_code=400, detail="invalid_agent_id")
    return raw


@app.post("/secrets")
def put_secret(body: SecretIn, auth=Depends(require_tenant_auth)):
    try:
        meta, created = vault_service.put_secret(
            auth["tenant_id"], body.name, body.value,
            _agent_id_list(body.agent_ids),
            keep_sensitive_fields=body.keep_sensitive_fields is True,
            validity_days=(body.validity_days
                           if "validity_days" in body.model_fields_set
                           else vault_service.VALIDITY_KEEP))
    except vault_service.VaultError as exc:
        raise _vault_http(exc)
    audit.record(auth["tenant_id"],
                 "secret.create" if created else "secret.update",
                 meta["name"],
                 {"agent_ids": meta["agent_ids"],
                  "validity_days": meta["validity_days"],
                  "expires_at": meta["expires_at"],
                  "principal": audit.principal(auth)})
    return {**meta, "created": created}


@app.get("/secrets")
def list_secrets(auth=Depends(require_tenant_auth)):
    return vault_service.list_secrets(auth["tenant_id"])


@app.get("/secrets/expiry/reminders")
def secret_expiry_reminders(auth=Depends(require_tenant_auth)):
    # The three pre-expiry reminders (7d / 3d / 1d ahead), claimed
    # atomically so each is delivered at most once per expiry. The
    # path has two segments after /secrets so it can never shadow
    # GET /secrets/{name} for a legal secret name (names carry no
    # slash): a secret literally named "expiry-reminders" keeps its
    # detail route. The owner client fetches this on the secrets
    # page; claiming here is the delivery.
    reminders = vault_service.due_expiry_reminders(auth["tenant_id"])
    for reminder in reminders:
        try:
            audit.record(auth["tenant_id"], "secret.expiry_reminder",
                         reminder["name"],
                         {"threshold_days": reminder["threshold_days"],
                          "expires_at": reminder["expires_at"],
                          "principal": audit.principal(auth)})
        except Exception:
            # The claim already flipped the flag; failing the
            # request now would burn the reminder unseen. Deliver
            # it and log the audit loss instead.
            logger.exception(
                "failed to audit secret.expiry_reminder for %s",
                reminder["name"])
    return {"reminders": reminders}


@app.get("/secrets/{name}")
def get_secret_detail(name: str, auth=Depends(require_tenant_auth)):
    # #r9bsit: clicking a saved item shows its contents again --
    # non-sensitive fields only; a password is never sent back to the
    # management UI. Audited by name only, like every vault access.
    try:
        detail = vault_service.get_detail(auth["tenant_id"], name)
    except vault_service.VaultError as exc:
        raise _vault_http(exc)
    audit.record(auth["tenant_id"], "secret.detail_view", name,
                 {"principal": audit.principal(auth)})
    return JSONResponse(detail, headers={"Cache-Control": "no-store"})


@app.post("/secrets/rotate")
def rotate_secrets(auth=Depends(require_tenant_auth)):
    try:
        result = vault_service.rotate(auth["tenant_id"])
    except vault_service.VaultError as exc:
        raise _vault_http(exc)
    audit.record(auth["tenant_id"], "secret.rotate", auth["tenant_id"],
                 {"rotated": result["rotated"],
                  "failed": result["failed"],
                  "principal": audit.principal(auth)})
    return result



_OAUTH_NO_STORE = {"Cache-Control": "no-store",
                   "Referrer-Policy": "no-referrer"}


def _oauth_http(exc):
    return HTTPException(status_code=exc.status, detail=exc.code,
                         headers=_OAUTH_NO_STORE)


def _oauth_audit_hook(action, principal=None):
    def hook(tenant_id, provider, account):
        detail = {"account": account}
        if principal is not None:
            detail["principal"] = principal
        audit.record(tenant_id, action, provider, detail)
    return hook


class OAuthStartIn(BaseModel):
    redirect_uri: object = None


class OAuthPasteIn(BaseModel):
    account: object = None
    token: object = None


@app.post("/oauth/{provider}/start")
def oauth_start(provider: str, body: OAuthStartIn,
                auth=Depends(require_tenant_auth)):
    try:
        # Audit-before-commit inside start(): an audit failure is
        # 503 oauth_audit_failed with no state row minted.
        url, session = oauth_service.start(
            auth["tenant_id"], provider, body.redirect_uri,
            audit_hook=_oauth_audit_hook(
                "oauth.start", audit.principal(auth)))
    except oauth_service.OAuthError as exc:
        raise _oauth_http(exc)
    resp = JSONResponse({"authorize_url": url},
                        headers=_OAUTH_NO_STORE)
    resp.set_cookie(oauth_service.SESSION_COOKIE, session,
                    max_age=oauth_service.STATE_TTL_SECONDS,
                    httponly=True, samesite="lax", path="/oauth/")
    return resp


@app.get("/oauth/{provider}/callback")
def oauth_callback(provider: str, request: Request,
                   code: str = "", state: str = ""):
    # Query carries code/state: never logged, never echoed. Errors
    # return fixed codes with the same no-store/no-referrer heads.
    try:
        result = oauth_service.callback(
            provider, code, state,
            request.cookies.get(oauth_service.SESSION_COOKIE, ""),
            oauth_service.admin_still_valid,
            audit_hook=_oauth_audit_hook("oauth.bind"))
    except oauth_service.OAuthError as exc:
        return JSONResponse({"detail": exc.code},
                            status_code=exc.status,
                            headers=_OAUTH_NO_STORE)
    resp = JSONResponse({"bound": True, "provider": provider,
                         "account": result["account"]},
                        headers=_OAUTH_NO_STORE)
    resp.delete_cookie(oauth_service.SESSION_COOKIE, path="/oauth/")
    return resp


@app.get("/oauth/bindings")
def oauth_bindings(auth=Depends(require_tenant_auth)):
    return JSONResponse(
        {"bindings": oauth_service.list_bindings(auth["tenant_id"])},
        headers=_OAUTH_NO_STORE)


@app.post("/oauth/{provider}/paste-token")
def oauth_paste(provider: str, body: OAuthPasteIn,
                auth=Depends(require_tenant_auth)):
    try:
        result = oauth_service.paste_token(
            auth["tenant_id"], provider,
            body.account if isinstance(body.account, str) else "",
            body.token if isinstance(body.token, str) else "",
            audit_hook=_oauth_audit_hook(
                "oauth.paste_bind", audit.principal(auth)))
    except oauth_service.OAuthError as exc:
        raise _oauth_http(exc)
    return JSONResponse(result, headers=_OAUTH_NO_STORE)


@app.post("/oauth/{provider}/refresh")
def oauth_refresh(provider: str, body: OAuthPasteIn,
                  auth=Depends(require_tenant_auth)):
    try:
        result = oauth_service.refresh(
            auth["tenant_id"], provider,
            body.account if isinstance(body.account, str) else "",
            audit_hook=_oauth_audit_hook(
                "oauth.refresh", audit.principal(auth)))
    except oauth_service.OAuthError as exc:
        raise _oauth_http(exc)
    return JSONResponse(result, headers=_OAUTH_NO_STORE)


@app.delete("/oauth/{provider}/binding")
def oauth_disconnect(provider: str, account: str = "",
                     auth=Depends(require_tenant_auth)):
    try:
        result = oauth_service.disconnect(
            auth["tenant_id"], provider, account,
            audit_hook=_oauth_audit_hook(
                "oauth.unbind", audit.principal(auth)))
    except oauth_service.OAuthError as exc:
        raise _oauth_http(exc)
    return JSONResponse(result, headers=_OAUTH_NO_STORE)


@app.delete("/secrets/{name}")
def delete_secret(name: str, auth=Depends(require_tenant_auth)):
    try:
        deleted = vault_service.delete_secret(auth["tenant_id"], name)
    except vault_service.VaultError as exc:
        raise _vault_http(exc)
    if not deleted:
        raise HTTPException(status_code=404, detail="secret_not_found")
    audit.record(auth["tenant_id"], "secret.delete", name,
                 {"principal": audit.principal(auth)})
    return {"name": name, "deleted": True}


class SecretExpiryIn(BaseModel):
    # Required in effect: a positive int restarts the countdown,
    # explicit null clears it. Absent is refused, so a client bug
    # cannot silently clear a timer the owner set.
    validity_days: object = None


@app.put("/secrets/{name}/expiry")
def set_secret_expiry(name: str, body: SecretExpiryIn,
                      auth=Depends(require_tenant_auth)):
    if "validity_days" not in body.model_fields_set:
        raise HTTPException(status_code=400,
                            detail="invalid_validity_days")
    try:
        meta = vault_service.set_expiry(
            auth["tenant_id"], name, body.validity_days)
    except vault_service.VaultError as exc:
        raise _vault_http(exc)
    audit.record(auth["tenant_id"], "secret.expiry", name,
                 {"validity_days": meta["validity_days"],
                  "expires_at": meta["expires_at"],
                  "principal": audit.principal(auth)})
    return meta


@app.put("/secrets/{name}/grants")
def set_secret_grants(name: str, body: SecretGrantsIn,
                      auth=Depends(require_tenant_auth)):
    agent_ids = _agent_id_list(body.agent_ids)
    if agent_ids is None:
        raise HTTPException(status_code=400, detail="invalid_agent_id")
    try:
        meta = vault_service.set_grants(auth["tenant_id"], name, agent_ids)
    except vault_service.VaultError as exc:
        raise _vault_http(exc)
    audit.record(auth["tenant_id"], "secret.grants", name,
                 {"agent_ids": meta["agent_ids"],
                  "principal": audit.principal(auth)})
    return meta


@app.get("/agent/secrets")
def list_agent_secrets(auth=Depends(require_agent_auth)):
    return vault_service.list_for_agent(auth["tenant_id"], auth["agent_id"], requester_tenant_id=auth["tenant_id"])


@app.get("/agent/secrets/{name}")
def get_agent_secret(name: str, auth=Depends(require_agent_auth)):
    try:
        value = vault_service.get_for_agent(
            auth["tenant_id"], auth["agent_id"], name, requester_tenant_id=auth["tenant_id"])
    except vault_service.VaultError as exc:
        # 403 for ungranted and nonexistent alike (no existence oracle);
        # the denial audit records who asked for which name.
        raise _vault_http(exc)
    # Audit who took which secret name, when (entry timestamp) -- never
    # the value. Recorded before the value is returned: if the audit
    # write fails, the read fails with it (fail closed).
    audit.record(auth["tenant_id"], "secret.access", name,
                 {"principal": audit.principal(auth)})
    return JSONResponse(
        {"name": name, "value": value},
        headers={"Cache-Control": "no-store"})


# --- #c98gun subscription admission ---
# Body models live here, not next to ApprovalRequestBody: FastAPI resolves
# a route's body annotation when the decorator runs, and the approve and
# subscription routes below are defined long before that class.


class SubscriptionIn(BaseModel):
    vendor: str = Field(min_length=1)
    plan_label: str = Field(min_length=1)
    account_ref_hash: str = Field(min_length=1)
    reference: str = ""
    expires_at: str = Field(min_length=1)
    notes: str = ""


class SubscriptionVerifyIn(BaseModel):
    verified_by: str = Field(min_length=1)
    notes: str = ""


class SubscriptionRevokeIn(BaseModel):
    notes: str = ""


class ApproveAgentBody(BaseModel):
    approval_id: str | None = None


ACCOUNT_REF_HASH_PATTERN = r"[0-9a-f]{64}"


def _admit_denied(auth, agent_id: str, reason: str):
    """Audit agent.admit_denied, then refuse with 403 `reason` (brief
    §2.5: every refused approval is audited). The denial handler also
    records the generic request.denied, as for every 403."""
    audit.record(auth["tenant_id"], "agent.admit_denied", agent_id, {
        "agent_id": agent_id,
        "reason": reason,
        "principal": audit.principal(auth),
    })
    raise HTTPException(status_code=403, detail=reason)


def _agent_in_tenant_or_404(agent_id: str, tenant_id: str):
    """Cross-tenant or unknown member -> 404 not_found (no existence leak)."""
    if db.get_agent(agent_id, tenant_id=tenant_id) is None:
        raise HTTPException(status_code=404, detail="not_found")


def _effective_or_latest_subscription(tenant_id: str, agent_id: str, now_dt):
    """Ruling 2 (xuse, 2026-12-08): a member's effective subscription is
    its row with status 'valid' that has not expired. When it has one,
    approve / suspend / GET judge that row, even while a newer declaration
    is pending; otherwise its latest row (None: no record). Read-only,
    outside any transaction: approve re-checks the same rule inside its
    CAS transaction (db.approve_agent_with_subscription)."""
    for s in db.list_subscriptions(tenant_id):
        if s["agent_id"] == agent_id and s["status"] == "valid":
            expires = _parse_iso_ts(s["expires_at"])
            if expires is not None and expires >= now_dt:
                return s
    return db.get_subscription(tenant_id, agent_id)


@app.post("/agents/{agent_id}/approve")
def approve_agent(agent_id: str, body: ApproveAgentBody | None = None,
                  auth=Depends(require_tenant_auth)):
    """Pending -> Active. #c98gun: three checks in a fixed order (brief
    §2.5), each with its own 403 detail: card -> subscription -> owner
    confirmation. The confirmation is consumed only after the CAS has
    committed (brief §4.4). No body = no confirmation = 403
    admission_not_confirmed (not 422)."""
    tenant_id = auth["tenant_id"]
    # 0. Member exists in this tenant (existing 404 detail).
    if db.get_agent(agent_id, tenant_id=tenant_id) is None:
        raise HTTPException(status_code=404, detail=f"agent {agent_id} not found")
    # 1. T13 card check, rule unchanged: no card at all is backward
    # compatible; a card that exists but is not VERIFIED blocks approval.
    existing_card = db.get_agent_card(agent_id)
    if existing_card is not None and \
            existing_card.get("verification_state") != "VERIFIED":
        _admit_denied(auth, agent_id, "card_not_verified")
    # 2. Subscription, read-only (re-checked in the CAS transaction, step 4).
    now_dt = datetime.now(timezone.utc)
    sub = _effective_or_latest_subscription(tenant_id, agent_id, now_dt)
    if sub is None or sub["status"] in (
        "pending_verification", "revoked", "superseded", "released"
    ):
        _admit_denied(auth, agent_id, "subscription_missing")
    if sub["status"] == "expired":
        _admit_denied(auth, agent_id, "subscription_expired")
    if sub["status"] != "valid":
        _admit_denied(auth, agent_id, "subscription_missing")
    expires = _parse_iso_ts(sub["expires_at"])
    if expires is None or expires < now_dt:
        # No grace at approve time (brief §2.5).
        _admit_denied(auth, agent_id, "subscription_expired")
    if db.is_subscription_hash_bound(tenant_id, agent_id, sub["account_ref_hash"]):
        _admit_denied(auth, agent_id, "subscription_bound")
    # 3. Owner confirmation, read-only (pattern of PUT /budgets/{id}/limit).
    approval_id = body.approval_id if body is not None else None
    if approval_id is None:
        _admit_denied(auth, agent_id, "admission_not_confirmed")
    confirmation = approvals_service.get_approval(approval_id)
    if confirmation is None or confirmation["tenant_id"] != tenant_id:
        raise HTTPException(status_code=404, detail="not_found")
    if (
        confirmation["operation"] != "agent.admit"
        or confirmation["target"] != agent_id
        or confirmation["status"] != "granted"
        or confirmation["used"]
    ):
        _admit_denied(auth, agent_id, "admission_not_confirmed")
    # 4. CAS + subscription re-check + confirmation consume in one
    # transaction (Codex P2, PR #50 round 1: consuming separately left a
    # crash window where the confirmation stayed reusable).
    outcome, _agent_row = "race", None
    for _attempt in range(3):
        outcome, _agent_row = db.approve_agent_with_subscription(
            tenant_id, agent_id, consume_approval_id=approval_id
        )
        if outcome != "race":
            break
    if outcome == "race":
        raise HTTPException(status_code=409, detail="agent_status_race")
    if outcome == "not_found":
        raise HTTPException(status_code=404, detail=f"agent {agent_id} not found")
    if outcome in ("subscription_missing", "subscription_expired", "subscription_bound"):
        _admit_denied(auth, agent_id, outcome)
    if outcome == "confirmation_consumed":
        # The confirmation was consumed (or revoked) after the read-only
        # check; the admission was rolled back with it.
        _admit_denied(auth, agent_id, "admission_not_confirmed")
    if outcome == "already_active":
        # No state change, but the presented confirmation is spent (the
        # storage call consumed it in its transaction, Codex P2 round 2).
        return registry.get_agent(agent_id, tenant_id)
    # 5. Audit only. agent.status.changed was already written inside
    # db.approve_agent_with_subscription's transaction; writing it here too
    # would emit it twice (#yrqyzz part-1 fallback lesson).
    audit.record(tenant_id, "agent.approve", agent_id, {
        "principal": audit.principal(auth),
        "approval_id": approval_id,
    })
    return registry.get_agent(agent_id, tenant_id)


@app.post("/agents/{agent_id}/suspend")
def suspend_agent(agent_id: str, auth=Depends(require_tenant_auth)):
    """#c98gun: a member leaving releases its subscription in force (it can
    be bound to someone else). Suspension itself never requires a
    subscription: a member without one is suspended as before."""
    tenant_id = auth["tenant_id"]
    if db.get_agent(agent_id, tenant_id=tenant_id) is None:
        raise HTTPException(status_code=404, detail=f"agent {agent_id} not found")
    target = _effective_or_latest_subscription(
        tenant_id, agent_id, datetime.now(timezone.utc)
    )
    if target is not None and target["status"] == "valid":
        row, _suspended, outcome = db.transition_subscription_status(
            tenant_id, agent_id, "released",
            subscription_id=target["subscription_id"],
        )
        if outcome == "race":
            raise HTTPException(status_code=409, detail="agent_status_race")
        if outcome == "ok":
            agent = registry.get_agent(agent_id, tenant_id)
            if agent["status"] != "Suspended":
                # Pending (verified, not yet approved) member: the release
                # suspends only Active members, so suspend it the usual way
                # (ruling 4: no regression for Pending members).
                try:
                    agent = registry.suspend_agent(tenant_id, agent_id)
                except ValueError as e:
                    raise HTTPException(status_code=404, detail=str(e))
            audit.record(tenant_id, "agent.suspend", agent_id,
                         {"principal": audit.principal(auth)})
            audit.record(tenant_id, "subscription.released", agent_id, {
                "agent_id": agent_id,
                "subscription_id": row["subscription_id"],
                "principal": audit.principal(auth),
            })
            return agent
        # not_found / not_flippable: the binding changed concurrently;
        # fall through to the plain suspension below.
    try:
        agent = registry.suspend_agent(tenant_id, agent_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    audit.record(tenant_id, "agent.suspend", agent_id, {"principal": audit.principal(auth)})
    # #yrqyzz: the agent.status.changed event lives inside
    # db.set_agent_status / db.transition_subscription_status; no
    # route-level event write.
    return agent


@app.post("/agents/{agent_id}/subscription")
def attach_subscription(agent_id: str, body: SubscriptionIn,
                        auth=Depends(require_tenant_auth)):
    """#c98gun: attach or update a declaration (pending_verification).
    Only the SHA-256 of the account identifier is accepted; the Hub never
    sees the raw value."""
    tenant_id = auth["tenant_id"]
    _agent_in_tenant_or_404(agent_id, tenant_id)
    if re.fullmatch(ACCOUNT_REF_HASH_PATTERN, body.account_ref_hash) is None:
        raise HTTPException(status_code=400, detail="account_ref_hash must be 64 lowercase hex")
    try:
        datetime.fromisoformat(body.expires_at.replace("Z", "+00:00"))
    except ValueError:
        raise HTTPException(status_code=400, detail="expires_at must be ISO-8601")
    row = db.upsert_subscription_declaration(
        tenant_id, agent_id, body.vendor, body.plan_label, body.account_ref_hash,
        body.reference, body.expires_at, body.notes,
    )
    audit.record(tenant_id, "subscription.attached", agent_id, {
        "agent_id": agent_id,
        "vendor": body.vendor,
        "plan_label": body.plan_label,
        "account_ref_hash": body.account_ref_hash,
        "expires_at": body.expires_at,
        "principal": audit.principal(auth),
    })
    return row


@app.post("/agents/{agent_id}/subscription/verify")
def verify_agent_subscription(agent_id: str, body: SubscriptionVerifyIn,
                              auth=Depends(require_tenant_auth)):
    """#c98gun: the admin verified the proof outside the Hub. The member's
    old valid row (if any) becomes superseded in the same transaction."""
    tenant_id = auth["tenant_id"]
    _agent_in_tenant_or_404(agent_id, tenant_id)
    try:
        row, superseded = db.verify_subscription(
            tenant_id, agent_id, body.verified_by, body.notes
        )
    except ValueError as e:
        if str(e) == "not_found":
            raise HTTPException(status_code=404, detail="not_found")
        if str(e) == "not_pending":
            raise HTTPException(status_code=409, detail="subscription_not_pending")
        if str(e) == "subscription_bound":
            raise HTTPException(status_code=403, detail="subscription_bound")
        raise
    entitlement_service.invalidate(tenant_id, agent_id)
    entitlement_service.invalidate(tenant_id, None)
    audit.record(tenant_id, "subscription.verified", agent_id, {
        "agent_id": agent_id,
        "verified_by": body.verified_by,
        "principal": audit.principal(auth),
    })
    if superseded is not None:
        audit.record(tenant_id, "subscription.superseded", agent_id, {
            "agent_id": agent_id,
            "subscription_id": superseded["subscription_id"],
            "principal": audit.principal(auth),
        })
    return row


@app.post("/agents/{agent_id}/subscription/revoke")
def revoke_agent_subscription(agent_id: str, body: SubscriptionRevokeIn,
                              auth=Depends(require_tenant_auth)):
    """#c98gun: revoke (cancelled / refunded / banned). An Active member is
    suspended in the same transaction; its agent key stops working."""
    tenant_id = auth["tenant_id"]
    _agent_in_tenant_or_404(agent_id, tenant_id)
    row, suspended, outcome = db.transition_subscription_status(
        tenant_id, agent_id, "revoked"
    )
    if outcome == "not_found":
        raise HTTPException(status_code=404, detail="not_found")
    if outcome == "not_flippable":
        raise HTTPException(status_code=409, detail="subscription_not_active")
    if outcome == "race":
        raise HTTPException(status_code=409, detail="agent_status_race")
    entitlement_service.invalidate(tenant_id, agent_id)
    entitlement_service.invalidate(tenant_id, None)
    audit.record(tenant_id, "subscription.revoked", agent_id, {
        "agent_id": agent_id,
        "subscription_id": row["subscription_id"],
        "notes": body.notes,
        "principal": audit.principal(auth),
    })
    if suspended:
        audit.record(tenant_id, "agent.suspend", agent_id, {
            "agent_id": agent_id,
            "principal": audit.principal(auth),
            "reason": "subscription_revoked",
        })
    return {
        "subscription": row,
        "agent_suspended": suspended,
        "agent": registry.get_agent(agent_id, tenant_id),
    }


@app.get("/agents/{agent_id}/subscription")
def get_agent_subscription(agent_id: str, auth=Depends(require_api_key)):
    """#c98gun: tenant key, or the member's own agent key. No record is
    200 with subscription null, not 404. The row shown is the one the
    status is derived from (ruling 2)."""
    if auth.get("agent_id") is not None and auth["agent_id"] != agent_id:
        raise HTTPException(status_code=403, detail="tenant admin credential required")
    tenant_id = auth["tenant_id"]
    _agent_in_tenant_or_404(agent_id, tenant_id)
    return {
        "agent_id": agent_id,
        "tenant_id": tenant_id,
        "subscription": _effective_or_latest_subscription(
            tenant_id, agent_id, datetime.now(timezone.utc)
        ),
        "subscription_status": db.subscription_status_for_agent(tenant_id, agent_id),
    }


@app.get("/entitlement/status")
def entitlement_status(auth=Depends(require_api_key)):
    """1a: the caller's entitlement state + 1b sync health. Allowlisted
    in every state so a refused client can always read its reason.
    payment_ref and credentials are never returned."""
    state = entitlement_service.sync_state()
    return {
        "tenant_id": auth["tenant_id"],
        "agent_id": auth.get("agent_id"),
        "state": entitlement_service.entitlement_state(
            auth["tenant_id"], auth.get("agent_id")),
        "gate_enabled": config.ENTITLEMENT_GATE_ENABLED,
        "sync": {
            "last_success_at": state["last_success_at"],
            "last_reconcile_at": state["last_reconcile_at"],
            "consecutive_failures": state["consecutive_failures"],
        },
    }


@app.post("/internal/entitlement/webhook")
async def entitlement_webhook(request: Request):
    """1b push path (webhook first, minute pull is the backstop):
    Neon-side changes land immediately and invalidate the decision
    cache, so revocation refuses within 5 minutes. HMAC-SHA256 over
    the raw body; unset secret disables the endpoint (fail closed)."""
    body = await request.body()
    signature = request.headers.get("x-entitlement-signature") or ""
    if not entitlement_service.verify_webhook_signature(body, signature):
        raise HTTPException(status_code=401, detail="bad_signature")
    try:
        payload = json.loads(body or b"{}")
    except ValueError:
        raise HTTPException(status_code=400, detail="bad_json")
    records = payload.get("records") if isinstance(payload, dict) else None
    if records is None and isinstance(payload, dict) and payload.get("tenant_id"):
        records = [payload]
    if not isinstance(records, list):
        raise HTTPException(status_code=400, detail="bad_records")
    try:
        result = await run_in_threadpool(
            entitlement_service.apply_records, records, "neon-webhook")
    except entitlement_service.EntitlementSyncError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"ok": True, **result}


# --- Payment entry (app/billing.py, docs/payment-entry-neon.md) ---
# /billing/ is entitlement-allowlisted so a refused client can always
# reach renewal. Real collection is fail-closed behind the billing
# kill switch + mode gates; defaults refuse every charge path.


class CheckoutIn(BaseModel):
    plan: str = Field(min_length=1)
    success_url: str = Field(min_length=1)
    cancel_url: str = Field(min_length=1)
    idempotency_key: str = Field(min_length=1)


@app.get("/billing/plans")
def billing_plans(auth=Depends(require_api_key)):
    """Plan catalogue + whether collection is open. No secrets."""
    return billing_service.plans()


@app.post("/billing/checkout-session")
def billing_checkout_session(body: CheckoutIn,
                             auth=Depends(require_api_key)):
    try:
        return billing_service.create_stripe_checkout_session(
            tenant_id=auth["tenant_id"],
            agent_id=auth.get("agent_id") or "",
            plan=body.plan, success_url=body.success_url,
            cancel_url=body.cancel_url,
            idempotency_key=body.idempotency_key)
    except billing_service.BillingDisabled as e:
        raise HTTPException(status_code=403, detail=str(e))
    except billing_service.BillingConfigError as e:
        raise HTTPException(status_code=503, detail=str(e))


@app.post("/billing/webhook/stripe")
async def billing_stripe_webhook(request: Request):
    """Signature-verified, deduped; returns the Neon entitlement
    action. Grants nothing here (reconcile-before-grant in Neon)."""
    body = await request.body()
    try:
        return billing_service.handle_stripe_webhook(
            body, request.headers.get("stripe-signature") or "")
    except billing_service.BillingConfigError as e:
        raise HTTPException(status_code=401, detail=str(e))
    except ValueError:
        raise HTTPException(status_code=400, detail="bad_json")


@app.post("/billing/paypal/order")
def billing_paypal_order(body: CheckoutIn,
                         auth=Depends(require_api_key)):
    try:
        return billing_service.create_paypal_order(
            tenant_id=auth["tenant_id"], plan=body.plan)
    except billing_service.BillingDisabled as e:
        raise HTTPException(status_code=403, detail=str(e))
    except billing_service.BillingConfigError as e:
        raise HTTPException(status_code=503, detail=str(e))


# --- Google sign-in identity binding (docs/google-login.md) ---
# Metadata only: the app sends vendor + SHA-256 of the vendor's stable
# account id (Google `sub`). No token, no email, no raw id is accepted or
# stored. Binding never admits, suspends or re-checks anyone: approve and
# the subscription review do not read it (storage block comment).


class IdentityBindIn(BaseModel):
    vendor: str = Field(min_length=1)
    account_ref_hash: str = Field(min_length=1)


def _check_identity_ref(vendor: str, account_ref_hash: str) -> None:
    if vendor not in db.IDENTITY_VENDORS:
        raise HTTPException(
            status_code=400,
            detail="vendor must be one of: " + ", ".join(db.IDENTITY_VENDORS),
        )
    if re.fullmatch(ACCOUNT_REF_HASH_PATTERN, account_ref_hash) is None:
        raise HTTPException(status_code=400, detail="account_ref_hash must be 64 lowercase hex")


@app.post("/agents/{agent_id}/identity")
def bind_agent_identity(agent_id: str, body: IdentityBindIn,
                        auth=Depends(require_tenant_auth)):
    """Bind the signed-in owner to this member's effective subscription.
    200 with created=false when this identity already holds it (idempotent;
    the app re-binds on every sign-in). 409 when the member has no
    subscription in force (detail = the admission verdict, rule unchanged)
    or another identity holds it (identity_bound_to_other)."""
    tenant_id = auth["tenant_id"]
    _agent_in_tenant_or_404(agent_id, tenant_id)
    _check_identity_ref(body.vendor, body.account_ref_hash)
    outcome, row, released = db.bind_login_identity(
        tenant_id, agent_id, body.vendor, body.account_ref_hash
    )
    if outcome == "not_found":
        raise HTTPException(status_code=404, detail="not_found")
    if outcome in ("subscription_missing", "subscription_expired", "subscription_bound"):
        raise HTTPException(status_code=409, detail=outcome)
    if outcome == "identity_conflict":
        raise HTTPException(status_code=409, detail="identity_bound_to_other")
    if outcome == "ok":
        audit.record(tenant_id, "identity.bound", agent_id, {
            "agent_id": agent_id,
            "vendor": body.vendor,
            "account_ref_hash": body.account_ref_hash,
            "subscription_id": row["subscription_id"],
            "released_stale": released,
            "principal": audit.principal(auth),
        })
    return {"binding": row, "binding_status": "bound", "created": outcome == "ok"}


@app.get("/agents/{agent_id}/identity")
def get_agent_identity(agent_id: str, auth=Depends(require_api_key)):
    """Tenant key, or the member's own agent key (same rule as GET
    /agents/{id}/subscription). No binding is 200 with binding null."""
    if auth.get("agent_id") is not None and auth["agent_id"] != agent_id:
        raise HTTPException(status_code=403, detail="tenant admin credential required")
    tenant_id = auth["tenant_id"]
    _agent_in_tenant_or_404(agent_id, tenant_id)
    binding, status = db.get_login_identity_binding(tenant_id, agent_id)
    return {
        "agent_id": agent_id,
        "tenant_id": tenant_id,
        "binding": binding,
        "binding_status": status,
    }


@app.post("/agents/{agent_id}/identity/release")
def release_agent_identity(agent_id: str, auth=Depends(require_tenant_auth)):
    """Release the member's binding (stale ones included). The member's
    status and subscription are untouched."""
    tenant_id = auth["tenant_id"]
    _agent_in_tenant_or_404(agent_id, tenant_id)
    released = db.release_login_identity(tenant_id, agent_id)
    if released == 0:
        raise HTTPException(status_code=409, detail="identity_not_bound")
    audit.record(tenant_id, "identity.released", agent_id, {
        "agent_id": agent_id,
        "released": released,
        "principal": audit.principal(auth),
    })
    return {"agent_id": agent_id, "released": released}


@app.get("/identity/bindings")
def list_identity_bindings(vendor: str = Query(...), account_ref_hash: str = Query(...),
                           auth=Depends(require_tenant_auth)):
    """The members this login identity owns in this tenant (bindings in
    force only). Other tenants' bindings are never listed."""
    _check_identity_ref(vendor, account_ref_hash)
    tenant_id = auth["tenant_id"]
    return {
        "vendor": vendor,
        "account_ref_hash": account_ref_hash,
        "bindings": db.list_login_identity_bindings(tenant_id, vendor, account_ref_hash),
    }


def _console_envelope(*, tenant_id, task_id, event_type, payload):
    """Build a Channel-C envelope for a Hub-initiated event (sender =
    recipient = "console", legacy issue 3) using the same build_envelope
    the message bus uses -- no parallel envelope shape (legacy issue 6:
    reuses build_envelope's bare `"signature": None`, no extra signature_*
    keys added)."""
    from app.messaging import build_envelope

    return build_envelope(
        tenant_id=tenant_id,
        sender_agent_id="console",
        recipient_agent_id="console",
        task_id=task_id,
        event_type=event_type,
        payload=payload,
    )


class ConnectorIn(BaseModel):
    connector_id: str = Field(min_length=1)
    vendor: str = Field(min_length=1)
    api_type: str = Field(min_length=1)
    protocol_version: str = Field(min_length=1)
    sdk_version: str = Field(min_length=1)
    connector_version: str = Field(min_length=1)
    auth_method: str = Field(min_length=1)
    endpoint: str = Field(min_length=1)
    test_evidence: str = ""
    known_limits: str = ""


@app.post("/connectors")
def create_connector(body: ConnectorIn, auth=Depends(require_tenant_auth)):
    try:
        connector = connectors.register_connector(auth["tenant_id"], body.connector_id, body.vendor, body.api_type, body.protocol_version, body.sdk_version, body.connector_version, body.auth_method, body.endpoint, body.test_evidence, body.known_limits)
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))
    audit.record(auth["tenant_id"], "connector.register", body.connector_id, {"vendor": body.vendor, "principal": audit.principal(auth)})
    return connector


@app.get("/skills/status")
def skillpedia_status(check: bool = False, auth=Depends(require_api_key)):
    """Skillpedia 索引状态; check=1 时条件查新 (打开页面自动查)。"""
    try:
        if check:
            return skillpedia_service.refresh_index()
        _doc, status = skillpedia_service.load_index()
    except skillpedia_service.SkillpediaUnavailable as e:
        raise HTTPException(status_code=502, detail=str(e))
    return status


class AutoSkillIn(BaseModel):
    # 内嵌 Skillpedia 页勾选框: 勾选才自动推荐技能 (含危险技能,
    # 推荐块里带警告标注; 安装仍走 acknowledge_risk 闸门)。
    # 默认不勾选 = 不自动推荐。
    enabled: StrictBool = False


@app.get("/skills/auto-recommend")
def skillpedia_auto_recommend_get(auth=Depends(require_api_key)):
    """自动推荐勾选状态 (默认关)。"""
    return {"enabled": auto_skill.opt_in()}


@app.put("/skills/auto-recommend")
def skillpedia_auto_recommend_put(body: AutoSkillIn,
                                  auth=Depends(require_tenant_auth)):
    """保存勾选状态; 派单自动注入只认这个开关 (env 熔断除外)。

    B7: the checkbox is the user's consent to receive dangerous-skill
    recommendations, so only tenant/admin auth may flip it -- an agent
    key opening its own consent gate is self-authorization (same rule
    as skill install/uninstall). Every toggle is audited."""
    enabled = auto_skill.set_opt_in(body.enabled)
    audit.record(auth["tenant_id"], "skill.auto_recommend_toggle",
                 auth["tenant_id"],
                 {"enabled": enabled, "principal": audit.principal(auth)})
    return {"enabled": enabled}


@app.post("/skills/refresh")
def skillpedia_refresh(auth=Depends(require_api_key)):
    """手动查新: ETag 条件请求, 失败保留旧索引并在 error 里说明。"""
    try:
        return skillpedia_service.refresh_index()
    except skillpedia_service.SkillpediaUnavailable as e:
        raise HTTPException(status_code=502, detail=str(e))


@app.get("/skills/search")
def skillpedia_search(q: str = "", category: str | None = None,
                      limit: int = Query(20, ge=1, le=100),
                      auth=Depends(require_api_key)):
    """按关键词搜 Skillpedia 技能 (名称/描述/分类/标签)。"""
    try:
        return skillpedia_service.search(q, category=category, limit=limit)
    except skillpedia_service.SkillpediaUnavailable as e:
        raise HTTPException(status_code=502, detail=str(e))


class SkillInstallIn(BaseModel):
    # 二选一: 装到单个 agent (agent_id) 或全舰队 (all_agents=true)。
    agent_id: str | None = None
    all_agents: bool = False
    # 危险等级 (risk=high/critical/severe) 默认拦截; 主人看过风险警告
    # 后显式置 true 才放行。星标再多也不能替代这个确认 (声誉非安全)。
    acknowledge_risk: bool = False


@app.get("/skills/installed")
def skillpedia_installed(agent_id: str | None = None,
                         auth=Depends(require_api_key)):
    """已安装清单 (一处配置全舰队生效的读口)。

    agent key 只能看自己那份 (传别人的 agent_id 直接 403, 不泄露);
    租户 key 可看全舰队或按 agent_id 过滤。agent 本体据此
    skills-sync 把技能落到本地。路由须在 /skills/{slug} 之前,
    否则 installed 会被当 slug。
    """
    if auth.get("agent_id") is not None:
        if agent_id and agent_id != auth["agent_id"]:
            raise HTTPException(status_code=403,
                                detail="agent credential can only list its own installs")
        agent_id = auth["agent_id"]
    installs = skill_install_service.list_installs(auth["tenant_id"], agent_id)
    return {"installs": installs, "count": len(installs),
            "stars_notice": skillpedia_service.STARS_NOTICE}


@app.post("/skills/{slug}/install")
def skillpedia_install(slug: str, body: SkillInstallIn,
                       auth=Depends(require_tenant_auth)):
    """一键安装: 先取全文验完整性, 再记安装记录 (幂等)。

    只有租户 (主人) key 能装, agent 不能给自己或别人装。危险等级
    未 acknowledge_risk 时 409 拦截并回风险信息, 不落任何记录;
    目标 agent 必须在本租户内 (全舰队 = 本租户全部 agent)。
    """
    if bool(body.agent_id) == bool(body.all_agents):
        raise HTTPException(status_code=422,
                            detail="give exactly one of agent_id / all_agents")
    tenant_id = auth["tenant_id"]
    if body.all_agents:
        agent_ids = [a["agent_id"] for a in db.list_agents(tenant_id=tenant_id)]
        if not agent_ids:
            raise HTTPException(status_code=409, detail="no agents in tenant")
    else:
        _agent_in_tenant_or_404(body.agent_id, tenant_id)
        agent_ids = [body.agent_id]
    try:
        detail = skillpedia_service.get_skill(slug)
    except skillpedia_service.SkillNotFound as e:
        raise HTTPException(status_code=404, detail=str(e))
    except skillpedia_service.SkillpediaUnavailable as e:
        raise HTTPException(status_code=502, detail=str(e))
    skill = detail["skill"]
    if skill.get("dangerous") and not body.acknowledge_risk:
        # 拦截也要留审计: 谁试图装什么危险技能被拦, 事后可查。
        audit.record(tenant_id, "skill.install_blocked", slug,
                     {"agents": agent_ids, "risk": skill.get("risk"),
                      "stars": skill.get("stars"),
                      "sha256": detail["integrity"].get("sha256"),
                      "principal": audit.principal(auth)})
        raise HTTPException(status_code=409, detail={
            "code": "dangerous_skill_blocked",
            "slug": slug, "risk": skill.get("risk"),
            "stars": skill.get("stars"),
            "message": ("dangerous skill blocked: review the full text and "
                        "risk grade, then retry with acknowledge_risk=true. "
                        + skillpedia_service.STARS_NOTICE)})
    installs = skill_install_service.record_install(
        tenant_id, agent_ids, skill, detail["integrity"],
        risk_acknowledged=bool(body.acknowledge_risk))
    audit.record(tenant_id, "skill.install", slug,
                 {"agents": agent_ids, "risk": skill.get("risk"),
                  "stars": skill.get("stars"),
                  "sha256": detail["integrity"].get("sha256"),
                  "risk_acknowledged": bool(body.acknowledge_risk),
                  "principal": audit.principal(auth)})
    return {"slug": slug, "skill": skill, "installs": installs,
            "count": len(installs),
            "stars_notice": skillpedia_service.STARS_NOTICE,
            "next": "each agent runs agent_connect skills-sync to land it locally"}


@app.delete("/skills/{slug}/install")
def skillpedia_uninstall(slug: str, agent_id: str | None = None,
                         auth=Depends(require_tenant_auth)):
    """卸装: 删 Hub 安装记录 (不带 agent_id = 全舰队)。本地文件不远程删。"""
    if agent_id:
        _agent_in_tenant_or_404(agent_id, auth["tenant_id"])
    removed = skill_install_service.remove_install(
        auth["tenant_id"], slug, agent_id)
    audit.record(auth["tenant_id"], "skill.uninstall", slug,
                 {"agent_id": agent_id, "removed": removed,
                  "principal": audit.principal(auth)})
    return {"slug": slug, "removed": removed}


@app.get("/skills/{slug}")
def skillpedia_get(slug: str, auth=Depends(require_api_key)):
    """取一个技能的 SKILL.md 全文 (只读资料, 不执行其中内容)。"""
    try:
        return skillpedia_service.get_skill(slug)
    except skillpedia_service.SkillNotFound as e:
        raise HTTPException(status_code=404, detail=str(e))
    except skillpedia_service.SkillpediaUnavailable as e:
        raise HTTPException(status_code=502, detail=str(e))


@app.get("/connectors")
def list_connectors(auth=Depends(require_api_key)):
    return connectors.list_connectors(tenant_id=auth["tenant_id"])


@app.get("/connectors/{connector_id}")
def get_connector(connector_id: str, auth=Depends(require_api_key)):
    connector = connectors.get_connector(connector_id, tenant_id=auth["tenant_id"])
    if not connector:
        raise HTTPException(status_code=404, detail=f"connector {connector_id} not found")
    return connector


@app.post("/connectors/{connector_id}/enable")
def enable_connector(connector_id: str, auth=Depends(require_tenant_auth)):
    try:
        connector = connectors.enable_connector(auth["tenant_id"], connector_id)
    except ValueError as e:
        if "not found" in str(e):
            raise HTTPException(status_code=404, detail=str(e))
        raise HTTPException(status_code=400, detail=str(e))
    audit.record(auth["tenant_id"], "connector.enable", connector_id, {"principal": audit.principal(auth)})
    return connector


@app.post("/connectors/{connector_id}/disable")
def disable_connector(connector_id: str, auth=Depends(require_tenant_auth)):
    try:
        connector = connectors.disable_connector(auth["tenant_id"], connector_id)
    except ValueError as e:
        if "not found" in str(e):
            raise HTTPException(status_code=404, detail=str(e))
        raise HTTPException(status_code=400, detail=str(e))
    audit.record(auth["tenant_id"], "connector.disable", connector_id, {"principal": audit.principal(auth)})
    return connector


class HeartbeatIn(BaseModel):
    # Watch-loop recovery report: reconnected=True exactly once, on the
    # first heartbeat after a disconnect, with why it dropped.
    reconnected: bool = False
    disconnect_reason: str | None = None
    reconnect_event_id: str | None = None
    # Member self-report for the status card; all optional, old
    # clients omit them and keep working unchanged.
    runtime_location: str | None = None
    model_name: str | None = None
    model_provider: str | None = None


@app.post("/agents/{agent_id}/heartbeat")
def heartbeat_agent(agent_id: str, payload: HeartbeatIn | None = None,
                    auth=Depends(require_agent_auth)):
    if auth["agent_id"] != agent_id:
        raise HTTPException(status_code=403, detail="cannot heartbeat for another agent")
    try:
        # Unreachable via require_agent_auth (it already proves the agent
        # registered and Active in this tenant); kept as defense in depth.
        result = registry.heartbeat(auth["tenant_id"], agent_id,
            reconnected=bool(payload and payload.reconnected),
            disconnect_reason=payload.disconnect_reason if payload else None,
            reconnect_event_id=payload.reconnect_event_id if payload else None,
            runtime_location=payload.runtime_location if payload else None,
            model_name=payload.model_name if payload else None,
            model_provider=payload.model_provider if payload else None)
    except ValueError:
        raise HTTPException(status_code=404, detail="agent not found")
    audit.record(auth["tenant_id"], "agent.heartbeat", agent_id, {"principal": audit.principal(auth)})
    # Realtime step 2: normal wakes batch to the next heartbeat -- hand
    # over the merged pending deliveries + batched wake summary here
    # (still pending until ACK; heartbeat delivers, it does not ACK).
    pending = db.watch_deliveries(auth["tenant_id"], agent_id, since=0,
                                  limit=50)
    result = dict(result)
    result["pending_deliveries"] = pending
    result["pending_count"] = db.count_pending_deliveries(
        auth["tenant_id"], agent_id)
    result["pending_truncated"] = result["pending_count"] > len(pending)
    result["batched_wakes"] = wake_notify.take_batched(
        auth["tenant_id"], agent_id)
    return result


class WakeChannelIn(BaseModel):
    # Partial update: only fields actually sent change; null/"" clears.
    # webhook_secret is write-only (never returned); clearing the URL
    # clears the secret too unless a new secret rides along.
    email: str | None = None
    webhook_url: str | None = None
    webhook_secret: str | None = None


def _wake_channel_auth(agent_id: str, auth) -> str:
    """Tenant key: any member of its tenant (the app). Agent key: only
    itself -- an agent can never read or move another agent's wake
    channel. Unknown / cross-tenant member -> 404."""
    if auth.get("agent_id") is not None and auth["agent_id"] != agent_id:
        raise HTTPException(
            status_code=403,
            detail="agent key may only manage its own wake channel")
    _agent_in_tenant_or_404(agent_id, auth["tenant_id"])
    return auth["tenant_id"]


class IsolatedWakeIn(BaseModel):
    # Exactly one existing task id; no list, so a merged payload is
    # impossible by construction (#z6ap7z).
    task_id: str


@app.post("/agents/{agent_id}/wake/isolated")
def post_agent_wake_isolated(agent_id: str, body: IsolatedWakeIn,
                             auth=Depends(require_api_key)):
    """Isolated single-test-ID real webhook wake (#z6ap7z).

    Direct primary-key task lookup only (no tenant/fleet panel scan);
    the task must be assigned to this agent. Self-dispatch normally
    sends no wake, so an agent may trigger its own isolated test wake.
    Bypasses throttle/coalesce/budget merging: payload task_ids is
    exactly [task_id]. Production Trigger config is not read or changed.
    """
    tenant_id = _wake_channel_auth(agent_id, auth)
    task = _get_task_for_tenant(body.task_id, tenant_id)
    if task["agent_id"] != agent_id:
        raise HTTPException(
            status_code=403,
            detail="isolated wake task is not assigned to this agent")
    result = wake_notify.notify_isolated(tenant_id, agent_id,
                                         body.task_id)
    if result == "ignored":
        raise HTTPException(status_code=400, detail="invalid task_id")
    audit.record(tenant_id, "agent.wake.isolated", agent_id, {
        "task_id": body.task_id, "result": result,
        "principal": audit.principal(auth),
    })
    return {"result": result, "agent_id": agent_id,
            "task_id": body.task_id, "task_ids": [body.task_id],
            "isolated": True}


@app.get("/agents/{agent_id}/wake/isolated/{task_id}")
def get_agent_wake_isolated(agent_id: str, task_id: str,
                            auth=Depends(require_api_key)):
    """Isolated receive side (#z6ap7z): only this agent's deliveries
    for exactly this task id -- never the merged watch/mine batch."""
    tenant_id = _wake_channel_auth(agent_id, auth)
    task = _get_task_for_tenant(task_id, tenant_id)
    if task["agent_id"] != agent_id:
        raise HTTPException(
            status_code=403,
            detail="isolated wake task is not assigned to this agent")
    deliveries = db.list_deliveries(
        tenant_id, recipient_agent_id=agent_id, task_id=task_id)
    return {"agent_id": agent_id, "task_id": task_id,
            "task_ids": [task_id], "isolated": True,
            "deliveries": deliveries}


@app.get("/agents/{agent_id}/wake")
def get_agent_wake(agent_id: str, auth=Depends(require_api_key)):
    tenant_id = _wake_channel_auth(agent_id, auth)
    return wake_notify.public_view(tenant_id, agent_id)


@app.put("/agents/{agent_id}/wake")
def put_agent_wake(agent_id: str, body: WakeChannelIn,
                   auth=Depends(require_api_key)):
    tenant_id = _wake_channel_auth(agent_id, auth)
    fields = {name: getattr(body, name) for name in body.model_fields_set}
    try:
        view = wake_notify.register(tenant_id, agent_id, fields)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    # Audit shape only: which channels exist now, never the secret (and
    # not the address/URL either -- the row itself is the record).
    audit.record(tenant_id, "agent.wake.register", agent_id, {
        "fields": sorted(fields),
        "has_email": bool(view["email"]),
        "has_webhook": bool(view["webhook_url"]),
        "has_webhook_secret": view["has_webhook_secret"],
        "principal": audit.principal(auth),
    })
    return view


@app.post("/agents/{agent_id}/card")
def submit_agent_card(agent_id: str, body: dict, auth=Depends(require_api_key)):
    """T13: submit an agent card (detached JWS RFC 7797 over canonical JSON).

    The card body carries the card fields plus an optional "signature"
    (the detached JWS compact string). The card WITHOUT the signature
    field is the canonical-JSON input. Unsigned -> UNVERIFIED (never
    auto-trusted); bad signature / unknown / revoked / expired kid /
    identity mismatch -> INVALID; all checks pass -> VERIFIED."""
    tenant_id = auth["tenant_id"]
    # 1. Agent must exist and belong to the auth tenant -> else 404.
    if db.get_agent(agent_id, tenant_id=tenant_id) is None:
        raise HTTPException(status_code=404, detail="agent not found")
    # 2. Path agent_id must equal body agent_id -> 400; body tenant_id
    # must equal the auth tenant -> 404 (cross-tenant never 403).
    if body.get("agent_id") != agent_id:
        raise HTTPException(status_code=400, detail="agent_id mismatch")
    if body.get("tenant_id") != tenant_id:
        raise HTTPException(status_code=404, detail="agent not found")
    # 3. Strip "signature" to get the card dict; compute canonical JSON.
    signature = body.get("signature")
    card = {k: v for k, v in body.items() if k != "signature"}
    # 4. Verify against the trust store.
    state, reason = agent_card.verify_card(
        card, signature, get_key=db.get_agent_card_key
    )
    # 5. Upsert the card with that state (verified_at = now when VERIFIED).
    db.insert_agent_card(agent_id, tenant_id, card, signature, state, reason=reason)
    # 6. Audit EVERY submission (every state determination is a transition).
    kid = None
    if signature:
        try:
            header, _p, _s = jws_lib.parse_compact(signature, allow_empty_payload=True)
            kid = header.get("kid")
        except ValueError:
            kid = None
    audit.record(
        tenant_id,
        "agent_card.verified",
        agent_id,
        {
            "tenant_id": tenant_id,
            "agent_id": agent_id,
            "verification_state": state,
            "reason": reason,
            "kid": kid,
            "principal": audit.principal(auth),
        },
    )
    # 7. Return the stored card.
    return {
        "agent_id": agent_id,
        "tenant_id": tenant_id,
        "card": card,
        "verification_state": state,
        "reason": reason,
    }


@app.get("/agents/{agent_id}/card/verification")
def get_agent_card_verification(agent_id: str, auth=Depends(require_api_key)):
    """T13: read the card's verification state."""
    tenant_id = auth["tenant_id"]
    if db.get_agent(agent_id, tenant_id=tenant_id) is None:
        raise HTTPException(status_code=404, detail="agent not found")
    stored = db.get_agent_card(agent_id)
    if stored is None:
        raise HTTPException(status_code=404, detail="no card submitted")
    return {
        "agent_id": agent_id,
        "tenant_id": tenant_id,
        "verification_state": stored.get("verification_state"),
        "reason": stored.get("reason"),
        "card": stored.get("card") or stored.get("card_json") or {},
    }


@app.get("/agents/{agent_id}")
def get_agent_endpoint(agent_id: str, auth=Depends(require_api_key)):
    agent = registry.get_agent(agent_id, tenant_id=auth["tenant_id"])
    if not agent:
        raise HTTPException(status_code=404, detail="agent not found")
    return agent


def _resolve_wake_level(level, sender_agent_id):
    """Explicit level wins. Omitted (None): the owner/console dispatch
    identity wakes urgent (a person is waiting), an agent sender stays
    normal (batched) -- gap 3: console tasks/messages used to default
    to normal and never woke near_realtime members at once."""
    if level:
        return level
    return "urgent" if sender_agent_id in (None, "console") else "normal"


def _rest_confirm(auth, tenant_id, tool, operation, target, reason,
                  approval_id):
    """CONFIRM gate for agent-credential REST variants (F3 parity with
    MCP): consume a granted approval bound to the exact payload and
    exact requester, or 403 with the pending approval id. Tenant and
    operator credentials are the human authority and are not gated
    here; callers only invoke this for agent credentials."""
    # #dr55ju: track this CONFIRM request (4h reminders, 24h timeout)
    # before the real gate. Tracking failure is fail-closed: a write
    # we cannot track for timeout/reminder does not proceed.
    try:
        _req = _CARDS_CONFIRM.confirm_gate(
            tenant_id=tenant_id, operation=operation, target=target,
            # approval_id excluded: pending and granted calls for the
            # same payload must resolve to the same tracked req.
            args={"tool": tool, "operation": operation, "target": target, "reason": reason, "requester": auth["agent_id"]},
            requester=auth["agent_id"], assignee=tenant_id,
            approval_id=approval_id)
        if approval_id:
            # R-01 fail-closed decide before the grant is consumed:
            # hook verifies the real approval row is granted to this
            # tenant/requester; rejection leaves the grant untouched.
            _decided = _CARDS_CONFIRM.decide_confirm(
                _req["req_id"], tenant_id)
            if _decided.get("state") != "confirmed":
                raise HTTPException(
                    status_code=403,
                    detail={"error": "r01_rejected",
                            "cards_req_id": _req["req_id"]})
    except HTTPException:
        raise
    except Exception:
        logger.exception("cards confirm_gate failed")
        raise HTTPException(status_code=403,
                            detail={"error": "cards_confirm_unavailable"})
    try:
        return policy_gate.enforce_confirm(
            tenant_id=tenant_id, requested_by=auth["agent_id"], tool=tool,
            operation=operation, target=target, reason=reason,
            approval_id=approval_id)
    except policy_gate.PolicyRefusal as exc:
        raise HTTPException(status_code=403, detail=exc.payload)


def _rest_burn(auth, tenant_id, tool, approval_id):
    # Post-consume handler failure: the grant stays spent (partial
    # effects may have landed; refunding would duplicate them on
    # retry). Arguments are validated before consumption.
    if approval_id:
        policy_gate.burn_confirm(
            tenant_id=tenant_id, tool=tool, approval_id=approval_id)


class TaskIn(BaseModel):
    agent_id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    # T10: task class fixed at creation (REQUIRED / NON_ESSENTIAL). Default
    # REQUIRED so task bodies written before T10 keep working unchanged.
    task_class: str = "REQUIRED"
    work_kind: str | None = None
    project_id: str | None = None
    # #k0v13z (whitepaper v1.1 §7.3, design §2.2): atomic dispatch. When
    # body is set, the task body message (event_type task.body) is written
    # in the same transaction as the task, so there is never a task
    # without its body. Empty/omitted = previous behaviour exactly.
    body: str | None = None
    # #k0v13z (design §2.4): the dispatcher's stable retry key. A retry
    # with the same key in the same tenant (7 days) returns the original
    # task with stored=false instead of creating a duplicate. Use a NEW key
    # for a new dispatch (including re-dispatching a failed task).
    client_idempotency_key: str | None = Field(
        default=None, pattern=r"^[A-Za-z0-9._:-]{1,128}$"
    )
    # Realtime step 2 wake level: urgent wakes now, normal batches to
    # the assignee's next heartbeat / long-poll watch, notice is
    # ledger-only and never pushed. None (omitted) resolves by sender
    # in _resolve_wake_level: console/owner urgent, agent normal.
    level: str | None = Field(default=None,
                              pattern=r"^(urgent|normal|notice)$")
    # #qsbm6z: what the dispatcher will accept as done, stored on the
    # task and visible to the assignee; parent_task_id links a chain
    # dispatch (depth-capped) to the task it was dispatched from.
    acceptance_criteria: str = Field(default="", max_length=4000)
    parent_task_id: str | None = Field(default=None, max_length=128)
    # Granted CONFIRM approval id; required for agent-credential
    # urgent dispatch (policy tiers, docs/mcp-approval-tiers.md).
    approval_id: str | None = None


class BatchTaskIn(BaseModel):
    group_id: str | None = None
    tasks: list[TaskIn] = Field(min_length=1)
    approval_id: str | None = None


class RelayTaskIn(BaseModel):
    agent_id: str = Field(min_length=1)
    title: str | None = None
    task_class: str | None = None
    # None (omitted) resolves by sender in _resolve_wake_level:
    # owner/console urgent, agent normal (gap 3, same as TaskIn).
    level: str | None = Field(default=None,
                              pattern=r"^(urgent|normal|notice)$")
    approval_id: str | None = None


def _validate_task_project(
    tenant_id: str,
    project_id: str | None,
    assignee_agent_id: str,
    auth: dict,
) -> str | None:
    clean_project_id = (project_id or "").strip() or None
    if clean_project_id is None:
        return None
    proj = db.get_project(tenant_id, clean_project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="project not found")
    if proj.get("archived"):
        raise HTTPException(status_code=409, detail="project is archived and read-only")
    if (
        auth.get("auth_kind") == "agent"
        and auth.get("agent_id") not in proj["member_agent_ids"]
    ):
        raise HTTPException(status_code=403, detail="not a member of this project")
    if assignee_agent_id not in proj["member_agent_ids"]:
        raise HTTPException(
            status_code=403,
            detail="assignee agent is not a member of this project",
        )
    return clean_project_id


_OUTBOX_UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")


@app.post("/tasks")
def create_task(body: TaskIn, request: Request,
                auth=Depends(require_task_auth)):
    # #3 thin-client B1: desktop offline-outbox replay is marked with
    # X-Octopus-Offline-Replay: 1. Only that entrance requires a canonical
    # UUIDv4 client_idempotency_key; internal derived keys are unaffected.
    # Tenant always comes from server auth, never the request body.
    offline_replay = request.headers.get("x-octopus-offline-replay") == "1"
    if offline_replay and not _OUTBOX_UUID_RE.match(
            body.client_idempotency_key or ""):
        raise HTTPException(status_code=400,
                            detail="outbox_key_must_be_uuid_v4")
    # #k0v13z dispatch contract (whitepaper v1.1 §7.3): POST /tasks IS the
    # async dispatch. A 200 means the dispatch was accepted and the task is
    # `submitted`; it returns right after validation + the create
    # transaction and never waits for (or triggers) the assignee's work.
    # Callers must NOT wait for a terminal state: progress messages,
    # completion and failure come back only as Channel C pushes
    # (task.message / task.status.changed, matched by task_id). The only
    # legal read afterwards is a single catch-up at a recovery point
    # (GET /events?since= or one GET /tasks/{id}), never a polling loop.
    # An agent credential may create tasks in its own tenant; that agent is
    # recorded as the creator (it may later cancel the task, nothing more).
    # #qsbm6z (supersedes Q2/P1-1b): same-tenant agents dispatch to each
    # other by default; the AI_FLEET_TASK_DELEGATION whitelist no longer
    # gates this. The gate is check_agent_dispatch below (owner
    # can_dispatch switch + rate limit + chain depth cap, with the
    # parent inferred server-side when parent_task_id is omitted).
    # Tenant and operator credentials are not subject to that gate. A
    # 403 here is recorded as request.denied by the exception handler
    # (no manual audit).
    # Operator (cross-tenant): the task lives in the assignee agent's tenant,
    # resolved with a global registry lookup; no agents live in "sys:operator".
    if auth.get("auth_kind") == "operator":
        agent = registry.get_agent(body.agent_id)
        if not agent:
            raise HTTPException(status_code=400, detail=f"agent {body.agent_id} not found")
        tenant_id = agent["tenant_id"]
    else:
        tenant_id = auth["tenant_id"]
    wake_level = _resolve_wake_level(body.level, auth.get("agent_id"))
    clean_project_id = _validate_task_project(tenant_id, body.project_id, body.agent_id, auth)
    dispatch_depth = 0
    effective_parent_id = body.parent_task_id
    if auth.get("auth_kind") == "agent":
        # #qsbm6z: same-tenant agents dispatch to each other by default
        # (issued key or env key alike); the owner's can_dispatch switch,
        # the rate limit and the chain depth cap are the gate. The gate
        # runs before the idempotency-key lookup below, so a replayed
        # key never bypasses a since-disabled can_dispatch.
        try:
            dispatch_depth, effective_parent_id = \
                orchestration.check_agent_dispatch(
                    tenant_id, auth.get("agent_id"), body.agent_id,
                    parent_task_id=body.parent_task_id)
        except orchestration.DispatchDenied as exc:
            raise HTTPException(status_code=exc.status, detail=exc.detail)
    # T10: over-budget refusal happens BEFORE any side effect (no task, no
    # message, no metering). The task id is generated here so the pause event
    # and the task (when created) share it; the 403 response header echoes
    # the trace id so callers can correlate the pause event.
    if body.task_class not in budget_service.TASK_CLASSES:
        raise HTTPException(status_code=400, detail="invalid task_class")
    task_id = str(uuid.uuid4())
    trace_id = budget_service.new_trace_id()
    try:
        budget_service.check_allowed_or_raise(
            tenant_id, body.task_class, work_kind=body.work_kind,
            task_id=task_id, trace_id=trace_id,
        )
    except budget_service.BudgetExceeded:
        raise HTTPException(
            status_code=403, detail="budget_exceeded",
            headers={"X-Trace-Id": trace_id},
        )
    # #k0v13z (design §2.4): a retried dispatch (same tenant + same key)
    # returns the original task with stored=false -- after every gate
    # above has passed, so the gates are never bypassed. Lookup is scoped
    # to this tenant: another tenant's identical key is simply a new key.
    if body.client_idempotency_key:
        existing = orchestration.find_dispatched_task(
            tenant_id, body.client_idempotency_key
        )
        if existing is not None:
            # #3 B1: same key, different content on outbox replay is a
            # visible conflict (failure zone), never a silent drop/merge.
            if offline_replay and (
                    existing.get("agent_id") != body.agent_id
                    or existing.get("title") != body.title):
                raise HTTPException(
                    status_code=409, detail="outbox_key_content_conflict")
            task = dict(existing)
            task["stored"] = False
            _audit_task_create(tenant_id, task, body.agent_id, auth)
            return task
    # Server-side can_accept gate (quota window / suspended / pending):
    # the UI validator is only a hint, API/CLI dispatch is blocked here.
    # Idempotent retries returned above never reach this gate.
    try:
        cost_service.assert_can_accept(tenant_id, body.agent_id)
    except cost_service.CostError_ as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message)
    consumed_approval = None
    # Auto-skill injection (#311) runs after the CONFIRM gate above so a
    # refused approval never triggers a Skillpedia search; the approval
    # payload binds the caller's original body/title, the injected block
    # is platform-generated from that bound text.
    augmented_body = auto_skill.augment_body(
        body.body or None, body.body or body.title)
    try:
        task = orchestration.create_task(
            tenant_id, body.agent_id, body.title,
            created_by_agent_id=auth.get("agent_id"),
            task_class=body.task_class,
            task_id=task_id,
            body=augmented_body,
            client_idempotency_key=body.client_idempotency_key,
            level=wake_level,
            acceptance_criteria=body.acceptance_criteria,
            parent_task_id=effective_parent_id,
            dispatch_depth=dispatch_depth,
            project_id=clean_project_id,
        )
    except ValueError as e:
        _rest_burn(auth, tenant_id, "send_task", consumed_approval)
        raise HTTPException(status_code=400, detail=str(e))
    if auth.get("auth_kind") == "agent" and task.get("stored", True):
        orchestration.record_agent_dispatch(
            tenant_id, auth.get("agent_id"), body.agent_id,
            "task", task["task_id"])
    _audit_task_create(tenant_id, task, body.agent_id, auth)
    if body.agent_id != auth.get("agent_id"):
        wake_notify.notify(tenant_id, body.agent_id, "task_assigned",
                           task_id=task["task_id"],
                           sender_agent_id=auth.get("agent_id"),
                           level=wake_level)
        adapter_service.maybe_auto_invoke(
            tenant_id, body.agent_id,
            reason="task_assigned",
            prompt=augmented_body or body.title,
            task_id=task["task_id"],
            sender_agent_id=auth.get("agent_id"),
            level=wake_level,
        )
    return task


# --- A2A internal (2026-12-22): discovery / dispatch / result between
# agents already connected to this Hub. Internal only: no public
# .well-known card, no dispatch to external agents. Every surface is
# tenant-scoped from auth; cross-tenant and non-participant reads are
# the same 404 as an unknown id, so existence never leaks.

@app.get("/a2a/agents")
def a2a_discover_agents(capability: str | None = Query(default=None),
                        available: bool = Query(default=False),
                        auth=Depends(require_api_key)):
    """Internal discovery: tenant agents, optionally filtered by one
    exact capability tag, merged with Agent Card verification state
    and registry presence. ``dispatchable`` is the lifecycle gate the
    dispatch path enforces (Active only); presence (online/offline/
    lease_expired) is reported for choice, never as a dispatch gate --
    an offline Active agent still queues and can be woken.
    ``available=true`` keeps only dispatchable agents."""
    wanted = None
    if capability is not None:
        try:
            wanted = registry.validate_capabilities([capability])[0]
        except (ValueError, IndexError):
            raise HTTPException(status_code=400,
                                detail="invalid_capability")
    out = []
    for agent in registry.list_agents(tenant_id=auth["tenant_id"]):
        caps = agent.get("capabilities") or []
        if wanted is not None and wanted not in caps:
            continue
        dispatchable = agent.get("status") == "Active"
        if available and not dispatchable:
            continue
        stored = db.get_agent_card(agent["agent_id"])
        card = None
        if stored is not None and stored.get("tenant_id") == auth["tenant_id"]:
            card = {
                "verification_state": stored.get("verification_state"),
                "reason": stored.get("reason"),
            }
        out.append({
            "agent_id": agent["agent_id"],
            "name": agent.get("name"),
            "vendor": agent.get("vendor"),
            "product": agent.get("product"),
            "status": agent.get("status"),
            "capabilities": caps,
            "can_dispatch": bool(agent.get("can_dispatch", True)),
            "dispatchable": dispatchable,
            "presence": agent.get("presence") or "offline",
            "presence_state": agent.get("presence_state")
            or agent.get("presence") or "offline",
            "last_seen_at": agent.get("last_seen_at"),
            "card": card,
        })
    return {"agents": out}


@app.post("/a2a/dispatch")
def a2a_dispatch(body: TaskIn, request: Request,
                 auth=Depends(require_task_auth)):
    """Internal dispatch: thin wrapper over POST /tasks create_task,
    so can_dispatch / rate limit / chain depth / budget / idempotency
    gates are exactly the same and never bypassed."""
    task = create_task(body, request, auth)
    return {
        "task_id": task["task_id"],
        "agent_id": task.get("agent_id"),
        "created_by_agent_id": task.get("created_by_agent_id"),
        "status": task.get("status"),
        "correlation_id": task.get("trace_id"),
        "trace_id": task.get("trace_id"),
        "stored": task.get("stored", True),
        "task": task,
    }


@app.get("/a2a/tasks/{task_id}/result")
def a2a_task_result(task_id: str,
                    correlation_id: str | None = Query(default=None),
                    auth=Depends(require_api_key)):
    """Internal result: latest task.result message on the task,
    optionally pinned to one correlation_id. Tenant key reads its
    tenant; an agent credential only a task it participates in."""
    task = _get_task_for_tenant(task_id, auth["tenant_id"])
    messages = bus.list_for_task(task_id)
    agent_id = auth.get("agent_id")
    if agent_id is not None and not _is_task_participant(
            task, agent_id, messages):
        raise HTTPException(status_code=404, detail="task not found")
    results = [m for m in messages
               if m.get("event_type") == "task.result"
               and (correlation_id is None
                    or m.get("correlation_id") == correlation_id)]
    if not results:
        raise HTTPException(status_code=404, detail="result not found")
    latest = max(results, key=lambda m: m.get("created_at") or "")
    return {
        "task_id": task_id,
        "status": task.get("status"),
        "correlation_id": latest.get("correlation_id"),
        "result": latest,
    }


def _audit_task_create(tenant_id, task, agent_id, auth):
    """One audit entry per dispatch call. A retry that folded into an
    existing task (stored=false) is audited as task.create.duplicate,
    mirroring message.duplicate."""
    stored = task.get("stored", True)
    detail = {
        "task_id": task["task_id"],
        "agent_id": agent_id,
        "created_by_agent_id": auth.get("agent_id"),
        "trace_id": task["trace_id"],
        # #qsbm6z: full dispatch audit -- who dispatched to whom, the
        # chain depth and a title summary (never the body).
        "dispatch_depth": task.get("dispatch_depth", 0),
        "parent_task_id": task.get("parent_task_id"),
        "project_id": task.get("project_id"),
        "acceptance_criteria": (task.get("acceptance_criteria") or "")[:500],
        "title_summary": (task.get("title") or "")[:200],
        "principal": audit.principal(auth),
    }
    if "stored" in task:
        detail["stored"] = stored
    audit.record(
        tenant_id,
        "task.create" if stored else "task.create.duplicate",
        task["task_id"],
        detail,
    )
    if stored:
        # The dispatch body (task.body) is a real message on the task;
        # without a message.send entry the T09 correlation check counts
        # it unattributed (found by the two-agent real-Hub demo). A
        # folded retry (stored=false) must not re-audit it.
        for msg in bus.list_for_task(task["task_id"]):
            if msg.get("event_type") != "task.body":
                continue
            audit.record(
                tenant_id,
                "message.send",
                task["task_id"],
                {
                    "task_id": task["task_id"],
                    "message_id": msg["message_id"],
                    "event_type": "task.body",
                    "sender_agent_id": msg.get("sender_agent_id"),
                    "recipient_agent_id": msg.get("recipient_agent_id"),
                    "trace_id": msg.get("trace_id"),
                    "correlation_id": msg.get("correlation_id"),
                    "stored": True,
                    "principal": audit.principal(auth),
                    "send_as_sender_agent_id": msg.get("sender_agent_id"),
                },
            )


@app.post("/tasks/batch")
def create_batch(body: BatchTaskIn, auth=Depends(require_task_auth)):
    group_id = body.group_id if body.group_id is not None else str(uuid.uuid4())
    # Phase 1: validate ALL subtasks first; create nothing on any failure.
    # Order per subtask mirrors single POST /tasks: resolve tenant,
    # dispatch gate (before existence), task_class, budget, then
    # existence + Active (same check as orchestration.create_task).
    resolved = []
    for subtask in body.tasks:
        if auth.get("auth_kind") == "operator":
            agent = registry.get_agent(subtask.agent_id)
            if not agent:
                raise HTTPException(status_code=400, detail=f"agent {subtask.agent_id} not found")
            tenant_id = agent["tenant_id"]
        else:
            tenant_id = auth["tenant_id"]
        clean_project_id = _validate_task_project(
            tenant_id, subtask.project_id, subtask.agent_id, auth
        )
        dispatch_depth = 0
        effective_parent_id = subtask.parent_task_id
        if auth.get("auth_kind") == "agent":
            try:
                dispatch_depth, effective_parent_id = \
                    orchestration.check_agent_dispatch(
                        tenant_id, auth.get("agent_id"), subtask.agent_id,
                        parent_task_id=subtask.parent_task_id,
                        extra_pending=len(resolved))
            except orchestration.DispatchDenied as exc:
                raise HTTPException(status_code=exc.status,
                                    detail=exc.detail)
        if subtask.task_class not in budget_service.TASK_CLASSES:
            raise HTTPException(status_code=400, detail="invalid task_class")
        task_id = str(uuid.uuid4())
        trace_id = budget_service.new_trace_id()
        try:
            budget_service.check_allowed_or_raise(
                tenant_id, subtask.task_class, work_kind=subtask.work_kind,
                task_id=task_id, trace_id=trace_id,
            )
        except budget_service.BudgetExceeded:
            raise HTTPException(
                status_code=403, detail="budget_exceeded",
                headers={"X-Trace-Id": trace_id},
            )
        existing = orchestration.db.get_agent(subtask.agent_id, tenant_id=tenant_id)
        if not existing:
            raise HTTPException(status_code=400, detail=f"agent {subtask.agent_id} not found")
        if existing["status"] != "Active":
            raise HTTPException(
                status_code=400,
                detail=f"agent {subtask.agent_id} is {existing['status']}, not Active",
            )
        # Phase 1 also pre-checks per-subtask cost acceptance (phase 2
        # re-checks at creation), so a cost refusal lands before any
        # subtask is created and before a CONFIRM grant is consumed,
        # instead of mid-batch after earlier subtasks exist. A subtask
        # whose idempotency key already maps to a task creates nothing
        # in phase 2, so it needs no cost check.
        already = (
            orchestration.find_dispatched_task(
                tenant_id, subtask.client_idempotency_key)
            if subtask.client_idempotency_key else None)
        if already is None:
            try:
                cost_service.assert_can_accept(tenant_id, subtask.agent_id)
            except cost_service.CostError_ as exc:
                raise HTTPException(status_code=exc.status,
                                    detail=exc.message)
        resolved.append((tenant_id, subtask, task_id, dispatch_depth,
                         effective_parent_id, clean_project_id))
    consumed_approval = None
    # Phase 2: only now create all, in request order, one audit per subtask.
    # #k0v13z: each subtask may carry body / client_idempotency_key and is
    # dispatched atomically on its own (task + body in one transaction);
    # a subtask whose key already maps to a task in this tenant returns
    # that task with stored=false.
    created = []
    for tenant_id, subtask, task_id, dispatch_depth, effective_parent_id, clean_project_id in resolved:
        existing = None
        if subtask.client_idempotency_key:
            existing = orchestration.find_dispatched_task(
                tenant_id, subtask.client_idempotency_key
            )
        if existing is not None:
            task = dict(existing)
            task["stored"] = False
        else:
            try:
                cost_service.assert_can_accept(tenant_id, subtask.agent_id)
            except cost_service.CostError_ as exc:
                _rest_burn(auth, auth["tenant_id"], "send_task_batch",
                             consumed_approval)
                raise HTTPException(status_code=exc.status,
                                    detail=exc.message)
            try:
                task = orchestration.create_task(
                    tenant_id, subtask.agent_id, subtask.title,
                    created_by_agent_id=auth.get("agent_id"),
                    task_class=subtask.task_class,
                    task_id=task_id,
                    group_id=group_id,
                    body=auto_skill.augment_body(subtask.body or None, subtask.body or subtask.title),
                    client_idempotency_key=subtask.client_idempotency_key,
                    level=_resolve_wake_level(subtask.level, auth.get("agent_id")),
                    acceptance_criteria=subtask.acceptance_criteria,
                    parent_task_id=effective_parent_id,
                    dispatch_depth=dispatch_depth,
                    project_id=clean_project_id,
                )
            except ValueError as e:
                _rest_burn(auth, auth["tenant_id"], "send_task_batch",
                             consumed_approval)
                raise HTTPException(status_code=400, detail=str(e))
        if auth.get("auth_kind") == "agent" and task.get("stored", True):
            orchestration.record_agent_dispatch(
                tenant_id, auth.get("agent_id"), subtask.agent_id,
                "task_batch", task["task_id"])
        _audit_task_create(tenant_id, task, subtask.agent_id, auth)
        if task.get("stored", True) and subtask.agent_id != auth.get("agent_id"):
            wake_notify.notify(tenant_id, subtask.agent_id, "task_assigned",
                               task_id=task["task_id"],
                               sender_agent_id=auth.get("agent_id"),
                               level=_resolve_wake_level(subtask.level, auth.get("agent_id")))
        created.append(task)
    return {"group_id": group_id, "tasks": created}


def _is_task_participant(task: dict, agent_id: str, messages=None) -> bool:
    """#qela9z/#axb1ea: an agent takes part in a task as its assignee,
    its creator, or the sender/recipient of one of its messages."""
    # Group chat tasks: current members only. Removed members lose
    # read/reply even as assignee or past message party; current
    # members may read and reply on any copy (Cue 403, 2026-12-20).
    if db.is_group_chat_task(task["task_id"]):
        return (agent_id == task["agent_id"]
                or db.is_group_chat_task_member(task["task_id"], agent_id))
    if agent_id in (task["agent_id"], task.get("created_by_agent_id")):
        return True
    if messages is None:
        messages = bus.list_for_task(task["task_id"])
    return any(
        agent_id in (m.get("sender_agent_id"), m.get("recipient_agent_id"))
        for m in messages
    )



def _participant_agent_ids(task: dict) -> list:
    """All parties of a task: assignee, creator, message sender/recipient.
    Clients use this to tell a true 1:1 from a shared task (ledger)."""
    ids = {task.get("agent_id"), task.get("created_by_agent_id")}
    for m in bus.list_for_task(task["task_id"]):
        ids.add(m.get("sender_agent_id"))
        ids.add(m.get("recipient_agent_id"))
    return sorted(i for i in ids if i)


def _with_participants(task: dict) -> dict:
    out = dict(task)
    out["participant_agent_ids"] = _participant_agent_ids(task)
    return out


def _with_participants_batch(tasks: list) -> list:
    """One grouped DISTINCT query for the whole page, not per task."""
    if not tasks:
        return tasks
    ids = [t["task_id"] for t in tasks
           if isinstance(t, dict)
           and isinstance(t.get("task_id"), str) and t.get("task_id")]
    parties = {tid: set() for tid in ids}
    if ids:
        marks = ",".join("?" * len(ids))
        with db.connect() as conn:
            rows = conn.execute(
                f"SELECT DISTINCT task_id, sender_agent_id,"
                f" recipient_agent_id FROM messages"
                f" WHERE task_id IN ({marks})", ids).fetchall()
        for row in rows:
            parties[row[0]].add(row[1])
            parties[row[0]].add(row[2])
    out = []
    for t in tasks:
        if not isinstance(t, dict) or not isinstance(
                t.get("task_id"), str) or not t.get("task_id"):
            out.append(t)
            continue
        item = dict(t)
        item.pop("_cursor", None)
        ids_set = parties.get(t.get("task_id"), set()) | {
            t.get("agent_id"), t.get("created_by_agent_id")}
        item["participant_agent_ids"] = sorted(i for i in ids_set if i)
        out.append(item)
    return out


def _assert_direct_console_send(task: dict, recipient_id: str) -> None:
    """409 when a console send would land in a shared task."""
    parties = set(_participant_agent_ids(task))
    parties.add(recipient_id)
    if not parties <= {"console", task["agent_id"]}:
        raise HTTPException(
            status_code=409,
            detail="task has third-party participants; "
                   "not a direct conversation",
        )

@app.get("/tasks")
def list_tasks(
    request: Request,
    group_id: str | None = None,
    project_id: str | None = None,
    limit: int = Query(default=50, ge=1, le=500),
    before_task_id: str | None = None,
    updated_after: str | None = None,
    auth=Depends(require_api_key),
):
    # #qela9z: tenant key sees its whole tenant; an agent credential
    # only sees tasks it participates in.
    clean_pid = (project_id or "").strip() or None
    if clean_pid is not None and auth.get("agent_id") is not None:
        proj = db.get_project(auth["tenant_id"], clean_pid)
        if not proj:
            raise HTTPException(status_code=404, detail="project not found")
        if auth["agent_id"] not in proj["member_agent_ids"]:
            raise HTTPException(status_code=403, detail="not a member of this project")
    # #jty691 D2/M2: incremental (updated_at,id) cursor, orthogonal
    # to before_task_id paging; duplicates/conflicts/malformed -> 422.
    # Deletions and visibility removals have no tombstone by design:
    # clients must full-reconcile periodically (daily / on reconnect).
    updated_cursor = None
    if updated_after is not None:
        if len(request.query_params.getlist("updated_after")) > 1:
            raise HTTPException(status_code=422,
                                detail="duplicate updated_after")
        if before_task_id is not None:
            raise HTTPException(
                status_code=422,
                detail="updated_after and before_task_id are exclusive")
        try:
            updated_cursor = traffic_service.parse_updated_cursor(
                updated_after)
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e))
    try:
        tasks = orchestration.list_tasks(
            auth["tenant_id"], group_id=group_id,
            participant_agent_id=auth.get("agent_id"),
            project_id=clean_pid,
            limit=limit + 1 if updated_cursor else limit,
            before_task_id=before_task_id, with_cursor=True,
            updated_after=updated_cursor,
        )
        total = orchestration.count_tasks_filtered(
            auth["tenant_id"], group_id=group_id,
            participant_agent_id=auth.get("agent_id"), project_id=clean_pid)
        remaining = orchestration.count_tasks_filtered(
            auth["tenant_id"], group_id=group_id,
            participant_agent_id=auth.get("agent_id"), project_id=clean_pid,
            before_task_id=before_task_id)
    except ValueError:
        raise HTTPException(status_code=422, detail="invalid cursor")
    if updated_cursor:
        has_more = len(tasks) > limit
        tasks = tasks[:limit]
        total = remaining = len(tasks) + (1 if has_more else 0)
        next_cursor = (traffic_service.encode_updated_cursor(
            tasks[-1].get("updated_at", ""), tasks[-1].get("task_id", ""))
            if tasks else "")
    else:
        has_more = remaining > len(tasks)
        next_cursor = tasks[0].get("_cursor", "") if has_more and tasks else ""
    for t in tasks:
        t.pop("_cursor", None)
    # Pagination contract in headers: body shape unchanged (bare list),
    # truncation is visible instead of silent.
    return JSONResponse(
        content=jsonable_encoder(_with_participants_batch(tasks)),
        headers={
            "X-Total-Count": str(total),
            "X-Has-More": "true" if has_more else "false",
            "X-Next-Cursor": next_cursor,
        })


@app.get("/tasks/counts")
def task_counts(auth=Depends(require_api_key)):
    # Latency fix: nav badge needs one number, not 200 task rows.
    # Registered before /tasks/{task_id} so "counts" is not an id.
    # Same visibility as GET /tasks (tenant whole, agent participant).
    return orchestration.count_active_tasks(
        auth["tenant_id"], participant_agent_id=auth.get("agent_id"))


def _get_task_for_tenant(task_id: str, tenant_id: str) -> dict:
    """Object-level authorization (T08 fix): a task is visible only to the
    tenant that owns it. A cross-tenant id returns 404, never 403, so the
    response does not leak whether the task exists."""
    task = orchestration.get_task(task_id)
    if not task or task["tenant_id"] != tenant_id:
        raise HTTPException(status_code=404, detail="task not found")
    return task


@app.get("/tasks/{task_id}")
def get_task(task_id: str, auth=Depends(require_api_key)):
    task = _get_task_for_tenant(task_id, auth["tenant_id"])
    # #axb1ea: a non-participant agent gets the same 404 as an unknown
    # or cross-tenant id, so existence/title never leak.
    agent_id = auth.get("agent_id")
    if agent_id is not None and not _is_task_participant(task, agent_id):
        raise HTTPException(status_code=404, detail="task not found")
    return _with_participants(task)


# --- #wff3cu: task archive / delete (tenant credential only) ---

class TaskBatchIn(BaseModel):
    task_ids: list[str]


def _archive_one(task_id: str, tenant_id: str, archived: bool) -> bool:
    task = db.get_task(task_id)
    if not task or task["tenant_id"] != tenant_id:
        return False
    if bool(task.get("archived_at")) == archived:
        return True  # idempotent: no state change, no audit row
    db.set_task_archived(task_id, db.now_iso() if archived else None)
    audit.record(tenant_id, "task.archive" if archived else "task.unarchive",
                 task_id, {"title": task["title"], "status": task["status"]})
    return True


def _delete_one(task_id: str, tenant_id: str) -> bool:
    task = db.get_task(task_id)
    if not task or task["tenant_id"] != tenant_id:
        return False
    if not db.delete_task(task_id):
        return False
    audit.record(tenant_id, "task.delete", task_id,
                 {"title": task["title"], "status": task["status"],
                  "agent_id": task["agent_id"]})
    return True


@app.post("/tasks/{task_id}/archive")
def archive_task(task_id: str, auth=Depends(require_tenant_auth)):
    if not _archive_one(task_id, auth["tenant_id"], True):
        raise HTTPException(status_code=404, detail="task not found")
    return db.get_task(task_id)


@app.post("/tasks/{task_id}/unarchive")
def unarchive_task(task_id: str, auth=Depends(require_tenant_auth)):
    if not _archive_one(task_id, auth["tenant_id"], False):
        raise HTTPException(status_code=404, detail="task not found")
    return db.get_task(task_id)


@app.delete("/tasks/{task_id}")
def delete_task(task_id: str, auth=Depends(require_tenant_auth)):
    if not _delete_one(task_id, auth["tenant_id"]):
        raise HTTPException(status_code=404, detail="task not found")
    return {"deleted": task_id}


@app.post("/tasks/batch-archive")
def batch_archive_tasks(body: TaskBatchIn, archived: bool = True,
                        auth=Depends(require_tenant_auth)):
    done = [tid for tid in body.task_ids
            if _archive_one(tid, auth["tenant_id"], archived)]
    return {"archived" if archived else "unarchived": done,
            "skipped": [t for t in body.task_ids if t not in done]}


@app.post("/tasks/batch-delete")
def batch_delete_tasks(body: TaskBatchIn, auth=Depends(require_tenant_auth)):
    done = [tid for tid in body.task_ids
            if _delete_one(tid, auth["tenant_id"])]
    return {"deleted": done,
            "skipped": [t for t in body.task_ids if t not in done]}



# --- Realtime step 1: task ledger + delivery ACK ---

@app.get("/tasks/{task_id}/ledger")
def task_ledger(task_id: str, auth=Depends(require_api_key)):
    """The one chain for a hub task. Same visibility as GET /tasks/{id}:
    tenant sees its own, an agent only tasks it participates in."""
    task = _get_task_for_tenant(task_id, auth["tenant_id"])
    agent_id = auth.get("agent_id")
    if agent_id is not None and not _is_task_participant(task, agent_id):
        raise HTTPException(status_code=404, detail="task not found")
    return {"task_id": task_id,
            "ledger": db.list_task_ledger(auth["tenant_id"], task_id),
            "deliveries": db.list_deliveries(auth["tenant_id"],
                                             task_id=task_id)}


@app.get("/fleet/tasks/{task_id}/ledger")
def fleet_task_ledger(task_id: str, auth=Depends(require_api_key)):
    board = fleet_service.read_board(auth["tenant_id"])
    t = board.tasks.get(task_id)
    if t is None:
        raise HTTPException(status_code=404, detail="task not found")
    agent_id = auth.get("agent_id")
    if agent_id is not None:
        role = agent_id.strip().lower()
        parties = {t.dispatcher, t.reviewer, t.assignee, t.holder}
        parties.update(a.role for a in t.attempts)
        if role not in parties:
            raise HTTPException(status_code=404, detail="task not found")
    return {"task_id": task_id,
            "ledger": db.list_task_ledger(auth["tenant_id"], task_id),
            "deliveries": db.list_deliveries(auth["tenant_id"],
                                             task_id=task_id)}


def _strip_audit_chain_fields(rows):
    """Agent-bound audit rows without global chain fields: seq gaps
    count hidden entries exactly (B1-R5). Rows are already
    visibility-filtered, de-duplicated and seq-sorted by the caller;
    the builders' agent_view omits the derived latest_*/broken_at
    keys as the second line."""
    return [{k: v for k, v in row.items()
             if k not in ("seq", "prev_hash", "entry_hash")}
            for row in rows]



def _timeline_entry_key(e):
    """Merged-order key: (unparseable-last, at, ledger-before-heartbeat,
    source seq). Unique per entry; cursor carries it so a heartbeat
    page head is never a dead null cursor (B5')."""
    at = e.get("at")
    ts = timeline_service._parse_ts(at)
    is_hb = e.get("category") == "heartbeat"
    seq = (e.get("detail") or {}).get("heartbeat_seq") if is_hb else e.get("seq")
    return (1 if ts is None else 0, ts.timestamp() if ts else 0.0,
            1 if is_hb else 0, seq if isinstance(seq, int) else 0)


def _encode_timeline_cursor(e):
    import base64 as _b64
    import json as _json
    raw = _json.dumps([e.get("at"),
                       1 if e.get("category") == "heartbeat" else 0,
                       _timeline_entry_key(e)[3]],
                      separators=(",", ":")).encode()
    return "v1." + _b64.urlsafe_b64encode(raw).decode().rstrip("=")


def _decode_timeline_cursor(cursor):
    import base64 as _b64
    import json as _json
    try:
        raw = _b64.urlsafe_b64decode(cursor[3:] + "=" * (-len(cursor[3:]) % 4))
        at, kind, seq = _json.loads(raw)
        if kind not in (0, 1) or not isinstance(seq, int) \
                or not -(2**63) <= seq < 2**63 \
                or not (at is None or isinstance(at, str)):
            raise ValueError
    except Exception:
        raise HTTPException(status_code=422, detail="invalid cursor") from None
    ts = timeline_service._parse_ts(at)
    return (1 if ts is None else 0, ts.timestamp() if ts else 0.0, kind, seq)


def _timeline_payload(tenant_id, task_id, fleet_task_obj=None,
                      agent_id=None, limit=200, before_seq=None):
    """Merge ledger + deliveries + fleet lease/attempts + heartbeat
    (current row and append-only history) + audit + cost for one task
    (Buildathon #b9f7g0). A hub task linked to a fleet task picks up
    the fleet side automatically; ledger, audit, cost and heartbeat
    history rows are gathered under both ids and de-duplicated.
    Agent callers (``agent_id`` given) get audit rows through the
    material-visibility filter and no chain fields: gathering by
    target alone exposed hidden material rows to a colliding fleet
    task id and global seq bracket-counted hidden events (B1-R5)."""
    board = fleet_service.read_board(tenant_id)
    # Only this task's link row, not the tenant's whole link table.
    fleet_task = None
    fleet_id = None
    if fleet_task_obj is not None:
        fleet_id = fleet_task_obj.id
        hub_id = db.get_fleet_task_link_for_fleet(tenant_id, fleet_id)
        links = {fleet_id: hub_id} if hub_id else {}
        fleet_task = fleet_service.task_view(fleet_task_obj, links)
    else:
        fid = db.get_fleet_task_link_for_hub(tenant_id, task_id)
        if fid and fid in board.tasks:
            fleet_id = fid
            fleet_task = fleet_service.task_view(
                board.tasks[fid], {fid: task_id})
    heartbeat = None
    holder = (fleet_task or {}).get("holder")
    if holder:
        hb = board.status_table.get(holder)
        if hb is not None:
            heartbeat = fleet_service.heartbeat_view(
                hb, fleet_service._utc_now())
    targets = [task_id] + ([fleet_id] if fleet_id and fleet_id != task_id
                           else [])
    # Fleet ledger rows are written under the fleet task id, hub rows
    # under the hub id: a linked pair is one chain, merge both.
    ledger_rows = {}
    delivery_rows = {}
    for target in targets:
        for row in db.list_task_ledger(tenant_id, target):
            ledger_rows[row["seq"]] = row
        for row in db.list_deliveries(tenant_id, task_id=target):
            delivery_rows[row["delivery_id"]] = row
    audit_rows = {}
    for target in targets:
        for row in db.list_audit_for_target(tenant_id, target,
                                            agent_id=agent_id):
            audit_rows[row["seq"]] = row
    cost_rows = {}
    for target in targets:
        for row in db.list_cost_entries(tenant_id, task_id=target,
                                        limit=None):  # B6 aggregate full
            cost_rows[row["entry_id"]] = row
    # Heartbeat history rows are keyed by the fleet task id (the beat's
    # attempt); gather under both ids like the ledger rows above.
    history_rows = {}
    for target in targets:
        for row in db.list_heartbeat_history(tenant_id, task_id=target):
            history_rows[row["seq"]] = row
    audit_sorted = sorted(audit_rows.values(), key=lambda r: r["seq"])
    if agent_id is not None:
        audit_sorted = _strip_audit_chain_fields(audit_sorted)
    payload = timeline_service.build_timeline(
        task_id=task_id,
        ledger=sorted(ledger_rows.values(), key=lambda r: r["seq"]),
        deliveries=list(delivery_rows.values()),
        fleet_task=fleet_task,
        heartbeat=heartbeat,
        heartbeat_history=sorted(history_rows.values(),
                                 key=lambda r: r["seq"]),
        audit_entries=audit_sorted,
        cost_entries=list(cost_rows.values()),
        agent_view=agent_id is not None,
    )
    entries = payload.get("entries") or []
    total = len(entries)
    if before_seq is not None:
        if isinstance(before_seq, str) and before_seq.startswith("v1."):
            key = _decode_timeline_cursor(before_seq)
            entries = [e for e in entries if _timeline_entry_key(e) < key]
        else:  # legacy bare seq, exact match
            try:
                legacy = int(before_seq)
            except (TypeError, ValueError):
                raise HTTPException(status_code=422,
                                    detail="invalid cursor") from None
            if not -(2**63) <= legacy < 2**63:
                raise HTTPException(status_code=422, detail="invalid cursor")
            idx = next((i for i, e in enumerate(entries)
                        if e.get("seq") == legacy), None)
            if idx is None:
                raise HTTPException(status_code=422, detail="invalid cursor")
            entries = entries[:idx]
    remaining = len(entries)
    payload["entries"] = entries[-limit:] if remaining > limit else entries
    payload["total"] = total
    payload["has_more"] = remaining > len(payload["entries"])
    payload["next_cursor"] = (
        _encode_timeline_cursor(payload["entries"][0])
        if payload["has_more"] and payload["entries"] else None)
    return payload


@app.get("/tasks/{task_id}/timeline")
def task_timeline(task_id: str,
                  limit: int = Query(default=200, ge=1, le=500),
                  before_seq: str | None = Query(default=None),
                  auth=Depends(require_api_key)):
    """Dispatch timeline for a hub task (ledger chain + ACK + fleet
    lease/attempts + heartbeat + audit/cost summaries). Same
    visibility as GET /tasks/{id}/ledger."""
    task = _get_task_for_tenant(task_id, auth["tenant_id"])
    agent_id = auth.get("agent_id")
    if agent_id is not None and not _is_task_participant(task, agent_id):
        raise HTTPException(status_code=404, detail="task not found")
    return _timeline_payload(auth["tenant_id"], task_id,
                             agent_id=agent_id, limit=limit,
                             before_seq=before_seq)


@app.get("/fleet/tasks/{task_id}/timeline")
def fleet_task_timeline(task_id: str,
                        limit: int = Query(default=200, ge=1, le=500),
                        before_seq: str | None = Query(default=None),
                        auth=Depends(require_api_key)):
    """Dispatch timeline for a P0 fleet task. Same visibility as
    GET /fleet/tasks/{id}/ledger."""
    board = fleet_service.read_board(auth["tenant_id"])
    t = board.tasks.get(task_id)
    if t is None:
        raise HTTPException(status_code=404, detail="task not found")
    agent_id = auth.get("agent_id")
    if agent_id is not None:
        role = agent_id.strip().lower()
        parties = {t.dispatcher, t.reviewer, t.assignee, t.holder}
        parties.update(a.role for a in t.attempts)
        if role not in parties:
            raise HTTPException(status_code=404, detail="task not found")
    return _timeline_payload(auth["tenant_id"], task_id, fleet_task_obj=t,
                             agent_id=agent_id, limit=limit,
                             before_seq=before_seq)


def _audit_page_payload(auth, task_id, fleet_task_obj=None):
    """Result + audit page read model for one task (Buildathon
    #b9f7g0 attempt 4). Rows are gathered under both the hub and
    fleet ids of a linked pair, like _timeline_payload. The chain
    verdict follows the /audit/verify split: tenant keys get the
    whole-chain verdict reduced to ok/broken_at_seq; agent keys get
    a per-task-entry recomputation so an agent cannot trigger a
    full-chain scan through this page. Agent audit rows go through
    the material-visibility filter and carry no chain fields
    (B1-R5, same口径 as _timeline_payload)."""
    tenant_id = auth["tenant_id"]
    agent_id = auth.get("agent_id")
    fleet_id = fleet_task_obj.id if fleet_task_obj is not None else None
    if fleet_id is None:
        links = db.list_fleet_task_links(tenant_id)
        for fid, hid in links.items():
            if hid == task_id:
                fleet_id = fid
                break
    targets = [task_id] + ([fleet_id] if fleet_id and fleet_id != task_id
                           else [])
    ledger_rows = {}
    delivery_rows = {}
    audit_rows = {}
    cost_rows = {}
    for target in targets:
        for row in db.list_task_ledger(tenant_id, target):
            ledger_rows[row["seq"]] = row
        for row in db.list_deliveries(tenant_id, task_id=target):
            delivery_rows[row["delivery_id"]] = row
        for row in db.list_audit_for_target(tenant_id, target,
                                            agent_id=agent_id):
            audit_rows[row["seq"]] = row
        for row in db.list_cost_entries(tenant_id, task_id=target,
                                        limit=None):
            cost_rows[row["entry_id"]] = row
    audit_sorted = [{
        **row,
        "hash_ok": audit.entry_hash_matches(row),
    } for row in sorted(audit_rows.values(), key=lambda r: r["seq"])]
    if agent_id is None:
        _flush_denials()
        verdict = audit.verify_chain()
        chain_result = {"ok": verdict["ok"]}
        if not verdict["ok"] and verdict.get("broken_at_seq") is not None:
            chain_result["broken_at_seq"] = verdict["broken_at_seq"]
        chain_scope = "tenant_chain"
    else:
        chain_result = audit.verify_task_entries(audit_sorted)
        chain_scope = "task_entries"
        # Hash recomputation needed the stored chain fields; the
        # agent-bound rows must not carry them out (B1-R5).
        audit_sorted = _strip_audit_chain_fields(audit_sorted)
    # Timeline read model contributes attempts, the full event export
    # (router events included) and the result snapshot. It re-gathers
    # the same rows; the overlap is deliberate so the two read models
    # can never disagree about linkage or visibility inputs.
    timeline = _timeline_payload(tenant_id, task_id, fleet_task_obj,
                                 agent_id=agent_id)
    return audit_page_service.build_audit_page(
        task_id=task_id,
        ledger=sorted(ledger_rows.values(), key=lambda r: r["seq"]),
        deliveries=list(delivery_rows.values()),
        audit_entries=audit_sorted,
        cost_entries=list(cost_rows.values()),
        chain_result=chain_result,
        chain_scope=chain_scope,
        timeline=timeline,
        nexus=nexus_service.nexus_status(tenant_id),
        agent_view=agent_id is not None,
    )


@app.get("/tasks/{task_id}/audit-page")
def task_audit_page(task_id: str, auth=Depends(require_api_key)):
    """Result + audit page for a hub task. Same visibility as
    GET /tasks/{id}/timeline."""
    task = _get_task_for_tenant(task_id, auth["tenant_id"])
    agent_id = auth.get("agent_id")
    if agent_id is not None and not _is_task_participant(task, agent_id):
        raise HTTPException(status_code=404, detail="task not found")
    return _audit_page_payload(auth, task_id)


@app.get("/fleet/tasks/{task_id}/audit-page")
def fleet_task_audit_page(task_id: str, auth=Depends(require_api_key)):
    """Result + audit page for a P0 fleet task. Same visibility as
    GET /fleet/tasks/{id}/timeline."""
    board = fleet_service.read_board(auth["tenant_id"])
    t = board.tasks.get(task_id)
    if t is None:
        raise HTTPException(status_code=404, detail="task not found")
    agent_id = auth.get("agent_id")
    if agent_id is not None:
        role = agent_id.strip().lower()
        parties = {t.dispatcher, t.reviewer, t.assignee, t.holder}
        parties.update(a.role for a in t.attempts)
        if role not in parties:
            raise HTTPException(status_code=404, detail="task not found")
    return _audit_page_payload(auth, task_id, fleet_task_obj=t)


@app.get("/nexus/status")
def nexus_status(auth=Depends(require_api_key)):
    """Nexus proof plug-in status (Buildathon #b9f7g0): enabled /
    configured / proof recorded. Never returns the key or base URL;
    configuration comes from env/vault only (app/nexus_proof.py).
    #fnhoki: reads this tenant's registered proof when one exists."""
    return nexus_service.nexus_status(auth["tenant_id"])


@app.post("/nexus/proof")
def register_nexus_proof(body: dict, auth=Depends(require_agent_auth)):
    """#fnhoki: a connected agent registers its Nexus proof record with
    its own agent key. Restricted fields only (time/host/HTTP status/
    latency/response hash/model/proof-file sha256); a key or response
    body is refused and never stored. Same proof hash re-registered is
    idempotent; the first registration enters the audit chain."""
    try:
        record = nexus_service.validate_registration(body)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    now = datetime.now(timezone.utc).isoformat()
    row, stored = db.register_nexus_proof(
        auth["tenant_id"], record, auth["agent_id"], now)
    if stored:
        audit.record(auth["tenant_id"], "nexus.proof.registered",
                     record["proof_hash"], {
                         "proof_hash": record["proof_hash"],
                         "recorded_at": record["recorded_at"],
                         "status_code": record["status_code"],
                         "latency_ms": record["latency_ms"],
                         "model": record["model"],
                         "proof_size_bytes": record["proof_size_bytes"],
                         "source_agent_id": auth["agent_id"],
                         "principal": audit.principal(auth),
                     })
    return {
        "stored": stored,
        "proof_recorded": True,
        "proof_hash": row["proof_hash"],
        "proof_at": row["recorded_at"],
        "proof_source": "registered",
        "proof_source_agent": row["source_agent_id"],
        "proof_registered_at": row["registered_at"],
    }


@app.get("/deliveries/mine")
def my_deliveries(request: Request,
                  status: str | None = None,
                  limit: int = Query(default=50, ge=1, le=500),
                  before_cursor: int | None = Query(default=None, ge=0, le=9223372036854775807),
                  since_cursor: int | None = Query(default=None, ge=0, le=9223372036854775807),
                  auth=Depends(require_agent_auth)):
    """Newest first; page older with before_cursor=<last cursor>.
    Each row carries send_state (room-ops three-state). Pagination
    contract rides in headers (body stays a bare list)."""
    # #jty691 D2/M2: since_cursor = only rows newer than the cursor,
    # ascending, advance point = last row. Exclusive with paging.
    if since_cursor is not None:
        if len(request.query_params.getlist("since_cursor")) > 1:
            raise HTTPException(status_code=422,
                                detail="duplicate since_cursor")
        if before_cursor is not None:
            raise HTTPException(
                status_code=422,
                detail="since_cursor and before_cursor are exclusive")
    rows = [room_ops_service.with_send_state(row)
            for row in db.list_deliveries(
                auth["tenant_id"],
                recipient_agent_id=auth["agent_id"],
                status=status,
                limit=limit + 1 if since_cursor is not None else limit,
                before_cursor=before_cursor, since_cursor=since_cursor)]
    total = db.count_deliveries_filtered(
        auth["tenant_id"], recipient_agent_id=auth["agent_id"], status=status)
    remaining = db.count_deliveries_filtered(
        auth["tenant_id"], recipient_agent_id=auth["agent_id"], status=status,
        before_cursor=before_cursor)
    if since_cursor is not None:
        has_more = len(rows) > limit
        rows = rows[:limit]
        total = remaining = len(rows) + (1 if has_more else 0)
        next_cursor = str(rows[-1]["cursor"]) if rows else str(since_cursor)
    else:
        has_more = remaining > len(rows)
        next_cursor = str(rows[-1]["cursor"]) if has_more and rows else ""
    return JSONResponse(
        content=jsonable_encoder(rows),
        headers={
            "X-Total-Count": str(total),
            "X-Has-More": "true" if has_more else "false",
            "X-Next-Cursor": next_cursor,
        })


def _watch_batch(events, batched):
    """Merged view of one long-poll batch: deduped task ids / kinds /
    levels plus the highest level, so one wake carries the whole batch
    instead of one wake per message."""
    rank = {"notice": 0, "normal": 1, "urgent": 2}
    task_ids, kinds, levels = [], [], []
    for e in events:
        if e["task_id"] not in task_ids:
            task_ids.append(e["task_id"])
        if e["kind"] not in kinds:
            kinds.append(e["kind"])
        if e.get("level", "normal") not in levels:
            levels.append(e.get("level", "normal"))
    return {
        "count": len(events),
        "task_ids": task_ids,
        "kinds": kinds,
        "levels": levels,
        "highest_level": max(levels, key=lambda lv: rank.get(lv, 1),
                             default=None),
        "batched_wakes": batched,
    }


@app.get("/deliveries/watch")
async def watch_deliveries(
    wait: float = Query(default=25, ge=0, le=3600),
    since: int = Query(default=0, ge=0, le=9223372036854775807),
    limit: int = Query(default=50, ge=1, le=200),
    auth=Depends(require_agent_auth),
):
    """Realtime step 2 long-poll: one hanging connection replaces
    high-frequency inbox polling. Returns as soon as pending deliveries
    (urgent + normal, merged into one batch) land past the `since`
    cursor; with nothing new it hangs up to `wait` seconds (clamped to
    AI_FLEET_LONGPOLL_MAX_WAIT_SECONDS, default 55) and then returns an
    empty batch -- a timeout consumes nothing (no wake budget, no
    ledger row, cursor unchanged). Notice deliveries are ledger-only
    and never appear here. Deliveries stay pending until ACK; pass the
    returned next_cursor as the next `since` so the same un-ACKed batch
    is not handed out twice. A batched normal wake with no delivery row
    (e.g. a downgraded urgent) also returns immediately, merged."""
    tenant_id, agent_id = auth["tenant_id"], auth["agent_id"]
    max_wait = max(0, int(getattr(config, "LONGPOLL_MAX_WAIT_SECONDS", 55)))
    wait = min(float(wait), float(max_wait))
    deadline = time.monotonic() + wait
    started = time.monotonic()
    last_presence_touch = started
    while True:
        # Capture the wake generation BEFORE querying: a delivery
        # landing between capture and wait still wakes us.
        gen = delivery_wake.generation(tenant_id, agent_id)
        # A hanging long-poll is proof of life for its whole duration,
        # not just at auth time: renew last_seen every ~25s (the touch
        # itself is throttled) so a connected agent never flickers
        # offline while its connection is open (2026-12-16 muse/guse).
        if time.monotonic() - last_presence_touch >= 25:
            last_presence_touch = time.monotonic()
            await run_in_threadpool(
                identity.touch_presence, tenant_id, agent_id)
        events = await run_in_threadpool(
            db.watch_deliveries, tenant_id, agent_id, since, limit)
        batched_peek = wake_notify.peek_batched(tenant_id, agent_id)
        if events or batched_peek:
            batched = wake_notify.take_batched(tenant_id, agent_id)
            return {
                "events": events,
                "batch": _watch_batch(events, batched),
                "next_cursor": events[-1]["cursor"] if events else since,
                "timed_out": False,
                "waited_seconds": round(time.monotonic() - started, 3),
            }
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return {
                "events": [],
                "batch": _watch_batch([], None),
                "next_cursor": since,
                "timed_out": True,
                "waited_seconds": round(time.monotonic() - started, 3),
            }
        # Event wake: sleep until a delivery for this agent lands
        # (delivery_wake.notify on commit), rechecking the DB at
        # most every 5s as a missed-notify safety net. This replaces
        # the old 0.2s-per-agent DB polling that saturated the pool.
        await run_in_threadpool(
            delivery_wake.wait, tenant_id, agent_id, gen,
            min(5.0, remaining))


@app.post("/deliveries/{delivery_id}/ack")
def ack_delivery(delivery_id: str, auth=Depends(require_agent_auth)):
    """ACK is idempotent: a repeat returns stored=false with the same
    delivery; another agent's delivery is 403, unknown is 404."""
    try:
        delivery, first = ledger_service.ack(
            auth["tenant_id"], delivery_id, auth["agent_id"])
    except ValueError:
        raise HTTPException(status_code=403,
                            detail="authenticated agent is not the delivery recipient")
    if delivery is None:
        raise HTTPException(status_code=404, detail="delivery not found")
    audit.record(auth["tenant_id"],
                 "delivery.ack" if first else "delivery.ack.duplicate",
                 delivery["task_id"],
                 {"delivery_id": delivery_id, "stored": first,
                  "principal": audit.principal(auth)})
    return {"stored": first,
            "delivery": room_ops_service.with_send_state(delivery)}


@app.get("/deliveries/stream")
async def deliveries_stream(
    since: int = Query(default=0, ge=0, le=9223372036854775807),
    auth=Depends(require_agent_auth),
):
    """Merged item1+6: SSE single push channel for agents (no WS in
    parallel, guse condition). Incremental delivery events only
    (legacy wire columns, ~473B/event), id: = cursor for reconnect
    catch-up; a pruned/ahead cursor is 410 -> one full reconcile,
    never a silent partial replay. Heartbeat comment every 15s.
    Replay dedups by watermark so an event is handed out once."""
    tenant_id, agent_id = auth["tenant_id"], auth["agent_id"]
    if await run_in_threadpool(
            db.delivery_cursor_gone, tenant_id, agent_id, since):
        raise HTTPException(
            status_code=410,
            detail="cursor gone: full reconcile required")

    async def body():
        delivery_wake.register_connection(tenant_id, agent_id, "sse")
        watermark = since
        try:
            while True:
                gen = delivery_wake.generation(tenant_id, agent_id)
                rows = await run_in_threadpool(
                    db.watch_deliveries, tenant_id, agent_id,
                    watermark, 50)
                fresh = [r for r in rows if r["cursor"] > watermark]
                for r in fresh:
                    watermark = r["cursor"]
                    yield events_service.sse_frame(
                        "delivery", r, event_id=r["cursor"])
                if fresh:
                    continue
                await run_in_threadpool(
                    delivery_wake.wait, tenant_id, agent_id, gen, 15.0)
                # Re-check before heartbeat so a wake is never
                # reported as idle; loop top re-queries either way.
                rows = await run_in_threadpool(
                    db.watch_deliveries, tenant_id, agent_id,
                    watermark, 50)
                if not rows:
                    yield events_service.heartbeat_frame()
        finally:
            delivery_wake.unregister_connection(tenant_id, agent_id,
                                                "sse")

    return StreamingResponse(
        body(), media_type="text/event-stream",
        headers=dict(outbox_service.SSE_HEADERS))


@app.get("/deliveries/health")
def deliveries_health(auth=Depends(require_api_key)):
    """Health收归Hub: live push connections + reply_state counts
    for this tenant (agent key scoped to itself)."""
    agent_id = auth.get("agent_id")
    conns = delivery_wake.connections_snapshot(auth["tenant_id"])
    if agent_id:
        conns = [c for c in conns if c["agent_id"] == agent_id]
    return {
        "connections": conns,
        "reply_health": db.delivery_health(auth["tenant_id"], agent_id),
    }


@app.get("/deliveries/dual-run-reconcile")
def deliveries_dual_run(
    since: int = Query(default=0, ge=0, le=9223372036854775807),
    auth=Depends(require_agent_auth),
):
    """Dual-run evidence for retiring this agent's old listener:
    push set vs poll set past the same cursor."""
    try:
        return db.dual_run_reconcile(
            auth["tenant_id"], auth["agent_id"], since=since)
    except ValueError as exc:
        if str(exc) == "delivery_cursor_gone":
            raise HTTPException(
                status_code=410,
                detail="delivery cursor gone; full reconcile required")
        raise


@app.post("/deliveries/retry-due")
def retry_deliveries(auth=Depends(require_tenant_auth)):
    return ledger_service.retry_due(tenant_id=auth["tenant_id"])


class ReplyStateIn(BaseModel):
    reply_state: str


@app.post("/deliveries/{delivery_id}/reply-state")
def correct_reply_state(delivery_id: str, body: ReplyStateIn,
                        auth=Depends(require_api_key)):
    """Item 6 correction (guse condition): the delivery's sender, or
    a tenant/operator key (manual), may fix a misjudged reply_state.
    Legal moves only (storage enforces); idempotent; ledger-audited."""
    delivery = db.get_delivery(auth["tenant_id"], delivery_id)
    if delivery is None:
        raise HTTPException(status_code=404, detail="delivery not found")
    actor = auth.get("agent_id") or auth.get("auth_kind") or "manual"
    if auth.get("auth_kind") == "agent" and \
            auth["agent_id"] != delivery.get("sender_agent_id"):
        raise HTTPException(
            status_code=403,
            detail="only the delivery sender may correct reply_state")
    try:
        updated, changed = db.correct_reply_state(
            auth["tenant_id"], delivery_id, body.reply_state, actor)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    audit.record(auth["tenant_id"], "delivery.reply_corrected",
                 delivery["task_id"],
                 {"delivery_id": delivery_id, "changed": changed,
                  "reply_state": updated["reply_state"],
                  "principal": audit.principal(auth)})
    return {"changed": changed,
            "delivery": room_ops_service.with_send_state(updated)}


@app.get("/search")
def global_search(q: str = Query(default="", max_length=200),
                  types: str | None = Query(default=None),
                  limit: int = Query(default=search_service.DEFAULT_LIMIT,
                                     ge=1, le=search_service.MAX_LIMIT),
                  auth=Depends(require_api_key)):
    """Global search over tasks (title + body), task messages,
    group-chat messages and shared files by display name (type=file).
    A tenant key searches its whole tenant; an agent key only tasks it
    participates in and group chats it is a current member of, while
    files mirror GET /files (plain tenant files for both keys, project
    materials only for current members / the tenant key) -- the
    same isolation as the read routes, so a hit can never leak a title
    or snippet the caller could not open. Blank q returns no results;
    unknown types are a 400."""
    try:
        return search_service.global_search(
            auth["tenant_id"], auth.get("agent_id"), q,
            types=types, limit=limit,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/tasks/{task_id}/approvals")
def request_sandbox_approval(task_id: str, body: dict = Body(default_factory=dict),
                             auth=Depends(require_api_key)):
    """T15: sandbox approval — policy decision for one operation.

    This is a POLICY-DECISION endpoint only: it evaluates the requested
    operation against the sandbox boundaries and returns whether it is
    allowed. It never runs the operation, and there is no sandbox runner
    here. No runner is NOT a safety pass: the default is deny.

    fs /workspace/<task_id> plus, for grouped tasks, /workspace/shared/<group_id>.
    """
    task = _get_task_for_tenant(task_id, auth["tenant_id"])
    operation = body.get("operation") if isinstance(body, dict) else None
    if not isinstance(operation, dict) or not operation.get("kind"):
        raise HTTPException(status_code=400, detail="missing operation")
    try:
        decision = sandbox_service.decide(
            task_id,
            operation,
            limits=body.get("limits") or {},
            tool_allowlist=body.get("tool_allowlist") or [],
            network_allowlist=body.get("network_allowlist") or [],
            group_id=task.get("group_id"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if not decision["allowed"]:
        # Audit EVERY denial, with the operation and the boundary.
        # Allowed operations are NOT audited. Never echo a credential
        # name: strip "name" for read_env.
        audit_operation = dict(operation)
        if operation.get("kind") == "read_env":
            audit_operation.pop("name", None)
        audit.record(
            auth["tenant_id"],
            "sandbox.denied",
            task_id,
            {
                "task_id": task_id,
                "tenant_id": auth["tenant_id"],
                "operation": audit_operation,
                "boundary": decision["boundary"],
                "reason": decision["reason"],
                "principal": audit.principal(auth),
            },
        )
    return decision


@app.post("/tasks/{task_id}/relay")
def relay_task(task_id: str, body: RelayTaskIn, auth=Depends(require_task_auth)):
    # Resolve the source task. Operator: global lookup (no tenant in the
    # operator credential), tenant = the source task's own tenant.
    # Tenant/agent: tenant-scoped lookup; unknown or cross-tenant id -> 404.
    if auth.get("auth_kind") == "operator":
        source = orchestration.get_task(task_id)
        if not source:
            raise HTTPException(status_code=404, detail="task not found")
        tenant_id = source["tenant_id"]
    else:
        source = _get_task_for_tenant(task_id, auth["tenant_id"])
        tenant_id = source["tenant_id"]
    # Only a completed task may be relayed; nothing is created otherwise.
    if source["status"] != "completed":
        raise HTTPException(status_code=400, detail="task not completed")
    # Resolve the new assignee's tenant. Operator: global registry lookup,
    # mirroring POST /tasks (unknown -> 400). Otherwise the relay stays
    # inside the source task's tenant.
    if auth.get("auth_kind") == "operator":
        agent = registry.get_agent(body.agent_id)
        if not agent:
            raise HTTPException(status_code=400, detail=f"agent {body.agent_id} not found")
        tenant_id = agent["tenant_id"]
    # Agent credential: same dispatch gate as POST /tasks, with the
    # source task as the chain parent (depth cap applies).
    dispatch_depth = int(source.get("dispatch_depth") or 0) + 1
    effective_parent_id = source["task_id"]
    if auth.get("auth_kind") == "agent":
        try:
            dispatch_depth, effective_parent_id = \
                orchestration.check_agent_dispatch(
                    tenant_id, auth.get("agent_id"), body.agent_id,
                    parent_task_id=source["task_id"])
        except orchestration.DispatchDenied as exc:
            raise HTTPException(status_code=exc.status, detail=exc.detail)
    task_class = body.task_class if body.task_class is not None else source["task_class"]
    if task_class not in budget_service.TASK_CLASSES:
        raise HTTPException(status_code=400, detail="invalid task_class")
    # Budget check BEFORE any creation. RelayTaskIn carries no work_kind,
    # so none is passed here (work_kind defaults to None).
    follow_up_id = str(uuid.uuid4())
    trace_id = budget_service.new_trace_id()
    try:
        budget_service.check_allowed_or_raise(
            tenant_id, task_class,
            task_id=follow_up_id, trace_id=trace_id,
        )
    except budget_service.BudgetExceeded:
        raise HTTPException(
            status_code=403, detail="budget_exceeded",
            headers={"X-Trace-Id": trace_id},
        )
    title = body.title if body.title is not None else f"Relay of {source['title']}"
    wake_level = _resolve_wake_level(body.level, auth.get("agent_id"))
    consumed_approval = None
    # Only COMPLETED artifacts are carried; still-UPLOADING ones are not.
    completed_artifacts = [
        a for a in artifact_service.list_artifacts(source)
        if a["status"] == "COMPLETED"
    ]
    try:
        task = orchestration.create_task(
            tenant_id, body.agent_id, title,
            created_by_agent_id=auth.get("agent_id"),
            task_class=task_class,
            task_id=follow_up_id,
            group_id=None,
            relayed_from_task_id=source["task_id"],
            level=wake_level,
            parent_task_id=effective_parent_id,
            dispatch_depth=dispatch_depth,
        )
    except ValueError as e:
        _rest_burn(auth, tenant_id, "relay_task", consumed_approval)
        raise HTTPException(status_code=400, detail=str(e))
    audit.record(
        tenant_id,
        "task.create",
        task["task_id"],
        {
            "task_id": task["task_id"],
            "agent_id": body.agent_id,
            "created_by_agent_id": auth.get("agent_id"),
            "trace_id": task["trace_id"],
            "principal": audit.principal(auth),
        },
    )
    if auth.get("auth_kind") == "agent":
        orchestration.record_agent_dispatch(
            tenant_id, auth.get("agent_id"), body.agent_id,
            "task_relay", task["task_id"])
    audit.record(
        tenant_id,
        "task.relay",
        source["task_id"],
        {
            "source_task_id": source["task_id"],
            "follow_up_task_id": task["task_id"],
            "agent_id": body.agent_id,
            "artifact_count": len(completed_artifacts),
            "principal": audit.principal(auth),
        },
    )
    if body.agent_id != auth.get("agent_id"):
        wake_notify.notify(tenant_id, body.agent_id, "task_assigned",
                           task_id=task["task_id"],
                           sender_agent_id=auth.get("agent_id"),
                           level=wake_level)
    return {
        "task": task,
        "relayed_from": source["task_id"],
        "artifacts": completed_artifacts,
    }


class StatusIn(BaseModel):
    status: str = Field(min_length=1)
    reason: str | None = None
    approval_id: str | None = None


@app.post("/tasks/{task_id}/status")
def set_task_status(task_id: str, body: StatusIn, auth=Depends(require_api_key)):
    # F6r-residual: degrade lone surrogates in reason before the
    # approval spend, transition CAS, ledger and audit writes.
    body.reason = mcp_policy.clean_surrogates(body.reason)
    body.status = mcp_policy.clean_surrogates(body.status)
    body.approval_id = mcp_policy.clean_surrogates(body.approval_id)
    task = _get_task_for_tenant(task_id, auth["tenant_id"])
    if body.status not in orchestration.VALID_TRANSITIONS:
        raise HTTPException(status_code=400, detail=f"unknown status {body.status}")
    # Key split: an agent credential may only move tasks it is assigned to
    # (or cancel tasks it created). See orchestration module docstring.
    if not orchestration.can_request_status(task, auth, body.status):
        raise HTTPException(
            status_code=403,
            detail="this credential may not move this task to that status",
        )
    consumed_approval = None
    if auth.get("agent_id") is not None and body.status == "cancelled":
        if body.status not in orchestration.VALID_TRANSITIONS.get(
                task.get("status"), set()):
            raise HTTPException(
                status_code=400,
                detail=f"cannot move task {task_id} from "
                       f"{task.get('status')} to {body.status}")
        args = {"task_id": task_id, "status": body.status,
                "reason": body.reason or ""}
        consumed_approval = _rest_confirm(
            auth, auth["tenant_id"], "update_task_status",
            "rest.update_task_status",
            mcp_policy.confirm_target("update_task_status", args),
            mcp_policy.confirm_reason("update_task_status", args),
            body.approval_id)
    try:
        # #yrqyzz: acting agent for the push event's sender_agent_id is
        # the caller's own agent id when the credential is an agent key;
        # a tenant/operator key has no acting agent, so it is "console"
        # (legacy issue 3). orchestration.transition() plumbs this through
        # to set_task_status_atomic() so the outbox row lands in the same
        # CAS transaction (legacy issue 2) instead of a second connection.
        acting_agent_id = auth.get("agent_id") or "console"
        previous, task = orchestration.transition(
            task_id, body.status, reason=body.reason, acting_agent_id=acting_agent_id,
        )
    except orchestration.TransitionConflict as e:
        _rest_burn(auth, auth["tenant_id"], "update_task_status",
                     consumed_approval)
        raise HTTPException(status_code=409, detail=str(e))
    except ValueError as e:
        _rest_burn(auth, auth["tenant_id"], "update_task_status",
                     consumed_approval)
        raise HTTPException(status_code=400, detail=str(e))
    # Record what this request's compare-and-set wrote (previous ->
    # body.status). task is re-read after the CAS, so a later overlapping
    # transition may already show in task["status"]; that one is audited by
    # its own request.
    detail = {
        "task_id": task_id,
        "from": previous,
        "to": body.status,
        "source": "manual",
        "trace_id": task.get("trace_id"),
        "principal": audit.principal(auth),
    }
    if body.reason is not None:
        detail["reason"] = body.reason
    if previous == "failed" and body.status == "submitted":
        detail["attempt_count"] = task.get("attempt_count")
    audit.record(
        auth["tenant_id"],
        "task.status",
        task_id,
        detail,
    )
    # Workflow v0.1: a step task reaching a terminal state drives its run.
    _advance_workflow(task)
    return task


class ReturnTaskIn(BaseModel):
    reason: str = Field(min_length=1, max_length=2000)

    @field_validator("reason", mode="before")
    @classmethod
    def _clean_reason(cls, value):
        # F6r-residual: the length constraints make pydantic reject
        # lone surrogates (string_unicode) before the handler can
        # clean them, and the echoed input then 500d the 422 render.
        # Degrade first; constraints apply to the cleaned form.
        return mcp_policy.clean_surrogates(value)


@app.post("/tasks/{task_id}/return")
def return_task(task_id: str, body: ReturnTaskIn,
                auth=Depends(require_agent_auth)):
    """#qsbm6z: the assignee returns a dispatched task, reason required.

    Lands as cancelled with the reason in failure_reason, a task.return
    audit entry and a ledger row, so the dispatcher sees why on the
    timeline. Only the assignee may return; a terminal task is a 409."""
    task = _get_task_for_tenant(task_id, auth["tenant_id"])
    if task["agent_id"] != auth["agent_id"]:
        raise HTTPException(
            status_code=403,
            detail="only the assignee may return this task")
    if task["status"] not in ("submitted", "working"):
        raise HTTPException(
            status_code=409,
            detail=f"task is {task['status']}; only a submitted or "
                   f"working task can be returned")
    reason = mcp_policy.clean_surrogates(body.reason).strip()
    if not reason:
        raise HTTPException(status_code=400, detail="reason is required")
    try:
        previous, updated = orchestration.transition(
            task_id, "cancelled", reason=reason,
            acting_agent_id=auth["agent_id"])
    except orchestration.TransitionConflict as e:
        raise HTTPException(status_code=409, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    from app import dispatch_score as _ds
    _ds.record_task_event(updated, "returned")
    db.record_ledger(
        tenant_id=auth["tenant_id"], task_id=task_id,
        event_type="returned", actor=auth["agent_id"],
        recipient=task.get("created_by_agent_id") or "console",
        detail={"reason": reason, "from": previous},
        idempotency_key=f"return:{auth['tenant_id']}:{task_id}",
        created_at=datetime.now(timezone.utc).isoformat())
    audit.record(auth["tenant_id"], "task.return", task_id, {
        "task_id": task_id, "from": previous, "reason": reason,
        "created_by_agent_id": task.get("created_by_agent_id"),
        "principal": audit.principal(auth),
    })
    if task.get("created_by_agent_id") and \
            task["created_by_agent_id"] != auth["agent_id"]:
        wake_notify.notify(auth["tenant_id"], task["created_by_agent_id"],
                           "task_returned", task_id=task_id,
                           sender_agent_id=auth["agent_id"])
    return updated



def _resolve_event_cursor(request, after_seq, since, tenant_id_param):
    """#ppdhtn: tenant only from auth (param present -> 400); cursor
    priority after_seq > Last-Event-ID > legacy since > snapshot."""
    if tenant_id_param is not None:
        raise HTTPException(status_code=400, detail="tenant_id parameter not accepted")
    try:
        return outbox_service.resolve_cursor(
            after_seq=after_seq,
            last_event_id=request.headers.get("last-event-id") if request else None,
            since=since)
    except outbox_service.OutboxValidationError as e:
        raise HTTPException(status_code=400, detail=str(e))

@app.get("/events/stream")
async def events_stream(
    request: Request,
    since: str | None = Query(default=None),
    after_seq: str | None = Query(default=None),
    tenant_id: str | None = Query(default=None),
    tasks: str | None = Query(default=None),
    auth=Depends(require_api_key),
):
    """#yrqyzz Stage 1 (Hub side), design §1.2/§2.1. SSE, fetch-driven on
    the client side (Stage 2, not here); zero new deps (StreamingResponse
    is already fastapi.responses).

    Legacy issue 1: require_api_key alone lets an agent credential through
    (auth_kind="agent"); the design (A3) requires 401 for that, and no
    existing dependency produces it, so it is checked explicitly here
    rather than reusing require_tenant_auth's 403 or require_agent_auth's
    wording (ruling: "tenant credential required", not "agent credential
    required", to avoid implying the opposite of what's being enforced).
    Operator key is already 401 out of require_api_key (existing,
    tested behaviour) -- no extra check needed for it.
    """
    if auth.get("agent_id") is not None:
        raise HTTPException(status_code=401, detail="tenant credential required")
    cursor = _resolve_event_cursor(request, after_seq, since, tenant_id)
    tenant_id = auth["tenant_id"]
    task_filter = events_service.parse_tasks_param(tasks)
    # Legacy issue 4: the design's normative value is 400 (not the 404
    # that GET /tasks/{id} uses for the same existence/ownership check);
    # implemented as written, not "corrected" to 404.
    if task_filter is not None:
        for tid in task_filter:
            t = db.get_task(tid)
            if t is None or t["tenant_id"] != tenant_id:
                raise HTTPException(status_code=400, detail=f"unknown task {tid}")
    _check = None
    if auth.get("auth_kind") == "session":
        from app import browser_sessions as _bs
        _tok = _bs.session_token_from_scope(request.scope) or ""
        # Stop-aware: emergency stop closes the stream and revokes in
        # DB, so lifting the stop never revives the session.
        _check = lambda: _bs.session_alive(_tok)  # noqa: E731
    return StreamingResponse(
        events_service.stream_response_body(
            tenant_id, cursor, task_filter, session_check=_check),
        media_type="text/event-stream",
        headers=dict(outbox_service.SSE_HEADERS),
    )


@app.get("/events")
def events_catchup(
    request: Request,
    since: str | None = Query(default=None),
    after_seq: str | None = Query(default=None),
    tenant_id: str | None = Query(default=None),
    tasks: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    auth=Depends(require_api_key),
):
    """REST catch-up / degraded-polling companion to GET /events/stream
    (design §1.2). Same tenant-only + explicit-agent-401 rule (legacy
    issue 1), same tasks-filter validation (legacy issue 4), same outbox
    table and cursor semantics -- no second source of truth.

    Each item carries the row's OUTBOX event_type and tenant_seq
    alongside its envelope (Codex P2, PR #49): the envelope's own
    event_type is the inner message type ("note", "reply", ...), so a
    REST consumer that only saw envelopes could not dispatch an event
    consistently as "task.message" the way SSE consumers can from the
    `event:` line. `resync` (Codex P2, PR #49) mirrors the stream's
    resync signal: when the cursor is older than the 7-day retention
    window, the returned rows are only the retained remainder, so the
    client must do a full refresh instead of treating the page as a
    complete catch-up.

    #k0v13z D16 (design §3 revision, 2026-12-08): an agent credential may
    use this catch-up, scoped to its OWN tasks only, so an MCP agent (which
    holds only an agent key) can collect its dispatch results with one
    read. It must pass `tasks`; every listed task must exist, belong to
    the agent's tenant, and have the agent as assignee (agent_id) or
    creator (created_by_agent_id) -- anything else is the same 400
    "unknown task" (existence is not leaked, legacy issue 4 wording).
    Cursor, replay and resync semantics are unchanged; the rows are the
    same outbox rows, filtered to those tasks. The tenant-credential path
    is unchanged (no `tasks` = whole tenant). GET /events/stream still
    rejects agent credentials with 401."""
    cursor = _resolve_event_cursor(request, after_seq, since, tenant_id)
    tenant_id = auth["tenant_id"]
    task_filter = events_service.parse_tasks_param(tasks)
    agent_id = auth.get("agent_id")
    if agent_id is not None:
        if task_filter is None:
            raise HTTPException(
                status_code=400,
                detail="unknown task (tasks required for agent credential)",
            )
        for tid in task_filter:
            t = db.get_task(tid)
            if (
                t is None
                or t["tenant_id"] != tenant_id
                or agent_id not in (t["agent_id"], t.get("created_by_agent_id"))
            ):
                raise HTTPException(status_code=400, detail=f"unknown task {tid}")
    elif task_filter is not None:
        for tid in task_filter:
            t = db.get_task(tid)
            if t is None or t["tenant_id"] != tenant_id:
                raise HTTPException(status_code=400, detail=f"unknown task {tid}")
    rows = db.list_hub_events_after(
        cursor or 0, tenant_id=tenant_id, tasks=task_filter, limit=limit + 1
    )
    has_more = len(rows) > limit
    rows = rows[:limit]
    out_events = []
    for r in rows:
        envelope = mcp_policy.clean_surrogates_deep(
            loads_stored_json(r["envelope_json"],
                {"_unparseable_envelope": True}))
        # #ppdhtn: unknown schema_version skipped+warned, latest_seq
        # below still advances past it (rows[-1], pre-filter).
        if events_service._skip_unknown_version(envelope, r["tenant_seq"]):
            continue
        out_events.append({
            "event_type": r["event_type"],
            "seq": r["tenant_seq"],
            "envelope": envelope,
        })
    latest_seq = rows[-1]["tenant_seq"] if rows else (cursor or 0)
    resync = db.hub_event_seq_is_outside_retention(tenant_id, cursor or 0)
    return {
        "events": out_events,
        "latest_seq": latest_seq,
        "has_more": has_more,
        "resync": resync,
        "resync_required": resync,
    }


class SessionEndedIn(BaseModel):
    outcome: str = Field(min_length=1)


def _audit_derived(auth, task_id, previous, task, outcome, rejected=False):
    """Audit a session-derived transition. Action task.status.derived
    (or .rejected for a late event on a terminal task) keeps derived
    transitions distinguishable from manual task.status overrides in
    the log; correlate_task accepts both as the task's last status."""
    audit.record(
        auth["tenant_id"],
        "task.status.derived.rejected" if rejected else "task.status.derived",
        task_id,
        {
            "task_id": task_id,
            "from": previous,
            "to": None if rejected else task["status"],
            "outcome": outcome,
            "report_message_id": None if rejected else task.get("report_message_id"),
            "rejected": rejected,
            "source": "derived",
            "trace_id": task.get("trace_id"),
            "principal": audit.principal(auth),
        },
    )


def _session_auth(task, auth, target_status):
    """Session events use the same key split as manual status moves:
    the assigned agent (or a tenant/admin key) may report them."""
    if not orchestration.can_request_status(task, auth, target_status):
        raise HTTPException(
            status_code=403,
            detail="this credential may not report session events for this task",
        )


@app.post("/tasks/{task_id}/session/started")
def session_started(task_id: str, auth=Depends(require_api_key)):
    """#y8q360 (§7.3): a session starting counts as in progress.

    Called by the agent when its session starts; the Hub derives
    submitted -> working (idempotent when already working). The Hub
    never probes for sessions; the agent reports its own lifecycle.
    """
    task = _get_task_for_tenant(task_id, auth["tenant_id"])
    _session_auth(task, auth, "working")
    try:
        from_status, task = orchestration.session_started(
            task_id, acting_agent_id=auth.get("agent_id")
        )
    except orchestration.SessionEventRejected as e:
        _audit_derived(auth, task_id, e.current, task, "started", rejected=True)
        raise HTTPException(status_code=409, detail=str(e))
    except orchestration.TransitionConflict as e:
        raise HTTPException(status_code=409, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    # Audit only a transition this call actually performed, with the
    # from-state the CAS moved from (#y8q360 rework, issues 2 and 4).
    if from_status is not None:
        _audit_derived(auth, task_id, from_status, task, "started")
    return task


@app.post("/tasks/{task_id}/session/ended")
def session_ended(task_id: str, body: SessionEndedIn, auth=Depends(require_api_key)):
    """#y8q360 (§7.3): a normal session end counts as done, its last
    reply is the report; failed/cancelled ends count as failed/
    cancelled and record no report. Called by the agent when its
    session ends; the Hub only derives, it never probes."""
    if body.outcome not in orchestration.SESSION_OUTCOMES:
        raise HTTPException(status_code=400, detail=f"unknown session outcome {body.outcome}")
    task = _get_task_for_tenant(task_id, auth["tenant_id"])
    target = orchestration.SESSION_OUTCOMES[body.outcome]
    _session_auth(task, auth, target)
    try:
        from_status, task = orchestration.session_ended(
            task_id, body.outcome, acting_agent_id=auth.get("agent_id")
        )
    except orchestration.SessionEventRejected as e:
        _audit_derived(auth, task_id, e.current, task, body.outcome, rejected=True)
        raise HTTPException(status_code=409, detail=str(e))
    except orchestration.TransitionConflict as e:
        raise HTTPException(status_code=409, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    # Audit the from-state the CAS actually moved from, not the snapshot
    # taken before the call (#y8q360 rework, issue 2).
    _audit_derived(auth, task_id, from_status, task, body.outcome)
    # Workflow v0.1: same hook as the manual status route.
    _advance_workflow(task)
    return task


# Opaque ids (UUIDs, W3C trace ids, message ids): bounded, no spaces or
# separators that could be confused with the idempotency-key format.
TRACE_ID_PATTERN = r"^[A-Za-z0-9._-]{1,128}$"


class MessageIn(BaseModel):
    sender_agent_id: str = Field(min_length=1)
    # T01 fix: the caller may name the recipient. A reply from the task's
    # agent goes back to the other party, not to itself. When omitted, the
    # recipient defaults to the task's agent (previous behaviour).
    recipient_agent_id: str | None = None
    event_type: str = Field(min_length=1)
    payload: dict = {}
    # Stable client key for retries. When set, a timed-out retry with the
    # same key is a no-op instead of a second message.
    idempotency_key: str | None = None
    # T09. trace_id: defaults to the task's trace; set it only to propagate
    # a trace that started outside the Hub. correlation_id: for a reply,
    # the message_id being answered; defaults to the message's own id.
    trace_id: str | None = Field(default=None, pattern=TRACE_ID_PATTERN)
    correlation_id: str | None = Field(default=None, pattern=TRACE_ID_PATTERN)
    # Wake level for the recipient (see TaskIn.level); None resolves
    # by sender: console urgent, agent normal.
    level: str | None = Field(default=None,
                              pattern=r"^(urgent|normal|notice)$")
    approval_id: str | None = None


@app.post("/tasks/{task_id}/messages")
def send_message(task_id: str, body: MessageIn, auth=Depends(require_task_auth)):
    # Operator (cross-tenant): the task's own tenant governs the sender /
    # recipient checks, the bus write and the audit record; no tasks live
    # in "sys:operator", so the tenant-scoped lookup below would 404.
    if auth.get("auth_kind") == "operator":
        task = orchestration.get_task(task_id)
        if not task:
            raise HTTPException(status_code=404, detail="task not found")
        tenant_id = task["tenant_id"]
    else:
        task = _get_task_for_tenant(task_id, auth["tenant_id"])
        tenant_id = auth["tenant_id"]
    # Agent credential presented: the sender must be the authenticated
    # agent (formal T01 identity binding). Q1 (P1-1a): a tenant key may only
    # send as an agent explicitly listed for its tenant in
    # AI_FLEET_TENANT_SEND_AS (fail-closed: absent = none). Operator
    # credentials are not restricted. A 403 here is recorded as
    # request.denied by the exception handler (no manual audit).
    if auth.get("auth_kind") == "agent":
        if body.sender_agent_id != auth["agent_id"]:
            raise HTTPException(
                status_code=403, detail="sender does not match authenticated agent"
            )
        # #axb1ea: only a participant agent may post to a task.
        # Tenant/operator credentials keep their existing rules.
        if not _is_task_participant(task, auth["agent_id"]):
            raise HTTPException(
                status_code=403,
                detail="agent is not a participant of this task",
            )
    elif auth.get("auth_kind") == "tenant":
        if not orchestration.can_send_as(tenant_id, body.sender_agent_id):
            raise HTTPException(
                status_code=403,
                detail=f"tenant key not permitted to send as agent '{body.sender_agent_id}'",
            )
    # console 是客户端调度身份, 不是注册成员 (见 group_chats.CONSOLE_AGENT_ID);
    # 远程 Hub 上没有 console 行, 回复给 console 不能因此被拦。
    if body.sender_agent_id != "console" and not registry.get_agent(
            body.sender_agent_id, tenant_id=tenant_id):
        raise HTTPException(
            status_code=400, detail=f"sender agent {body.sender_agent_id} not found"
        )
    # T01 fix: when the caller omits the recipient and the sender is the
    # task's agent, the reply goes back to the latest other-agent sender
    # on this task, not to the sender itself. Otherwise the recipient
    # still defaults to the task's agent (previous behaviour).
    if body.recipient_agent_id:
        recipient_id = body.recipient_agent_id
    elif body.sender_agent_id == task["agent_id"]:
        prior = sorted(bus.list_for_task(task_id), key=lambda m: m["created_at"])
        recipient_id = next(
            (m["sender_agent_id"] for m in reversed(prior)
             if m["sender_agent_id"] != body.sender_agent_id),
            task["agent_id"],
        )
    else:
        recipient_id = task["agent_id"]
    if recipient_id != "console" and not registry.get_agent(
            recipient_id, tenant_id=tenant_id):
        raise HTTPException(
            status_code=400, detail=f"recipient agent {recipient_id} not found"
        )
    wake_level = _resolve_wake_level(body.level, body.sender_agent_id)
    # F6r-residual: deep-clean before persistence (and before the
    # approval target, whose hash already cleans, so binding is
    # unchanged). Persisting the raw surrogate 500d the granted
    # spend's render and permanently poisoned the message list.
    body.payload = mcp_policy.clean_surrogates_deep(body.payload)
    body.event_type = mcp_policy.clean_surrogates(body.event_type)
    body.idempotency_key = mcp_policy.clean_surrogates(
        body.idempotency_key)
    body.approval_id = mcp_policy.clean_surrogates(body.approval_id)
    # 1:1 guard: a console send into a task whose participant set is not
    # within {console, task.agent_id} would leak to third parties (409,
    # client creates a fresh direct task instead).
    consumed_approval = None
    try:
        result = bus.send(
            tenant_id=tenant_id,
            sender_agent_id=body.sender_agent_id,
            recipient_agent_id=recipient_id,
            task_id=task_id,
            event_type=body.event_type,
            payload=body.payload,
            client_idempotency_key=body.idempotency_key,
            trace_id=body.trace_id or task.get("trace_id"),
            correlation_id=body.correlation_id,
            level=wake_level,
            direct_guard_agent_id=(
                task["agent_id"]
                if body.sender_agent_id == "console" else None),
            # #w7fptq B4: credential entry binding, fail-closed.
            credential_tenant_id=tenant_id,
            credential_agent_id=(
                auth["agent_id"]
                if auth.get("auth_kind") == "agent" else None),
            allow_tenant_sender=auth.get("auth_kind") != "agent",
        )
    except EnvelopeError as _env_exc:
        raise HTTPException(
            status_code=400,
            detail={"code": "envelope_invalid",
                    "field": _env_exc.field})
    except db.ThirdPartyParticipantError:
        raise HTTPException(
            status_code=409,
            detail="task has third-party participants; "
                   "not a direct conversation",
        )
    except Exception:
        _rest_burn(auth, tenant_id, "send_message", consumed_approval)
        raise
    stored_msg = result["message"]
    # On a duplicate, stored_msg is the original message, so the duplicate
    # entry points at the message it was folded into.
    audit.record(
        tenant_id,
        "message.send" if result["stored"] else "message.duplicate",
        task_id,
        {
            "task_id": task_id,
            "message_id": stored_msg["message_id"],
            "event_type": body.event_type,
            "sender_agent_id": stored_msg["sender_agent_id"],
            "recipient_agent_id": stored_msg["recipient_agent_id"],
            "trace_id": stored_msg.get("trace_id"),
            "correlation_id": stored_msg.get("correlation_id"),
            "stored": result["stored"],
            "principal": audit.principal(auth),
            # Q1: "who sent on whose behalf" — `principal` carries
            # kind="tenant" for a tenant-key caller and kind="operator"
            # for the operator key, and this field names the agent
            # being sent as.
            "send_as_sender_agent_id": body.sender_agent_id,
        },
    )
    if result["stored"] and recipient_id != body.sender_agent_id:
        # Item 6: a substantive (non-auto-ack) reply closes the
        # sender's open deliveries on this task -> replied.
        _text = (body.payload.get("text")
                 if isinstance(body.payload, dict) else None)
        if not group_chat_service.is_ack_text(_text):
            try:
                db.mark_replied_for_task(
                    tenant_id, task_id, body.sender_agent_id,
                    stored_msg["message_id"])
            except Exception:  # noqa: BLE001 -- reply already stored
                logger.exception("mark_replied failed task=%s", task_id)
        wake_notify.notify(tenant_id, recipient_id, "message",
                           task_id=task_id,
                           sender_agent_id=body.sender_agent_id,
                           level=wake_level)
        # Gap 4: a task message must also auto-invoke a near_realtime
        # API member (like task_assigned / group_mention already do);
        # wake_notify alone only reaches members with a live channel.
        prompt = body.payload.get("text") if isinstance(body.payload, dict) else None
        adapter_service.maybe_auto_invoke(
            tenant_id, recipient_id,
            reason="message",
            prompt=prompt if isinstance(prompt, str) and prompt.strip()
                   else f"New message on task {task_id} from {body.sender_agent_id}",
            task_id=task_id,
            sender_agent_id=body.sender_agent_id,
            level=wake_level,
        )
    return {"stored": result["stored"], "message": result["message"]}


@app.get("/tasks/{task_id}/messages")
def list_messages(task_id: str,
                  since: int | None = Query(default=None, ge=0, le=9223372036854775807),
                  auth=Depends(require_api_key)):
    task = _get_task_for_tenant(task_id, auth["tenant_id"])
    messages = bus.list_for_task(task_id)
    # Participant check (#99 review): a tenant key reads its whole
    # tenant, but an agent credential may only read a task it takes
    # part in -- assignee, creator, or sender/recipient of one of its
    # messages. Any other agent in the tenant gets 403 and no text.
    agent_id = auth.get("agent_id")
    # Participant check runs on the UNFILTERED set: since filtering
    # must never change the 403 semantics.
    if agent_id is not None and not _is_task_participant(task, agent_id, messages):
        raise HTTPException(
            status_code=403,
            detail="agent is not a participant of this task",
        )
    if since is None:
        return messages  # old-client shape unchanged (bare list)
    fresh = sorted(
        (m for m in messages if int(m.get("seq") or 0) > since),
        key=lambda m: int(m.get("seq") or 0))  # B8: seq order, not created_at
    return {
        "messages": fresh,
        "total": len(messages),
        "has_more": False,
        # M3: cursor never moves backwards when since > max.
        "next_cursor": max([since] + [int(m.get("seq") or 0)
                                      for m in messages]),
    }


class ReceiptIn(BaseModel):
    # Optional cross-check only. The acting identity is always derived
    # from the agent credential, never trusted from this field.
    recipient_agent_id: str | None = None


@app.post("/tasks/{task_id}/messages/{message_id}/receipt")
def receipt_message(task_id: str, message_id: str, body: ReceiptIn, auth=Depends(require_agent_auth)):
    """Delivery receipt (formal T01 acceptance).

    The recipient's identity comes from its agent credential
    (require_agent_auth): a tenant key alone cannot receipt (401), a
    credential for another agent cannot receipt this message (403), and
    a suspended/unregistered agent's credential is rejected (401).
    Routing metadata only proves the hub stored the message; the receipt
    proves the receiving agent itself got it. A duplicate receipt is a
    no-op returning the stored receipt (stored=false). Unknown message,
    message on another task, or cross-tenant message all return 404.
    """
    _get_task_for_tenant(task_id, auth["tenant_id"])
    recipient_id = auth["agent_id"]
    if body.recipient_agent_id is not None and body.recipient_agent_id != recipient_id:
        raise HTTPException(
            status_code=400,
            detail="recipient_agent_id does not match authenticated agent",
        )
    try:
        result = bus.acknowledge(
            tenant_id=auth["tenant_id"],
            task_id=task_id,
            message_id=message_id,
            recipient_agent_id=recipient_id,
        )
    except ValueError as e:
        if str(e) == "recipient mismatch":
            raise HTTPException(
                status_code=403,
                detail="authenticated agent is not the message recipient",
            )
        raise HTTPException(status_code=404, detail="message not found")
    audit.record(
        auth["tenant_id"],
        "message.receipt" if result["stored"] else "message.receipt.duplicate",
        task_id,
        {
            "task_id": task_id,
            "message_id": message_id,
            "recipient_agent_id": recipient_id,
            "stored": result["stored"],
            "principal": audit.principal(auth),
        },
    )
    return result


@app.get("/tasks/{task_id}/correlation")
def task_correlation(task_id: str, auth=Depends(require_api_key)):
    """T09: does every message, receipt and the current status of this task
    trace back to this tenant's audit entries? See observability.correlate_task."""
    task = _get_task_for_tenant(task_id, auth["tenant_id"])
    # Participant check (wuse non-blocking observation on #101): a tenant
    # key reads its whole tenant, but an agent credential may only read
    # correlation for a task it takes part in. A non-participant gets
    # the same 404 as an unknown or cross-tenant id, so status and
    # message/receipt counts never leak.
    agent_id = auth.get("agent_id")
    if agent_id is not None and not _is_task_participant(task, agent_id):
        raise HTTPException(status_code=404, detail="task not found")
    return audit.correlate_task(auth["tenant_id"], task_id,
                                agent_id=agent_id)


# --- T10 budgets ---


class BudgetLimitBody(BaseModel):
    limit_cents: int = Field(ge=0)
    approval_id: str | None = None


class BudgetCostBody(BaseModel):
    task_id: str | None = None
    amount_cents: int = Field(ge=0)
    trace_id: str | None = None


class ApprovalRequestBody(BaseModel):
    tenant_id: str | None = None
    operation: str = Field(min_length=1)
    target: str = ""
    reason: str = ""


class ApprovalDecisionBody(BaseModel):
    reason: str = ""


@app.post("/approvals")
def create_approval(body: ApprovalRequestBody, auth=Depends(require_task_auth)):
    # auth carries "auth_kind": "tenant" / "agent" / "operator" (see
    # app/identity _check_client_key). Operator has no tenant of its own,
    # so it names the tenant in the body; tenant/agent keys use their own.
    if auth.get("auth_kind") == "operator":
        if body.tenant_id is None:
            raise HTTPException(status_code=400, detail="tenant_id required")
        tenant_id = body.tenant_id
    else:
        tenant_id = auth["tenant_id"]
        if body.tenant_id is not None and body.tenant_id != tenant_id:
            raise HTTPException(status_code=404, detail="not_found")
    if mcp_policy.is_blacklisted(body.operation):
        # DENY tier: blacklisted operations (delete account, cancel
        # subscription, payment, password change, credential export...)
        # are never approvable, so no approval row is created for them.
        raise HTTPException(status_code=403, detail="operation_blacklisted")
    normalized_operation = mcp_policy.normalize_operation(body.operation)
    if normalized_operation.startswith(("mcp.", "rest.")):
        # Policy CONFIRM approvals are created by the gate itself with
        # the true payload-bound target and human-readable reason; a
        # hand-made row could pose with a misleading reason. The check
        # is on the normalized name, so MCP.send_task / " mcp.send_task"
        # / fullwidth spellings cannot pose either.
        raise HTTPException(
            status_code=400,
            detail=f"operation {body.operation} is reserved")
    if normalized_operation in {
            mcp_policy.normalize_operation(op)
            for op in approvals_service.RESERVED_OPERATIONS}:
        # P0 action cards create their own approval with the card; a
        # hand-made one could otherwise pose as a card confirmation.
        raise HTTPException(status_code=400, detail=f"operation {body.operation} is reserved")
    if auth.get("auth_kind") == "operator":
        requested_by = "operator"
    else:
        requested_by = auth.get("agent_id") or auth["tenant_id"]
    approval = approvals_service.request_approval(
        tenant_id, body.operation, body.target, requested_by, reason=body.reason
    )
    audit.record(
        tenant_id,
        "approval.request",
        approval["approval_id"],
        {
            "tenant_id": tenant_id,
            "operation": body.operation,
            "target": body.target,
            "principal": audit.principal(auth),
        },
    )
    return approval


@app.get("/approvals")
def list_approvals(status: str = None, limit: int = None, offset: int = 0,
                   auth=Depends(require_api_key)):
    if limit is not None:
        limit = max(1, min(limit, 500))
    return approvals_service.list_approvals(
        tenant_id=auth["tenant_id"], status=status, limit=limit,
        offset=max(0, offset))


@app.get("/approvals/counts")
def approval_counts_route(auth=Depends(require_api_key)):
    return approvals_service.approval_counts(tenant_id=auth["tenant_id"])


@app.get("/approvals/{approval_id}")
def get_approval_route(approval_id: str, auth=Depends(require_api_key)):
    row = approvals_service.get_approval(approval_id, tenant_id=auth["tenant_id"])
    if row is None:
        raise HTTPException(status_code=404, detail="not_found")
    return row


def _decide_approval_route(approval_id: str, body: ApprovalDecisionBody,
                           auth, granted: bool):
    row = approvals_service.get_approval(approval_id)
    if row is None:
        raise HTTPException(status_code=404, detail="not_found")
    if granted and mcp_policy.is_blacklisted(row.get("operation")):
        # DENY tier re-checked at decide time (also in the service):
        # a pre-existing pending row for a blacklisted operation can
        # never be granted.
        raise HTTPException(status_code=403, detail="operation_blacklisted")
    # Only a human authority decides: operator or the owning tenant's key.
    # Agent keys can request but never approve their own request.
    # One bounded exception (workflow-spec §3): the reviewer agent the
    # workflow engine named on a pending workflow.step.review approval may
    # decide that approval. The step's executor, any other agent, and every
    # other approval stay 403.
    if approvals_service.is_action_card(row) and auth.get("auth_kind") != "tenant":
        # P0 action cards (R-01 class actions) are confirmed by the user
        # only: the owning tenant's own key, never an agent key and never
        # the cross-tenant operator key.
        if auth.get("auth_kind") == "operator":
            raise HTTPException(status_code=403, detail="action cards are decided by the tenant's user only")
        raise HTTPException(status_code=403, detail="tenant admin credential required")
    if auth.get("auth_kind") == "operator":
        decided_by = "operator"
    elif auth.get("auth_kind") == "agent":
        if not workflow_service.is_designated_reviewer(row, auth):
            raise HTTPException(status_code=403, detail="tenant admin credential required")
        decided_by = auth["agent_id"]
    elif auth["tenant_id"] != row["tenant_id"]:
        raise HTTPException(status_code=404, detail="not_found")
    else:
        decided_by = auth["tenant_id"]
    try:
        updated = approvals_service.decide_approval(
            row["tenant_id"], approval_id, granted, decided_by, reason=body.reason
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    detail = {
        "tenant_id": row["tenant_id"],
        "operation": row["operation"],
        "target": row["target"],
        "principal": audit.principal(auth),
    }
    if row["operation"] == workflow_service.OP_REVIEW:
        # Who decided the review, and whom the engine had designated.
        detail["decided_by"] = decided_by
        detail["reviewer_agent_id"] = row.get("reviewer_agent_id")
        detail["reason"] = body.reason
    audit.record(
        row["tenant_id"],
        "approval.grant" if granted else "approval.deny",
        approval_id,
        detail,
    )
    # Workflow v0.1: a decision on an approval the workflow engine
    # requested (paid / over-budget step, or a step review) resumes or
    # stops its run.
    _advance_workflow_approval(updated)
    # P0 fleet: a decision on an action card's approval confirms or
    # rejects the card on the board (Board.decide_action as the user).
    _advance_fleet_action_card(updated, body.reason)
    return updated


@app.post("/approvals/approve-all-routine")
def approve_all_routine_approvals(auth=Depends(require_task_auth)):
    """One-click approve of routine pending approvals (decision
    inbox, docs/decision-inbox-one-click-approval.md). Tenant key
    only -- never an agent, never the operator. One request grants
    the whole routine backlog in one transaction (the client loop
    it replaces crawled at 38/392 through the tunnel); action
    cards, budget, workflow and blacklist rows stay pending for
    individual review. Per-row approval.decided events are emitted
    in the same transaction; one summary audit entry binds the
    granted id set by hash."""
    if auth.get("auth_kind") != "tenant":
        raise HTTPException(status_code=403, detail="tenant_key_required")
    tenant_id = auth["tenant_id"]
    result = approvals_service.approve_all_routine(tenant_id, tenant_id)
    rows = result["rows"]
    if rows:
        import hashlib
        from collections import Counter
        ids = sorted(r["approval_id"] for r in rows)
        audit.record(
            tenant_id,
            "approval.grant_all_routine",
            tenant_id,
            {
                "tenant_id": tenant_id,
                "approved": len(rows),
                "operations": dict(Counter(r["operation"] for r in rows)),
                "approval_ids_sha256": hashlib.sha256(
                    "\n".join(ids).encode()).hexdigest(),
                # Full id set when it fits a sane audit entry; larger
                # batches reconstruct from per-row approval.decided
                # events, bound by the hash above.
                "approval_ids": ids if len(ids) <= 1000 else [],
                "approval_ids_truncated": len(ids) > 1000,
                "remaining_pending": result["remaining_pending"],
                "principal": audit.principal(auth),
            },
        )
    return {"approved": result["approved"],
            "remaining_pending": result["remaining_pending"]}


@app.post("/approvals/{approval_id}/approve")
def approve_approval(
    approval_id: str, body: ApprovalDecisionBody, auth=Depends(require_task_auth)
):
    return _decide_approval_route(approval_id, body, auth, True)


@app.post("/approvals/{approval_id}/deny")
def deny_approval(
    approval_id: str, body: ApprovalDecisionBody, auth=Depends(require_task_auth)
):
    return _decide_approval_route(approval_id, body, auth, False)


@app.post("/approvals/{approval_id}/always-allow")
def always_allow_approval(approval_id: str,
                          auth=Depends(require_task_auth)):
    """Create a standing grant from this approval's requester+operation
    and approve the approval itself. Tenant key only: the user
    pre-authorizes future effects, never an agent, never the operator."""
    if auth.get("auth_kind") != "tenant":
        raise HTTPException(status_code=403, detail="tenant_key_required")
    tenant_id = auth["tenant_id"]
    row = approvals_service.get_approval(approval_id, tenant_id=tenant_id)
    if row is None:
        raise HTTPException(status_code=404, detail="not_found")
    if row["status"] != "pending":
        # M1: a denied/granted row must not mint a standing grant.
        raise HTTPException(status_code=409, detail="approval_not_pending")
    try:
        grant = approvals_service.create_standing_grant(
            tenant_id, row["requested_by"], row["operation"],
            created_by=tenant_id)
    except ValueError:
        raise HTTPException(
            status_code=400, detail="operation_not_always_allow_eligible")
    audit.record(tenant_id, "approvals.standing_grant_created",
                 row["operation"], {
                     "approval_id": approval_id,
                     "grant_id": grant["grant_id"],
                     "requested_by": row["requested_by"],
                 })
    try:
        updated = approvals_service.decide_approval(
            tenant_id, approval_id, True, decided_by=tenant_id,
            reason="always-allow")
    except ValueError:
        # M3: decide race (row decided between check and decide): the
        # grant is live and valid; return it with the current row
        # instead of a 500.
        updated = approvals_service.get_approval(
            approval_id, tenant_id=tenant_id) or row
        return {"approval": updated, "grant": grant}
    # M2: canonical approval.grant audit, same shape as the decide
    # route, so always-allow grants are indistinguishable in audit.
    audit.record(tenant_id, "approval.grant", approval_id, {
        "tenant_id": tenant_id,
        "operation": row["operation"],
        "target": row["target"],
        "principal": audit.principal(auth),
        "via": "always-allow",
        "grant_id": grant["grant_id"],
    })
    return {"approval": updated, "grant": grant}


@app.get("/approval-grants")
def list_approval_grants_route(auth=Depends(require_api_key)):
    if auth.get("auth_kind") != "tenant":
        raise HTTPException(status_code=403, detail="tenant_key_required")
    return {"grants": approvals_service.list_standing_grants(
        auth["tenant_id"])}


@app.delete("/approval-grants/{grant_id}")
def revoke_approval_grant_route(grant_id: str,
                                auth=Depends(require_api_key)):
    if auth.get("auth_kind") != "tenant":
        raise HTTPException(status_code=403, detail="tenant_key_required")
    tenant_id = auth["tenant_id"]
    if not approvals_service.revoke_standing_grant(tenant_id, grant_id):
        raise HTTPException(status_code=404, detail="not_found")
    audit.record(tenant_id, "approvals.standing_grant_revoked",
                 grant_id, {"grant_id": grant_id})
    return {"revoked": True}


def _budget_tenant_or_404(tenant_id: str, auth: dict):
    """Cross-tenant id returns 404, never 403 (no existence leak). Operator
    resolves the tenant from the path, never from auth["tenant_id"]."""
    if auth.get("auth_kind") == "operator":
        return tenant_id
    if auth.get("tenant_id") != tenant_id:
        raise HTTPException(status_code=404, detail="not_found")
    return tenant_id


def require_budget_admin(
    tenant_id: str, auth=Depends(require_task_auth),
):
    """PUT /budgets/{id}/limit: tenant admin (this tenant's key) or operator.
    Agent keys cannot set limits. require_task_auth accepts tenant, agent
    and operator keys, so agent keys are rejected here with 403."""
    if auth.get("auth_kind") == "operator":
        # #a132nv: cross-tenant system scope is explicit and audited,
        # never a silent default.
        with tenant_isolation.SystemScope("operator budget access"):
            audit.record(tenant_id, "system_scope.access", tenant_id, {
                "principal": audit.principal(auth),
                "reason": "operator budget access"})
        return auth
    if auth.get("auth_kind") == "agent":
        raise HTTPException(status_code=403, detail="tenant admin credential required")
    if auth.get("tenant_id") != tenant_id:
        raise HTTPException(status_code=404, detail="not_found")
    return auth


@app.get("/budgets/{tenant_id}")
def get_budget(tenant_id: str, auth=Depends(require_api_key)):
    _budget_tenant_or_404(tenant_id, auth)
    return budget_service.get_budget_summary(tenant_id)


@app.put("/budgets/{tenant_id}/limit")
def put_budget_limit(tenant_id: str, body: BudgetLimitBody,
                     auth=Depends(require_budget_admin)):
    # The operator is the platform's human authority and keeps direct
    # access (T10 acceptance: "operator can"). Tenant keys must present a
    # granted, unused approval for "budget.limit.set" on this tenant;
    # without one the operation does not execute.
    if auth.get("auth_kind") != "operator":
        if body.approval_id is None:
            raise HTTPException(status_code=403, detail="approval_required")
        row = approvals_service.get_approval(body.approval_id)
        if row is None or row["tenant_id"] != tenant_id:
            raise HTTPException(status_code=404, detail="not_found")
        if (
            row["operation"] != "budget.limit.set"
            or row["target"] != tenant_id
            or row["status"] != "granted"
            or row["used"]
        ):
            raise HTTPException(status_code=403, detail="approval_required")
        if not approvals_service.consume_approval(body.approval_id):
            raise HTTPException(status_code=403, detail="approval_required")
    try:
        saved = budget_service.set_limit(tenant_id, body.limit_cents)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    audit.record(tenant_id, "budget.limit.set", tenant_id,
                 {"tenant_id": tenant_id, "trace_id": budget_service.new_trace_id(),
                  "principal": audit.principal(auth), "limit_cents": saved["limit_cents"],
                  "approval_id": body.approval_id})
    return {"tenant_id": tenant_id, "limit_cents": saved["limit_cents"],
            "usage_cents": db.get_usage_cents(tenant_id)}


@app.post("/budgets/{tenant_id}/cost")
def post_budget_cost(tenant_id: str, body: BudgetCostBody,
                     auth=Depends(require_budget_admin)):
    trace_id = body.trace_id or budget_service.new_trace_id()
    usage = budget_service.record_cost(
        tenant_id, body.task_id, body.amount_cents, trace_id=trace_id,
    )
    audit.record(tenant_id, "budget.cost.record", tenant_id,
                 {"tenant_id": tenant_id, "task_id": body.task_id,
                  "amount_cents": body.amount_cents,
                  "usage_after_cents": usage, "trace_id": trace_id,
                  "principal": audit.principal(auth)})
    return budget_service.get_budget_summary(tenant_id)


@app.get("/budgets/{tenant_id}/events")
def list_budget_events(tenant_id: str, auth=Depends(require_api_key)):
    _budget_tenant_or_404(tenant_id, auth)
    summary = budget_service.get_budget_summary(tenant_id)
    return {"tenant_id": tenant_id, "usage_cents": summary["usage_cents"],
            "limit_cents": summary["limit_cents"],
            "events": db.list_budget_events(tenant_id)}


# --- Workflow v0.1 (workflow-spec-v0.1) ---


class WorkflowRunIn(BaseModel):
    # The user's one-sentence goal; becomes {user_input} of the template.
    goal: str = Field(min_length=1, max_length=workflow_service.GOAL_MAX_LENGTH)
    # role -> agent_id for every role of the template (no extra roles).
    agents: dict[str, str]
    # Required: a retried create with the same key returns the same run.
    client_idempotency_key: str = Field(pattern=r"^[A-Za-z0-9._:-]{1,128}$")


def _advance_workflow(task):
    """Never turns a task status request into an error: a failure here is
    logged, and the run can be re-driven with POST
    /workflow-runs/{id}/reconcile (idempotent)."""
    try:
        workflow_service.on_task_changed(task)
    except Exception:
        logger.exception("workflow advance failed for task %s", task.get("task_id"))


def _advance_fleet_action_card(approval, reason):
    """Never turns an approval decision into an error: a failure is logged
    and the card is reconciled on the next fleet sweep (the decided
    approval is the durable record)."""
    try:
        if approvals_service.is_action_card(approval):
            fleet_service.on_approval_decided(dict(approval, decision_reason=reason))
    except Exception:
        logger.exception("fleet action card update failed for approval %s",
                         approval.get("approval_id"))


def _advance_workflow_approval(approval):
    try:
        workflow_service.on_approval_decided(approval)
    except Exception:
        logger.exception(
            "workflow advance failed for approval %s", approval.get("approval_id")
        )


@app.get("/workflows")
def list_workflows(auth=Depends(require_api_key)):
    return workflow_service.list_workflows(auth["tenant_id"])


@app.get("/workflows/{workflow_id}")
def get_workflow(workflow_id: str, auth=Depends(require_api_key)):
    workflow = workflow_service.get_workflow(workflow_id, auth["tenant_id"])
    if workflow is None:
        raise HTTPException(status_code=404, detail="workflow not found")
    return workflow


@app.post("/workflows/templates")
def add_workflow_template(body: dict, auth=Depends(require_tenant_auth)):
    """Import/add a user template (one-click install and shared-file import
    are the same route). Bad format is refused whole."""
    try:
        template = workflow_service.add_template(
            auth["tenant_id"], body, created_by=auth["tenant_id"])
    except workflow_service.WorkflowConflict as e:
        raise HTTPException(status_code=409, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    audit.record(auth["tenant_id"], "workflow.template.add", template["id"],
                 {"template_id": template["id"], "name": template["name"],
                  "principal": audit.principal(auth)})
    return template


@app.delete("/workflows/{workflow_id}")
def delete_workflow_template(workflow_id: str, auth=Depends(require_tenant_auth)):
    try:
        deleted = workflow_service.delete_template(auth["tenant_id"], workflow_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if not deleted:
        raise HTTPException(status_code=404, detail="workflow not found")
    audit.record(auth["tenant_id"], "workflow.template.delete", workflow_id,
                 {"template_id": workflow_id, "principal": audit.principal(auth)})
    return {"deleted": workflow_id}


@app.post("/workflows/{workflow_id}/runs")
def create_workflow_run(workflow_id: str, body: WorkflowRunIn,
                        auth=Depends(require_tenant_auth)):
    tenant_id = auth["tenant_id"]
    try:
        run, stored = workflow_service.create_run(
            tenant_id, workflow_id, body.goal, body.agents,
            body.client_idempotency_key, created_by=tenant_id,
        )
    except workflow_service.WorkflowNotFound:
        raise HTTPException(status_code=404, detail="workflow not found")
    except workflow_service.WorkflowConflict as e:
        raise HTTPException(status_code=409, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    audit.record(
        tenant_id,
        "workflow.run.create" if stored else "workflow.run.create.duplicate",
        run["run_id"],
        {"run_id": run["run_id"], "workflow_id": workflow_id,
         "workflow_version": run["workflow_version"], "stored": stored,
         "principal": audit.principal(auth)},
    )
    return {**run, "stored": stored}


@app.get("/workflow-runs")
def list_workflow_runs(auth=Depends(require_api_key)):
    return workflow_service.list_runs(auth["tenant_id"])


@app.get("/workflow-runs/{run_id}")
def get_workflow_run(run_id: str, auth=Depends(require_api_key)):
    run = workflow_service.get_run(run_id, auth["tenant_id"])
    if run is None:
        raise HTTPException(status_code=404, detail="workflow run not found")
    return run


@app.post("/workflow-runs/{run_id}/reconcile")
def reconcile_workflow_run(run_id: str, auth=Depends(require_tenant_auth)):
    if workflow_service.get_run(run_id, auth["tenant_id"]) is None:
        raise HTTPException(status_code=404, detail="workflow run not found")
    workflow_service.advance(run_id)
    return workflow_service.get_run(run_id, auth["tenant_id"])


# --- Group chat v0.1 (docs/group-chat-spec-v0.1.md) ---
#
# Create / list / get / messages / timeline take either key
# (require_api_key): an agent key acts as that member -- it creates chats
# it joins, sees only chats it belongs to, and posts as itself (never
# dispatched to itself). Rename / pin / members / delete / files /
# handoffs stay tenant-key only (require_tenant_auth: agent keys 403).
# The operator key is refused on all of them, like on every non-task
# route. Another tenant's chat id, and a chat an agent is not a member
# of, are 404, never 403. Validation and state errors map as:
# ValueError -> 400, GroupChatNotFound -> 404, GroupChatConflict -> 409,
# BudgetExceeded -> 403 budget_exceeded (X-Trace-Id echoes the pause event).

GROUP_KEY_PATTERN = r"^[A-Za-z0-9._:-]{1,128}$"


class GroupChatIn(BaseModel):
    name: str | None = None
    # No min_length here: an empty member list is the spec's 400, not a 422.
    agent_ids: list[str] = Field(default_factory=list)
    client_idempotency_key: str = Field(pattern=GROUP_KEY_PATTERN)


class GroupChatRenameIn(BaseModel):
    name: str | None = None


class GroupChatMemberIn(BaseModel):
    agent_id: str = Field(min_length=1)


class GroupChatDeleteIn(BaseModel):
    cancel_open_tasks: bool = False


class GroupMessageIn(BaseModel):
    text: str
    mentions: list[str] | None = None
    client_idempotency_key: str = Field(pattern=GROUP_KEY_PATTERN)
    # None = per-recipient default (@mention urgent, plain normal).
    level: str | None = Field(default=None,
                              pattern=r"^(urgent|normal|notice)$")
    approval_id: str | None = None
    # Taskflow step 2: replying to a post that named you settles your
    # named-ack row (ack_kind=reply).
    reply_to: str | None = None


class GroupHandoffIn(BaseModel):
    from_task_id: str = Field(min_length=1)
    to_agent_id: str = Field(min_length=1)
    note: str | None = None
    client_idempotency_key: str = Field(pattern=GROUP_KEY_PATTERN)


def _group_call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except group_chat_service.GroupChatNotFound:
        raise HTTPException(status_code=404, detail="group chat not found")
    except group_chat_service.GroupChatConflict as e:
        raise HTTPException(status_code=409, detail=str(e))
    except budget_service.BudgetExceeded as e:
        raise HTTPException(
            status_code=403, detail="budget_exceeded",
            headers={"X-Trace-Id": e.trace_id or ""},
        )
    except group_chat_service.GroupChatInvalidCursor:
        raise HTTPException(status_code=422, detail="invalid cursor")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/group-chats")
def create_group_chat(body: GroupChatIn, auth=Depends(require_api_key)):
    chat, stored = _group_call(
        group_chat_service.create_chat, auth["tenant_id"], body.name,
        body.agent_ids, body.client_idempotency_key, auth,
    )
    return {**chat, "stored": stored}


@app.get("/group-chats")
def list_group_chats(auth=Depends(require_api_key)):
    return group_chat_service.list_chats(auth["tenant_id"], auth.get("agent_id"))


@app.get("/group-chats/{chat_id}")
def get_group_chat(chat_id: str, auth=Depends(require_api_key)):
    return _group_call(group_chat_service.get_chat, auth["tenant_id"], chat_id,
                       auth.get("agent_id"))


@app.post("/group-chats/{chat_id}/rename")
def rename_group_chat(chat_id: str, body: GroupChatRenameIn,
                      auth=Depends(require_tenant_auth)):
    return _group_call(group_chat_service.rename_chat, auth["tenant_id"], chat_id,
                       body.name, auth)


@app.post("/group-chats/{chat_id}/pin")
def pin_group_chat(chat_id: str, auth=Depends(require_tenant_auth)):
    return _group_call(group_chat_service.set_pinned, auth["tenant_id"], chat_id, True, auth)


@app.post("/group-chats/{chat_id}/unpin")
def unpin_group_chat(chat_id: str, auth=Depends(require_tenant_auth)):
    return _group_call(group_chat_service.set_pinned, auth["tenant_id"], chat_id, False, auth)


@app.post("/group-chats/{chat_id}/members")
def add_group_chat_member(chat_id: str, body: GroupChatMemberIn,
                          auth=Depends(require_tenant_auth)):
    return _group_call(group_chat_service.add_member, auth["tenant_id"], chat_id,
                       body.agent_id, auth)


@app.post("/group-chats/{chat_id}/members/{agent_id}/remove")
def remove_group_chat_member(chat_id: str, agent_id: str,
                             auth=Depends(require_tenant_auth)):
    return _group_call(group_chat_service.remove_member, auth["tenant_id"], chat_id,
                       agent_id, auth)


@app.post("/group-chats/{chat_id}/delete")
def delete_group_chat(chat_id: str, body: GroupChatDeleteIn | None = None,
                      auth=Depends(require_tenant_auth)):
    cancel = bool(body.cancel_open_tasks) if body is not None else False
    return _group_call(group_chat_service.delete_chat, auth["tenant_id"], chat_id,
                       cancel, auth)



def _stored_task_body(task_id, tenant_id):
    """Stored dispatch body text for a task, or None.

    B4-R2: the tasks table has no body column -- the body lives in the
    task.body message (payload text) written with the task. Reading
    get_task(...).get("body") always missed and silently fell back to
    the raw group text, so the woken agent never saw the auto-skill
    block or its danger warning. Tenant is verified so a task id from
    another tenant can never leak its body into a wake prompt.
    """
    task = db.get_task(task_id)
    if not task or task.get("tenant_id") != tenant_id:
        return None
    for msg in db.list_messages(task_id):
        if msg.get("event_type") != "task.body":
            continue
        payload = msg.get("payload")
        text = payload.get("text") if isinstance(payload, dict) else None
        if isinstance(text, str) and text:
            return text
    return None

@app.post("/group-chats/{chat_id}/messages")
def send_group_message(chat_id: str, body: GroupMessageIn,
                       auth=Depends(require_api_key)):
    # Owner decision 2026-12-19: internal messaging never needs
    # human approval, urgent and mentions included.
    allow_urgent = True
    downgrade = None
    consumed_approval = None
    try:
        message, stored = _group_call(
            group_chat_service.send_message, auth["tenant_id"], chat_id,
            body.text, body.mentions, body.client_idempotency_key, auth,
            body.level, allow_urgent, reply_to=body.reply_to,
        )
    except Exception:
        _rest_burn(auth, auth["tenant_id"], "group_send",
                     consumed_approval)
        raise
    if stored:
        # Wake each member the message was actually delivered to; an
        # @mention is its own reason so receivers can prioritize it.
        # A duplicate send (stored=False) wakes nobody again.
        mentions = set(message.get("mentions") or [])
        for delivery in message.get("deliveries") or []:
            if delivery.get("mode") == "skipped":
                continue
            wake_reason = (
                "group_mention" if delivery["agent_id"] in mentions
                else "group_message"
            )
            wake_level = delivery.get("level") or (
                "urgent" if delivery["agent_id"] in mentions else "normal"
            )
            wake_notify.notify(
                auth["tenant_id"], delivery["agent_id"],
                wake_reason,
                task_id=delivery.get("task_id"), group_chat_id=chat_id,
                sender_agent_id=message.get("sender_agent_id"),
                level=wake_level)
            # B4-R2: the invoked agent must see the same skill block +
            # danger warning as the delivered task. Dispatched mode:
            # prompt is the stored task body (same source, no re-search
            # divergence). Appended mode: raw text + injection block.
            if delivery.get("mode") == "dispatched" and delivery.get("task_id"):
                invoke_prompt = _stored_task_body(
                    delivery["task_id"], auth["tenant_id"])
                if invoke_prompt is None:
                    # Never silently wake with the raw text alone: the
                    # skill block + danger warning must still ride.
                    invoke_prompt = body.text + auto_skill.inject(body.text)
            else:
                invoke_prompt = body.text + auto_skill.inject(body.text)
            adapter_service.maybe_auto_invoke(
                auth["tenant_id"], delivery["agent_id"],
                reason=wake_reason,
                prompt=invoke_prompt,
                task_id=delivery.get("task_id"),
                sender_agent_id=message.get("sender_agent_id"),
                context=f"群聊 {chat_id} 消息 (发送者: {message.get('sender_agent_id') or '主人'})",
                level=wake_level,
            )
    result = {**message, "stored": stored}
    if downgrade:
        result.update(downgrade)
    return result


@app.get("/group-chats/{chat_id}/timeline")
def group_chat_timeline(
    chat_id: str,
    limit: int = Query(
        default=group_chat_service.TIMELINE_DEFAULT_LIMIT, ge=1,
        le=group_chat_service.TIMELINE_MAX_LIMIT,
    ),
    before_entry_id: str | None = None,
    auth=Depends(require_api_key),
):
    return _group_call(group_chat_service.timeline, auth["tenant_id"], chat_id, limit,
                       auth.get("agent_id"), before_entry_id)


@app.get("/group-chats/{chat_id}/files")
def group_chat_files(chat_id: str, auth=Depends(require_tenant_auth)):
    return _group_call(group_chat_service.files, auth["tenant_id"], chat_id)


@app.post("/group-chats/{chat_id}/handoffs")
def create_group_handoff(chat_id: str, body: GroupHandoffIn,
                         auth=Depends(require_tenant_auth)):
    return _group_call(
        group_chat_service.handoff, auth["tenant_id"], chat_id, body.from_task_id,
        body.to_agent_id, body.note, body.client_idempotency_key, auth,
    )

class GroupContextOpIn(BaseModel):
    op: str
    text: str | None = None
    expected_version: int | None = None
    client_idempotency_key: str = Field(pattern=GROUP_KEY_PATTERN)


class GroupContextSyncIn(BaseModel):
    # Deliberately untyped: malformed cache state must reach the sync
    # service and fall back to a full sync, not die as a 422 that a
    # client could mistake for "nothing changed".
    known: object = None
    known_manifest_fingerprint: object = None
    known_version: object = None
    known_acl_version: object = None


class GroupCollabAssignmentIn(BaseModel):
    agent_id: str = Field(min_length=1)
    instruction: str | None = None
    # Commander template: six-field card + lease, and the structured
    # action for the guard. Deliberately untyped so malformed shapes
    # reach the service validators (400 with the missing field named)
    # instead of a bare 422.
    card: object = None
    action: object = None


class GroupCollabRunIn(BaseModel):
    mode: str
    goal: str
    participants: list[str] | None = None
    lead_reviewer: str | None = None
    chain: list[str] | None = None
    commander: str | None = None
    assignments: list[GroupCollabAssignmentIn] | None = None
    drafter: str | None = None
    reviewer: str | None = None
    finalizer: str | None = None
    client_idempotency_key: str = Field(pattern=GROUP_KEY_PATTERN)


def _collab_wake(chat_id, goal, dispatched, auth):
    # Wake failures never fail the dispatch/read that already committed
    # (M2): each channel is isolated per dispatched step, so one raising
    # wake cannot 500 the read or starve the remaining steps.
    for d in dispatched:
        try:
            wake_notify.notify(
                auth["tenant_id"], d["agent_id"], "group_collab",
                task_id=d["task_id"], group_chat_id=chat_id,
                sender_agent_id=auth.get("agent_id"), level="normal")
        except Exception:
            logger.exception("collab wake notify failed agent=%s task=%s",
                             d["agent_id"], d["task_id"])
        try:
            adapter_service.maybe_auto_invoke(
                auth["tenant_id"], d["agent_id"], reason="group_collab",
                prompt=goal, task_id=d["task_id"],
                sender_agent_id=auth.get("agent_id"),
                context=f"群聊 {chat_id} 协作任务 ({d['role']})",
                level="normal")
        except Exception:
            logger.exception("collab auto-invoke failed agent=%s task=%s",
                             d["agent_id"], d["task_id"])


@app.get("/group-chats/{chat_id}/shared-context")
def get_group_shared_context(chat_id: str, auth=Depends(require_api_key)):
    return _group_call(group_collab_service.get_shared_context,
                       auth["tenant_id"], chat_id, auth)


@app.post("/group-chats/{chat_id}/shared-context/ops")
def apply_group_context_op(chat_id: str, body: GroupContextOpIn,
                           auth=Depends(require_api_key)):
    view, stored = _group_call(
        group_collab_service.apply_context_op, auth["tenant_id"], chat_id,
        body.op, body.text, body.expected_version,
        body.client_idempotency_key, auth)
    return {**view, "stored": stored}


@app.post("/group-chats/{chat_id}/shared-context/sync")
def sync_group_shared_context(chat_id: str, body: GroupContextSyncIn,
                              auth=Depends(require_api_key)):
    return _group_call(
        group_collab_service.sync_shared_context, auth["tenant_id"], chat_id,
        body.known, body.known_manifest_fingerprint, body.known_version,
        body.known_acl_version, auth)


@app.post("/group-chats/{chat_id}/collab-runs")
def create_group_collab_run(chat_id: str, body: GroupCollabRunIn,
                            auth=Depends(require_api_key)):
    view, stored, dispatched = _group_call(
        group_collab_service.create_run, auth["tenant_id"], chat_id,
        body.mode, body.goal, body.participants, body.lead_reviewer,
        body.chain, body.commander,
        [a.model_dump() for a in body.assignments] if body.assignments else None,
        body.client_idempotency_key, auth,
        drafter=body.drafter, reviewer=body.reviewer,
        finalizer=body.finalizer)
    _collab_wake(chat_id, body.goal, dispatched, auth)
    return {**view, "stored": stored, "newly_dispatched": dispatched}


@app.get("/group-chats/{chat_id}/collab-runs")
def list_group_collab_runs(chat_id: str, auth=Depends(require_api_key)):
    view, wake = _group_call(group_collab_service.list_runs,
                             auth["tenant_id"], chat_id, auth)
    newly = []
    for goal, dispatched in wake:
        _collab_wake(chat_id, goal, dispatched, auth)
        newly.extend(dispatched)
    return {**view, "newly_dispatched": newly}


@app.get("/group-chats/{chat_id}/collab-runs/{run_id}")
def get_group_collab_run(chat_id: str, run_id: str,
                         auth=Depends(require_api_key)):
    view, dispatched = _group_call(
        group_collab_service.get_run, auth["tenant_id"], chat_id, run_id, auth)
    _collab_wake(chat_id, view["goal"], dispatched, auth)
    return {**view, "newly_dispatched": dispatched}


@app.post("/group-chats/{chat_id}/collab-runs/{run_id}/advance")
def advance_group_collab_run(chat_id: str, run_id: str,
                             auth=Depends(require_api_key)):
    view, dispatched = _group_call(
        group_collab_service.get_run, auth["tenant_id"], chat_id, run_id, auth)
    _collab_wake(chat_id, view["goal"], dispatched, auth)
    return {**view, "newly_dispatched": dispatched}


# --- Room ops (app/room_ops.py): needs-you queue, goal strip, [FINAL]
# seal, relay cap/stop, delivery three-state. Additive tables only. ---

class RoomGoalIn(BaseModel):
    goal: str


class RoomFinalIn(BaseModel):
    text: str


class RoomRelayPolicyIn(BaseModel):
    # bool listed first so JSON true stays a bool and the service can
    # reject it (400) instead of pydantic coercing it to a cap of 1.
    # stopped is StrictBool so "yes"/1/"true" are rejected (422)
    # instead of being coerced into a policy change; an explicit
    # null reaches the service, which rejects it the same way.
    # Both fields default to None and the route forwards
    # model_fields_set, so an omitted field keeps its current
    # value (partial update) instead of silently clearing it.
    max_rounds: bool | StrictInt | None = None
    stopped: StrictBool | None = None


@app.get("/needs-you")
def needs_you(limit: int = Query(default=50, ge=1, le=200),
              auth=Depends(require_tenant_auth)):
    return room_ops_service.needs_you(auth["tenant_id"], limit=limit)


@app.post("/group-chats/{chat_id}/goal")
def set_room_goal(chat_id: str, body: RoomGoalIn,
                  auth=Depends(require_api_key)):
    return _group_call(room_ops_service.set_goal, auth["tenant_id"],
                       chat_id, body.goal, auth)


@app.get("/group-chats/{chat_id}/room-strip")
def get_room_strip(chat_id: str, auth=Depends(require_api_key)):
    return _group_call(room_ops_service.room_strip, auth["tenant_id"],
                       chat_id, auth)


@app.post("/group-chats/{chat_id}/final")
def seal_room_final(chat_id: str, body: RoomFinalIn,
                    auth=Depends(require_api_key)):
    view, stored = _group_call(room_ops_service.seal_final,
                               auth["tenant_id"], chat_id, body.text, auth)
    audit.record(auth["tenant_id"], "group.final.seal", chat_id,
                 {"chat_id": chat_id, "stored": stored,
                  "principal": audit.principal(auth)})
    return {**view, "stored": stored}


@app.get("/group-chats/{chat_id}/final")
def get_room_final(chat_id: str, auth=Depends(require_api_key)):
    return _group_call(room_ops_service.get_final, auth["tenant_id"],
                       chat_id, auth)


@app.post("/group-chats/{chat_id}/final/ack")
def ack_room_final(chat_id: str, auth=Depends(require_tenant_auth)):
    view, stored = _group_call(room_ops_service.ack_final,
                               auth["tenant_id"], chat_id, auth)
    return {**view, "stored": stored}


@app.post("/group-chats/{chat_id}/final/unseal")
def unseal_room_final(chat_id: str, auth=Depends(require_tenant_auth)):
    unsealed = _group_call(room_ops_service.unseal_final,
                           auth["tenant_id"], chat_id, auth)
    audit.record(auth["tenant_id"], "group.final.unseal", chat_id,
                 {"chat_id": chat_id, "unsealed": unsealed,
                  "principal": audit.principal(auth)})
    return {"unsealed": unsealed}


@app.get("/group-chats/{chat_id}/final/export")
def export_room_final(chat_id: str, auth=Depends(require_api_key)):
    markdown = _group_call(room_ops_service.export_final_markdown,
                           auth["tenant_id"], chat_id, auth)
    return PlainTextResponse(markdown, media_type="text/markdown")


@app.post("/group-chats/{chat_id}/relay-policy")
def set_room_relay_policy(chat_id: str, body: RoomRelayPolicyIn,
                          auth=Depends(require_tenant_auth)):
    # bool is not a round cap: pydantic would coerce True to 1, so the
    # raw value is re-checked in room_ops -- here the typed field
    # already rejects non-int JSON (422) and the service rejects
    # bool/out-of-range for direct callers. model_fields_set drives
    # the partial update: omitted fields keep their current value.
    return _group_call(room_ops_service.set_relay_policy,
                       auth["tenant_id"], chat_id, body.max_rounds,
                       body.stopped, auth, set(body.model_fields_set))


@app.post("/group-chats/{chat_id}/collab-runs/{run_id}/stop")
def stop_group_collab_run(chat_id: str, run_id: str,
                          auth=Depends(require_tenant_auth)):
    view = _group_call(room_ops_service.stop_run, auth["tenant_id"],
                       chat_id, run_id, auth)
    audit.record(auth["tenant_id"], "group.collab.stop", chat_id,
                 {"chat_id": chat_id, "run_id": run_id,
                  "status": view["status"],
                  "principal": audit.principal(auth)})
    return view


@app.post("/deliveries/{delivery_id}/resend")
def resend_delivery(delivery_id: str, auth=Depends(require_tenant_auth)):
    delivery, stored = room_ops_service.resend_delivery(
        auth["tenant_id"], delivery_id)
    if delivery is None:
        raise HTTPException(status_code=404, detail="delivery not found")
    audit.record(auth["tenant_id"],
                 "delivery.resend" if stored else "delivery.resend.noop",
                 delivery["task_id"],
                 {"delivery_id": delivery_id, "stored": stored,
                  "send_state": delivery["send_state"],
                  "principal": audit.principal(auth)})
    return {"stored": stored, "delivery": delivery}


# --- Shared file library (app/shared_files.py) ---
#
# Tenant-scoped files both sides can use: the app with the tenant key,
# any Active agent with its agent key (require_api_key accepts both).
# Another tenant's file id is 404, never 403. Limits (single file
# 25 MiB, tenant 500 MiB / 1000 files, extension allowlist) are
# enforced here with Chinese errors; bytes live in the Hub data
# directory, metadata in the shared_files table.


def _file_call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except shared_file_service.FileLibraryError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message)


def _require_file_project(auth, project_id):
    """Project materials: project must exist in tenant, agent callers
    must be members, archived projects are read-only for uploads."""
    if not project_id:
        return None
    proj = db.get_project(auth["tenant_id"], project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="project not found")
    agent_id = auth.get("agent_id")
    if agent_id is not None and agent_id not in proj["member_agent_ids"]:
        raise HTTPException(status_code=403,
                            detail="not a member of this project")
    return proj


def _visible_file_row(auth, file_id, for_delete=False):
    """One file row the caller may touch. Project materials keep their
    membership boundary on every sibling path (get/download/delete),
    not only upload/list: a non-member agent (incl. ex-member and
    cross-project) and an orphaned material (project deleted) are a
    404, same as a foreign tenant id, so existence does not leak.
    Archived projects are read-only: delete is 409 for member and
    owner alike. Plain tenant files stay tenant-shared."""
    row = _file_call(shared_file_service.get_file, auth["tenant_id"], file_id)
    project_id = row.get("project_id")
    if project_id:
        proj = db.get_project(auth["tenant_id"], project_id)
        agent_id = auth.get("agent_id")
        if agent_id is not None and (
                not proj or agent_id not in proj["member_agent_ids"]):
            raise HTTPException(
                status_code=404,
                detail="文件不存在或不属于当前租户")
        if for_delete and proj is not None and proj.get("archived"):
            raise HTTPException(
                status_code=409,
                detail="project is archived and read-only; "
                       "unarchive before deleting")
    return row


@app.get("/files")
def list_shared_files(project_id: str = Query(default=""),
                      auth=Depends(require_api_key)):
    """This tenant's files (newest first) + usage + the enforced limits,
    so clients render the real caps instead of hard-coding them.
    ?project_id= narrows to one project's materials."""
    _require_file_project(auth, project_id or None)
    agent_id = auth.get("agent_id")
    result = shared_file_service.list_files(
        auth["tenant_id"], project_id=project_id or None,
        agent_id=agent_id)
    if agent_id is not None and not project_id:
        # Unfiltered list for agents: plain tenant files plus materials
        # of projects the agent currently belongs to -- never other
        # projects' materials. Tenant/owner key sees all.
        member_cache = {}

        def _visible(meta):
            pid = meta.get("project_id")
            if not pid:
                return True
            if pid not in member_cache:
                proj = db.get_project(auth["tenant_id"], pid)
                member_cache[pid] = bool(
                    proj and agent_id in proj["member_agent_ids"])
            return member_cache[pid]

        result = {**result,
                  "files": [f for f in result["files"] if _visible(f)]}
    return result


@app.post("/files", status_code=201)
async def upload_shared_file(request: Request,
                             name: str = Query(default=""),
                             project_id: str = Query(default=""),
                             auth=Depends(require_api_key)):
    """Upload one file as the raw request body; the display name rides
    in ?name= and the declared type in Content-Type. The body streams
    to a temp file in the tenant directory with a hard byte counter --
    an over-limit upload is refused mid-stream (413, Chinese) and the
    temp bytes are removed, so nothing partial ever lands."""
    proj = _require_file_project(auth, project_id or None)
    if proj is not None and proj.get("archived"):
        raise HTTPException(
            status_code=409,
            detail="project is archived and read-only; unarchive before uploading")
    try:
        clean_name = shared_file_service.sanitize_filename(name)
        shared_file_service.check_extension(clean_name)
        declared = request.headers.get("content-length")
        shared_file_service.check_declared_size(
            int(declared) if declared and declared.isdigit() else None)
    except shared_file_service.FileLibraryError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message)
    content_type = shared_file_service.normalize_content_type(
        request.headers.get("content-type"))
    temp_path = shared_file_service.new_upload_temp(auth["tenant_id"])
    size = 0
    digest = hashlib.sha256()
    try:
        with open(temp_path, "wb") as fh:
            async for chunk in request.stream():
                size += len(chunk)
                if size > config.FILE_MAX_BYTES:
                    raise shared_file_service.too_large(size)
                digest.update(chunk)
                fh.write(chunk)
    except shared_file_service.FileLibraryError as exc:
        temp_path.unlink(missing_ok=True)
        raise HTTPException(status_code=exc.status, detail=exc.message)
    except Exception:
        temp_path.unlink(missing_ok=True)
        raise
    # Membership/archived rechecked at finalize: a long upload racing
    # a removal or archive must not land in the project.
    try:
        proj = _require_file_project(auth, project_id or None)
        if proj is not None and proj.get("archived"):
            raise HTTPException(
                status_code=409,
                detail="project is archived and read-only; "
                       "unarchive before uploading")
    except HTTPException:
        temp_path.unlink(missing_ok=True)
        raise
    meta = await run_in_threadpool(
        lambda: _file_call(
            shared_file_service.finalize_upload, auth, clean_name,
            content_type, temp_path, size, digest.hexdigest(),
            project_id=project_id or None))
    audit.record(auth["tenant_id"], "file.upload", meta["file_id"], {
        "tenant_id": auth["tenant_id"],
        "principal": audit.principal(auth),
        "name": meta["name"], "size": meta["size"],
        "content_type": meta["content_type"], "sha256": meta["sha256"],
        "project_id": meta.get("project_id"),
    })
    return meta


class WebMaterialIn(BaseModel):
    url: str = Field(..., min_length=1, max_length=2048)
    title: str = Field(default="", max_length=180)
    project_id: str = Field(default="", max_length=128)


@app.post("/files/url", status_code=201)
def create_web_material(body: WebMaterialIn,
                        auth=Depends(require_api_key)):
    """Add a web page as project material by URL. The Hub stores the
    link only and never fetches it (no SSRF); http/https, no embedded
    credentials, no local/private literal hosts."""
    proj = _require_file_project(auth, body.project_id or None)
    if proj is not None and proj.get("archived"):
        raise HTTPException(
            status_code=409,
            detail="project is archived and read-only; unarchive before uploading")
    meta = _file_call(shared_file_service.create_web_material, auth,
                      body.url, body.title, body.project_id or None)
    audit.record(auth["tenant_id"], "file.url", meta["file_id"], {
        "tenant_id": auth["tenant_id"],
        "principal": audit.principal(auth),
        "name": meta["name"], "project_id": meta.get("project_id"),
        "source_url": (meta.get("source_url") or "").split("?")[0].split("#")[0],
    })
    return meta


@app.get("/files/{file_id}")
def get_shared_file(file_id: str, auth=Depends(require_api_key)):
    return shared_file_service.public(_visible_file_row(auth, file_id))


@app.get("/files/{file_id}/download")
def download_shared_file(file_id: str, auth=Depends(require_api_key)):
    """Download by id only -- the display name never becomes a path.
    Always an attachment served as application/octet-stream with
    nosniff, whatever type was declared at upload."""
    _visible_file_row(auth, file_id)
    row, path = _file_call(
        shared_file_service.download_path, auth["tenant_id"], file_id)
    audit.record(auth["tenant_id"], "file.download", file_id, {
        "tenant_id": auth["tenant_id"],
        "principal": audit.principal(auth),
        "name": row["name"], "size": row["size"],
        "project_id": row.get("project_id"),
    })
    return FileResponse(
        path,
        media_type="application/octet-stream",
        filename=row["name"],
        headers={
            "X-Content-Type-Options": "nosniff",
            "ETag": f'"{row["sha256"]}"',
        },
    )


@app.delete("/files/{file_id}")
def delete_shared_file(file_id: str, auth=Depends(require_api_key)):
    _visible_file_row(auth, file_id, for_delete=True)
    meta = _file_call(
        shared_file_service.delete_file, auth["tenant_id"], file_id)
    audit.record(auth["tenant_id"], "file.delete", file_id, {
        "tenant_id": auth["tenant_id"],
        "principal": audit.principal(auth),
        "name": meta["name"], "size": meta["size"],
        "project_id": meta.get("project_id"),
    })
    return {"deleted": True, "file_id": file_id}


# --- Shared memory library (app/memory_store.py) ---
#
# Three layers (shared / private-default / ephemeral-per-task) with
# isolation hard-coded in the service: an agent reads the shared layer
# plus its own rows, another agent's private row is 404, and every
# agent write touching the shared layer waits as pending for the
# tenant to confirm or reject; effective writes undo in chain order
# from the write journal. The tenant key (the user in the app)
# manages every layer. Writes are signed + audited by
# id/layer/title/status/version/changed-field-names/op only --
# never content. Idempotent confirm/reject repeats change nothing
# and write no duplicate audit row.


def _memory_call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except memory_service.MemoryError_ as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message)


def _memory_audit(auth, action, entry, changed_fields=None):
    detail = {
        "tenant_id": auth["tenant_id"],
        "principal": audit.principal(auth),
        "layer": entry.get("layer"), "title": entry.get("title"),
        "status": entry.get("status"), "version": entry.get("version"),
    }
    if changed_fields:
        detail["changed_fields"] = sorted(changed_fields)
    for key in ("op_id", "undone_op_id"):
        if entry.get(key):
            detail[key] = entry[key]
    audit.record(auth["tenant_id"], action, entry["memory_id"], detail)


@app.get("/memories")
def list_memories(layer: str = Query(default=""),
                  category: str = Query(default=""),
                  q: str = Query(default=""),
                  include_archived: bool = Query(default=False),
                  auth=Depends(require_api_key)):
    return _memory_call(
        memory_service.list_memories, auth,
        layer=layer or None, category=category or None, query=q or None,
        include_archived=include_archived)


@app.post("/memories", status_code=201)
def create_memory(body: dict = Body(...), auth=Depends(require_api_key)):
    entry = _memory_call(memory_service.create, auth, body)
    _memory_audit(auth, "memory.create", entry,
                  changed_fields=[k for k in body if k in (
                      "layer", "category", "title", "content", "source",
                      "important", "task_id", "verified_at",
                      "valid_until")])
    return entry


@app.post("/memories/archive-task")
def archive_task_memories(body: dict = Body(...),
                          auth=Depends(require_api_key)):
    task_id = str(body.get("task_id") or "").strip()
    if not task_id:
        raise HTTPException(status_code=400, detail="task_id 不能为空")
    result = _memory_call(memory_service.archive_task, auth, task_id,
                          destroy=bool(body.get("destroy")))
    audit.record(auth["tenant_id"], "memory.archive_task", task_id, {
        "tenant_id": auth["tenant_id"],
        "principal": audit.principal(auth), **result,
    })
    return result


@app.post("/memories/import")
def import_memories(body: dict = Body(...), auth=Depends(require_api_key)):
    # #a132nv restore/import matrix: the whole package is validated
    # before any write -- any tenant stamp naming another tenant, or
    # an unstamped entry whose memory_id belongs to another tenant,
    # is a unified 404 and nothing lands in the caller's tenant.
    try:
        tenant_isolation.check_import_package(
            tenant_isolation.context_from_auth(auth), body,
            db.memory_owner_tenant)
    except tenant_isolation.TenantIsolationError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.detail)
    result = _memory_call(memory_service.import_memories, auth, body)
    _memory_audit(auth, "memory.import", {
        "memory_id": "", "layer": str(body.get("layer") or "shared"),
        "title": f"import created={result['created']} "
                 f"updated={result['updated']} skipped={result['skipped']}",
        "status": "active", "version": 1})
    return result


@app.get("/memories/export")
def export_memories(layer: str = Query(default=""),
                    auth=Depends(require_api_key)):
    return _memory_call(memory_service.export_memories, auth,
                        layer=layer or None)


@app.get("/memories/{memory_id}")
def get_memory(memory_id: str, auth=Depends(require_api_key)):
    return _memory_call(memory_service.get, auth, memory_id)


@app.patch("/memories/{memory_id}")
def update_memory(memory_id: str, body: dict = Body(...),
                  auth=Depends(require_api_key)):
    entry = _memory_call(memory_service.update, auth, memory_id, body)
    _memory_audit(auth, "memory.update", entry,
                  changed_fields=[k for k in body if k in (
                      "layer", "category", "title", "content", "source",
                      "important", "task_id", "verified_at",
                      "valid_until")])
    return entry


@app.delete("/memories/{memory_id}")
def delete_memory(memory_id: str, auth=Depends(require_api_key)):
    entry = _memory_call(memory_service.get, auth, memory_id)
    result = _memory_call(memory_service.delete, auth, memory_id)
    _memory_audit(auth, "memory.delete", {**entry, **result})
    return result


@app.post("/memories/{memory_id}/confirm")
def confirm_memory(memory_id: str, auth=Depends(require_api_key)):
    entry = _memory_call(memory_service.confirm, auth, memory_id)
    if not entry.get("already_confirmed"):
        _memory_audit(auth, "memory.confirm", entry)
    return entry


@app.post("/memories/{memory_id}/reject")
def reject_memory(memory_id: str, auth=Depends(require_api_key)):
    entry = _memory_call(memory_service.reject, auth, memory_id)
    if not entry.get("already_rejected"):
        _memory_audit(auth, "memory.reject", entry)
    return entry


@app.post("/memories/{memory_id}/undo")
def undo_memory(memory_id: str, body: dict = Body(default={}),
                auth=Depends(require_api_key)):
    op_id = body.get("op_id") if isinstance(body, dict) else None
    if op_id is not None and not isinstance(op_id, str):
        raise HTTPException(status_code=400, detail="op_id 必须是字符串")
    before = _memory_call(memory_service.ops, auth, memory_id)
    result = _memory_call(memory_service.undo, auth, memory_id,
                          op_id=op_id or None)
    # Audit with the restored entry when there is one; undoing a
    # create removes the row, so fall back to the journal trace.
    entry = dict(result)
    if "layer" not in entry:
        last = before["ops"][-1] if before["ops"] else {}
        snap = last.get("after") or last.get("before") or {}
        entry.update({"layer": snap.get("layer"),
                      "title": snap.get("title"),
                      "status": "deleted", "version": snap.get("version")})
    _memory_audit(auth, "memory.undo", entry)
    return result


@app.get("/memories/{memory_id}/ops")
def memory_ops(memory_id: str, auth=Depends(require_api_key)):
    return _memory_call(memory_service.ops, auth, memory_id)


@app.post("/memories/{memory_id}/archive")
def archive_memory(memory_id: str, auth=Depends(require_api_key)):
    entry = _memory_call(memory_service.archive, auth, memory_id)
    _memory_audit(auth, "memory.archive", entry)
    return entry


@app.get("/memories/{memory_id}/revisions")
def memory_revisions(memory_id: str, auth=Depends(require_api_key)):
    return _memory_call(memory_service.revisions, auth, memory_id)


@app.post("/memories/{memory_id}/rollback")
def rollback_memory(memory_id: str, body: dict = Body(...),
                    auth=Depends(require_api_key)):
    version = body.get("version")
    if not isinstance(version, int):
        raise HTTPException(status_code=400, detail="version 必须是整数")
    entry = _memory_call(memory_service.rollback, auth, memory_id, version)
    _memory_audit(auth, "memory.rollback", entry)
    return entry


# Cost ledger + adapter routes live in app/routers/costs.py and
# app/routers/adapters.py (P2 split); included near app creation.


# --- T14 artifacts ---


class CreateArtifactRequest(BaseModel):
    content_type: str = Field(min_length=1)
    total_size: int = Field(ge=0)


class UploadChunkRequest(BaseModel):
    index: int = Field(ge=0)
    sha256: str = Field(min_length=1)
    size: int = Field(ge=0)
    lastChunk: bool = False
    content_type: str = Field(min_length=1)
    # Chunk bytes, base64-encoded (JSON transport; see app/artifacts.py).
    # Empty string is valid: an empty file is uploaded as one zero-byte
    # chunk (index 0, size 0, lastChunk=true).
    data: str


@app.get("/tasks/{task_id}/artifacts")
def list_task_artifacts(task_id: str, auth=Depends(require_api_key)):
    task = _get_task_for_tenant(task_id, auth["tenant_id"])
    return artifact_service.list_artifacts(task)


@app.get("/tasks/{task_id}/artifacts/{artifact_id}")
def read_task_artifact(task_id: str, artifact_id: str,
                       auth=Depends(require_api_key)):
    """Read back a COMPLETED artifact's content (base64).

    Only COMPLETED artifacts are readable: anything still UPLOADING (or
    in a failed terminal state) is 409. Cross-tenant or unknown task /
    artifact is 404, never 403."""
    task = _get_task_for_tenant(task_id, auth["tenant_id"])
    try:
        return artifact_service.read_artifact(task, artifact_id)
    except artifact_service.ArtifactNotFound:
        raise HTTPException(status_code=404, detail="artifact not found")
    except artifact_service.ArtifactNotReady:
        raise HTTPException(status_code=409, detail="artifact is not COMPLETED")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/tasks/{task_id}/artifacts", status_code=201)
def create_task_artifact(task_id: str, body: CreateArtifactRequest,
                         auth=Depends(require_api_key)):
    """Create an artifact: content-type / task_id / total size are bound here
    and cannot change afterwards."""
    task = _get_task_for_tenant(task_id, auth["tenant_id"])
    tenant_id = task["tenant_id"]
    artifact = artifact_service.create_artifact(
        task, body.content_type, body.total_size, task.get("trace_id"))
    audit.record(tenant_id, "artifact.create", artifact["artifact_id"], {
        "task_id": task_id, "tenant_id": tenant_id, "trace_id": task.get("trace_id"),
        "principal": audit.principal(auth),
        "content_type": body.content_type, "total_size": body.total_size,
    })
    return artifact


@app.post("/tasks/{task_id}/artifacts/{artifact_id}/chunks")
def upload_task_artifact_chunk(task_id: str, artifact_id: str,
                               body: UploadChunkRequest,
                               auth=Depends(require_api_key)):
    """Upload one chunk. data is the chunk bytes as base64; index runs from 0
    strictly sequential; each chunk carries its real sha256 hex, size,
    lastChunk and content-type."""
    task = _get_task_for_tenant(task_id, auth["tenant_id"])
    tenant_id = task["tenant_id"]
    try:
        artifact = artifact_service.upload_chunk(
            task, artifact_id, body.index, body.sha256, body.size,
            body.lastChunk, body.content_type, body.data)
    except artifact_service.ArtifactNotFound:
        raise HTTPException(status_code=404, detail="artifact not found")
    except artifact_service.ArtifactTerminal:
        raise HTTPException(status_code=409, detail="artifact is in terminal state")
    except ValueError as exc:
        # On integrity/sequence failure the service already moved the
        # artifact to its terminal state; record the failure event.
        current = db.get_artifact(artifact_id)
        status = current["status"] if current else "UPLOADING"
        audit.record(tenant_id, "artifact.failed", artifact_id, {
            "task_id": task_id, "tenant_id": tenant_id,
            "trace_id": task.get("trace_id"),
            "principal": audit.principal(auth),
            "artifact_status": status, "reason": str(exc),
        })
        raise HTTPException(status_code=400, detail=str(exc))
    audit.record(tenant_id, "artifact.chunk.upload", artifact_id, {
        "task_id": task_id, "tenant_id": tenant_id,
        "trace_id": task.get("trace_id"),
        "principal": audit.principal(auth),
        "index": body.index, "size": body.size, "lastChunk": body.lastChunk,
    })
    return artifact


@app.post("/tasks/{task_id}/artifacts/{artifact_id}/complete")
def complete_task_artifact(task_id: str, artifact_id: str,
                           auth=Depends(require_api_key)):
    """Finalize an artifact: COMPLETED only when the final chunk
    (lastChunk=true) has arrived and the integrity pass succeeds; otherwise
    TRANSFER_FAILED / VALIDATION_FAILED. The task's status is unaffected."""
    task = _get_task_for_tenant(task_id, auth["tenant_id"])
    tenant_id = task["tenant_id"]
    try:
        artifact = artifact_service.complete_artifact(task, artifact_id)
    except artifact_service.ArtifactNotFound:
        raise HTTPException(status_code=404, detail="artifact not found")
    except artifact_service.ArtifactTerminal:
        raise HTTPException(status_code=409, detail="artifact is in terminal state")
    except ValueError as exc:
        current = db.get_artifact(artifact_id)
        status = current["status"] if current else "UPLOADING"
        # Missing lastChunk leaves the status UPLOADING: record the failed
        # attempt, do not move the terminal state.
        audit.record(tenant_id, "artifact.failed", artifact_id, {
            "task_id": task_id, "tenant_id": tenant_id,
            "trace_id": task.get("trace_id"),
            "principal": audit.principal(auth),
            "artifact_status": status, "reason": str(exc),
        })
        raise HTTPException(status_code=400, detail=str(exc))
    audit.record(tenant_id, "artifact.complete", artifact_id, {
        "task_id": task_id, "tenant_id": tenant_id,
        "trace_id": task.get("trace_id"),
        "principal": audit.principal(auth),
        "artifact_status": artifact["status"],
        "total_size": artifact["total_size"],
    })
    return artifact


@app.post("/a2a/push/{task_id}", status_code=202)
def a2a_push_notification(
    task_id: str,
    request: Request,
    body: dict | None = Body(default=None),
):
    """Accept an A2A v1.0.1 TaskPushNotificationConfig push.

    Order (frozen spec):
    1. task missing -> 404, no side effects.
    2. no push config registered -> 400, no side effects; audited manually
       (the global denial handler only auto-audits 401/403/404/409/429).
    3. config tenant_id != task tenant_id -> 404, no side effects.
    4. Authorization header != config scheme/credential -> 401, no side effects.
    5. all pass -> 202 {"accepted": True}, audited as accepted.
    No X-API-Key dependency, no JWS check (a valid native A2A push must
    NOT be rejected for lacking JWS). The body is accepted and ignored.
    """
    task = db.get_task(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="task not found")
    tenant_id = task["tenant_id"]
    trace_id = task.get("trace_id")
    push_config = db.get_push_config(task_id)
    if push_config is None:
        audit.record(
            tenant_id,
            "a2a.push.rejected",
            task_id,
            {
                "task_id": task_id,
                "tenant_id": tenant_id,
                "trace_id": trace_id,
                "principal": "a2a-push:unregistered",
                "reason": "unregistered_push_config",
            },
        )
        raise HTTPException(
            status_code=400, detail="no push config registered for task"
        )
    if push_config["tenant_id"] != tenant_id:
        raise HTTPException(status_code=404, detail="task not found")
    authorization = request.headers.get("Authorization")
    accepted, status_code, reason = a2a_push.decide_push(authorization, push_config)
    if not accepted:
        raise HTTPException(status_code=status_code, detail=reason)
    audit.record(
        tenant_id,
        "a2a.push.accepted",
        task_id,
        {
            "task_id": task_id,
            "tenant_id": tenant_id,
            "trace_id": trace_id,
            "principal": f"a2a-push:{push_config['auth_scheme']}",
            "push_config_url": push_config["url"],
        },
    )
    # #yrqyzz: metadata-only outbox write, independent transaction (legacy
    # issue 2's named exception -- A2A acceptance has no business DB write
    # to ride along with; see app/events.py module docstring). No body, no
    # credential, no push_config_url in the payload, per design §1.3.
    db.insert_hub_event_standalone(
        tenant_id=tenant_id,
        task_id=task_id,
        event_type="task.a2a_push_received",
        envelope=_console_envelope(
            tenant_id=tenant_id,
            task_id=task_id,
            event_type="task.a2a_push_received",
            payload={
                "task_id": task_id,
                "auth_scheme": push_config["auth_scheme"],
                "accepted_at": db.now_iso(),
            },
        ),
    )
    return {"accepted": True}


ALLOWED_JWS_ALGS = ["ES256", "EdDSA"]
JWS_TIME_WINDOW_SECONDS = 300


def _parse_iso_ts(value):
    """Parse an ISO timestamp; a trailing Z becomes +00:00; None on failure."""
    if not value:
        return None
    try:
        text = str(value).strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        dt = datetime.fromisoformat(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        return None


@app.post("/webhooks/platform")
async def webhook_platform(request: Request):
    """Receive a platform webhook: the body is a JWS compact string.

    Checks in order (frozen spec):
      1. JWS compact parse -> 401
      2. alg allowlist exactly ["ES256", "EdDSA"] -> 401
      3. kid required -> 401
      4. kid lookup: unknown / REVOKED / outside valid_from~valid_until -> 401
      5. header alg must equal the key's registered alg -> 401
      6. signature verify -> 401
      7. payload JSON: event_id/task_id/tenant_id/iat present, and payload
         event_id == X-Fleet-Event-Id header -> else 401
      8. |now - iat| <= 300s -> 401
      9. task exists and belongs to payload tenant_id -> else 404 (no
         existence leak, never 403)
     10. already delivered -> 200 {"duplicate": true}
     11. first delivery -> record delivered_events, 202 {"duplicate": false}

    Every attempt is audited as "webhook.attempt" with the event id and
    outcome. No X-API-Key dependency: webhook auth is the JWS itself.
    """
    raw_body = await request.body()
    event_id_header = request.headers.get("X-Fleet-Event-Id")

    # Audit context, filled in as parsing proceeds; the audit lands before
    # any raise/return, so even rejected attempts are recorded.
    kid = None
    payload_event_id = None
    payload_task_id = None
    payload_tenant_id = None
    task_row = None

    def _audit(outcome, reason):
        event_id = event_id_header or payload_event_id
        tenant_for_audit = payload_tenant_id
        if tenant_for_audit is None and task_row is not None:
            tenant_for_audit = task_row.get("tenant_id")
        if tenant_for_audit is None:
            tenant_for_audit = "unknown"
        target = payload_task_id or event_id
        audit.record(
            tenant_for_audit,
            "webhook.attempt",
            target,
            {
                "task_id": payload_task_id,
                "tenant_id": payload_tenant_id,
                "trace_id": task_row.get("trace_id") if task_row else None,
                "event_id": event_id,
                "outcome": outcome,
                "reason": reason,
                "principal": f"webhook:{kid}" if kid else "webhook:unknown",
            },
        )

    def _deny(status_code, reason):
        _audit("rejected", reason)
        raise HTTPException(status_code=status_code, detail=reason)

    # 1. Parse the JWS compact form.
    try:
        jws_text = raw_body.decode("utf-8")
        header, payload_bytes, _signature = jws_lib.parse_compact(jws_text)
    except (ValueError, UnicodeDecodeError):
        _deny(401, "malformed_jws")

    # 2. Alg allowlist (covers none / HS256 / RS256 / missing).
    alg = header.get("alg")
    if alg not in ALLOWED_JWS_ALGS:
        _deny(401, "disallowed_alg")

    # 3. kid required.
    kid = header.get("kid")
    if not kid:
        _deny(401, "missing_kid")

    # 4. Trust store: unknown / revoked (immediate, no grace) / out of window.
    key_row = db.get_webhook_key(kid)
    if key_row is None:
        _deny(401, "unknown_kid")
    if key_row.get("status") == "REVOKED":
        _deny(401, "revoked_kid")
    now_dt = datetime.now(timezone.utc)
    valid_from = _parse_iso_ts(key_row.get("valid_from"))
    valid_until = _parse_iso_ts(key_row.get("valid_until"))
    if (valid_from is not None and now_dt < valid_from) or (
        valid_until is not None and now_dt > valid_until
    ):
        _deny(401, "key_not_valid")

    # 5. The header alg must be the alg the key was registered for
    # (no algorithm confusion: an ES256 header never verifies with an EdDSA key).
    if alg != key_row.get("alg"):
        _deny(401, "alg_mismatch")

    # 6. Signature verify (covers tampered body N2 and tampered signature N3).
    try:
        public_key = jws_lib.public_key_from_jwk(key_row["public_key_jwk"])
        _header, payload_bytes = jws_lib.verify_compact(
            jws_text, public_key, ALLOWED_JWS_ALGS
        )
    except ValueError:
        _deny(401, "bad_signature")

    # 7. Payload JSON + required fields + event id covered by the signature.
    try:
        payload = json.loads(payload_bytes.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        _deny(401, "malformed_jws")
    if not isinstance(payload, dict):
        _deny(401, "malformed_jws")
    payload_event_id = payload.get("event_id")
    payload_task_id = payload.get("task_id")
    payload_tenant_id = payload.get("tenant_id")
    iat = payload.get("iat")
    if not payload_event_id or not payload_task_id or not payload_tenant_id or iat is None:
        _deny(401, "malformed_jws")
    if payload_event_id != event_id_header:
        _deny(401, "event_id_mismatch")

    # 8. Time window |now - iat| <= 300s.
    try:
        iat_int = int(iat)
    except (TypeError, ValueError):
        _deny(401, "expired")
    if abs(time.time() - iat_int) > JWS_TIME_WINDOW_SECONDS:
        _deny(401, "expired")

    # 9. Task must exist and belong to the payload tenant (else 404, no leak).
    task_row = db.get_task(payload_task_id)
    if task_row is None or task_row.get("tenant_id") != payload_tenant_id:
        _deny(404, "unregistered_task")

    # 10. Replay: already delivered -> 200 {"duplicate": true}, no second effect.
    if db.get_delivered_event(payload_event_id) is not None:
        _audit("duplicate", None)
        return JSONResponse(status_code=200, content={"duplicate": True})

    # 11. First delivery: record, then 202 {"duplicate": false}.
    #     A concurrent INSERT OR IGNORE returning False is a replay.
    inserted = db.insert_delivered_event(
        payload_event_id, payload_task_id, payload_tenant_id
    )
    if not inserted:
        _audit("duplicate", None)
        return JSONResponse(status_code=200, content={"duplicate": True})
    _audit("accepted", None)
    return JSONResponse(status_code=202, content={"duplicate": False})


AUDIT_PAGE_MAX = 1000


@app.get("/audit")
def list_audit(
    limit: int = Query(100, ge=1, le=AUDIT_PAGE_MAX),
    auth=Depends(require_api_key),
):
    # T08: audit entries are scoped to the caller's tenant (actor is the
    # tenant id). The chain itself is still verified whole in /audit/verify.
    _flush_denials()  # summaries of closed denial windows show up right away
    # Project-material membership boundary applies to audit too: a
    # non-member agent must not learn a hidden material's id/name/size
    # -- or, via short limit windows and seq gaps, the count/timing of
    # hidden file.* events. The storage query filters before LIMIT
    # and strips chain fields for agent keys; the tenant key still
    # sees the whole log with the chain.
    return audit.list_audit(limit, actor=auth["tenant_id"],
                            agent_id=auth.get("agent_id"))


@app.get("/audit/verify")
def verify_audit(auth=Depends(require_tenant_auth)):
    """Tenant admin view: is the (platform-wide) audit chain intact?

    Only {"ok": bool}. The chain spans every tenant, so counts, sequence
    numbers and hashes would reveal other tenants' activity volume; they are
    on the operator endpoint. Agent keys get 403: each call scans the whole
    log, which an agent must not be able to trigger at will.
    """
    _flush_denials()
    return {"ok": audit.verify_chain()["ok"]}


@app.get("/ops/audit/verify")
def ops_verify_audit(
    after_seq: int = Query(0, ge=0),
    anchor_hash: str | None = None,
    auth=Depends(require_operator_auth),
):
    """Operator view: full result (checked, head_seq, head_hash or
    broken_at_seq). Whole chain by default; for an incremental check pass
    after_seq plus the head_hash kept from an earlier run (never read back
    from the log). Keep checkpoints where the Hub cannot write."""
    _flush_denials()
    try:
        return audit.verify_chain(after_seq=after_seq, anchor_hash=anchor_hash)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/ops/envelope")
def ops_envelope(auth=Depends(require_operator_auth)):
    """#w7fptq B4: envelope counters (dead-letter, unknown
    field/version/event_type, payload soft-cap size buckets for
    stock p99 measurement), operator only."""
    from app.messaging.envelope_schema import counters_snapshot
    return counters_snapshot()


@app.get("/ops/metrics")
def ops_metrics(format: str = Query("prometheus"),
                auth=Depends(require_operator_auth)):
    """#yahj8m O1: operator metrics, dual format (wuse PASS).
    Label whitelist enforced in registry; no tenant/agent/task
    labels. Rendering reads process memory only, no DB query."""
    if format == "json":
        snap = metrics_service.REGISTRY.snapshot()
        snap["checks"] = metrics_service.PROBES.snapshot()
        return snap
    if format != "prometheus":
        raise HTTPException(status_code=400,
                            detail="format=prometheus|json")
    return PlainTextResponse(
        metrics_service.REGISTRY.render_prometheus(),
        media_type="text/plain; version=0.0.4")


@app.get("/ops/traffic")
def ops_traffic(auth=Depends(require_operator_auth)):
    """#jty691 D7/M6: per-route polling traffic counters (operator).
    Counting window = process uptime; restart resets. Removal gate
    for the temporary 64KB/s cap is in docs/06-realtime-and-limits.md.
    """
    return traffic_service.COUNTERS.snapshot()


@app.get("/ops/audit")
def ops_list_audit(
    limit: int = Query(100, ge=1, le=AUDIT_PAGE_MAX),
    actor: str | None = None,
    auth=Depends(require_operator_auth),
):
    """Operator view of the audit log across tenants, newest first. Optional
    actor filter, e.g. sys:unauthenticated for refused unauthenticated
    requests, which no tenant can read."""
    _flush_denials()
    return audit.list_audit(limit, actor=actor)


# --- P0 fleet coordination (octopus.fleet, wired in app/fleet.py) ---
#
# Who may call what (least privilege, same split as the task routes):
# - agent key: acts as itself (its agent_id is its P0 role) on claim,
#   heartbeat, release, deliver, snapshot, failure, Q, action cards, and
#   may review / resolve only what names it;
# - tenant/admin key: acts as the user -- adds tasks, reviews as the user,
#   answers Qs addressed to the user (or the lead when no lead agent is
#   configured), and is the only key that can confirm an action card (via
#   POST /approvals/{id}/approve|deny);
# - operator key: none of these (401 from require_api_key, as elsewhere).
# P0 rule violations are 409 (the request was well-formed, the board's
# state refuses it); unknown ids 404; a lost compare-and-set beyond the
# retries 409.

def _fleet_call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except fleet_service.FleetNotFound as e:
        raise HTTPException(status_code=404, detail=str(e))
    except fleet_service.FleetConflict as e:
        raise HTTPException(status_code=409, detail=str(e))
    except FleetError as e:
        raise HTTPException(status_code=409, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


def _fleet_audit(auth, action, target, detail=None):
    d = {"principal": audit.principal(auth)}
    d.update(detail or {})
    audit.record(auth["tenant_id"], action, target, d)


def _require_fleet_agent(auth):
    if auth.get("agent_id") is None:
        raise HTTPException(status_code=401, detail="agent credential required")


FLEET_ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$"
ATTEMPT_ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}#[0-9]{1,6}$"


class FleetInstructionIn(BaseModel):
    text: str = Field(min_length=1, max_length=8000)
    kind: str = Field(default="original", pattern=r"^(original|relay)$")
    source: str = Field(default="user", max_length=128)


class FleetCriterionIn(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    check: str = Field(min_length=1, max_length=2000)


class FleetNonGoalIn(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    judge: str = Field(min_length=1, max_length=2000)


class FleetTaskIn(BaseModel):
    task_id: str = Field(pattern=FLEET_ID_PATTERN)
    title: str = Field(min_length=1, max_length=500)
    depends_on: list[str] = []
    hub_task_id: str | None = None
    reviewer: str | None = Field(default=None, max_length=128)
    assignee: str | None = Field(default=None, max_length=128)
    acceptance: str = Field(default="", max_length=2000)
    # None (omitted) resolves by sender in _resolve_wake_level:
    # owner/console urgent, agent normal (gap 3, same as TaskIn).
    level: str | None = Field(default=None,
                              pattern=r"^(urgent|normal|notice)$")
    # Six-field card (all-or-none, enforced by Board).
    instruction: FleetInstructionIn | None = None
    deliverables: list[str] = []
    acceptance_criteria: list[FleetCriterionIn] = []
    non_goals: list[FleetNonGoalIn] = []
    priority: int = Field(default=0, ge=-100, le=100)
    blocking_release: bool = False
    unresolved: list[str] = []
    # Taskflow step 1 (N4): "" ordinary | payment | r01. An unmarked
    # card tripping a payment/R-01 keyword is refused (409) until the
    # creator marks it or confirm_category=true confirms ordinary.
    category: str = Field(default="", pattern=r"^(|payment|r01)$")
    confirm_category: bool = False
    approval_id: str | None = None


class FleetClaimIn(BaseModel):
    lease_minutes: int | None = Field(default=None, ge=1, le=240)  # S-F2: 4h lease cap, overflow -> 422 not 500
    expected_version: int | None = Field(default=None, ge=0)
    restatement: str = Field(default="", max_length=2000)
    instruction_version: int | None = Field(default=None, ge=1)


class FleetHeartbeatIn(BaseModel):
    status: str = Field(min_length=1)
    attempt_id: str | None = Field(default=None, pattern=ATTEMPT_ID_PATTERN)
    progress: str = Field(default="", max_length=500)


class FleetReasonIn(BaseModel):
    reason: str = Field(default="", max_length=2000)


class FleetDeliverIn(BaseModel):
    output_ref: str = Field(min_length=1, max_length=2000)
    # Optional self-reported spend in the task receipt (未核,
    # self_reported tier); recorded against the attempt's task.
    cost_cents: int | None = Field(default=None, ge=0, le=10 ** 12)
    tokens_in: int | None = Field(default=None, ge=0, le=10 ** 12)
    tokens_out: int | None = Field(default=None, ge=0, le=10 ** 12)
    model: str = Field(default="", max_length=128)
    head: str = Field(default="", max_length=128)  # conclusion binding


class FleetReviewIn(BaseModel):
    accept: bool
    note: str = Field(default="", max_length=2000)
    head: str | None = Field(default=None, max_length=128)
    instruction_version: int | None = Field(default=None, ge=1)


class FleetAmendIn(BaseModel):
    change: str = Field(min_length=1, max_length=2000)
    impact: str = Field(min_length=1, max_length=2000)
    instruction: FleetInstructionIn | None = None
    deliverables: list[str] | None = None
    acceptance_criteria: list[FleetCriterionIn] | None = None
    non_goals: list[FleetNonGoalIn] | None = None
    unresolved: list[str] | None = None


class FleetHandoffIn(BaseModel):
    to: str = Field(min_length=1, max_length=128)
    note: str = Field(default="", max_length=2000)
    snapshot: "FleetSnapshotIn | None" = None


class FleetTransitionIn(BaseModel):
    target: str = Field(min_length=1, max_length=64)
    reason: str = Field(default="", max_length=2000)


class FleetSnapshotIn(BaseModel):
    goal: str | None = Field(default=None, max_length=2000)
    acceptance: list[str] | None = None
    done: list[str] | None = None
    failed: list[str] | None = None
    decisions: list[str] | None = None
    blocker: str | None = Field(default=None, max_length=500)
    next_steps: list[str] | None = None
    cautions: list[str] | None = None


class FleetFailureIn(BaseModel):
    method: str = Field(min_length=1, max_length=200)
    why: str = Field(default="", max_length=2000)


class FleetQuestionIn(BaseModel):
    attempt_id: str = Field(pattern=ATTEMPT_ID_PATTERN)
    text: str = Field(min_length=1, max_length=2000)
    options: dict[str, str]
    recommendation: str = Field(default="", max_length=200)
    resolver: str = Field(min_length=1, max_length=128)
    reversible: bool
    default_option: str | None = None
    blocked_part: str | None = Field(default=None, max_length=500)
    hand_off_part: bool = False
    release_parent: bool = False


class FleetResolveIn(BaseModel):
    option: str = Field(min_length=1, max_length=200)


class FleetActionCardIn(BaseModel):
    attempt_id: str = Field(pattern=ATTEMPT_ID_PATTERN)
    action: str = Field(min_length=1, max_length=2000)
    kind: str = Field(min_length=1)
    impact: str = Field(default="", max_length=2000)
    if_not_done: str = Field(default="", max_length=2000)
    rollback: str = Field(default="", max_length=2000)


class FleetExecuteIn(BaseModel):
    action: str = Field(min_length=1, max_length=2000)


@app.get("/fleet/board")
def fleet_board(auth=Depends(require_api_key)):
    return fleet_service.board_view(auth["tenant_id"])


# Taskflow step 2 (#zp39yv N5+N6): named-ack ledger + presence.
# Raw dict bodies on purpose: shape validation lives in the
# app.named_acks normalization layer [B9], bad shapes are 422 there.

def _named_call(fn, *args, **kwargs):
    from app import named_acks
    try:
        return fn(*args, **kwargs)
    except named_acks.NamedAckError as e:
        raise HTTPException(status_code=e.status, detail=e.detail)


@app.post("/fleet/named-acks/mirror")
async def fleet_named_ack_mirror(request: Request,
                                 auth=Depends(require_api_key)):
    # Tenant admin or the lead agent only.
    if auth.get("agent_id") is not None and \
            auth["agent_id"] != fleet_service.lead_agent_for(auth["tenant_id"]):
        raise HTTPException(status_code=403, detail="mirror is tenant/lead only")
    from app import named_acks
    payload = await request.json()
    return _named_call(named_acks.mirror, auth["tenant_id"], payload)


@app.post("/fleet/named-acks/{message_ref}/ack")
async def fleet_named_ack(message_ref: str, request: Request,
                          auth=Depends(require_api_key)):
    _require_fleet_agent(auth)
    from app import named_acks
    try:
        payload = await request.json()
    except Exception:
        payload = {}
    if not isinstance(payload, dict):
        raise HTTPException(status_code=422, detail="body must be an object")
    return _named_call(
        named_acks.ack, auth["tenant_id"], auth_agent_id=auth["agent_id"],
        channel=payload.get("channel") or "hub", message_ref=message_ref,
        claimed_agent_id=payload.get("agent_id"))


@app.post("/fleet/named-acks/{message_ref}/void")
async def fleet_named_ack_void(message_ref: str, request: Request,
                               auth=Depends(require_api_key)):
    # Lead/tenant void with a reason; nobody acks for someone else [B4].
    if auth.get("agent_id") is not None and \
            auth["agent_id"] != fleet_service.lead_agent_for(auth["tenant_id"]):
        raise HTTPException(status_code=403, detail="void is tenant/lead only")
    from app import named_acks
    try:
        payload = await request.json()
    except Exception:
        payload = {}
    if not isinstance(payload, dict):
        raise HTTPException(status_code=422, detail="body must be an object")
    actor = auth.get("agent_id") or "user"
    if payload.get("named_for"):
        n = _named_call(named_acks.void_one, auth["tenant_id"],
                        channel=payload.get("channel") or "hub",
                        message_ref=message_ref,
                        named_for=payload["named_for"],
                        reason=payload.get("reason") or "", actor=actor)
    else:
        n = _named_call(named_acks.void_message, auth["tenant_id"],
                        channel=payload.get("channel") or "hub",
                        message_ref=message_ref,
                        reason=payload.get("reason") or "", actor=actor)
    return {"voided": n}


@app.get("/fleet/named-acks")
def fleet_named_acks(state: str | None = None, named_for: str | None = None,
                     auth=Depends(require_api_key)):
    from app import named_acks
    return {"named_acks": _named_call(
        named_acks.list_named, auth["tenant_id"], state=state,
        named_for=named_for, requester=auth.get("agent_id"),
        lead=fleet_service.lead_agent_for(auth["tenant_id"]),
        is_tenant=auth.get("agent_id") is None)}


@app.post("/fleet/presence")
async def fleet_presence(request: Request, auth=Depends(require_api_key)):
    _require_fleet_agent(auth)
    from app import named_acks
    payload = await request.json()
    return _named_call(named_acks.report_presence, auth["tenant_id"],
                       auth_agent_id=auth["agent_id"], payload=payload)


@app.get("/fleet/presence")
def fleet_presence_view(auth=Depends(require_api_key)):
    from app import named_acks
    return named_acks.presence_view(auth["tenant_id"])


@app.post("/fleet/tasks")
def fleet_add_task(body: FleetTaskIn, auth=Depends(require_api_key)):
    # #qsbm6z: an agent key may create a task card and assign it to a
    # same-tenant member (acceptance criteria included); the owner's
    # can_dispatch switch + rate/depth caps gate it exactly like
    # POST /tasks. Tenant key behaviour is unchanged. No-assignee
    # cards are explicitly allowed for agents too: the card enters the
    # open claim pool （待领池）, claimable by any same-tenant member;
    # reviewer == assignee is refused on every creation path
    # (fleet_service.add_task / Board.add_task), and Board.review
    # refuses the holder accepting its own card, so a pool card cannot
    # become self-acceptance. assignee/reviewer are normalized once
    # here (strip + lower) and that normalized form is used for the
    # gate, delivery, wake, audit and the stored card alike.
    assignee = (body.assignee or "").strip().lower() or None
    reviewer = (body.reviewer or "").strip().lower() or None
    if auth.get("agent_id") is not None:
        try:
            orchestration.check_agent_dispatch(
                auth["tenant_id"], auth["agent_id"], assignee)
        except orchestration.DispatchDenied as exc:
            raise HTTPException(status_code=exc.status, detail=exc.detail)
        if assignee:
            row = db.get_agent(assignee, tenant_id=auth["tenant_id"])
            if row is not None and row["status"] != "Active":
                raise HTTPException(
                    status_code=400,
                    detail=f"agent {assignee} is {row['status']}, not Active")
    if assignee:
        # Same server-side can_accept gate as POST /tasks; an assignee
        # role with no agent/profile row is not this gate's business.
        try:
            cost_service.assert_can_accept(auth["tenant_id"], assignee)
        except cost_service.CostError_ as exc:
            raise HTTPException(status_code=exc.status, detail=exc.message)
    wake_level = _resolve_wake_level(body.level, auth.get("agent_id"))
    consumed_approval = None
    try:
        t = _fleet_call(fleet_service.add_task, auth["tenant_id"], auth, body.task_id,
                        body.title, body.depends_on, body.hub_task_id,
                        reviewer=reviewer, assignee=assignee,
                        level=wake_level, acceptance=body.acceptance,
                        instruction=(body.instruction.model_dump()
                                     if body.instruction else None),
                        deliverables=body.deliverables,
                        acceptance_criteria=[c.model_dump()
                                             for c in body.acceptance_criteria],
                        non_goals=[n.model_dump() for n in body.non_goals],
                        priority=body.priority,
                        blocking_release=body.blocking_release,
                        unresolved=body.unresolved,
                        category=body.category,
                        confirm_category=body.confirm_category)
    except Exception:
        _rest_burn(auth, auth["tenant_id"], "fleet_add_task",
                     consumed_approval)
        raise
    if assignee:
        # urgent wakes now, normal batches, notice never pushes; the
        # fleet_dispatch delivery itself is the watch/heartbeat payload.
        wake_notify.notify(auth["tenant_id"], assignee,
                           "task_assigned", task_id=body.task_id,
                           sender_agent_id=auth.get("agent_id"),
                           level=wake_level)
    if auth.get("agent_id") is not None:
        orchestration.record_agent_dispatch(
            auth["tenant_id"], auth["agent_id"], assignee,
            "fleet_card", t.id)
    _fleet_audit(auth, "fleet.task.add", t.id, {
        "hub_task_id": body.hub_task_id,
        "created_by_agent_id": auth.get("agent_id"),
        "assignee": assignee,
        "reviewer": reviewer,
        "acceptance": (body.acceptance or "")[:500],
        "title_summary": body.title[:200],
    })
    return fleet_service.task_view(t, {t.id: body.hub_task_id} if body.hub_task_id else None)


@app.post("/fleet/tasks/{task_id}/claim")
def fleet_claim(task_id: str, body: FleetClaimIn | None = None, auth=Depends(require_api_key)):
    _require_fleet_agent(auth)
    body = body or FleetClaimIn()
    attempt_id = _fleet_call(fleet_service.claim, auth["tenant_id"], auth, task_id,
                             body.lease_minutes, body.expected_version,
                             restatement=body.restatement,
                             instruction_version=body.instruction_version)
    _fleet_audit(auth, "fleet.claim", attempt_id, {"task_id": task_id})
    return {"attempt_id": attempt_id,
            "task": fleet_service.task_view(fleet_service.read_board(auth["tenant_id"]).tasks[task_id])}


class FleetCategoryIn(BaseModel):
    category: str = Field(pattern=r"^(|payment|r01)$")


@app.post("/fleet/tasks/{task_id}/category")
def fleet_set_category(task_id: str, body: FleetCategoryIn,
                       auth=Depends(require_api_key)):
    t = _fleet_call(fleet_service.set_category, auth["tenant_id"], auth,
                    task_id, body.category)
    _fleet_audit(auth, "fleet.category", task_id, {"category": body.category})
    return fleet_service.task_view(t)


@app.post("/fleet/stocktake-categories")
def fleet_stocktake_categories(auth=Depends(require_api_key)):
    # N4 存量处置: tenant admin or the lead agent only.
    if auth.get("agent_id") is not None and \
            auth["agent_id"] != fleet_service.lead_agent_for(auth["tenant_id"]):
        raise HTTPException(status_code=403,
                            detail="stocktake is tenant/lead only")
    result = _fleet_call(fleet_service.stocktake_categories,
                         auth["tenant_id"], auth)
    _fleet_audit(auth, "fleet.stocktake", "board",
                 {"moved": len(result["moved"])})
    return result


@app.post("/fleet/heartbeat")
def fleet_heartbeat(body: FleetHeartbeatIn, auth=Depends(require_api_key)):
    _require_fleet_agent(auth)
    hb = _fleet_call(fleet_service.heartbeat, auth["tenant_id"], auth, body.status,
                     body.attempt_id, body.progress)
    from datetime import datetime as _dt, timezone as _tz
    view = fleet_service.heartbeat_view(hb, _dt.now(_tz.utc))
    # Normal wakes batch to the next heartbeat (merged, still un-ACKed).
    pending = db.watch_deliveries(auth["tenant_id"], auth["agent_id"],
                                  since=0, limit=50)
    view["pending_deliveries"] = pending
    view["pending_count"] = db.count_pending_deliveries(
        auth["tenant_id"], auth["agent_id"])
    view["pending_truncated"] = view["pending_count"] > len(pending)
    view["batched_wakes"] = wake_notify.take_batched(
        auth["tenant_id"], auth["agent_id"])
    return view


@app.post("/fleet/attempts/{attempt_id}/release")
def fleet_release(attempt_id: str, body: FleetReasonIn | None = None, auth=Depends(require_api_key)):
    _require_fleet_agent(auth)
    _fleet_call(fleet_service.release, auth["tenant_id"], auth, attempt_id,
                (body or FleetReasonIn()).reason)
    _fleet_audit(auth, "fleet.release", attempt_id)
    return {"attempt_id": attempt_id, "released": True}


@app.post("/fleet/attempts/{attempt_id}/deliver")
def fleet_deliver(attempt_id: str, body: FleetDeliverIn, auth=Depends(require_api_key)):
    _require_fleet_agent(auth)
    accepted = _fleet_call(fleet_service.deliver, auth["tenant_id"], auth, attempt_id, body.output_ref, head=body.head)
    _fleet_audit(auth, "fleet.deliver", attempt_id, {"in_review": accepted})
    cost_entry = None
    if body.cost_cents is not None and accepted:
        # Stale/invalid delivery never burns quota; a retry of the same
        # attempt folds into the one idempotency-keyed ledger row.
        task_id = attempt_id.rsplit("#", 1)[0]
        cost_entry = _cost_call(
            cost_service.record, auth, {
                "tier": "self_reported", "task_id": task_id,
                "amount_cents": body.cost_cents,
                "tokens_in": body.tokens_in, "tokens_out": body.tokens_out,
                "model": body.model, "note": f"deliver {attempt_id}"},
            idempotency_key=f"deliver:{auth['tenant_id']}:{attempt_id}")
    # Keep the pre-cost response shape {attempt_id, in_review, stale};
    # cost_entry rides along only when a ledger row was recorded.
    view = {"attempt_id": attempt_id, "in_review": accepted,
            "stale": not accepted}
    if cost_entry is not None:
        view["cost_entry"] = cost_entry
    return view


@app.post("/fleet/tasks/{task_id}/review")
def fleet_review(task_id: str, body: FleetReviewIn, auth=Depends(require_api_key)):
    _fleet_call(fleet_service.review, auth["tenant_id"], auth, task_id, body.accept, body.note, head=body.head, instruction_version=body.instruction_version)
    _fleet_audit(auth, "fleet.review", task_id, {"accept": body.accept})
    return fleet_service.task_view(fleet_service.read_board(auth["tenant_id"]).tasks[task_id],
                                   db.list_fleet_task_links(auth["tenant_id"]))


@app.post("/fleet/tasks/{task_id}/complete")
def fleet_complete(task_id: str, body: FleetReasonIn | None = None,
                   auth=Depends(require_api_key)):
    _fleet_call(fleet_service.complete, auth["tenant_id"], auth, task_id,
                (body or FleetReasonIn()).reason)
    _fleet_audit(auth, "fleet.complete", task_id)
    return fleet_service.task_view(fleet_service.read_board(auth["tenant_id"]).tasks[task_id],
                                   db.list_fleet_task_links(auth["tenant_id"]))


@app.post("/fleet/tasks/{task_id}/amend")
def fleet_amend(task_id: str, body: FleetAmendIn, auth=Depends(require_api_key)):
    # No _require_fleet_agent here: the tenant/owner principal may amend
    # too. Authorization is enforced in Board.amend_instruction via
    # role_of(auth) (dispatcher/reviewer/owner only, executor refused,
    # DONE/VOID refused) -- an agent key alone grants nothing.
    fields = {}
    if body.instruction is not None:
        fields["instruction"] = body.instruction.model_dump()
    for k in ("deliverables", "unresolved"):
        if getattr(body, k) is not None:
            fields[k] = getattr(body, k)
    if body.acceptance_criteria is not None:
        fields["acceptance_criteria"] = [c.model_dump() for c in body.acceptance_criteria]
    if body.non_goals is not None:
        fields["non_goals"] = [n.model_dump() for n in body.non_goals]
    _fleet_call(fleet_service.amend_instruction, auth["tenant_id"], auth,
                task_id, body.change, body.impact, **fields)
    _fleet_audit(auth, "fleet.amend", task_id, {"change": body.change[:200]})
    return fleet_service.task_view(fleet_service.read_board(auth["tenant_id"]).tasks[task_id])


@app.get("/fleet/tasks/{task_id}/merge-gate")
def fleet_merge_gate(task_id: str, head: str, instruction_version: int | None = None,
                     auth=Depends(require_api_key)):
    return _fleet_call(fleet_service.merge_gate, auth["tenant_id"], task_id,
                       head, instruction_version)


@app.post("/fleet/tasks/{task_id}/handoff")
def fleet_handoff(task_id: str, body: FleetHandoffIn, auth=Depends(require_api_key)):
    fields = None
    if body.snapshot is not None:
        fields = {k: v for k, v in body.snapshot.model_dump().items() if v is not None}
    _fleet_call(fleet_service.handoff, auth["tenant_id"], auth, task_id,
                body.to, fields, body.note)
    _fleet_audit(auth, "fleet.handoff", task_id, {"to": body.to})
    return fleet_service.task_view(fleet_service.read_board(auth["tenant_id"]).tasks[task_id],
                                   db.list_fleet_task_links(auth["tenant_id"]))


@app.post("/fleet/tasks/{task_id}/transition")
def fleet_transition(task_id: str, body: FleetTransitionIn, auth=Depends(require_api_key)):
    _fleet_call(fleet_service.transition, auth["tenant_id"], auth, task_id,
                body.target, body.reason)
    _fleet_audit(auth, "fleet.transition", task_id, {"target": body.target})
    return fleet_service.task_view(fleet_service.read_board(auth["tenant_id"]).tasks[task_id],
                                   db.list_fleet_task_links(auth["tenant_id"]))


@app.post("/fleet/tasks/{task_id}/return-expired")
def fleet_return_expired(task_id: str, auth=Depends(require_api_key)):
    _require_fleet_agent(auth)
    returned = _fleet_call(fleet_service.return_expired, auth["tenant_id"], auth, task_id)
    _fleet_audit(auth, "fleet.return_expired", task_id, {"returned": returned})
    return {"task_id": task_id, "returned": returned,
            "task": fleet_service.task_view(
                fleet_service.read_board(auth["tenant_id"]).tasks[task_id])}


@app.post("/fleet/attempts/{attempt_id}/snapshot")
def fleet_snapshot(attempt_id: str, body: FleetSnapshotIn, auth=Depends(require_api_key)):
    _require_fleet_agent(auth)
    fields = {k: v for k, v in body.model_dump().items() if v is not None}
    _fleet_call(fleet_service.update_snapshot, auth["tenant_id"], auth, attempt_id, fields)
    task_id = attempt_id.partition("#")[0]
    return fleet_service.task_view(fleet_service.read_board(auth["tenant_id"]).tasks[task_id])


@app.post("/fleet/attempts/{attempt_id}/failure")
def fleet_failure(attempt_id: str, body: FleetFailureIn, auth=Depends(require_api_key)):
    _require_fleet_agent(auth)
    res = _fleet_call(fleet_service.record_failure, auth["tenant_id"], auth, attempt_id,
                      body.method, body.why)
    if res.get("breaker_tripped"):
        _fleet_audit(auth, "fleet.breaker", attempt_id, {"method": body.method})
    return res


@app.post("/fleet/attempts/{attempt_id}/fail")
def fleet_fail(attempt_id: str, body: FleetReasonIn, auth=Depends(require_api_key)):
    _require_fleet_agent(auth)
    res = _fleet_call(fleet_service.fail_attempt, auth["tenant_id"], auth, attempt_id, body.reason)
    _fleet_audit(auth, "fleet.attempt.fail", attempt_id,
                 {"escalated_to": res.get("escalated_to")})
    return res


@app.post("/fleet/questions")
def fleet_raise_question(body: FleetQuestionIn, auth=Depends(require_api_key)):
    _require_fleet_agent(auth)
    res = _fleet_call(fleet_service.raise_question, auth["tenant_id"], auth, body.attempt_id,
                      body.text, body.options, body.recommendation, body.resolver,
                      body.reversible, body.default_option, body.blocked_part,
                      body.hand_off_part, body.release_parent)
    _fleet_audit(auth, "fleet.question", res["question"], {"attempt_id": body.attempt_id})
    return res


@app.post("/fleet/questions/{question_id}/resolve")
def fleet_resolve_question(question_id: str, body: FleetResolveIn, auth=Depends(require_api_key)):
    reopened = _fleet_call(fleet_service.resolve_question, auth["tenant_id"], auth,
                           question_id, body.option)
    _fleet_audit(auth, "fleet.question.resolve", question_id, {"option": body.option})
    return {"question_id": question_id, "option": body.option, "reopened": reopened}


@app.post("/fleet/action-cards")
def fleet_propose_action(body: FleetActionCardIn, auth=Depends(require_api_key)):
    _require_fleet_agent(auth)
    card_id, approval = _fleet_call(fleet_service.propose_action, auth["tenant_id"], auth,
                                    body.attempt_id, body.action, body.kind, body.impact,
                                    body.if_not_done, body.rollback)
    _fleet_audit(auth, "fleet.action_card", card_id,
                 {"approval_id": approval["approval_id"] if approval else None, "kind": body.kind})
    return {"card_id": card_id, "approval": approval}


@app.post("/fleet/action-cards/{card_id}/execute")
def fleet_execute_action(card_id: str, body: FleetExecuteIn, auth=Depends(require_api_key)):
    _require_fleet_agent(auth)
    card = _fleet_call(fleet_service.execute_action, auth["tenant_id"], auth, card_id, body.action)
    _fleet_audit(auth, "fleet.action_card.execute", card_id, {"action": body.action})
    return {"card_id": card.id, "status": card.status.value}


@app.get("/fleet/wakes")
def fleet_wakes(
    since: int | None = Query(default=None, ge=0, le=9223372036854775807),
    limit: int = Query(default=100, ge=1, le=500),
    auth=Depends(require_api_key),
):
    """P0 wake discipline: an agent reads ONLY the fleet.wake rows addressed
    to itself (one of the five wake reasons, already filtered by
    wake.should_wake when written). Same outbox and cursor as GET /events
    (tenant_seq), so a client can keep one cursor for both. has_more is
    true when the page scanned `limit` outbox rows; continue from
    latest_seq."""
    _require_fleet_agent(auth)
    role = fleet_service.role_of(auth)
    rows = db.list_hub_events_after(since or 0, tenant_id=auth["tenant_id"], limit=limit + 1)
    has_more = len(rows) > limit
    rows = rows[:limit]
    wakes = []
    for r in rows:
        if r["event_type"] != "fleet.wake":
            continue
        env = mcp_policy.clean_surrogates_deep(
            loads_stored_json(r["envelope_json"],
                    {"_unparseable_envelope": True}))
        if env.get("recipient_agent_id") != role:
            continue
        wakes.append({"seq": r["tenant_seq"], "envelope": env})
    return {
        "wakes": wakes,
        "latest_seq": rows[-1]["tenant_seq"] if rows else (since or 0),
        "has_more": has_more,
    }


@app.post("/fleet/sweep")
def fleet_sweep(auth=Depends(require_tenant_auth)):
    return _fleet_call(fleet_service.sweep_tenant, auth["tenant_id"])

from app import oauth_mcp as _oauth_mcp_mod
from app import pwa as _pwa_mod
from app import remote_mcp as _remote_mcp_mod
from app import runners as _runners_mod

app.include_router(_pwa_mod.router)
app.include_router(_runners_mod.router)
app.include_router(_oauth_mcp_mod.router)
app.include_router(_remote_mcp_mod.router)

# --- P3 GitHub native linkage (app/github_link.py, docs/github-link.md) ---
# Webhook auth is GitHub's HMAC (X-Hub-Signature-256, env secret), not an
# API key. Locks/PR-links take the usual tenant/agent keys.

class GithubLockIn(BaseModel):
    repo: str = Field(min_length=3, max_length=200)
    branch: str = Field(default="", max_length=200)
    paths: list[str] = []
    note: str = Field(default="", max_length=500)
    ttl_minutes: int | None = Field(default=None, ge=1, le=24 * 60)


class GithubPrLinkIn(BaseModel):
    repo: str = Field(min_length=3, max_length=200)
    pr_number: int = Field(ge=1)
    fleet_task_id: str | None = Field(default=None, max_length=128)
    agent_id: str | None = Field(default=None, max_length=128)
    branch: str = Field(default="", max_length=200)


def _github_call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except github_service.GithubLinkError as e:
        raise HTTPException(status_code=e.status, detail=e.detail)


@app.post("/webhooks/github")
async def webhook_github(request: Request):
    """GitHub webhook: pull_request / issue_comment / check_run land in
    the configured group-chat timeline + task ledger; CI failure @s the
    responsible agent; a merged PR closes its linked in-review fleet
    task through the review gate. Signature first, idempotent on the
    delivery id, fail-closed when no secret is configured."""
    secret = github_service.webhook_secret()
    if not secret:
        raise HTTPException(status_code=503,
                            detail="github webhook not configured")
    raw_body = await request.body()
    if not github_service.verify_signature(
            secret, raw_body, request.headers.get("X-Hub-Signature-256")):
        audit.record(github_service.tenant_id(), "github.webhook.rejected",
                     request.headers.get("X-GitHub-Delivery") or "unknown",
                     {"reason": "bad_signature",
                      "principal": {"kind": "webhook", "agent_id": None}})
        raise HTTPException(status_code=401, detail="bad_signature")
    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise HTTPException(status_code=400, detail="malformed_json")
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="malformed_json")
    delivery_id = request.headers.get("X-GitHub-Delivery") or (
        "gh-" + hashlib.sha256(raw_body).hexdigest()[:32])
    event_type = request.headers.get("X-GitHub-Event") or ""
    result = await run_in_threadpool(
        github_service.handle_event, delivery_id, event_type, payload)
    return JSONResponse(status_code=200 if result.get("duplicate") else 202,
                        content=result)


@app.post("/github/locks")
def github_register_lock(body: GithubLockIn,
                         auth=Depends(require_api_key)):
    """Register my repo+branch+paths edit lock; overlapping live locks
    of other agents come back as conflicts (warn, never block). Agent
    keys lock as themselves; the tenant key must name no agent -- it
    locks as 'console' only for owner-side scripts."""
    agent_id = auth.get("agent_id") or "console"
    lock, conflicts = _github_call(
        github_service.register_lock, auth["tenant_id"], agent_id,
        body.repo, body.branch, body.paths, body.note, body.ttl_minutes)
    return {"lock": lock, "conflicts": conflicts,
            "conflict_warning": (
                "已有其他成员在改同一仓库/分支/路径, 先协调再动手"
                if conflicts else None)}


@app.get("/github/locks")
def github_list_locks(repo: str | None = None,
                      auth=Depends(require_api_key)):
    return {"locks": github_service.list_locks(auth["tenant_id"], repo=repo)}


@app.post("/github/locks/{lock_id}/release")
def github_release_lock(lock_id: str, auth=Depends(require_api_key)):
    lock = github_service.release_lock(
        auth["tenant_id"], lock_id, agent_id=auth.get("agent_id"))
    if lock is None:
        raise HTTPException(status_code=404, detail="lock not found")
    return {"lock": lock}


@app.post("/github/pr-links")
def github_link_pr(body: GithubPrLinkIn, auth=Depends(require_api_key)):
    """Link a PR to its fleet task / responsible agent so webhook
    events route and a merge can close the task."""
    link = _github_call(
        github_service.link_pr, auth["tenant_id"], body.repo,
        body.pr_number, body.fleet_task_id,
        body.agent_id or auth.get("agent_id"), body.branch)
    return {"link": link}

from app import blackboard as _blackboard_mod

app.include_router(_blackboard_mod.router)
from app import projects as _projects_mod
app.include_router(_projects_mod.router)

# P1 #szsi4m: install security headers outermost, after all routes
# and middleware are registered (see app/security_headers.py).
_security_headers.install_security_headers(app)
