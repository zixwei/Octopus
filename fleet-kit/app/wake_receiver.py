"""Receiver-side reference for Octopus wake webhooks (Cue bridge, #slhdcp).

The Hub side (``app.wake_notify``) POSTs a signed, content-free wake body.
This module is the matching receiver contract an agent-side bridge (Cue
first) implements so a wake can never double-fire work:

- Single-task isolation: an ``isolated_test`` payload must carry exactly
  one task id (``task_ids == [test_id]``, ``count == 1``); a merged or
  content-bearing payload is rejected with zero actions. Isolation is
  decided only after a strict type gate: ``reasons`` must be a list of
  strings, ``isolated`` a bool, ``task_ids`` a list of strings and
  ``count`` a positive int when present; malformed flag-like fields
  (``reasons="isolated_test"``, ``isolated=1``, ``task_ids=0`` ...) are
  rejected, never coerced. A payload is isolated iff ``isolated is
  True`` or ``"isolated_test"`` is contained in ``reasons``.
- Fail closed at the boundary: malformed body/headers shapes return the
  rejected dict instead of raising, content fields are rejected at any
  nesting depth, and a poisoned state file (event/reply values of the
  wrong shape) raises a controlled ``ValueError`` at construction
  instead of crashing ``ack``/``handle`` on every restart. The same
  poison swapped in after construction is converted by the single
  reload pipeline (``_reload_locked``) into a ``bad_state`` return
  from all three entries (``handle``/``ack``/``reply_once``): zero
  actions, ``send`` never called, state file bytes untouched, and
  normal duplicate/ACK behavior resumes once a valid state file is
  restored. Nesting is capped (``_MAX_NESTING_DEPTH``) for payloads, loaded state and reply
  results, and ``RecursionError`` from the JSON codec at those choke
  points is converted to a rejection / controlled ``ValueError`` /
  unserializable-result placeholder, never an uncaught crash. The
  timestamp header must be short ASCII digits, so a 6000-digit or
  superscript-digit header is rejected instead of crashing ``int()``.
- Reply idempotency: ``reply_once`` sends at most once per
  (task_id, reply_key); repeats return the first result with
  ``stored=False`` (first send ``stored=True``), mirroring the Hub
  message/receipt idempotency response verified live for Cue
  (#r3shfn: retry with the same idempotency_key -> ``stored=false``,
  same message_id). ``send`` must pass ``reply_key`` as the Hub
  idempotency_key so a crash between send and state save still dedups
  Hub-side instead of double-posting. The reply is claimed in the
  state file before ``send`` runs and no lock is held across ``send``,
  so a send that re-enters ``ack``/``reply_once`` cannot deadlock and
  a concurrent repeat can never send twice.
- ACK retry idempotency: ``ack`` is recorded once per event; retries
  return the same ACK with ``stored=False`` and never re-run the
  action (live-verified Hub ACK retry shape, #r3shfn).
- Restart replay = 0 actions: processed events persist in the state
  file, so replaying after a restart is a duplicate. An isolated
  test wake is identified by (agent_id, test_id), not by body bytes:
  a repeat ``notify_isolated`` POST carries a fresh ``occurred_at``
  and must still dedup to 0 handler actions (live-verified bridge
  restart/replay, #r3shfn). Non-isolated wakes dedup on the exact
  body, so a genuinely new wake for the same task still acts.
- Multiple live instances on one state file are safe: every
  decide/record step runs under an OS file lock and reloads the state
  from disk first, so two instances (or processes) cannot both fire
  the same event or overwrite each other's records. Locks are never
  held across the caller's ``action``/``send`` callbacks.
- State file 0600: created owner-only regardless of umask, tightened on
  rewrite, replaced atomically via a unique tmp file.

Signature verification mirrors the sender: ``X-Octopus-Signature:
sha256=<HMAC-SHA256(secret, "<timestamp>.<body>")>`` with a freshness
window on ``X-Octopus-Timestamp``. Offline wrong-signature rejection is
covered by tests. Live wrong-signature rejection was verified
2026-12-17 ET (#tyu0v0, evidence #o29muo, muse PASS): an offline
test-fixture probe against the production Cue webhook was REJECTED
with ``bad_signature`` before any Hub API request, task read or ACK,
with a +/-300s replay window and no Trigger/secret/Hub config
change. That probe is not live-traffic verification, and the
production Trigger must not be probed again without explicit
approval and a test fixture. Cue resident heartbeat / self-trigger
status is not asserted here (last live-verified 2026-12-16 ET,
#ac5u1i; current status UNKNOWN until re-verified).

Stdlib only, no network: the caller supplies the raw body/headers and an
``action`` callable; this module decides accept / duplicate / reject.
"""
import contextlib
import hashlib
import hmac
import json
import os
import threading
import time
import uuid
from collections.abc import Mapping
from stat import S_ISREG

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None
try:
    import msvcrt
