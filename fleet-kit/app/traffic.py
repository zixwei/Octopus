"""Hub traffic root-cause fix (card #jty691, design D1-D7 + M1-M8).

Polling traffic = frequency x full body. gzip/pagination/long-poll
already existed; this module adds, for the polling GET routes
(seven exact routes plus the /tasks/{id}/messages pattern):
conditional requests (weak ETag / 304), a per-credential token
bucket for non-304 responses, and per-route traffic counters.

Accounting (M4/M8): desktop fallback polls 6 pages every 5s =
72 req/min/machine worst case, all sharing one tenant key, so the
original 120/min would break at 2 machines. Default bucket is
600/min per credential (capacity 600, refill 10/s): 8 desktops of
one tenant fit; one agent polling /deliveries/mine every 5s is
12/min, so 120/min per agent was 10x headroom and 600 is the
shared-credential equivalent. 304 responses do not consume the
bucket (counted separately); /deliveries/watch, /events/stream and
heartbeat are not in the route set and are exempt. Bucket keys are
sha256 hashes of the credential, never the credential itself.
Counters and buckets are per-process: multi-worker deployments get
per-process limits and counts (documented, M4/M6); the Hub runs a
single api process today. Frequency per route was NOT measured
before this change (M8): /ops/traffic counts first, thresholds for
removing the temporary 64KB/s cap are set from that data (M6 gate
in docs). ETag saves bandwidth, not server DB/CPU (still computed
after auth filtering, before gzip, M1).
"""
from __future__ import annotations

import base64
import gzip
import hashlib
import json
import math
import os
import re
import threading
import time
from datetime import datetime, timedelta, timezone

POLLING_ROUTES = frozenset({
    "/tasks", "/deliveries/mine", "/agents", "/fleet/board",
    "/group-chats", "/approvals", "/bootstrap",
})

# Caller classes for split accounting (2026-12-26 INM0 root cause):
# counters aggregated every credential, so fleet script pollers
# that never send If-None-Match drowned the desktop 304 rate and
# the 304>=50% gate was unmeasurable. Fixed enum only: header
# presence maps to a class, the header value itself (version
# string) is never recorded, so cardinality stays bounded.
CALLER_CLASSES = ("desktop", "script", "anonymous")


def caller_class(headers_in: dict) -> str:
    """desktop = app client (self-reports client version);
    script = credentialed non-app caller; anonymous = neither."""
    if (headers_in.get("x-octopus-client-version") or "").strip():
        return "desktop"
    if (headers_in.get("x-api-key")
            or headers_in.get("authorization")):
        return "script"
    return "anonymous"

# Pattern polling route: one task's message list. The id segment
# is any single non-empty segment (URL-decoded by the server
# before routing, so an encoded slash cannot smuggle a second
# segment past this check); deeper paths (receipt etc.) and the
# bare /tasks/{id} read are not polling routes.
_TASK_MESSAGES_RE = re.compile(r"^/tasks/[^/]+/messages$")


def is_polling_route(path: str) -> bool:
    """Exact polling routes plus /tasks/{id}/messages."""
    return path in POLLING_ROUTES or bool(
        _TASK_MESSAGES_RE.match(path))

# M1: volatile fields excluded from the ETag identity body, at any
# nesting depth. Anything time-derived that changes without a data
# change belongs here; enumerating beats ETags that never match.
VOLATILE_KEYS = frozenset({
    "last_seen", "last_seen_at", "heartbeat_at", "now", "server_time",
    "uptime", "uptime_seconds", "age_seconds", "seconds_ago",
    "lease_remaining_seconds", "remaining_seconds", "expires_in",
    "retry_after", "generated_at", "checked_at",
    "duration_ms", "elapsed_ms", "latency_ms",
    "request_id", "trace_id",
})


def _canonical(obj):
    if isinstance(obj, dict):
        return {k: _canonical(v) for k, v in sorted(obj.items())
                if k not in VOLATILE_KEYS}
    if isinstance(obj, list):
        return [_canonical(v) for v in obj]
    return obj


