"""Tests for cost_calls + model_routing (#a23igb, D1-D6).

Run tree-out:  python3 -m unittest test_cost_routing -v
"""
import unittest
from datetime import date, datetime, timedelta, timezone

from app.cost_calls import (
    CallRow, CostCallError, CostCallLedger, LegacyRow, PriceEntry,
    coverage, day_window, present_legacy, priced_row, reconcile,
    three_views, unit_totals, week_window,
)
from app.model_routing import (
    AMD_WHITELIST, MAX_SWITCHES_PER_CALL, OWN_TOKEN, ROUTING_TABLE,
    RoutingError, route_call, sample_size_for_week, sampling_decision,
)

T0 = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)  # a Monday


def row(call_id="c1", source="hub_metered", **kw):
    base = dict(call_id=call_id, agent_id="xuse", task_id="a23igb",
                model="DeepSeek-V4.1-Flash", occurred_at=T0,
                recorded_at=T0, source=source)
    base.update(kw)
    return CallRow(**base)


def ok_resp(content="done", usage=None):
    resp = {"status": 200, "choices": [
        {"finish_reason": "stop", "message": {"content": content}}]}
    if usage:
        resp["usage"] = usage
    return resp


class DedupTest(unittest.TestCase):
    def test_same_call_id_idempotent(self):
        led = CostCallLedger()
        self.assertEqual(led.record(row(tokens_in=10)).outcome, "inserted")
        again = led.record(row(tokens_in=10))
        self.assertEqual(again.outcome, "duplicate")
        self.assertEqual(len(led), 1)
        self.assertEqual(unit_totals(led.rows())["tokens_in"]["total"], 10)

    def test_hub_wins_over_self_both_orders(self):
        led = CostCallLedger()
        led.record(row(source="self_reported", tokens_in=99))
        up = led.record(row(source="hub_metered", tokens_in=10))
        self.assertEqual(up.outcome, "upgraded_to_hub")
        self.assertEqual(led.rows()[0].tokens_in, 10)
        drop = led.record(row(source="self_reported", tokens_in=99))
        self.assertEqual(drop.outcome, "dropped_self_after_hub")
        self.assertEqual(len(led), 1)
        self.assertEqual(unit_totals(led.rows())["tokens_in"]["total"], 10)

    def test_attempt_rows_link_parent(self):
        led = CostCallLedger()
        led.record(row("root", status="failed"))
        led.record(row("a2", parent_call_id="root", attempt_index=2,
                       tokens_in=5, tokens_out=7))
        rows = led.rows()
        self.assertEqual([r.root_call_id for r in rows], ["root", "root"])
        with self.assertRaises(CostCallError):
            row("bad", attempt_index=2)  # no parent
        with self.assertRaises(CostCallError):
            row("bad2", parent_call_id="x")  # attempt 1 with parent


class UnitsTest(unittest.TestCase):
    def test_null_not_zero_and_no_cross_unit_sum(self):
        rows = [row("c1", tokens_in=100, points=None, usd=None),
                row("c2", tokens_in=None, points=2.5, gpu_hours=None,
                    )]
        totals = unit_totals(rows)
        self.assertEqual(totals["tokens_in"], {"count": 1, "total": 100})
        self.assertEqual(totals["points"], {"count": 1, "total": 2.5})
        self.assertEqual(totals["usd"], {"count": 0, "total": None})
        self.assertEqual(totals["gpu_hours"], {"count": 0, "total": None})

    def test_measured_zero_is_distinct(self):
        totals = unit_totals([row(points=0.0)])
        self.assertEqual(totals["points"], {"count": 1, "total": 0.0})

    def test_gpu_hours_require_source_and_association(self):
        with self.assertRaises(CostCallError):
            row(gpu_hours=1.5)
        with self.assertRaises(CostCallError):
            row(gpu_hours=1.5, gpu_source="provider_reported",
                gpu_association="job_id")  # missing job id
        ok = row(gpu_hours=1.5, gpu_source="provider_reported",
                 gpu_association="job_id", gpu_job_id="job-7")
        self.assertEqual(ok.gpu_hours, 1.5)

    def test_negative_and_bool_rejected(self):
        with self.assertRaises(CostCallError):
            row(tokens_in=-1)
        with self.assertRaises(CostCallError):
            row(points=True)


