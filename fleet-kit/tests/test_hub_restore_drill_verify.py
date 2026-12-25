#!/usr/bin/env python3
"""Synthetic tests for hub_restore_drill_verify. Run: python3 -m unittest -v
All data fabricated; no production, no real secrets, no drill performed.
"""
import copy
import unittest

from app.hub_restore_drill_verify import (
    aggregate, find_forbidden_keys, sample_tasks, verify_cleanup,
    verify_manifest, verify_manifest_trust, verify_production_zero,
    verify_secrets_metadata, verify_smoke, verify_timing,
    verify_version_alignment,
)

H = lambda c: c * 64  # fake sha256 hex


def manifest():
    return {
        "backup_object": "encrypted/backup-20261225.enc",
        "backup_created_at": "2026-12-25T03:40:00-05:00",
        "object_sha256": H("a"),
        "files": {"fleet.db": H("b"), "secret-master.key.enc": H("c")},
        "core_table_counts": {"tasks": 25, "agents": 6, "secrets": 4},
        "shared_files": [{"path": "shared/a.txt", "sha256": H("d")}],
        "hub_image": "fleet-kit-api:sha-abc123",
        "schema_version": 42,
    }


def tasks(n=25):
    return [{"id": i, "title": f"t{i}", "status": "open", "assignee": "xuse",
             "created_by": "muse", "created_at": "2026-12-24T00:00:00Z",
             "updated_at": "2026-12-24T01:00:00Z", "details": f"body{i}"}
            for i in range(1, n + 1)]


class ManifestTest(unittest.TestCase):
    def ok_args(self):
        m = manifest()
        return m, H("a"), dict(m["files"]), dict(m["core_table_counts"]), copy.deepcopy(m["shared_files"])

    def test_pass(self):
        self.assertEqual(verify_manifest(*self.ok_args())["status"], "PASS")

    def test_missing_field_fails(self):
        m, *rest = self.ok_args(); del m["core_table_counts"]
        v = verify_manifest(m, *rest)
        self.assertEqual(v["status"], "FAIL")
        self.assertIn("core_table_counts", v["checks"][0]["detail"])

    def test_missing_shared_files_field_fails(self):
        m, *rest = self.ok_args(); del m["shared_files"]
        self.assertEqual(verify_manifest(m, *rest)["status"], "FAIL")

    def test_empty_shared_files_ok_when_explicit(self):
        m, o, f, c, _ = self.ok_args(); m["shared_files"] = []
        self.assertEqual(verify_manifest(m, o, f, c, [])["status"], "PASS")

    def test_object_sha_mismatch_fails(self):
        m, _, f, c, s = self.ok_args()
        self.assertEqual(verify_manifest(m, H("e"), f, c, s)["status"], "FAIL")

    def test_file_sha_mismatch_and_extra_and_missing_fail(self):
        m, o, f, c, s = self.ok_args()
        self.assertEqual(verify_manifest(m, o, {**f, "fleet.db": H("e")}, c, s)["status"], "FAIL")
        self.assertEqual(verify_manifest(m, o, {**f, "extra": H("e")}, c, s)["status"], "FAIL")
        self.assertEqual(verify_manifest(m, o, {"fleet.db": H("b")}, c, s)["status"], "FAIL")

    def test_core_count_off_by_one_fails(self):
        m, o, f, c, s = self.ok_args()
        for t in ("tasks", "agents", "secrets"):
            self.assertEqual(verify_manifest(m, o, f, {**c, t: c[t] + 1}, s)["status"], "FAIL", t)

    def test_shared_files_mismatch_or_hashless_fails(self):
        m, o, f, c, s = self.ok_args()
        self.assertEqual(verify_manifest(m, o, f, c, [{"path": "shared/a.txt", "sha256": H("e")}])["status"], "FAIL")
        self.assertEqual(verify_manifest(m, o, f, c, ["shared/a.txt"])["status"], "FAIL")
        self.assertEqual(verify_manifest(m, o, f, c, [])["status"], "FAIL")