def etag_for_body(body: bytes) -> str:
    """Weak ETag over the canonical identity body (M1). Non-JSON
    bodies hash raw; malformed JSON never raises."""
    try:
        parsed = json.loads(body.decode("utf-8"))
        identity = json.dumps(_canonical(parsed), sort_keys=True,
                              separators=(",", ":"),
                              ensure_ascii=False).encode("utf-8")
    except Exception:
        identity = body
    return 'W/"' + hashlib.sha256(identity).hexdigest() + '"'


_ETAG_CANDIDATE_RE = re.compile(r'^(?:W/)?"[^"]*"$')


def if_none_match_matches(header: str | None, etag: str) -> bool:
    """Weak comparison; supports *, comma lists, strong/weak forms.
    Strict candidate grammar (zero-304 fix): each list member must
    be * or a quoted entity-tag, optionally W/-prefixed; unquoted
    or otherwise garbage members never match (caller serves 200,
    never 500, M1)."""
    if not header:
        return False
    target = etag[2:] if etag.startswith("W/") else etag
    for part in header.split(","):
        cand = part.strip()
        if cand == "*":
            return True
        if not _ETAG_CANDIDATE_RE.match(cand):
            continue
        if cand.startswith("W/"):
            cand = cand[2:]
        if cand == target:
            return True
    return False


class TokenBucket:
    """Capacity + refill token bucket with assertable Retry-After."""

    def __init__(self, capacity: float, refill_per_second: float):
        self.capacity = float(capacity)
        self.refill = float(refill_per_second)
        self._state: dict[str, tuple[float, float]] = {}
        self._lock = threading.Lock()

    def consume(self, key: str, now: float | None = None):
        """(allowed, retry_after_seconds)."""
        now = time.monotonic() if now is None else now
        with self._lock:
            tokens, updated = self._state.get(key, (self.capacity, now))
            tokens = min(self.capacity,
                         tokens + max(0.0, now - updated) * self.refill)
            if tokens >= 1.0:
                self._state[key] = (tokens - 1.0, now)
                return True, 0
            self._state[key] = (tokens, now)
            wait = (1.0 - tokens) / self.refill if self.refill > 0 else 60.0
            return False, max(1, math.ceil(wait))


# B3 (wuse review): whitelist templating. Only known literal
# segments survive; anything else (short ids like jty691/agent-a,
# unknown 404 paths) collapses, so counters never leak ids and
# cannot grow without bound.
_KNOWN_SEGMENTS = frozenset({
    "tasks", "deliveries", "mine", "watch", "agents", "fleet",
    "board", "group-chats", "approvals", "ops", "traffic", "health",
    "events", "stream", "counts", "bootstrap", "inbox", "unread",
    "messages",
})
_MAX_COUNTER_ROUTES = 128


def route_template(path: str) -> str:
    """Route template for counters; raw ids never recorded (M6)."""
    segs = [s for s in path.split("/") if s]
    if not segs or segs[0] not in _KNOWN_SEGMENTS:
        return "/{other}"
    return "/" + "/".join(
        s if s in _KNOWN_SEGMENTS else "{id}" for s in segs)


