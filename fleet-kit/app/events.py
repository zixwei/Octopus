"""Module - Realtime event stream (Hub -> primary client), Stage 1 #yrqyzz.

WHITEPAPER v1.1 §6.1-§6.3, §7.3, §9.2. Hub-side half of the push feature:
an outbox-backed SSE fan-out of the event catalog (design.md §1.3) to
subscribed tenant clients over GET /events/stream, plus a REST catch-up
endpoint GET /events. Client-side work (events.js, EventStream, removing
polling) is Stage 2 and is not part of this module.

No new dependencies: this uses only fastapi/starlette (StreamingResponse,
used from app/main.py) and the standard library. Single uvicorn worker
(see start_hub.py), so the in-process `registry` below is the single
source of subscription state; see app/messaging/bus.py's module docstring
for the Valkey-backed bus this would be rebuilt on if the Hub ever grows
multiple workers -- an acknowledged future extension point, not handled
here (design §2.6).

hub_events (app/storage) is the single source of truth for events, written
in the SAME SQLite transaction as the business write that caused them
(insert_hub_event is called from inside each mutator's own `with
connect()` block). This module never writes hub_events itself; it only
reads it (for replay) and tails it (for live fan-out).
"""
import asyncio
import json
import logging

from starlette.concurrency import run_in_threadpool

from app import outbox
from app import storage as db
from app.messaging import clean_surrogates_deep, loads_stored_json

logger = logging.getLogger(__name__)

_unknown_version_skipped = 0
_forwarder = {"last_seen_seq": 0, "last_poll_at": None,
              "last_error": None}


def unknown_version_skipped_count() -> int:
    """#ppdhtn: read-side unknown schema_version rows skipped+warned."""
    return _unknown_version_skipped


def _count_message_envelope(envelope) -> bool:
    """#w7fptq B4: message-shaped envelopes go through read_envelope
    (dead-letter counted + skipped); outbox new-format payloads are
    a different shape and pass through existing version logic."""
    if not isinstance(envelope, dict):
        return False
    if not ("message_id" in envelope and "payload" in envelope
            and "event_type" in envelope):
        return False
    from app.messaging.envelope_schema import read_envelope
    _env, status = read_envelope(envelope)
    return status == "dead_letter"


def forwarder_status() -> dict:
    """#yahj8m B1: live forwarder state for outbox/sse probes."""
    import time as _time
    last = _forwarder["last_poll_at"]
    return {
        "last_seen_seq": _forwarder["last_seen_seq"],
        "last_poll_age_seconds":
            None if last is None else max(0.0, _time.time() - last),
        "last_error": _forwarder["last_error"],
        "subscribers": registry.count(),
    }


def _skip_unknown_version(envelope, tenant_seq) -> bool:
    global _unknown_version_skipped
    if outbox.envelope_version_known(envelope):
        return False
    _unknown_version_skipped += 1
    logger.warning(
        "skipping hub_event tenant_seq=%s unknown schema_version=%r",
        tenant_seq, envelope.get("schema_version") if isinstance(envelope, dict) else None)
    return True

HEARTBEAT_INTERVAL_SECONDS = 15  # #ppdhtn design v2.3: 15s
FORWARDER_POLL_INTERVAL_SECONDS = 0.1
FORWARDER_IDLE_BACKOFF_SECONDS = 0.25
REPLAY_LIMIT = 500
QUEUE_MAXSIZE = 100


def sse_frame(event_type: str, data: dict, event_id=None) -> bytes:
    """Encode one SSE frame. `event_id`, when given, becomes the `id:`
    line, so a replayed frame advances the client's reconnect cursor the
    same way a live frame does (design §2.5 step 3: "带正常 id: 行")."""
    lines = []
    if event_id is not None:
        lines.append(f"id: {event_id}")
    lines.append(f"event: {event_type}")
    lines.append(f"data: {json.dumps(data)}")
    return ("\n".join(lines) + "\n\n").encode("utf-8")


def heartbeat_frame() -> bytes:
    """A comment line, not an event (design §1.1: "心跳是注释行, 不触发
    UI 动效"). Sent every HEARTBEAT_INTERVAL_SECONDS while idle."""
    return b": ping\n\n"


def parse_tasks_param(tasks_param):
    """`?tasks=a,b,c` -> {"a","b","c"}; empty/missing -> None, meaning
    "no filter" (the tenant's whole stream, design §1.2)."""
    if not tasks_param:
        return None
    ids = {t for t in tasks_param.split(",") if t}
    return ids or None


