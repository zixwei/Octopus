#!/usr/bin/env python3
"""Pure-logic verdicts for the #yt6e0n isolated Hub restore drill.

No I/O, no network, no production access. Callers collect evidence
(counts, hashes, timestamps, scan results) and pass plain dicts/lists in;
this module only judges. Evidence must never contain secret values,
passwords or private keys (R-03) -- see find_forbidden_keys().

Verdict shape everywhere:
  {"status": "PASS"|"FAIL"|"UNKNOWN",
   "checks": [{"name": str, "status": ..., "detail": str}, ...],
   "evidence": {...counts/hashes/timestamps only...}}
Overall PASS requires every check PASS; any FAIL fails the whole drill.
"""
from __future__ import annotations

import random
import re
from datetime import datetime, timezone

CORE_TABLES = ("tasks", "agents", "secrets")
# Task fields compared verbatim in the sample (C2: field list written down).
# Bodies are compared in-memory only; evidence records field names, not values.
SAMPLE_FIELDS = (
    "id", "title", "status", "assignee", "created_by",
    "created_at", "updated_at", "details",
)
SAMPLE_SIZE = 20
RTO_THRESHOLD_SECONDS = 4 * 3600
RPO_THRESHOLD_SECONDS = 24 * 3600
DRILL_SOURCES = frozenset({"drill", "restore-drill", "isolated-drill", "restore_drill"})
SMOKE_STEPS = ("login", "create_task", "dispatch", "ack")
REQUIRED_MANIFEST_FIELDS = (
    "backup_object", "backup_created_at", "object_sha256", "files",
    "core_table_counts", "shared_files", "hub_image", "schema_version",
)
FORBIDDEN_EVIDENCE_KEYS = frozenset({
    "value", "secret_value", "secret", "password", "private_key",
    "privkey", "token", "api_key", "plaintext", "credential",
    "credentials", "passwd", "authorization", "cookie",
})
_HEX64 = re.compile(r"^[0-9a-f]{64}$")


def _check(name, ok, detail):
    return {"name": name, "status": "PASS" if ok else "FAIL", "detail": detail}


def _verdict(checks, evidence):
    if any(c["status"] == "FAIL" for c in checks):
        status = "FAIL"
    elif any(c["status"] == "UNKNOWN" for c in checks) or not checks:
        status = "UNKNOWN"
    else:
        status = "PASS"
    return {"status": status, "checks": checks, "evidence": evidence}


def is_sha256(v):
    return isinstance(v, str) and bool(_HEX64.match(v.lower())) and v == v.lower()


def find_forbidden_keys(obj, path="$"):
    """Return paths of forbidden keys anywhere in evidence (R-03 guard)."""
    hits = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if str(k).lower() in FORBIDDEN_EVIDENCE_KEYS:
                hits.append(f"{path}.{k}")
            hits += find_forbidden_keys(v, f"{path}.{k}")
    elif isinstance(obj, (list, tuple)):
        for i, v in enumerate(obj):
            hits += find_forbidden_keys(v, f"{path}[{i}]")
    return hits


