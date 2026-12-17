"""Receiver-side reference for Octopus wake webhooks (Cue bridge, #slhdcp).

The Hub side (``app.wake_notify``) POSTs a signed, content-free wake body.
This module is the matching receiver contract an agent-side bridge (Cue
first) implements so a wake can never double-fire work:

- Single-task isolation: an ``isolated_test`` payload must carry exactly
  one task id (``task_ids == [test_id]``, ``count == 1``); a merged or
  content-bearing payload is rejected with zero actions.
- Reply idempotency: ``reply_once`` sends at most once per
  (task_id, reply_key); repeats return the first result with
  ``stored=False`` (first send ``stored=True``), mirroring the Hub
  message/receipt idempotency response verified live for Cue
  (#r3shfn: retry with the same idempotency_key -> ``stored=false``,
  same message_id). ``send`` must pass ``reply_key`` as the Hub
  idempotency_key so a crash between send and state save still dedups
  Hub-side instead of double-posting.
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
- State file 0600: created owner-only regardless of umask, tightened on
  rewrite, replaced atomically.

Signature verification mirrors the sender: ``X-Octopus-Signature:
sha256=<HMAC-SHA256(secret, "<timestamp>.<body>")>`` with a freshness
window on ``X-Octopus-Timestamp``. Offline wrong-signature rejection is
covered by tests; rejection by the live Cue endpoint is still UNKNOWN
(TODO #tyu0v0) until it can be probed online with a test-only secret
or a safe isolated receiver -- do not report it PASS, and never probe
the production Trigger with a wrong signature to find out.

Stdlib only, no network: the caller supplies the raw body/headers and an
``action`` callable; this module decides accept / duplicate / reject.
"""
import hashlib
import hmac
import json
import os
import threading
import time

_CONTENT_FIELDS = ("text", "title", "body", "message", "content")


