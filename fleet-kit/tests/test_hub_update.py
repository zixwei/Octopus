"""hub_update.sh upgrade guards (F1 backup+gate, F2 compose env
passthrough, F3 local-diff backup).

The shell script is exercised end to end with stub git/docker/curl
on PATH (no Docker daemon needed), and the two embedded container
python snippets (backup + gate) are extracted from the script and
run for real against a temp Hub data dir, so a broken snippet fails
here instead of on the deployment host. All secret values are fake.
"""
import io
import os
import re
import shutil
import stat
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

FLEET_KIT = Path(__file__).resolve().parent.parent
SCRIPT = FLEET_KIT / "scripts" / "hub_update.sh"
COMPOSE = FLEET_KIT / "docker-compose.yml"
FAKE_SECRET = "fake-gate-secret-value-0123456789"
GATE_KEY = "fake-gate-api-key-0123456789"
FAKE_HEAD = "0123456789abcdef0123456789abcdef01234567"
OTHER_HEAD = "fedcba9876543210fedcba9876543210fedcba98"

GIT_STUB = """#!/usr/bin/env python3
import os, sys
args = sys.argv[1:]
with open(os.environ["STUB_LOG"], "a") as f:
    f.write("git " + " ".join(args) + "\\n")
if "diff" in args:
    if os.environ.get("STUB_DIFF"):
        print("diff --git a/x b/x\\n+local change")
elif "status" in args:
    if os.environ.get("STUB_UNTRACKED"):
        print("?? untracked.txt")
elif "rev-parse" in args:
    if "--short" in args:
        print("abc1234")
    else:
        print(os.environ.get(
            "STUB_HEAD",
            "0123456789abcdef0123456789abcdef01234567"))
elif "pull" in args and os.environ.get("STUB_PULL_FAIL"):
    sys.exit(1)
"""

DOCKER_STUB = """#!/usr/bin/env python3
import io, os, sys, tarfile
args = sys.argv[1:]
with open(os.environ["STUB_LOG"], "a") as f:
    f.write("docker " + " ".join(args)
            + " OCTOPUS_COMMIT="
            + os.environ.get("OCTOPUS_COMMIT", "<unset>") + "\\n")
joined = " ".join(args)
if "compose version" in joined:
    print("Docker Compose version v2.0.0")
elif "compose ps" in joined:
    if not os.environ.get("STUB_NO_CONTAINER"):
        print("cid123")
elif args and args[0] == "inspect":
    print("fleet-kit-api" if "Config.Image" in joined else "sha256:old")
elif "compose exec" in joined:
    script = sys.stdin.read()
    if "hub-backup" in script:
        with open(os.environ["STUB_LOG"], "a") as f:
            f.write("exec-backup\\n")
        if os.environ.get("STUB_BACKUP_FAIL"):
            sys.exit(1)
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as tar:
            for name, data in (("data/fleet.db", b"fake-db"),
                               ("data/secret-master.key", b"fake-key")):
                info = tarfile.TarInfo(name)
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
        sys.stdout.buffer.write(buf.getvalue())
    elif "hub-gate" in script:
        with open(os.environ["STUB_LOG"], "a") as f:
            f.write("exec-gate\\n")
        if os.environ.get("STUB_GATE_FAIL"):
            print("hub-gate: db quick_check=broken", file=sys.stderr)
            sys.exit(1)
        print("hub-gate: db=ok agents=2 vault=decrypt-ok secrets=1")
"""

CURL_STUB = """#!/usr/bin/env python3
import os, sys
args = sys.argv[1:]
with open(os.environ["STUB_LOG"], "a") as f:
    f.write("curl " + " ".join(args) + "\\n")
url = args[-1]
if url.endswith("/health"):
    if os.environ.get("STUB_HEALTH_FAIL"):
        sys.exit(22)
    commit = os.environ.get(
        "STUB_HEALTH_COMMIT",
        "0123456789abcdef0123456789abcdef01234567")
    print('{"status": "ok", "commit": "' + commit + '"}')
if url.endswith("/agents"):
    has_key = "-K" in args and "X-API-Key" in sys.stdin.read()
    if os.environ.get("STUB_AUTH_OPEN"):
        print("200", end="")
    elif has_key:
        print("401" if os.environ.get("STUB_GATE_KEY_BAD") else "200",
              end="")
    else:
        print("401", end="")
"""