class PriceTest(unittest.TestCase):
    def test_unknown_price_usd_null_not_estimated(self):
        r = priced_row(row(tokens_in=1000, tokens_out=1000), None)
        self.assertIsNone(r.usd)

    def test_price_table_version_and_source_stored(self):
        entry = PriceEntry("DeepSeek-V4.1-Flash", 1.0, 2.0,
                           "v2026-12-25", "vendor pricing page")
        r = priced_row(row(tokens_in=1_000_000, tokens_out=500_000), entry)
        self.assertEqual(r.usd, 2.0)
        self.assertEqual(r.price_table_version, "v2026-12-25")
        self.assertEqual(r.price_source, "vendor pricing page")

    def test_unmeasured_priced_side_unknown(self):
        entry = PriceEntry("DeepSeek-V4.1-Flash", 1.0, 2.0, "v1", "src")
        r = priced_row(row(tokens_in=100, tokens_out=None), entry)
        self.assertIsNone(r.usd)


class LegacyTest(unittest.TestCase):
    def test_legacy_not_double_counted_with_new_usd(self):
        new = [row("c1", usd=1.25, usd_source="provider_reported")]
        legacy = [
            LegacyRow("e1", "xuse", "a23igb", "hub_measured", 125,
                      call_id="c1"),          # same spend as new row
            LegacyRow("e2", "xuse", None, "subscription", 2000),
        ]
        out = present_legacy(legacy, new)
        self.assertEqual(out["presented_count"], 1)
        self.assertEqual(len(out["superseded"]), 1)
        self.assertEqual(out["legacy_by_tier"]["subscription"]["amount_cents"],
                         2000)
        self.assertNotIn("hub_measured", out["legacy_by_tier"])


class CoverageTest(unittest.TestCase):
    def test_unknown_denominator_no_percentage(self):
        cov = coverage([row()], None)
        self.assertEqual(cov.status, "unknown")
        self.assertIsNone(cov.attempt_coverage)
        cov2 = coverage([row()], [row()], denominator_complete=False)
        self.assertEqual(cov2.status, "unknown")
        self.assertIsNone(cov2.attempt_coverage)

    def test_low_coverage_labelled_with_actions(self):
        log = [row(f"c{i}") for i in range(10)]
        cov = coverage(log[:4], log)
        self.assertEqual(cov.status, "low")
        self.assertAlmostEqual(cov.attempt_coverage, 0.4)
        self.assertIn("LOW COVERAGE", cov.label)
        self.assertTrue(cov.actions)

    def test_attempt_and_call_basis(self):
        log = [row("root", status="failed"),
               row("a2", parent_call_id="root", attempt_index=2)]
        cov = coverage(log[:1], log)
        self.assertAlmostEqual(cov.attempt_coverage, 0.5)
        self.assertAlmostEqual(cov.call_coverage, 1.0)


