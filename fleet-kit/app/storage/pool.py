"""Bounded SQLite connection pool with backpressure (#tm1ktj).

Root cause this fixes: storage.connect() used to create a brand new
sqlite3 connection on every call, and the ~256 ``with connect() as conn``
call sites never close it (sqlite3's context manager only commits /
rolls back). Under burst load file descriptors accumulated until
sqlite opens started failing (pilot-d: fd 242->984 in 5s, HTTP 500
storm). This module keeps a small process-level pool per database
path; ``with`` exit / ``close()`` returns the connection to the pool
instead of leaking it.

Design (red-teamed 2026-12-16, see card #tm1ktj):
- Pool size 8, borrow wait 2s, bounded FIFO wait queue (16),
  busy_timeout 5s: total wait budget stays in single-digit seconds
  instead of the old unbounded fd growth / 30s lock waits.
- PoolExhausted is raised only at borrow time, before the borrower
  wrote anything, so the HTTP layer can map it to a retryable 503.
  Commit/rollback failures destroy the connection and propagate as
  errors (uncertain state is never silently retried).
- Nested borrows in one execution context (contextvars, not
  thread-local, so async tasks sharing a thread do not mix stacks)
  share the outer connection under SAVEPOINT semantics (inner
  rollback undoes only inner writes; see _ReentrantHandle) instead
  of taking a second slot; depth is capped (default 4).
- Returned wrappers are invalidated: using a connection or cursor
  after return raises PoolConnectionReturned instead of silently
  operating on a connection another borrower now owns.
- Rollback switch AI_FLEET_DB_POOL_ENABLED=0: every call creates a
  fresh connection but still really closes it on exit/close, so
  rolling back pooling does not reintroduce the fd leak. All pool
  parameters are snapshotted at process start; changing them needs
  a restart (no hot switching, no half-open pools).

Deployment constraint: the pool is per process. Total connections =
pool size x worker count; Hub runs a single worker by default. With
multiple workers, lower AI_FLEET_DB_POOL_SIZE so the total stays
<= ~16 (WAL allows one writer at a time anyway).
"""
import contextvars
import logging
import os
import random
import sqlite3
import threading
import time
import weakref
from collections import OrderedDict, deque
from pathlib import Path

log = logging.getLogger(__name__)


# PR310 F6r-residual phase 2: the ONE storage-layer TEXT-bind
# sanitizer. Every sqlite call in the Hub goes through this pool
# wrapper (no other sqlite3.connect in app/), so cleaning bind
# parameters here covers every table/column/entry path at the
# shared boundary instead of per-caller cleaning (the pattern
# rounds 6-8 kept re-FAILing on: approval payloads cleaned, then
# insert_task / group name / blackboard / audit binds still raw).
# Lone surrogates -> U+FFFD, valid pairs combine; same degradation
# as app.messaging.clean_surrogates (reimplemented here so the
# pool stays import-cycle-free: storage/__init__ imports both).
def _clean_text(value):
    if not isinstance(value, str):
        return value
    if not any(0xD800 <= ord(ch) <= 0xDFFF for ch in value):
        return value
    out = []
    i = 0
    while i < len(value):
        code = ord(value[i])
        if 0xD800 <= code <= 0xDBFF and i + 1 < len(value) \
                and 0xDC00 <= ord(value[i + 1]) <= 0xDFFF:
            out.append(chr(0x10000 + ((code - 0xD800) << 10)
                           + (ord(value[i + 1]) - 0xDC00)))
            i += 2
        elif 0xD800 <= code <= 0xDFFF:
            out.append("\ufffd")
            i += 1
        else:
            out.append(value[i])
            i += 1
    return "".join(out)


def _clean_params(parameters):
    """Clean every str in a bind parameter set (tuple/list/dict).
    Bytes and non-str scalars pass through untouched."""
    if isinstance(parameters, dict):
        return {_clean_text(k): _clean_params(v)
                for k, v in parameters.items()}
    if isinstance(parameters, (list, tuple)):
        cleaned = [_clean_params(v) for v in parameters]
        return tuple(cleaned) if isinstance(parameters, tuple) else cleaned
    return _clean_text(parameters)


def _tolerant_text_factory(raw: bytes) -> str:
    """Read tolerance matching list_messages: a stored TEXT value
    carrying lone-surrogate bytes (CESU-8) or other invalid UTF-8
    degrades to U+FFFD instead of raising UnicodeDecodeError and
    500ing every read of that row (tasks.title/failure_reason,
    group_chats.name, blackboard content, ...)."""
    try:
        # CESU-8 surrogate bytes decode to the surrogate code
        # point, then clean to one U+FFFD (valid pairs combine).
        return _clean_text(raw.decode("utf-8", "surrogatepass"))
    except UnicodeDecodeError:
        return raw.decode("utf-8", "replace")