class TrafficCounters:
    """Per-route request/status/byte counters (M6). identity_bytes
    is exact (pre-gzip); wire_bytes_estimate uses gzip.compress on
    the identity body when the client accepted gzip and the body
    clears the 256B floor, else identity size. Pattern routes
    count under their template (/tasks/{id}/messages), never the
    raw id. Process-local;
    uptime_seconds marks the counting window, restart resets."""

    def __init__(self):
        self._lock = threading.Lock()
        self._started = time.time()
        self._routes: dict[str, dict] = {}

    def record(self, path, status, identity_bytes, wire_bytes,
               if_none_match_present=False, caller="anonymous",
               gzip_accepted=False):
        route = route_template(path)
        if caller not in CALLER_CLASSES:
            caller = "anonymous"
        with self._lock:
            if (route not in self._routes
                    and len(self._routes) >= _MAX_COUNTER_ROUTES):
                route = "/{other}"
            row = self._routes.setdefault(route, {
                "requests": 0, "status_2xx": 0, "status_3xx": 0,
                "status_4xx": 0, "status_5xx": 0, "not_modified_304": 0,
                "if_none_match_present": 0, "gzip_accepted": 0,
                "rate_limited_429": 0, "identity_bytes": 0,
                "wire_bytes_estimate": 0, "by_caller": {}})
            # Split accounting: same fields per caller class so the
            # 304 gate can be judged per caller (desktop vs script)
            # instead of one drowned aggregate. Classes are the
            # fixed CALLER_CLASSES enum; nothing dynamic is keyed.
            crow = row["by_caller"].setdefault(caller, {
                "requests": 0, "not_modified_304": 0,
                "if_none_match_present": 0, "gzip_accepted": 0,
                "rate_limited_429": 0, "identity_bytes": 0,
                "wire_bytes_estimate": 0})
            for target in (row, crow):
                target["requests"] += 1
                if status == 304:
                    target["not_modified_304"] += 1
                if gzip_accepted:
                    target["gzip_accepted"] += 1
                target["identity_bytes"] += identity_bytes
                target["wire_bytes_estimate"] += wire_bytes
            row[f"status_{min(status // 100, 5)}xx"] += 1
            if if_none_match_present:
                # Zero-304 diagnosis: distinguishes "client never
                # sent If-None-Match" (present stays flat while
                # requests climb) from "sent but mismatched"
                # (present climbs, 304 flat). Route template only;
                # the raw ETag/user/tenant is never recorded.
                row["if_none_match_present"] += 1
                crow["if_none_match_present"] += 1
            if status == 429:
                row["rate_limited_429"] += 1
                crow["rate_limited_429"] += 1

    def snapshot(self):
        with self._lock:
            return {
                "uptime_seconds": round(time.time() - self._started, 1),
                "counting": "per-process; resets on restart",
                "routes": {k: {**v, "by_caller": {
                               c: dict(r) for c, r in
                               v.get("by_caller", {}).items()}}
                           for k, v in sorted(self._routes.items())},
            }


COUNTERS = TrafficCounters()


def _rate_per_minute() -> int:
    try:
        return max(1, int(os.environ.get(
            "OCTOPUS_TRAFFIC_RATE_PER_MIN", "600")))
    except ValueError:
        return 600


BUCKET = TokenBucket(capacity=_rate_per_minute(),
                     refill_per_second=_rate_per_minute() / 60.0)


_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
# Sane epoch-microsecond range: year 1 .. 9999.
_MIN_EPOCH_US = -62135596800000000
_MAX_EPOCH_US = 253402300799999999
_TZ_COMPACT = re.compile(r"([+-]\d{2})(\d{2})$")
_TZ_HOUR = re.compile(r"([+-]\d{2})$")


def _parse_instant_us(text, *, require_tz):
    """Exact epoch microseconds for an ISO timestamp, or raise.

    B3 normalization (pinned): surrounding whitespace, space
    separator, z/Z, +HHMM and +HH offsets all parse to the same
    instant; garbage raises ValueError (caller maps to 422),
    never a silent empty page. Naive values raise when
    require_tz, else read as UTC (stored-row caliber).
    """
    if not isinstance(text, str):
        raise ValueError("invalid updated_after cursor")
    value = text.strip()
    if not value:
        raise ValueError("invalid updated_after cursor")
    if value[-1:] in ("z", "Z"):
        value = value[:-1] + "+00:00"
    elif len(value) > 10:  # has a time part; date-only untouched
        value = _TZ_COMPACT.sub(r"\1:\2", value)
        value = _TZ_HOUR.sub(r"\1:00", value)
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        raise ValueError("invalid updated_after cursor")
    if parsed.tzinfo is None:
        if require_tz:
            raise ValueError("updated_after requires a timezone")
        parsed = parsed.replace(tzinfo=timezone.utc)
    delta = parsed.astimezone(timezone.utc) - _EPOCH
    return (delta.days * 86400 + delta.seconds) * 1_000_000 \
        + delta.microseconds


