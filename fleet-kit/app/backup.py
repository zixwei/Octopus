"""P1 #szsi4m: consistent SQLite backup, manifest, verify, restore
drill, retention. Design: cloud-slimming conforming v2-v2.5, P1.

- Backup uses the SQLite online backup API (never a bare file copy
  of a live WAL database).
- Manifest: {tables, counts, schema_version, created_at, sha256,
  integrity, fk, audit_verify}. A backup only counts as successful
  when sha256 + integrity_check + foreign_key_check + audit-chain
  verify + per-table counts all pass; a half-consistent backup is
  detected and refused at restore time.
- Retention 14 days: older backup+manifest are pruned with a
  delete-audit callback; expired backups cannot be restored.
- Restore drill: verify, restore into a temp DB, re-verify, run the
  G1 hooks (tombstone replay after the snapshot point, then session
  epoch bump so pre-restore sessions die), destroy the temp DB on
  success and on failure. The tombstone ledger itself is G1/other
  cards; this module takes the hooks.

Backup file + manifest are chmod 0600 (access control). Scheduling
and encryption-at-rest are split to card #c44bys, not claimed here.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

RETENTION = timedelta(days=14)
MANIFEST_SUFFIX = ".manifest.json"


def _now(now):
    return now or datetime.now(timezone.utc)


def _sha256_file(path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _audit_verify(conn) -> dict:
    """Recompute the observability hash chain inside this DB file.
    Same entry-hash formula as app.observability; duplicated here
    so verification works on a backup file without touching the
    live database the observability module is bound to."""
    exists = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' "
        "AND name='audit_log'").fetchone()
    if not exists:
        return {"ok": False, "reason": "audit_log_missing", "checked": 0}
    prev = "GENESIS"
    checked = 0
    rows = conn.execute(
        "SELECT seq, prev_hash, entry_hash, created_at, actor, action,"
        " target, detail FROM audit_log ORDER BY seq")
    for seq, prev_hash, entry_hash, created_at, actor, action, \
            target, detail in rows:
        if prev_hash != prev:
            return {"ok": False, "broken_at_seq": seq, "checked": checked}
        try:
            detail_obj = json.loads(detail) if isinstance(detail, str) \
                else (detail or {})
        except ValueError:
            return {"ok": False, "broken_at_seq": seq, "checked": checked}
        raw = "|".join([prev_hash, created_at, actor, action, target,
                        json.dumps(detail_obj, sort_keys=True)])
        if hashlib.sha256(raw.encode("utf-8")).hexdigest() != entry_hash:
            return {"ok": False, "broken_at_seq": seq, "checked": checked}
        prev = entry_hash
        checked += 1
    return {"ok": True, "checked": checked, "head_hash": prev}


def _inspect(path) -> dict:
    """Read-only inspection: tables, counts, schema version,
    integrity, FK, audit. Raises sqlite3.Error on a corrupt file."""
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        tables = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        counts = {}
        for table in tables:
            counts[table] = conn.execute(
                f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
        schema_version = conn.execute("PRAGMA user_version").fetchone()[0]
        integrity_rows = [r[0] for r in
                          conn.execute("PRAGMA integrity_check")]
        fk_rows = conn.execute("PRAGMA foreign_key_check").fetchall()
        return {
            "tables": tables,
            "counts": counts,
            "schema_version": schema_version,
            "integrity": integrity_rows == ["ok"],
            "fk": len(fk_rows) == 0,
            "audit_verify": _audit_verify(conn),
        }
    finally:
        conn.close()


def manifest_path(backup_path) -> Path:
    return Path(str(backup_path) + MANIFEST_SUFFIX)


def create_backup(src_path, dest_path, *, now=None) -> dict:
    """Online-backup src to dest, write manifest, verify the result.
    Raises RuntimeError if the produced backup does not verify."""
    now = _now(now)
    dest_path = Path(dest_path)
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    src = sqlite3.connect(f"file:{src_path}?mode=ro", uri=True)
    try:
        dest = sqlite3.connect(str(dest_path))
        try:
            src.backup(dest)
        finally:
            dest.close()
    finally:
        src.close()
    info = _inspect(dest_path)
    manifest = {
        "tables": info["tables"],
        "counts": info["counts"],
        "schema_version": info["schema_version"],
        "created_at": now.isoformat(),
        "sha256": _sha256_file(dest_path),
        "integrity": info["integrity"],
        "fk": info["fk"],
        "audit_verify": info["audit_verify"],
    }
    manifest_path(dest_path).write_text(
        json.dumps(manifest, sort_keys=True), encoding="utf-8")
    # Access control: backup + manifest owner-only (0600). Best
    # effort on platforms without POSIX modes; the pin asserts the
    # mode on POSIX.
    for protected in (dest_path, manifest_path(dest_path)):
        with contextlib.suppress(OSError):
            os.chmod(protected, 0o600)
    result = verify_backup(dest_path, now=now)
    if not result["ok"]:
        raise RuntimeError(
            f"backup failed verification: {result['failures']}")
    return manifest


def _load_manifest(backup_path, manifest=None) -> dict | None:
    if manifest is not None:
        return manifest
    try:
        return json.loads(manifest_path(backup_path).read_text(
            encoding="utf-8"))
    except (OSError, ValueError):
        return None


def is_expired(manifest: dict, now=None) -> bool:
    try:
        created = datetime.fromisoformat(manifest["created_at"])
    except (KeyError, TypeError, ValueError):
        return True
    if created.tzinfo is None:
        created = created.replace(tzinfo=timezone.utc)
    return _now(now) - created > RETENTION


def verify_backup(backup_path, *, manifest=None, now=None,
                  check_expiry=False) -> dict:
    """All legs must pass: manifest present, sha256 matches file,
    integrity/FK/audit pass on the file itself, tables/counts/
    schema_version match the manifest. Any failure (including a
    half-consistent/truncated file) is reported, never waved."""
    failures = []
    manifest = _load_manifest(backup_path, manifest)
    if manifest is None:
        return {"ok": False, "failures": ["manifest_missing"]}
    if check_expiry and is_expired(manifest, now):
        failures.append("backup_expired")
    if not os.path.exists(backup_path):
        return {"ok": False, "failures": failures + ["backup_missing"]}
    if _sha256_file(backup_path) != manifest.get("sha256"):
        failures.append("sha256_mismatch")
    try:
        info = _inspect(backup_path)
    except sqlite3.Error:
        return {"ok": False,
                "failures": failures + ["unreadable_or_corrupt"]}
    if not info["integrity"]:
        failures.append("integrity_check_failed")
    if not info["fk"]:
        failures.append("foreign_key_check_failed")
    if not info["audit_verify"].get("ok"):
        failures.append("audit_verify_failed")
    if info["tables"] != manifest.get("tables"):
        failures.append("tables_mismatch")
    if info["counts"] != manifest.get("counts"):
        failures.append("counts_mismatch")
    if info["schema_version"] != manifest.get("schema_version"):
        failures.append("schema_version_mismatch")
    # The manifest's own recorded legs must also have passed; a
    # manifest that recorded a failed leg is not a good backup
    # even if the file later looks fine.
    if manifest.get("integrity") is not True:
        failures.append("manifest_integrity_not_ok")
    if manifest.get("fk") is not True:
        failures.append("manifest_fk_not_ok")
    if not (manifest.get("audit_verify") or {}).get("ok"):
        failures.append("manifest_audit_verify_not_ok")
    return {"ok": not failures, "failures": failures,
            "manifest": manifest, "info": info}


@contextlib.contextmanager
def restored_temp_db(backup_path, *, now=None, tombstone_replay=None,
                     epoch_bump=None, report=None):
    """Verify (incl. expiry), copy to a temp DB, re-verify, run G1
    hooks in order (tombstone replay, then session epoch bump),
    yield the temp path, destroy it on exit either way.

    If `report` (a dict) is given it is populated with the restore
    diff report: manifest vs restored tables/counts, whether they
    match, any per-table count diffs, and which G1 hooks ran. The
    epoch-bump hook is what invalidates pre-restore sessions (401);
    the session store itself is P2 #q4hrx1, this module guarantees
    the hook runs, in order, before the restored DB is handed out."""
    result = verify_backup(backup_path, now=now, check_expiry=True)
    if not result["ok"]:
        raise RuntimeError(
            f"restore refused: {result['failures']}")
    fd, tmp = tempfile.mkstemp(prefix="octopus-restore-", suffix=".db")
    os.close(fd)
    try:
        shutil.copyfile(backup_path, tmp)
        check = verify_backup(tmp, manifest=result["manifest"], now=now)
        if not check["ok"]:
            raise RuntimeError(
                f"restored temp db failed verification: "
                f"{check['failures']}")
        if tombstone_replay is not None:
            tombstone_replay(tmp)
        if epoch_bump is not None:
            epoch_bump(tmp)
        if report is not None:
            manifest = result["manifest"]
            restored_counts = check["info"]["counts"]
            diffs = {
                table: {"manifest": manifest["counts"].get(table),
                        "restored": restored_counts.get(table)}
                for table in sorted(set(manifest["counts"])
                                    | set(restored_counts))
                if manifest["counts"].get(table)
                != restored_counts.get(table)
            }
            report.update({
                "tables": check["info"]["tables"],
                "manifest_counts": dict(manifest["counts"]),
                "restored_counts": dict(restored_counts),
                "counts_match": not diffs,
                "count_diffs": diffs,
                "schema_version": check["info"]["schema_version"],
                "tombstone_replay_run": tombstone_replay is not None,
                "epoch_bump_run": epoch_bump is not None,
            })
        yield tmp
    finally:
        for suffix in ("", "-wal", "-shm", "-journal"):
            with contextlib.suppress(OSError):
                os.unlink(tmp + suffix)


def _prune_audit(audit_cb, event) -> None:
    if audit_cb is not None:
        audit_cb(event)


def prune_expired_backups(directory, *, now=None, audit_cb=None) -> dict:
    """Delete backup+manifest older than retention (age > 14d, so
    day 15 goes, day 14 stays), auditing each deletion. Unexpired
    and unparseable entries are left alone and reported."""
    now = _now(now)
    deleted, kept, skipped = [], [], []
    audit_failed, prune_failed = [], []
    for entry in sorted(Path(directory).glob("*.db")):
        manifest = _load_manifest(entry)
        if manifest is None:
            skipped.append(entry.name)
            continue
        if not is_expired(manifest, now):
            kept.append(entry.name)
            continue
        # Audit BEFORE unlink (B-AUDIT-FAILOPEN): if the audit write
        # raises, the backup+manifest stay on disk, the name is
        # reported in skipped/audit_failed, and the remaining expired
        # backups are still processed.
        try:
            _prune_audit(audit_cb, {"action": "backup.pruned",
                                    "backup": entry.name,
                                    "created_at": manifest.get("created_at")})
        except Exception:
            skipped.append(entry.name)
            audit_failed.append(entry.name)
            continue
        try:
            entry.unlink()
        except OSError:
            # Audited but not deleted: report, never claim deleted.
            skipped.append(entry.name)
            prune_failed.append(entry.name)
            continue
        try:
            manifest_path(entry).unlink()
        except OSError:
            prune_failed.append(entry.name)
        deleted.append(entry.name)
    return {"deleted": deleted, "kept": kept, "skipped": skipped,
            "audit_failed": audit_failed, "prune_failed": prune_failed}