# PR310 round 9: the BLOB storage-class sibling of the TEXT-class
# fix above. text_factory only fires for TEXT-class values; a TEXT
# column holding a BLOB-class value (raw sqlite write / pre-fix
# tooling / bytes bind -- bytes binds pass through _clean_params
# untouched so legitimate binary is never corrupted on write)
# reads back as Python bytes and 500s every consumer expecting
# str (tasks.title, group_chats.name, blackboard content,
# messages.payload, ...). The row factory is the one read-model
# materialization point every query passes through, so bytes in
# text/JSON-expected columns coerce to tolerant text here --
# field-aware, not blind: the schema's only legitimate BLOB
# column, artifact_chunks.data, keeps its exact bytes (identified
# by column name 'data' alongside its 'chunk_id' sibling, so a
# text column merely named data elsewhere would still clean).
_LEGIT_BLOB_COLUMNS = frozenset({"data"})


def _tolerant_row_factory(cursor, row):
    if not any(isinstance(v, (bytes, bytearray, memoryview))
               for v in row):
        return sqlite3.Row(cursor, row)
    names = [d[0] for d in cursor.description or ()]
    legit_blob_row = "chunk_id" in names
    values = tuple(
        v if not isinstance(v, (bytes, bytearray, memoryview))
        or (legit_blob_row and names[i] in _LEGIT_BLOB_COLUMNS)
        else _tolerant_text_factory(bytes(v))
        for i, v in enumerate(row))
    return sqlite3.Row(cursor, values)


class PoolExhausted(Exception):
    """No connection became available within the borrow wait budget.

    Raised only at borrow time: the borrower has not written anything
    through this connection, so the request is safe to retry (for
    nested borrows the outer transaction rolls back first).
    """


class NestedPoolExhausted(PoolExhausted):
    """A nested borrow failed fast to break hold-and-wait deadlock,
    or the nested depth cap was exceeded."""


class PoolConnectionReturned(Exception):
    """A pooled connection/cursor was used after being returned."""


class PoolApiForbidden(Exception):
    """An API that would leak or pollute the pooled connection
    (authorizer/trace/progress callbacks, backup, iterdump,
    executescript inside a transaction) was called."""


def _env_int(name, default, lo, hi):
    raw = os.environ.get(name, "")
    if raw == "":
        return default
    try:
        value = int(raw)
    except ValueError:
        log.warning("%s=%r is not an integer; using default %s", name, raw, default)
        return default
    clamped = max(lo, min(hi, value))
    if clamped != value:
        log.warning("%s=%s clamped to %s", name, value, clamped)
    return clamped


def _env_float(name, default, lo, hi):
    raw = os.environ.get(name, "")
    if raw == "":
        return default
    try:
        value = float(raw)
    except ValueError:
        log.warning("%s=%r is not a number; using default %s", name, raw, default)
        return default
    clamped = max(lo, min(hi, value))
    if clamped != value:
        log.warning("%s=%s clamped to %s", name, value, clamped)
    return clamped


class _Config:
    """Pool parameters, snapshotted once at import (process start)."""

    def __init__(self, **overrides):
        self.enabled = os.environ.get(
            "AI_FLEET_DB_POOL_ENABLED", "1").strip().lower() not in (
                "0", "false", "no", "")
        self.size = _env_int("AI_FLEET_DB_POOL_SIZE", 8, 1, 64)
        self.wait_seconds = _env_float(
            "AI_FLEET_DB_POOL_WAIT_SECONDS", 2.0, 0.0, 60.0)
        self.queue_max = _env_int(
            "AI_FLEET_DB_POOL_QUEUE_MAX", self.size * 2, 0, 1024)
        self.busy_timeout_ms = _env_int(
            "AI_FLEET_DB_BUSY_TIMEOUT_MS", 5000, 0, 120000)
        sync = os.environ.get("AI_FLEET_DB_SYNCHRONOUS", "NORMAL").strip().upper()
        if sync not in ("OFF", "NORMAL", "FULL", "EXTRA"):
            log.warning("AI_FLEET_DB_SYNCHRONOUS=%r invalid; using NORMAL", sync)
            sync = "NORMAL"
        self.synchronous = sync
        self.nested_max = _env_int("AI_FLEET_DB_POOL_NESTED_MAX", 4, 1, 64)
        for key, value in overrides.items():
            setattr(self, key, value)


_CONFIG = _Config()


def borrow_capacity(config=None):
    """Max concurrent borrowers before PoolExhausted (size + queue).

    Returns None when pooling is disabled (every borrow creates a
    fresh connection, so there is no queue to overflow).
    """
    cfg = _CONFIG if config is None else config
    if not cfg.enabled:
        return None
    return cfg.size + cfg.queue_max


def clamp_threadpool_tokens(requested, config=None):
    """Cap sync-handler threadpool tokens at the pool borrow capacity.

    Sync handlers borrow pool connections; admitting more concurrent
    handlers than size + queue_max turns graceful threadpool queueing
    into PoolExhausted errors under burst (PR #337 B2: production
    pool 32 + 64 = 96, tokens 128 -> ~90/200 burst requests failed).
    The cap therefore derives from the pool config and binds the
    default and any env override alike. With pooling disabled there
    is no borrow queue, so only the absolute ceiling applies.
    """
    tokens = max(1, min(int(requested), 512))
    capacity = borrow_capacity(config)
    if capacity is not None:
        tokens = max(1, min(tokens, capacity))
    return tokens

