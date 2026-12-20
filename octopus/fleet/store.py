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
                     Attempt, Snapshot, Event, Task, Heartbeat, Question, ActionCard, Instruction, Conclusion,
                     clean_surrogates, clean_surrogates_deep)

_KEYS = ("tasks", "status_table", "questions", "cards", "_q_seq", "_a_seq")
_FORMAT = "octopus-fleet-v1"


def _dt(v):
    return v.isoformat() if v is not None else None


def _parse_dt(v):
    if not isinstance(v, str) or not v:
        return None
    try:
        return datetime.fromisoformat(v)
    except ValueError:
        return None


def _td(v):
    return v.total_seconds() if v is not None else None


def _parse_td(v):
    # F2r: Infinity/NaN/huge lease_length must degrade, not crash load
    # (OverflowError/ValueError out of timedelta). Leases are declared
    # <=4h; a year is a generous stored-shape ceiling.
    from datetime import timedelta
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    if v != v or v in (float("inf"), float("-inf")) \
            or not 0 <= v <= 366 * 24 * 3600:
        return None
    return timedelta(seconds=v)


# --- decode coercion (B3): stored shapes are revalidated on load; a
# poisoned field degrades to a safe default instead of crashing the
# whole board (claimable sort, task_view, amend += 1). ---
def _safe_int(v, default=0, lo=None, hi=None):
    if isinstance(v, bool):
        return default
    if isinstance(v, float):
        if v != v or v in (float("inf"), float("-inf")) or not v.is_integer():
            return default
        v = int(v)
    if not isinstance(v, int):
        return default
    if lo is not None and v < lo:
        return default
    if hi is not None and v > hi:
        return default
    return v


def _safe_str(v, default=""):
    # F5r: a lone surrogate in stored state must degrade on decode,
    # not survive to crash every later save/encode.
    return clean_surrogates(v) if isinstance(v, str) else default


def _safe_opt_str(v):
    return clean_surrogates(v) if isinstance(v, str) and v else None


def _safe_str_list(v):
    if not isinstance(v, (list, tuple)):
        return []
    return [clean_surrogates(x) for x in v
            if isinstance(x, str) and x.strip()]


def _safe_criteria(v, key):
    if not isinstance(v, (list, tuple)):
        return []
    out = []
    for c in v:
        if isinstance(c, dict) and isinstance(c.get("text"), str) \
                and c["text"].strip() and isinstance(c.get(key), str) \
                and c[key].strip():
            out.append({"text": clean_surrogates(c["text"]),
                        key: clean_surrogates(c[key])})
    return out


def _gate_list_partial(d):
    """F3-residual: True when a stored gate list carries a blank or
    malformed entry that decode would silently drop -- ["PR", ""]
    used to decode to ["PR"] and pass merge_gate. The dropped entry
    is a partial wipe; _six_field_blocker closes the gate on this
    flag while decode shapes stay exactly as before."""
    for name in ("deliverables", "unresolved"):
        v = d.get(name)
        if isinstance(v, (list, tuple)) and any(
                not isinstance(x, str) or not x.strip()
                or not clean_surrogates(x).strip("\ufffd \t\r\n")
                for x in v):
            return True
    for name, key in (("acceptance_criteria", "check"),
                      ("non_goals", "judge")):
        v = d.get(name)
        if isinstance(v, (list, tuple)) and any(
                not isinstance(c, dict)
                or not isinstance(c.get("text"), str)
                or not c["text"].strip()
                or not isinstance(c.get(key), str)
                or not c[key].strip() for c in v):
            return True
    return False


def _safe_instruction(v):
    if not isinstance(v, dict):
        return Instruction()
    instr = Instruction(text=_safe_str(v.get("text")),
                        kind=_safe_str(v.get("kind"), "original"),
                        source=_safe_str(v.get("source"), "user"))
    # A stored shape that breaks the original/relay source rules is
    # not trusted as the owner's words: blank it (the card then reads
    # as partial and amend/merge gates stay closed until fixed).
    if instr.kind not in ("original", "relay") \
            or (instr.kind == "original"
                and instr.source not in ("user", "owner")) \
            or (instr.kind == "relay"
                and instr.source in ("", "user", "owner")):
        return Instruction()
    return instr


def _safe_conclusion(v):
    if not isinstance(v, dict):
        return None
    verdict = _safe_str(v.get("verdict"))
    return Conclusion(
        instruction_version=_safe_int(v.get("instruction_version"), 0, lo=0),
        head=_safe_str(v.get("head")),
        verdict=verdict if verdict in ("delivered", "accepted", "returned") else "",
        by=_safe_str(v.get("by")),
        stale=v.get("stale") is True)