class SampleTest(unittest.TestCase):
    def test_pass_and_deterministic(self):
        a = sample_tasks(tasks(), tasks(), seed=20261225)
        b = sample_tasks(tasks(), tasks(), seed=20261225)
        self.assertEqual(a["status"], "PASS")
        self.assertEqual(a["evidence"]["sampled_ids"], b["evidence"]["sampled_ids"])
        self.assertEqual(len(a["evidence"]["sampled_ids"]), 20)

    def test_population_under_20_takes_all_annotated(self):
        v = sample_tasks(tasks(7), tasks(7), seed=1)
        self.assertEqual(v["status"], "PASS")
        self.assertEqual(len(v["evidence"]["sampled_ids"]), 7)
        self.assertIn("< 20", v["evidence"]["population_note"])

    def test_any_diff_fails_whole_no_resample_no_values_in_evidence(self):
        restored = tasks()
        # corrupt every task so the sampled subset certainly contains diffs
        for t in restored:
            t["status"] = "done"
        v = sample_tasks(tasks(), restored, seed=20261225)
        self.assertEqual(v["status"], "FAIL")
        self.assertIn("no resample", v["checks"][-1]["detail"])
        self.assertNotIn("body", str(v["evidence"]))  # field names only

    def test_missing_restored_task_fails(self):
        v = sample_tasks(tasks(5), tasks(4), seed=1)
        self.assertEqual(v["status"], "FAIL")

    def test_seed_required_and_dup_ids_fail(self):
        self.assertEqual(sample_tasks(tasks(), tasks(), seed=None)["status"], "FAIL")
        dup = tasks(3); dup[1]["id"] = dup[0]["id"]
        self.assertEqual(sample_tasks(dup, dup, seed=1)["status"], "FAIL")


class SecretsTest(unittest.TestCase):
    def test_pass_n_of_n(self):
        v = verify_secrets_metadata(4, 4, 4, 4)
        self.assertEqual(v["status"], "PASS")
        self.assertEqual(v["evidence"]["vault_decrypt"], "4/4")

    def test_count_or_decrypt_shortfall_fails(self):
        self.assertEqual(verify_secrets_metadata(4, 3, 3, 3)["status"], "FAIL")
        self.assertEqual(verify_secrets_metadata(4, 4, 3, 4)["status"], "FAIL")
        self.assertEqual(verify_secrets_metadata(4, 4, 4, 5)["status"], "FAIL")


class ProductionZeroTest(unittest.TestCase):
    base = {"max_id": 100, "captured_at": "2026-12-25T10:00:00-05:00"}

    def test_non_drill_new_listed_pass(self):
        ev = [{"id": 101, "source": "fleet", "kind": "insert"},
              {"id": 102, "source": "fleet", "kind": "update"},
              {"id": 50, "source": "fleet", "kind": "delete"}]
        v = verify_production_zero(self.base, ev)
        self.assertEqual(v["status"], "PASS")
        self.assertEqual(v["evidence"]["non_drill_new_count"], 3)
        self.assertEqual(v["evidence"]["drill_new_count"], 0)

    def test_drill_new_fails(self):
        v = verify_production_zero(self.base, [{"id": 101, "source": "restore-drill", "kind": "insert"}])
        self.assertEqual(v["status"], "FAIL")

    def test_unattributed_fails(self):
        self.assertEqual(verify_production_zero(self.base, [{"id": 101, "kind": "insert"}])["status"], "FAIL")

    def test_missing_baseline_fails(self):
        self.assertEqual(verify_production_zero({"max_id": 1}, [])["status"], "FAIL")
        self.assertEqual(verify_production_zero(None, [])["status"], "FAIL")


