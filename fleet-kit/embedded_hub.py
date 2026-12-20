#!/usr/bin/env python3
"""Embedded Hub launcher for the Octopus Windows app (no user-installed Python).

The Windows installer ships this file with the Hub code (app/,
scripts/gen_keys.py, start_hub.py), the P0 package (octopus/) and an
embedded CPython runtime under <install>/hub/. The app starts it as a child
process, roughly:

    hub\\python\\pythonw.exe -B -X utf8 hub\\fleet-kit\\embedded_hub.py
        --data-dir %APPDATA%\\Octopus\\hub --parent-pid <app pid>
        --instance <random token> --stop-on-stdin-eof

In order, it:

1. Locks <data-dir>/hub.lock: one Hub per data directory. A second launcher
   exits at once with EXIT_ALREADY_RUNNING and starts nothing.
2. Sends its own stdout/stderr to <data-dir>/logs/hub.log.
3. Restricts the data directory to the current user (Windows: ACL with only
   the user and SYSTEM, inheritance removed; elsewhere: 0700). Fails closed.
4. First run: issues the key set with scripts/gen_keys.py (the same keys
   start_hub.py issues) into <data-dir>/hub-keys.env. Later runs reuse it.
   Key values are never printed or logged.
5. Sets the Hub environment, overriding anything inherited: database in the
   data directory, loopback only, key hashes, send-as allowlist.
6. Seeds console / orchestrator / worker (Active) with start_hub.py's own
   seeding, so the embedded Hub matches the demo launcher exactly.
7. Binds 127.0.0.1:8000, or a free port the OS picks when 8000 is taken
   (bound before uvicorn starts: no check-then-bind race), writes
   <data-dir>/hub.json (pid, port, instance token; no secrets) and serves.
8. Stops when stdin reaches EOF (--stop-on-stdin-eof: the app closed the
   pipe or exited) or when the parent process is gone (--parent-pid).

--prepare-only runs steps 1-6 and exits (tests, CI smoke).
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
HOST = "127.0.0.1"
PREFERRED_PORT = 8000

KEYS_FILE = "hub-keys.env"
STATE_FILE = "hub.json"
LOCK_FILE = "hub.lock"
DB_FILE = "fleet.db"
LOG_DIR = "logs"
LOG_FILE = "hub.log"
LOG_MAX_BYTES = 5 * 1024 * 1024

# Values the keys file must hold; anything less is refused, never patched up.
REQUIRED_KEY_VARS = (
    "FLEET_API_KEY",
    "AI_FLEET_API_KEY",
    "AI_FLEET_TENANT_API_KEYS",
    "AI_FLEET_AGENT_API_KEYS",
)

EXIT_STARTUP_FAILURE = 3  # same code uvicorn's CLI uses
EXIT_ALREADY_RUNNING = 75  # EX_TEMPFAIL; the app treats it as "adopt the running Hub"
STOP_GRACE_SECONDS = 5
STATE_SCHEMA = 1

SYSTEM_SID = "S-1-5-18"
CREATE_NO_WINDOW = 0x08000000


# --- 0. data directory link check (multi-account isolation) --------------


def _is_link(path: Path) -> bool:
    """Symlink or Windows junction. Path.is_junction exists on
    Python 3.12+; older versions fall back to is_symlink only and
    the resolved-path equality check below still catches junctions
    (a junction resolves to its target, breaking equality)."""
    if path.is_symlink():
        return True
    is_junction = getattr(path, "is_junction", None)
    return bool(is_junction and is_junction())


def validate_data_dir(raw_data_dir: str, expected_root: str = "") -> Path:
    """Refuse a data directory that escapes its expected root
    through a symlink/junction planted in any component from the
    root (``%APPDATA%\\Octopus``) down to the account hub dir:
    one account's Hub must never resolve into another account's
    directory. Raises ValueError; the caller fails closed and
    starts nothing. Returns the resolved data directory."""
    raw = Path(os.path.abspath(Path(raw_data_dir).expanduser()))
    if expected_root:
        root = Path(os.path.abspath(Path(expected_root).expanduser()))
    else:
        # No root given (direct CLI use): anchor on the Octopus
        # component if present, else only the final component is
        # checked against its parent.
        parts = raw.parts
        if "Octopus" in parts:
            anchor = len(parts) - 1 - parts[::-1].index("Octopus")
            root = Path(*parts[: anchor + 1])
        else:
            root = raw.parent
    try:
        relative = raw.relative_to(root)
    except ValueError:
        raise ValueError(
            f"data directory {raw} is outside expected root {root}"
        ) from None
    current = root
    chain = [root]
    for part in relative.parts:
        current = current / part
        chain.append(current)
    for component in chain:
        if _is_link(component):
            raise ValueError(
                f"refusing to follow link in data directory path: {component}"
            )
    resolved = raw.resolve()
    expected = root.resolve().joinpath(*relative.parts)
    if resolved != expected:
        raise ValueError(
            f"data directory resolves outside its expected location: "
            f"{resolved} != {expected}"
        )
    validate_no_internal_links(resolved)
    return resolved


def validate_no_internal_links(data_dir: Path) -> None:
    """Refuse any symlink/junction inside the data directory.

    The directory chain being clean is not enough: a planted
    ``hub-keys.env`` / ``fleet.db`` / ``hub.json`` / ``hub.lock`` /
    ``logs`` (or ``*.tmp`` staging file) link would make this
    account's Hub read or write another account's keys, database
    or state. Walk without following directory links and refuse
    the first link found, at any depth. A not-yet-created data
    directory has nothing to check."""
    if not data_dir.is_dir():
        return
    for dirpath, dirnames, filenames in os.walk(data_dir, followlinks=False):
        for name in dirnames + filenames:
            entry = Path(dirpath) / name
            if _is_link(entry):
                raise ValueError(
                    f"refusing to follow link inside data directory: {entry}"
                )


# --- 1. single instance --------------------------------------------------


class DataDirLock:
    """Exclusive lock on <data-dir>/hub.lock, held for the life of the Hub.
    The OS drops it when the process dies, so a crash never leaves it stale."""

    def __init__(self, path: Path):
        self.path = path
        self._file = None

    def acquire(self) -> bool:
        f = open(self.path, "a+b")
        try:
            if os.name == "nt":
                import msvcrt

                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            f.close()
            return False
        self._file = f
        return True


# --- 3. data directory permissions --------------------------------------


def _current_user_sid() -> str:
    import ctypes
    from ctypes import wintypes

    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    advapi32.OpenProcessToken.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    advapi32.GetTokenInformation.argtypes = [
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD)]
    advapi32.ConvertSidToStringSidW.argtypes = [
        ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)]

    token_query, token_user = 0x0008, 1
    token = wintypes.HANDLE()
    if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), token_query, ctypes.byref(token)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        size = wintypes.DWORD(0)
        advapi32.GetTokenInformation(token, token_user, None, 0, ctypes.byref(size))
        buf = ctypes.create_string_buffer(size.value)
        if not advapi32.GetTokenInformation(token, token_user, buf, size, ctypes.byref(size)):
            raise ctypes.WinError(ctypes.get_last_error())
        # TOKEN_USER starts with SID_AND_ATTRIBUTES.Sid (a PSID).
        psid = ctypes.cast(buf, ctypes.POINTER(ctypes.c_void_p))[0]
        text = wintypes.LPWSTR()
        if not advapi32.ConvertSidToStringSidW(psid, ctypes.byref(text)):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            return text.value
        finally:
            kernel32.LocalFree(ctypes.cast(text, ctypes.c_void_p))
    finally:
        kernel32.CloseHandle(token)


def _icacls(*args: str) -> None:
    exe = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "icacls.exe"
    result = subprocess.run(
        [str(exe), *args, "/C", "/Q"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        creationflags=CREATE_NO_WINDOW,
    )
    if result.returncode != 0:
        detail = result.stderr.decode(errors="replace").strip()
        raise OSError(f"icacls failed with exit code {result.returncode}: {detail}")


def restrict_to_current_user(data_dir: Path) -> None:
    """Only the current user (and SYSTEM) may open anything in data_dir:
    the keys file, the database and the logs. Raises on failure (fail
    closed): the Hub does not start with keys anyone else could read."""
    if os.name != "nt":
        os.chmod(data_dir, 0o700)
        for child in data_dir.rglob("*"):
            os.chmod(child, 0o700 if child.is_dir() else 0o600)
        return
    sid = _current_user_sid()
    # The directory: protected (no inherited ACEs), user + SYSTEM, inherited
    # by everything created inside it later. /inheritance:r only strips
    # inherited ACEs and /grant:r only replaces the named users, so groups
    # that arrived as explicit ACEs (CI runners grant BUILTIN\Administrators
    # on temp dirs) must be removed by SID explicitly.
    _icacls(str(data_dir), "/inheritance:r",
            "/remove:g", "*S-1-5-32-544", "*S-1-5-32-545",
            "*S-1-5-11", "*S-1-1-0",
            "/grant:r", f"*{sid}:(OI)(CI)F", f"*{SYSTEM_SID}:(OI)(CI)F")
    # Whatever already exists (at least hub.lock): back to "inherit only".
    _icacls(str(data_dir / "*"), "/reset", "/T")


# --- 2. logs ---------------------------------------------------------------


def redirect_output(data_dir: Path) -> Path:
    log_dir = data_dir / LOG_DIR
    log_dir.mkdir(exist_ok=True)
    log = log_dir / LOG_FILE
    if log.exists() and log.stat().st_size > LOG_MAX_BYTES:
        os.replace(log, log_dir / (LOG_FILE + ".1"))
    stream = open(log, "a", encoding="utf-8", buffering=1)
    for fd in (1, 2):
        try:
            os.dup2(stream.fileno(), fd)
        except OSError:
            pass  # pythonw without std handles: the Python-level redirect suffices
    sys.stdout = sys.stderr = stream
    print(f"--- embedded hub {datetime.now(timezone.utc).isoformat()} pid {os.getpid()} ---")
    return log


# --- 4. keys ---------------------------------------------------------------


def _write_private(path: Path, text: str) -> None:
    """Atomic write. On Windows the file inherits the data directory's
    user-only ACL; elsewhere it is 0600."""
    tmp = path.with_name(path.name + ".tmp")
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    if hasattr(os, "O_NOFOLLOW"):  # POSIX: never write through a planted link
        flags |= os.O_NOFOLLOW
    fd = os.open(tmp, flags, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    if os.name != "nt":
        os.chmod(path, 0o600)


def load_or_create_keys(data_dir: Path, gen_keys, parse_env_file) -> dict:
    path = data_dir / KEYS_FILE
    if path.exists():
        values = parse_env_file(path)
        missing = [name for name in REQUIRED_KEY_VARS if not values.get(name)]
        if missing:
            raise SystemExit(
                f"{path.name} is incomplete (missing {', '.join(missing)}); "
                "refusing to start. Delete the file to issue new keys."
            )
        print(f"using existing keys in {path.name}")
        return values
    # env={}: preset FLEET_* variables of whoever launched us are ignored, so
    # every installation gets its own random keys. No pepper (plain sha256
    # hashes, as start_hub.py does without AI_FLEET_KEY_PEPPER).
    keys = gen_keys.demo_keys(env={})
    values = dict(keys)
    values.update(gen_keys.demo_server_env(keys, ""))
    _write_private(path, gen_keys.export_lines(values))
    print(f"issued new keys into {path.name} (current user only)")
    return values


# --- 5. environment --------------------------------------------------------


def apply_environment(values: dict, data_dir: Path, port: int, send_as: dict) -> None:
    """Deterministic Hub settings: inherited AI_FLEET_* / FLEET_* variables
    (a developer's shell, a leftover demo) are dropped first. Only the
    Hub-side hashes go into the environment; the plaintext client keys stay
    in the keys file (the Hub never needs them)."""
    for name in list(os.environ):
        if name.startswith(("AI_FLEET_", "FLEET_")):
            del os.environ[name]
    for name, value in values.items():
        if name.startswith("AI_FLEET_"):
            os.environ[name] = value
    os.environ["AI_FLEET_DB"] = "sqlite:///" + (data_dir / DB_FILE).as_posix()
    os.environ["AI_FLEET_HOST"] = HOST
    os.environ["AI_FLEET_PORT"] = str(port)
    os.environ["AI_FLEET_TENANT_SEND_AS"] = json.dumps(send_as)


# --- 7. port and runtime state ---------------------------------------------


def bind_loopback(preferred: int) -> socket.socket:
    """The preferred port if it is free, else one the OS picks. The socket
    stays bound and is handed to uvicorn, so nothing can take the port
    between choosing and serving."""
    for port in (preferred, 0):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            if os.name == "nt":
                # Without this a second listener could share the port on
                # Windows (or we could share someone else's).
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            sock.bind((HOST, port))
        except OSError:
            sock.close()
            if port == 0:
                raise
            print(f"port {preferred} is in use; letting the OS pick a free port")
            continue
        return sock
    raise AssertionError("unreachable")


def write_state(data_dir: Path, port: int, instance: str) -> None:
    state = {
        "schema": STATE_SCHEMA,
        "pid": os.getpid(),
        "host": HOST,
        "port": port,
        "instance": instance,
        "started_at": datetime.now(timezone.utc).isoformat(),
    }
    path = data_dir / STATE_FILE
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(state), encoding="utf-8")
    os.replace(tmp, path)


def clear_state(data_dir: Path) -> None:
    path = data_dir / STATE_FILE
    try:
        if json.loads(path.read_text(encoding="utf-8")).get("pid") == os.getpid():
            path.unlink()
    except (OSError, ValueError):
        pass


# --- 8. stopping -----------------------------------------------------------


class Stopper:
    """First stop request wins: ask uvicorn to exit, hard-exit after a grace
    period (long-lived SSE responses must not keep the process alive)."""

    def __init__(self):
        self.server = None
        self._lock = threading.Lock()
        self._stopping = False

    def __call__(self, reason: str) -> None:
        with self._lock:
            if self._stopping:
                return
            self._stopping = True
        print(f"stopping: {reason}")
        if self.server is None:
            os._exit(0)
        self.server.should_exit = True
        timer = threading.Timer(STOP_GRACE_SECONDS, os._exit, args=(0,))
        timer.daemon = True
        timer.start()


def watch_stdin(stop) -> None:
    stream = sys.__stdin__
    if stream is None:
        return

    def run():
        try:
            while stream.buffer.read(1024):
                pass  # the app never writes; we only wait for EOF
        except (OSError, ValueError):
            pass
        stop("stdin closed")

    threading.Thread(target=run, name="stdin-watch", daemon=True).start()


def watch_parent(pid: int, stop) -> None:
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        synchronize, infinite = 0x00100000, 0xFFFFFFFF
        # Opened now, before the parent could exit and its pid be reused.
        handle = kernel32.OpenProcess(synchronize, False, pid)
        if not handle:
            stop(f"parent process {pid} is not running")
            return

        def run():
            kernel32.WaitForSingleObject(handle, infinite)
            stop(f"parent process {pid} exited")
    else:

        def alive() -> bool:
            if os.getppid() != pid:
                return False
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return False
            except PermissionError:
                pass
            return True

        if not alive():
            stop(f"parent process {pid} is not running")
            return

        def run():
            while alive():
                time.sleep(1)
            stop(f"parent process {pid} exited")

    threading.Thread(target=run, name="parent-watch", daemon=True).start()


# --- main --------------------------------------------------------------------


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Run the Hub embedded in the Octopus app.")
    parser.add_argument("--data-dir", required=True, help="per-user data directory (keys, database, logs)")
    parser.add_argument("--expected-root", default="", help="data directory must resolve under this root with no link components (multi-account isolation)")
    parser.add_argument("--port", type=int, default=PREFERRED_PORT, help="preferred port (default 8000)")
    parser.add_argument("--parent-pid", type=int, default=0, help="stop when this process exits")
    parser.add_argument("--instance", default="", help="token echoed in hub.json so the app finds its own Hub")
    parser.add_argument("--stop-on-stdin-eof", action="store_true", help="stop when stdin is closed")
    parser.add_argument("--prepare-only", action="store_true", help="keys, settings and seed only; do not serve")
    return parser.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    try:
        data_dir = validate_data_dir(args.data_dir, args.expected_root)
    except ValueError as e:
        print(f"refusing to start: {e}", file=sys.stderr)
        return EXIT_STARTUP_FAILURE
    data_dir.mkdir(parents=True, exist_ok=True)
    try:
        # Re-check after creation, before the lock/keys/db are
        # touched: an internal link planted in the meantime must
        # still refuse startup instead of being followed.
        validate_no_internal_links(data_dir)
    except ValueError as e:
        print(f"refusing to start: {e}", file=sys.stderr)
        return EXIT_STARTUP_FAILURE

    lock = DataDirLock(data_dir / LOCK_FILE)
    if not lock.acquire():
        print("another Hub is already running for this data directory", file=sys.stderr)
        return EXIT_ALREADY_RUNNING
    # Log first, so a failure below is in hub.log (the app points users there).
    redirect_output(data_dir)
    try:
        restrict_to_current_user(data_dir)
    except OSError as e:
        print(f"cannot restrict {data_dir} to the current user: {e}")
        return EXIT_STARTUP_FAILURE

    stopper = Stopper()
    if args.parent_pid:
        watch_parent(args.parent_pid, stopper)
    if args.stop_on_stdin_eof:
        watch_stdin(stopper)

    sys.path.insert(0, str(ROOT))
    import start_hub  # the demo launcher's seeding and allowlist, one copy

    values = load_or_create_keys(data_dir, start_hub._load_gen_keys(), start_hub._parse_env_file)
    sock = None if args.prepare_only else bind_loopback(args.port)
    port = sock.getsockname()[1] if sock is not None else args.port
    apply_environment(values, data_dir, port, start_hub.SEND_AS_ALLOWLIST)
    start_hub._seed_demo_agents()
    if args.prepare_only:
        print("prepared (keys, settings, demo agents); not serving")
        return 0

    import uvicorn

    config = uvicorn.Config(
        "app.main:app",
        host=HOST,
        port=port,
        access_log=False,
        timeout_graceful_shutdown=3,
        # client idleTimeout 60s < server keep-alive 75s
        timeout_keep_alive=75,
    )
    server = uvicorn.Server(config)
    stopper.server = server
    write_state(data_dir, port, args.instance)
    print(f"Hub serving on {HOST}:{port} (tenant {start_hub.TENANT})")
    try:
        server.run(sockets=[sock])
    finally:
        clear_state(data_dir)
    return 0 if server.started else EXIT_STARTUP_FAILURE


if __name__ == "__main__":
    sys.exit(main())