def _safe_change_log(v):
    # render_task_card indexes c["instruction_version"]/["by"]/["change"]/
    # ["impact"]; a stored entry missing keys must not poison rendering.
    if not isinstance(v, (list, tuple)):
        return []
    return [{"at": _safe_str(c.get("at")), "by": _safe_str(c.get("by")),
             "change": _safe_str(c.get("change")),
             "impact": _safe_str(c.get("impact")),
             "instruction_version": _safe_int(c.get("instruction_version"), 1, lo=1)}
            for c in v if isinstance(c, dict)]


def _safe_dt(v):
    return _parse_dt(v) or datetime.now(timezone.utc)


def _enc_snapshot(s):
    return {"goal": s.goal, "acceptance": s.acceptance, "done": s.done,
            "failed": s.failed, "decisions": s.decisions, "blocker": s.blocker,
            "next_steps": s.next_steps, "cautions": s.cautions,
            "updated_at": _dt(s.updated_at), "updated_by": s.updated_by,
            "attempt_id": s.attempt_id}


def _dec_snapshot(d):
    if not isinstance(d, dict):
        d = {}
    return Snapshot(goal=_safe_str(d.get("goal")),
                    acceptance=_safe_str_list(d.get("acceptance")),
                    done=_safe_str_list(d.get("done")),
                    failed=_safe_str_list(d.get("failed")),
                    decisions=_safe_str_list(d.get("decisions")),
                    blocker=_safe_str(d.get("blocker"), "none"),
                    next_steps=_safe_str_list(d.get("next_steps")),
                    cautions=_safe_str_list(d.get("cautions")),
                    updated_at=_parse_dt(d.get("updated_at")),
                    updated_by=_safe_str(d.get("updated_by")),
                    attempt_id=_safe_str(d.get("attempt_id")))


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
            "restatement": t.restatement,
            "six_field_seen": bool(getattr(t, "six_field_seen", False)),
            "six_field_partial": bool(getattr(t, "six_field_partial", False)),
            "category": getattr(t, "category", "") or "",
            "handoff_at": _dt(getattr(t, "handoff_at", None)),
            "handoff_from": getattr(t, "handoff_from", None),
            "ack_stage": int(getattr(t, "ack_stage", 0) or 0),
            "reassigned_from": list(getattr(t, "reassigned_from", []) or []),
            "claim_frozen": bool(getattr(t, "claim_frozen", False))}


def _raw_six_present(d):
    def carries(v):
        if isinstance(v, str):
            return bool(v.strip())
        if isinstance(v, (list, tuple)):
            return len(v) > 0
        if isinstance(v, dict):
            return any(carries(x) for x in v.values())
        return v is not None
    instr = d.get("instruction")
    # Encoded legacy instruction is {text:"",kind:original,source:user};
    # only its text counts as content. A non-dict instruction (poisoned
    # string) counts when non-blank.
    instr_present = carries(instr.get("text")) if isinstance(instr, dict) \
        else carries(instr)
    return instr_present or any(
        carries(d.get(k)) for k in
        ("deliverables", "acceptance_criteria", "non_goals"))