# Per-execution-context stack of (canonical_path,) borrows currently
# held. Immutable tuple + token reset so copied contexts (anyio
# threadpool) never share a mutable stack.
_held = contextvars.ContextVar("ai_fleet_db_held", default=())

# Route label for borrow hold-time attribution, set by the HTTP
# middleware (main.py) per request. Borrows outside a request
# (background loops, CLI) record under "".
_route = contextvars.ContextVar("ai_fleet_db_route", default="")


def set_route(label):
    """Tag borrows in this context with a route label for hold-time
    stats. Returns a token for reset_route()."""
    return _route.set(label or "")


def reset_route(token):
    try:
        _route.reset(token)
    except (ValueError, LookupError):
        pass


_hold_lock = threading.Lock()
_hold_stats = {}  # route -> [count, total_ms, max_ms, over_1s]
# Route labels are templates (main._tag_db_route), so the key space is
# the route table; the cap is a hard bound anyway so a bad label
# source can never grow this dict (and /health) without limit (B1).
_HOLD_STATS_MAX_KEYS = 512
_HOLD_OVERFLOW_ROUTE = "(other)"


def _record_hold(route, held_ms):
    # Background borrows and gate short-circuits carry no route label;
    # they record under one fixed key, never "" (B-CI-LABEL #379).
    route = ((route or "").strip() or "(background)")[:200]
    with _hold_lock:
        if route not in _hold_stats \
                and len(_hold_stats) >= _HOLD_STATS_MAX_KEYS:
            route = _HOLD_OVERFLOW_ROUTE
        row = _hold_stats.setdefault(route, [0, 0.0, 0.0, 0])
        row[0] += 1
        row[1] += held_ms
        row[2] = max(row[2], held_ms)
        if held_ms >= 1000.0:
            row[3] += 1


def hold_stats():
    """Borrow hold time by route: who keeps connections longest.
    Sorted by total hold descending, top 20."""
    with _hold_lock:
        rows = [
            {"route": route or "(background)", "borrows": count,
             "total_hold_ms": round(total, 1),
             "avg_hold_ms": round(total / count, 2) if count else 0.0,
             "max_hold_ms": round(max_ms, 1), "over_1s": over}
            for route, (count, total, max_ms, over)
            in _hold_stats.items()]
    rows.sort(key=lambda r: r["total_hold_ms"], reverse=True)
    return rows[:20]

_MAX_POOLS = 4
_MAX_AGE_SECONDS = 30 * 60
_MAX_IDLE_SECONDS = 5 * 60
_PING_AFTER_IDLE_SECONDS = 30
_CHECKPOINT_EVERY_RETURNS = 200
_CHECKPOINT_WAL_BYTES = 16 * 1024 * 1024
_CHECKPOINT_MIN_INTERVAL = 5.0


def _canonical(path):
    if path == ":memory:":
        return ":memory:"
    return os.path.normcase(os.path.realpath(str(path)))


class _Entry:
    __slots__ = ("conn", "created_at", "idle_since", "lifetime")

    def __init__(self, conn):
        self.conn = conn
        self.created_at = time.monotonic()
        self.idle_since = self.created_at
        # Random jitter so pooled connections do not all expire at once.
        self.lifetime = _MAX_AGE_SECONDS * random.uniform(0.8, 1.2)