# ---------------------------------------------------------------- manifest
def verify_manifest(manifest, object_sha256, file_hashes, core_counts, shared_files):
    """C2: comparison source is the backup manifest/snapshot, never prod live.

    manifest: dict with REQUIRED_MANIFEST_FIELDS; files={path: sha256},
    core_table_counts={tasks,agents,secrets} (secrets = metadata rows only),
    shared_files=[{"path":..,"sha256":..}, ...] (plain path strings allowed
    only if every entry is a string -- then hashes cannot be checked: FAIL).
    object_sha256/file_hashes/core_counts/shared_files: measured on restore.
    """
    checks, ev = [], {}
    if not isinstance(manifest, dict):
        return _verdict([_check("manifest_present", False, "manifest missing/not a dict")], ev)
    missing = [f for f in REQUIRED_MANIFEST_FIELDS if manifest.get(f) in (None, "", {}, [])]
    # shared_files may legitimately be [] only if explicitly present.
    if "shared_files" in manifest and manifest["shared_files"] == []:
        missing = [f for f in missing if f != "shared_files"]
    checks.append(_check("manifest_fields", not missing,
                         f"missing fields: {missing}" if missing else "all required fields present"))
    ev["backup_object"] = manifest.get("backup_object")
    ev["backup_created_at"] = manifest.get("backup_created_at")
    if missing:
        return _verdict(checks, ev)

    exp_obj = manifest["object_sha256"]
    checks.append(_check("object_sha256_format", is_sha256(exp_obj) and is_sha256(object_sha256 or ""),
                         "sha256 must be 64 lowercase hex"))
    checks.append(_check("object_sha256", exp_obj == object_sha256,
                         "object sha256 matches manifest" if exp_obj == object_sha256
                         else f"manifest={exp_obj} measured={object_sha256}"))
    ev["object_sha256"] = object_sha256

    exp_files = manifest["files"] if isinstance(manifest["files"], dict) else {}
    got_files = file_hashes if isinstance(file_hashes, dict) else {}
    bad_fmt = [p for p, h in exp_files.items() if not is_sha256(h or "")]
    diff = sorted(p for p in set(exp_files) | set(got_files)
                  if exp_files.get(p) != got_files.get(p))
    checks.append(_check("file_sha256", not diff and not bad_fmt,
                         f"mismatched/missing/extra files: {diff}; bad hash format: {bad_fmt}"
                         if (diff or bad_fmt) else f"{len(exp_files)} files sha256 all match"))
    ev["file_count"] = len(exp_files)

    exp_counts = manifest["core_table_counts"] if isinstance(manifest["core_table_counts"], dict) else {}
    got_counts = core_counts if isinstance(core_counts, dict) else {}
    count_diff = {t: {"manifest": exp_counts.get(t), "restored": got_counts.get(t)}
                  for t in CORE_TABLES if exp_counts.get(t) != got_counts.get(t)
                  or not isinstance(exp_counts.get(t), int)}
    checks.append(_check("core_table_counts_exact", not count_diff,
                         f"count mismatch: {count_diff}" if count_diff
                         else f"exact: { {t: exp_counts[t] for t in CORE_TABLES} }"))
    ev["core_table_counts"] = {t: got_counts.get(t) for t in CORE_TABLES}

    exp_sf = manifest["shared_files"]
    sf_ok, sf_detail = _shared_files_ok(exp_sf, shared_files)
    checks.append(_check("shared_files_manifest", sf_ok, sf_detail))
    ev["shared_files_count"] = len(exp_sf) if isinstance(exp_sf, list) else None
    return _verdict(checks, ev)


def _shared_files_ok(exp, got):
    if not isinstance(exp, list) or not isinstance(got, list):
        return False, "shared_files must be a list in manifest and on restore"
    def norm(items):
        out = {}
        for it in items:
            if isinstance(it, dict) and it.get("path"):
                out[it["path"]] = it.get("sha256")
            else:
                return None
        return out
    e, g = norm(exp), norm(got)
    if e is None or g is None:
        return False, "shared_files entries must be {path, sha256} (hashless entries unverifiable)"
    bad = [p for p, h in e.items() if not is_sha256(h or "")]
    diff = sorted(p for p in set(e) | set(g) if e.get(p) != g.get(p))
    if bad or diff:
        return False, f"shared-files mismatch: {diff}; bad hash format: {bad}"
    return True, f"{len(e)} shared files match manifest list+hashes"


# ---------------------------------------------------------------- sampling
def sample_tasks(backup_tasks, restored_tasks, seed, sample_size=SAMPLE_SIZE,
                 fields=SAMPLE_FIELDS):
    """Fixed-seed sample of 20 (population <20: take all, annotated).

    Any field difference fails the whole drill; never resample (proposal
    AMD fold-in #3). Evidence records task id + differing field names only.
    """
    checks, ev = [], {"seed": seed, "fields": list(fields), "sample_size": sample_size}
    if seed is None or seed == "":
        checks.append(_check("sample_seed_recorded", False, "fixed seed must be recorded"))
        return _verdict(checks, ev)
    backup = list(backup_tasks or [])
    ids = [t.get("id") for t in backup if isinstance(t, dict)]
    dup = len(ids) != len(set(ids)) or None in ids or len(ids) != len(backup)
    checks.append(_check("sample_population_ids", not dup,
                         "backup tasks need unique non-null ids" if dup
                         else f"population={len(backup)}"))
    ev["population"] = len(backup)
    if dup:
        return _verdict(checks, ev)
    ordered = sorted(backup, key=lambda t: str(t["id"]))
    if len(ordered) <= sample_size:
        chosen = ordered
        ev["population_note"] = (f"population {len(ordered)} < {sample_size}: took all"
                                 if len(ordered) < sample_size else
                                 f"population == {sample_size}: took all")
    else:
        chosen = random.Random(seed).sample(ordered, sample_size)
        ev["population_note"] = f"population {len(ordered)} >= {sample_size}: fixed-seed sample"
    ev["sampled_ids"] = [t["id"] for t in chosen]
    restored_by_id = {t.get("id"): t for t in (restored_tasks or []) if isinstance(t, dict)}
    diffs = []
    for t in chosen:
        r = restored_by_id.get(t["id"])
        if r is None:
            diffs.append({"task_id": t["id"], "fields": ["<missing_in_restore>"]})
            continue
        bad = [f for f in fields if t.get(f) != r.get(f)]
        if bad:
            diffs.append({"task_id": t["id"], "fields": bad})
    ev["diff_count"] = len(diffs)
    ev["diffs"] = diffs
    checks.append(_check("sample_field_equality", not diffs,
                         f"{len(diffs)} sampled tasks differ (whole drill FAIL, no resample): {diffs}"
                         if diffs else f"{len(chosen)} sampled tasks, fields {list(fields)} verbatim equal"))
    return _verdict(checks, ev)