except ImportError:  # POSIX
    msvcrt = None

_CONTENT_FIELDS = ("text", "title", "body", "message", "content")
_PENDING_REPLY = {"pending_reply": True}
# Explicit nesting cap for every attacker/poison-controlled structure
# (payload, state file, send result). 64 is far above any real wake
# payload and far below the JSON codec's recursion limit, so a deeply
# nested input is rejected by policy, not by a RecursionError crash.
_MAX_NESTING_DEPTH = 64
# A kept reply result is stored at state["replies"][key], two levels
# below the state root, so its own depth budget is the state cap
# minus those two levels (single source: result gate and save gate
# can never disagree and raise after send, #326 B4).
_MAX_RESULT_DEPTH = _MAX_NESTING_DEPTH - 2
# Node cap alongside the depth cap: a shared-substructure DAG (or a
# cycle) from send() must not make the iterative walk itself blow up.
_MAX_STRUCTURE_NODES = 1_000_000
# A unix timestamp is at most 20 ASCII digits; longer headers are
# rejected before int() (6000 digits would trip the int conversion
# limit, and non-ASCII digits such as superscript two pass isdigit()
# but crash int()).
_MAX_TIMESTAMP_DIGITS = 20


def _exceeds_depth(value, max_nodes=None, max_depth=_MAX_NESTING_DEPTH):
    """True when value nests deeper than the cap (iterative walk).

    Cycles terminate: each lap around a cycle adds depth, so the cap
    is hit. ``max_nodes`` additionally bounds shared-substructure
    DAGs; it is only needed for caller-built objects (send results),
    since JSON-parsed payloads/state are trees already bounded by
    their input size and a long-lived state file must not be
    rejected merely for holding many events.
    """
    stack = [(value, 1)]
    nodes = 0
    while stack:
        item, depth = stack.pop()
        nodes += 1
        if depth > max_depth \
                or (max_nodes is not None and nodes > max_nodes):
            return True
        if isinstance(item, dict):
            stack.extend((v, depth + 1) for v in item.values())
        elif isinstance(item, (list, tuple)):
            stack.extend((v, depth + 1) for v in item)
    return False


def _rejected(reason):
    return {"status": "rejected", "reason": reason, "actions": 0,
            "stored": False, "ack_id": None}


def _is_isolated(payload):
    """Isolation flag of an already type-validated payload."""
    reasons = payload.get("reasons")
    return payload.get("isolated") is True or (
        isinstance(reasons, list) and "isolated_test" in reasons)


