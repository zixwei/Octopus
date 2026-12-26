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
# B2: the one exact drill marker. The collector stamps drill-caused
# production mutations with source == origin == DRILL_SOURCE (runbook
# step 8); no alias, substring or case variant is a drill source, and
# any source not exactly this marker or a baseline-declared known
# non-drill source is unattributed (FAIL).
DRILL_SOURCE = "yt6e0n-restore-drill"
DRILL_SOURCES = frozenset({DRILL_SOURCE})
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

# B1: verifier-emitted section registry. A section may aggregate to
# PASS only with exactly one of its allowed check-name sets (the sets
# its verifier emits on a success path), no duplicate check names, and
# exactly its evidence-key allowlist with sane typed values. An honest
# FAIL/UNKNOWN section may carry a registry subset (early return);
# fabricated names (e.g. every check named "x") or empty evidence can
# never aggregate to PASS.
SECTION_REGISTRY = {
    "manifest": {
        "checks": (frozenset({"manifest_fields", "object_sha256_format",
                              "object_sha256", "file_sha256",
                              "core_table_counts_exact",
                              "shared_files_manifest"}),),
        "evidence": frozenset({"backup_object", "backup_created_at",
                               "object_sha256", "file_count",
                               "core_table_counts", "shared_files_count"}),
    },
    "sample": {
        "checks": (frozenset({"sample_population_ids", "sample_restored_ids",
                              "sample_field_equality"}),),
        "evidence": frozenset({"seed", "fields", "sample_size", "population",
                               "population_note", "sampled_ids",
                               "diff_count", "diffs"}),
    },
    "secrets": {
        "checks": (frozenset({"secrets_metadata_count",
                              "vault_decrypt_n_of_n"}),),
        "evidence": frozenset({"secrets_metadata_rows", "vault_decrypt"}),
    },
    "production_zero": {
        "checks": (frozenset({"prod_drill_new_zero",
                              "prod_attribution_complete"}),),
        "evidence": frozenset({"baseline", "drill_source",
                               "known_non_drill_sources", "drill_new_count",
                               "drill_new_ids", "non_drill_new_by_source",
                               "non_drill_new_count",
                               "unattributed_new_ids"}),
    },
    "timing": {
        "checks": (frozenset({"timing_timestamps_present",
                              "timing_non_negative", "key_wait_reported",
                              "rto_threshold",
                              "rto_incl_key_wait_threshold", "rpo_threshold",
                              "backup_time_cross_checked",
                              "adjacent_backup_interval"}),),
        "evidence": frozenset({"raw_timestamps", "rto_threshold_seconds",
                               "rpo_threshold_seconds",
                               "rto_download_to_smoke_seconds", "rpo_seconds",
                               "adjacent_backup_interval_seconds",
                               "key_wait_seconds",
                               "rto_incl_key_wait_seconds"}),
    },
    "version": {
        "checks": (frozenset({"hub_image_aligned", "migration_declared",
                              "schema_aligned_after", "schema_before_typed"}),
                   frozenset({"hub_image_aligned", "migration_declared",
                              "schema_aligned_after", "schema_before_typed",
                              "schema_change_explained"})),
        "evidence": frozenset({"manifest_hub_image", "runtime_hub_image",
                               "manifest_schema_version", "schema_before",
                               "schema_after", "migration_executed"}),
    },
    "cleanup": {
        "checks": (frozenset({"cleanup_containers", "cleanup_volumes",
                              "cleanup_temp_dirs", "cleanup_networks",
                              "cleanup_scanned_at"}),),
        "evidence": frozenset({"containers", "volumes", "temp_dirs",
                               "networks", "scanned_at"}),
    },
    "manifest_trust": {
        "checks": (frozenset({"manifest_hash_archived",
                              "manifest_hash_matches",
                              "manifest_source_declared"}),),
        "evidence": frozenset({"manifest_sha256",
                               "archived_manifest_sha256", "same_source",
                               "trust_annotation"}),
    },
    "smoke": {
        "checks": (frozenset({"smoke_login", "smoke_create_task",
                              "smoke_dispatch", "smoke_ack",
                              "smoke_isolated_account",
                              "smoke_isolated_agent",
                              "smoke_no_real_password",
                              "smoke_external_deps_declared"}),),
        "evidence": frozenset({"steps", "declarations"}),
    },
}
# Early-return check names a verifier may emit on a FAIL path; honest
# non-PASS sections must stay within registry union + these.
_EARLY_FAIL_CHECKS = {
    "manifest": frozenset({"manifest_present"}),
    "sample": frozenset({"sample_seed_recorded"}),
    "production_zero": frozenset({"prod_baseline", "prod_events_present"}),
    "timing": frozenset(),
}
REQUIRED_SECTIONS = {name: min(len(s) for s in spec["checks"])
                     for name, spec in SECTION_REGISTRY.items()}
_VERDICT_STATUSES = frozenset({"PASS", "FAIL", "UNKNOWN"})
# Evidence keys that name secret *metadata* (counts/flags/timing), not
# values. Exact-match only; everything else key-like is forbidden.
_FORBIDDEN_ALLOWLIST = frozenset({
    "secrets", "secrets_metadata_rows", "real_password_used",
    "key_wait_seconds", "key_wait_start", "key_wait_end",
    "rto_incl_key_wait_seconds",
})
_FORBIDDEN_TOKENS = frozenset({
    "secret", "password", "passwd", "pwd", "passphrase", "token",
    "credential", "credentials", "private", "plaintext", "cookie",
    "authorization", "bearer", "auth", "session", "ssh",
})
_FORBIDDEN_JOINED = frozenset({
    "value", "apikey", "accesstoken", "refreshtoken", "authtoken",
    "bearertoken", "privatekey", "privkey", "secretvalue", "secretkey",
    "clientsecret", "sharedsecret", "masterkey", "encryptionkey",
    "signingkey", "accesskey", "sshkey", "sessionid",
})