class ReconcileTest(unittest.TestCase):
    def test_views_and_reconciled_when_diff_zero(self):
        rows = [row("c1", tokens_in=10, tokens_out=3, points=0.5),
                row("c2", agent_id="wuse", model="Qwen4-35B-A3B",
                    task_id="yt6e0n", tokens_in=20, tokens_out=4,
                    points=0.25)]
        win = day_window(date(2026, 12, 21))
        # T0 is 12:00 UTC = 07:00 ET on 2026-12-21: inside the ET day.
        # usd/gpu_hours declared NA for this window (B3); without the
        # declaration their NULLs would block reconciliation.
        rec = reconcile(rows, list(rows), win,
                        not_applicable_units=("usd", "gpu_hours"))
        self.assertTrue(rec.reconciled, rec.per_unit)
        self.assertEqual(rec.views["by_agent"]["xuse"]["tokens_in"]["total"], 10)
        self.assertEqual(rec.views["by_model"]["Qwen4-35B-A3B"]["points"],
                         {"count": 1, "total": 0.25})
        self.assertEqual(rec.unknown_units, ())
        self.assertTrue(rec.identity_match)
        self.assertEqual(rec.views["by_task"]["yt6e0n"]["tokens_in"]["total"], 20)

    def test_nonzero_diff_not_reconciled(self):
        ledger = [row("c1", tokens_in=10)]
        log = [row("c1", tokens_in=10), row("c2", tokens_in=5)]
        rec = reconcile(ledger, log, day_window(date(2026, 12, 21)))
        self.assertFalse(rec.reconciled)
        self.assertEqual(rec.per_unit["tokens_in"]["count_diff"], -1)
        self.assertEqual(rec.per_unit["tokens_in"]["total_diff"], -5)
        self.assertIn("NOT reconciled", rec.disposition)

    def test_week_window_et_and_late_cutoff(self):
        win = week_window(date(2026, 12, 25))  # Friday
        self.assertEqual(win.start.date(), date(2026, 12, 21))  # Monday ET
        self.assertEqual(win.end.date(), date(2026, 12, 28))
        late = row("late", occurred_at=datetime(2026, 12, 22, 12,
                                                tzinfo=timezone.utc),
                   recorded_at=win.late_cutoff + timedelta(hours=1),
                   tokens_in=3)
        rec = reconcile([late], [], win)
        self.assertEqual([r.call_id for r in rec.late_rows], ["late"])
        self.assertEqual(rec.per_unit["tokens_in"]["ledger_count"], 0)


class RoutingTableTest(unittest.TestCase):
    def test_amd_whitelist_first_own_token_last(self):
        for task_type, chain in ROUTING_TABLE.items():
            self.assertEqual(set(chain[:3]), set(AMD_WHITELIST), task_type)
            self.assertEqual(chain[-1], OWN_TOKEN, task_type)


