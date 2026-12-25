import os, tempfile, unittest
from app.alert_engine import AlertEngine
from app.confirm_engine import ConfirmEngine

H = 3600


class TestE4(unittest.TestCase):
    def test_dedup_30min_and_cross_window(self):
        e = AlertEngine()
        self.assertEqual(len(e.ingest("cpu", "warning", "metric", 0)), 1)
        self.assertEqual(e.ingest("cpu", "warning", "metric", 10 * 60), [])
        self.assertEqual(e.ingest("cpu", "warning", "metric", 29 * 60), [])
        self.assertEqual(len(e.ingest("cpu", "warning", "metric", 31 * 60)), 1)

    def test_escalate_2h_once_and_recovery_once(self):
        e = AlertEngine()
        e.ingest("disk", "warning", "metric", 0)
        self.assertEqual(e.tick(2 * H - 1), [])
        self.assertEqual([x["kind"] for x in e.tick(2 * H)], ["escalated"])
        self.assertEqual(e.tick(3 * H), [])
        self.assertEqual([x["kind"] for x in e.recover("disk", 3 * H)], ["recovered"])
        self.assertEqual(e.recover("disk", 3 * H + 1), [])
        # new cycle after recovery, escalate clock resets
        self.assertEqual(len(e.ingest("disk", "warning", "metric", 4 * H)), 1)
        self.assertEqual(e.tick(5 * H), [])

    def test_recovery_before_2h_no_escalate(self):
        e = AlertEngine()
        e.ingest("net", "warning", "metric", 0)
        e.recover("net", H)
        self.assertEqual(e.tick(3 * H), [])

    def test_immediate_classes_first_report(self):
        e = AlertEngine()
        for cls in ("security", "data_loss", "service_down"):
            ev = e.ingest("c-" + cls, "critical", cls, 0)
            self.assertEqual(ev[0]["kind"], "immediate")
            self.assertEqual(e.ingest("c-" + cls, "critical", cls, 60), [])  # then dedup

    def test_severity_jump_not_swallowed(self):
        e = AlertEngine()
        e.ingest("mem", "warning", "metric", 0)
        ev = e.ingest("mem", "critical", "metric", 60)
        self.assertEqual(ev[0]["kind"], "severity_up")
        self.assertEqual(e.ingest("mem", "warning", "metric", 120), [])

    def test_db_debounce(self):
        e = AlertEngine(db_fail_threshold=3, db_ok_threshold=2)
        self.assertEqual(e.record_db(False, 0), [])
        self.assertEqual(e.record_db(True, 1), [])   # flap resets
        self.assertEqual(e.record_db(False, 2), [])
        self.assertEqual(e.record_db(False, 3), [])
        self.assertEqual(len(e.record_db(False, 4)), 1)  # confirmed down
        self.assertEqual(e.record_db(False, 5), [])
        self.assertEqual(e.record_db(True, 6), [])
        self.assertEqual([x["kind"] for x in e.record_db(True, 7)], ["recovered"])
        self.assertEqual(e.record_db(True, 8), [])


ENV = {"envelope_id": "env1", "requester": "agent", "action": "write", "payload_hash": "abc"}


class TestDr(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, "store.json")
        self.e = ConfirmEngine(self.path, {"alice", "bob"}, {"env1"})

    def test_unregistered_default_deny(self):
        r = self.e.create("r1", ENV, "mallory", 0)
        self.assertEqual((r["state"], r["reason"]), ("rejected", "UNREGISTERED"))
        r = self.e.create("r2", dict(ENV, envelope_id="nope"), "alice", 0)
        self.assertEqual(r["state"], "rejected")
        r = self.e.create("r3", {"envelope_id": "env1"}, "alice", 0)  # D envelope incomplete
        self.assertEqual(r["state"], "rejected")

    def test_remind_4h_idempotent_and_restart(self):
        self.e.create("r1", ENV, "alice", 0)
        self.assertEqual(self.e.tick(4 * H - 1), [])
        ev = self.e.tick(4 * H)
        self.assertEqual([(x["kind"], x["slot"]) for x in ev], [("remind", 1)])
        self.assertEqual(self.e.tick(4 * H + 60), [])  # rescan no resend
        e2 = ConfirmEngine(self.path, {"alice", "bob"}, {"env1"})  # restart, timing persisted
        self.assertEqual(e2.tick(4 * H + 120), [])
        self.assertEqual([x["slot"] for x in e2.tick(8 * H)], [2])

    def test_confirm_before_deadline_wins(self):
        self.e.create("r1", ENV, "alice", 0)
        r = self.e.decide("r1", "alice", "confirm", 23 * H)
        self.assertEqual(r["state"], "confirmed")
        self.assertEqual(self.e.tick(25 * H), [])  # timeout cannot override

    def test_timeout_wins_at_deadline(self):
        self.e.create("r1", ENV, "alice", 0)
        r = self.e.decide("r1", "alice", "confirm", 24 * H)  # at deadline: timeout first
        self.assertEqual(r["state"], "timeout_rejected")
        self.e.create("r2", ENV, "alice", 0)
        ev = self.e.tick(24 * H)
        self.assertEqual(ev[0]["kind"], "timeout_rejected")
        self.assertEqual(self.e.decide("r2", "alice", "confirm", 24 * H)["state"], "timeout_rejected")

    def test_reassign_no_release_old_assignee_rejected(self):
        self.e.create("r1", ENV, "alice", 0)
        r = self.e.reassign("r1", "bob", H, reason="absent")
        self.assertEqual((r["state"], r["assignee"]), ("pending", "bob"))
        self.assertEqual(self.e.decide("r1", "alice", "confirm", 2 * H).get("error"), "NOT_ASSIGNEE")
        self.assertEqual(self.e.get("r1")["state"], "pending")
        ev = self.e.tick(4 * H)
        self.assertEqual(ev[0]["assignee"], "bob")  # reminder to new assignee
        self.assertEqual(self.e.decide("r1", "bob", "confirm", 5 * H)["state"], "confirmed")

    def test_r01_no_bypass(self):
        e = ConfirmEngine(None, {"alice"}, {"env1"}, r01_check=lambda req: False)
        e.create("r1", ENV, "alice", 0)
        r = e.decide("r1", "alice", "confirm", H)
        self.assertEqual((r["state"], r["reason"]), ("rejected", "R01"))


if __name__ == "__main__":
    unittest.main()