def _is_strict_int(v, *, minimum=None):
    """True int only: bool is not a count, float/str never coerce."""
    return (isinstance(v, int) and not isinstance(v, bool)
            and (minimum is None or v >= minimum))


def _is_count(v):
    return _is_strict_int(v, minimum=0)


def _strict_equal(a, b):
    """Recursive type+value equality: bool/int/float/str never coerce
    (1 != True != 1.0 != "1"); dict/list compared element-wise."""
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        return (set(a) == set(b)
                and all(_strict_equal(a[k], b[k]) for k in a))
    if isinstance(a, (list, tuple)):
        return (len(a) == len(b)
                and all(_strict_equal(x, y) for x, y in zip(a, b)))
    return a == b


def _key_tokens(k):
    # apiKey -> [api, key]; access_token/private-key -> [access, token]...
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", str(k))
    spaced = re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])", "_", spaced)
    return [t for t in re.split(r"[^A-Za-z0-9]+", spaced.lower()) if t]


def _is_forbidden_key(k):
    if not isinstance(k, str):
        return True  # evidence keys are strings; anything else is malformed
    tokens = _key_tokens(k)
    joined = "".join(tokens)
    if k in _FORBIDDEN_ALLOWLIST or "_".join(tokens) in _FORBIDDEN_ALLOWLIST:
        return False
    if joined in _FORBIDDEN_JOINED:
        return True
    if any(t in _FORBIDDEN_TOKENS for t in tokens):
        return True
    # Any *Key family: masterKey/encryptionKey/signingKey/accessKey/
    # sshKey/apiKey... (key_wait_* timing keys are allowlisted above).
    if "key" in tokens or joined.endswith("key"):
        return True
    # Concatenated spellings: secretvalue, mypassword, clientsecret...
    return any(frag in joined for frag in
               ("secret", "password", "passphrase", "privatekey",
                "apikey", "accesstoken", "sessionid"))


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


def find_forbidden_keys(obj, path="$", _seen=None):
    """Return paths of forbidden keys anywhere in evidence (R-03 guard).

    Cycle-safe: a self-referential evidence dict is itself a hit,
    never a recursion crash (B6).
    """
    if _seen is None:
        _seen = set()
    if isinstance(obj, (dict, list, tuple)):
        if id(obj) in _seen:
            return [f"{path}<cycle>"]
        _seen = _seen | {id(obj)}
    hits = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if _is_forbidden_key(k):
                hits.append(f"{path}.{k}")
            hits += find_forbidden_keys(v, f"{path}.{k}", _seen)
    elif isinstance(obj, (list, tuple)):
        for i, v in enumerate(obj):
            hits += find_forbidden_keys(v, f"{path}[{i}]", _seen)
    return hits


# ---------------------------------------------------------------- manifest
def _normalize_rel_path(path):
    """One canonical relative path, or None if unsafe/malformed.

    Shared by manifest files and shared_files (B4): "./a", "a//b",
    "a/./b", "a/" are one entry; traversal ("../x", "a/../../x"),
    absolute, drive-letter, backslash and empty paths are refused.
    """
    if not isinstance(path, str) or not path.strip() or "\\" in path \
            or "\x00" in path:
        return None
    text = path.strip()
    if re.match(r"^[A-Za-z]:", text) or posixpath.isabs(text):
        return None
    norm = posixpath.normpath(text)
    if norm in (".", "..") or norm.startswith("../") or posixpath.isabs(norm):
        return None
    return norm


def _normalize_hash_map(mapping):
    """{path: sha256} -> normalized dict, or None on any malformed,
    duplicate-after-normalization, traversal or bad-hash entry."""
    if not isinstance(mapping, dict) or not mapping:
        return None
    out = {}
    for path, digest in mapping.items():
        norm = _normalize_rel_path(path)
        if norm is None or norm in out or not is_sha256(digest):
            return None
        out[norm] = digest
    return out


def _manifest_type_errors(manifest):
    """Typed manifest schema (B4): exact field set, typed values."""
    errors = []
    if set(manifest) != set(REQUIRED_MANIFEST_FIELDS):
        errors.append(
            f"field set {sorted(map(str, manifest))} != "
            f"{sorted(REQUIRED_MANIFEST_FIELDS)}")
    def non_empty_str(name):
        v = manifest.get(name)
        return isinstance(v, str) and bool(v.strip())
    if not non_empty_str("backup_object"):
        errors.append("backup_object must be a non-empty string")
    created = manifest.get("backup_created_at")
    if not isinstance(created, str) or _parse_ts(created) is None:
        errors.append("backup_created_at must be a parseable timestamp string")
    if not is_sha256(manifest.get("object_sha256")):
        errors.append("object_sha256 must be 64 lowercase hex")
    if _normalize_hash_map(manifest.get("files")) is None:
        errors.append("files must be a non-empty {relative path: sha256} "
                      "map with unique normalized paths")
    counts = manifest.get("core_table_counts")
    if not isinstance(counts, dict) or set(counts) != set(CORE_TABLES) \
            or not all(_is_count(counts.get(t)) for t in CORE_TABLES):
        errors.append("core_table_counts must be exact core tables with "
                      "strict-int counts >= 0")
    if not isinstance(manifest.get("shared_files"), list):
        errors.append("shared_files must be a list")
    if not non_empty_str("hub_image"):
        errors.append("hub_image must be a non-empty string")
    if not _is_strict_int(manifest.get("schema_version"), minimum=1):
        errors.append("schema_version must be a strict int >= 1")
    return errors