class Subscriber:
    """One live GET /events/stream connection. tasks=None means "the
    tenant's whole stream" (no filter)."""

    __slots__ = ("tenant_id", "tasks", "queue", "disconnected")

    def __init__(self, tenant_id, tasks):
        self.tenant_id = tenant_id
        self.tasks = tasks
        self.queue = asyncio.Queue(maxsize=QUEUE_MAXSIZE)
        self.disconnected = False

    def wants(self, task_id) -> bool:
        return self.tasks is None or task_id in self.tasks


class Registry:
    """Process-local subscriber registry: tenant_id -> set[Subscriber].
    Connection state, inherently per-process; the sole persisted fact
    about events remains hub_events (design §2.6)."""

    def __init__(self):
        self._by_tenant = {}

    def add(self, sub: "Subscriber"):
        self._by_tenant.setdefault(sub.tenant_id, set()).add(sub)

    def remove(self, sub: "Subscriber"):
        subs = self._by_tenant.get(sub.tenant_id)
        if subs is not None:
            subs.discard(sub)
            if not subs:
                self._by_tenant.pop(sub.tenant_id, None)

    def subscribers_for(self, tenant_id):
        return list(self._by_tenant.get(tenant_id, ()))

    def count(self) -> int:
        return sum(len(v) for v in self._by_tenant.values())


registry = Registry()


async def _publish_to_subscribers(tenant_id, task_id, seq, event_type, envelope):
    """Called by the forwarder once per new hub_events row. `event_type`
    is the row's outbox type (e.g. "task.message"), NOT the envelope's
    inner type: for a message the envelope keeps its own event_type
    ("note", "reply", ...) so `data` stays field-identical to what
    GET /messages returns (design A6), while the SSE `event:` line must
    carry the outbox type so clients can dispatch on it -- and so live
    fan-out agrees with the replay path, which already uses
    row["event_type"]. A full queue disconnects that subscriber instead
    of blocking the forwarder or growing without bound (design §2.6:
    "慢消费者不得 OOM 服务端; 宁可断开重连"); the client reconnects
    and catches up with `since`."""
    from app import observability as audit

    for sub in registry.subscribers_for(tenant_id):
        if sub.disconnected or not sub.wants(task_id):
            continue
        try:
            sub.queue.put_nowait((seq, event_type, envelope))
        except asyncio.QueueFull:
            sub.disconnected = True
            audit.record(
                tenant_id,
                "stream.backpressure_disconnect",
                task_id,
                {"tenant_id": tenant_id, "task_id": task_id, "queued_seq": seq},
            )


async def forwarder_loop():
    """Background task (started from app/main.py's startup hook): tails
    hub_events by seq and fans new rows out to live subscribers. Single
    uvicorn worker (design §2.6), so this in-process loop is the whole
    forwarder -- no cross-process bus needed yet.

    The tail cursor is the INTERNAL global seq (never exposed); what
    subscribers receive is each row's tenant_seq, the client-facing
    cursor (Codex P2, PR #49: global seq gaps would leak other tenants'
    activity through a tenant's own event IDs).

    Transient storage errors must not kill the loop (Codex P2, PR #49):
    a SQLite lock outlasting connect()'s timeout used to exit this task
    with nothing restarting it, leaving live streams heartbeating but
    event-starved until the Hub restarted. Each poll iteration is
    guarded: log, back off briefly, and retry from the same cursor.
    Re-delivery on retry is within the at-least-once contract
    (whitepaper §6.3); receivers dedup by idempotency_key. Only
    cancellation (shutdown) exits the loop."""
    # #tm1ktj: pooled borrow can wait under contention; never block
    # the event loop on it (same pattern as fleet.sweep_loop).
    last_seen_seq = await run_in_threadpool(db.get_max_hub_event_seq)
    _forwarder["last_seen_seq"] = last_seen_seq
    while True:
        try:
            rows = await run_in_threadpool(
                db.list_hub_events_after, last_seen_seq, limit=REPLAY_LIMIT)
            import time as _time
            _forwarder["last_poll_at"] = _time.time()
            _forwarder["last_error"] = None
            if not rows:
                await asyncio.sleep(FORWARDER_IDLE_BACKOFF_SECONDS)
                continue
            for row in rows:
                envelope = clean_surrogates_deep(loads_stored_json(
                    row["envelope_json"],
                    {"_unparseable_envelope": True}))
                if _count_message_envelope(envelope):
                    last_seen_seq = row["seq"]
                    continue
                if _skip_unknown_version(envelope, row["tenant_seq"]):
                    last_seen_seq = row["seq"]
                    _forwarder["last_seen_seq"] = last_seen_seq
                    continue
                await _publish_to_subscribers(
                    row["tenant_id"], row["task_id"], row["tenant_seq"],
                    row["event_type"], envelope,
                )
                last_seen_seq = row["seq"]
                _forwarder["last_seen_seq"] = last_seen_seq
            await asyncio.sleep(FORWARDER_POLL_INTERVAL_SECONDS)
        except Exception as exc:  # noqa: BLE001 -- transient failure; keep the forwarder alive
            _forwarder["last_error"] = type(exc).__name__
            logger.warning("forwarder poll failed (%s); retrying", exc)
            await asyncio.sleep(FORWARDER_IDLE_BACKOFF_SECONDS)


