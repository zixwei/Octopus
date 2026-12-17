"""embedded_hub.py: the Hub built into the Octopus Windows app.

The launcher sets process-wide environment and imports app.config, which
freezes its settings at import time, so the end-to-end tests run it as a
real subprocess (on any OS; CI runs them on Linux). The Windows-only parts
(icacls ACL, msvcrt lock, OpenProcess parent watch, the embedded runtime)
are covered by the build-windows smoke test, flutter-app/windows/hub_smoke.ps1.
"""
import json
import os
import socket
import sqlite3
import stat
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

fcntl = pytest.importorskip("fcntl", reason="POSIX variant; Windows runs hub_smoke.ps1")

import embedded_hub  # noqa: E402
import start_hub  # noqa: E402

FLEET_KIT = Path(__file__).resolve().parent.parent
LAUNCHER = FLEET_KIT / "embedded_hub.py"
CANARY_KEY = "canary-key-from-the-parent-environment-0000"


def _child_env() -> dict:
    """The test session's own Hub settings are dropped, then canaries are
    planted: the launcher must ignore every inherited AI_FLEET_* / FLEET_*."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("AI_FLEET_", "FLEET_"))}
    env["AI_FLEET_DB"] = "sqlite:///inherited-should-not-be-used.db"
    env["AI_FLEET_TENANT_SEND_AS"] = "{}"
    env["FLEET_API_KEY"] = CANARY_KEY
    return env


def _run(data_dir: Path, cwd: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(LAUNCHER), "--data-dir", str(data_dir), *args],
        env=_child_env(), cwd=cwd, capture_output=True, text=True, timeout=120,
    )


def _log(data_dir: Path) -> str:
    log = data_dir / "logs" / "hub.log"
    return log.read_text(encoding="utf-8") if log.exists() else ""


def _keys(data_dir: Path) -> dict:
    return start_hub._parse_env_file(data_dir / "hub-keys.env")


def _http(method: str, url: str, key: str | None = None, body: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    if key:
        req.add_header("X-API-Key", key)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=5) as resp:
        return resp.status, json.loads(resp.read())


def test_prepare_issues_private_keys_and_seeds_the_three_agents(tmp_path):
    data, cwd = tmp_path / "data", tmp_path / "cwd"
    cwd.mkdir()
    r = _run(data, cwd, "--prepare-only")
    assert r.returncode == 0, _log(data) + r.stderr

    keys = _keys(data)
    for name in embedded_hub.REQUIRED_KEY_VARS:
        assert keys.get(name), name
    assert keys["FLEET_API_KEY"] != CANARY_KEY  # fresh keys, not the parent's
    assert stat.S_IMODE((data / "hub-keys.env").stat().st_mode) == 0o600
    assert stat.S_IMODE(data.stat().st_mode) == 0o700

    # No key value is ever printed or logged.
    output = _log(data) + r.stdout + r.stderr
    for name, value in keys.items():
        if name.startswith("FLEET_"):
            assert value not in output, name

    # Database in the data directory, not the inherited AI_FLEET_DB.
    assert not (cwd / "inherited-should-not-be-used.db").exists()
    with sqlite3.connect(data / "fleet.db") as conn:
        rows = conn.execute("SELECT agent_id, tenant_id, status FROM agents").fetchall()
    assert sorted(rows) == [
        ("console", "demo-tenant", "Active"),
        ("orchestrator", "demo-tenant", "Active"),
        ("worker", "demo-tenant", "Active"),
    ]


def test_second_run_reuses_the_keys(tmp_path):
    data = tmp_path / "data"
    assert _run(data, tmp_path, "--prepare-only").returncode == 0
    first = (data / "hub-keys.env").read_bytes()
    assert _run(data, tmp_path, "--prepare-only").returncode == 0
    assert (data / "hub-keys.env").read_bytes() == first
    assert "using existing keys" in _log(data)


def test_incomplete_keys_file_is_refused_not_patched(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    (data / "hub-keys.env").write_text("export FLEET_API_KEY=abcdefghijklmnopqrstuvwxyz0123\n")
    r = _run(data, tmp_path, "--prepare-only")
    assert r.returncode != 0
    assert "incomplete" in _log(data) + r.stderr
    assert (data / "hub-keys.env").read_text() == "export FLEET_API_KEY=abcdefghijklmnopqrstuvwxyz0123\n"


def test_second_launcher_on_the_same_data_dir_starts_nothing(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    with open(data / "hub.lock", "a+b") as held:
        fcntl.flock(held.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        r = _run(data, tmp_path, "--prepare-only")
    assert r.returncode == embedded_hub.EXIT_ALREADY_RUNNING
    assert not (data / "hub-keys.env").exists()
    assert not (data / "fleet.db").exists()


def test_serves_on_a_free_port_when_preferred_is_taken_and_stops_on_stdin_eof(tmp_path):
    data = tmp_path / "data"
    blocker = socket.socket()
    blocker.bind(("127.0.0.1", 0))
    blocker.listen(1)
    taken = blocker.getsockname()[1]
    proc = subprocess.Popen(
        [sys.executable, str(LAUNCHER), "--data-dir", str(data), "--port", str(taken),
         "--parent-pid", str(os.getpid()), "--instance", "test-instance", "--stop-on-stdin-eof"],
        env=_child_env(), cwd=tmp_path, stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        port = None
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline and port is None:
            assert proc.poll() is None, _log(data)
            try:
                state = json.loads((data / "hub.json").read_text())
                if state["instance"] == "test-instance":
                    status, health = _http("GET", f"http://127.0.0.1:{state['port']}/health")
                    if status == 200 and health["status"] == "ok":
                        port = state["port"]
            except (OSError, ValueError):
                pass
            time.sleep(0.2)
        assert port is not None, _log(data)
        assert port != taken

        key = _keys(data)["FLEET_API_KEY"]
        base = f"http://127.0.0.1:{port}"
        _, agents = _http("GET", f"{base}/agents", key)
        assert sorted(a["agent_id"] for a in agents) == ["console", "orchestrator", "worker"]
        assert {a["status"] for a in agents} == {"Active"}
        # What the app does when the user creates a task (body sent as console).
        status, task = _http("POST", f"{base}/tasks", key,
                             {"agent_id": "worker", "title": "embedded hub smoke", "body": "hello"})
        assert status == 200 and task["task_id"]

        proc.stdin.close()
        assert proc.wait(timeout=20) == 0
        assert not (data / "hub.json").exists()
        assert key not in _log(data)
    finally:
        blocker.close()
        if proc.poll() is None:
            proc.kill()
            proc.wait()


def test_bind_loopback_prefers_the_requested_port():
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    free = probe.getsockname()[1]
    probe.close()
    sock = embedded_hub.bind_loopback(free)
    try:
        assert sock.getsockname() == ("127.0.0.1", free)
        other = embedded_hub.bind_loopback(free)  # now taken
        try:
            assert other.getsockname()[1] != free
        finally:
            other.close()
    finally:
        sock.close()


def test_apply_environment_replaces_inherited_settings(monkeypatch, tmp_path):
    fake = dict(os.environ)
    fake.update({"AI_FLEET_DB": "sqlite:///elsewhere.db", "AI_FLEET_EXTRA": "x", "FLEET_API_KEY": CANARY_KEY})
    monkeypatch.setattr(os, "environ", fake)
    values = {"FLEET_API_KEY": "plain", "AI_FLEET_API_KEY": "sha256:" + "0" * 64}
    embedded_hub.apply_environment(values, tmp_path, 8123, start_hub.SEND_AS_ALLOWLIST)
    assert fake["AI_FLEET_DB"] == "sqlite:///" + (tmp_path / "fleet.db").as_posix()
    assert fake["AI_FLEET_HOST"] == "127.0.0.1" and fake["AI_FLEET_PORT"] == "8123"
    assert fake["AI_FLEET_API_KEY"] == "sha256:" + "0" * 64
    assert json.loads(fake["AI_FLEET_TENANT_SEND_AS"]) == {"demo-tenant": ["console", "orchestrator", "worker"]}
    assert "AI_FLEET_EXTRA" not in fake
    assert "FLEET_API_KEY" not in fake  # plaintext client keys never reach the Hub env


def test_validate_data_dir_refuses_symlink_components(tmp_path):
    """F2: a planted link from Octopus/accounts down to the account
    hub dir must refuse startup instead of resolving into another
    account's directory."""
    root = tmp_path / "Octopus"
    a_hub = root / "accounts" / "acct-aaaaaaaaaaaaaaaa" / "hub"
    a_hub.mkdir(parents=True)
    (a_hub / "hub-keys.env").write_text("a-keys")
    b_dir = root / "accounts" / "acct-bbbbbbbbbbbbbbbb"
    b_dir.mkdir(parents=True)
    (b_dir / "hub").symlink_to(a_hub, target_is_directory=True)
    with pytest.raises(ValueError, match="link"):
        embedded_hub.validate_data_dir(str(b_dir / "hub"), str(root))
    # The launcher itself exits nonzero and writes nothing into A.
    r = _run(b_dir / "hub", tmp_path, "--prepare-only",
             "--expected-root", str(root))
    assert r.returncode == embedded_hub.EXIT_STARTUP_FAILURE
    assert (a_hub / "hub-keys.env").read_text() == "a-keys"
    assert not (a_hub / "fleet.db").exists()