class TimingTest(unittest.TestCase):
    def ts(self, **kw):
        d = {"backup_created_at": "2026-12-25T03:40:00-05:00",
             "prev_backup_created_at": "2026-12-24T03:40:00-05:00",
             "drill_start": "2026-12-25T10:00:00-05:00",
             "download_start": "2026-12-25T10:05:00-05:00",
             "smoke_complete": "2026-12-25T10:35:00-05:00",
             "key_wait_seconds": 600,
             "object_created_at": "2026-12-25T03:41:00-05:00"}
        d.update(kw); return d

    def test_pass_segmented_recomputable(self):
        v = verify_timing(self.ts())
        self.assertEqual(v["status"], "PASS")
        e = v["evidence"]
        self.assertEqual(e["rto_download_to_smoke_seconds"], 1800)
        self.assertEqual(e["rto_incl_key_wait_seconds"], 2400)
        self.assertEqual(e["adjacent_backup_interval_seconds"], 86400)
        self.assertEqual(e["raw_timestamps"]["download_start"], "2026-12-25T10:05:00-05:00")

    def test_key_wait_interval_form(self):
        d = self.ts(key_wait_start="2026-12-25T09:50:00-05:00",
                    key_wait_end="2026-12-25T10:00:00-05:00")
        del d["key_wait_seconds"]
        v = verify_timing(d)
        self.assertEqual(v["evidence"]["key_wait_seconds"], 600)
        self.assertEqual(v["status"], "PASS")

    def test_key_wait_unreported_fails(self):
        d = self.ts(); del d["key_wait_seconds"]
        self.assertEqual(verify_timing(d)["status"], "FAIL")

    def test_rto_over_threshold_fails(self):
        self.assertEqual(verify_timing(self.ts(smoke_complete="2026-12-25T15:00:00-05:00"))["status"], "FAIL")

    def test_key_wait_pushes_inclusive_rto_over_fails(self):
        # download->smoke 3.9h passes alone; +30m key wait exceeds 4h
        v = verify_timing(self.ts(smoke_complete="2026-12-25T13:59:00-05:00",
                                  key_wait_seconds=1800))
        self.assertEqual(v["status"], "FAIL")

    def test_rpo_and_gap_over_threshold_fail(self):
        self.assertEqual(verify_timing(self.ts(drill_start="2026-12-26T04:00:00-05:00"))["status"], "FAIL")
        self.assertEqual(verify_timing(self.ts(prev_backup_created_at="2026-12-23T03:40:00-05:00"))["status"], "FAIL")

    def test_missing_or_negative_fails(self):
        d = self.ts(); del d["prev_backup_created_at"]
        self.assertEqual(verify_timing(d)["status"], "FAIL")
        self.assertEqual(verify_timing(self.ts(smoke_complete="2026-12-25T10:00:00-05:00"))["status"], "FAIL")


class VersionCleanupTrustSmokeTest(unittest.TestCase):
    def test_version_pass_and_migration_variants(self):
        m = manifest()
        rt = {"hub_image": m["hub_image"], "schema_version_before": 42,
              "schema_version_after": 42, "migration_executed": False}
        self.assertEqual(verify_version_alignment(m, rt)["status"], "PASS")
        self.assertEqual(verify_version_alignment(m, {**rt, "hub_image": "other"})["status"], "FAIL")
        self.assertEqual(verify_version_alignment(m, {**rt, "schema_version_after": 41})["status"], "FAIL")
        mig = {**rt, "schema_version_before": 41, "migration_executed": True}
        self.assertEqual(verify_version_alignment(m, mig)["status"], "PASS")
        self.assertEqual(verify_version_alignment(m, {**mig, "migration_executed": False})["status"], "FAIL")
        no_decl = dict(rt); del no_decl["migration_executed"]
        self.assertEqual(verify_version_alignment(m, no_decl)["status"], "FAIL")

    def test_cleanup_pass_residue_and_unscanned_fail(self):
        ok = {"containers": [], "volumes": [], "temp_dirs": [], "networks": [],
              "scanned_at": "2026-12-25T11:00:00-05:00"}
        self.assertEqual(verify_cleanup(ok)["status"], "PASS")
        self.assertEqual(verify_cleanup({**ok, "containers": ["restore-drill-1"]})["status"], "FAIL")
        self.assertEqual(verify_cleanup({**ok, "volumes": ["drill-data"]})["status"], "FAIL")
        self.assertEqual(verify_cleanup({**ok, "temp_dirs": ["/tmp/drill-x"]})["status"], "FAIL")
        unscanned = dict(ok); del unscanned["volumes"]
        self.assertEqual(verify_cleanup(unscanned)["status"], "FAIL")

    def test_manifest_trust(self):
        v = verify_manifest_trust(H("f"), H("f"), same_source=True)
        self.assertEqual(v["status"], "PASS")
        self.assertIn("only, not tampering", v["evidence"]["trust_annotation"])
        self.assertEqual(verify_manifest_trust(H("f"), H("e"), True)["status"], "FAIL")
        self.assertEqual(verify_manifest_trust(H("f"), None, True)["status"], "FAIL")
        self.assertEqual(verify_manifest_trust(H("f"), H("f"), None)["status"], "FAIL")

    def smoke(self):
        steps = {"login": True, "create_task": True, "dispatch": True, "ack": True}
        decl = {"account_type": "isolated_test", "agent_type": "isolated_test",
                "real_password_used": False, "external_dependencies": []}
        return steps, decl

    def test_smoke_pass_and_failures(self):
        s, d = self.smoke()
        self.assertEqual(verify_smoke(s, d)["status"], "PASS")
        for step in s:
            self.assertEqual(verify_smoke({**s, step: False}, d)["status"], "FAIL", step)
        self.assertEqual(verify_smoke(s, {**d, "real_password_used": True})["status"], "FAIL")
        self.assertEqual(verify_smoke(s, {**d, "account_type": "production"})["status"], "FAIL")
        self.assertEqual(verify_smoke(s, {**d, "agent_type": "xuse"})["status"], "FAIL")
        mocked = {**d, "external_dependencies": [{"name": "oauth", "mode": "mocked"}]}
        self.assertEqual(verify_smoke(s, mocked)["status"], "PASS")
        live = {**d, "external_dependencies": [{"name": "oauth", "mode": "live"}]}
        self.assertEqual(verify_smoke(s, live)["status"], "FAIL")