class FaultInjectionTest(unittest.TestCase):
    def test_preferred_429_auto_fallback_and_no_double_billing(self):
        chain = ROUTING_TABLE["review_second_read"]
        calls = []

        def caller(model):
            calls.append(model)
            if model == chain[0]:
                return {"status": 429, "headers": {"Retry-After": "2"}}
            return ok_resp("second read ok",
                           usage={"prompt_tokens": 100,
                                  "completion_tokens": 50, "cost": 0.25})

        waits = []
        result = route_call("review_second_read", caller,
                            sleep=waits.append, root_call_id="root-1")
        self.assertEqual(calls, [chain[0], chain[1]])
        self.assertEqual(result.actual_model, chain[1])
        self.assertEqual(result.switches, 1)
        self.assertIn("http_429", result.fallback_reason)
        self.assertIn(chain[1], result.delivery_note())
        self.assertEqual(waits, [2.0])  # Retry-After honoured

        # Record every attempt; then re-record all (retry of the
        # recording itself) and also a self-report of the success:
        # totals must not move (D1 idempotency / no double billing).
        led = CostCallLedger()
        now = T0
        for a in result.attempts:
            led.record(CallRow(
                call_id=a.call_id, parent_call_id=a.parent_call_id,
                attempt_index=a.attempt_index, agent_id="xuse",
                task_id="a23igb", model=a.model, occurred_at=now,
                recorded_at=now, source="hub_metered", status=a.status,
                tokens_in=a.usage.get("tokens_in"),
                tokens_out=a.usage.get("tokens_out"),
                points=a.usage.get("points")))
        before = unit_totals(led.rows())
        for a in result.attempts:  # duplicate recording pass
            led.record(CallRow(
                call_id=a.call_id, parent_call_id=a.parent_call_id,
                attempt_index=a.attempt_index, agent_id="xuse",
                task_id="a23igb", model=a.model, occurred_at=now,
                recorded_at=now, source="hub_metered", status=a.status,
                tokens_in=a.usage.get("tokens_in"),
                tokens_out=a.usage.get("tokens_out"),
                points=a.usage.get("points")))
        success = result.attempts[-1]
        led.record(CallRow(  # self-report of same call: hub wins
            call_id=success.call_id, parent_call_id=success.parent_call_id,
            attempt_index=success.attempt_index, agent_id="xuse",
            task_id="a23igb", model=success.model, occurred_at=now,
            recorded_at=now, source="self_reported",
            tokens_in=999, tokens_out=999, points=9.9))
        self.assertEqual(len(led), 2)  # one row per attempt, no dupes
        self.assertEqual(unit_totals(led.rows()), before)
        self.assertEqual(before["points"], {"count": 1, "total": 0.25})
        self.assertEqual(before["tokens_in"], {"count": 1, "total": 100})

    def test_all_triggers_switch(self):
        bad = {
            "http_503": {"status": 503},
            "empty": ok_resp("   "),
            "truncated": {"status": 200, "choices": [
                {"finish_reason": "length",
                 "message": {"content": "partial"}}]},
            "malformed": {"status": 200, "choices": []},
        }
        for name, resp in bad.items():
            seen = []

            def caller(model, resp=resp, seen=seen):
                seen.append(model)
                return resp if len(seen) == 1 else ok_resp("ok")

            result = route_call("summary", caller)
            self.assertEqual(result.switches, 1, name)
            self.assertIn(name.split("_")[0], result.fallback_reason)

        def timeout_caller(model):
            if not hasattr(timeout_caller, "seen"):
                timeout_caller.seen = True
                raise TimeoutError()
            return ok_resp("ok")

        result = route_call("code", timeout_caller)
        self.assertIn("timeout", result.fallback_reason)

    def test_switch_cap_stops_and_reports(self):
        def caller(model):
            return {"status": 503}

        with self.assertRaises(RoutingError) as ctx:
            route_call("code", caller)
        # 1 preferred + MAX_SWITCHES fallbacks, then stop: own token
        # (5th in chain) is never reached past the cap.
        self.assertEqual(len(ctx.exception.attempts),
                         1 + MAX_SWITCHES_PER_CALL)
        self.assertNotIn(OWN_TOKEN,
                         [a.model for a in ctx.exception.attempts])
        self.assertIn("switch cap", str(ctx.exception))

    def test_backoff_without_retry_after(self):
        waits = []
        responses = [{"status": 503}, {"status": 429}, ok_resp("ok")]
        result = route_call("long_form",
                            lambda m: responses.pop(0),
                            sleep=waits.append)
        self.assertEqual(result.switches, 2)
        self.assertEqual(waits, [1.0, 2.0])  # exponential, base 1s

    def test_pinned_model_never_switched(self):
        calls = []

        def caller(model):
            calls.append(model)
            return {"status": 429}

        with self.assertRaises(RoutingError):
            route_call("code", caller, pinned_model="SomePinnedModel")
        self.assertEqual(calls, ["SomePinnedModel"])

        result = route_call("code", lambda m: ok_resp("ok"),
                            pinned_model="SomePinnedModel")
        self.assertTrue(result.pinned)
        self.assertIn("单任务模型限定", result.delivery_note())


class QualitySamplingTest(unittest.TestCase):
    def test_thresholds_pinned(self):
        self.assertEqual(sample_size_for_week(50), 20)
        self.assertEqual(sample_size_for_week(500), 50)
        self.assertEqual(sampling_decision(19, 0, 19, 5),
                         "insufficient_sample")
        self.assertEqual(sampling_decision(20, 15, 20, 0),
                         "demote_one_position")   # 75% < 80%
        self.assertEqual(sampling_decision(20, 17, 20, 0),
                         "demote_one_position")   # >10pp below preferred
        self.assertEqual(sampling_decision(20, 19, 20, 2),
                         "demote_one_position")   # critical errors
        self.assertEqual(sampling_decision(20, 19, 20, 0), "keep")


if __name__ == "__main__":
    unittest.main()