def test_validate_data_dir_refuses_escape_and_accepts_clean(tmp_path):
    root = tmp_path / "Octopus"
    hub = root / "accounts" / "local" / "hub"
    hub.mkdir(parents=True)
    assert embedded_hub.validate_data_dir(str(hub), str(root)) == hub.resolve()
    with pytest.raises(ValueError, match="outside expected root"):
        embedded_hub.validate_data_dir(str(tmp_path / "elsewhere"), str(root))
    # accounts/ itself as a link escaping the root is refused too.
    root2 = tmp_path / "other" / "Octopus"
    root2.mkdir(parents=True)
    outside = tmp_path / "outside"
    (outside / "local" / "hub").mkdir(parents=True)
    (root2 / "accounts").symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError, match="link"):
        embedded_hub.validate_data_dir(
            str(root2 / "accounts" / "local" / "hub"), str(root2))


def test_validate_data_dir_refuses_internal_file_links(tmp_path):
    """F2 supplement: hub-internal links (keys/db/state/lock/logs/tmp)
    must refuse startup; a clean directory chain is not enough."""
    root = tmp_path / "Octopus"
    a_hub = root / "accounts" / "acct-aaaaaaaaaaaaaaaa" / "hub"
    a_hub.mkdir(parents=True)
    (a_hub / "hub-keys.env").write_text("a-keys")
    (a_hub / "fleet.db").write_text("a-db")
    for name in ("hub-keys.env", "fleet.db", "hub.json", "hub.lock",
                 "hub-keys.env.tmp", "logs"):
        b_hub = root / "accounts" / f"acct-{name.replace('.', '-')}" / "hub"
        b_hub.mkdir(parents=True)
        target = a_hub / "hub-keys.env"
        (b_hub / name).symlink_to(target)
        with pytest.raises(ValueError, match="link inside"):
            embedded_hub.validate_data_dir(str(b_hub), str(root))
    # The launcher itself refuses and leaves A's files untouched.
    b_hub = root / "accounts" / "acct-bbbbbbbbbbbbbbbb" / "hub"
    b_hub.mkdir(parents=True)
    (b_hub / "hub-keys.env").symlink_to(a_hub / "hub-keys.env")
    r = _run(b_hub, tmp_path, "--prepare-only",
             "--expected-root", str(root))
    assert r.returncode == embedded_hub.EXIT_STARTUP_FAILURE
    assert (a_hub / "hub-keys.env").read_text() == "a-keys"
    assert (a_hub / "fleet.db").read_text() == "a-db"


def test_validate_data_dir_refuses_ancestor_link(tmp_path):
    """F2 supplement: Octopus itself as a link is refused."""
    outside = tmp_path / "outside"
    (outside / "accounts" / "local" / "hub").mkdir(parents=True)
    root = tmp_path / "Octopus"
    root.symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError, match="link"):
        embedded_hub.validate_data_dir(
            str(root / "accounts" / "local" / "hub"), str(root))