def replay_rows(tenant_id, since_seq, tasks):
    """hub_events rows for this tenant with seq > since_seq, oldest first,
    capped at REPLAY_LIMIT+1 (the +1 lets the caller detect overflow
    without a second COUNT query). When `tasks` is set, the replay query
    carries the same filter as live fan-out (legacy issue 5: replay must
    never be able to deliver what live forwarding would withhold)."""
    return db.list_hub_events_after(
        since_seq, tenant_id=tenant_id, tasks=tasks, limit=REPLAY_LIMIT + 1
    )


async def stream_response_body(tenant_id, since_seq, tasks, session_check=None):
    """Generator consumed by the StreamingResponse in app/main.py.

    - since_seq is None: no replay at all (design §2.5 step 5: a first
      connection gets no history, only live events).
    - since_seq is set: replay from hub_events first (design §2.5 steps
      2-4); if the window is exceeded (>REPLAY_LIMIT rows available) or
      since_seq is older than the retention window, emit `resync` instead
      of partial replay and let the client fall back to a full REST
      refresh.
    The live Subscriber is registered BEFORE any replay row is yielded
    (Codex P2, PR #49): yielding suspends this generator, and an event
    the forwarder processes during replay used to be lost -- absent from
    the finished replay and never queued, because no subscriber existed
    yet. Now it lands in the queue and is delivered after replay,
    deduped by seq against the watermark below. Live events at or below
    the watermark were already delivered by replay (or are covered by
    the resync frame's full refresh) and are skipped, never doubled.
    Either way, once replay (if any) is done, the generator streams
    from its queue, interleaving periodic heartbeats so a silent
    connection is provably still open.
    """
    # Register first (see docstring): the queue must exist before the
    # first replay yield suspends this generator.
    if session_check is not None and not session_check():
        return
    sub = Subscriber(tenant_id, tasks)
    registry.add(sub)
    # Watermark for live-queue dedup: seqs at or below it are already
    # covered (replay rows, or the resync frame's full refresh).
    watermark = since_seq or 0
    try:
        if since_seq is not None:
            rows = replay_rows(tenant_id, since_seq, tasks)
            overflowed = len(rows) > REPLAY_LIMIT
            if overflowed or db.hub_event_seq_is_outside_retention(tenant_id, since_seq):
                latest = db.get_max_hub_event_seq(tenant_id=tenant_id)
                watermark = latest or 0
                yield sse_frame(
                    "resync", {"reason": "resync_required",
                               "resync_required": True,
                               "latest_seq": latest}
                )
            else:
                for row in rows:
                    if session_check is not None and not session_check():
                        return
                    envelope = clean_surrogates_deep(loads_stored_json(
                    row["envelope_json"],
                    {"_unparseable_envelope": True}))
                    # Watermark advances past skipped unknown-version
                    # rows too (#ppdhtn v2.5): never blocked by them.
                    watermark = row["tenant_seq"]
                    if _skip_unknown_version(envelope, row["tenant_seq"]):
                        continue
                    yield sse_frame(row["event_type"], envelope, event_id=row["tenant_seq"])

        while True:
            try:
                seq, event_type, envelope = await asyncio.wait_for(
                    sub.queue.get(), timeout=HEARTBEAT_INTERVAL_SECONDS
                )
            except asyncio.TimeoutError:
                # P2: verify session epoch/expiry before each heartbeat;
                # revoked/expired/emergency sessions close within 15s.
                if session_check is not None and not session_check():
                    break
                yield heartbeat_frame()
                continue
            if sub.disconnected:
                break
            if seq <= watermark:
                continue
            if session_check is not None and not session_check():
                break
            yield sse_frame(event_type, envelope, event_id=seq)
    finally:
        registry.remove(sub)