class SecondReadFixesTest(unittest.TestCase):
    def test_hub_upgrade_keeps_self_only_gpu_fields(self):
        from app.cost_calls import validate_gpu_allocations
        led = CostCallLedger()
        led.record(row(source="self_reported", gpu_hours=1.0,
                       gpu_source="provider_reported",
                       gpu_association="job_id", gpu_job_id="j1"))
        led.record(row(source="hub_metered", tokens_in=10))
        merged = led.rows()[0]
        self.assertEqual(merged.source, "hub_metered")
        self.assertEqual(merged.gpu_hours, 1.0)
        self.assertEqual(merged.gpu_job_id, "j1")
        # allocation shares over 1 for one job are flagged
        rows = [row(f"g{i}", gpu_hours=1.0, gpu_source="s",
                    gpu_association="allocated_by_time", gpu_job_id="j9",
                    gpu_allocation_share=0.6) for i in range(2)]
        self.assertEqual(list(validate_gpu_allocations(rows)), ["j9"])
        with self.assertRaises(CostCallError):
            row(gpu_hours=1.0, gpu_source="s",
                gpu_association="allocated_by_time", gpu_job_id="j9")

    def test_coverage_reports_ledger_only_and_unknown_counts(self):
        log = [row("c1", tokens_in=1), row("c2")]
        led_rows = [row("c1", tokens_in=1), row("extra", tokens_in=2)]
        cov = coverage(led_rows, log)
        self.assertEqual(cov.ledger_only_attempts, 1)
        self.assertEqual(cov.log_only_attempts, 1)
        rec = reconcile(led_rows, log, day_window(date(2026, 12, 21)))
        self.assertFalse(rec.reconciled)
        self.assertEqual(rec.per_unit["usd"]["ledger_unknown"], 2)
        self.assertEqual(rec.per_unit["usd"]["log_unknown"], 2)

    def test_legacy_superseded_without_usd_warns(self):
        out = present_legacy(
            [LegacyRow("e1", "xuse", None, "hub_measured", 500,
                       call_id="c1")],
            [row("c1", usd=None)])
        self.assertEqual(len(out["superseded_without_usd"]), 1)