SLEEP_STUB = "#!/bin/sh\nexit 0\n"

MV_STUB = """#!/bin/sh
if [ -n "$STUB_MV_FAIL" ]; then echo "mv: stub failure" >&2; exit 1; fi
exec /bin/mv "$@"
"""

CHMOD_STUB = """#!/bin/sh
if [ -n "$STUB_CHMOD_FAIL" ]; then echo "chmod: stub failure" >&2; exit 1; fi
exec /bin/chmod "$@"
"""


@pytest.fixture()
def harness(tmp_path):
    repo = tmp_path / "repo"
    (repo / "fleet-kit" / "scripts").mkdir(parents=True)
    shutil.copy(SCRIPT, repo / "fleet-kit" / "scripts" / "hub_update.sh")
    (repo / "fleet-kit" / "docker-compose.yml").write_text(
        'services:\n  api:\n    ports:\n      - "8000:8000"\n')
    stubbin = tmp_path / "stubbin"
    stubbin.mkdir()
    for name, body in (("git", GIT_STUB), ("docker", DOCKER_STUB),
                       ("curl", CURL_STUB), ("sleep", SLEEP_STUB),
                       ("mv", MV_STUB), ("chmod", CHMOD_STUB)):
        path = stubbin / name
        path.write_text(body)
        path.chmod(0o755)
    log = tmp_path / "stub.log"
    log.write_text("")
    backups = tmp_path / "backups"

    def run(*argv, **extra_env):
        env = {
            "PATH": f"{stubbin}:/usr/bin:/bin",
            "OCTOPUS_REPO": str(repo),
            "HUB_BACKUP_DIR": str(backups),
            "STUB_LOG": str(log),
            "HOME": str(tmp_path),
        }
        env.update(extra_env)
        proc = subprocess.run(
            ["bash", str(repo / "fleet-kit" / "scripts" / "hub_update.sh"),
             *argv],
            env=env, stdin=subprocess.DEVNULL,
            capture_output=True, text=True, timeout=60)
        return proc, log.read_text()

    run.repo = repo
    run.tmp_path = tmp_path
    return run, backups


def test_happy_path_backups_gate_and_order(harness):
    run, backups = harness
    proc, log = run(STUB_DIFF="1", STUB_UNTRACKED="1",
                    HUB_GATE_API_KEY=GATE_KEY)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    # Order: diff backup before checkout, data backup after build and
    # before up, gate after up.
    lines = log.splitlines()
    def idx(needle):
        return next(i for i, line in enumerate(lines) if needle in line)
    assert idx("diff --binary HEAD") < idx("git checkout")
    assert idx("compose build") < idx("exec-backup") < idx("compose up")
    assert idx("compose up") < idx("exec-gate")
    # Artifacts: patch + tar + sha256, tight permissions.
    assert stat.S_IMODE(backups.stat().st_mode) == 0o700
    patches = list(backups.glob("local-diff-*.patch"))
    assert len(patches) == 1
    assert "local change" in patches[0].read_text()
    assert stat.S_IMODE(patches[0].stat().st_mode) == 0o600
    tars = list(backups.glob("hub-data-*.tar.gz"))
    assert len(tars) == 1
    assert stat.S_IMODE(tars[0].stat().st_mode) == 0o600
    with tarfile.open(tars[0], "r:gz") as tar:
        assert "data/fleet.db" in tar.getnames()
        assert "data/secret-master.key" in tar.getnames()
    assert list(backups.glob("hub-data-*.tar.gz.sha256"))
    # Untracked files warned about, gate key never echoed anywhere.
    assert "untracked.txt" in proc.stderr
    assert GATE_KEY not in proc.stdout + proc.stderr + log


def test_no_local_diff_no_patch(harness):
    run, backups = harness
    proc, _ = run()
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert not list(backups.glob("local-diff-*.patch"))
    assert list(backups.glob("hub-data-*.tar.gz"))


