#!/usr/bin/env python3
"""Start a local Fleet Kit Hub for the real-machine test (Windows/Mac/Linux).

One command, from the fleet-kit directory:

    python start_hub.py

First run generates demo keys into ``.demo-keys.env`` (mode 0600, gitignored)
and starts the Hub on http://127.0.0.1:8000 (tenant ``demo-tenant``).
It also seeds three demo agents in that tenant (``console``,
``orchestrator``, ``worker``, all Active): both clients send task bodies
as sender ``console``, and the Hub only accepts a message when the sender
is a registered agent in the tenant (on top of the send-as allowlist),
so ``console`` must exist as an agent row; ``orchestrator``/``worker``
are the agents the demo agent keys map to, so tasks can be created for
them straight away.

The clients (Windows app / Chrome plugin) connect with:
- Hub URL: http://127.0.0.1:8000
- Tenant key: the ``FLEET_API_KEY`` value inside ``.demo-keys.env``
- Tenant ID: demo-tenant

This script never prints a key value; open ``.demo-keys.env`` to copy the key.
It also sets the tenant send-as allowlist to include ``console``: both clients
send task bodies as ``console``, and the Hub refuses senders that are not
listed (fail-closed 403).
"""
from __future__ import annotations

import importlib.util
import os
import shlex
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ENV_FILE = ROOT / ".demo-keys.env"
TENANT = "demo-tenant"
# The agents both clients need (see the module docstring), seeded Active.
DEMO_AGENTS = ("console", "orchestrator", "worker")
# Both clients send task bodies as 'console'; the Hub refuses unlisted
# senders, so the allowlist must name it (plus the demo agents). Shared with
# embedded_hub.py (the Windows app's built-in Hub).
SEND_AS_ALLOWLIST = {TENANT: list(DEMO_AGENTS)}
HOST = "127.0.0.1"
PORT = 8000


def _load_gen_keys():
    spec = importlib.util.spec_from_file_location(
        "fleet_kit_gen_keys", ROOT / "scripts" / "gen_keys.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _parse_env_file(path: Path) -> dict:
    values = {}
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line.startswith("export "):
            continue
        name, _, raw = line[len("export "):].partition("=")
        name = name.strip()
        parts = shlex.split(raw.strip())
        if name and parts:
            values[name] = parts[0]
    return values


def _seed_demo_agents() -> None:
    """Register the demo agents the clients need, directly in the Hub DB.

    Runs before the Hub starts, against the same database the Hub will
    use. Idempotent: re-running the launcher leaves existing rows alone
    (activating them if they were left non-Active).

    #c98gun (O8): the seeded agents (console / orchestrator / worker) are
    marked as demo by their tenant id "demo-tenant" -- there is no extra
    column. That tenant is exempt from the subscription review and the
    startup warning, and GET /agents shows is_demo=true for it. The seeds
    stay Active directly and never go through POST /agents/{id}/approve.
    A production Hub must run a non-demo configuration with this seeding
    turned off.
    """
    from app import storage as db
    from app.messaging import now_iso

    db.init_db()
    for agent_id in DEMO_AGENTS:
        row = db.get_agent(agent_id, tenant_id=TENANT)
        if row:
            if row["status"] != "Active":
                db.set_agent_status(agent_id, "Active", tenant_id=TENANT)
                print(f"activated demo agent '{agent_id}'")
            continue
        if db.get_agent(agent_id):
            # Agent ids are global: the same id already lives in another
            # tenant (reused DB file), so no second row can be added.
            print(
                f"warning: agent '{agent_id}' already exists in another "
                "tenant; demo tasks for it will fail on this Hub"
            )
            continue
        db.insert_agent(
            agent_id,
            TENANT,
            agent_id,
            f"http://127.0.0.1:9/{agent_id}",
            [],
            "Active",
            now_iso(),
        )
        print(f"registered demo agent '{agent_id}' (Active)")


def main() -> None:
    sys.path.insert(0, str(ROOT))
    gen_keys = _load_gen_keys()

    host = os.environ.get("AI_FLEET_HOST", HOST)
    try:
        port = int(os.environ.get("AI_FLEET_PORT", str(PORT)))
    except ValueError:
        raise SystemExit("AI_FLEET_PORT must be a number")

    if ENV_FILE.exists():
        values = _parse_env_file(ENV_FILE)
        print(f"using existing keys in {ENV_FILE}")
    else:
        keys = gen_keys.demo_keys()
        values = dict(keys)
        values.update(gen_keys.demo_server_env(keys, gen_keys.pepper_from_env()))
        gen_keys._write_private(ENV_FILE, gen_keys.export_lines(values))
        print(f"generated fresh demo keys in {ENV_FILE} (0600)")

    import json

    for name, value in values.items():
        os.environ.setdefault(name, value)
    os.environ.setdefault("AI_FLEET_HOST", host)
    os.environ.setdefault("AI_FLEET_PORT", str(port))
    # Both clients send task bodies as 'console' (see SEND_AS_ALLOWLIST).
    os.environ.setdefault("AI_FLEET_TENANT_SEND_AS", json.dumps(SEND_AS_ALLOWLIST))

    print(f"Hub starting on http://{host}:{port} (tenant {TENANT})")
    print(f"Clients use Hub URL http://{host}:{port}, tenant ID demo-tenant,")
    print("and the tenant key (FLEET_API_KEY) from .demo-keys.env.")
    print("Demo agents console / orchestrator / worker are seeded Active.")
    print("Stop with Ctrl+C.")
    _seed_demo_agents()
    import uvicorn

    # access_log off: OAuth callback query carries code/state,
    # which must never land in access logs.
    uvicorn.run("app.main:app", host=host, port=port,
                timeout_keep_alive=75, access_log=False)


if __name__ == "__main__":
    main()