def full_verdicts():
    m = manifest()
    steps = {"login": True, "create_task": True, "dispatch": True, "ack": True}
    decl = {"account_type": "isolated_test", "agent_type": "isolated_test",
            "real_password_used": False, "external_dependencies": []}
    return {
        "manifest": verify_manifest(m, H("a"), dict(m["files"]),
                                    dict(m["core_table_counts"]),
                                    copy.deepcopy(m["shared_files"])),
        "sample": sample_tasks(tasks(), tasks(), seed=20261225),
        "secrets": verify_secrets_metadata(4, 4, 4, 4),
        "production_zero": verify_production_zero(
            {"max_id": 100, "captured_at": "2026-12-25T10:00:00-05:00"}, []),
        "timing": verify_timing(TimingTest().ts()),
        "version": verify_version_alignment(
            m, {"hub_image": m["hub_image"], "schema_version_before": 42,
                "schema_version_after": 42, "migration_executed": False}),
        "cleanup": verify_cleanup(
            {"containers": [], "volumes": [], "temp_dirs": [], "networks": [],
             "scanned_at": "2026-12-25T11:00:00-05:00"}),
        "manifest_trust": verify_manifest_trust(H("f"), H("f"), same_source=True),
        "smoke": verify_smoke(steps, decl),
    }


class AggregateTest(unittest.TestCase):
    def test_all_pass_and_one_fail_and_secret_guard(self):
        self.assertEqual(aggregate(full_verdicts())["status"], "PASS")
        bad = full_verdicts()
        bad["cleanup"] = verify_cleanup(
            {"containers": ["x"], "volumes": [], "temp_dirs": [],
             "networks": [], "scanned_at": "t"})
        self.assertEqual(aggregate(bad)["status"], "FAIL")
        poisoned = full_verdicts()
        poisoned["cleanup"] = {**poisoned["cleanup"],
                               "evidence": {"nested": {"password": "x"}}}
        self.assertEqual(aggregate(poisoned)["status"], "FAIL")
        self.assertTrue(find_forbidden_keys({"a": [{"secret_value": 1}]}))




class AmdFoldInTest(unittest.TestCase):
    def test_backup_time_mismatch_or_missing_fails(self):
        base = TimingTest().ts()
        self.assertEqual(verify_timing({**base, "object_created_at": "2026-12-25T05:40:00-05:00"})["status"], "FAIL")
        d = dict(base); del d["object_created_at"]
        self.assertEqual(verify_timing(d)["status"], "FAIL")

    def test_cleanup_network_residue_fails(self):
        ok = {"containers": [], "volumes": [], "temp_dirs": [], "networks": ["drill-net"],
              "scanned_at": "t"}
        self.assertEqual(verify_cleanup(ok)["status"], "FAIL")

    def test_forbidden_credential_key(self):
        self.assertTrue(find_forbidden_keys({"credentials": {}}))

if __name__ == "__main__":
    unittest.main()