class _Pool:
    def __init__(self, key, path, cfg):
        self.key = key
        self.path = path
        self.cfg = cfg
        # :memory: databases are per-connection; pooling several would
        # silently give each borrower a different database. Force one
        # shared connection, serialized by the pool.
        self.size = 1 if key == ":memory:" else cfg.size
        self.cond = threading.Condition()
        self.idle = []          # list[_Entry]
        self.total = 0          # idle + in use + being created
        self.in_use = 0
        self.waiters = deque()  # FIFO tickets
        self.next_ticket = 0
        self.wal_ready = False
        self._wal_lock = threading.Lock()
        self.draining = False
        self.returns_since_checkpoint = 0
        self.last_checkpoint_at = 0.0
        self.stats = {
            "exhausted_total": 0,
            "queue_full_total": 0,
            "nested_fast_fail_total": 0,
            "destroyed_total": 0,
            "leak_total": 0,
            "locked_total": 0,
            "rollback_on_return_total": 0,
            "wait_ms_total": 0.0,
            "wait_ms_max": 0.0,
        }

    # -- creation ----------------------------------------------------
    def _create_conn(self):
        path = Path(self.path)
        if self.key != ":memory:" and path.parent != Path("."):
            path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(
            str(path),
            timeout=self.cfg.busy_timeout_ms / 1000.0,
            check_same_thread=False,
        )
        try:
            conn.row_factory = _tolerant_row_factory
            conn.text_factory = _tolerant_text_factory
            conn.execute(f"PRAGMA busy_timeout = {int(self.cfg.busy_timeout_ms)}")
            conn.execute("PRAGMA wal_autocheckpoint = 1000")
            conn.execute(f"PRAGMA synchronous = {self.cfg.synchronous}")
            if self.key != ":memory:" and not self.wal_ready:
                # Serialize first-connection WAL setup per pool:
                # PRAGMA journal_mode needs exclusive access and does
                # not reliably honor busy_timeout, so two concurrent
                # first creators (e.g. a background loop racing
                # init_db on a fresh database) get "database is
                # locked". Retry briefly for the cross-process case.
                with self._wal_lock:
                    if not self.wal_ready:
                        deadline = time.monotonic() + 5.0
                        while True:
                            try:
                                row = conn.execute(
                                    "PRAGMA journal_mode = WAL").fetchone()
                                break
                            except sqlite3.OperationalError as exc:
                                if ("locked" not in str(exc).lower()
                                        or time.monotonic() >= deadline):
                                    raise
                                time.sleep(0.05)
                        mode = row[0] if row else None
                        if str(mode).lower() != "wal":
                            raise RuntimeError(
                                "could not enable WAL journal mode "
                                f"(got {mode!r})")
                        self.wal_ready = True
        except Exception:
            conn.close()
            raise
        return conn

    # -- borrow ------------------------------------------------------
    def acquire(self, nested_depth):
        wait = self.cfg.wait_seconds
        if nested_depth >= 1:
            wait = min(0.5, wait)
        deadline = time.monotonic() + wait
        started = time.monotonic()
        ticket = None
        while True:
            entry = None
            create = False
            with self.cond:
                at_head = not self.waiters or (
                    ticket is not None and self.waiters[0] == ticket)
                if at_head and not self.draining:
                    entry = self._take_idle_locked()
                    if entry is None and self.total < self.size:
                        self.total += 1
                        create = True
                    if entry is not None or create:
                        if ticket is not None:
                            self.waiters.popleft()
                            self.cond.notify_all()
                        self.in_use += 1
                if entry is None and not create:
                    if ticket is None:
                        if nested_depth >= 1 and self.waiters:
                            # Hold-and-wait would deadlock the pool:
                            # fail fast so the outer transaction rolls
                            # back and the request retries with backoff.
                            self.stats["nested_fast_fail_total"] += 1
                            raise NestedPoolExhausted(
                                "nested borrow while pool is contended")
                        # Reject only when total concurrent borrowers
                        # (holders + waiters) reach capacity. Counting
                        # waiters alone rejects new arrivals during
                        # churn: holders release and leave while the
                        # queue is still full of not-yet-promoted
                        # waiters, so a borrower admitted under the
                        # capacity cap still hit queue-full (#337 B2
                        # burst probe: tokens=capacity, ~90/200
                        # exhausted). At true saturation (in_use ==
                        # size, waiters == queue_max) this rejects
                        # exactly as before.
                        if (len(self.waiters) >= self.cfg.queue_max
                                and self.in_use + len(self.waiters)
                                >= self.size + self.cfg.queue_max):
                            self.stats["queue_full_total"] += 1
                            raise PoolExhausted("connection pool wait queue full")
                        ticket = self.next_ticket
                        self.next_ticket += 1
                        self.waiters.append(ticket)
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        if ticket in self.waiters:
                            self.waiters.remove(ticket)
                        self.cond.notify_all()
                        self.stats["exhausted_total"] += 1
                        if nested_depth >= 1:
                            self.stats["nested_fast_fail_total"] += 1
                            raise NestedPoolExhausted(
                                "nested borrow timed out waiting for a connection")
                        raise PoolExhausted(
                            "timed out waiting for a database connection")
                    self.cond.wait(timeout=remaining)
                    continue
            # Outside the lock: create or validate the entry.
            if create:
                try:
                    conn = self._create_conn()
                except Exception:
                    with self.cond:
                        self.total -= 1
                        self.in_use -= 1
                        self.cond.notify_all()
                    raise
                entry = _Entry(conn)
            elif time.monotonic() - entry.idle_since > _PING_AFTER_IDLE_SECONDS:
                try:
                    entry.conn.execute("SELECT 1").fetchone()
                except Exception:
                    self._destroy(entry)
                    with self.cond:
                        self.in_use -= 1
                        self.cond.notify_all()
                    continue  # retry once through the normal path
            waited_ms = (time.monotonic() - started) * 1000.0
            with self.cond:
                self.stats["wait_ms_total"] += waited_ms
                self.stats["wait_ms_max"] = max(
                    self.stats["wait_ms_max"], waited_ms)
            return entry

    def _take_idle_locked(self):
        now = time.monotonic()
        while self.idle:
            entry = self.idle.pop()
            if (now - entry.created_at > entry.lifetime
                    or now - entry.idle_since > _MAX_IDLE_SECONDS):
                self.total -= 1
                self.stats["destroyed_total"] += 1
                try:
                    entry.conn.close()
                except Exception:
                    pass
                continue
            return entry
        return None

    def _destroy(self, entry):
        with self.cond:
            self.total -= 1
            self.stats["destroyed_total"] += 1
            self.cond.notify_all()
        try:
            entry.conn.close()
        except Exception:
            pass

    # -- return ------------------------------------------------------
    def release(self, entry, *, destroy=False, rollback_on_return=False):
        """Reset and return entry, or destroy it if reset fails.

        Runs in the returning thread while it still exclusively owns
        the connection.
        """
        if rollback_on_return:
            with self.cond:
                self.stats["rollback_on_return_total"] += 1
        if not destroy:
            destroy = not self._reset(entry)
        if destroy:
            self._destroy(entry)
            with self.cond:
                self.in_use -= 1
                self.cond.notify_all()
            return
        self._maybe_checkpoint(entry)
        entry.idle_since = time.monotonic()
        with self.cond:
            self.in_use -= 1
            if self.draining:
                self.total -= 1
                close_it = True
            else:
                self.idle.append(entry)
                close_it = False
            self.cond.notify_all()
        if close_it:
            try:
                entry.conn.close()
            except Exception:
                pass

    def _reset(self, entry):
        conn = entry.conn
        try:
            if conn.in_transaction:
                conn.rollback()
                with self.cond:
                    self.stats["rollback_on_return_total"] += 1
            conn.isolation_level = ""
            conn.row_factory = _tolerant_row_factory
            conn.text_factory = _tolerant_text_factory
            conn.execute(f"PRAGMA synchronous = {self.cfg.synchronous}")
            dbs = conn.execute("PRAGMA database_list").fetchall()
            # "temp" appears once the temp schema is touched (our own
            # sqlite_temp_master check below does that); anything else
            # is ATTACH pollution.
            if {row[1] for row in dbs} - {"main", "temp"}:
                return False
            temp = conn.execute(
                "SELECT count(*) FROM sqlite_temp_master").fetchone()
            if temp and temp[0]:
                return False  # temp table pollution
        except Exception:
            return False
        return True

    def _maybe_checkpoint(self, entry):
        if self.key == ":memory:":
            return
        with self.cond:
            self.returns_since_checkpoint += 1
            due = self.returns_since_checkpoint >= _CHECKPOINT_EVERY_RETURNS
            now = time.monotonic()
            if not due and now - self.last_checkpoint_at >= _CHECKPOINT_MIN_INTERVAL:
                try:
                    wal_size = os.path.getsize(self.path + "-wal")
                except OSError:
                    wal_size = 0
                due = wal_size > _CHECKPOINT_WAL_BYTES
            if not due:
                return
            self.returns_since_checkpoint = 0
            self.last_checkpoint_at = now
        try:
            # PASSIVE never blocks readers/writers; busy just skips.
            entry.conn.execute("PRAGMA wal_checkpoint(PASSIVE)").fetchone()
        except Exception:
            pass

    def close_idle(self):
        with self.cond:
            idle, self.idle = self.idle, []
            self.total -= len(idle)
            self.draining = True
            self.cond.notify_all()
        for entry in idle:
            try:
                entry.conn.close()
            except Exception:
                pass

    def snapshot(self):
        with self.cond:
            # No filesystem path: pool_stats is exposed on the
            # unauthenticated /health endpoint.
            return {
                "size": self.size,
                "total": self.total,
                "idle": len(self.idle),
                "in_use": self.in_use,
                "waiting": len(self.waiters),
                **self.stats,
            }


