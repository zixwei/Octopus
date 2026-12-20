"""Taskflow step 1 (direction v3 N1/N3/N4/N8): category marks, sweep
expiry branch, ACK ladder, claim 409, question expiry/default marker.

Clause -> test map (N8) lives in the PR body; each test names its
clause. Fake clock throughout; no wall time.
"""
import threading
import unittest
from datetime import datetime, timedelta, timezone

from octopus.fleet import Board, FleetError
from octopus.fleet.models import Question, TaskStatus
from octopus.fleet.store import _dec_board, _enc_board

T0 = datetime(2026, 12, 20, 14, 0, tzinfo=timezone.utc)


class Clock:
    def __init__(self):
        self.now = T0

    def __call__(self):
        return self.now

    def advance(self, **kw):
        self.now += timedelta(**kw)


def board(roster=("wuse", "xuse", "muse")):
    c = Clock()
    return Board(clock=c, roster=roster), c


def handoff_card(b, tid="T-1", to="wuse", category=""):
    b.add_task(tid, "work", dispatcher="muse", category=category,
               confirm_category=True)
    aid = b.claim(tid, "guse")
    b.handoff(tid, "guse", to, snapshot_fields={
        "goal": "g", "acceptance": ["a"], "next_steps": ["n"]})
    return aid


class TestN4Category(unittest.TestCase):
    def test_keyword_tripwire_refuses_unmarked(self):
        b, _ = board()
        with self.assertRaises(FleetError) as cm:
            b.add_task("T-1", "给 ChatGPT 订阅付款")
        self.assertIn("category confirmation required", str(cm.exception))
        self.assertNotIn("T-1", b.tasks)

    def test_marked_or_confirmed_passes(self):
        b, _ = board()
        t = b.add_task("T-1", "给 ChatGPT 订阅付款", category="payment")
        self.assertEqual(t.category, "payment")
        t2 = b.add_task("T-2", "写订阅功能文档", confirm_category=True)
        self.assertEqual(t2.category, "")

    def test_bad_category_refused(self):
        b, _ = board()
        with self.assertRaises(FleetError):
            b.add_task("T-1", "x", category="vip")

    def test_set_category_lead_only_and_event(self):
        b, _ = board()
        b.add_task("T-1", "x", dispatcher="muse")
        with self.assertRaises(FleetError):
            b.set_category("T-1", "xuse", "payment")
        b.set_category("T-1", "lead", "payment")
        self.assertEqual(b.tasks["T-1"].category, "payment")
        self.assertTrue(any(e.verb == "category" for e in b.tasks["T-1"].events))

    def test_payment_lease_expiry_blocks_with_q_not_pool(self):
        b, c = board()
        b.add_task("T-1", "pay", dispatcher="muse", category="payment")
        b.claim("T-1", "guse", lease=timedelta(minutes=60))
        c.advance(minutes=61)
        out = b.sweep()
        t = b.tasks["T-1"]
        self.assertEqual(t.status, TaskStatus.BLOCKED)
        self.assertEqual(out["blocked"], ["T-1"])
        q = b.questions[t.snapshot.blocker]
        self.assertEqual(q.resolver, "lead")
        # repeat sweep idempotent: no second Q
        n = len(b.questions)
        b.sweep()
        self.assertEqual(len(b.questions), n)
        # resolving reopens (human decided)
        b.resolve_question(q.id, "reassign", "lead")
        self.assertEqual(t.status, TaskStatus.OPEN)

    def test_r01_lease_expiry_q_to_user(self):
        b, c = board()
        b.add_task("T-1", "merge", dispatcher="muse", category="r01")
        b.claim("T-1", "guse", lease=timedelta(minutes=60))
        c.advance(minutes=61)
        b.sweep()
        q = b.questions[b.tasks["T-1"].snapshot.blocker]
        self.assertEqual(q.resolver, "user")

    def test_ordinary_lease_expiry_reopens(self):
        b, c = board()
        b.add_task("T-1", "x", dispatcher="muse")
        b.claim("T-1", "guse", lease=timedelta(minutes=60))
        c.advance(minutes=61)
        out = b.sweep()
        self.assertEqual(b.tasks["T-1"].status, TaskStatus.OPEN)
        self.assertEqual(out["blocked"], [])

    def test_return_expired_payment_branch(self):
        b, c = board()
        b.add_task("T-1", "pay", dispatcher="muse", category="payment")
        b.claim("T-1", "guse", lease=timedelta(minutes=60))
        c.advance(minutes=61)
        self.assertTrue(b.return_expired("T-1", "xuse"))
        self.assertEqual(b.tasks["T-1"].status, TaskStatus.BLOCKED)
        self.assertTrue(b.return_expired("T-1", "xuse"))  # idempotent

    def test_stocktake_moves_returned_payment_cards(self):
        b, c = board()
        # legacy: unmarked payment card already returned to pool
        b.add_task("T-1", "订阅付款", dispatcher="muse", confirm_category=True)
        b.add_task("T-2", "普通活", dispatcher="muse")
        b.claim("T-1", "guse", lease=timedelta(minutes=60))
        b.claim("T-2", "xuse", lease=timedelta(minutes=60))
        c.advance(minutes=61)
        b.sweep()  # both back to open (old behaviour for T-1)
        self.assertEqual(b.tasks["T-1"].status, TaskStatus.OPEN)
        res = b.stocktake_categories()
        self.assertEqual([m["task_id"] for m in res["moved"]], ["T-1"])
        self.assertEqual(res["kept_open"], ["T-2"])
        self.assertEqual(b.tasks["T-1"].status, TaskStatus.BLOCKED)
        self.assertEqual(b.tasks["T-1"].category, "payment")
        self.assertFalse(b.tasks["T-2"].claim_frozen)
        b.claim("T-2", "wuse")  # kept card claimable after stocktake