def _dec_task(d):
    if not isinstance(d, dict):
        d = {}
    try:
        status = migrate_task_status(d.get("status", "open"))
    except ValueError:
        status = TaskStatus.OPEN
    claimed_v = d.get("claimed_instruction_version")
    t = Task(_safe_str(d.get("id")), _safe_str(d.get("title")),
             _safe_str_list(d.get("depends_on")),
             status=status,
             holder=_safe_opt_str(d.get("holder")),
             current_attempt=_safe_opt_str(d.get("current_attempt")),
             lease_expires=_parse_dt(d.get("lease_expires")),
             lease_length=_parse_td(d.get("lease_length")),
             snapshot=_dec_snapshot(d.get("snapshot")),
             events=[Event(_safe_dt(e.get("at")), _safe_str(e.get("role")),
                           _safe_str(e.get("verb")), _safe_str(e.get("ref")),
                           _safe_str(e.get("detail")))
                     for e in d.get("events", []) if isinstance(e, dict)]
             if isinstance(d.get("events"), (list, tuple)) else [],
             method_failures=({k: _safe_int(v, 0, lo=0)
                               for k, v in d["method_failures"].items()
                               if isinstance(k, str)}
                              if isinstance(d.get("method_failures"), dict) else {}),
             banned_methods=_safe_str_list(d.get("banned_methods")),
             reference_outputs=_safe_str_list(d.get("reference_outputs")),
             parent=_safe_opt_str(d.get("parent")),
             dispatcher=_safe_opt_str(d.get("dispatcher")),
             reviewer=_safe_opt_str(d.get("reviewer")),
             assignee=_safe_opt_str(d.get("assignee")),
             version=_safe_int(d.get("version"), 0, lo=0),
             instruction=_safe_instruction(d.get("instruction")),
             deliverables=_safe_str_list(d.get("deliverables")),
             acceptance_criteria=_safe_criteria(d.get("acceptance_criteria"), "check"),
             non_goals=_safe_criteria(d.get("non_goals"), "judge"),
             change_log=_safe_change_log(d.get("change_log")),
             instruction_version=_safe_int(d.get("instruction_version"), 1, lo=1),
             priority=_safe_int(d.get("priority"), 0, lo=-100, hi=100),
             blocking_release=d.get("blocking_release") is True,
             unresolved=_safe_str_list(d.get("unresolved")),
             conclusion=_safe_conclusion(d.get("conclusion")),
             claimed_instruction_version=(
                 _safe_int(claimed_v, None, lo=1) if claimed_v is not None else None),
             restatement=_safe_str(d.get("restatement")),
             # F3r: seen if flagged, or raw stored fields carried any
             # content (pre-flag cards; poisoned shapes included) even
             # when decode coercion dropped it all.
             six_field_seen=d.get("six_field_seen") is True
             or _raw_six_present(d),
             six_field_partial=d.get("six_field_partial") is True
             or _gate_list_partial(d),
             # Taskflow step 1 fields; unknown category fails closed
             # to ordinary only when absent, a poisoned mark degrades
             # to "" (never invents payment/r01 protection).
             category=d.get("category") if d.get("category") in ("payment", "r01") else "",
             handoff_at=_parse_dt(d.get("handoff_at")),
             handoff_from=_safe_opt_str(d.get("handoff_from")),
             ack_stage=_safe_int(d.get("ack_stage"), 0, lo=0, hi=3),
             reassigned_from=_safe_str_list(d.get("reassigned_from")),
             claim_frozen=d.get("claim_frozen") is True)
    attempts = d.get("attempts")
    t.attempts = []
    if isinstance(attempts, (list, tuple)):
        for a in attempts:
            if not isinstance(a, dict):
                continue
            try:
                a_status = AttemptStatus(a.get("status", "active"))
            except ValueError:
                a_status = AttemptStatus.FAILED
            t.attempts.append(Attempt(
                _safe_str(a.get("id")), _safe_str(a.get("role")),
                _safe_dt(a.get("started_at")), status=a_status,
                ended_at=_parse_dt(a.get("ended_at")),
                note=_safe_str(a.get("note"))))
    return t


def _enc_board(board):
    # F5r encode guard: whatever reached the board (direct attribute
    # or list mutation included), the encoded doc -- FileStore file,
    # sqlite state_json, JSON views built from it -- is always
    # UTF-8-encodable. No source can freeze persistence.
    return clean_surrogates_deep({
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
                          "resolved_by": v.resolved_by,
                          "expires_at": _dt(getattr(v, "expires_at", None)),
                          "default_executed": bool(getattr(v, "default_executed", False)),
                          "escalated": bool(getattr(v, "escalated", False))}
                      for k, v in board.questions.items()},
        "cards": {k: {"id": v.id, "attempt_id": v.attempt_id, "proposed_by": v.proposed_by,
                      "action": v.action, "kind": v.kind.value, "impact": v.impact,
                      "if_not_done": v.if_not_done, "rollback": v.rollback,
                      "confirmer": v.confirmer, "status": v.status.value,
                      "decided_by": v.decided_by, "decided_at": _dt(v.decided_at),
                      "reason": v.reason}
                  for k, v in board.cards.items()},
        "_q_seq": board._q_seq, "_a_seq": board._a_seq,
    })


def _dec_heartbeat(key, v):
    # F2: a poisoned status row degrades to idle, never crashes load.
    if not isinstance(v, dict) or not isinstance(key, str):
        return None
    role = _safe_str(v.get("role")) or key
    if not role.strip():
        return None
    try:
        status = AgentStatus(v.get("status"))
    except ValueError:
        status = AgentStatus.IDLE
    return Heartbeat(role, status, _safe_opt_str(v.get("attempt_id")),
                     # S-F1: garbage at degrades to now, never None
                     # (overdue_heartbeats subtracts it).
                     _safe_dt(v.get("at")),
                     _parse_dt(v.get("lease_expires")),
                     _safe_str(v.get("progress")))