_registry_lock = threading.Lock()
_pools = OrderedDict()  # canonical key -> _Pool (LRU)


def _get_pool(path):
    key = _canonical(path)
    with _registry_lock:
        pool = _pools.get(key)
        if pool is not None and not pool.draining:
            _pools.move_to_end(key)
            return pool
        pool = _Pool(key, str(path), _CONFIG)
        _pools[key] = pool
        _pools.move_to_end(key)
        # Evict least-recently-used idle pools so switching database
        # paths (tests, tenant moves) does not leak their fds. Busy
        # pools are left alone; the cap is a leak guard, not a hard
        # correctness limit.
        while len(_pools) > _MAX_POOLS:
            evicted = False
            for old_key, old in list(_pools.items()):
                if old_key == key:
                    continue
                with old.cond:
                    idle_pool = old.in_use == 0 and not old.waiters
                if idle_pool:
                    del _pools[old_key]
                    old.close_idle()
                    evicted = True
                    break
            if not evicted:
                break
        return pool


class _Cursor:
    """Cursor wrapper invalidated when its connection is returned."""

    def __init__(self, owner, cursor):
        # Strong ref: cursor.connection must keep the borrow alive
        # (sqlite3 cursors keep their connection alive too). The
        # owner only weak-refs cursors, so no cycle blocks GC.
        self._owner = owner
        self._cursor = cursor

    @property
    def connection(self):
        """The borrowed connection wrapper (sqlite3 Cursor.connection)."""
        return self._owner

    def _check(self):
        owner = self._owner
        if owner._returned:
            raise PoolConnectionReturned(
                "cursor used after its connection was returned to the pool")
        return self._cursor

    def execute(self, sql, parameters=()):
        self._check()
        self._owner._note_sql(sql)
        try:
            self._cursor.execute(
                _clean_text(sql), _clean_params(parameters))
        except sqlite3.OperationalError as exc:
            self._owner._note_error(exc)
            raise
        return self

    def executemany(self, sql, seq):
        self._check()
        try:
            self._cursor.executemany(
                _clean_text(sql), [_clean_params(row) for row in seq])
        except sqlite3.OperationalError as exc:
            self._owner._note_error(exc)
            raise
        return self

    def fetchone(self):
        return self._check().fetchone()

    def fetchall(self):
        return self._check().fetchall()

    def fetchmany(self, size=None):
        cur = self._check()
        return cur.fetchmany() if size is None else cur.fetchmany(size)

    def close(self):
        try:
            self._cursor.close()
        except Exception:
            pass

    def __iter__(self):
        return iter(self._check())

    def __next__(self):
        return next(self._check())

    @property
    def rowcount(self):
        return self._check().rowcount

    @property
    def lastrowid(self):
        return self._check().lastrowid

    @property
    def description(self):
        return self._check().description

    @property
    def arraysize(self):
        return self._check().arraysize

    @arraysize.setter
    def arraysize(self, value):
        self._check().arraysize = value