def verify_secrets_metadata(manifest_count, restored_count, vault_decrypt_ok, vault_total):
    """Secrets: metadata row count + vault decrypt n/n only, never values."""
    checks = []
    checks.append(_check("secrets_metadata_count",
                         isinstance(manifest_count, int) and manifest_count == restored_count,
                         f"manifest={manifest_count} restored={restored_count} (metadata rows only)"))
    checks.append(_check("vault_decrypt_n_of_n",
                         isinstance(vault_total, int) and isinstance(vault_decrypt_ok, int)
                         and vault_total == restored_count and vault_decrypt_ok == vault_total,
                         f"vault decrypt {vault_decrypt_ok}/{vault_total}"))
    return _verdict(checks, {"secrets_metadata_rows": restored_count,
                             "vault_decrypt": f"{vault_decrypt_ok}/{vault_total}"})


# ------------------------------------------------------- production zero-new
def verify_production_zero(baseline, new_events):
    """C1: attributable zero-new. Baseline = {max_id, captured_at}.

    new_events: insert/update/delete rows seen after baseline,
    each {id, created_at, source, kind} (kind=insert|update|delete).
    Only id > baseline.max_id counts. Drill-sourced new rows must be 0;
    non-drill rows are listed by count; unattributed rows FAIL (cannot
    prove they are not drill leakage). Literal zero-new needs a declared
    quiet window instead -- see runbook.
    """
    checks, ev = [], {}
    if not isinstance(baseline, dict) or baseline.get("max_id") is None \
            or not baseline.get("captured_at"):
        return _verdict([_check("prod_baseline", False,
                                "baseline needs max_id + captured_at")], ev)
    ev["baseline"] = {"max_id": baseline["max_id"], "captured_at": baseline["captured_at"]}
    drill, other, unknown = [], {}, []
    for e in new_events or []:
        if not isinstance(e, dict) or e.get("id") is None:
            unknown.append(e)
            continue
        if e["id"] <= baseline["max_id"]:
            continue
        src = str(e.get("source") or e.get("origin") or "").strip().lower()
        if src in DRILL_SOURCES:
            drill.append(e["id"])
        elif src:
            other[src] = other.get(src, 0) + 1
        else:
            unknown.append(e["id"])
    ev.update({"drill_new_count": len(drill), "drill_new_ids": drill,
               "non_drill_new_by_source": other,
               "non_drill_new_count": sum(other.values()),
               "unattributed_new_ids": unknown})
    checks.append(_check("prod_drill_new_zero", not drill,
                         f"drill-sourced new rows: {drill}" if drill
                         else "drill-sourced new rows = 0"))
    checks.append(_check("prod_attribution_complete", not unknown,
                         f"unattributed new rows (cannot prove non-drill): {unknown}"
                         if unknown else "every new row attributed"))
    return _verdict(checks, ev)


