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
        ev = [{"id": 99, "source": "drill"},  # <= baseline: pre-existing, ignored
              {"id": 101, "source": "fleet", "kind": "notification"},
              {"id": 102, "source": "fleet", "kind": "task_event"}]
        v = verify_production_zero(self.base, ev)
        self.assertEqual(v["status"], "PASS")
        self.assertEqual(v["evidence"]["non_drill_new_count"], 2)
        self.assertEqual(v["evidence"]["drill_new_count"], 0)

    def test_drill_new_fails(self):
        v = verify_production_zero(self.base, [{"id": 101, "source": "restore-drill"}])
        self.assertEqual(v["status"], "FAIL")

    def test_unattributed_fails(self):
        self.assertEqual(verify_production_zero(self.base, [{"id": 101}])["status"], "FAIL")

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


class AggregateTest(unittest.TestCase):
    def test_all_pass_and_one_fail_and_secret_guard(self):
        good = verify_cleanup({"containers": [], "volumes": [], "temp_dirs": [], "networks": [],
                               "scanned_at": "2026-12-25T11:00:00-05:00"})
        self.assertEqual(aggregate({"cleanup": good})["status"], "PASS")
        bad = verify_cleanup({"containers": ["x"], "volumes": [], "temp_dirs": [], "networks": [],
                              "scanned_at": "t"})
        self.assertEqual(aggregate({"cleanup": bad})["status"], "FAIL")
        poisoned = {"status": "PASS", "checks": [], "evidence": {"nested": {"password": "x"}}}
        self.assertEqual(aggregate({"x": poisoned})["status"], "FAIL")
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