def _dec_question(key, v):
    # F2: malformed entries are quarantined (skipped); a stored
    # resolution/default that is not one of the options is dropped so
    # poison cannot unblock a dependency or pre-answer a question.
    if not isinstance(v, dict) or not isinstance(key, str):
        return None
    qid = _safe_str(v.get("id")) or key
    attempt_id = _safe_str(v.get("attempt_id"))
    text = _safe_str(v.get("text"))
    resolver = _safe_str(v.get("resolver"))
    options = v.get("options")
    if not qid.strip() or not attempt_id.strip() or not text.strip() \
            or not resolver.strip() or not isinstance(options, dict):
        return None
    options = {k: val for k, val in options.items()
               if isinstance(k, str) and k and isinstance(val, str)}
    if len(options) < 2:
        return None
    # F2r: type-guard before membership; unhashable poison (list/dict)
    # in a membership test raises TypeError and downs the whole load.
    default_option = v.get("default_option")
    if not isinstance(default_option, str) or default_option not in options \
            or v.get("reversible") is not True:
        default_option = None
    resolution = v.get("resolution")
    if not isinstance(resolution, str) or resolution not in options:
        resolution = None
    return Question(qid, attempt_id, _safe_str(v.get("raised_by")), text,
                    options, _safe_str(v.get("recommendation")), resolver,
                    v.get("reversible") is True, default_option,
                    _parse_dt(v.get("default_at")) if default_option else None,
                    raised_at=_parse_dt(v.get("raised_at")),
                    switched_to=_safe_opt_str(v.get("switched_to")),
                    resolution=resolution,
                    resolved_by=_safe_opt_str(v.get("resolved_by"))
                    if resolution else None,
                    expires_at=_parse_dt(v.get("expires_at")),
                    default_executed=v.get("default_executed") is True and bool(resolution),
                    escalated=v.get("escalated") is True)


def _dec_card(key, v):
    # F2: malformed entries are quarantined; an unknown status fails
    # closed to rejected, never pending/confirmed, so poison cannot
    # mint an executable action card.
    if not isinstance(v, dict) or not isinstance(key, str):
        return None
    cid = _safe_str(v.get("id")) or key
    attempt_id = _safe_str(v.get("attempt_id"))
    proposed_by = _safe_str(v.get("proposed_by"))
    action = _safe_str(v.get("action"))
    confirmer = _safe_str(v.get("confirmer"))
    try:
        kind = ActionKind(v.get("kind"))
    except ValueError:
        return None
    if not cid.strip() or not attempt_id.strip() \
            or not proposed_by.strip() or not action.strip() \
            or not confirmer.strip():
        return None
    try:
        status = CardStatus(v.get("status"))
    except ValueError:
        status = CardStatus.REJECTED
    return ActionCard(cid, attempt_id, proposed_by, action, kind,
                      _safe_str(v.get("impact")),
                      _safe_str(v.get("if_not_done")),
                      _safe_str(v.get("rollback")), confirmer,
                      status=status,
                      decided_by=_safe_opt_str(v.get("decided_by")),
                      decided_at=_parse_dt(v.get("decided_at")),
                      reason=_safe_str(v.get("reason")))


def _seq_floor(ids, prefix):
    # F2r: ASCII digits only, length-capped. str.isdigit() accepts
    # non-ASCII digits int() rejects, and oversize digit strings hit
    # int()'s conversion cap; both crashed load.
    floor = 0
    for i in ids:
        if isinstance(i, str) and i.startswith(prefix):
            suffix = i[len(prefix):]
            if suffix and len(suffix) <= 18 \
                    and all("0" <= ch <= "9" for ch in suffix):
                floor = max(floor, int(suffix))
    return floor


def _dec_board(board, d):
    if not isinstance(d, dict):
        d = {}
    # F5r: clean the entire stored doc up front, dict keys included,
    # so no field decode path can reintroduce a lone surrogate.
    d = clean_surrogates_deep(d)
    def section(name):
        v = d.get(name)
        return v if isinstance(v, dict) else {}

    board.tasks = {k: _dec_task(v) for k, v in section("tasks").items()
                   if isinstance(k, str)}
    board.status_table = {hb.role: hb
                          for k, v in section("status_table").items()
                          if (hb := _dec_heartbeat(k, v)) is not None}
    board.questions = {q.id: q for k, v in section("questions").items()
                       if (q := _dec_question(k, v)) is not None}
    board.cards = {c.id: c for k, v in section("cards").items()
                   if (c := _dec_card(k, v)) is not None}
    # A poisoned/low seq must not reissue an existing Q/A id and
    # overwrite the stored entry.
    board._q_seq = max(_safe_int(d.get("_q_seq"), 0, lo=0),
                       _seq_floor(board.questions, "Q-"))
    board._a_seq = max(_safe_int(d.get("_a_seq"), 0, lo=0),
                       _seq_floor(board.cards, "A-"))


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
        # errors="replace" is the last-resort guard behind
        # _enc_board's deep clean: save must never raise
        # UnicodeEncodeError and freeze the board (F5r).
        payload = json.dumps(doc, ensure_ascii=False,
                             sort_keys=True).encode("utf-8", "replace")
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