def encode_updated_cursor(updated_at: str, row_id: str) -> str:
    """u2. composite (epoch_us, id) cursor (B2 walk fix).

    The advance point is the exact integer instant + id of the
    last returned row, never an ISO string whose form (+0000,
    lowercase z, spaces) could re-parse differently and loop
    or skip. Stored naive rows read as UTC, matching storage.
    """
    epoch_us = _parse_instant_us(updated_at, require_tz=False)
    raw = json.dumps([epoch_us, row_id],
                     separators=(",", ":")).encode()
    return "u2." + base64.urlsafe_b64encode(raw).decode().rstrip("=")


def parse_updated_cursor(value: str, now=None):
    """Parse to (epoch_us, row_id). Accepts u2. (current), u1.
    (legacy ISO+id) or a bare ISO timestamp (id=""). Raises
    ValueError (->422) on malformed, timezone-less, or future
    (>5min ahead) values; malformed never silently empties (B3).
    Advance point is the last returned row, never server now,
    so commit races cannot skip rows: a row committed late with
    an older updated_at is the known residual, covered by the
    periodic full reconcile (tombstone choice, M2).
    """
    now = now or datetime.now(timezone.utc)
    row_id = ""
    if value.startswith(("u1.", "u2.")):
        version, payload = value[:3], value[3:]
        try:
            pad = "=" * (-len(payload) % 4)
            try:
                decoded = json.loads(base64.urlsafe_b64decode(
                    payload + pad).decode())
            except Exception:
                raise ValueError("invalid updated_after cursor")
            first, row_id = decoded[0], decoded[1]
            if not isinstance(row_id, str):
                raise ValueError("invalid updated_after cursor")
            if version == "u2.":
                if isinstance(first, bool) or \
                        not isinstance(first, int):
                    raise ValueError("invalid updated_after cursor")
                epoch_us = first
            else:
                epoch_us = _parse_instant_us(first, require_tz=True)
        except ValueError:
            raise
        except Exception:
            raise ValueError("invalid updated_after cursor")
    else:
        epoch_us = _parse_instant_us(value, require_tz=True)
    if not _MIN_EPOCH_US <= epoch_us <= _MAX_EPOCH_US:
        raise ValueError("invalid updated_after cursor")
    now_delta = now.astimezone(timezone.utc) - _EPOCH
    now_us = (now_delta.days * 86400 + now_delta.seconds) \
        * 1_000_000 + now_delta.microseconds
    if epoch_us > now_us + 5 * 60 * 1_000_000:
        raise ValueError("updated_after is in the future")
    return epoch_us, row_id