def test_backup_failure_aborts_before_up(harness):
    run, backups = harness
    proc, log = run(STUB_BACKUP_FAIL="1")
    assert proc.returncode != 0
    assert "compose up" not in log
    assert not list(backups.glob("hub-data-*.tar.gz"))
    assert "备份失败" in proc.stderr


def test_gate_failure_rolls_back(harness):
    run, _ = harness
    proc, log = run(STUB_GATE_FAIL="1")
    assert proc.returncode != 0
    lines = log.splitlines()
    gate_at = next(i for i, l in enumerate(lines) if "exec-gate" in l)
    assert any("docker tag" in l for l in lines[gate_at:])
    assert sum("compose up" in l for l in lines) >= 2  # up + rollback up


def test_auth_open_gate_failure_rolls_back(harness):
    run, _ = harness
    proc, log = run(STUB_AUTH_OPEN="1")
    assert proc.returncode != 0
    assert "鉴权抽查失败" in proc.stderr
    assert "docker tag" in log


def test_no_container_aborts_unless_skip(harness):
    run, _ = harness
    proc, log = run(STUB_NO_CONTAINER="1")
    assert proc.returncode != 0
    assert "HUB_UPDATE_SKIP_BACKUP=1" in proc.stderr
    assert "compose up" not in log
    proc, log = run(STUB_NO_CONTAINER="1", HUB_UPDATE_SKIP_BACKUP="1")
    # Gate exec still runs against the stub; only the backup is skipped.
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "exec-backup" not in log


def test_dry_run_changes_nothing(harness):
    run, backups = harness
    proc, log = run("--dry-run")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert not backups.exists()
    assert log == ""
    assert "local-diff-" in proc.stdout
    assert "hub-data-" in proc.stdout
    assert "门禁" in proc.stdout
    assert "OCTOPUS_COMMIT" in proc.stdout
    assert "rev-parse HEAD" in proc.stdout


def test_compose_env_passthrough_defaults_empty():
    text = COMPOSE.read_text()
    for var in ("AI_FLEET_SECRET_MASTER_KEY",
                "AI_FLEET_SECRET_MASTER_KEY_FILE",
                "AI_FLEET_SECRET_MASTER_KEYS_OLD",
                "AI_FLEET_SECRET_MASTER_KEY_OLD",
                "AI_FLEET_FILES_DIR",
                "AI_FLEET_FLEET_LEAD_AGENT",
                "OCTOPUS_COMMIT"):
        assert f'{var}: "${{{var}:-}}"' in text, var
    # Volume name must not be pinned: renaming the project/dir mounts
    # a new empty volume, and the warning has to stay next to it.
    assert "fleet-data:" in text
    assert "name:" not in text.split("volumes:")[-1]
    assert "NEW EMPTY volume" in text
    # Lead mapping shape documented for operators (example only):
    # without the passthrough above, a rollout drops the host .env
    # lead value and lead void fail-closes.
    example = (FLEET_KIT / ".env.example").read_text()
    assert """AI_FLEET_FLEET_LEAD_AGENT='{"demo-tenant": "muse"}'""" in example


def test_empty_env_means_unset_for_vault_and_files(tmp_path, monkeypatch):
    """F2 safety: compose injects empty strings; the app must treat
    them as unset so existing /data behaviour is unchanged."""
    for var in ("AI_FLEET_SECRET_MASTER_KEY",
                "AI_FLEET_SECRET_MASTER_KEY_FILE",
                "AI_FLEET_SECRET_MASTER_KEYS_OLD",
                "AI_FLEET_FILES_DIR"):
        monkeypatch.setenv(var, "")
    import app.config as config
    from app import secret_vault, shared_files

    monkeypatch.setattr(config, "DATABASE_PATH", str(tmp_path / "fleet.db"))
    monkeypatch.setattr(config, "FILES_DIR", "")
    key = secret_vault.current_master_key()
    assert (tmp_path / "secret-master.key").is_file()
    assert secret_vault.current_master_key() == key
    assert secret_vault._old_master_keys() == []
    assert shared_files.files_root() == tmp_path / "shared-files"