class PooledConnection:
    """Borrowed connection. ``with`` exit commits/rolls back and
    returns it to the pool (the close sqlite3's own context manager
    never did); ``close()`` returns it too. Both are idempotent, and
    any use after return raises PoolConnectionReturned."""

    def __init__(self, pool, entry, *, pooled=True):
        self._pool = pool
        self._entry = entry
        self._pooled = pooled
        self._returned = False
        self._destroy_on_release = False
        self._cursors = []
        self._held_token = None
        self._on_commit = []
        self._savepoint_seq = 0
        self._borrowed_at = time.monotonic()
        self._route = _route.get()

    # -- lifecycle ---------------------------------------------------
    def __enter__(self):
        self._check()
        return self

    def __exit__(self, exc_type, exc, tb):
        if self._returned:
            return False
        try:
            if exc_type is None:
                self.commit()
            else:
                self.rollback()
        except Exception:
            self._destroy_on_release = True
            self._release()
            raise
        self._release()
        return False

    def close(self):
        if self._returned:
            return
        rollback = False
        try:
            rollback = self._entry.conn.in_transaction
            if rollback:
                self._entry.conn.rollback()
        except Exception:
            self._destroy_on_release = True
        self._release(rollback_on_return=rollback)

    def on_commit(self, callback):
        """Run callback after this borrow's transaction commits.
        Discarded on rollback/close-without-commit. Used to wake
        long-poll waiters only once a delivery row is visible."""
        self._check()
        self._on_commit.append(callback)

    def _next_savepoint_name(self):
        self._savepoint_seq += 1
        return f"octopus_nested_{self._savepoint_seq}"

    def _run_on_commit(self):
        callbacks, self._on_commit = self._on_commit, []
        for callback in callbacks:
            try:
                callback()
            except Exception:
                log.warning("on_commit callback failed", exc_info=True)

    def _release(self, rollback_on_return=False):
        if self._returned:
            return
        self._returned = True
        self._on_commit = []
        _record_hold(self._route,
                     (time.monotonic() - self._borrowed_at) * 1000.0)
        for ref in self._cursors:
            cur = ref()
            if cur is not None:
                cur.close()
        self._cursors = []
        if self._held_token is not None:
            try:
                _held.reset(self._held_token)
            except (ValueError, LookupError):
                # Released from a different context than borrowed
                # (e.g. handed to another thread): drop this borrow
                # from the current context's stack if present.
                stack = _held.get()
                key = self._pool.key if self._pool else None
                lst = [e for e in stack if e[0] != key]
                if len(lst) != len(stack):
                    _held.set(tuple(lst))
            self._held_token = None
        if self._pooled and self._pool is not None:
            self._pool.release(
                self._entry,
                destroy=self._destroy_on_release,
                rollback_on_return=rollback_on_return,
            )
        else:
            try:
                self._entry.conn.close()
            except Exception:
                pass

    def __del__(self):
        # Leak accounting only: never return from a finalizer (thread
        # and state are uncontrolled); just make the leak visible.
        try:
            if not self._returned and self._pool is not None:
                with self._pool.cond:
                    self._pool.stats["leak_total"] += 1
                log.warning(
                    "pooled connection for %s garbage-collected without "
                    "being returned (missing with/close)", self._pool.key)
        except Exception:
            pass

    # -- helpers -----------------------------------------------------
    def _check(self):
        if self._returned:
            raise PoolConnectionReturned(
                "connection used after being returned to the pool")
        return self._entry.conn

    def _note_sql(self, sql):
        # Nothing to track today: reset restores synchronous /
        # isolation / row_factory unconditionally. Kept as the hook
        # for future per-borrow state.
        return None

    def _note_error(self, exc):
        if "locked" in str(exc).lower() or "busy" in str(exc).lower():
            if self._pool is not None:
                with self._pool.cond:
                    self._pool.stats["locked_total"] += 1

    def _wrap_cursor(self, cursor):
        wrapped = _Cursor(self, cursor)
        self._cursors.append(weakref.ref(wrapped))
        return wrapped

    # -- sqlite3.Connection surface used by the codebase -------------
    def execute(self, sql, parameters=()):
        conn = self._check()
        self._note_sql(sql)
        try:
            return self._wrap_cursor(
                conn.execute(_clean_text(sql), _clean_params(parameters)))
        except sqlite3.OperationalError as exc:
            self._note_error(exc)
            raise

    def executemany(self, sql, seq):
        conn = self._check()
        try:
            return self._wrap_cursor(conn.executemany(
                _clean_text(sql), [_clean_params(row) for row in seq]))
        except sqlite3.OperationalError as exc:
            self._note_error(exc)
            raise

    def executescript(self, script):
        conn = self._check()
        if conn.in_transaction:
            # sqlite3 executescript implicitly commits any pending
            # transaction first; inside a borrow that would silently
            # commit the caller's (or an outer borrow's) work.
            raise PoolApiForbidden(
                "executescript inside a transaction is forbidden on "
                "pooled connections (implicit commit)")
        try:
            return self._wrap_cursor(
                conn.executescript(_clean_text(script)))
        except sqlite3.OperationalError as exc:
            self._note_error(exc)
            raise

    def cursor(self):
        return self._wrap_cursor(self._check().cursor())

    def commit(self):
        conn = self._check()
        try:
            conn.commit()
            self._run_on_commit()
        except sqlite3.OperationalError as exc:
            self._note_error(exc)
            self._destroy_on_release = True
            raise
        except Exception:
            self._destroy_on_release = True
            raise

    def rollback(self):
        conn = self._check()
        self._on_commit = []
        try:
            conn.rollback()
        except Exception:
            self._destroy_on_release = True
            raise

    @property
    def in_transaction(self):
        return self._check().in_transaction

    @property
    def total_changes(self):
        return self._check().total_changes

    @property
    def isolation_level(self):
        return self._check().isolation_level

    @isolation_level.setter
    def isolation_level(self, value):
        self._check().isolation_level = value

    @property
    def row_factory(self):
        return self._check().row_factory

    @row_factory.setter
    def row_factory(self, value):
        self._check().row_factory = value

    @property
    def text_factory(self):
        return self._check().text_factory

    @text_factory.setter
    def text_factory(self, value):
        self._check().text_factory = value

    # -- forbidden: would leak the raw connection or pollute the
    # next borrower. Static audit 2026-12-16: no call sites use these.
    def set_authorizer(self, *a, **kw):
        raise PoolApiForbidden("set_authorizer is forbidden on pooled connections")

    def set_trace_callback(self, *a, **kw):
        raise PoolApiForbidden("set_trace_callback is forbidden on pooled connections")

    def set_progress_handler(self, *a, **kw):
        raise PoolApiForbidden("set_progress_handler is forbidden on pooled connections")

    def backup(self, *a, **kw):
        raise PoolApiForbidden("backup is forbidden on pooled connections")

    def iterdump(self, *a, **kw):
        raise PoolApiForbidden("iterdump is forbidden on pooled connections")

    def create_function(self, *a, **kw):
        raise PoolApiForbidden("create_function is forbidden on pooled connections")

    def create_aggregate(self, *a, **kw):
        raise PoolApiForbidden("create_aggregate is forbidden on pooled connections")

    def create_collation(self, *a, **kw):
        raise PoolApiForbidden("create_collation is forbidden on pooled connections")