class FailOpenB3B5B6Test(unittest.TestCase):
    """wuse PR #438 FAIL B3/B5/B6 sibling variants, pinned."""

    def test_b3_unknown_never_reconciled(self):
        win = day_window(date(2026, 12, 21))
        rec = reconcile([row("c1")], [row("c1")], win)  # all units NULL
        self.assertFalse(rec.reconciled)
        self.assertEqual(set(rec.unknown_units),
                         {"tokens_in", "tokens_out", "points", "usd",
                          "gpu_hours"})
        # Equal measured subset + equal unknowns still not reconciled.
        rows = [row("c1", tokens_in=10), row("c2")]
        rec = reconcile(rows, list(rows), win)
        self.assertFalse(rec.reconciled)
        # Declaring every NULL unit NA is the only escape, and is recorded.
        rec = reconcile([row("c1", tokens_in=10, tokens_out=1, points=1.0)],
                        [row("c1", tokens_in=10, tokens_out=1, points=1.0)],
                        win, not_applicable_units=("usd", "gpu_hours"))
        self.assertTrue(rec.reconciled, rec.per_unit)
        self.assertTrue(rec.per_unit["usd"]["not_applicable"])
        # Measured value inside a declared-NA unit contradicts.
        rec = reconcile([row("c1", tokens_in=10, tokens_out=1, points=1.0,
                             usd=1.0, usd_source="provider_reported")],
                        [row("c1", tokens_in=10, tokens_out=1, points=1.0,
                             usd=1.0, usd_source="provider_reported")],
                        win, not_applicable_units=("usd", "gpu_hours"))
        self.assertFalse(rec.reconciled)
        # Identity: equal totals from different rows / empty / dup ids.
        full = dict(tokens_in=10, tokens_out=1, points=1.0)
        na = ("usd", "gpu_hours")
        self.assertFalse(reconcile([row("c1", **full)], [row("c2", **full)],
                                   win, not_applicable_units=na).reconciled)
        self.assertFalse(reconcile([], [], win,
                                   not_applicable_units=na).reconciled)
        self.assertFalse(reconcile([row("c1", **full), row("c1", **full)],
                                   [row("c1", **full), row("c1", **full)],
                                   win, not_applicable_units=na).reconciled)
        # B6: bogus NA units are a fail-closed verdict, not a crash.
        rec = reconcile([], [], win, not_applicable_units=("bogus",))
        self.assertFalse(rec.reconciled)
        self.assertIn("not_applicable_units", rec.invalid_reason)

    def test_b5_price_gpu_attempt_validity(self):
        other = PriceEntry("OTHER", 1.0, 2.0, "v1", "src")
        r = priced_row(row(model="m", tokens_in=1_000_000,
                           tokens_out=1_000_000), other)
        self.assertIsNone(r.usd)  # another model's price never applies
        from app.cost_calls import validate_gpu_allocations
        # allocated without job id: refused at row construction...
        with self.assertRaises(CostCallError):
            row(gpu_hours=1.0, gpu_source="s",
                gpu_association="allocated_by_time",
                gpu_allocation_share=1.0)
        # ...and flagged by the validator for duck-typed rows.
        class Duck:
            gpu_association = "allocated_by_time"
            gpu_job_id = None
            gpu_allocation_share = 1.0
        self.assertIn("<missing gpu_job_id>",
                      validate_gpu_allocations([Duck(), Duck()]))
        # share range/type checked under every association.
        for assoc, kw in (("job_id", dict(gpu_job_id="j")),
                          ("direct_call", {}),
                          ("allocated_by_time", dict(gpu_job_id="j"))):
            for share in (5, 0, -0.5, True, "0.5", float("nan")):
                with self.assertRaises(CostCallError, msg=(assoc, share)):
                    row(gpu_hours=1.0, gpu_source="s", gpu_association=assoc,
                        gpu_allocation_share=share, **kw)
        with self.assertRaises(CostCallError):  # share only when allocated
            row(gpu_hours=1.0, gpu_source="s", gpu_association="job_id",
                gpu_job_id="j", gpu_allocation_share=0.5)
        for bad in (1.5, 2.0, True, "2", 0, -1):
            with self.assertRaises(CostCallError, msg=bad):
                row("x", parent_call_id="root", attempt_index=bad)
        with self.assertRaises(CostCallError):
            row(status="unknown")
        with self.assertRaises(CostCallError):
            PriceEntry("", 1.0, 2.0, "v1", "src")

    def test_b6_malformed_classify_never_crashes(self):
        from app.model_routing import classify_response
        malformed = [
            {"status": 200, "choices": [{"message": {"content": {"a": 1}}}]},
            {"status": 200, "choices": [{"message": {"content": ["x"]}}]},
            {"status": 200, "choices": [{"message": {"content": 42}}]},
            {"status": 200, "choices": [{"message": "hello"}]},
            {"status": 200, "choices": [{"message": None}]},
            {"status": 200, "choices": [{"message": {}}]},
            {"status": 200, "choices": ["hello"]},
            {"status": 200, "choices": [None]},
            {"status": "200", "choices": [{"message": {"content": "x"}}]},
            {"status": 200.0, "choices": [{"message": {"content": "x"}}]},
            {"status": True, "choices": [{"message": {"content": "x"}}]},
            None, "nope", 42, [],
            {"status": 200, "data": {"data": {"data": {"data": {}}}}},
        ]
        for resp in malformed:
            self.assertEqual(classify_response(resp),
                             (False, "malformed_reply"), resp)
        self.assertEqual(classify_response(ok_resp("hi")), (True, None))
        self.assertEqual(classify_response(ok_resp("  ")),
                         (False, "empty_reply"))
        # route_call falls back on malformed instead of crashing.
        seen = []
        def caller(model):
            seen.append(model)
            return ({"status": 200, "choices": [{"message": "hi"}]}
                    if len(seen) == 1 else ok_resp("ok"))
        result = route_call("summary", caller)
        self.assertEqual(result.switches, 1)
        self.assertIn("malformed_reply", result.fallback_reason)