def verify_manifest(manifest, object_sha256, file_hashes, core_counts, shared_files):
    """C2: comparison source is the backup manifest/snapshot, never prod live.

    manifest: typed dict with exactly REQUIRED_MANIFEST_FIELDS;
    files={relative path: sha256}, core_table_counts={tasks,agents,
    secrets} (secrets = metadata rows only),
    shared_files=[{"path":..,"sha256":..}, ...].
    object_sha256/file_hashes/core_counts/shared_files: measured on restore.
    Garbage types, normalized-duplicate or traversal file paths FAIL
    closed (B4); measured inputs are held to the same schema.
    """
    checks, ev = [], {}
    if not isinstance(manifest, dict):
        return _verdict([_check("manifest_present", False, "manifest missing/not a dict")], ev)
    missing = [f for f in REQUIRED_MANIFEST_FIELDS if f not in manifest]
    type_errors = _manifest_type_errors(manifest) if not missing else []
    checks.append(_check(
        "manifest_fields", not missing and not type_errors,
        f"missing fields: {missing}; type errors: {type_errors}"
        if (missing or type_errors)
        else "all required fields present with typed values"))
    ev["backup_object"] = manifest.get("backup_object")
    ev["backup_created_at"] = manifest.get("backup_created_at")
    if missing:
        return _verdict(checks, ev)

    exp_obj = manifest["object_sha256"]
    checks.append(_check("object_sha256_format", is_sha256(exp_obj) and is_sha256(object_sha256),
                         "sha256 must be 64 lowercase hex"))
    checks.append(_check("object_sha256", is_sha256(exp_obj)
                         and is_sha256(object_sha256)
                         and exp_obj == object_sha256,
                         "object sha256 matches manifest" if exp_obj == object_sha256
                         else f"manifest={exp_obj} measured={object_sha256}"))
    ev["object_sha256"] = object_sha256

    exp_files = _normalize_hash_map(manifest.get("files"))
    got_files = _normalize_hash_map(file_hashes)
    if exp_files is None or got_files is None:
        checks.append(_check(
            "file_sha256", False,
            "files/file_hashes must be non-empty {relative path: sha256} "
            "maps; normalized-duplicate, traversal, absolute or "
            "bad-hash entries are unverifiable"))
        ev["file_count"] = len(exp_files) if exp_files else 0
    else:
        diff = sorted(p for p in set(exp_files) | set(got_files)
                      if exp_files.get(p) != got_files.get(p))
        checks.append(_check("file_sha256", not diff,
                             f"mismatched/missing/extra files: {diff}"
                             if diff else f"{len(exp_files)} files sha256 all match"))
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
            if not isinstance(it, dict) or set(it) != {"path", "sha256"}:
                return None
            norm_path = _normalize_rel_path(it["path"])
            if norm_path is None or norm_path in out:
                return None  # duplicate/traversal must not overwrite a hash
            out[norm_path] = it["sha256"]
        return out
    e, g = norm(exp), norm(got)
    if e is None or g is None:
        return False, ("shared_files entries must be unique relative "
                       "{path, sha256} (hashless/duplicate/traversal "
                       "entries unverifiable)")
    bad = [p for p, h in list(e.items()) + list(g.items()) if not is_sha256(h)]
    diff = sorted(p for p in set(e) | set(g) if e.get(p) != g.get(p))
    if bad or diff:
        return False, f"shared-files mismatch: {diff}; bad hash format: {bad}"
    return True, f"{len(e)} shared files match manifest list+hashes"