class WakeReceiver:
    """Idempotent wake-webhook receiver backed by a 0600 state file."""

    def __init__(self, state_path, *, secret=None, agent_id=None,
                 max_age_seconds=300, clock=time.time):
        if not isinstance(state_path, (str, os.PathLike)):
            raise ValueError("state_path must be a path")
        if isinstance(max_age_seconds, bool) \
                or not isinstance(max_age_seconds, (int, float)) \
                or max_age_seconds <= 0:
            raise ValueError("max_age_seconds must be positive")
        if secret is not None and not isinstance(secret, (str, bytes)):
            raise ValueError("secret must be str or bytes")
        if agent_id is not None and not isinstance(agent_id, str):
            raise ValueError("agent_id must be str")
        self.state_path = str(state_path)
        if isinstance(secret, bytes):
            secret = secret.decode()
        self._secret = secret or None
        self._agent_id = agent_id or None
        self._max_age = max_age_seconds
        self._clock = clock
        self._lock = threading.Lock()
        loaded = self._load()
        self._state = loaded if loaded is not None else {
            "events": {}, "replies": {}}

    # -- state file (0600, atomic) --------------------------------------
    @staticmethod
    def _validate_state(data):
        """Reject poisoned state at load, never crash later in ack."""
        if _exceeds_depth(data):
            # Deep-nested poison (e.g. a 1000-deep replies value) must
            # fail here, at construction, not as a RecursionError from
            # json.dump on every later handle() across restarts.
            raise ValueError("wake receiver state file is malformed")
        if not isinstance(data, dict) \
                or not isinstance(data.get("events"), dict) \
                or not isinstance(data.get("replies"), dict):
            raise ValueError("wake receiver state file is malformed")
        for key, event in data["events"].items():
            if not isinstance(key, str) or not isinstance(event, dict) \
                    or not isinstance(event.get("ack_id"), str) \
                    or not event.get("ack_id") \
                    or not isinstance(event.get("acked"), bool) \
                    or not isinstance(event.get("task_ids"), list) \
                    or not all(isinstance(t, str)
                               for t in event["task_ids"]):
                raise ValueError("wake receiver state file is malformed")
        for key in data["replies"]:
            if not isinstance(key, str):
                raise ValueError("wake receiver state file is malformed")
        return data

    def _load(self):
        """Load and validate the state file in one file-access pipeline.

        Returns the validated state dict, or None when the file is
        absent (the single "absent"判定: reload keeps memory,
        construction starts empty). Any other failure -- not a
        regular file, unreadable, bad JSON, bad shape -- raises
        ``ValueError`` (``MemoryError`` propagates for the reload
        pipeline to convert). Exactly one ``os.open`` with
        ``O_NONBLOCK`` + ``os.fstat`` S_ISREG + fd read: no
        exists/stat/chmod/open sequence for a swap to race (#326
        B1 delete-between resurrecting fired events, B2 FIFO swap
        hanging every entry, B3 chmod following a symlink before
        validation). Mode tightening is ``os.fchmod`` on the opened
        fd and only after the content validates, so poison --
        including a symlink to a poisoned target -- has zero side
        effects, metadata included.
        """
        flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) \
            | getattr(os, "O_CLOEXEC", 0)
        try:
            fd = os.open(self.state_path, flags)
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise ValueError(
                "wake receiver state file is malformed") from exc
        try:
            if not S_ISREG(os.fstat(fd).st_mode):
                # Directory/FIFO/device swapped in as the state
                # file: poison. O_NONBLOCK means opening a FIFO
                # never blocks waiting for a writer.
                raise ValueError(
                    "wake receiver state file is malformed")
            with os.fdopen(fd, "rb") as fh:
                fd = None  # fh owns it now
                try:
                    data = json.loads(fh.read().decode())
                except RecursionError as exc:
                    # Extremely deep state JSON: controlled
                    # ValueError at construction / bad_state on
                    # reload, never a crash.
                    raise ValueError(
                        "wake receiver state file is malformed") from exc
                except OSError as exc:
                    raise ValueError(
                        "wake receiver state file is malformed") from exc
                state = self._validate_state(data)
                try:
                    os.fchmod(fh.fileno(), 0o600)
                except OSError:
                    pass  # non-POSIX: save path still attempts 0600
                return state
        finally:
            if fd is not None:
                os.close(fd)

    def _reload_locked(self):
        """Adopt the on-disk state (another instance may have saved).

        The single reload pipeline for every entry point: returns
        True when the in-memory state is usable, False when the
        on-disk state is poisoned (bad shape, bad JSON, non-UTF8,
        deep nesting, not a regular file, unreadable). Poison never
        raises out of here and never mutates memory or the file:
        callers turn False into their ``bad_state`` return with zero
        side effects. Construction still raises the controlled
        ``ValueError`` from ``_load`` directly (fail closed at
        startup is the established contract).

        Caller holds the thread + file locks. A missing file keeps
        the in-memory state: every mutation is saved before its lock
        is released, so memory is never behind a file we wrote, and
        an externally deleted file must not resurrect already-fired
        events as new.
        """
        try:
            loaded = self._load()
        except (ValueError, OSError, MemoryError):
            # ValueError family covers _validate_state, bad JSON
            # (JSONDecodeError) and non-UTF8 (UnicodeDecodeError);
            # _load already converts RecursionError/OSError, the
            # OSError arm is belt-and-braces. MemoryError: an
            # oversized poison file must bad_state, not crash the
            # entry (wuse R2). FileNotFound is not an error here:
            # _load returns None and memory is kept, the same
            # outcome whether the file was deleted before the entry
            # or mid-reload (#326 B1).
            return False
        if loaded is not None:
            self._state = loaded
        return True

    @contextlib.contextmanager
    def _state_lock(self):
        """Thread + file lock; yields False if the file lock is
        unavailable (e.g. the lock path was swapped for a directory),
        so every entry returns ``bad_state`` instead of raising
        ``OSError``. Lock order is always thread lock -> file lock.
        """
        with self._lock:
            try:
                lock_ctx = self._file_lock()
                lock_ctx.__enter__()
            except OSError:
                yield False
                return
            try:
                yield True
            finally:
                lock_ctx.__exit__(None, None, None)

    @contextlib.contextmanager
    def _file_lock(self):
        """OS exclusive lock serializing instances/processes.

        Held only around reload/decide/save, never across caller
        callbacks. The lock file is a sidecar (``<state>.lock``).
        """
        directory = os.path.dirname(os.path.abspath(self.state_path))
        os.makedirs(directory, exist_ok=True)
        fd = os.open(self.state_path + ".lock",
                     os.O_RDWR | os.O_CREAT, 0o600)
        try:
            try:
                os.fchmod(fd, 0o600)
            except OSError:
                pass
            if fcntl is not None:
                fcntl.flock(fd, fcntl.LOCK_EX)
            elif msvcrt is not None:
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_LOCK, 1)
            try:
                yield
            finally:
                if fcntl is not None:
                    fcntl.flock(fd, fcntl.LOCK_UN)
                elif msvcrt is not None:
                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        finally:
            os.close(fd)

    def _save_locked(self):
        if _exceeds_depth(self._state):
            raise ValueError("wake receiver state file is malformed")
        directory = os.path.dirname(os.path.abspath(self.state_path))
        os.makedirs(directory, exist_ok=True)
        # Unique tmp name: concurrent instances never share a tmp path.
        tmp = "%s.tmp.%d.%s" % (self.state_path, os.getpid(),
                                uuid.uuid4().hex)
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        flags |= getattr(os, "O_NOFOLLOW", 0)  # never write through a link
        fd = os.open(tmp, flags, 0o600)
        try:
            os.fchmod(fd, 0o600)  # umask / pre-existing tmp cannot widen it
            with os.fdopen(fd, "w") as fh:
                try:
                    json.dump(self._state, fh, sort_keys=True)
                except RecursionError as exc:
                    raise ValueError(
                        "wake receiver state file is malformed") from exc
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, self.state_path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        try:  # make the rename itself durable across a crash
            dir_fd = os.open(directory, os.O_RDONLY)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
        except OSError:
            pass

    # -- signature --------------------------------------------------------
    def _verify(self, body, headers):
        """None when acceptable, else a rejection reason."""
        if not self._secret:
            return None
        if not isinstance(headers, Mapping):
            return "bad_headers"
        lowered = {}
        try:
            for k, v in headers.items():
                key = k.decode(errors="replace") if isinstance(k, bytes) \
                    else str(k)
                val = v.decode(errors="replace") if isinstance(v, bytes) \
                    else str(v)
                lowered[key.lower()] = val
        except Exception:
            return "bad_headers"
        timestamp = lowered.get("x-octopus-timestamp", "")
        signature = lowered.get("x-octopus-signature", "")
        # ASCII digits only, length-capped before int(): isdigit()
        # alone accepts superscript/Arabic/fullwidth digits that
        # int() rejects, and an uncapped 6000-digit header trips the
        # int string-conversion limit. Both must reject, not raise.
        if not timestamp or len(timestamp) > _MAX_TIMESTAMP_DIGITS \
                or not timestamp.isascii() or not timestamp.isdigit() \
                or not signature.startswith("sha256="):
            return "missing_signature"
        try:
            ts = int(timestamp)
        except ValueError:
            return "missing_signature"
        if abs(self._clock() - ts) > self._max_age:
            return "stale_timestamp"
        expected = hmac.new(
            self._secret.encode(), timestamp.encode() + b"." + body,
            hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature[len("sha256="):], expected):
            return "bad_signature"
        return None

    # -- payload contract ---------------------------------------------------
    def _validate(self, payload):
        """None when acceptable, else a rejection reason.

        Strict type gate first, no falsy coercion: a field that is
        present must have its contract type, a missing field is the
        only way to get the default.
        """
        if not isinstance(payload, dict) \
                or payload.get("type") != "octopus.wake":
            return "bad_type"
        if _exceeds_depth(payload):
            return "payload_too_deep"
        if "agent_id" in payload \
                and not isinstance(payload["agent_id"], str):
            return "bad_agent_id"
        if "tenant_id" in payload \
                and not isinstance(payload["tenant_id"], str):
            return "bad_tenant_id"
        if self._agent_id and payload.get("agent_id") != self._agent_id:
            return "wrong_agent"
        # Content-free at any depth (e.g. meta.text), not just top level.
        stack = [payload]
        while stack:
            item = stack.pop()
            if isinstance(item, dict):
                if any(field in item for field in _CONTENT_FIELDS):
                    return "content_not_allowed"
                stack.extend(item.values())
            elif isinstance(item, list):
                stack.extend(item)
        if "task_ids" in payload:
            task_ids = payload["task_ids"]
            if not isinstance(task_ids, list) \
                    or not all(isinstance(t, str) and t for t in task_ids):
                return "bad_task_ids"
        else:
            task_ids = []
        if "reasons" in payload:
            reasons = payload["reasons"]
            if not isinstance(reasons, list) \
                    or not all(isinstance(r, str) for r in reasons):
                return "bad_reasons"
        else:
            reasons = []
        if "isolated" in payload \
                and not isinstance(payload["isolated"], bool):
            return "bad_isolated"
        if "test_id" in payload and (
                not isinstance(payload["test_id"], str)
                or not payload["test_id"]):
            return "bad_test_id"
        if "task_id" in payload and payload["task_id"] is not None \
                and not isinstance(payload["task_id"], str):
            return "bad_task_id"
        if "count" in payload:
            count = payload["count"]
            if isinstance(count, bool) or not isinstance(count, int) \
                    or count < 1:
                return "bad_count"
        if _is_isolated(payload):
            test_id = payload.get("test_id")
            if not isinstance(test_id, str) or not test_id \
                    or task_ids != [test_id] \
                    or payload.get("task_id") != test_id \
                    or payload.get("count") != 1:
                return "not_single_task_isolated"
        elif "test_id" in payload:
            # A test id without the isolation flag is an inconsistent
            # flag shape; fail closed instead of treating it as a
            # normal merged wake.
            return "not_single_task_isolated"
        return None

    # -- main entry ---------------------------------------------------------
    def handle(self, body, headers, action):
        """Process one webhook delivery.

        ``action(payload)`` runs at most once per event identity, ever
        (including across restarts and live instances): (agent_id,
        test_id) for isolated test wakes, the exact body otherwise.
        Returns a dict with ``status`` in {accepted, duplicate,
        rejected}, ``actions`` (0 or 1) and the deterministic
        ``ack_id`` for accepted/duplicate deliveries. Malformed
        body/headers shapes are rejected, never raised.
        """
        if isinstance(body, str):
            body = body.encode()
        elif isinstance(body, (bytearray, memoryview)):
            body = bytes(body)
        elif not isinstance(body, bytes):
            return _rejected("bad_body")
        if headers is None:
            headers = {}
        elif not isinstance(headers, Mapping):
            return _rejected("bad_headers")
        reason = self._verify(body, headers)
        if reason:
            return _rejected(reason)
        try:
            payload = json.loads(body.decode())
        except (ValueError, UnicodeDecodeError, RecursionError):
            # ~100k-deep nested body: RecursionError from the codec
            # is a malformed body, rejected like bad JSON.
            return _rejected("bad_json")
        reason = self._validate(payload)
        if reason:
            return _rejected(reason)
        if _is_isolated(payload):
            # Repeat isolated POSTs differ only in occurred_at; identity
            # is the single test task, so replay dedups across restarts.
            identity = "isolated\x00%s\x00%s" % (
                payload.get("agent_id") or "", payload.get("test_id"))
            event_key = hashlib.sha256(identity.encode()).hexdigest()
        else:
            event_key = hashlib.sha256(body).hexdigest()
        ack_id = "ack-" + event_key[:32]
        with self._state_lock() as locked:
            if not locked or not self._reload_locked():
                return _rejected("bad_state")
            if event_key in self._state["events"]:
                return {"status": "duplicate", "reason": None,
                        "actions": 0, "stored": False,
                        "ack_id": ack_id}
            # Record before acting: a crash after this save replays
            # as a duplicate (0 actions), never a second execution.
            self._state["events"][event_key] = {
                "ack_id": ack_id, "acked": False,
                "task_ids": list(payload.get("task_ids") or []),
            }
            try:
                self._save_locked()
            except (ValueError, RecursionError):
                # Poisoned/deep state: reject bad_state, never
                # raise out of handle(); roll back the phantom.
                del self._state["events"][event_key]
                return _rejected("bad_state")
            except BaseException:
                # Not persisted and not acted: roll back so a retry
                # can still act once instead of deduping a phantom.
                del self._state["events"][event_key]
                raise
        action(payload)
        return {"status": "accepted", "reason": None, "actions": 1,
                "stored": True, "ack_id": ack_id}

    def ack(self, ack_id):
        """Record an ACK once; retries return the same result.

        Returns {"status": "acked"|"already_acked"|"unknown"|
        "bad_state", "stored": bool, ...}; a retry is
        ``stored=False``. A poisoned state file (swapped in after
        construction) returns ``bad_state`` with zero side effects,
        exactly like ``handle``/``reply_once``, never raises.
        """
        with self._state_lock() as locked:
            if not locked or not self._reload_locked():
                return {"status": "bad_state", "stored": False,
                        "ack_id": ack_id}
            for event in self._state["events"].values():
                if event.get("ack_id") == ack_id:
                    if event.get("acked"):
                        return {"status": "already_acked",
                                "stored": False, "ack_id": ack_id}
                    event["acked"] = True
                    try:
                        self._save_locked()
                    except BaseException:
                        event["acked"] = False
                        raise
                    return {"status": "acked", "stored": True,
                            "ack_id": ack_id}
        return {"status": "unknown", "stored": False, "ack_id": ack_id}

    def reply_once(self, task_id, reply_key, send):
        """Send a reply at most once per (task_id, reply_key).

        ``send()`` returns a JSON-serializable result kept for repeats;
        a repeat never calls ``send`` again, even after a restart or
        from another live instance, and reports ``stored=False``.
        Pass ``reply_key`` as the Hub idempotency_key inside ``send``
        (see module docstring).

        The key is claimed in the state file under lock, the lock is
        released while ``send`` runs (so a send re-entering ``ack`` or
        ``reply_once`` cannot deadlock), then the result is recorded
        under lock after reloading, so records written re-entrantly
        or by another instance during the send are preserved. A crash
        mid-send leaves the claim behind: repeats report duplicate
        with a ``pending_reply`` placeholder instead of resending.

        A poisoned state file returns ``bad_state`` instead of
        raising, like the other entries: before the claim,
        ``{"status": "bad_state", "stored": False, "sent": False,
        "result": None}`` and ``send`` is never called; if the state
        is poisoned while ``send`` runs, the final record returns
        ``sent: True`` with the send result (delivered but not
        recorded -- the caller must not retry). A ``send`` that
        raises still propagates its own exception even when the
        cleanup reload finds poison.
        """
        key = f"{task_id}\x00{reply_key}"
        with self._state_lock() as locked:
            if not locked or not self._reload_locked():
                return {"status": "bad_state", "stored": False,
                        "sent": False, "result": None}
            if key in self._state["replies"]:
                return {"status": "duplicate", "stored": False,
                        "result": self._state["replies"][key]}
            self._state["replies"][key] = dict(_PENDING_REPLY)
            try:
                self._save_locked()
            except BaseException:
                del self._state["replies"][key]
                raise
        try:
            result = send()
        except BaseException as send_exc:
            # Nothing was sent: release the claim so a retry can send.
            # Poison found by the cleanup reload must never mask the
            # send exception: skip the release, flag it, re-raise.
            with self._state_lock() as locked:
                if locked and self._reload_locked():
                    if self._state["replies"].get(key) == _PENDING_REPLY:
                        del self._state["replies"][key]
                        try:
                            self._save_locked()
                        except OSError:
                            pass  # claim stays; never resend blindly
                else:
                    try:
                        send_exc.cleanup_failed = True
                    except Exception:
                        pass
            raise
        try:
            if _exceeds_depth(result, _MAX_STRUCTURE_NODES,
                              _MAX_RESULT_DEPTH):
                raise ValueError("reply result nested too deep")
            json.dumps(result)
            kept = result
        except (TypeError, ValueError, RecursionError):
            # Sent already: keep a placeholder so a repeat can never
            # resend, even though the result itself is not storable.
            kept = {"unserializable_result": True}
        with self._state_lock() as locked:
            if not locked or not self._reload_locked():
                # Send already happened; the poisoned file is left
                # untouched and the result is reported as delivered
                # but unrecorded so the caller does not retry.
                return {"status": "bad_state", "stored": False,
                        "sent": True, "result": result}
            current = self._state["replies"].get(key)
            if key in self._state["replies"] and current != _PENDING_REPLY:
                # Completed by someone else while we sent (claim was
                # externally cleared); Hub idempotency_key deduped the
                # actual post, keep the first recorded result.
                return {"status": "duplicate", "stored": False,
                        "result": current}
            self._state["replies"][key] = kept
            try:
                self._save_locked()
            except ValueError:
                # Send already happened and the result passed its
                # own gate: never raise after delivery (#326 B4).
                # Store the placeholder so a repeat dedups instead
                # of resending; the caller still gets the result.
                self._state["replies"][key] = {
                    "unserializable_result": True}
                try:
                    self._save_locked()
                except BaseException:
                    self._state["replies"][key] = dict(_PENDING_REPLY)
                    raise
            except BaseException:
                # Send already happened; keep the on-disk claim so a
                # repeat can never resend locally either.
                self._state["replies"][key] = dict(_PENDING_REPLY)
                raise
        return {"status": "sent", "stored": True, "result": result}