def _embedded_snippet(marker):
    text = SCRIPT.read_text()
    for match in re.finditer(r"<<'PYEOF'\n(.*?)\nPYEOF", text, re.S):
        if marker in match.group(1):
            return match.group(1)
    raise AssertionError(f"snippet {marker} not found in hub_update.sh")


@pytest.fixture()
def hub_data_dir(tmp_path, monkeypatch):
    """A real Hub data dir: DB with one vault secret, master key file
    next to it, one shared file."""
    db_path = tmp_path / "fleet.db"
    for var in ("AI_FLEET_SECRET_MASTER_KEY",
                "AI_FLEET_SECRET_MASTER_KEY_FILE",
                "AI_FLEET_SECRET_MASTER_KEYS_OLD",
                "AI_FLEET_FILES_DIR"):
        monkeypatch.delenv(var, raising=False)
    import app.config as config
    from app import secret_vault
    from app import storage as db

    monkeypatch.setattr(config, "DATABASE_PATH", str(db_path))
    db.init_db()
    secret_vault.put_secret("tenant-a", "demo-key", FAKE_SECRET,
                            agent_ids=[])
    shared = tmp_path / "shared-files" / "tenant-a"
    shared.mkdir(parents=True)
    (shared / "note.txt").write_text("hello")
    env = dict(os.environ)
    env["AI_FLEET_DB"] = f"sqlite:///{db_path}"
    env["PYTHONPATH"] = str(FLEET_KIT)
    for var in ("AI_FLEET_SECRET_MASTER_KEY",
                "AI_FLEET_SECRET_MASTER_KEY_FILE",
                "AI_FLEET_SECRET_MASTER_KEYS_OLD",
                "AI_FLEET_FILES_DIR"):
        env.pop(var, None)
    return tmp_path, db_path, env


def test_embedded_backup_snippet_real(hub_data_dir):
    tmp_path, db_path, env = hub_data_dir
    proc = subprocess.run(
        [sys.executable, "-"],
        input=_embedded_snippet("hub-backup").encode(),
        env=env, capture_output=True, timeout=60)
    assert proc.returncode == 0, proc.stderr.decode()
    with tarfile.open(fileobj=io.BytesIO(proc.stdout), mode="r:gz") as tar:
        names = tar.getnames()
        assert "data/fleet.db" in names
        assert "data/secret-master.key" in names
        assert "data/shared-files/tenant-a/note.txt" in names
        assert not any(n.endswith(("-wal", "-shm")) for n in names)
        restored = tar.extractfile("data/fleet.db").read()
    # The snapshot is a readable DB and the temp dir was cleaned up.
    snap = tmp_path / "restored.db"
    snap.write_bytes(restored)
    import sqlite3
    conn = sqlite3.connect(f"file:{snap}?mode=ro", uri=True)
    assert conn.execute("PRAGMA quick_check(1)").fetchone()[0] == "ok"
    assert conn.execute("SELECT COUNT(*) FROM secrets").fetchone()[0] == 1
    conn.close()
    assert not (tmp_path / ".hub-backup-tmp").exists()
    assert FAKE_SECRET.encode() not in proc.stdout  # ciphertext only