# ------------------------------------------------------------------- timing
def _parse_ts(v):
    if isinstance(v, (int, float)):
        return datetime.fromtimestamp(v, tz=timezone.utc)
    if not isinstance(v, str) or not v.strip():
        return None
    s = v.strip().replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def verify_timing(ts, rto_threshold=RTO_THRESHOLD_SECONDS, rpo_threshold=RPO_THRESHOLD_SECONDS):
    """C4: RTO segmented, RPO + adjacent-backup interval, raw ts recomputable.

    ts keys (ISO8601 or epoch): backup_created_at, prev_backup_created_at,
    drill_start, download_start, smoke_complete, and key wait either as
    key_wait_start/key_wait_end or key_wait_seconds (private-key retrieval /
    human wait, reported separately and also added into an inclusive RTO).
    """
    ts = ts or {}
    checks, ev = [], {"raw_timestamps": dict(ts),
                      "rto_threshold_seconds": rto_threshold,
                      "rpo_threshold_seconds": rpo_threshold}
    need = ("backup_created_at", "prev_backup_created_at", "drill_start",
            "download_start", "smoke_complete")
    parsed = {k: _parse_ts(ts.get(k)) for k in need}
    bad = [k for k in need if parsed[k] is None]
    checks.append(_check("timing_timestamps_present", not bad,
                         f"missing/unparseable: {bad}" if bad else "raw timestamps recorded"))
    if bad:
        return _verdict(checks, ev)
    rto = (parsed["smoke_complete"] - parsed["download_start"]).total_seconds()
    rpo = (parsed["drill_start"] - parsed["backup_created_at"]).total_seconds()
    gap = (parsed["backup_created_at"] - parsed["prev_backup_created_at"]).total_seconds()
    if ts.get("key_wait_seconds") is not None:
        key_wait = float(ts["key_wait_seconds"])
    elif _parse_ts(ts.get("key_wait_start")) and _parse_ts(ts.get("key_wait_end")):
        key_wait = (_parse_ts(ts["key_wait_end"]) - _parse_ts(ts["key_wait_start"])).total_seconds()
    else:
        key_wait = None
    ev.update({"rto_download_to_smoke_seconds": rto, "rpo_seconds": rpo,
               "adjacent_backup_interval_seconds": gap,
               "key_wait_seconds": key_wait,
               "rto_incl_key_wait_seconds": (rto + key_wait) if key_wait is not None else None})
    checks.append(_check("timing_non_negative", rto >= 0 and rpo >= 0 and gap > 0
                         and (key_wait is None or key_wait >= 0),
                         f"rto={rto} rpo={rpo} gap={gap} key_wait={key_wait}"))
    checks.append(_check("key_wait_reported", key_wait is not None,
                         "private-key/human wait must be reported separately (0 if none)"))
    checks.append(_check("rto_threshold", 0 <= rto <= rto_threshold,
                         f"download->smoke {rto}s vs <={rto_threshold}s"))
    if key_wait is not None:
        checks.append(_check("rto_incl_key_wait_threshold",
                             0 <= rto + key_wait <= rto_threshold,
                             f"incl. key wait {rto + key_wait}s vs <={rto_threshold}s"))
    checks.append(_check("rpo_threshold", 0 <= rpo <= rpo_threshold,
                         f"backup->drill start {rpo}s vs <={rpo_threshold}s"))
    obj_ts = _parse_ts(ts.get("object_created_at"))
    checks.append(_check("backup_time_cross_checked",
                         obj_ts is not None
                         and abs((obj_ts - parsed["backup_created_at"]).total_seconds()) <= 300,
                         "manifest backup_created_at must match object-storage "
                         f"created time within 300s (object={ts.get('object_created_at')!r})"))
    checks.append(_check("adjacent_backup_interval", 0 < gap <= rpo_threshold,
                         f"adjacent successful backups {gap}s apart vs <={rpo_threshold}s"))
    return _verdict(checks, ev)


# ------------------------------------------------------- version / cleanup
def verify_version_alignment(manifest, runtime):
    """C4: image/schema alignment recorded; migration executed or not, stated."""
    manifest, runtime = manifest or {}, runtime or {}
    checks, ev = [], {"manifest_hub_image": manifest.get("hub_image"),
                      "runtime_hub_image": runtime.get("hub_image"),
                      "manifest_schema_version": manifest.get("schema_version"),
                      "schema_before": runtime.get("schema_version_before"),
                      "schema_after": runtime.get("schema_version_after"),
                      "migration_executed": runtime.get("migration_executed")}
    checks.append(_check("hub_image_aligned",
                         bool(manifest.get("hub_image"))
                         and manifest.get("hub_image") == runtime.get("hub_image"),
                         f"manifest={manifest.get('hub_image')} runtime={runtime.get('hub_image')}"))
    checks.append(_check("migration_declared", isinstance(runtime.get("migration_executed"), bool),
                         "migration_executed must be explicit true/false"))
    checks.append(_check("schema_aligned_after",
                         manifest.get("schema_version") is not None
                         and runtime.get("schema_version_after") == manifest.get("schema_version"),
                         f"manifest schema={manifest.get('schema_version')} "
                         f"after={runtime.get('schema_version_after')}"))
    before, after = runtime.get("schema_version_before"), runtime.get("schema_version_after")
    if before is not None and after is not None and before != after:
        checks.append(_check("schema_change_explained", runtime.get("migration_executed") is True,
                             "schema changed but migration_executed is not true"))
    return _verdict(checks, ev)