class TestN3Ladder(unittest.TestCase):
    def test_fake_clock_ladder_order_and_idempotent(self):
        """N8 fake-clock ladder timing test."""
        b, c = board()
        handoff_card(b)
        c.advance(minutes=9)
        out = b.sweep()
        self.assertEqual(out["reminded"], [])
        c.advance(minutes=1)   # 10m
        out = b.sweep()
        self.assertEqual(out["reminded"], ["T-1"])
        out = b.sweep()        # repeat: idempotent, no re-remind
        self.assertEqual(out["reminded"], [])
        c.advance(minutes=10)  # 20m
        out = b.sweep()
        self.assertEqual(out["checked"], ["T-1"])
        c.advance(minutes=10)  # 30m
        out = b.sweep()
        self.assertEqual(out["reassigned"], [("T-1", "wuse", "xuse")])
        t = b.tasks["T-1"]
        self.assertEqual(t.assignee, "xuse")
        self.assertEqual(t.reassigned_from, ["wuse"])
        verbs = [e.verb for e in t.events]
        self.assertLess(verbs.index("handoff_remind"), verbs.index("handoff_check"))
        self.assertLess(verbs.index("handoff_check"), verbs.index("handoff_reassign"))
        # new assignee gets a fresh ladder clock
        out = b.sweep()
        self.assertEqual(out["reminded"], [])

    def test_reassigned_away_claim_refused_409(self):
        b, c = board()
        handoff_card(b)
        c.advance(minutes=30)
        b.sweep()
        with self.assertRaises(FleetError) as cm:
            b.claim("T-1", "wuse")
        self.assertIn("409", str(cm.exception))
        b.claim("T-1", "xuse")  # new assignee ACKs fine

    def test_cas_boundary_ack_2959_wins(self):
        """N8 CAS boundary: ACK at 29:59, sweep at 30:00 must not reassign."""
        b, c = board()
        handoff_card(b)
        c.advance(minutes=29, seconds=59)
        b.claim("T-1", "wuse")
        c.advance(seconds=1)
        out = b.sweep()
        self.assertEqual(out["reassigned"], [])
        self.assertEqual(b.tasks["T-1"].holder, "wuse")

    def test_cas_boundary_reassign_3000_wins_late_ack_409(self):
        """N8 CAS boundary: sweep at 30:00 first, late ACK loses with 409,
        exactly one reassign event."""
        b, c = board()
        handoff_card(b)
        c.advance(minutes=30)
        b.sweep()
        with self.assertRaises(FleetError):
            b.claim("T-1", "wuse")
        evs = [e for e in b.tasks["T-1"].events if e.verb == "handoff_reassign"]
        self.assertEqual(len(evs), 1)

    def test_cas_concurrent_claim_vs_sweep_one_winner(self):
        b, c = board()
        handoff_card(b)
        c.advance(minutes=30)
        results = []

        def do_claim():
            try:
                b.claim("T-1", "wuse")
                results.append("claimed")
            except FleetError:
                results.append("refused")

        def do_sweep():
            out = b.sweep()
            results.append("reassigned" if out["reassigned"] else "noop")

        ts = [threading.Thread(target=do_claim),
              threading.Thread(target=do_sweep)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        t = b.tasks["T-1"]
        # exactly one winner: either wuse holds it, or it moved to xuse
        self.assertTrue(
            (t.holder == "wuse" and t.assignee is None)
            or (t.assignee == "xuse" and t.holder is None),
            f"holder={t.holder} assignee={t.assignee} results={results}")

    def test_chain_exhausted_q_to_lead(self):
        b, c = board(roster=("wuse",))
        handoff_card(b)
        c.advance(minutes=30)
        out = b.sweep()
        self.assertEqual(out["blocked"], ["T-1"])
        q = b.questions[b.tasks["T-1"].snapshot.blocker]
        self.assertEqual(q.resolver, "lead")

    def test_payment_handoff_never_auto_reassigned(self):
        b, c = board()
        handoff_card(b, category="payment")
        c.advance(minutes=30)
        out = b.sweep()
        self.assertEqual(out["reassigned"], [])
        self.assertEqual(out["blocked"], ["T-1"])
        self.assertEqual(b.tasks["T-1"].status, TaskStatus.BLOCKED)

    def test_pending_handoff_skips_lease_expiry_path(self):
        """N3 ordering: pending_handoff is ladder-exclusive."""
        b, c = board()
        handoff_card(b)
        c.advance(minutes=15)
        out = b.sweep()
        self.assertEqual(out["lost"], [])
        self.assertEqual(b.tasks["T-1"].status, TaskStatus.PENDING_HANDOFF)


class TestN1Questions(unittest.TestCase):
    def _raise(self, b, reversible, default=None, resolver="user"):
        b.add_task("T-1", "x", dispatcher="muse")
        aid = b.claim("T-1", "guse")
        return b.raise_question(
            aid, "guse", "which?", {"a": "A", "b": "B"}, "a", resolver,
            reversible, default_option=default)["question"]

    def test_every_question_has_expiry(self):
        b, _ = board()
        qid = self._raise(b, reversible=False)
        self.assertIsNotNone(b.questions[qid].expires_at)

    def test_default_execution_marked_and_resolver_notified(self):
        b, c = board()
        qid = self._raise(b, reversible=True, default="a")
        c.advance(hours=24)
        # keep lease alive so expiry path does not interfere
        b.tasks["T-1"].lease_expires = c.now + timedelta(hours=1)
        out = b.sweep()
        self.assertEqual(out["defaulted"], [qid])
        q = b.questions[qid]
        self.assertTrue(q.default_executed)
        evs = [e for e in b.tasks["T-1"].events if e.verb == "question_default"]
        self.assertEqual(len(evs), 1)
        self.assertIn("按默认执行", evs[0].detail)
        self.assertIn("user", evs[0].detail)

    def test_irreversible_expiry_escalates_once_never_defaults(self):
        b, c = board()
        qid = self._raise(b, reversible=False)
        c.advance(hours=25)
        b.tasks["T-1"].lease_expires = c.now + timedelta(hours=1)
        out = b.sweep()
        self.assertEqual(out["escalated_questions"], [qid])
        q = b.questions[qid]
        self.assertIsNone(q.resolution)
        self.assertTrue(q.escalated)
        out = b.sweep()  # once only
        self.assertEqual(out["escalated_questions"], [])


class TestStoreRoundtrip(unittest.TestCase):
    def test_new_fields_survive_codec(self):
        b, c = board()
        handoff_card(b, category="payment")
        c.advance(minutes=10)
        b.sweep()
        doc = _enc_board(b)
        b2 = Board(clock=c)
        _dec_board(b2, doc)
        t = b2.tasks["T-1"]
        self.assertEqual(t.category, "payment")
        self.assertEqual(t.ack_stage, 1)
        self.assertIsNotNone(t.handoff_at)

    def test_legacy_doc_defaults(self):
        b2 = Board(clock=Clock())
        _dec_board(b2, {"tasks": {"T-9": {"id": "T-9", "title": "old",
                                          "status": "open"}},
                        "status_table": {}, "questions": {}, "cards": {}})
        t = b2.tasks["T-9"]
        self.assertEqual(t.category, "")
        self.assertEqual(t.ack_stage, 0)
        self.assertEqual(t.reassigned_from, [])


if __name__ == "__main__":
    unittest.main()


class TestB1B9Fixes(unittest.TestCase):
    def test_b1_wake_targets(self):
        from octopus.fleet.wake import event_wake_targets
        c = Clock()
        seen = []          # (verb, wake targets at emission time)
        holder = {}

        def on_event(ev):
            seen.append((ev.verb, event_wake_targets(holder["b"], ev)))

        b = Board(clock=c, roster=("wuse", "xuse", "muse"),
                  on_event=on_event)
        holder["b"] = b
        handoff_card(b)
        seen.clear()
        c.advance(minutes=31)
        b.sweep()
        by_verb = {}
        for verb, targets in seen:
            by_verb.setdefault(verb, targets)
        # remind/check wake the pending assignee; reassign wakes the
        # new assignee. Disabling the remind/check wake branch makes
        # the first two assertions fail (mutation kill).
        self.assertIn(("wuse", "own_task_changed"),
                      by_verb["handoff_remind"])
        self.assertIn(("wuse", "own_task_changed"),
                      by_verb["handoff_check"])
        self.assertIn(("xuse", "own_task_changed"),
                      by_verb["handoff_reassign"])

    def test_b3_redesignate_clears_ban(self):
        b, c = board()
        handoff_card(b)
        c.advance(minutes=31)
        b.sweep()
        self.assertEqual(b.tasks["T-1"].assignee, "xuse")
        with self.assertRaises(FleetError):
            b.claim("T-1", "wuse")
        # pending_handoff -> pending_handoff is an illegal transition;
        # the dispatcher unassigns to OPEN, then re-designates wuse.
        # The handoff must clear the reassigned-away seal (mutation:
        # disabling the clearing makes the claim below fail).
        b.transition("T-1", TaskStatus.OPEN, "muse", "unassign")
        b.handoff("T-1", "muse", "wuse")
        self.assertNotIn("wuse", b.tasks["T-1"].reassigned_from)
        self.assertTrue(b.claim("T-1", "wuse"))

    def test_b4_abandon_voids(self):
        b, c = board()
        b.add_task("T-1", "pay", dispatcher="muse", category="payment")
        b.claim("T-1", "wuse")
        c.advance(minutes=61)
        b.sweep()
        qid = b.tasks["T-1"].snapshot.blocker
        b.resolve_question(qid, "abandon", "lead")
        self.assertEqual(b.tasks["T-1"].status, TaskStatus.VOID)
        with self.assertRaises(FleetError):
            b.claim("T-1", "xuse")

    def test_b6_split_keyword_blocked_part(self):
        b, c = board()
        b.add_task("T-1", "work", dispatcher="muse", confirm_category=True)
        aid = b.claim("T-1", "wuse")
        out = b.raise_question(aid, "wuse", "q?", {"a": "a", "b": "b"},
                               "a", "lead", True,
                               blocked_part="给服务订阅付款")
        self.assertIsNotNone(out["subtask"])

    def test_b7_amend_tripwire(self):
        b, c = board()
        b.add_task(
            "T-1", "work", dispatcher="muse", confirm_category=True,
            instruction={"text": "write the doc", "kind": "original",
                         "source": "user"},
            deliverables=["doc"],
            acceptance_criteria=[{"text": "done", "check": "read it"}],
            non_goals=[{"text": "no spend", "judge": "user"}])
        pay = {"text": "给 ChatGPT 订阅付款", "kind": "relay",
               "source": "muse"}
        # unmarked card: amend into payment text trips the wire
        # (mutation: disabling the amend tripwire makes this pass).
        with self.assertRaises(FleetError) as cm:
            b.amend_instruction("T-1", "muse", "改成付款", "x",
                                instruction=pay)
        self.assertIn("category confirmation required",
                      str(cm.exception))
        b.set_category("T-1", "muse", "payment")
        b.amend_instruction("T-1", "muse", "改成付款", "x",
                            instruction=pay)
        self.assertEqual(b.tasks["T-1"].instruction.text,
                         "给 ChatGPT 订阅付款")

    def test_b8_fields_and_strong_forms(self):
        b, c = board()
        for i, kw in enumerate(["转账", "invoice", "refund"]):
            with self.assertRaises(FleetError):
                b.add_task(f"T-{i}", f"do {kw}")
        with self.assertRaises(FleetError):
            b.add_task("T-9", "work", deliverables=["付款凭证"])
        with self.assertRaises(FleetError):
            b.add_task("T-10", "work", unresolved=["等退款"])

    def _raise_irreversible_q1(self, b, holder="guse"):
        aid = b.claim("T-1", holder)
        qid = b.raise_question(
            aid, holder, "spend?", {"yes": "spend", "no": "skip"},
            "no", "user", reversible=False)["question"]
        return aid, qid

    def test_b5_system_q_does_not_overwrite_unresolved_blocker(self):
        """B5: payment lease-expiry system Q2 must not overwrite the
        unresolved Q1 blocker; resolving Q2 still leaves the card
        blocked on Q1 (mutation: disabling blocker preservation
        makes snapshot.blocker == Q2 and this fails)."""
        b, c = board()
        b.add_task("T-1", "pay", dispatcher="muse", category="payment")
        aid, q1 = self._raise_irreversible_q1(b)
        c.advance(minutes=61)          # lease expires under Q1
        b.sweep()
        t = b.tasks["T-1"]
        self.assertEqual(t.status, TaskStatus.BLOCKED)
        self.assertEqual(t.snapshot.blocker, q1)
        q2 = [q for q in b.questions if q != q1]
        self.assertEqual(len(q2), 1)
        b.resolve_question(q2[0], "reassign", "lead")
        self.assertEqual(t.status, TaskStatus.BLOCKED)
        self.assertEqual(t.snapshot.blocker, q1)
        with self.assertRaises(FleetError):
            b.claim("T-1", "xuse")
        b.resolve_question(q1, "no", "user")
        self.assertEqual(t.status, TaskStatus.OPEN)
        self.assertTrue(b.claim("T-1", "xuse"))

    def test_b5r1_fail_reopen_refuses_claim_until_q_resolved(self):
        b, c = board()
        b.add_task("T-1", "work", dispatcher="muse")
        aid, q1 = self._raise_irreversible_q1(b)
        b.fail_attempt(aid, "guse", "boom")
        t = b.tasks["T-1"]
        self.assertEqual(t.status, TaskStatus.BLOCKED)
        self.assertEqual(t.snapshot.blocker, q1)
        self.assertNotIn(t, b.claimable())
        with self.assertRaises(FleetError) as cm:
            b.claim("T-1", "xuse")
        self.assertIn(q1, str(cm.exception))
        b.resolve_question(q1, "no", "user")
        self.assertEqual(t.status, TaskStatus.OPEN)
        self.assertTrue(b.claim("T-1", "xuse"))

    def test_b5r1_release_reopen_refuses_claim_until_q_resolved(self):
        b, c = board()
        b.add_task("T-1", "work", dispatcher="muse")
        aid, q1 = self._raise_irreversible_q1(b)
        b.release(aid, "guse", "handing back")
        t = b.tasks["T-1"]
        self.assertEqual(t.status, TaskStatus.BLOCKED)
        self.assertEqual(t.snapshot.blocker, q1)
        with self.assertRaises(FleetError) as cm:
            b.claim("T-1", "xuse")
        self.assertIn(q1, str(cm.exception))
        b.resolve_question(q1, "no", "user")
        self.assertEqual(t.status, TaskStatus.OPEN)
        self.assertTrue(b.claim("T-1", "xuse"))

    def test_b5r1_third_fail_escalation_keeps_unresolved_blocker(self):
        b, c = board()
        b.add_task("T-1", "work", dispatcher="muse")
        for _ in range(2):             # two prior failed attempts
            a = b.claim("T-1", "guse")
            b.fail_attempt(a, "guse", "boom")
        aid, q1 = self._raise_irreversible_q1(b)
        out = b.fail_attempt(aid, "guse", "boom again")   # 3rd fail
        t = b.tasks["T-1"]
        esc = out["escalation_question"]
        self.assertIsNotNone(esc)
        self.assertNotEqual(esc, q1)
        # escalation Q must not overwrite the unresolved Q1 blocker
        self.assertEqual(t.snapshot.blocker, q1)
        self.assertEqual(t.status, TaskStatus.BLOCKED)
        with self.assertRaises(FleetError):
            b.claim("T-1", "xuse")
        b.resolve_question(esc, "retry", "lead")
        self.assertEqual(t.status, TaskStatus.BLOCKED)
        self.assertEqual(t.snapshot.blocker, q1)
        with self.assertRaises(FleetError):
            b.claim("T-1", "xuse")
        b.resolve_question(q1, "no", "user")
        self.assertEqual(t.status, TaskStatus.OPEN)
        self.assertTrue(b.claim("T-1", "xuse"))

    def test_b5r2_deliver_refused_until_q_resolved(self):
        """B5-R2: unresolved irreversible Q blocks deliver; after
        resolving, reclaim -> deliver -> accept -> merge_gate ok.
        Mutation: deleting the deliver guard makes deliver succeed
        into IN_REVIEW and this fails."""
        b, c = board()
        b.add_task("T-1", "work", dispatcher="muse")
        aid, q1 = self._raise_irreversible_q1(b)
        with self.assertRaises(FleetError) as cm:
            b.deliver(aid, "guse", "pr#368", head="abc123")
        self.assertIn(q1, str(cm.exception))
        t = b.tasks["T-1"]
        self.assertEqual(t.status, TaskStatus.BLOCKED)
        gate = b.merge_gate("T-1", "abc123")
        self.assertFalse(gate["ok"])
        self.assertTrue(any(q1 in x for x in gate["blockers"]))
        b.resolve_question(q1, "no", "user")
        self.assertEqual(t.status, TaskStatus.OPEN)
        aid2 = b.claim("T-1", "guse")
        self.assertTrue(b.deliver(aid2, "guse", "pr#368", head="abc123"))
        self.assertEqual(t.status, TaskStatus.IN_REVIEW)
        b.review("T-1", "muse", True, head="abc123")
        self.assertEqual(t.status, TaskStatus.DONE)
        self.assertTrue(b.merge_gate("T-1", "abc123")["ok"])

    def test_b5r2_legacy_in_review_accept_and_gate_refused(self):
        """B5-R2: a legacy IN_REVIEW row (delivered before the guard,
        Q injected unresolved) cannot be accepted and merge_gate is
        not ok; return_for_changes still lands BLOCKED. Mutation:
        deleting the review guard lets accept reach DONE; deleting
        the merge_gate blocker leaves only status/verdict blockers
        with no Q named."""
        from octopus.fleet.models import Question
        b, c = board()
        b.add_task("T-1", "work", dispatcher="muse")
        aid = b.claim("T-1", "guse")
        self.assertTrue(b.deliver(aid, "guse", "pr#368", head="abc123"))
        b.questions["Q-001"] = Question(
            "Q-001", aid, "guse", "spend?", {"yes": "spend", "no": "skip"},
            "no", "user", False, None, None)
        t = b.tasks["T-1"]
        self.assertEqual(t.status, TaskStatus.IN_REVIEW)
        with self.assertRaises(FleetError) as cm:
            b.review("T-1", "muse", True, head="abc123")
        self.assertIn("Q-001", str(cm.exception))
        self.assertEqual(t.status, TaskStatus.IN_REVIEW)
        gate = b.merge_gate("T-1", "abc123")
        self.assertFalse(gate["ok"])
        self.assertTrue(any("Q-001" in x for x in gate["blockers"]))
        # return_for_changes remains allowed, lands BLOCKED on Q-001
        b.review("T-1", "muse", False, note="wait for Q")
        self.assertEqual(t.status, TaskStatus.BLOCKED)
        self.assertEqual(t.snapshot.blocker, "Q-001")
        b.resolve_question("Q-001", "no", "user")
        self.assertEqual(t.status, TaskStatus.OPEN)
        aid2 = b.claim("T-1", "guse")
        self.assertTrue(b.deliver(aid2, "guse", "pr#368", head="abc123"))
        b.review("T-1", "muse", True, head="abc123")
        self.assertEqual(t.status, TaskStatus.DONE)
        self.assertTrue(b.merge_gate("T-1", "abc123")["ok"])

    def test_b5r2_legacy_done_gate_refused_until_q_resolved(self):
        """B5-R2: even a legacy DONE/accepted row with an unresolved
        origin Q fails merge_gate naming the Q; resolving the Q
        (without reopening the DONE card) makes the gate ok.
        Mutation: deleting the merge_gate blocker makes ok True."""
        from octopus.fleet.models import Question
        b, c = board()
        b.add_task("T-1", "work", dispatcher="muse")
        aid = b.claim("T-1", "guse")
        b.deliver(aid, "guse", "pr#368", head="abc123")
        b.review("T-1", "muse", True, head="abc123")
        self.assertTrue(b.merge_gate("T-1", "abc123")["ok"])
        b.questions["Q-001"] = Question(
            "Q-001", aid, "guse", "spend?", {"yes": "spend", "no": "skip"},
            "no", "user", False, None, None)
        gate = b.merge_gate("T-1", "abc123")
        self.assertFalse(gate["ok"])
        self.assertTrue(any("Q-001" in x for x in gate["blockers"]))
        b.resolve_question("Q-001", "no", "user")
        self.assertEqual(b.tasks["T-1"].status, TaskStatus.DONE)
        self.assertTrue(b.merge_gate("T-1", "abc123")["ok"])

    def test_b9_downgrade_active_refused_lead_unclaimed_ok(self):
        b, c = board()
        b.add_task("T-1", "pay", dispatcher="wuse", category="payment")
        b.claim("T-1", "wuse")
        with self.assertRaises(FleetError):
            b.set_category("T-1", "wuse", "")
        b2, _ = board()
        b2.add_task("T-1", "pay", dispatcher="guse", category="payment")
        b2.set_category("T-1", "lead", "")
        self.assertEqual(b2.tasks["T-1"].category, "")

    def test_b5r2_deliver_refused_until_q_resolved_then_full_path(self):
        """B5-R2: unresolved irreversible Q blocks deliver; after
        resolving, deliver/accept/merge_gate all succeed.
        Mutation: deleting the deliver guard makes deliver land
        IN_REVIEW and this fails."""
        b, c = board()
        b.add_task("T-1", "work", dispatcher="muse")
        aid, q1 = self._raise_irreversible_q1(b)
        with self.assertRaises(FleetError) as cm:
            b.deliver(aid, "guse", "out", head="abc123")
        self.assertIn(q1, str(cm.exception))
        self.assertNotEqual(b.tasks["T-1"].status, TaskStatus.IN_REVIEW)
        b.resolve_question(q1, "no", "user")
        # resolve reopens the card; holder re-claims and delivers
        aid2 = b.claim("T-1", "guse")
        self.assertTrue(b.deliver(aid2, "guse", "out", head="abc123"))
        b.review("T-1", "muse", True, head="abc123")
        gate = b.merge_gate("T-1", "abc123")
        self.assertTrue(gate["ok"], gate)

    def _legacy_row_with_unresolved_q(self, b):
        """Legacy row: delivered (IN_REVIEW) while an origin Q is
        still unresolved, as stored before the B5-R2 guards."""
        b.add_task("T-1", "work", dispatcher="muse")
        aid = b.claim("T-1", "guse")
        self.assertTrue(b.deliver(aid, "guse", "out", head="abc123"))
        b.questions["Q-901"] = Question(
            "Q-901", aid, "guse", "spend?", {"yes": "spend", "no": "skip"},
            "no", "user", False, None, None, raised_at=T0)
        return aid, "Q-901"

    def test_b5r2_legacy_in_review_accept_refused_until_q_resolved(self):
        """B5-R2: legacy IN_REVIEW + unresolved Q: accept refused,
        merge_gate ok=false; resolving Q unblocks both.
        Mutation: deleting the review-accept guard lets accept land
        DONE and this fails."""
        b, c = board()
        aid, q1 = self._legacy_row_with_unresolved_q(b)
        with self.assertRaises(FleetError) as cm:
            b.review("T-1", "muse", True, head="abc123")
        self.assertIn(q1, str(cm.exception))
        self.assertEqual(b.tasks["T-1"].status, TaskStatus.IN_REVIEW)
        gate = b.merge_gate("T-1", "abc123")
        self.assertFalse(gate["ok"])
        self.assertTrue(any(q1 in x for x in gate["blockers"]), gate)
        b.resolve_question(q1, "no", "user")
        b.review("T-1", "muse", True, head="abc123")
        self.assertEqual(b.tasks["T-1"].status, TaskStatus.DONE)
        self.assertTrue(b.merge_gate("T-1", "abc123")["ok"])

    def test_b5r2_legacy_done_merge_gate_blocked_by_unresolved_q(self):
        """B5-R2: legacy DONE row (accepted before the guard) with
        an unresolved origin Q: merge_gate lists it as blocker.
        Mutation: deleting the merge_gate Q check makes ok=true
        and this fails."""
        b, c = board()
        aid, q1 = self._legacy_row_with_unresolved_q(b)
        b.questions[q1].resolution = "no"      # accept cleanly first
        b.review("T-1", "muse", True, head="abc123")
        self.assertTrue(b.merge_gate("T-1", "abc123")["ok"])
        b.questions[q1].resolution = None      # legacy DONE + open Q
        gate = b.merge_gate("T-1", "abc123")
        self.assertFalse(gate["ok"])
        self.assertTrue(any(q1 in x for x in gate["blockers"]), gate)