class FailOpenB1B2B4Test(unittest.TestCase):
    """wuse PR #438 FAIL B1/B2/B4 sibling variants, pinned."""

    def test_b1_vacuous_aggregate_never_passes(self):
        self.assertEqual(aggregate({})["status"], "FAIL")
        self.assertEqual(aggregate(None)["status"], "FAIL")
        arbitrary = {"status": "PASS", "checks": [], "evidence": {}}
        self.assertEqual(aggregate({"whatever": arbitrary})["status"], "FAIL")
        one = full_verdicts()
        self.assertEqual(aggregate({"cleanup": one["cleanup"]})["status"], "FAIL")
        for name in list(full_verdicts()):
            missing = full_verdicts(); del missing[name]
            self.assertEqual(aggregate(missing)["status"], "FAIL", name)
        extra = full_verdicts(); extra["extra"] = extra["cleanup"]
        self.assertEqual(aggregate(extra)["status"], "FAIL")
        zero = full_verdicts()
        zero["cleanup"] = {"status": "PASS", "checks": [], "evidence": {}}
        self.assertEqual(aggregate(zero)["status"], "FAIL")
        thin = full_verdicts()
        thin["cleanup"] = {"status": "PASS", "evidence": {}, "checks": [
            {"name": "only", "status": "PASS", "detail": ""}]}
        self.assertEqual(aggregate(thin)["status"], "FAIL")  # below minimum
        contra = full_verdicts()
        contra["cleanup"] = {**contra["cleanup"], "status": "PASS",
                             "checks": [{"name": f"c{i}", "status": "FAIL",
                                         "detail": ""} for i in range(5)]}
        self.assertEqual(aggregate(contra)["status"], "FAIL")
        malformed = full_verdicts(); malformed["smoke"] = {"status": "PASS"}
        self.assertEqual(aggregate(malformed)["status"], "FAIL")

    def test_b2_old_row_update_delete_and_source_variants(self):
        base = ProductionZeroTest.base
        for kind in ("update", "delete"):
            for src in ("drill", "restore drill", "Restore_Drill",
                        "RESTORE DRILL", "drill-1", "isolated drill"):
                v = verify_production_zero(
                    base, [{"id": 50, "kind": kind, "source": src}])
                self.assertEqual(v["status"], "FAIL", (kind, src))
        both = [{"id": 50, "kind": "delete", "source": "drill"},
                {"id": 60, "kind": "update", "source": "restore drill"}]
        self.assertEqual(verify_production_zero(base, both)["status"], "FAIL")
        # Non-drill old-row mutation is attributed and listed, not skipped.
        v = verify_production_zero(
            base, [{"id": 50, "kind": "update", "source": "fleet"}])
        self.assertEqual(v["status"], "PASS")
        self.assertEqual(v["evidence"]["non_drill_new_count"], 1)
        # Insert contradicting baseline, bad kind/id/source, unscanned.
        for ev in ([{"id": 50, "kind": "insert", "source": "fleet"}],
                   [{"id": 101, "kind": "notification", "source": "fleet"}],
                   [{"id": True, "kind": "insert", "source": "fleet"}],
                   [{"id": 101.0, "kind": "insert", "source": "fleet"}],
                   [{"id": 101, "kind": "insert", "source": 7}],
                   [{"id": 101, "source": "fleet"}],
                   ["nope"]):
            self.assertEqual(verify_production_zero(base, ev)["status"],
                             "FAIL", ev)
        self.assertEqual(verify_production_zero(base, None)["status"], "FAIL")
        self.assertEqual(verify_production_zero(
            {"max_id": True, "captured_at": base["captured_at"]},
            [])["status"], "FAIL")
        self.assertEqual(verify_production_zero(
            {"max_id": -1, "captured_at": base["captured_at"]},
            [])["status"], "FAIL")

    def test_b4_manifest_sample_secrets_forbidden_variants(self):
        mt = ManifestTest(); m, o, f, c, sf = mt.ok_args()
        for bad in (True, -1, 25.0, "25", None):
            mm = copy.deepcopy(m); mm["core_table_counts"]["tasks"] = bad
            self.assertEqual(verify_manifest(mm, o, f, c, sf)["status"],
                             "FAIL", ("manifest", bad))
            cc = dict(c); cc["tasks"] = bad
            self.assertEqual(verify_manifest(m, o, f, cc, sf)["status"],
                             "FAIL", ("restored", bad))
        mm = copy.deepcopy(m); mm["core_table_counts"]["extra"] = 1
        self.assertEqual(verify_manifest(mm, o, f, c, sf)["status"], "FAIL")
        dup_exp = copy.deepcopy(m)
        dup_exp["shared_files"] = [{"path": "shared/a.txt", "sha256": H("e")},
                                   {"path": "shared/a.txt", "sha256": H("d")}]
        self.assertEqual(verify_manifest(dup_exp, o, f, c, sf)["status"], "FAIL")
        dup_got = [{"path": "shared/a.txt", "sha256": H("e")},
                   {"path": "shared/a.txt", "sha256": H("d")}]
        self.assertEqual(verify_manifest(m, o, f, c, dup_got)["status"], "FAIL")
        for args in ((-1, -1, -1, -1), (True, True, True, True),
                     (4.0, 4.0, 4.0, 4.0), ("4", "4", "4", "4")):
            self.assertEqual(verify_secrets_metadata(*args)["status"],
                             "FAIL", args)
        self.assertEqual(verify_secrets_metadata(0, 0, 0, 0)["status"], "PASS")
        # Sample field list must be the exact pinned list.
        for fields in ((), [], ("id",), ("id", "title", "status")):
            self.assertEqual(sample_tasks(tasks(3), tasks(3), seed=1,
                                          fields=fields)["status"],
                             "FAIL", fields)
        from app.hub_restore_drill_verify import SAMPLE_FIELDS
        self.assertEqual(sample_tasks(
            tasks(3), tasks(3), seed=1,
            fields=SAMPLE_FIELDS + ("extra",))["status"], "FAIL")
        self.assertEqual(sample_tasks(tasks(3), tasks(3), seed=True)["status"],
                         "FAIL")
        self.assertEqual(sample_tasks(tasks(3), tasks(3), seed=1,
                                      sample_size=0)["status"], "FAIL")
        self.assertEqual(sample_tasks(tasks(3), tasks(3), seed=1,
                                      sample_size=True)["status"], "FAIL")
        # Restored duplicate id must not last-wins-hide a diff; extra too.
        restored = tasks(3)
        restored[0] = {**restored[0], "status": "done"}
        restored.append(tasks(3)[0])
        self.assertEqual(sample_tasks(tasks(3), restored, seed=1)["status"],
                         "FAIL")
        extra = tasks(3) + [{**tasks(1)[0], "id": 99}]
        self.assertEqual(sample_tasks(tasks(3), extra, seed=1)["status"], "FAIL")
        self.assertEqual(sample_tasks(tasks(3), ["nope"], seed=1)["status"],
                         "FAIL")
        for key in ("apiKey", "access_token", "secretValue", "private-key",
                    "apikey", "client_secret", "authToken", "refresh_token",
                    "myPassword", "bearer_token", "secret_key"):
            self.assertTrue(find_forbidden_keys({"x": {key: 1}}), key)
        # Metadata-count keys are not values.
        self.assertFalse(find_forbidden_keys(
            {"secrets_metadata_rows": 4, "core_table_counts": {"secrets": 4}}))