class TrafficMiddleware:
    """ASGI middleware, registered inside gzip (identity body seen
    here, gzip outside). Only the polling GET routes (seven exact
    plus /tasks/{id}/messages) get ETag/304 + rate limiting;
    counters see only these polling routes (non-polling GETs
    pass through uncounted, B1). Auth runs in
    the endpoint first, so 401 always beats 304 (M1) and ETags are
    computed on the auth-filtered body (no cross-tenant sharing).
    Limiter/counter faults fail open (D5)."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http" or scope.get("method") != "GET":
            await self.app(scope, receive, send)
            return
        path = (scope.get("path") or "/").rstrip("/") or "/"
        # B1: only the polling routes are captured. Everything
        # else (SSE /events/stream, /deliveries/watch, ...) passes
        # through untouched so streaming first chunks are never
        # buffered to end-of-stream.
        if not is_polling_route(path):
            await self.app(scope, receive, send)
            return
        headers_in = {k.decode("latin-1").lower(): v.decode("latin-1")
                      for k, v in scope.get("headers", [])}
        polling = True
        start = {}
        chunks = []

        async def capture(message):
            if message["type"] == "http.response.start":
                start.update(message)
            elif message["type"] == "http.response.body":
                chunks.append(message.get("body", b""))
                if not message.get("more_body"):
                    await self._finish(scope, path, headers_in, polling,
                                       start, b"".join(chunks), send)

        await self.app(scope, receive, capture)

    async def _finish(self, scope, path, headers_in, polling, start,
                      body, send):
        status = start.get("status", 200)
        headers = [(k, v) for k, v in start.get("headers", [])]
        header_map = {k.decode("latin-1").lower(): v.decode("latin-1")
                      for k, v in headers}
        identity_bytes = len(body)
        inm_present = bool(
            (headers_in.get("if-none-match") or "").strip())
        caller = caller_class(headers_in)
        gzip_accepted = "gzip" in headers_in.get(
            "accept-encoding", "")
        try:
            if (polling and status == 200
                    and "application/json" in
                    header_map.get("content-type", "")):
                etag = etag_for_body(body)
                if if_none_match_matches(
                        headers_in.get("if-none-match"), etag):
                    keep = [(k, v) for k, v in headers
                            if k.decode("latin-1").lower() not in
                            ("content-length", "content-type",
                             "content-encoding")]
                    keep += [(b"etag", etag.encode()),
                             (b"cache-control",
                              b"private, no-cache")]
                    COUNTERS.record(path, 304, 0, 0,
                                    if_none_match_present=inm_present,
                                    caller=caller,
                                    gzip_accepted=gzip_accepted)
                    await send({"type": "http.response.start",
                                "status": 304, "headers": keep})
                    await send({"type": "http.response.body",
                                "body": b""})
                    return
                headers = [(k, v) for k, v in headers
                           if k.decode("latin-1").lower() not in
                           ("etag", "cache-control")]
                headers += [(b"etag", etag.encode()),
                            (b"cache-control", b"private, no-cache")]
                if os.environ.get(
                        "OCTOPUS_TRAFFIC_RATE_ENABLED", "1") != "0":
                    credential = (headers_in.get("x-api-key")
                                  or headers_in.get("authorization")
                                  or "anonymous")
                    key = hashlib.sha256(
                        credential.encode()).hexdigest()[:32]
                    allowed, retry_after = BUCKET.consume(key)
                    if not allowed:
                        payload = json.dumps({
                            "detail": "polling rate limit; use "
                                      "ETag/304, incremental cursors "
                                      "or /deliveries/watch",
                            "retry_after_seconds": retry_after,
                        }).encode()
                        COUNTERS.record(
                            path, 429, len(payload), len(payload),
                            if_none_match_present=inm_present,
                            caller=caller,
                            gzip_accepted=gzip_accepted)
                        await send({
                            "type": "http.response.start", "status": 429,
                            "headers": [
                                (b"content-type", b"application/json"),
                                (b"content-length",
                                 str(len(payload)).encode()),
                                (b"retry-after",
                                 str(retry_after).encode()),
                                (b"etag", etag.encode()),
                                (b"cache-control",
                                 b"private, no-cache")]})
                        await send({"type": "http.response.body",
                                    "body": payload})
                        return
            wire = identity_bytes
            if (identity_bytes >= 256
                    and "gzip" in headers_in.get("accept-encoding", "")
                    and "content-encoding" not in header_map):
                wire = len(gzip.compress(body))
            COUNTERS.record(path, status, identity_bytes, wire,
                            if_none_match_present=inm_present,
                            caller=caller,
                            gzip_accepted=gzip_accepted)
        except Exception:
            pass  # fail open: never break reads for accounting (D5)
        await send({"type": "http.response.start", "status": status,
                    "headers": headers})
        await send({"type": "http.response.body", "body": body})