def verify_cleanup(scan):
    """C5: residue scan verdict. Unscanned != clean."""
    scan = scan or {}
    checks, ev = [], {}
    for key in ("containers", "volumes", "temp_dirs", "networks"):
        v = scan.get(key)
        ev[key] = v
        checks.append(_check(f"cleanup_{key}", isinstance(v, list) and not v,
                             f"residual {key}: {v}" if v else
                             ("not scanned" if not isinstance(v, list) else f"no residual {key}")))
    checks.append(_check("cleanup_scanned_at", bool(scan.get("scanned_at")),
                         "scan timestamp required"))
    ev["scanned_at"] = scan.get("scanned_at")
    return _verdict(checks, ev)


def verify_manifest_trust(computed_sha256, archived_sha256, same_source):
    """C6: manifest hash archived via a separate route (post/card) and compared.

    Same-source object+manifest: checksum only detects corruption, not
    tampering -- that limitation is always annotated in evidence.
    """
    annotation = ("same-source: checksum detects corruption only, not tampering"
                  if same_source else
                  "manifest hash archived via separate route and compared")
    checks = [
        _check("manifest_hash_archived", is_sha256(archived_sha256 or ""),
               "archived manifest sha256 (separate route) required"),
        _check("manifest_hash_matches",
               is_sha256(computed_sha256 or "") and computed_sha256 == archived_sha256,
               f"computed={computed_sha256} archived={archived_sha256}"),
        _check("manifest_source_declared", isinstance(same_source, bool),
               "same_source must be explicit true/false"),
    ]
    return _verdict(checks, {"manifest_sha256": computed_sha256,
                             "archived_manifest_sha256": archived_sha256,
                             "same_source": same_source, "trust_annotation": annotation})


# -------------------------------------------------------------------- smoke
def verify_smoke(steps, declarations):
    """C3: four smoke steps, isolated test account/agent, no real password."""
    steps, declarations = steps or {}, declarations or {}
    checks, ev = [], {"steps": {s: steps.get(s) for s in SMOKE_STEPS},
                      "declarations": dict(declarations)}
    for s in SMOKE_STEPS:
        ok = steps.get(s) is True or steps.get(s) == "PASS"
        checks.append(_check(f"smoke_{s}", ok, f"{s}={steps.get(s)!r}"))
    checks.append(_check("smoke_isolated_account",
                         declarations.get("account_type") == "isolated_test",
                         f"account_type={declarations.get('account_type')!r}"))
    checks.append(_check("smoke_isolated_agent",
                         declarations.get("agent_type") == "isolated_test",
                         f"agent_type={declarations.get('agent_type')!r}"))
    checks.append(_check("smoke_no_real_password",
                         declarations.get("real_password_used") is False,
                         "real_password_used must be explicitly false"))
    ext = declarations.get("external_dependencies")
    checks.append(_check("smoke_external_deps_declared",
                         isinstance(ext, list)
                         and all(isinstance(d, dict) and d.get("name")
                                 and d.get("mode") in ("mocked", "not_required")
                                 for d in ext),
                         "external deps must be [] or [{name, mode: mocked|not_required}]"))
    return _verdict(checks, ev)


def aggregate(verdicts):
    """Whole-drill verdict from section verdicts; also R-03 evidence guard."""
    checks, ev = [], {}
    for name, v in (verdicts or {}).items():
        status = (v or {}).get("status", "UNKNOWN")
        checks.append({"name": name, "status": status,
                       "detail": f"{sum(1 for c in (v or {}).get('checks', []) if c['status'] == 'PASS')}"
                                 f"/{len((v or {}).get('checks', []))} checks PASS"})
        ev[name] = (v or {}).get("evidence", {})
    forbidden = find_forbidden_keys(ev)
    checks.append(_check("evidence_no_secret_values", not forbidden,
                         f"forbidden keys in evidence: {forbidden}" if forbidden
                         else "no secret/password/key fields in evidence"))
    return _verdict(checks, ev)
