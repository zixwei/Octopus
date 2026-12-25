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

import posixpath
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

# B1: a whole-drill PASS needs every section, each with at least the
# checks its verifier emits on the success path. A missing/arbitrary/
# zero-check section can never aggregate to PASS.
REQUIRED_SECTIONS = {
    "manifest": 6,
    "sample": 2,
    "secrets": 2,
    "production_zero": 2,
    "timing": 7,
    "version": 3,
    "cleanup": 5,
    "manifest_trust": 3,
    "smoke": 8,
}
_VERDICT_STATUSES = frozenset({"PASS", "FAIL", "UNKNOWN"})
# Evidence keys that name secret *metadata* (counts only), not values.
_FORBIDDEN_ALLOWLIST = frozenset({"secrets", "secrets_metadata_rows",
                                  "real_password_used"})  # declaration flag, not a value
_FORBIDDEN_TOKENS = frozenset({
    "secret", "password", "passwd", "token", "credential", "credentials",
    "private", "plaintext", "cookie", "authorization", "bearer",
})
_FORBIDDEN_JOINED = frozenset({
    "value", "apikey", "accesstoken", "refreshtoken", "authtoken",
    "bearertoken", "privatekey", "privkey", "secretvalue", "secretkey",
    "clientsecret", "sharedsecret",
})


def _is_strict_int(v, *, minimum=None):
    """True int only: bool is not a count, float/str never coerce."""
    return (isinstance(v, int) and not isinstance(v, bool)
            and (minimum is None or v >= minimum))


def _is_count(v):
    return _is_strict_int(v, minimum=0)


def _key_tokens(k):
    # apiKey -> [api, key]; access_token/private-key -> [access, token]...
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", str(k))
    spaced = re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])", "_", spaced)
    return [t for t in re.split(r"[^A-Za-z0-9]+", spaced.lower()) if t]


def _is_forbidden_key(k):
    tokens = _key_tokens(k)
    joined = "".join(tokens)
    if joined in _FORBIDDEN_ALLOWLIST or "_".join(tokens) in _FORBIDDEN_ALLOWLIST:
        return False
    if joined in _FORBIDDEN_JOINED:
        return True
    if any(t in _FORBIDDEN_TOKENS for t in tokens):
        return True
    # Concatenated spellings: secretvalue, mypassword, clientsecret...
    return any(frag in joined for frag in
               ("secret", "password", "privatekey", "apikey", "accesstoken"))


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
            if _is_forbidden_key(k):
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
    if not isinstance(manifest["files"], dict) or not isinstance(file_hashes, dict) \
            or not exp_files:
        exp_files, got_files = {}, {}
    bad_fmt = [p for p, h in list(exp_files.items()) + list(got_files.items())
               if not isinstance(p, str) or not p or not is_sha256(h)]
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
                  or not _is_count(exp_counts.get(t))
                  or not _is_count(got_counts.get(t))}
    if set(exp_counts) != set(CORE_TABLES) or set(got_counts) != set(CORE_TABLES):
        count_diff["<table_set>"] = {"manifest": sorted(map(str, exp_counts)),
                                     "restored": sorted(map(str, got_counts))}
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
            if not isinstance(it, dict) or set(it) != {"path", "sha256"} \
                    or not isinstance(it["path"], str) or not it["path"].strip():
                return None
            # "./a", "a//b", "a/" spellings of one path are one entry.
            norm_path = posixpath.normpath(it["path"].strip())
            if norm_path in (".", "..") or norm_path.startswith("../") \
                    or posixpath.isabs(norm_path):
                return None
            if norm_path in out:
                return None  # duplicate path must not overwrite an earlier hash
            out[norm_path] = it["sha256"]
        return out
    e, g = norm(exp), norm(got)
    if e is None or g is None:
        return False, ("shared_files entries must be unique {path, sha256} "
                       "(hashless/duplicate entries unverifiable)")
    bad = [p for p, h in list(e.items()) + list(g.items()) if not is_sha256(h)]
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
    fields_ok = (isinstance(fields, (list, tuple))
                 and len(fields) == len(SAMPLE_FIELDS)
                 and set(fields) == set(SAMPLE_FIELDS))
    checks, ev = [], {"seed": seed,
                      "fields": list(fields) if isinstance(fields, (list, tuple)) else fields,
                      "sample_size": sample_size}
    if not fields_ok or not _is_strict_int(sample_size, minimum=1) \
            or isinstance(seed, bool) or seed is None or seed == "" \
            or not isinstance(seed, (int, str)):
        checks.append(_check(
            "sample_seed_recorded", False,
            "fixed seed, positive integer sample_size and the exact "
            f"SAMPLE_FIELDS list are required (fields={fields!r})"))
        return _verdict(checks, ev)
    backup = list(backup_tasks or [])
    ids = [t.get("id") for t in backup if isinstance(t, dict)]
    def _id_ok(v):
        return _is_strict_int(v) or (isinstance(v, str) and bool(v.strip()))
    dup = len(ids) != len(set(ids)) or not all(map(_id_ok, ids)) \
        or len(ids) != len(backup)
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
    restored_list = list(restored_tasks) if isinstance(restored_tasks, (list, tuple)) else []
    restored_ids = [t.get("id") for t in restored_list if isinstance(t, dict)]
    restored_bad = (len(restored_ids) != len(restored_list)
                    or len(restored_ids) != len(set(restored_ids))
                    or not all(map(_id_ok, restored_ids))
                    or set(restored_ids) != set(ids))
    checks.append(_check(
        "sample_restored_ids", not restored_bad,
        "restored tasks must be dicts with unique ids exactly matching "
        "the backup population (duplicate/extra/missing ids unverifiable)"
        if restored_bad else f"restored population={len(restored_list)} ids match"))
    if restored_bad:
        ev["diff_count"] = None
        ev["diffs"] = []
        return _verdict(checks, ev)
    restored_by_id = {t["id"]: t for t in restored_list}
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
                         _is_count(manifest_count) and _is_count(restored_count)
                         and manifest_count == restored_count,
                         f"manifest={manifest_count} restored={restored_count} (metadata rows only)"))
    checks.append(_check("vault_decrypt_n_of_n",
                         _is_count(vault_total) and _is_count(vault_decrypt_ok)
                         and _is_count(restored_count)
                         and vault_total == restored_count and vault_decrypt_ok == vault_total,
                         f"vault decrypt {vault_decrypt_ok}/{vault_total}"))
    return _verdict(checks, {"secrets_metadata_rows": restored_count,
                             "vault_decrypt": f"{vault_decrypt_ok}/{vault_total}"})