def test_embedded_gate_snippet_real(hub_data_dir):
    _, _, env = hub_data_dir
    proc = subprocess.run(
        [sys.executable, "-"], input=_embedded_snippet("hub-gate"),
        env=env, capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "vault=decrypt-ok" in proc.stdout
    assert FAKE_SECRET not in proc.stdout + proc.stderr

    # Wrong master key: gate must fail, still without printing secrets.
    import base64
    bad_env = dict(env)
    bad_env["AI_FLEET_SECRET_MASTER_KEY"] = base64.urlsafe_b64encode(
        b"\x00" * 32).decode()
    proc = subprocess.run(
        [sys.executable, "-"], input=_embedded_snippet("hub-gate"),
        env=bad_env, capture_output=True, text=True, timeout=60)
    assert proc.returncode != 0
    assert FAKE_SECRET not in proc.stdout + proc.stderr


def test_backup_dir_under_file_aborts_no_worktree_tar(harness):
    """wuse F1: HUB_BACKUP_DIR under a regular file must fail closed,
    not drop the DB+master-key tar into the git worktree and upgrade."""
    run, _ = harness
    blocker = run.tmp_path / "blocker-file"
    blocker.write_text("not a dir")
    proc, log = run(STUB_DIFF="1",
                    HUB_BACKUP_DIR=str(blocker / "backups"))
    assert proc.returncode != 0
    assert "备份目录" in proc.stderr
    assert "compose up" not in log
    assert "git checkout" not in log
    assert not list(run.repo.rglob("hub-data-*.tar.gz"))
    assert not list(run.repo.rglob("local-diff-*.patch"))


def test_backup_dir_inside_repo_aborts(harness):
    run, _ = harness
    proc, log = run(HUB_BACKUP_DIR=str(run.repo / "backups-inside"))
    assert proc.returncode != 0
    assert "工作树内" in proc.stderr
    assert "compose up" not in log


def test_chmod_failure_aborts_before_up(harness):
    run, backups = harness
    proc, log = run(STUB_CHMOD_FAIL="1", STUB_DIFF="1")
    assert proc.returncode != 0
    assert "compose up" not in log
    assert not list(backups.glob("hub-data-*.tar.gz"))


def test_mv_failure_aborts_before_up(harness):
    """wuse F2: mv failure (diff patch, then data tar) must abort,
    never print 备份完成 and never compose up."""
    run, backups = harness
    proc, log = run(STUB_MV_FAIL="1", STUB_DIFF="1")
    assert proc.returncode != 0
    assert "compose up" not in log
    assert not list(backups.glob("local-diff-*.patch"))
    proc, log = run(STUB_MV_FAIL="1")
    assert proc.returncode != 0
    assert "备份落盘失败" in proc.stderr
    assert "备份完成" not in proc.stdout
    assert "compose up" not in log
    assert not list(backups.glob("hub-data-*.tar.gz"))


def test_gate_key_injection_rejected_early(harness):
    run, _ = harness
    proc, log = run(HUB_GATE_API_KEY='x"\noutput=/tmp/pwn')
    assert proc.returncode == 2
    assert "HUB_GATE_API_KEY" in proc.stderr
    assert log == ""


def test_whitespace_files_dir_means_unset(tmp_path):
    """wuse F3: AI_FLEET_FILES_DIR=" " must mean unset everywhere
    (config, files_root, backup snippet), not a relative " " dir
    that the backup silently skips."""
    env = dict(os.environ)
    env["PYTHONPATH"] = str(FLEET_KIT)
    env["AI_FLEET_DB"] = f"sqlite:///{tmp_path / 'fleet.db'}"
    env["AI_FLEET_FILES_DIR"] = "  \t "
    proc = subprocess.run(
        [sys.executable, "-c",
         "from app import config, shared_files;"
         "print(repr(config.FILES_DIR));"
         "print(shared_files.files_root())"],
        env=env, capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stderr
    lines = proc.stdout.splitlines()
    assert lines[0] == "''"
    assert lines[1].endswith("shared-files")
    env["AI_FLEET_FILES_DIR"] = f"  {tmp_path / 'ext-files'}  "
    proc = subprocess.run(
        [sys.executable, "-c",
         "from app import config; print(repr(config.FILES_DIR))"],
        env=env, capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == repr(str(tmp_path / "ext-files"))


def _run_backup_snippet(env, cwd=None):
    return subprocess.run(
        [sys.executable, "-"],
        input=_embedded_snippet("hub-backup").encode(),
        env=env, cwd=cwd, capture_output=True, timeout=60)


def _backup_members(proc):
    assert proc.returncode == 0, proc.stderr.decode()
    with tarfile.open(fileobj=io.BytesIO(proc.stdout),
                      mode="r:gz") as tar:
        members = {m.name.rstrip("/"): m for m in tar.getmembers()}
        contents = {
            name: tar.extractfile(m).read()
            for name, m in members.items() if m.isfile()}
    assert not any(m.issym() or m.islnk() for m in members.values())
    return members, contents


def _outside_dir(tmp_path):
    outside = tmp_path.parent / (tmp_path.name + "-outside")
    outside.mkdir(exist_ok=True)
    return outside


@pytest.mark.parametrize("absolute", [False, True])
def test_backup_symlinked_master_key_content_included(
        hub_data_dir, absolute):
    """wuse F4: secret-master.key symlinked outside /data must back
    up the key bytes, not a dangling link entry."""
    tmp_path, _, env = hub_data_dir
    key = tmp_path / "secret-master.key"
    key_bytes = key.read_bytes()
    outside_key = _outside_dir(tmp_path) / "master.key"
    outside_key.write_bytes(key_bytes)
    key.unlink()
    key.symlink_to(outside_key if absolute
                   else Path("..") / outside_key.parent.name
                   / "master.key")
    members, contents = _backup_members(_run_backup_snippet(env))
    assert members["data/secret-master.key"].isfile()
    assert contents["data/secret-master.key"] == key_bytes


def test_backup_symlinked_files_dir_content_included(hub_data_dir):
    """wuse F4: AI_FLEET_FILES_DIR symlinked outside /data must back
    up the files under external-files/, not a link entry."""
    tmp_path, _, env = hub_data_dir
    real_files = _outside_dir(tmp_path) / "real-files"
    (real_files / "tenant-a").mkdir(parents=True)
    (real_files / "tenant-a" / "note.txt").write_text("external")
    link = _outside_dir(tmp_path) / "files-link"
    link.symlink_to(real_files, target_is_directory=True)
    env = dict(env, AI_FLEET_FILES_DIR=str(link))
    members, contents = _backup_members(_run_backup_snippet(env))
    assert contents["external-files/tenant-a/note.txt"] == b"external"


def test_backup_symlinked_shared_files_content_included(hub_data_dir):
    """wuse F4: default shared-files symlinked outside /data must
    back up the content under data/shared-files/."""
    tmp_path, _, env = hub_data_dir
    real_shared = _outside_dir(tmp_path) / "real-shared"
    (real_shared / "tenant-a").mkdir(parents=True)
    (real_shared / "tenant-a" / "note.txt").write_text("shared-ext")
    shutil.rmtree(tmp_path / "shared-files")
    (tmp_path / "shared-files").symlink_to(
        real_shared, target_is_directory=True)
    members, contents = _backup_members(_run_backup_snippet(env))
    assert contents[
        "data/shared-files/tenant-a/note.txt"] == b"shared-ext"


def test_backup_inner_symlink_file_content_included(hub_data_dir):
    """wuse F4: a file symlink inside shared-files pointing outside
    must back up the target bytes (restore must not throw)."""
    tmp_path, _, env = hub_data_dir
    target = _outside_dir(tmp_path) / "linked.txt"
    target.write_text("linked-content")
    (tmp_path / "shared-files" / "tenant-a" / "link.txt").symlink_to(
        target)
    members, contents = _backup_members(_run_backup_snippet(env))
    assert contents[
        "data/shared-files/tenant-a/link.txt"] == b"linked-content"


def test_backup_broken_symlink_fails_closed(hub_data_dir):
    tmp_path, _, env = hub_data_dir
    (tmp_path / "shared-files" / "tenant-a" / "broken.txt").symlink_to(
        tmp_path / "does-not-exist")
    proc = _run_backup_snippet(env)
    assert proc.returncode != 0
    assert b"broken symlink" in proc.stderr


def test_backup_symlink_cycle_fails_closed(hub_data_dir):
    tmp_path, _, env = hub_data_dir
    (tmp_path / "shared-files" / "loop").symlink_to(
        tmp_path / "shared-files", target_is_directory=True)
    proc = _run_backup_snippet(env)
    assert proc.returncode != 0
    assert b"cycle" in proc.stderr


def test_backup_key_file_tilde_expanduser(hub_data_dir):
    """wuse M1: AI_FLEET_SECRET_MASTER_KEY_FILE="~/k.key" must be
    expanduser()ed like the app does, not abort the upgrade."""
    tmp_path, _, env = hub_data_dir
    home = _outside_dir(tmp_path) / "home"
    home.mkdir(exist_ok=True)
    (home / "k.key").write_bytes(b"tilde-key-bytes")
    env = dict(env, HOME=str(home),
               AI_FLEET_SECRET_MASTER_KEY_FILE="~/k.key")
    members, contents = _backup_members(_run_backup_snippet(env))
    assert contents["external/secret-master.key"] == b"tilde-key-bytes"


def test_backup_verify_rejects_link_and_empty_db(tmp_path):
    """Host-side product check: link entries and empty fleet.db
    must fail verification (F4/M2)."""
    snippet = _embedded_snippet("备份包缺")
    for label, build in (
            ("link", lambda tar: tar.addfile(
                _link_member("data/secret-master.key"))),
            ("empty-db", lambda tar: None)):
        archive = tmp_path / f"{label}.tar.gz"
        with tarfile.open(archive, "w:gz") as tar:
            db_info = tarfile.TarInfo("data/fleet.db")
            payload = b"" if label == "empty-db" else b"db-bytes"
            db_info.size = len(payload)
            tar.addfile(db_info, io.BytesIO(payload))
            build(tar)
        proc = subprocess.run(
            [sys.executable, "-", str(archive)],
            input=snippet.encode(), capture_output=True, timeout=60)
        assert proc.returncode != 0, label


@pytest.mark.parametrize("tilde", ["~/files", "~root/files"])
def test_backup_files_dir_tilde_is_literal_like_app(hub_data_dir, tilde):
    """wuse F5: the app never expanduser()s AI_FLEET_FILES_DIR, so
    "~/files" is a literal relative dir under the container
    WORKDIR. The backup snippet must archive that same literal
    dir, not $HOME/files (which silently backed up the wrong
    directory while the app's real files were missing)."""
    tmp_path, _, env = hub_data_dir
    work = _outside_dir(tmp_path) / "work"
    literal = work / tilde
    literal.mkdir(parents=True, exist_ok=True)
    (literal / "app.txt").write_text("app-real-files")
    home = _outside_dir(tmp_path) / "home"
    (home / "files").mkdir(parents=True, exist_ok=True)
    (home / "files" / "home.txt").write_text("wrong-dir")
    env = dict(env, HOME=str(home), AI_FLEET_FILES_DIR=tilde)
    members, contents = _backup_members(
        _run_backup_snippet(env, cwd=work))
    assert contents["external-files/app.txt"] == b"app-real-files"
    assert "external-files/home.txt" not in members


def test_backup_hardlinked_files_are_plain_copies(hub_data_dir):
    """wuse M3: two hard links to one inode must both back up as
    regular files with bytes, not an LNKTYPE entry the host-side
    check rejects (which blocked the whole upgrade)."""
    tmp_path, _, env = hub_data_dir
    tenant = tmp_path / "shared-files" / "tenant-a"
    (tenant / "orig.txt").write_text("hardlinked-bytes")
    os.link(tenant / "orig.txt", tenant / "copy.txt")
    members, contents = _backup_members(_run_backup_snippet(env))
    for name in ("orig.txt", "copy.txt"):
        member = members[f"data/shared-files/tenant-a/{name}"]
        assert member.isfile() and not member.islnk()
        assert contents[
            f"data/shared-files/tenant-a/{name}"] == b"hardlinked-bytes"


def test_backup_deep_tree_no_recursion_error(hub_data_dir):
    """wuse M5: a tree deeper than the interpreter recursion
    limit must still back up (iterative walk), not abort."""
    tmp_path, _, env = hub_data_dir
    depth = 1100
    deep = tmp_path / "shared-files" / "tenant-a"
    # Build iteratively: mkdir(parents=True) recurses per level in
    # pathlib and dies with RecursionError before the backup snippet
    # (the thing under test) ever runs.
    for _ in range(depth):
        deep = deep / "d"
        deep.mkdir()
    (deep / "leaf.txt").write_text("deep-leaf")
    try:
        members, contents = _backup_members(_run_backup_snippet(env))
    finally:
        (deep / "leaf.txt").unlink(missing_ok=True)
        node = deep
        for _ in range(depth):
            node.rmdir()
            node = node.parent
    leaf = "data/shared-files/tenant-a/" + "d/" * depth + "leaf.txt"
    assert contents[leaf] == b"deep-leaf"


def test_backup_verify_rejects_special_and_escaping_members(tmp_path):
    """wuse M4: host-side check whitelists regular files/dirs
    under data/, external/, external-files/ only; FIFO/device
    members and absolute/".."/foreign-prefix names are refused."""
    snippet = _embedded_snippet("备份包缺")

    def typed(name, type_):
        info = tarfile.TarInfo(name)
        info.type = type_
        return info

    def plain(name):
        info = tarfile.TarInfo(name)
        info.size = 1
        return info, io.BytesIO(b"x")

    cases = {
        "fifo": lambda tar: tar.addfile(
            typed("data/fifo", tarfile.FIFOTYPE)),
        "chrdev": lambda tar: tar.addfile(
            typed("data/dev", tarfile.CHRTYPE)),
        "hardlink": lambda tar: tar.addfile(
            typed("data/copy", tarfile.LNKTYPE)),
        "absolute": lambda tar: tar.addfile(*plain("/etc/passwd")),
        "dotdot": lambda tar: tar.addfile(*plain("data/../evil")),
        "foreign": lambda tar: tar.addfile(*plain("etc/passwd")),
    }
    for label, build in cases.items():
        archive = tmp_path / f"{label}.tar.gz"
        with tarfile.open(archive, "w:gz") as tar:
            db_info = tarfile.TarInfo("data/fleet.db")
            db_info.size = 8
            tar.addfile(db_info, io.BytesIO(b"db-bytes"))
            build(tar)
        proc = subprocess.run(
            [sys.executable, "-", str(archive)],
            input=snippet.encode(), capture_output=True, timeout=60)
        assert proc.returncode != 0, label


def _link_member(name):
    info = tarfile.TarInfo(name)
    info.type = tarfile.SYMTYPE
    info.linkname = "/elsewhere/secret-master.key"
    return info


def test_happy_path_injects_commit_before_up(harness):
    """OCTOPUS_COMMIT=HEAD exported after pull, before build/up,
    and /health reporting that commit passes the gate."""
    run, _ = harness
    proc, log = run()
    assert proc.returncode == 0, proc.stdout + proc.stderr
    lines = log.splitlines()
    def idx(needle):
        return next(i for i, line in enumerate(lines) if needle in line)
    assert idx("git pull") < idx("rev-parse HEAD")
    assert idx("rev-parse HEAD") < idx("compose build")
    assert idx("compose build") < idx("compose up")
    up_lines = [l for l in lines if "compose up" in l]
    assert up_lines and all(
        f"OCTOPUS_COMMIT={FAKE_HEAD}" in l for l in up_lines)
    assert FAKE_HEAD in proc.stdout


def test_health_commit_mismatch_rolls_back(harness):
    """/health answering with a different commit never proves the
    new HEAD: gate retries, then rolls back to the old image."""
    run, _ = harness
    proc, log = run(STUB_HEALTH_COMMIT=OTHER_HEAD)
    assert proc.returncode != 0
    assert "commit 不匹配" in proc.stderr
    assert "docker tag" in log
    assert sum("compose up" in l for l in log.splitlines()) >= 2


def test_rollback_clears_commit_injection(harness):
    """Rollback up must not carry the new HEAD: old image /health
    reports unknown instead of impersonating the new version."""
    run, _ = harness
    proc, log = run(STUB_GATE_FAIL="1")
    assert proc.returncode != 0
    up_lines = [l for l in log.splitlines() if "compose up" in l]
    assert len(up_lines) >= 2
    assert f"OCTOPUS_COMMIT={FAKE_HEAD}" in up_lines[0]
    assert up_lines[-1].endswith("OCTOPUS_COMMIT=")
    assert FAKE_HEAD not in up_lines[-1]


def test_invalid_head_aborts_before_build_up(harness):
    """rev-parse HEAD not 40-char hex aborts before build/up,
    old container untouched."""
    run, _ = harness
    proc, log = run(STUB_HEAD="abc1234")
    assert proc.returncode != 0
    assert "OCTOPUS_COMMIT" in proc.stderr
    assert "compose build" not in log
    assert "compose up" not in log
