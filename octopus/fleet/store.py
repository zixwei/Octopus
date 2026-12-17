"""File persistence in JSON, with a file lock and a change fingerprint.

B5: pickle is gone. Anyone who can write the state file could otherwise
run arbitrary code on load, and a sweep running beside a live Board could
silently lose updates (last write wins, no version check, temp file left
behind on a failed write). This store writes JSON only, takes an
exclusive flock while saving, and refuses to save over a file that
changed since it was loaded (pass the fingerprint returned by load()).
A corrupt or non-JSON file is rejected, never loaded in part.
"""
from __future__ import annotations
import hashlib
import json
import os
import tempfile
from datetime import datetime, timezone

from .models import (AgentStatus, TaskStatus, migrate_task_status, AttemptStatus, ActionKind, CardStatus,
                     Attempt, Snapshot, Event, Task, Heartbeat, Question, ActionCard, Instruction, Conclusion)

_KEYS = ("tasks", "status_table", "questions", "cards", "_q_seq", "_a_seq")
_FORMAT = "octopus-fleet-v1"


def _dt(v):
    return v.isoformat() if v is not None else None


def _parse_dt(v):
    return datetime.fromisoformat(v) if v else None


def _td(v):
    return v.total_seconds() if v is not None else None


def _parse_td(v):
    from datetime import timedelta
    return timedelta(seconds=v) if v is not None else None


def _enc_snapshot(s):
    return {"goal": s.goal, "acceptance": s.acceptance, "done": s.done,
            "failed": s.failed, "decisions": s.decisions, "blocker": s.blocker,
            "next_steps": s.next_steps, "cautions": s.cautions,
            "updated_at": _dt(s.updated_at), "updated_by": s.updated_by,
            "attempt_id": s.attempt_id}


def _dec_snapshot(d):
    return Snapshot(goal=d["goal"], acceptance=d["acceptance"], done=d["done"],
                    failed=d["failed"], decisions=d["decisions"], blocker=d["blocker"],
                    next_steps=d["next_steps"], cautions=d["cautions"],
                    updated_at=_parse_dt(d["updated_at"]), updated_by=d["updated_by"],
                    attempt_id=d["attempt_id"])


def _enc_task(t):
    return {"id": t.id, "title": t.title, "depends_on": t.depends_on,
            "status": t.status.value, "holder": t.holder,
            "current_attempt": t.current_attempt,
            "lease_expires": _dt(t.lease_expires),
            "lease_length": _td(t.lease_length),
            "attempts": [{"id": a.id, "role": a.role, "started_at": _dt(a.started_at),
                          "status": a.status.value, "ended_at": _dt(a.ended_at),
                          "note": a.note} for a in t.attempts],
            "snapshot": _enc_snapshot(t.snapshot),
            "events": [{"at": _dt(e.at), "role": e.role, "verb": e.verb,
                        "ref": e.ref, "detail": e.detail} for e in t.events],
            "method_failures": t.method_failures, "banned_methods": t.banned_methods,
            "reference_outputs": t.reference_outputs, "parent": t.parent,
            "dispatcher": t.dispatcher, "reviewer": t.reviewer,
            "assignee": t.assignee, "version": t.version,
            "instruction": {"text": t.instruction.text, "kind": t.instruction.kind,
                            "source": t.instruction.source},
            "deliverables": t.deliverables,
            "acceptance_criteria": t.acceptance_criteria,
            "non_goals": t.non_goals, "change_log": t.change_log,
            "instruction_version": t.instruction_version,
            "priority": t.priority, "blocking_release": t.blocking_release,
            "unresolved": t.unresolved,
            "conclusion": ({"instruction_version": t.conclusion.instruction_version,
                            "head": t.conclusion.head, "verdict": t.conclusion.verdict,
                            "by": t.conclusion.by, "stale": t.conclusion.stale}
                           if t.conclusion else None),
            "claimed_instruction_version": t.claimed_instruction_version,
            "restatement": t.restatement}


def _dec_task(d):
    t = Task(d["id"], d["title"], list(d.get("depends_on", [])),
             status=migrate_task_status(d["status"]),
             holder=d.get("holder"), current_attempt=d.get("current_attempt"),
             lease_expires=_parse_dt(d.get("lease_expires")),
             lease_length=_parse_td(d.get("lease_length")),
             snapshot=_dec_snapshot(d["snapshot"]),
             events=[Event(_parse_dt(e["at"]), e["role"], e["verb"], e["ref"], e.get("detail", ""))
                     for e in d.get("events", [])],
             method_failures=dict(d.get("method_failures", {})),
             banned_methods=list(d.get("banned_methods", [])),
             reference_outputs=list(d.get("reference_outputs", [])),
             parent=d.get("parent"), dispatcher=d.get("dispatcher"),
             reviewer=d.get("reviewer"), assignee=d.get("assignee"),
             version=d.get("version", 0),
             instruction=Instruction(**(d.get("instruction") or {})),
             deliverables=list(d.get("deliverables", [])),
             acceptance_criteria=list(d.get("acceptance_criteria", [])),
             non_goals=list(d.get("non_goals", [])),
             change_log=list(d.get("change_log", [])),
             instruction_version=d.get("instruction_version", 1),
             priority=d.get("priority", 0),
             blocking_release=bool(d.get("blocking_release", False)),
             unresolved=list(d.get("unresolved", [])),
             conclusion=(Conclusion(**d["conclusion"]) if d.get("conclusion") else None),
             claimed_instruction_version=d.get("claimed_instruction_version"),
             restatement=d.get("restatement", ""))
    t.attempts = [Attempt(a["id"], a["role"], _parse_dt(a["started_at"]),
                          status=AttemptStatus(a["status"]),
                          ended_at=_parse_dt(a["ended_at"]), note=a["note"])
                  for a in d["attempts"]]
    return t