class _ReentrantHandle:
    """Nested borrow in the same context: shares the outer borrow's
    single pooled connection instead of taking a second one (one
    request, one connection), with SAVEPOINT transaction semantics
    (B3, 2026-12-19):

    - Inner entry inside an open outer transaction sets a savepoint.
      Inner commit RELEASEs it (writes merge into the outer
      transaction; the outer exit still decides commit/rollback).
      Inner rollback / exception ROLLBACKs TO the savepoint and
      RELEASEs it: only the inner writes are undone, outer writes
      before and after survive. (The old rollback-only flag silently
      discarded the whole outer transaction when an inner failure
      was caught and swallowed, e.g. prune inside the lease sweep.)
    - Inner entry with no open outer transaction sets no savepoint:
      a savepoint there would be the outermost one and RELEASE would
      commit early. Inner writes open the transaction themselves, so
      an inner rollback rolls back exactly those writes; an inner
      commit then fences later inner writes behind a fresh savepoint.
    - on_commit callbacks registered inside a rolled-back inner scope
      are discarded with it; outer-scope callbacks still fire.
    - After close() any use raises PoolConnectionReturned (M1),
      mirroring the outer wrapper. Bare close() without commit /
      rollback merges inner writes into the outer transaction
      (RELEASE), leaving the decision to the outer exit.

    Attribute access otherwise delegates to the outer
    PooledConnection."""

    def __init__(self, wrapper, token):
        object.__setattr__(self, "_wrapper", wrapper)
        object.__setattr__(self, "_token", token)
        object.__setattr__(self, "_closed", False)
        object.__setattr__(self, "_savepoint", None)
        object.__setattr__(self, "_on_commit_mark",
                           len(wrapper._on_commit))
        self._fence()

    # -- internals ---------------------------------------------------
    def _w(self):
        return object.__getattribute__(self, "_wrapper")

    def _check_open(self):
        if object.__getattribute__(self, "_closed"):
            raise PoolConnectionReturned(
                "nested connection handle used after close")

    def _fence(self):
        """Set a savepoint for subsequent inner writes, if a
        transaction is open to nest it in."""
        wrapper = self._w()
        conn = wrapper._entry.conn
        if object.__getattribute__(self, "_savepoint") is None \
                and conn.in_transaction:
            name = wrapper._next_savepoint_name()
            conn.execute(f"SAVEPOINT {name}")
            object.__setattr__(self, "_savepoint", name)

    def _release_savepoint(self, *, rollback=False):
        name = object.__getattribute__(self, "_savepoint")
        if name is None:
            return False
        object.__setattr__(self, "_savepoint", None)
        conn = self._w()._entry.conn
        try:
            if rollback:
                conn.execute(f"ROLLBACK TO {name}")
            conn.execute(f"RELEASE {name}")
        except sqlite3.OperationalError as exc:
            if "no such savepoint" not in str(exc).lower():
                raise
            # Outer handle committed/rolled back while this inner
            # scope was open; the savepoint died with that
            # transaction and there is nothing left to undo/merge.
            log.warning("nested savepoint %s already gone (%s)",
                        name, exc)
        return True

    # -- delegation --------------------------------------------------
    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        self._check_open()
        return getattr(self._w(), name)

    def __setattr__(self, name, value):
        self._check_open()
        setattr(self._w(), name, value)

    # -- lifecycle ---------------------------------------------------
    def __enter__(self):
        self._check_open()
        return self

    def __exit__(self, exc_type, exc, tb):
        try:
            if exc_type is None:
                self.commit()
            else:
                self.rollback()
        finally:
            self.close()
        return False

    def commit(self):
        """Merge inner writes into the outer transaction (RELEASE
        savepoint). The outermost borrow still commits for real."""
        self._check_open()
        self._release_savepoint()
        # Callbacks registered so far belong to the outer scope now.
        object.__setattr__(self, "_on_commit_mark",
                           len(self._w()._on_commit))
        self._fence()

    def rollback(self):
        """Undo only this inner scope's writes (ROLLBACK TO
        savepoint); outer writes survive."""
        self._check_open()
        wrapper = self._w()
        mark = object.__getattribute__(self, "_on_commit_mark")
        del wrapper._on_commit[mark:]
        if not self._release_savepoint(rollback=True):
            conn = wrapper._entry.conn
            if conn.in_transaction:
                # No savepoint was set at entry (no outer transaction
                # then), so this transaction holds only inner writes.
                conn.rollback()
        object.__setattr__(self, "_on_commit_mark",
                           len(wrapper._on_commit))
        self._fence()

    def close(self):
        if object.__getattribute__(self, "_closed"):
            return
        try:
            self._release_savepoint()
        finally:
            object.__setattr__(self, "_closed", True)
            try:
                _held.reset(object.__getattribute__(self, "_token"))
            except (ValueError, LookupError):
                pass