class AmdSecondRead1225Test(unittest.TestCase):
    """AMD Qwen/DeepSeek FAIL probes folded in; Gemma PASS."""

    def test_glued_drill_source_and_stale_event(self):
        base = ProductionZeroTest.base
        for src in ("admindrill", "notadrill", "DRiLL"):
            self.assertEqual(verify_production_zero(
                base, [{"id": 50, "kind": "update", "source": src}])["status"],
                "FAIL", src)
        stale = [{"id": 101, "kind": "insert", "source": "fleet",
                  "created_at": "2026-12-25T09:00:00-05:00"}]
        self.assertEqual(verify_production_zero(base, stale)["status"], "FAIL")
        fresh = [{"id": 101, "kind": "insert", "source": "fleet",
                  "created_at": "2026-12-25T10:01:00-05:00"}]
        self.assertEqual(verify_production_zero(base, fresh)["status"], "PASS")

    def test_shared_path_spelling_dup_and_identical_dup(self):
        mt = ManifestTest(); m, o, f, c, sf = mt.ok_args()
        for got in ([{"path": "./shared/a.txt", "sha256": H("e")},
                     {"path": "shared/a.txt", "sha256": H("d")}],
                    [{"path": "shared//a.txt", "sha256": H("d")},
                     {"path": "shared/a.txt", "sha256": H("d")}],
                    [{"path": "shared/a.txt", "sha256": H("d")},
                     {"path": "shared/a.txt", "sha256": H("d")}],
                    [{"path": "../etc/passwd", "sha256": H("d")}],
                    [{"path": "/abs/a.txt", "sha256": H("d")}]):
            self.assertEqual(verify_manifest(m, o, f, c, got)["status"],
                             "FAIL", got)
        # Normalized spelling of the same single entry still matches.
        self.assertEqual(verify_manifest(
            m, o, f, c, [{"path": "./shared/a.txt", "sha256": H("d")}])["status"],
            "PASS")

    def test_forbidden_key_spellings_and_bool_sample_id(self):
        for key in ("x-api-key", "api.key", "APIKEY", "api_key ",
                    "API_KEY", "apiKey_v2"):
            self.assertTrue(find_forbidden_keys({"meta": {key: 1}}), key)
        restored = tasks(3); restored[0] = {**restored[0], "id": True}
        self.assertEqual(sample_tasks(tasks(3), restored, seed=1)["status"],
                         "FAIL")
        self.assertEqual(aggregate([("cleanup", {})])["status"], "FAIL")