class FailOpenB3ClassifyTest(unittest.TestCase):
    """wuse PR #438 FAIL d8768e94 B3: inner status honoured on unwrap."""

    def test_b3_inner_status_not_masked_by_unwrap(self):
        from app.model_routing import classify_response
        ok = {"choices": [{"message": {"content": "hi"}}]}
        self.assertEqual(classify_response(
            {"status": 200, "data": {"status": 503, **ok}}),
            (False, "http_503"))
        self.assertEqual(classify_response(
            {"data": {"status": 429, **ok}}), (False, "http_429"))
        self.assertEqual(classify_response(
            {"data": {"status": "503", **ok}})[0], False)
        self.assertEqual(classify_response({"status": 200, "data": ok}),
                         (True, None))
        self.assertEqual(classify_response(
            {"data": {"status": 200, **ok}}), (True, None))


class AmdSecondRead1225CostTest(unittest.TestCase):
    def test_nan_and_coercion_probes_rejected(self):
        for kw in (dict(points=float("nan")), dict(points=float("inf")),
                   dict(points="1.0"), dict(tokens_in=True),
                   dict(gpu_hours=1.0, gpu_source="s",
                        gpu_association="allocated_by_time",
                        gpu_job_id="  ", gpu_allocation_share=0.5),
                   dict(gpu_hours=1.0, gpu_source="s",
                        gpu_association="allocated_by_time",
                        gpu_job_id="j", gpu_allocation_share=float("nan"))):
            with self.assertRaises(CostCallError, msg=kw):
                row(**kw)
        with self.assertRaises(CostCallError):
            row(model=None)
        with self.assertRaises(CostCallError):
            PriceEntry(None, 1.0, 2.0, "v", "s")