def connect(path):
    """Borrow a connection for ``path`` (pooled unless disabled).

    Reentrant: a nested borrow for the same database in the same
    execution context shares the outer connection (see
    _ReentrantHandle) instead of draining a second pool slot."""
    key = _canonical(path)
    stack = _held.get()
    depth = sum(1 for entry_key, _ in stack if entry_key == key)
    if _CONFIG.enabled and depth >= _CONFIG.nested_max:
        pool = _get_pool(path)
        with pool.cond:
            pool.stats["nested_fast_fail_total"] += 1
        log.warning(
            "nested borrow depth %s for %s exceeds cap %s; recursive "
            "borrowing is a bug, not a reason to enlarge the pool",
            depth + 1, key, _CONFIG.nested_max)
        raise NestedPoolExhausted(
            f"nested borrow depth exceeds {_CONFIG.nested_max}")
    if _CONFIG.enabled and depth >= 1:
        outer = next(wrapper for entry_key, wrapper in stack
                     if entry_key == key and wrapper is not None)
        token = _held.set(stack + ((key, outer),))
        return _ReentrantHandle(outer, token)
    token = _held.set(stack + ((key, None),))
    try:
        if not _CONFIG.enabled:
            pool = _Pool(key, str(path), _CONFIG)
            entry = _Entry(pool._create_conn())
            wrapper = PooledConnection(pool, entry, pooled=False)
        else:
            pool = _get_pool(path)
            entry = pool.acquire(depth)
            wrapper = PooledConnection(pool, entry, pooled=True)
    except Exception:
        _held.reset(token)
        raise
    # Publish the wrapper so nested borrows can share it. The token
    # still resets to the pre-borrow stack on release.
    _held.set(stack + ((key, wrapper),))
    wrapper._held_token = token
    return wrapper


def pool_stats():
    """Snapshot of every live pool, for /health / observability."""
    with _registry_lock:
        pools = list(_pools.values())
    return {
        "enabled": _CONFIG.enabled,
        "size": _CONFIG.size,
        "wait_seconds": _CONFIG.wait_seconds,
        "queue_max": _CONFIG.queue_max,
        "busy_timeout_ms": _CONFIG.busy_timeout_ms,
        "pools": [p.snapshot() for p in pools],
        "hold_by_route": hold_stats(),
    }


def _reset_for_tests(**overrides):
    """Test-only: close all pools and re-snapshot config with overrides.

    Production code must not call this; pool parameters are a
    process-start snapshot by design.
    """
    global _CONFIG
    with _registry_lock:
        pools = list(_pools.values())
        _pools.clear()
    for pool in pools:
        pool.close_idle()
    _CONFIG = _Config(**overrides)
    _held.set(())
    with _hold_lock:
        _hold_stats.clear()
