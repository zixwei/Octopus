#!/usr/bin/env python3
"""Process Cue's Octopus wake hints through the authenticated Hub API.

A webhook is only a hint: its body never supplies task content or delivery
IDs. ``prepare`` fetches each listed task from Cue's configured Hub, verifies
its identity/tenant/assignment, and returns a leased action. The caller runs
the action with an idempotent handler, then calls ``complete``; only then are
Hub-provided delivery IDs ACKed. No network listener or background poller is
created here, and this module does not execute task text as instructions.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import stat
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None
    import msvcrt

EXPECTED_HUB = "https://octopus-hub.tail0ac420.ts.net"
EXPECTED_TENANT = "demo-tenant"
EXPECTED_AGENT = "cue"
DEFAULT_STATE_PATH = os.path.expanduser(
    "~/.config/cue-octopus/octopus-hub.json")
DEFAULT_PROCESSED_PATH = os.path.expanduser(
    "~/.config/cue-octopus/processed-notifications.json")
MAX_WAKE_BYTES = 64 * 1024
MAX_TASK_IDS_PER_WAKE = 200
DEFAULT_LEASE_SECONDS = 300
ACKABLE_STATUSES = frozenset({"pending", "undelivered"})
OPEN_TASK_STATUSES = frozenset({"submitted", "working"})


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class BridgeError(RuntimeError):
    """An invalid wake, state file, Hub response, or processing transition."""


class StateStore:
    """Atomic bridge state plus the existing processed-notifications list."""

    _thread_lock = threading.RLock()

    def __init__(self, path: str):
        self.path = os.path.abspath(os.path.expanduser(path))
        self.runtime_path = self.path + ".bridge-state.json"
        self.lock_path = self.runtime_path + ".lock"

    @contextlib.contextmanager
    def transaction(self):
        parent = os.path.dirname(self.path)
        os.makedirs(parent, mode=0o700, exist_ok=True)
        with self._thread_lock:
            flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
            try:
                lock_fd = os.open(self.lock_path, flags, 0o600)
            except OSError as exc:
                raise BridgeError("cannot open private state lock") from exc
            if hasattr(os, "fchmod"):
                os.fchmod(lock_fd, 0o600)
            try:
                if fcntl is not None:
                    fcntl.flock(lock_fd, fcntl.LOCK_EX)
                else:
                    if os.fstat(lock_fd).st_size == 0:
                        os.write(lock_fd, b"\0")
                    os.lseek(lock_fd, 0, os.SEEK_SET)
                    msvcrt.locking(lock_fd, msvcrt.LK_LOCK, 1)
                state = self._load()
                yield state
                self._save(state)
            finally:
                try:
                    if fcntl is not None:
                        fcntl.flock(lock_fd, fcntl.LOCK_UN)
                    else:
                        os.lseek(lock_fd, 0, os.SEEK_SET)
                        msvcrt.locking(lock_fd, msvcrt.LK_UNLCK, 1)
                finally:
                    os.close(lock_fd)

    def read(self):
        with self.transaction() as state:
            return json.loads(json.dumps(state))

    def _load(self):
        legacy = self._read_json(self.path, "processed notification")
        runtime = self._read_json(self.runtime_path, "bridge state")
        state = self._empty() if runtime is None else runtime
        if not isinstance(state, dict) or state.get("version") != 1:
            raise BridgeError("bridge state has an unsupported format")
        for field in ("processed_messages", "processed_tasks", "leases",
                      "ack_pending"):
            if field not in state:
                state[field] = [] if field == "processed_messages" else {}
        if not isinstance(state["processed_messages"], list):
            raise BridgeError("processed message index is invalid")
        if any(not isinstance(row, dict)
               for row in state["processed_messages"]):
            raise BridgeError("processed message record is invalid")
        if any(not isinstance(state[field], dict)
               for field in ("processed_tasks", "leases", "ack_pending")):
            raise BridgeError("processed state index is invalid")
        if any(not isinstance(row, dict)
               for field in ("leases", "ack_pending")
               for row in state[field].values()):
            raise BridgeError("lease or ACK record is invalid")
        legacy_rows = []
        if legacy is not None:
            if isinstance(legacy, list):
                legacy_rows = legacy
            elif (isinstance(legacy, dict)
                  and legacy.get("version") == 1
                  and isinstance(legacy.get("processed_messages"), list)):
                # Recover gracefully if an earlier development version wrote
                # the combined shape into this path.
                legacy_rows = legacy["processed_messages"]
            else:
                raise BridgeError("processed notification file has an invalid format")
        seen = {(row.get("task_id"), row.get("message_id"))
                for row in state["processed_messages"] if isinstance(row, dict)}
        for row in legacy_rows:
            if (not isinstance(row, dict)
                    or not isinstance(row.get("task_id"), str)
                    or not isinstance(row.get("message_id"), str)):
                continue
            key = (row["task_id"], row["message_id"])
            if key not in seen:
                state["processed_messages"].append(dict(row))
                seen.add(key)
        return state

    @staticmethod
    def _read_json(path, label):
        if not os.path.lexists(path):
            return None
        if os.path.islink(path):
            raise BridgeError(f"{label} file must not be a symlink")
        try:
            mode = stat.S_IMODE(os.stat(path).st_mode)
            if os.name == "posix" and mode & 0o077:
                raise BridgeError(f"{label} file permissions must be 0600")
            with open(path, "r", encoding="utf-8") as stream:
                return json.load(stream)
        except BridgeError:
            raise
        except (OSError, ValueError) as exc:
            raise BridgeError(f"{label} file is unreadable or invalid") from exc

    @staticmethod
    def _empty():
        return {"version": 1, "processed_messages": [],
                "processed_tasks": {}, "leases": {}, "ack_pending": {}}

    def _save(self, state):
        self._atomic_json(self.runtime_path, state, "bridge state")
        self._atomic_json(self.path, state["processed_messages"],
                          "processed notifications")

    @staticmethod
    def _atomic_json(path, value, label):
        parent = os.path.dirname(path)
        if os.path.islink(path):
            raise BridgeError(f"{label} file must not be a symlink")
        fd, temp_path = tempfile.mkstemp(prefix=".octopus-state-", dir=parent)
        try:
            if hasattr(os, "fchmod"):
                os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(value, stream, ensure_ascii=False,
                          separators=(",", ":"), sort_keys=True)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp_path, path)
            os.chmod(path, 0o600)
            if os.name == "posix":
                dir_fd = os.open(
                    parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
                try:
                    os.fsync(dir_fd)
                finally:
                    os.close(dir_fd)
        except OSError as exc:
            try:
                os.unlink(temp_path)
            except OSError:
                pass
            raise BridgeError(f"cannot atomically save private {label}") from exc


class CueOctopusBridge:
    """Cue-only wake processor. A caller supplies its task execution handler."""

    def __init__(self, state_path: str = DEFAULT_STATE_PATH,
                 processed_path: str = DEFAULT_PROCESSED_PATH,
                 request_fn=None, clock=None, lease_seconds: int = DEFAULT_LEASE_SECONDS):
        self.state_path = os.path.abspath(os.path.expanduser(state_path))
        self.store = StateStore(processed_path)
        self.processed_path = self.store.path
        self.request_fn = request_fn
        self.clock = clock or time.time
        self.lease_seconds = max(1, int(lease_seconds))

    def _identity(self):
        if os.path.islink(self.state_path):
            raise BridgeError("Hub state must not be a symlink")
        try:
            mode = stat.S_IMODE(os.stat(self.state_path).st_mode)
            if os.name == "posix" and mode & 0o077:
                raise BridgeError("Hub state permissions must be 0600")
            with open(self.state_path, "r", encoding="utf-8") as stream:
                state = json.load(stream)
        except BridgeError:
            raise
        except (OSError, ValueError) as exc:
            raise BridgeError("Hub state is unreadable or invalid") from exc
        if (not isinstance(state, dict)
                or state.get("hub") != EXPECTED_HUB
                or state.get("agent_id") != EXPECTED_AGENT
                or state.get("tenant_id") != EXPECTED_TENANT
                or not isinstance(state.get("agent_key"), str)
                or not state["agent_key"]):
            raise BridgeError("Hub URL or Cue identity does not match")
        return state

    def _request(self, method, path, body=None, *, timeout=30):
        identity = self._identity()
        try:
            if self.request_fn is not None:
                status, data = self.request_fn(
                    method, path, body, hub=EXPECTED_HUB,
                    key=identity["agent_key"], timeout=timeout)
            else:
                raw = None if body is None else json.dumps(body).encode("utf-8")
                request = urllib.request.Request(
                    EXPECTED_HUB + path, data=raw, method=method,
                    headers={"Accept": "application/json",
                             "Content-Type": "application/json",
                             "X-API-Key": identity["agent_key"]})
                opener = urllib.request.build_opener(
                    urllib.request.ProxyHandler({}), _NoRedirect())
                with opener.open(request, timeout=timeout) as response:
                    status = response.status
                    payload = response.read()
                data = json.loads(payload.decode("utf-8")) if payload else {}
        except urllib.error.HTTPError as exc:
            status = exc.code
            try:
                payload = exc.read()
                data = json.loads(payload.decode("utf-8")) if payload else {}
            except (OSError, ValueError, UnicodeDecodeError):
                data = {}
        except Exception as exc:
            raise BridgeError(f"Hub request could not complete: {method} {path}") from exc
        if not isinstance(status, int) or not 200 <= status < 300:
            raise BridgeError(f"Hub returned HTTP {status} for {method} {path}")
        return data

    @staticmethod
    def _task_path(task_id):
        return "/tasks/" + urllib.parse.quote(task_id, safe="")

    @staticmethod
    def _validate_wake(wake):
        if isinstance(wake, (str, bytes, bytearray)):
            byte_length = len(wake) if not isinstance(wake, str) else len(
                wake.encode("utf-8"))
            if byte_length > MAX_WAKE_BYTES:
                raise BridgeError("wake body is too large")
            try:
                wake = json.loads(wake)
            except (ValueError, UnicodeDecodeError) as exc:
                raise BridgeError("wake body is not valid JSON") from exc
        if not isinstance(wake, dict):
            raise BridgeError("wake body must be a JSON object")
        if (wake.get("type") != "octopus.wake"
                or wake.get("tenant_id") != EXPECTED_TENANT
                or wake.get("agent_id") != EXPECTED_AGENT):
            raise BridgeError("wake identity does not match Cue")
        raw_ids = wake.get("task_ids")
        if raw_ids is None:
            raw_ids = []
        elif not isinstance(raw_ids, list):
            raise BridgeError("task_ids must be a list")
        single_id = wake.get("task_id")
        if single_id is not None:
            raw_ids = [*raw_ids, single_id]
        task_ids = []
        for task_id in raw_ids:
            if (not isinstance(task_id, str) or not task_id
                    or len(task_id) > 256):
                raise BridgeError("wake contains an invalid task id")
            if task_id not in task_ids:
                task_ids.append(task_id)
        if not task_ids:
            raise BridgeError("wake contains no task id")
        if len(task_ids) > MAX_TASK_IDS_PER_WAKE:
            raise BridgeError("wake contains too many task ids")
        return task_ids

    @staticmethod
    def _processed_message(state, task_id, message_id):
        return any(row.get("task_id") == task_id
                   and row.get("message_id") == message_id
                   for row in state["processed_messages"])

    def _lease_action(self, state, *, task_id, work_key, kind, task,
                      messages, delivery_ids, delivery_refs,
                      idempotency_key):
        now = self.clock()
        existing = state["leases"].get(work_key)
        if existing and float(existing.get("expires_at", 0)) > now:
            return None
        token = uuid.uuid4().hex
        state["leases"][work_key] = {
            "lease_token": token,
            "task_id": task_id,
            "kind": kind,
            "message_ids": [m["message_id"] for m in messages],
            "delivery_ids": delivery_ids,
            "delivery_refs": delivery_refs,
            "expires_at": now + self.lease_seconds,
        }
        action = {
            "task_id": task_id,
            "kind": kind,
            "task": task,
            "messages": messages,
            "delivery_ids": list(delivery_ids),
            "delivery_refs": list(delivery_refs),
            "lease_token": token,
            "lease_expires_at": now + self.lease_seconds,
            "idempotency_key": idempotency_key,
        }
        return action

    def _get_task(self, task_id):
        task_path = self._task_path(task_id)
        task = self._request("GET", task_path)
        if not isinstance(task, dict):
            raise BridgeError("Hub task response is not an object")
        if task.get("task_id") != task_id:
            raise BridgeError("Hub task identity does not match requested task")
        if task.get("tenant_id") != EXPECTED_TENANT:
            raise BridgeError("Hub task tenant does not match Cue")
        return task

    def _get_deliveries(self, task_id):
        task_path = self._task_path(task_id)
        ledger = self._request("GET", task_path + "/ledger")
        if (not isinstance(ledger, dict) or ledger.get("task_id") != task_id
                or not isinstance(ledger.get("deliveries"), list)):
            raise BridgeError("Hub task ledger identity or shape is invalid")
        return ledger["deliveries"]

    def _get_incoming_messages(self, task_id):
        """Return authenticated Hub messages addressed to Cue by others."""
        task_path = self._task_path(task_id)
        messages = self._request("GET", task_path + "/messages")
        if not isinstance(messages, list):
            raise BridgeError("Hub messages response is not a list")
        incoming = []
        seen_message_ids = set()
        for message in messages:
            if not isinstance(message, dict):
                raise BridgeError("Hub message response contains an invalid row")
            if message.get("recipient_agent_id") != EXPECTED_AGENT:
                continue
            sender = message.get("sender_agent_id")
            if not isinstance(sender, str) or not sender:
                raise BridgeError("Hub message sender identity is missing")
            if (not isinstance(message.get("message_id"), str)
                    or not message["message_id"]
                    or message.get("task_id") != task_id
                    or message.get("tenant_id") != EXPECTED_TENANT):
                raise BridgeError("Hub message identity does not match task")
            if sender != EXPECTED_AGENT:
                message_id = message["message_id"]
                if message_id not in seen_message_ids:
                    incoming.append(message)
                    seen_message_ids.add(message_id)
        return incoming

    @staticmethod
    def _valid_delivery(row, *, task_id, kind=None, ref_id=None,
                        require_ackable=True):
        return (
            isinstance(row, dict)
            and isinstance(row.get("delivery_id"), str)
            and bool(row.get("delivery_id"))
            and row.get("tenant_id") == EXPECTED_TENANT
            and row.get("task_id") == task_id
            and row.get("recipient_agent_id") == EXPECTED_AGENT
            and (not require_ackable or row.get("status") in ACKABLE_STATUSES)
            and (kind is None or row.get("kind") == kind)
            and (ref_id is None or row.get("ref_id") == ref_id)
        )

    def _retry_pending_acks(self, task_id, message_id=None):
        state = self.store.read()
        candidates = []
        for work_key, row in state["ack_pending"].items():
            if row.get("task_id") != task_id:
                continue
            if message_id and row.get("message_id") != message_id:
                continue
            for delivery in row.get("delivery_refs", []):
                delivery_id = delivery.get("delivery_id")
                if (delivery_id and not any(
                        item.get("delivery_id") == delivery_id
                        for item in candidates)):
                    candidates.append(delivery)
        errors = []
        for delivery in candidates:
            delivery_id = delivery["delivery_id"]
            try:
                self._ack(task_id, delivery)
                self._remove_ack_pending(task_id, delivery_id)
            except BridgeError as exc:
                errors.append(str(exc))
        return {"retried": [row["delivery_id"] for row in candidates],
                "errors": errors}

    def _ack(self, task_id, expected):
        delivery_id = expected.get("delivery_id") if isinstance(expected, dict) else None
        if not isinstance(delivery_id, str) or not delivery_id:
            raise BridgeError("invalid delivery id; refusing ACK")
        matches = [row for row in self._get_deliveries(task_id)
                   if row.get("delivery_id") == delivery_id]
        if len(matches) != 1 or not self._valid_delivery(
                matches[0], task_id=task_id, kind=expected.get("kind"),
                ref_id=expected.get("ref_id"), require_ackable=False):
            raise BridgeError("delivery identity changed; refusing ACK")
        if matches[0].get("status") == "acked":
            return {"stored": False, "delivery": matches[0]}
        if matches[0].get("status") not in ACKABLE_STATUSES:
            raise BridgeError("delivery is not ACKable")
        path = "/deliveries/" + urllib.parse.quote(delivery_id, safe="") + "/ack"
        result = self._request("POST", path)
        if not isinstance(result, dict):
            raise BridgeError("Hub ACK response is invalid")
        delivery = result.get("delivery")
        if (not isinstance(delivery, dict)
                or delivery.get("delivery_id") != delivery_id
                or delivery.get("task_id") != task_id
                or delivery.get("recipient_agent_id") != EXPECTED_AGENT
                or delivery.get("tenant_id") != EXPECTED_TENANT
                or delivery.get("kind") != expected.get("kind")
                or delivery.get("ref_id") != expected.get("ref_id")
                or delivery.get("status") != "acked"):
            raise BridgeError("Hub ACK returned a mismatched delivery")
        return result

    def _remove_ack_pending(self, task_id, delivery_id):
        with self.store.transaction() as state:
            for work_key, row in list(state["ack_pending"].items()):
                if row.get("task_id") != task_id:
                    continue
                row["delivery_refs"] = [
                    value for value in row.get("delivery_refs", [])
                    if value.get("delivery_id") != delivery_id]
                if not row["delivery_refs"]:
                    state["ack_pending"].pop(work_key, None)

    def prepare(self, wake, *, already_handled_message_ids=()):
        """Verify listed tasks and return actions leased for one handler.

        ``already_handled_message_ids`` may contain message IDs the current
        conversation has already completed. Those are durably recorded and
        only their Hub-owned pending/undelivered deliveries are ACKed.
        """
        task_ids = self._validate_wake(wake)
        current_session_done = set(already_handled_message_ids or ())
        actions, skipped, ack_results = [], [], []
        verified = []

        # Preflight every task before creating any lease or ACKing anything.
        for task_id in task_ids:
            task = self._get_task(task_id)
            assigned_to_cue = task.get("agent_id") == EXPECTED_AGENT
            created_by_cue = task.get("created_by_agent_id") == EXPECTED_AGENT
            if not assigned_to_cue and not created_by_cue:
                skipped.append(task_id)
                continue
            if assigned_to_cue:
                if task.get("status") not in OPEN_TASK_STATUSES:
                    verified.append((task_id, task, "closed", [], []))
                    continue
                deliveries = self._get_deliveries(task_id)
                messages = self._get_incoming_messages(task_id)
                verified.append((task_id, task, "task", deliveries, messages))
                continue

            messages = self._get_incoming_messages(task_id)
            deliveries = self._get_deliveries(task_id) if messages else []
            verified.append((task_id, task, "reply", deliveries, messages))

        for task_id, task, work_type, deliveries, messages in verified:
            if work_type == "closed":
                ack_results.append(self._retry_pending_acks(task_id))
                skipped.append(task_id)
                continue
            incoming, previously_handled, session_handled = [], [], []
            state = self.store.read()
            for message in messages:
                message_id = message["message_id"]
                if message_id in current_session_done:
                    session_handled.append(message)
                elif self._processed_message(state, task_id, message_id):
                    previously_handled.append(message)
                else:
                    incoming.append(message)

            for message in session_handled + previously_handled:
                message_id = message["message_id"]
                if message in session_handled:
                    with self.store.transaction() as locked_state:
                        if not self._processed_message(
                                locked_state, task_id, message_id):
                            locked_state["processed_messages"].append({
                                "task_id": task_id,
                                "message_id": message_id,
                                "processed_at": datetime.now(timezone.utc).isoformat(),
                                "reply_message_id": None,
                                "source": "current_session",
                            })
                related = [d for d in deliveries if self._valid_delivery(
                    d, task_id=task_id, kind="message", ref_id=message_id)]
                self._store_ack_pending(
                    "message:" + task_id + ":" + message_id,
                    task_id, message_id, related)
                ack_results.append(self._retry_pending_acks(task_id, message_id))

            if work_type == "task":
                dispatch_rows = [d for d in deliveries if self._valid_delivery(
                    d, task_id=task_id, kind="dispatch", require_ackable=False)]
                dispatch_ids = sorted({d["delivery_id"] for d in dispatch_rows})
                if dispatch_ids:
                    work_key = "task:" + task_id + ":" + ",".join(dispatch_ids)
                else:
                    revision = str(task.get("updated_at") or task.get("status") or "")
                    work_key = "task:" + task_id + ":" + hashlib.sha256(
                        revision.encode("utf-8")).hexdigest()
                state = self.store.read()
                task_done = work_key in state["processed_tasks"]
                if not task_done:
                    dispatch_refs = [d for d in dispatch_rows
                                     if d.get("status") in ACKABLE_STATUSES]
                    message_refs = [d for message in incoming
                                    for d in deliveries if self._valid_delivery(
                                        d, task_id=task_id, kind="message",
                                        ref_id=message["message_id"])]
                    refs_by_id = {d["delivery_id"]: d
                                  for d in dispatch_refs + message_refs}
                    refs = list(refs_by_id.values())
                    ids = list(dict.fromkeys(d["delivery_id"] for d in refs
                                             if d.get("status") in ACKABLE_STATUSES))
                    refs = [{"delivery_id": d["delivery_id"],
                             "kind": d["kind"], "ref_id": d["ref_id"]}
                            for d in refs if d["delivery_id"] in ids]
                    with self.store.transaction() as locked_state:
                        action = self._lease_action(
                            locked_state, task_id=task_id, work_key=work_key,
                            kind="task", task=task, messages=incoming,
                            delivery_ids=ids, delivery_refs=refs,
                            idempotency_key="octopus-task:" + hashlib.sha256(
                                work_key.encode("utf-8")).hexdigest())
                    if action:
                        action["work_key"] = work_key
                        actions.append(action)
                    else:
                        skipped.append(task_id)
                    continue
                # After the assigned task is complete, every new incoming
                # message is separate work; never let the task lease hide it.

            for message in incoming:
                message_id = message["message_id"]
                work_key = "message:" + task_id + ":" + message_id
                related = [d for d in deliveries if self._valid_delivery(
                    d, task_id=task_id, kind="message", ref_id=message_id)]
                delivery_ids = list(dict.fromkeys(
                    d["delivery_id"] for d in related
                    if d.get("status") in ACKABLE_STATUSES))
                delivery_refs = [
                    {"delivery_id": d["delivery_id"], "kind": d["kind"],
                     "ref_id": d["ref_id"]}
                    for d in related if d["delivery_id"] in delivery_ids]
                with self.store.transaction() as locked_state:
                    action = self._lease_action(
                        locked_state, task_id=task_id, work_key=work_key,
                        kind="reply", task=task, messages=[message],
                        delivery_ids=delivery_ids, delivery_refs=delivery_refs,
                        idempotency_key="octopus-message:" + hashlib.sha256(
                            work_key.encode("utf-8")).hexdigest())
                if action:
                    action["work_key"] = work_key
                    actions.append(action)
                else:
                    skipped.append(task_id)

            if not incoming:
                ack_results.append(self._retry_pending_acks(task_id))

        return {"actions": actions, "skipped_task_ids": skipped,
                "ack_retries": ack_results}

    def _store_ack_pending(self, work_key, task_id, message_id, delivery_refs):
        if not delivery_refs:
            return
        with self.store.transaction() as state:
            old = state["ack_pending"].get(work_key, {})
            merged = {row.get("delivery_id"): row
                      for row in old.get("delivery_refs", [])
                      if isinstance(row, dict) and row.get("delivery_id")}
            for row in delivery_refs:
                if isinstance(row, dict) and row.get("delivery_id"):
                    merged[row["delivery_id"]] = {
                        "delivery_id": row["delivery_id"],
                        "kind": row.get("kind"), "ref_id": row.get("ref_id"),
                    }
            state["ack_pending"][work_key] = {
                "task_id": task_id,
                "message_id": message_id,
                "delivery_refs": list(merged.values()),
            }

    def renew(self, lease_token):
        """Extend the caller's current lease; stale tokens are fenced out."""
        now = self.clock()
        updated = False
        with self.store.transaction() as state:
            for row in state["leases"].values():
                if row.get("lease_token") == lease_token:
                    if float(row.get("expires_at", 0)) <= now:
                        break
                    row["expires_at"] = now + self.lease_seconds
                    updated = True
                    break
        if not updated:
            raise BridgeError("lease expired or was replaced")
        return now + self.lease_seconds

    def release(self, lease_token):
        """Release a failed handler's lease so the same work can be retried."""
        removed = False
        with self.store.transaction() as state:
            for work_key, row in list(state["leases"].items()):
                if row.get("lease_token") == lease_token:
                    state["leases"].pop(work_key, None)
                    removed = True
                    break
        return removed

    def complete(self, task_id, lease_token, *, result=None):
        """Persist successful work, then ACK only exact Hub-owned deliveries.

        ``result`` may include ``reply_message_id`` or a map named
        ``reply_message_ids`` keyed by received message id. If ACK fails,
        completion remains durable and the same wake retries ACK without
        invoking the handler again.
        """
        now = self.clock()
        result = result if isinstance(result, dict) else {}
        found_key = None
        lease = None
        refs = []
        with self.store.transaction() as state:
            for work_key, row in state["leases"].items():
                if row.get("lease_token") == lease_token:
                    found_key, lease = work_key, dict(row)
                    break
            if lease is None or lease.get("task_id") != task_id:
                raise BridgeError("lease token does not match task")
            if float(lease.get("expires_at", 0)) <= now:
                state["leases"].pop(found_key, None)
                raise BridgeError("lease expired; refusing stale completion")
            state["leases"].pop(found_key, None)
            completed_at = datetime.now(timezone.utc).isoformat()
            if lease.get("kind") == "task":
                state["processed_tasks"][found_key] = {
                    "task_id": task_id,
                    "processed_at": completed_at,
                    "delivery_ids": lease.get("delivery_ids", []),
                }
                for message_id in lease.get("message_ids", []):
                    if not self._processed_message(state, task_id, message_id):
                        state["processed_messages"].append({
                            "task_id": task_id,
                            "message_id": message_id,
                            "processed_at": completed_at,
                            "reply_message_id": None,
                            "source": "assigned_task_action",
                        })
            else:
                reply_map = result.get("reply_message_ids") or {}
                for message_id in lease.get("message_ids", []):
                    reply_id = reply_map.get(message_id)
                    if reply_id is None:
                        reply_id = result.get("reply_message_id")
                    if not self._processed_message(state, task_id, message_id):
                        state["processed_messages"].append({
                            "task_id": task_id,
                            "message_id": message_id,
                            "processed_at": completed_at,
                            "reply_message_id": reply_id,
                        })
            delivery_ids = list(dict.fromkeys(lease.get("delivery_ids", [])))
            if delivery_ids:
                refs = [row for row in lease.get("delivery_refs", [])
                        if row.get("delivery_id") in delivery_ids]
                state["ack_pending"][found_key] = {
                    "task_id": task_id,
                    "message_id": (lease.get("message_ids") or [None])[0],
                    "delivery_refs": refs,
                }

        acked, errors = [], []
        for delivery in refs if delivery_ids else []:
            delivery_id = delivery["delivery_id"]
            try:
                self._ack(task_id, delivery)
                self._remove_ack_pending(task_id, delivery_id)
                acked.append(delivery_id)
            except BridgeError as exc:
                errors.append(str(exc))
        if errors:
            raise BridgeError("work is stored, but Hub ACK needs retry: "
                              + "; ".join(errors))
        return {"task_id": task_id, "completed": True,
                "acked_deliveries": acked}


def process_wake(wake, handler, *, bridge=None,
                 already_handled_message_ids=()):
    """Run verified wake actions with a caller-owned, idempotent handler.

    The handler must treat task/message text as data, use the provided
    ``idempotency_key`` for any Hub-visible side effect, return only after
    its work is durable, and raise on failure. The bridge never interprets
    task prose or creates replies/files on its own.
    """
    bridge = bridge or CueOctopusBridge()
    prepared = bridge.prepare(
        wake, already_handled_message_ids=already_handled_message_ids)
    results = []
    for action in prepared["actions"]:
        try:
            result = handler(action)
        except Exception:
            bridge.release(action["lease_token"])
            raise
        results.append(bridge.complete(
            action["task_id"], action["lease_token"], result=result))
    return {**prepared, "results": results}