# ------------------------------------------------------- production zero-new
_MUTATION_KINDS = frozenset({"insert", "update", "delete"})


def _is_drill_source(src):
    # "restore drill" / "Restore_Drill" / "drill-1" / glued spellings
    # ("admindrill") are drill sources: substring, fail-closed.
    return "drill" in "".join(_key_tokens(src))


def verify_production_zero(baseline, new_events):
    """C1: attributable zero-new. Baseline = {max_id, captured_at}.

    new_events: mutation events observed AFTER the baseline was
    captured, each {id, kind: insert|update|delete, source}. An
    update/delete of a pre-baseline row (id <= max_id) is still a
    post-baseline mutation and is attributed like any other; it is
    never skipped for having an old id. An insert with id <= max_id
    contradicts the baseline and fails closed as unattributed.
    Drill-sourced mutations must be 0; non-drill mutations are listed
    by count; malformed/unattributed events FAIL (cannot prove they
    are not drill leakage). Literal zero-new needs a declared quiet
    window instead -- see runbook.
    """
    checks, ev = [], {}
    if not isinstance(baseline, dict) or not _is_count(baseline.get("max_id")) \
            or _parse_ts(baseline.get("captured_at")) is None:
        return _verdict([_check("prod_baseline", False,
                                "baseline needs strict-int max_id >= 0 + "
                                "parseable captured_at")], ev)
    if not isinstance(new_events, (list, tuple)):
        return _verdict([_check("prod_events_present", False,
                                "new_events must be a list (unscanned != zero)")], ev)
    ev["baseline"] = {"max_id": baseline["max_id"], "captured_at": baseline["captured_at"]}
    drill, other, unknown = [], {}, []
    for e in new_events:
        if not isinstance(e, dict) or not _is_count(e.get("id")) \
                or not isinstance(e.get("kind"), str) \
                or e["kind"].strip().lower() not in _MUTATION_KINDS:
            unknown.append(e.get("id") if isinstance(e, dict) else None)
            continue
        for ts_key in ("created_at", "occurred_at", "at"):
            if ts_key in e:
                ev_ts = _parse_ts(e[ts_key])
                if ev_ts is None or ev_ts < _parse_ts(baseline["captured_at"]):
                    unknown.append(e["id"])  # stale/malformed: fail closed
                    break
        else:
            kind = e["kind"].strip().lower()
            if kind == "insert" and e["id"] <= baseline["max_id"]:
                unknown.append(e["id"])  # contradicts baseline: fail closed
                continue
            src = e.get("source", e.get("origin"))
            if not isinstance(src, str) or not src.strip():
                unknown.append(e["id"])
            elif _is_drill_source(src):
                drill.append(e["id"])
            else:
                key = src.strip().lower()
                other[key] = other.get(key, 0) + 1
    ev.update({"drill_new_count": len(drill), "drill_new_ids": drill,
               "non_drill_new_by_source": other,
               "non_drill_new_count": sum(other.values()),
               "unattributed_new_ids": unknown})
    checks.append(_check("prod_drill_new_zero", not drill,
                         f"drill-sourced mutations (insert/update/delete): {drill}"
                         if drill else "drill-sourced mutations = 0"))
    checks.append(_check("prod_attribution_complete", not unknown,
                         f"unattributed/malformed mutations (cannot prove non-drill): {unknown}"
                         if unknown else "every post-baseline mutation attributed"))
    return _verdict(checks, ev)


