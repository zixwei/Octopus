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
        self.e = ConfirmEngine(self.path, {"alice", "bob"}, {"env1"}, r01_check=lambda req: True)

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
        e2 = ConfirmEngine(self.path, {"alice", "bob"}, {"env1"}, r01_check=lambda req: True)  # restart, timing persisted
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


class TestWuseB1B4(unittest.TestCase):
    # B3: warning metric t0, then security immediate t60 must report
    def test_b3_immediate_cross_class_not_swallowed(self):
        e = AlertEngine()
        self.assertEqual(e.ingest("x", "warning", "metric", 0)[0]["kind"], "alert")
        ev = e.ingest("x", "warning", "security", 60)
        self.assertEqual([(v["kind"], v["cls"]) for v in ev], [("immediate", "security")])
        self.assertEqual(e.ingest("x", "warning", "security", 120), [])  # then dedup
        ev = e.ingest("x", "critical", "data_loss", 180)  # another immediate class
        self.assertEqual(ev[0]["kind"], "immediate")

    def test_minor_invalid_severity_no_keyerror(self):
        e = AlertEngine()
        ev = e.ingest("x", "fatal", "metric", 0)
        self.assertEqual(ev[0]["reason"], "INVALID_SEVERITY")
        self.assertEqual(e.ingest("x", None, "metric", 0)[0]["kind"], "invalid")
        self.assertEqual(len(e.ingest("x", "warning", "metric", 1)), 1)  # no cycle poisoned

    # B2: no hook / hook raises / non-True -> rejected R01
    def test_b2_r01_missing_or_raising_hook_rejects(self):
        for hook in (None, lambda req: 1 / 0, lambda req: "yes", lambda req: None):
            e = ConfirmEngine(None, {"alice"}, {"env1"}, r01_check=hook)
            e.create("r1", ENV, "alice", 0)
            r = e.decide("r1", "alice", "confirm", H)
            self.assertEqual((r["state"], r["reason"]), ("rejected", "R01"), hook)

    def test_minor_envelope_nonstring_rejected(self):
        e = ConfirmEngine(None, {"alice"}, {"env1"}, r01_check=lambda req: True)
        for i, bad in enumerate([dict(ENV, requester=123), dict(ENV, action=["write"]),
                                 dict(ENV, payload_hash=None), dict(ENV, envelope_id=7),
                                 dict(ENV, action="  ")]):
            r = e.create(f"r{i}", bad, "alice", 0)
            self.assertEqual((r["state"], r["reason"]), ("rejected", "UNREGISTERED"), bad)

    # B4: late tick at 21h backfills slots 1-5 once each, no coalesce
    def test_b4_late_tick_backfills_slots_1_to_5(self):
        e = ConfirmEngine(None, {"alice"}, {"env1"}, r01_check=lambda req: True)
        e.create("r1", ENV, "alice", 0)
        ev = e.tick(21 * H)
        self.assertEqual([x["slot"] for x in ev], [1, 2, 3, 4, 5])
        self.assertEqual(e.tick(21 * H + 60), [])  # idempotent rescan
        self.assertEqual(e.tick(23 * H), [])

    def test_b4_reassign_past_deadline_timeout_terminal(self):
        e = ConfirmEngine(None, {"alice", "bob"}, {"env1"}, r01_check=lambda req: True)
        e.create("r1", ENV, "alice", 0)
        r = e.reassign("r1", "bob", 24 * H)
        self.assertEqual(r["state"], "timeout_rejected")
        self.assertEqual(e.decide("r1", "bob", "confirm", 24 * H)["state"], "timeout_rejected")
        e.create("r2", ENV, "alice", 0)
        self.assertEqual(e.reassign("r2", "bob", 25 * H)["state"], "timeout_rejected")

    # B1: real-entry pins. main.py is too heavy to import here, so pin
    # the actual call sites in its source + exercise the production
    # factory/loop the routes use (no fake-only seam).
    def test_b1_real_entry_call_sites_in_main(self):
        import pathlib
        here = pathlib.Path(__file__).parent
        main_py = next(c for c in (here / "main.py",
                                   here.parent / "app" / "main.py")
                       if c.exists())
        src = main_py.read_text()
        health = src[src.index('@app.get("/health")'):]
        health = health[:health.index("\n\n\n#")]
        self.assertIn("_CARDS_HEALTH.health_tick", health)
        self.assertIn("logger.exception", health)  # never blocks /health
        rest = src[src.index("def _rest_confirm"):]
        rest = rest[:rest.index("\n\ndef _rest_burn")]
        self.assertIn("_CARDS_CONFIRM.confirm_gate", rest)
        self.assertIn("decide_confirm", rest)
        self.assertIn("cards_confirm_unavailable", rest)  # fail-closed
        self.assertLess(rest.index("confirm_gate"),
                        rest.index("enforce_confirm"))
        self.assertIn("async def _start_cards_confirm", src)
        self.assertIn("create_task(_CARDS_CONFIRM.confirm_loop())", src)
        self.assertIn("from app import cards_wiring", src)
        # B3: #434 branch has no #432 vault caller; do not pin it here.

    def test_b1_production_factory_r01_and_loop(self):
        import asyncio, logging
        from app.cards_wiring import HealthAlertWiring, McpConfirmWiring, make_production
        rows = {"ap1": {"status": "granted", "tenant_id": "t1",
                        "requested_by": "agent"}}
        class Approvals:
            @staticmethod
            def get_approval(aid, tenant_id=None):
                return rows.get(aid)
        health, confirm = make_production(
            Approvals, logging.getLogger("test"))
        self.assertEqual(health.health_tick({"status": "ok", "db_ok": True}, now=0), [])
        # pending first (no approval), then granted presentation binds
        req = confirm.confirm_gate(tenant_id="t1", operation="rest.x",
                                   target="tgt", args={"a": 1},
                                   requester="agent", assignee="t1", now=0)
        self.assertEqual(req["state"], "pending")
        req2 = confirm.confirm_gate(tenant_id="t1", operation="rest.x",
                                    target="tgt", args={"a": 1},
                                    requester="agent", assignee="t1",
                                    approval_id="ap1", now=10)
        self.assertEqual(req2["req_id"], req["req_id"])
        self.assertEqual(confirm.decide_confirm(req["req_id"], "t1", now=20)["state"],
                         "confirmed")
        # R-01 fail-closed: unknown approval never confirms
        bad = confirm.confirm_gate(tenant_id="t1", operation="rest.y",
                                   target="tgt", args={"a": 2},
                                   requester="agent", assignee="t1",
                                   approval_id="nope", now=0)
        self.assertEqual(confirm.decide_confirm(bad["req_id"], "t1", now=20)["state"],
                         "rejected")
        # scheduler loop ticks (reminders) and survives cancellation
        async def run_loop():
            task = asyncio.create_task(confirm.confirm_loop(interval=1))
            await asyncio.sleep(0.05)
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        asyncio.run(run_loop())

    def _prod(self):
        import logging
        from app.cards_wiring import make_production
        rows = {"ap1": {"status": "granted", "tenant_id": "t1",
                        "requested_by": "agent"}}
        class Approvals:
            @staticmethod
            def get_approval(aid, tenant_id=None):
                return rows.get(aid)
        return make_production(Approvals, logging.getLogger("test"))[1]

    def _gate(self, confirm, approval_id, args=None, now=0):
        return confirm.confirm_gate(
            tenant_id="t1", operation="rest.x", target="tgt",
            args=args if args is not None else {"a": 1},
            requester="agent", assignee="t1",
            approval_id=approval_id, now=now)

    # B1: invalid approval first must not poison a later valid one
    def test_b1_invalid_then_valid_not_poisoned(self):
        confirm = self._prod()
        bad = self._gate(confirm, "nope")
        self.assertEqual(confirm.decide_confirm(bad["req_id"], "t1", now=10)["state"],
                         "rejected")
        good = self._gate(confirm, "ap1", now=20)
        self.assertNotEqual(good["req_id"], bad["req_id"])
        self.assertEqual(good["state"], "pending")
        self.assertEqual(confirm.decide_confirm(good["req_id"], "t1", now=30)["state"],
                         "confirmed")

    # B2: confirmed req must not bless a later invalid approval;
    # distinct payloads get distinct reqs
    def test_b2_confirmed_then_invalid_not_reused(self):
        confirm = self._prod()
        good = self._gate(confirm, "ap1")
        self.assertEqual(confirm.decide_confirm(good["req_id"], "t1", now=10)["state"],
                         "confirmed")
        bad = self._gate(confirm, "nope", now=20)
        self.assertNotEqual(bad["req_id"], good["req_id"])
        self.assertEqual(confirm.decide_confirm(bad["req_id"], "t1", now=30)["state"],
                         "rejected")
        other = self._gate(confirm, "ap1", args={"a": 2}, now=40)
        self.assertNotEqual(other["req_id"], good["req_id"])
        self.assertEqual(other["state"], "pending")

if __name__ == "__main__":
    unittest.main()
