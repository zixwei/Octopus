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


if __name__ == "__main__":
    unittest.main()