# ------------------------------------------------------------------- timing
def _parse_ts(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        if v != v or v in (float("inf"), float("-inf")):
            return None
        try:
            return datetime.fromtimestamp(v, tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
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
        kw = ts["key_wait_seconds"]
        key_wait = float(kw) if (isinstance(kw, (int, float))
                                 and not isinstance(kw, bool)
                                 and kw == kw and abs(kw) != float("inf")) else -1.0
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
                         _is_strict_int(manifest.get("schema_version"))
                         and _is_strict_int(runtime.get("schema_version_after"))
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
    """Whole-drill verdict from section verdicts; also R-03 evidence guard.

    PASS requires exactly the REQUIRED_SECTIONS, each a well-formed
    verdict whose status agrees with its checks and which carries at
    least the section's minimum check count. Missing, extra,
    malformed, zero-check or self-contradictory sections FAIL: a
    verifier must not PASS what it did not check.
    """
    checks, ev = [], {}
    if not isinstance(verdicts, dict):
        verdicts = {}
    missing = sorted(set(REQUIRED_SECTIONS) - set(verdicts))
    extra = sorted(set(verdicts) - set(REQUIRED_SECTIONS))
    checks.append(_check(
        "required_sections", not missing and not extra,
        f"missing sections: {missing}; unknown sections: {extra}"
        if (missing or extra)
        else f"all {len(REQUIRED_SECTIONS)} required sections present"))
    for name in sorted(REQUIRED_SECTIONS):
        if name not in verdicts:
            continue
        v = verdicts[name]
        well_formed = isinstance(v, dict) \
            and v.get("status") in _VERDICT_STATUSES \
            and isinstance(v.get("checks"), list) \
            and isinstance(v.get("evidence"), dict) \
            and all(isinstance(c, dict) and c.get("status") in _VERDICT_STATUSES
                    and isinstance(c.get("name"), str) and c["name"]
                    for c in v["checks"])
        if not well_formed:
            checks.append(_check(name, False, "malformed section verdict"))
            ev[name] = {}
            continue
        section_checks = v["checks"]
        derived = ("FAIL" if any(c["status"] == "FAIL" for c in section_checks)
                   else "UNKNOWN" if (not section_checks or any(
                       c["status"] == "UNKNOWN" for c in section_checks))
                   else "PASS")
        enough = len(section_checks) >= REQUIRED_SECTIONS[name]
        ok = enough and v["status"] == derived and derived == "PASS"
        if v["status"] == derived and derived in ("FAIL", "UNKNOWN") and enough:
            # Honest non-PASS section: propagate its status, not a PASS.
            checks.append({"name": name, "status": derived,
                           "detail": f"{sum(1 for c in section_checks if c['status'] == 'PASS')}"
                                     f"/{len(section_checks)} checks PASS"})
        else:
            checks.append(_check(
                name, ok,
                f"{sum(1 for c in section_checks if c['status'] == 'PASS')}"
                f"/{len(section_checks)} checks PASS"
                + ("" if enough else
                   f"; below minimum {REQUIRED_SECTIONS[name]} checks")
                + ("" if v["status"] == derived else
                   f"; status {v['status']} contradicts checks ({derived})")))
        ev[name] = v["evidence"]
    forbidden = find_forbidden_keys(ev)
    checks.append(_check("evidence_no_secret_values", not forbidden,
                         f"forbidden keys in evidence: {forbidden}" if forbidden
                         else "no secret/password/key fields in evidence"))
    return _verdict(checks, ev)
