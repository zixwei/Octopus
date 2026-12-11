import unittest
from datetime import datetime, timedelta, timezone
from octopus.fleet import Board, FleetError, AgentStatus, TaskStatus, ActionKind
from octopus.fleet.wake import should_wake, should_notify_user, choose_model_tier


class Clock:
    def __init__(self): self.t = datetime(2026, 12, 10, 23, 0, tzinfo=timezone.utc)
    def __call__(self): return self.t
    def tick(self, **kw): self.t += timedelta(**kw)


class P0(unittest.TestCase):
    def setUp(self):
        self.c = Clock(); self.b = Board(clock=self.c)
        self.b.add_task("T-040", "deps"); self.b.add_task("T-042", "report", ["T-040"])

    def test_claim_requires_done_deps_and_numbers_attempts(self):
        with self.assertRaises(FleetError): self.b.claim("T-042", "researcher")
        self.b.tasks["T-040"].status = TaskStatus.DONE
        self.assertEqual(self.b.claim("T-042", "researcher"), "T-042#1")
        with self.assertRaises(FleetError): self.b.claim("T-042", "coder")

    def test_cas_claim_loses_to_earlier_writer(self):
        v = self.b.tasks["T-040"].version
        self.b.claim("T-040", "a", expected_version=v)
        with self.assertRaises(FleetError): self.b.claim("T-040", "b", expected_version=v)

    def test_heartbeat_lease_lost_backup_and_stale_delivery(self):
        self.b.tasks["T-040"].status = TaskStatus.DONE
        a1 = self.b.claim("T-042", "coder")
        self.c.tick(minutes=30); hb = self.b.heartbeat("coder", AgentStatus.WORKING, a1, "5/7")
        self.assertEqual(hb.lease_expires, self.c.t + timedelta(minutes=60))
        self.assertIn("HB | coder | working | T-042#1", hb.line())
        self.c.tick(minutes=35); self.assertEqual(self.b.overdue_heartbeats(), ["coder"])
        self.c.tick(minutes=26); res = self.b.sweep("researcher")
        self.assertEqual(res["lost"], [("coder", a1)])
        self.assertEqual(self.b.status_table["coder"].status, AgentStatus.LOST)
        self.assertEqual(self.b.tasks["T-042"].status, TaskStatus.OPEN)
        with self.assertRaises(FleetError): self.b.heartbeat("coder", AgentStatus.WORKING, a1)
        a2 = self.b.claim("T-042", "researcher"); self.assertEqual(a2, "T-042#2")
        self.assertFalse(self.b.deliver(a1, "coder", "out-v1"))
        self.assertTrue(self.b.deliver(a2, "researcher", "out-v2"))
        self.assertEqual(self.b.tasks["T-042"].status, TaskStatus.IN_REVIEW)
        with self.assertRaises(FleetError): self.b.review("T-042", "researcher", True)
        self.b.review("T-042", "reviewer", True)
        self.assertEqual(self.b.tasks["T-042"].status, TaskStatus.DONE)

    def test_lost_not_self_reported_lease_cap_idle_silent(self):
        with self.assertRaises(FleetError): self.b.heartbeat("x", AgentStatus.LOST)
        with self.assertRaises(FleetError): self.b.heartbeat("x", AgentStatus.WORKING)
        with self.assertRaises(FleetError): self.b.claim("T-040", "x", lease=timedelta(hours=5))
        a = self.b.claim("T-040", "x", lease=timedelta(hours=4))
        self.c.tick(hours=3); self.b.heartbeat("x", AgentStatus.WORKING, a)
        self.assertEqual(self.b.tasks["T-040"].lease_expires, self.c.t + timedelta(hours=4))
        self.b.heartbeat("idle-role", AgentStatus.IDLE)
        self.c.tick(hours=10); self.assertNotIn("idle-role", self.b.overdue_heartbeats())

    def test_snapshot_overwrite_limit_and_handoff_view(self):
        a = self.b.claim("T-040", "researcher")
        self.b.update_snapshot(a, "researcher", goal="7-tool report", acceptance=["links per tool"],
                               next_steps=["read Raft docs"])
        card = self.b.handoff_view("T-040")
        for s in ("**Goal**", "**Acceptance**", "**Done**", "**Tried and failed**", "**Decisions**",
                  "**Blocker**", "**Next**", "| claim | T-040#1"):
            self.assertIn(s, card)
        with self.assertRaises(FleetError):
            self.b.update_snapshot(a, "researcher", done=[str(i) for i in range(30)])
        self.assertEqual(self.b.tasks["T-040"].snapshot.done, [])
        with self.assertRaises(FleetError): self.b.update_snapshot(a, "researcher", bogus=1)

    def test_breaker_same_method_then_task_escalation(self):
        a = self.b.claim("T-040", "coder")
        self.assertFalse(self.b.record_failure(a, "coder", "Method A", "timeout")["breaker_tripped"])
        self.assertTrue(self.b.record_failure(a, "coder", "method a", "timeout")["breaker_tripped"])
        with self.assertRaises(FleetError): self.b.check_method("T-040", "METHOD A")
        for i in range(3):
            if i: a = self.b.claim("T-040", "coder")
            r = self.b.fail_attempt(a, "coder", "nope")
        self.assertEqual(r["escalated_to"], "lead")
        self.assertEqual(self.b.tasks["T-040"].status, TaskStatus.BLOCKED)

    def test_question_split_move_on_default_unblock(self):
        self.b.add_task("T-045", "independent")
        a = self.b.claim("T-040", "coder")
        with self.assertRaises(FleetError):
            self.b.raise_question(a, "coder", "?", {"A": "x", "B": "y"}, "B", "user",
                                  reversible=False, default_option="B")
        with self.assertRaises(FleetError):
            self.b.raise_question(a, "coder", "?", {"A": "x"}, "A", "lead", reversible=True)
        r = self.b.raise_question(a, "coder", "which schema?", {"A": "x", "B": "y"}, "B", "lead",
                                  reversible=True, default_option="B",
                                  blocked_part="migrate table", release_parent=True)
        self.assertEqual(self.b.tasks[r["subtask"]].status, TaskStatus.SUSPENDED)
        self.assertIn("T-045", r["next_claimable"])
        with self.assertRaises(FleetError): self.b.resolve_question(r["question"], "A", "coder")
        self.c.tick(hours=25); self.assertEqual(self.b.sweep()["defaulted"], [r["question"]])
        self.assertEqual(self.b.tasks[r["subtask"]].status, TaskStatus.OPEN)
        self.assertEqual(self.b.questions[r["question"]].resolved_by, "default")
        with self.assertRaises(FleetError): self.b.resolve_question(r["question"], "A", "lead")

    def test_action_card_guard(self):
        a = self.b.claim("T-040", "coder")
        act = "merge feat/x into main"
        cid = self.b.propose_action(a, "coder", act, ActionKind.IRREVERSIBLE, "12 files",
                                    "T-047 blocked", "revert merge commit", "user")
        with self.assertRaises(FleetError): self.b.guard_action(cid, act)
        with self.assertRaises(FleetError): self.b.decide_action(cid, "coder", True)
        self.b.decide_action(cid, "user", True)
        with self.assertRaises(FleetError): self.b.guard_action(cid, "force-push main")
        self.b.guard_action(cid, act)
        with self.assertRaises(FleetError): self.b.guard_action(cid, act)
        c2 = self.b.propose_action(a, "coder", "buy API credits", "spend", "$20", "-", "-", "user")
        self.b.decide_action(c2, "user", False, "use free tier")
        self.assertIn("A-002 rejected: use free tier -> switch route",
                      self.b.tasks["T-040"].snapshot.decisions)

    def test_wake_rules(self):
        self.assertTrue(should_wake("coder", "mentioned", channel="ops", muted=frozenset({"ops"})))
        self.assertFalse(should_wake("coder", "browse_channel"))
        self.assertFalse(should_wake("coder", "dependency_done", channel="ops", muted=frozenset({"ops"})))
        self.assertFalse(should_notify_user("progress"))
        self.assertTrue(should_notify_user("action_card_for_user"))
        self.assertEqual(choose_model_tier("heartbeat"), "light")
        self.assertEqual(choose_model_tier("code", failures=1), "heavy")
        self.assertEqual(choose_model_tier("unknown"), "medium")


    # --- B1-B6 fixes ---
    def test_b1_wrong_role_delivery_rejected_not_stale(self):
        a = self.b.claim("T-040", "coder")
        with self.assertRaises(FleetError):
            self.b.deliver(a, "researcher", "out-x")
        # The live attempt is untouched: the real holder can still deliver.
        self.assertEqual(self.b.tasks["T-040"].attempts[0].status.name, "ACTIVE")
        self.assertTrue(self.b.deliver(a, "coder", "out-v1"))
        # A stale delivery after expiry keeps the EXPIRED record, not STALE.
        self.b.tasks["T-040"].status = TaskStatus.DONE  # not used, just guard

    def test_b1_stale_delivery_keeps_expired_status(self):
        a = self.b.claim("T-040", "coder")
        self.c.tick(hours=2)
        self.b.sweep("researcher")
        self.assertEqual(self.b.tasks["T-040"].attempts[0].status.name, "EXPIRED")
        self.assertFalse(self.b.deliver(a, "coder", "out-late"))
        self.assertEqual(self.b.tasks["T-040"].attempts[0].status.name, "EXPIRED")

    def test_b2_action_card_only_user_confirms(self):
        a = self.b.claim("T-040", "coder")
        with self.assertRaises(FleetError):
            self.b.propose_action(a, "coder", "merge main", "irreversible", "-", "-", "-", "coder")
        with self.assertRaises(FleetError):
            self.b.propose_action(a, "coder", "merge main", "irreversible", "-", "-", "-", "lead")
        cid = self.b.propose_action(a, "coder", "merge main", "irreversible", "-", "-", "-", "user")
        with self.assertRaises(FleetError):
            self.b.decide_action(cid, "lead", True)
        self.b.decide_action(cid, "user", True)

    def test_b3_snapshot_limit_enforced_on_internal_appends(self):
        a = self.b.claim("T-040", "coder")
        for i in range(30):
            # record_failure would ban the method after 2, so use distinct methods
            self.b.record_failure(a, "coder", f"method-{i}", "timeout")
        card = self.b.handoff_view("T-040")
        self.assertLessEqual(len(card.splitlines()), 40)  # snapshot part stays capped
        snap_lines = len(self.b.handoff_view("T-040").split("## Handoff snapshot")[1].splitlines())
        self.assertLessEqual(snap_lines, 25)

    def test_b4_blocked_task_reopens_after_q_resolved(self):
        a = self.b.claim("T-040", "coder")
        r = self.b.raise_question(a, "coder", "which?", {"A": "x", "B": "y"}, "B", "lead",
                                  reversible=True)
        self.assertEqual(self.b.tasks["T-040"].status, TaskStatus.BLOCKED)
        self.assertEqual(self.b.status_table["coder"].status, AgentStatus.BLOCKED)
        self.assertEqual(r["next_claimable"], [])  # no second task while blocked
        self.b.resolve_question(r["question"], "B", "lead")
        self.assertEqual(self.b.tasks["T-040"].status, TaskStatus.OPEN)
        self.assertIn(self.b.tasks["T-040"], self.b.claimable())

    def test_b4_fail_attempt_escalation_creates_q_and_unblocks(self):
        a = self.b.claim("T-040", "coder")
        for i in range(3):
            if i:
                a = self.b.claim("T-040", "coder")
            r = self.b.fail_attempt(a, "coder", "nope")
        self.assertEqual(r["escalated_to"], "lead")
        qid = r["escalation_question"]
        self.assertIsNotNone(qid)
        self.assertEqual(self.b.tasks["T-040"].status, TaskStatus.BLOCKED)
        self.b.resolve_question(qid, "retry", "lead")
        self.assertEqual(self.b.tasks["T-040"].status, TaskStatus.OPEN)
        self.assertIn(self.b.tasks["T-040"], self.b.claimable())

    def test_b5_store_json_roundtrip_and_rejects_bad_file(self):
        import os, tempfile
        from octopus.fleet.store import FileStore
        a = self.b.claim("T-040", "coder")
        self.b.update_snapshot(a, "coder", goal="x")
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "fleet_state.json")
            s = FileStore(p)
            fp = s.save(self.b)
            b2 = Board(clock=self.c)
            fp2 = s.load(b2)
            self.assertEqual(fp, fp2)
            self.assertEqual(b2.tasks["T-040"].snapshot.goal, "x")
            self.assertEqual(b2.tasks["T-040"].holder, "coder")
            # Corrupt file is rejected, never loaded in part.
            with open(p, "w") as f:
                f.write("not json {")
            with self.assertRaises(ValueError):
                FileStore(p).load(Board(clock=self.c))
            # Pickle bytes are rejected as non-JSON.
            with open(p, "wb") as f:
                f.write(b"\x80\x04\x95\x00\x00\x00\x00\x00\x00\x00.")
            with self.assertRaises(ValueError):
                FileStore(p).load(Board(clock=self.c))

    def test_b6_wake_on_decide_action_and_resolve_question(self):
        from octopus.fleet.wake import event_wake_targets
        events = []
        b = Board(clock=self.c, on_event=events.append)
        b.add_task("T-040", "x")
        a = b.claim("T-040", "coder")
        cid = b.propose_action(a, "coder", "merge main", "irreversible", "-", "-", "-", "user")
        b.decide_action(cid, "user", True)
        targets = [t for ev in events for t in event_wake_targets(b, ev)]
        self.assertIn(("coder", "own_q_or_card_reply"), targets)
        r = b.raise_question(a, "coder", "which?", {"A": "x", "B": "y"}, "B", "lead",
                             reversible=True)
        events.clear()
        b.resolve_question(r["question"], "B", "lead")
        targets = [t for ev in events for t in event_wake_targets(b, ev)]
        self.assertIn(("coder", "own_q_or_card_reply"), targets)

    def test_b6_dependency_done_wakes_holder_not_stale_role(self):
        from octopus.fleet.wake import event_wake_targets
        from octopus.fleet.models import Event
        self.b.tasks["T-040"].status = TaskStatus.DONE
        a = self.b.claim("T-042", "researcher")
        ev = Event(self.c.t, "reviewer", "accept_done", "T-040")
        self.assertIn(("researcher", "dependency_done"), event_wake_targets(self.b, ev))

    def test_lease_zero_rejected_and_idle_heartbeat_no_renew(self):
        with self.assertRaises(FleetError):
            self.b.claim("T-040", "x", lease=timedelta(0))
        a = self.b.claim("T-040", "x", lease=timedelta(hours=2))
        exp = self.b.tasks["T-040"].lease_expires
        self.c.tick(minutes=10)
        self.b.heartbeat("x", AgentStatus.IDLE, a)
        self.assertEqual(self.b.tasks["T-040"].lease_expires, exp)

    def test_unknown_ids_raise_fleet_error(self):
        with self.assertRaises(FleetError):
            self.b.resolve_question("Q-999", "A", "lead")
        with self.assertRaises(FleetError):
            self.b.decide_action("A-999", "user", True)


if __name__ == "__main__":
    unittest.main()