def _enc_board(board):
    return {
        "tasks": {k: _enc_task(v) for k, v in board.tasks.items()},
        "status_table": {k: {"role": v.role, "status": v.status.value,
                             "attempt_id": v.attempt_id, "at": _dt(v.at),
                             "lease_expires": _dt(v.lease_expires),
                             "progress": v.progress}
                         for k, v in board.status_table.items()},
        "questions": {k: {"id": v.id, "attempt_id": v.attempt_id, "raised_by": v.raised_by,
                          "text": v.text, "options": v.options,
                          "recommendation": v.recommendation, "resolver": v.resolver,
                          "reversible": v.reversible, "default_option": v.default_option,
                          "default_at": _dt(v.default_at), "raised_at": _dt(v.raised_at),
                          "switched_to": v.switched_to, "resolution": v.resolution,
                          "resolved_by": v.resolved_by}
                      for k, v in board.questions.items()},
        "cards": {k: {"id": v.id, "attempt_id": v.attempt_id, "proposed_by": v.proposed_by,
                      "action": v.action, "kind": v.kind.value, "impact": v.impact,
                      "if_not_done": v.if_not_done, "rollback": v.rollback,
                      "confirmer": v.confirmer, "status": v.status.value,
                      "decided_by": v.decided_by, "decided_at": _dt(v.decided_at),
                      "reason": v.reason}
                  for k, v in board.cards.items()},
        "_q_seq": board._q_seq, "_a_seq": board._a_seq,
    }


def _dec_board(board, d):
    board.tasks = {k: _dec_task(v) for k, v in d["tasks"].items()}
    board.status_table = {k: Heartbeat(v["role"], AgentStatus(v["status"]),
                                       v["attempt_id"], _parse_dt(v["at"]),
                                       _parse_dt(v["lease_expires"]), v["progress"])
                          for k, v in d["status_table"].items()}
    board.questions = {k: Question(v["id"], v["attempt_id"], v["raised_by"], v["text"],
                                   dict(v["options"]), v["recommendation"], v["resolver"],
                                   v["reversible"], v["default_option"],
                                   _parse_dt(v["default_at"]), raised_at=_parse_dt(v["raised_at"]),
                                   switched_to=v["switched_to"], resolution=v["resolution"],
                                   resolved_by=v["resolved_by"])
                       for k, v in d["questions"].items()}
    board.cards = {k: ActionCard(v["id"], v["attempt_id"], v["proposed_by"], v["action"],
                                 ActionKind(v["kind"]), v["impact"], v["if_not_done"],
                                 v["rollback"], v["confirmer"],
                                 status=CardStatus(v["status"]), decided_by=v["decided_by"],
                                 decided_at=_parse_dt(v["decided_at"]), reason=v["reason"])
                   for k, v in d["cards"].items()}
    board._q_seq, board._a_seq = d["_q_seq"], d["_a_seq"]


class FileStore:
    """JSON file store. load() returns a fingerprint (sha256 of the file
    bytes, or None for a missing file); save() refuses to overwrite a file
    whose fingerprint changed since load()."""

    def __init__(self, path: str):
        self.path = path

    def _fingerprint(self, data: bytes) -> str:
        return hashlib.sha256(data).hexdigest()

    def load(self, board) -> str | None:
        if not os.path.exists(self.path):
            return None
        with open(self.path, "rb") as f:
            raw = f.read()
        try:
            doc = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as e:
            raise ValueError(f"state file {self.path} is not valid JSON: {e}")
        if not isinstance(doc, dict) or doc.get("format") != _FORMAT or "state" not in doc:
            raise ValueError(f"state file {self.path} is not {_FORMAT} JSON")
        _dec_board(board, doc["state"])
        return self._fingerprint(raw)

    def save(self, board, expected_fingerprint: str | None = None) -> str:
        import fcntl
        d = os.path.dirname(os.path.abspath(self.path))
        os.makedirs(d, exist_ok=True)
        doc = {"format": _FORMAT, "state": _enc_board(board)}
        payload = json.dumps(doc, ensure_ascii=False, sort_keys=True).encode("utf-8")
        fd, tmp = tempfile.mkstemp(dir=d, prefix=".fleet-", suffix=".tmp")
        try:
            with os.fdopen(fd, "wb") as f:
                # Exclusive lock on the temp file serialises concurrent
                # savers on this host; the fingerprint check below guards
                # against a live Board that changed the file meanwhile.
                fcntl.flock(f, fcntl.LOCK_EX)
                if expected_fingerprint is not None and os.path.exists(self.path):
                    with open(self.path, "rb") as cur:
                        if self._fingerprint(cur.read()) != expected_fingerprint:
                            raise ValueError("state file changed since load; refusing to overwrite")
                f.write(payload)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        return self._fingerprint(payload)