class FailOpenB5B6CostTest(unittest.TestCase):
    """wuse PR #438 re-review FAIL B5/B6 sibling probes, pinned."""

    def test_b5_coverage_and_legacy_duplicates_never_silent(self):
        # Duplicate log ids: invalid, no percentage, duplicates named.
        log = [row("a"), row("a"), row("b")]
        cov = coverage([row("a")], log)
        self.assertEqual(cov.status, "invalid")
        self.assertIsNone(cov.attempt_coverage)
        self.assertEqual(cov.duplicate_log_ids, ("a",))
        cov = coverage([row("a"), row("a")], [row("a"), row("b")])
        self.assertEqual(cov.status, "invalid")
        self.assertEqual(cov.duplicate_ledger_ids, ("a",))
        # Totals/views refuse duplicate call_ids outright.
        with self.assertRaises(CostCallError):
            unit_totals([row("a", tokens_in=1), row("a", tokens_in=1)])
        with self.assertRaises(CostCallError):
            three_views([row("a"), row("a")])
        # Legacy duplicate entry_id: flagged, counted once.
        legacy = [LegacyRow("e1", "xuse", None, "hub_measured", 100),
                  LegacyRow("e1", "xuse", None, "hub_measured", 100)]
        out = present_legacy(legacy, [])
        self.assertEqual(out["duplicate_entry_ids"], ["e1"])
        self.assertEqual(len(out["duplicates"]), 1)
        self.assertEqual(out["presented_count"], 1)
        self.assertEqual(
            out["legacy_by_tier"]["hub_measured"]["amount_cents"], 100)
        # Duplicate new call_ids flagged, first stands.
        out = present_legacy(
            [LegacyRow("e2", "xuse", None, "hub_measured", 50,
                       call_id="c1")],
            [row("c1", usd=1.0, usd_source="provider_reported"),
             row("c1")])
        self.assertEqual(out["duplicate_new_call_ids"], ["c1"])
        self.assertEqual(out["superseded_without_usd"], [])

    def test_b5_strict_construction_and_price_tokens(self):
        # gpu_association without job/hours must not construct.
        for kw in (dict(gpu_association="job_id"),
                   dict(gpu_association="allocated_by_time",
                        gpu_allocation_share=0.5),
                   dict(gpu_association="bogus"),
                   dict(gpu_job_id="j1"),
                   dict(gpu_source="provider_reported"),
                   dict(usd_source="bogus"),
                   dict(usd_source="provider_reported"),  # usd is None
                   dict(usd=1.0, usd_source="bogus"),
                   dict(price_table_version="v1"),
                   dict(usd=1.0, usd_source="provider_reported",
                        price_source="src"),
                   dict(tokens_in=100.0),
                   dict(tokens_out=True)):
            with self.assertRaises(CostCallError, msg=kw):
                row(**kw)
        # Coherent metadata without hours still constructs.
        ok = row(gpu_association="job_id", gpu_job_id="j1",
                 gpu_source="provider_reported")
        self.assertEqual(ok.gpu_job_id, "j1")
        # price_usd: bool/negative/float tokens and bogus entry rejected.
        from app.cost_calls import price_usd
        entry = PriceEntry("m", 1.0, 2.0, "v1", "src")
        for tokens in ((True, 1), (-1, 1), (1.5, 1), (100.0, 1),
                       ("100", 1), (1, float("nan"))):
            with self.assertRaises(CostCallError, msg=tokens):
                price_usd(entry, *tokens)
        with self.assertRaises(CostCallError):
            price_usd("bogus", 100, 100)
        self.assertEqual(price_usd(entry, 1_000_000, 500_000), 2.0)
        self.assertIsNone(price_usd(None, 100, 100))
        # Legacy strict fields.
        for args in (("e", 7, None, "hub_measured", 100),
                     ("e", "xuse", None, "hub_measured", 100, 1.0, "bogus"),
                     ("e", "xuse", None, "hub_measured", 100, None, "token"),
                     ("e", "xuse", None, "hub_measured", 100, 1.0, "")):
            with self.assertRaises(CostCallError, msg=args):
                LegacyRow(*args)

    def test_b6_malformed_cost_routing_fail_closed(self):
        win = day_window(date(2026, 12, 21))
        for rec in (reconcile([row("c1")], [row("c1")], win,
                              not_applicable_units=5),
                    reconcile(None, [], win),
                    reconcile([], None, win),
                    reconcile("x", [], win),
                    reconcile([], [], "x"),
                    reconcile([], [], win, denominator_complete="yes"),
                    reconcile([row("c1")], [row("c1"), row("c1")], win)):
            self.assertFalse(rec.reconciled)
        self.assertIn("not_applicable_units",
                      reconcile([], [], win,
                                not_applicable_units=5).invalid_reason)
        self.assertIn("ledger_rows",
                      reconcile(None, [], win).invalid_reason)
        dup = reconcile([row("c1")], [row("c1"), row("c1")], win)
        self.assertEqual(dup.duplicate_log_ids, ("c1",))
        self.assertEqual(coverage(None, []).status, "invalid")
        self.assertEqual(coverage([], "x").status, "invalid")
        self.assertEqual(coverage([], [], denominator_complete=1).status,
                         "invalid")
        for bad in (-5, "x", 1.5, True, None):
            with self.assertRaises(ValueError, msg=bad):
                sample_size_for_week(bad)
        self.assertEqual(sample_size_for_week(0), 20)
        # ConnectionError: failed attempt recorded, substitute serves.
        seen = []
        def flaky(model):
            seen.append(model)
            if len(seen) == 1:
                raise ConnectionError("reset by peer")
            return ok_resp("ok")
        result = route_call("code", flaky)
        self.assertEqual(result.switches, 1)
        self.assertIn("connection_error", result.fallback_reason)
        self.assertEqual(result.attempts[0].status, "failed")
        self.assertEqual(result.attempts[0].reason, "connection_error")
        self.assertEqual(len(result.attempts), 2)
        # Pinned model connection error stops, attempt still recorded.
        def pinned_caller(model):
            raise ConnectionResetError("down")
        with self.assertRaises(RoutingError) as ctx:
            route_call("code", pinned_caller, pinned_model="Pinned")
        self.assertEqual(len(ctx.exception.attempts), 1)
        self.assertEqual(ctx.exception.attempts[0].reason,
                         "connection_error")
        # Malformed routing parameters are RoutingError, not crashes.
        for kw in (dict(task_type=["code"]),
                   dict(task_type="code", pinned_model=7),
                   dict(task_type="code", root_call_id=7)):
            task_type = kw.pop("task_type")
            with self.assertRaises(RoutingError, msg=kw):
                route_call(task_type, lambda m: ok_resp("ok"), **kw)
