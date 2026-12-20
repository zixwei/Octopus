#!/usr/bin/env python3
"""Stage 2 hardening load check (#bvcn0u).

Starts a throwaway Hub on a free port with a temp DB, seeds demo agents,
then measures:
  1. concurrent GET /agents (N workers x M rounds)
  2. concurrent POST /tasks creation
  3. message fan-out: create K tasks, read each back
Prints one JSON object with counts, error counts and p50/p95/p99 latency
per phase. Exit 0 only when every request succeeded.

Usage: python scripts/load_check.py [--workers 20] [--rounds 5] [--tasks 40]
"""
from __future__ import annotations

import argparse
import hashlib
import asyncio
import json
import os
import secrets
import socket
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def pct(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    values = sorted(values)
    idx = min(len(values) - 1, int(round(q * (len(values) - 1))))
    return round(values[idx] * 1000, 1)  # ms


def summarize(name: str, latencies: list[float], errors) -> dict:
    codes = errors if isinstance(errors, list) else []
    errors = len(codes)
    return {
        "phase": name,
        "requests": len(latencies) + errors,
        "errors": errors,
        "error_codes": sorted(set(codes)),
        "p50_ms": pct(latencies, 0.50),
        "p95_ms": pct(latencies, 0.95),
        "p99_ms": pct(latencies, 0.99),
        "mean_ms": round(statistics.mean(latencies) * 1000, 1) if latencies else 0,
    }


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=20)
    ap.add_argument("--rounds", type=int, default=5)
    ap.add_argument("--tasks", type=int, default=40)
    args = ap.parse_args()

    port = free_port()
    base = f"http://127.0.0.1:{port}"
    tenant_key = secrets.token_urlsafe(24)
    tmp = tempfile.mkdtemp(prefix="octopus-load-")
    env = dict(os.environ)
    env.update({
        "AI_FLEET_API_KEY": "sha256:" + hashlib.sha256(tenant_key.encode()).hexdigest(),
        "AI_FLEET_TENANT": "load-tenant",
        "AI_FLEET_HOST": "127.0.0.1",
        "AI_FLEET_PORT": str(port),
        "DATABASE_URL": "sqlite:///" + str(Path(tmp) / "hub.db"),
        "AI_FLEET_TENANT_SEND_AS": json.dumps(
            {"load-tenant": ["console", "orchestrator-a", "worker-a"]}),
    })
    # Seed Active agents directly in the DB (same as start_hub demo seed;
    # POST /agents creates Pending, which cannot receive tasks).
    os.environ.update(env)
    sys.path.insert(0, str(ROOT))
    from app import storage as db
    from app.messaging import now_iso
    db.init_db()
    for agent_id in ("console", "orchestrator-a", "worker-a"):
        if db.get_agent(agent_id, tenant_id="load-tenant") is None:
            db.insert_agent(agent_id, "load-tenant", agent_id,
                            f"http://127.0.0.1:9/{agent_id}", [],
                            "Active", now_iso())

    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app",
         "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning",
         "--timeout-keep-alive", "75"],
        cwd=ROOT, env=env,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    headers = {"X-API-Key": tenant_key}
    results = []
    try:
        async with httpx.AsyncClient(base_url=base, headers=headers,
                                     timeout=30, trust_env=False) as client:
            for _ in range(100):
                try:
                    r = await client.get("/agents")
                    if r.status_code == 200:
                        break
                except httpx.TransportError:
                    pass
                await asyncio.sleep(0.2)
            else:
                print(json.dumps({"error": "hub did not start"}))
                return 1

            async def timed(coro_factory, sink: list, err: list):
                start = time.perf_counter()
                try:
                    r = await coro_factory()
                    if r.status_code >= 400:
                        err.append(r.status_code)
                    else:
                        sink.append(time.perf_counter() - start)
                    return r
                except Exception:
                    err.append(-1)
                    return None

            # Phase 1: concurrent reads
            lat, err = [], []
            for _ in range(args.rounds):
                await asyncio.gather(*[
                    timed(lambda: client.get("/agents"), lat, err)
                    for _ in range(args.workers)])
            results.append(summarize("concurrent_get_agents", lat, err))

            # Phase 2: concurrent task creation
            lat, err, task_ids = [], [], []

            async def create(i: int):
                r = await timed(lambda: client.post("/tasks", json={
                    "agent_id": "worker-a", "title": f"load-{i}",
                    "body": "load check",
                    "client_idempotency_key": f"load-{i}-{secrets.token_hex(4)}",
                }), lat, err)
                if r is not None and r.status_code < 400:
                    try:
                        task_ids.append(r.json().get("task_id", ""))
                    except Exception:
                        pass

            await asyncio.gather(*[create(i) for i in range(args.tasks)])
            results.append(summarize("concurrent_create_tasks", lat, err))

            # Phase 3: read tasks back
            lat, err = [], []
            await asyncio.gather(*[
                timed(lambda tid=tid: client.get(f"/tasks/{tid}"), lat, err)
                for tid in task_ids if tid])
            if len([tid for tid in task_ids if tid]) != args.tasks:
                err.append(-2)  # created tasks missing ids: count mismatch
            results.append(summarize("read_tasks_back", lat, err))
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()

    print(json.dumps({"workers": args.workers, "rounds": args.rounds,
                      "tasks": args.tasks, "phases": results}, indent=2))
    return 0 if all(p["errors"] == 0 for p in results) else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