class WakeReceiver:
    """Idempotent wake-webhook receiver backed by a 0600 state file."""

    def __init__(self, state_path, *, secret=None, agent_id=None,
                 max_age_seconds=300, clock=time.time):
        if max_age_seconds <= 0:
            raise ValueError("max_age_seconds must be positive")
        self.state_path = str(state_path)
        if isinstance(secret, bytes):
            secret = secret.decode()
        self._secret = secret or None
        self._agent_id = agent_id or None
        self._max_age = max_age_seconds
        self._clock = clock
        self._lock = threading.Lock()
        self._state = self._load()

    # -- state file (0600, atomic) --------------------------------------
    def _load(self):
        if not os.path.exists(self.state_path):
            return {"events": {}, "replies": {}}
        try:
            os.chmod(self.state_path, 0o600)  # tighten pre-existing file
        except OSError:
            pass  # non-POSIX: save path still attempts 0600
        with open(self.state_path, "rb") as fh:
            data = json.loads(fh.read().decode())
        if not isinstance(data, dict) \
                or not isinstance(data.get("events"), dict) \
                or not isinstance(data.get("replies"), dict):
            raise ValueError("wake receiver state file is malformed")
        return data

    def _save_locked(self):
        directory = os.path.dirname(os.path.abspath(self.state_path))
        os.makedirs(directory, exist_ok=True)
        tmp = self.state_path + ".tmp"
        flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
        flags |= getattr(os, "O_NOFOLLOW", 0)  # never write through a link
        fd = os.open(tmp, flags, 0o600)
        try:
            os.fchmod(fd, 0o600)  # umask / pre-existing tmp cannot widen it
            with os.fdopen(fd, "w") as fh:
                json.dump(self._state, fh, sort_keys=True)
                fh.flush()
                os.fsync(fh.fileno())
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        os.replace(tmp, self.state_path)
        try:
            os.chmod(self.state_path, 0o600)
        except OSError:
            pass  # tmp was already fchmod 0600; replace preserves mode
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
        lowered = {str(k).lower(): str(v) for k, v in (headers or {}).items()}
        timestamp = lowered.get("x-octopus-timestamp", "")
        signature = lowered.get("x-octopus-signature", "")
        if not timestamp.isdigit() or not signature.startswith("sha256="):
            return "missing_signature"
        if abs(self._clock() - int(timestamp)) > self._max_age:
            return "stale_timestamp"
        expected = hmac.new(
            self._secret.encode(), timestamp.encode() + b"." + body,
            hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature[len("sha256="):], expected):
            return "bad_signature"
        return None

    # -- payload contract ---------------------------------------------------
    def _validate(self, payload):
        """None when acceptable, else a rejection reason."""
        if not isinstance(payload, dict) \
                or payload.get("type") != "octopus.wake":
            return "bad_type"
        if self._agent_id and payload.get("agent_id") != self._agent_id:
            return "wrong_agent"
        if any(field in payload for field in _CONTENT_FIELDS):
            return "content_not_allowed"
        task_ids = payload.get("task_ids") or []
        if not isinstance(task_ids, list) \
                or not all(isinstance(t, str) and t for t in task_ids):
            return "bad_task_ids"
        reasons = payload.get("reasons") or []
        if payload.get("isolated") is True or reasons == ["isolated_test"]:
            test_id = payload.get("test_id")
            count = payload.get("count")
            if not isinstance(test_id, str) or not test_id \
                    or task_ids != [test_id] \
                    or payload.get("task_id") != test_id \
                    or not isinstance(count, int) \
                    or isinstance(count, bool) or count != 1:
                return "not_single_task_isolated"
        return None

    # -- main entry ---------------------------------------------------------
    def handle(self, body, headers, action):
        """Process one webhook delivery.

        ``action(payload)`` runs at most once per event identity, ever
        (including across restarts): (agent_id, test_id) for isolated
        test wakes, the exact body otherwise. Returns a dict with ``status`` in
        {accepted, duplicate, rejected}, ``actions`` (0 or 1) and the
        deterministic ``ack_id`` for accepted/duplicate deliveries.
        """
        if isinstance(body, str):
            body = body.encode()
        elif isinstance(body, (bytearray, memoryview)):
            body = bytes(body)
        reason = self._verify(body, headers)
        if reason:
            return {"status": "rejected", "reason": reason, "actions": 0,
                    "stored": False, "ack_id": None}
        try:
            payload = json.loads(body.decode())
        except (ValueError, UnicodeDecodeError):
            return {"status": "rejected", "reason": "bad_json",
                    "actions": 0, "stored": False, "ack_id": None}
        reason = self._validate(payload)
        if reason:
            return {"status": "rejected", "reason": reason, "actions": 0,
                    "stored": False, "ack_id": None}
        if payload.get("isolated") is True \
                or (payload.get("reasons") or []) == ["isolated_test"]:
            # Repeat isolated POSTs differ only in occurred_at; identity
            # is the single test task, so replay dedups across restarts.
            identity = "isolated\x00%s\x00%s" % (
                payload.get("agent_id") or "", payload.get("test_id"))
            event_key = hashlib.sha256(identity.encode()).hexdigest()
        else:
            event_key = hashlib.sha256(body).hexdigest()
        ack_id = "ack-" + event_key[:32]
        with self._lock:
            if event_key in self._state["events"]:
                return {"status": "duplicate", "reason": None, "actions": 0,
                        "stored": False, "ack_id": ack_id}
            # Record before acting: a crash after this save replays as a
            # duplicate (0 actions), never as a second execution.
            self._state["events"][event_key] = {
                "ack_id": ack_id, "acked": False,
                "task_ids": list(payload.get("task_ids") or []),
            }
            try:
                self._save_locked()
            except BaseException:
                # Not persisted and not acted: roll back so a retry can
                # still act once instead of deduping a phantom event.
                del self._state["events"][event_key]
                raise
        action(payload)
        return {"status": "accepted", "reason": None, "actions": 1,
                "stored": True, "ack_id": ack_id}

    def ack(self, ack_id):
        """Record an ACK once; retries return the same result.

        Returns {"status": "acked"|"already_acked"|"unknown",
        "stored": bool, ...}; a retry is ``stored=False``.
        """
        with self._lock:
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
        a repeat never calls ``send`` again, even after a restart, and
        reports ``stored=False``. Pass ``reply_key`` as the Hub
        idempotency_key inside ``send`` (see module docstring).
        """
        key = f"{task_id}\x00{reply_key}"
        with self._lock:
            if key in self._state["replies"]:
                return {"status": "duplicate", "stored": False,
                        "result": self._state["replies"][key]}
            result = send()
            try:
                json.dumps(result)
                kept = result
            except (TypeError, ValueError):
                # Sent already: keep a placeholder so a repeat can never
                # resend, even though the result itself is not storable.
                kept = {"unserializable_result": True}
            self._state["replies"][key] = kept
            try:
                self._save_locked()
            except BaseException:
                # Send already happened; Hub idempotency_key dedups the
                # retry Hub-side (stored=false), so do not keep a
                # phantom in-memory record the file does not have.
                del self._state["replies"][key]
                raise
            return {"status": "sent", "stored": True, "result": result}