# ---------------------------------------------------------------- sampling
def sample_tasks(backup_tasks, restored_tasks, seed, sample_size=SAMPLE_SIZE,
                 fields=SAMPLE_FIELDS):
    """Fixed-seed sample of exactly 20 (population <20: take all).

    B3: ``sample_size`` is pinned -- a parameter must not shrink (or
    enlarge) the fixed sample; empty population is vacuous and FAILs.
    Every sampled field must be present on BOTH the backup and the
    restored row before comparison; missing-on-both-sides is a diff,
    never vacuous equality. Any difference fails the whole drill;
    never resample. Evidence records task id + field names only.
    Malformed inputs return a FAIL verdict, never crash (B6).
    """
    fields_ok = (isinstance(fields, (list, tuple))
                 and list(fields) == list(SAMPLE_FIELDS))
    checks, ev = [], {"seed": seed,
                      "fields": list(fields) if isinstance(fields, (list, tuple)) else fields,
                      "sample_size": sample_size}
    if not fields_ok or not _is_strict_int(sample_size) \
            or sample_size != SAMPLE_SIZE \
            or isinstance(seed, bool) or seed is None \
            or (isinstance(seed, str) and not seed.strip()) \
            or not isinstance(seed, (int, str)) \
            or not isinstance(backup_tasks, (list, tuple)) \
            or not isinstance(restored_tasks, (list, tuple)):
        checks.append(_check(
            "sample_seed_recorded", False,
            f"fixed seed, sample_size exactly {SAMPLE_SIZE}, the exact "
            "SAMPLE_FIELDS list and list inputs are required "
            f"(sample_size={sample_size!r}, fields={fields!r})"))
        return _verdict(checks, ev)
    backup = list(backup_tasks)
    ids = [t.get("id") for t in backup if isinstance(t, dict)]
    def _id_ok(v):
        return _is_strict_int(v) or (isinstance(v, str) and bool(v.strip()))
    # B2: validate id type/hashability BEFORE any set() use; an
    # unhashable id is a FAIL verdict, never a TypeError crash.
    dup = not all(map(_id_ok, ids)) or len(ids) != len(set(ids)) \
        or len(ids) != len(backup) or not backup
    checks.append(_check("sample_population_ids", not dup,
                         "backup tasks need a non-empty population with "
                         "unique non-null ids" if dup
                         else f"population={len(backup)}"))
    ev["population"] = len(backup)
    if dup:
        return _verdict(checks, ev)
    ordered = sorted(backup, key=lambda t: str(t["id"]))
    if len(ordered) <= SAMPLE_SIZE:
        chosen = ordered
        ev["population_note"] = (f"population {len(ordered)} < {SAMPLE_SIZE}: took all"
                                 if len(ordered) < SAMPLE_SIZE else
                                 f"population == {SAMPLE_SIZE}: took all")
    else:
        chosen = random.Random(seed).sample(ordered, SAMPLE_SIZE)
        ev["population_note"] = f"population {len(ordered)} >= {SAMPLE_SIZE}: fixed-seed sample"
    ev["sampled_ids"] = [t["id"] for t in chosen]
    restored_list = list(restored_tasks)
    restored_ids = [t.get("id") for t in restored_list if isinstance(t, dict)]
    restored_bad = (not all(map(_id_ok, restored_ids))
                    or len(restored_ids) != len(restored_list)
                    or len(restored_ids) != len(set(restored_ids))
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
        r = restored_by_id[t["id"]]
        # Presence first: a field absent on both sides proves nothing.
        bad = [f for f in fields
               if f not in t or f not in r
               or not _strict_equal(t[f], r[f])]
        if bad:
            diffs.append({"task_id": t["id"], "fields": bad})
    ev["diff_count"] = len(diffs)
    ev["diffs"] = diffs
    checks.append(_check("sample_field_equality", not diffs,
                         f"{len(diffs)} sampled tasks differ or lack sampled "
                         f"fields (whole drill FAIL, no resample): {diffs}"
                         if diffs else f"{len(chosen)} sampled tasks, fields {list(fields)} present both sides and verbatim equal"))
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
_EVENT_KEYS = frozenset({"id", "kind", "source", "origin",
                         "created_at", "occurred_at", "at"})
_BASELINE_KEYS = frozenset({"max_id", "captured_at",
                            "known_non_drill_sources"})


def verify_production_zero(baseline, new_events):
    """C1/B2: attributable zero-new under a pinned source contract.

    Baseline = {max_id, captured_at, known_non_drill_sources?}.
    ``known_non_drill_sources`` is the collector-declared registry of
    legitimate production sources for this drill window.

    Event contract (runbook step 8): each post-baseline mutation is
    {id, kind: insert|update|delete, source, origin} with ``source``
    and ``origin`` both present and exactly equal. Drill-caused
    mutations carry exactly DRILL_SOURCE; substring/alias inference
    is retired -- "restore-test", "sandbox", "rehearsal", "yt6e0n",
    "restore-drill" etc. are not drill markers and, unless declared
    in the known registry, are unattributed FAIL, as is any
    source/origin disagreement. An update/delete of a pre-baseline
    row is still attributed; an insert with id <= max_id contradicts
    the baseline and fails closed. Drill mutations must be 0;
    declared non-drill mutations are listed by count.
    """
    checks, ev = [], {}
    if not isinstance(baseline, dict) \
            or not set(baseline) <= _BASELINE_KEYS \
            or not _is_count(baseline.get("max_id")) \
            or _parse_ts(baseline.get("captured_at")) is None:
        return _verdict([_check("prod_baseline", False,
                                "baseline needs strict-int max_id >= 0 + "
                                "parseable captured_at (+ optional "
                                "known_non_drill_sources registry)")], ev)
    known = baseline.get("known_non_drill_sources", [])
    if not isinstance(known, (list, tuple)) \
            or not all(isinstance(x, str) and x.strip() == x and x
                       for x in known) \
            or len(set(known)) != len(known) or DRILL_SOURCE in known:
        return _verdict([_check("prod_baseline", False,
                                "known_non_drill_sources must be unique "
                                "exact source strings, never the drill "
                                "marker")], ev)
    known = list(known)
    if not isinstance(new_events, (list, tuple)):
        return _verdict([_check("prod_events_present", False,
                                "new_events must be a list (unscanned != zero)")], ev)
    ev["baseline"] = {"max_id": baseline["max_id"],
                      "captured_at": baseline["captured_at"]}
    ev["drill_source"] = DRILL_SOURCE
    ev["known_non_drill_sources"] = known
    drill, other, unknown = [], {}, []
    for e in new_events:
        if not isinstance(e, dict) or not set(e) <= _EVENT_KEYS \
                or not _is_count(e.get("id")) \
                or e.get("kind") not in _MUTATION_KINDS:
            unknown.append(e.get("id") if isinstance(e, dict) else None)
            continue
        src, origin = e.get("source"), e.get("origin")
        if isinstance(src, str) and src == origin == DRILL_SOURCE:
            # Exact marker classifies as drill even if its timestamp
            # is malformed/stale or its id contradicts the baseline:
            # audit evidence must name it drill, not unknown.
            drill.append(e["id"])
            continue
        stale = False
        for ts_key in ("created_at", "occurred_at", "at"):
            if ts_key in e:
                ev_ts = _parse_ts(e[ts_key])
                if ev_ts is None or ev_ts < _parse_ts(baseline["captured_at"]):
                    stale = True
                    break
        if stale:
            unknown.append(e["id"])
            continue
        if e["kind"] == "insert" and e["id"] <= baseline["max_id"]:
            unknown.append(e["id"])  # contradicts baseline: fail closed
            continue
        if not isinstance(src, str) or src != origin:
            unknown.append(e["id"])  # both required, must agree exactly
        elif src in known:
            other[src] = other.get(src, 0) + 1
        else:
            unknown.append(e["id"])  # undeclared source: cannot prove non-drill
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
    # B6: malformed input is a FAIL verdict, never a crash.
    if not isinstance(ts, dict):
        ts = {}
    def _threshold_ok(v, pinned):
        # B1: thresholds are pinned to the verifier constants; an
        # inflated caller-supplied bound must not manufacture PASS.
        return (isinstance(v, (int, float)) and not isinstance(v, bool)
                and v == pinned)
    checks, ev = [], {"raw_timestamps": dict(ts),
                      "rto_threshold_seconds": rto_threshold,
                      "rpo_threshold_seconds": rpo_threshold,
                      "rto_download_to_smoke_seconds": None,
                      "rpo_seconds": None,
                      "adjacent_backup_interval_seconds": None,
                      "key_wait_seconds": None,
                      "rto_incl_key_wait_seconds": None}
    need = ("backup_created_at", "prev_backup_created_at", "drill_start",
            "download_start", "smoke_complete")
    allowed_keys = set(need) | {"object_created_at", "key_wait_seconds",
                                "key_wait_start", "key_wait_end"}
    parsed = {k: _parse_ts(ts.get(k)) for k in need}
    bad = [k for k in need if parsed[k] is None]
    if not set(ts) <= allowed_keys:
        bad.append("<unknown_keys>")
    if not _threshold_ok(rto_threshold, RTO_THRESHOLD_SECONDS):
        bad.append("<rto_threshold>")
    if not _threshold_ok(rpo_threshold, RPO_THRESHOLD_SECONDS):
        bad.append("<rpo_threshold>")
    # B1: every declared key-wait raw form must be valid and agree;
    # a garbage form beside a valid one is not silently ignored.
    kw_forms = []
    if ts.get("key_wait_seconds") is not None:
        kw = ts["key_wait_seconds"]
        if isinstance(kw, (int, float)) and not isinstance(kw, bool) \
                and kw == kw and abs(kw) != float("inf") and kw >= 0:
            kw_forms.append(float(kw))
        else:
            bad.append("<key_wait_seconds>")
    if ts.get("key_wait_start") is not None \
            or ts.get("key_wait_end") is not None:
        kw_start, kw_end = _parse_ts(ts.get("key_wait_start")), \
            _parse_ts(ts.get("key_wait_end"))
        if kw_start is not None and kw_end is not None \
                and kw_end >= kw_start:
            kw_forms.append((kw_end - kw_start).total_seconds())
        else:
            bad.append("<key_wait_interval>")
    if len(kw_forms) > 1 and kw_forms[0] != kw_forms[1]:
        bad.append("<key_wait_forms_disagree>")
    checks.append(_check("timing_timestamps_present", not bad,
                         f"missing/unparseable: {bad}" if bad else "raw timestamps recorded"))
    if bad:
        return _verdict(checks, ev)
    rto = (parsed["smoke_complete"] - parsed["download_start"]).total_seconds()
    rpo = (parsed["drill_start"] - parsed["backup_created_at"]).total_seconds()
    gap = (parsed["backup_created_at"] - parsed["prev_backup_created_at"]).total_seconds()
    key_wait = kw_forms[0] if kw_forms else None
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
    checks.append(_check("rto_incl_key_wait_threshold",
                         key_wait is not None
                         and 0 <= rto + key_wait <= rto_threshold,
                         f"incl. key wait "
                         f"{(rto + key_wait) if key_wait is not None else None}s "
                         f"vs <={rto_threshold}s"))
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
    manifest = manifest if isinstance(manifest, dict) else {}
    runtime = runtime if isinstance(runtime, dict) else {}
    checks, ev = [], {"manifest_hub_image": manifest.get("hub_image"),
                      "runtime_hub_image": runtime.get("hub_image"),
                      "manifest_schema_version": manifest.get("schema_version"),
                      "schema_before": runtime.get("schema_version_before"),
                      "schema_after": runtime.get("schema_version_after"),
                      "migration_executed": runtime.get("migration_executed")}
    checks.append(_check("hub_image_aligned",
                         isinstance(manifest.get("hub_image"), str)
                         and bool(manifest["hub_image"].strip())
                         and manifest.get("hub_image") == runtime.get("hub_image"),
                         f"manifest={manifest.get('hub_image')} runtime={runtime.get('hub_image')}"))
    checks.append(_check("migration_declared", isinstance(runtime.get("migration_executed"), bool),
                         "migration_executed must be explicit true/false"))
    checks.append(_check("schema_aligned_after",
                         _is_strict_int(manifest.get("schema_version"), minimum=1)
                         and _is_strict_int(runtime.get("schema_version_after"), minimum=1)
                         and runtime.get("schema_version_after") == manifest.get("schema_version"),
                         f"manifest schema={manifest.get('schema_version')} "
                         f"after={runtime.get('schema_version_after')}"))
    before, after = runtime.get("schema_version_before"), runtime.get("schema_version_after")
    # B4: schema_before typed at section layer, same as schema_after;
    # garbage/bool/float must FAIL here, not only downstream.
    checks.append(_check("schema_before_typed",
                         before is None
                         or _is_strict_int(before, minimum=1),
                         f"schema_before={before!r} must be strict int >= 1 or None"))
    if _is_strict_int(before, minimum=1) \
            and _is_strict_int(after, minimum=1) and before != after:
        checks.append(_check("schema_change_explained", runtime.get("migration_executed") is True,
                             "schema changed but migration_executed is not true"))
    return _verdict(checks, ev)


def verify_cleanup(scan):
    """C5: residue scan verdict. Unscanned != clean."""
    scan = scan if isinstance(scan, dict) else {}
    checks, ev = [], {}
    for key in ("containers", "volumes", "temp_dirs", "networks"):
        v = scan.get(key)
        ev[key] = v
        checks.append(_check(f"cleanup_{key}", isinstance(v, list) and not v,
                             f"residual {key}: {v}" if v else
                             ("not scanned" if not isinstance(v, list) else f"no residual {key}")))
    checks.append(_check("cleanup_scanned_at",
                         _parse_ts(scan.get("scanned_at")) is not None,
                         "parseable scan timestamp required"))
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
        _check("manifest_hash_archived", is_sha256(archived_sha256),
               "archived manifest sha256 (separate route) required"),
        _check("manifest_hash_matches",
               is_sha256(computed_sha256) and computed_sha256 == archived_sha256,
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
    steps = steps if isinstance(steps, dict) else {}
    declarations = declarations if isinstance(declarations, dict) else {}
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
    if set(declarations) != {"account_type", "agent_type",
                             "real_password_used",
                             "external_dependencies"}:
        ext = None  # unknown declaration keys: fail closed
    checks.append(_check("smoke_external_deps_declared",
                         isinstance(ext, list)
                         and all(isinstance(d, dict)
                                 and set(d) == {"name", "mode"}
                                 and isinstance(d.get("name"), str)
                                 and bool(d["name"].strip())
                                 and d.get("mode") in ("mocked", "not_required")
                                 for d in ext),
                         "external deps must be [] or [{name, mode: mocked|not_required}]"))
    return _verdict(checks, ev)


def _evidence_sane(name, ev):
    """Typed sanity for PASS evidence (B1): required keys alone are
    not enough -- values must be the shapes the verifier emits, in
    range, and internally consistent (recomputable from raw fields).
    Evidence a verifier could never emit must not aggregate PASS."""
    def non_empty_str(v):
        return isinstance(v, str) and bool(v.strip())
    def num(v):
        return (isinstance(v, (int, float)) and not isinstance(v, bool)
                and v == v and abs(v) != float("inf"))
    def id_ok(v):
        return _is_strict_int(v) or non_empty_str(v)
    if name == "manifest":
        return (non_empty_str(ev["backup_object"])
                and isinstance(ev["backup_created_at"], str)
                and _parse_ts(ev["backup_created_at"]) is not None
                and is_sha256(ev["object_sha256"])
                and _is_strict_int(ev["file_count"], minimum=1)
                and isinstance(ev["core_table_counts"], dict)
                and set(ev["core_table_counts"]) == set(CORE_TABLES)
                and all(_is_count(ev["core_table_counts"][t])
                        for t in CORE_TABLES)
                and _is_count(ev["shared_files_count"]))
    if name == "sample":
        sampled = ev["sampled_ids"]
        return ((isinstance(ev["seed"], (int, str))
                 and not isinstance(ev["seed"], bool)
                 and (not isinstance(ev["seed"], str)
                      or bool(ev["seed"].strip())))
                and _strict_equal(ev["fields"], list(SAMPLE_FIELDS))
                and _is_strict_int(ev["sample_size"])
                and ev["sample_size"] == SAMPLE_SIZE
                and _is_strict_int(ev["population"], minimum=1)
                and non_empty_str(ev["population_note"])
                and isinstance(sampled, list)
                and all(id_ok(v) for v in sampled)
                and len(sampled) == min(SAMPLE_SIZE, ev["population"])
                and len({(type(v).__name__, v) for v in sampled})
                == len(sampled)
                and _is_strict_int(ev["diff_count"])
                and ev["diff_count"] == 0 and ev["diffs"] == [])
    if name == "secrets":
        return (_is_count(ev["secrets_metadata_rows"])
                and ev["vault_decrypt"]
                == f"{ev['secrets_metadata_rows']}/{ev['secrets_metadata_rows']}")
    if name == "production_zero":
        base = ev["baseline"]
        return (isinstance(base, dict)
                and set(base) == {"max_id", "captured_at"}
                and _is_count(base["max_id"])
                and _parse_ts(base["captured_at"]) is not None
                and ev["drill_source"] == DRILL_SOURCE
                and isinstance(ev["known_non_drill_sources"], list)
                and all(isinstance(x, str) and x.strip() == x and x
                        for x in ev["known_non_drill_sources"])
                and len(set(ev["known_non_drill_sources"]))
                == len(ev["known_non_drill_sources"])
                and DRILL_SOURCE not in ev["known_non_drill_sources"]
                and _is_strict_int(ev["drill_new_count"])
                and ev["drill_new_count"] == 0 and ev["drill_new_ids"] == []
                and isinstance(ev["non_drill_new_by_source"], dict)
                and all(k in ev["known_non_drill_sources"]
                        and _is_strict_int(v, minimum=1)
                        for k, v in ev["non_drill_new_by_source"].items())
                and _is_strict_int(ev["non_drill_new_count"])
                and ev["non_drill_new_count"]
                == sum(ev["non_drill_new_by_source"].values())
                and ev["unattributed_new_ids"] == [])
    if name == "timing":
        raw = ev["raw_timestamps"]
        if not (isinstance(raw, dict)
                and {"backup_created_at", "prev_backup_created_at",
                     "drill_start", "download_start", "smoke_complete",
                     "object_created_at"} <= set(raw)
                and set(raw) <= {"backup_created_at",
                                 "prev_backup_created_at", "drill_start",
                                 "download_start", "smoke_complete",
                                 "object_created_at", "key_wait_seconds",
                                 "key_wait_start", "key_wait_end"}
                # B1: thresholds pinned to verifier constants.
                and num(ev["rto_threshold_seconds"])
                and ev["rto_threshold_seconds"] == RTO_THRESHOLD_SECONDS
                and num(ev["rpo_threshold_seconds"])
                and ev["rpo_threshold_seconds"] == RPO_THRESHOLD_SECONDS
                and num(ev["rto_download_to_smoke_seconds"])
                and num(ev["rpo_seconds"])
                and num(ev["adjacent_backup_interval_seconds"])
                and num(ev["key_wait_seconds"])
                and num(ev["rto_incl_key_wait_seconds"])):
            return False
        # B1: parse raw timestamps and recompute every derived value;
        # garbage raw values or inconsistent/negative seconds FAIL.
        parsed = {k: _parse_ts(raw.get(k)) for k in (
            "backup_created_at", "prev_backup_created_at", "drill_start",
            "download_start", "smoke_complete", "object_created_at")}
        if any(v is None for v in parsed.values()):
            return False
        kw_forms = []
        if raw.get("key_wait_seconds") is not None:
            if not num(raw["key_wait_seconds"]) \
                    or raw["key_wait_seconds"] < 0:
                return False
            kw_forms.append(float(raw["key_wait_seconds"]))
        if raw.get("key_wait_start") is not None \
                or raw.get("key_wait_end") is not None:
            kw_start = _parse_ts(raw.get("key_wait_start"))
            kw_end = _parse_ts(raw.get("key_wait_end"))
            if kw_start is None or kw_end is None or kw_end < kw_start:
                return False
            kw_forms.append((kw_end - kw_start).total_seconds())
        if not kw_forms or len(set(kw_forms)) != 1:
            return False
        rto = (parsed["smoke_complete"]
               - parsed["download_start"]).total_seconds()
        rpo = (parsed["drill_start"]
               - parsed["backup_created_at"]).total_seconds()
        gap = (parsed["backup_created_at"]
               - parsed["prev_backup_created_at"]).total_seconds()
        key_wait = kw_forms[0]
        return (ev["rto_download_to_smoke_seconds"] == rto
                and ev["rpo_seconds"] == rpo
                and ev["adjacent_backup_interval_seconds"] == gap
                and ev["key_wait_seconds"] == key_wait
                and ev["rto_incl_key_wait_seconds"] == rto + key_wait
                and 0 <= rto <= RTO_THRESHOLD_SECONDS
                and 0 <= rpo <= RPO_THRESHOLD_SECONDS
                and 0 < gap <= RPO_THRESHOLD_SECONDS
                and key_wait >= 0
                and rto + key_wait <= RTO_THRESHOLD_SECONDS
                and abs((parsed["object_created_at"]
                         - parsed["backup_created_at"]).total_seconds())
                <= 300)
    if name == "version":
        return (non_empty_str(ev["manifest_hub_image"])
                and ev["runtime_hub_image"] == ev["manifest_hub_image"]
                and _is_strict_int(ev["manifest_schema_version"], minimum=1)
                and _is_strict_int(ev["schema_after"], minimum=1)
                and ev["schema_after"] == ev["manifest_schema_version"]
                and (ev["schema_before"] is None
                     or _is_strict_int(ev["schema_before"], minimum=1))
                and isinstance(ev["migration_executed"], bool)
                and (ev["schema_before"] is None
                     or ev["schema_before"] == ev["schema_after"]
                     or ev["migration_executed"] is True))
    if name == "cleanup":
        return (all(ev[k] == [] for k in
                    ("containers", "volumes", "temp_dirs", "networks"))
                and _parse_ts(ev["scanned_at"]) is not None)
    if name == "manifest_trust":
        annotation = ("same-source: checksum detects corruption only, "
                      "not tampering" if ev["same_source"] is True else
                      "manifest hash archived via separate route "
                      "and compared" if ev["same_source"] is False
                      else None)
        return (is_sha256(ev["manifest_sha256"])
                and ev["archived_manifest_sha256"] == ev["manifest_sha256"]
                and isinstance(ev["same_source"], bool)
                and ev["trust_annotation"] == annotation)
    if name == "smoke":
        decl = ev["declarations"]
        return (isinstance(ev["steps"], dict)
                and set(ev["steps"]) == set(SMOKE_STEPS)
                and all(v is True or v == "PASS"
                        for v in ev["steps"].values())
                and isinstance(decl, dict)
                and set(decl) == {"account_type", "agent_type",
                                  "real_password_used",
                                  "external_dependencies"}
                and decl.get("account_type") == "isolated_test"
                and decl.get("agent_type") == "isolated_test"
                and decl.get("real_password_used") is False
                and isinstance(decl.get("external_dependencies"), list)
                and all(isinstance(d, dict)
                        and set(d) == {"name", "mode"}
                        and non_empty_str(d.get("name"))
                        and d.get("mode") in ("mocked", "not_required")
                        for d in decl["external_dependencies"]))
    return False

def aggregate(verdicts):
    """Whole-drill verdict from section verdicts; also R-03 guard.

    B1 root fix: PASS requires exactly the registry sections, each
    with exactly an allowed verifier-emitted check-name set, no
    duplicate check names, status agreeing with its checks, exactly
    the section evidence-key allowlist, and typed-sane evidence.
    Honest FAIL/UNKNOWN sections (registry-subset check names, no
    duplicates) propagate their status. Anything fabricated,
    malformed, missing, extra or self-contradictory FAILs.
    """
    checks, ev = [], {}
    if not isinstance(verdicts, dict):
        verdicts = {}
    missing = sorted(set(SECTION_REGISTRY) - set(verdicts))
    extra = sorted(set(verdicts) - set(SECTION_REGISTRY))
    checks.append(_check(
        "required_sections", not missing and not extra,
        f"missing sections: {missing}; unknown sections: {extra}"
        if (missing or extra)
        else f"all {len(SECTION_REGISTRY)} required sections present"))
    for name in sorted(SECTION_REGISTRY):
        if name not in verdicts:
            continue
        spec = SECTION_REGISTRY[name]
        allowed_names = set().union(*spec["checks"]) \
            | _EARLY_FAIL_CHECKS.get(name, frozenset())
        v = verdicts[name]
        well_formed = isinstance(v, dict) \
            and set(v) == {"status", "checks", "evidence"} \
            and v.get("status") in _VERDICT_STATUSES \
            and isinstance(v.get("checks"), list) and bool(v["checks"]) \
            and isinstance(v.get("evidence"), dict) \
            and all(isinstance(c, dict)
                    and set(c) == {"name", "status", "detail"}
                    and c.get("status") in _VERDICT_STATUSES
                    and isinstance(c.get("name"), str) and bool(c["name"])
                    and isinstance(c.get("detail"), str)
                    for c in v["checks"])
        if not well_formed:
            checks.append(_check(name, False, "malformed section verdict"))
            ev[name] = v["evidence"] if isinstance(v, dict) \
                and isinstance(v.get("evidence"), dict) else {}
            continue
        section_checks = v["checks"]
        names = [c["name"] for c in section_checks]
        derived = ("FAIL" if any(c["status"] == "FAIL" for c in section_checks)
                   else "UNKNOWN" if any(c["status"] == "UNKNOWN"
                                         for c in section_checks)
                   else "PASS")
        problems = []
        if len(names) != len(set(names)):
            problems.append("duplicate check names")
        if not set(names) <= allowed_names:
            problems.append(
                f"check names not in verifier registry: "
                f"{sorted(set(names) - allowed_names)}")
        if v["status"] != derived:
            problems.append(
                f"status {v['status']} contradicts checks ({derived})")
        if derived == "PASS":
            if frozenset(names) not in spec["checks"]:
                problems.append(
                    "PASS check-name set is not a verifier-emitted set: "
                    f"{sorted(names)}")
            if set(v["evidence"]) != set(spec["evidence"]):
                problems.append(
                    "evidence keys != allowlist: "
                    f"missing={sorted(set(spec['evidence']) - set(v['evidence']))} "
                    f"extra={sorted(set(v['evidence']) - set(spec['evidence']))}")
            elif not _evidence_sane(name, v["evidence"]):
                problems.append("evidence values fail typed sanity")
        passed = sum(1 for c in section_checks if c["status"] == "PASS")
        if problems:
            checks.append(_check(
                name, False,
                f"{passed}/{len(section_checks)} checks PASS; "
                + "; ".join(problems)))
        elif derived in ("FAIL", "UNKNOWN"):
            checks.append({"name": name, "status": derived,
                           "detail": f"{passed}/{len(section_checks)} checks PASS"})
        else:
            checks.append(_check(
                name, True,
                f"{passed}/{len(section_checks)} checks PASS, "
                "registry check set + evidence allowlist verified"))
        ev[name] = v["evidence"]
    forbidden = find_forbidden_keys(ev)
    checks.append(_check("evidence_no_secret_values", not forbidden,
                         f"forbidden keys in evidence: {forbidden}" if forbidden
                         else "no secret/password/key fields in evidence"))
    return _verdict(checks, ev)
