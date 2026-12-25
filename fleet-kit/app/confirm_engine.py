"""#dr55ju MCP write-confirmation timeout skeleton. Times are epoch seconds (float).
Persistence: JSON file with atomic replace (production: DB rows + CAS)."""
import json, os, threading

REMIND_EVERY = 4 * 3600
DEADLINE = 24 * 3600
ENVELOPE_FIELDS = ("envelope_id", "requester", "action", "payload_hash")  # D envelope


class ConfirmEngine:
    def __init__(self, store_path, registered_assignees, registered_envelopes, r01_check=None):
        self.store_path = store_path
        self.assignees = set(registered_assignees)
        self.envelopes = set(registered_envelopes)
        self.r01_check = r01_check  # R-01 fail-closed: missing hook rejects confirm, no bypass
        self._lock = threading.Lock()
        self._reqs = {}
        if store_path and os.path.exists(store_path):
            with open(store_path) as f:
                self._reqs = json.load(f)

    def _save(self):
        if not self.store_path:
            return
        tmp = self.store_path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(self._reqs, f)
        os.replace(tmp, self.store_path)

    def create(self, req_id, envelope, assignee, now):
        with self._lock:
            if req_id in self._reqs:
                return self._reqs[req_id]  # idempotent create
            req = {"req_id": req_id, "envelope": envelope, "assignee": assignee,
                   "state": "pending", "created_at": now, "deadline": now + DEADLINE,
                   "reminded_slots": [], "reassign_history": [],
                   "decided_at": None, "decided_by": None, "decision_source": None,
                   "reason": None, "version": 0}
            bad_envelope = (not isinstance(envelope, dict)
                            or any(not isinstance(envelope.get(k), str)
                                   or not envelope.get(k).strip() for k in ENVELOPE_FIELDS)
                            or envelope.get("envelope_id") not in self.envelopes)
            if bad_envelope or assignee not in self.assignees:
                req.update(state="rejected", decided_at=now, decision_source="default_deny",
                           reason="UNREGISTERED")
            self._reqs[req_id] = req
            self._save()
            return req

    def _terminal(self, req, state, by, source, now, reason=None):
        req.update(state=state, decided_at=now, decided_by=by,
                   decision_source=source, reason=reason)
        req["version"] += 1
        self._save()
        return req

    def decide(self, req_id, actor, decision, now):
        """decision: confirm|reject. First terminal wins; confirm at/after deadline loses."""
        with self._lock:
            req = self._reqs.get(req_id)
            if req is None:
                return {"req_id": req_id, "state": "rejected", "reason": "UNKNOWN_REQ"}
            if req["state"] != "pending":
                return req  # already terminal, first wins
            if now >= req["deadline"]:
                return self._terminal(req, "timeout_rejected", "system", "timeout", now)
            if actor != req["assignee"]:
                return dict(req, error="NOT_ASSIGNEE")  # incl. old assignee after reassign
            if decision == "confirm":
                # B2 fail-closed: no hook / hook exception / non-True = reject.
                try:
                    r01_ok = callable(self.r01_check) and self.r01_check(req) is True
                except Exception:
                    r01_ok = False
                if not r01_ok:
                    return self._terminal(req, "rejected", actor, "r01", now, reason="R01")
            state = "confirmed" if decision == "confirm" else "rejected"
            return self._terminal(req, state, actor, decision, now)

    def tick(self, now):
        """Emit due 4h reminders (idempotent per slot) and 24h timeout rejections."""
        events = []
        with self._lock:
            for req in self._reqs.values():
                if req["state"] != "pending":
                    continue
                if now >= req["deadline"]:
                    self._terminal(req, "timeout_rejected", "system", "timeout", now)
                    events.append({"kind": "timeout_rejected", "req_id": req["req_id"], "at": now})
                    continue
                # B4: late tick backfills every due slot 1..5 once, in order
                # (no coalesce), idempotent via persisted reminded_slots.
                due = min(5, int((now - req["created_at"]) // REMIND_EVERY))
                changed = False
                for slot in range(1, due + 1):
                    if slot not in req["reminded_slots"]:
                        req["reminded_slots"].append(slot)
                        changed = True
                        events.append({"kind": "remind", "req_id": req["req_id"],
                                       "assignee": req["assignee"], "slot": slot, "at": now})
                if changed:
                    req["version"] += 1
                    self._save()
        return events

    def reassign(self, req_id, new_assignee, now, reason="absent"):
        """Assignee absent: reassign only, never release/confirm."""
        with self._lock:
            req = self._reqs.get(req_id)
            if req is None or req["state"] != "pending":
                return req
            if now >= req["deadline"]:  # B4: reassign past deadline = timeout terminal
                return self._terminal(req, "timeout_rejected", "system", "timeout", now)
            if new_assignee not in self.assignees:
                return dict(req, error="UNREGISTERED_ASSIGNEE")
            req["reassign_history"].append(
                {"from": req["assignee"], "to": new_assignee, "at": now, "reason": reason})
            req["assignee"] = new_assignee
            req["version"] += 1
            self._save()
            return req

    def get(self, req_id):
        return self._reqs.get(req_id)
