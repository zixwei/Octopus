"""Tests that agent_connect.py watch --loop survives cloud Hub restarts without manual reconnect."""

from __future__ import annotations

import os
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import agent_connect as ac


def test_watch_loop_auto_reconnects_after_hub_restart_and_heartbeats(monkeypatch, capsys):
    calls: list[tuple[str, str]] = []
    sleeps: list[float] = []
    responses = iter([
        (0, {"detail": "connection refused during hub restart"}),
        (502, {"detail": "bad gateway"}),
        (503, {"detail": "service unavailable"}),
        (200, {"events": [{"delivery_id": "d-1", "task_id": "t-1"}], "next_cursor": 42}),
        (200, {"ok": True}),  # recovery heartbeat
        (200, {"acked": True}),  # delivery ack
        (401, {"detail": "revoked"}),  # fatal error stops loop cleanly
    ])

    def fake_request(method, path, body=None, hub=None, key=None, timeout=30):
        calls.append((method, path))
        return next(responses)

    monkeypatch.setattr(ac, "request", fake_request)
    monkeypatch.setattr(ac, "_watch_sleep", lambda s: sleeps.append(s))
    monkeypatch.setattr(ac, "AGENT_ID", "guse")

    args = SimpleNamespace(
        wait=25,
        since=0,
        limit=50,
        ack=True,
        loop=True,
        mark_working=False,
    )
    rc = ac.cmd_watch(args)
    assert rc == 1  # exited cleanly only on fatal 401

    # Backoff escalated across the 3 transient restart errors (1s -> 2s -> 4s)
    assert sleeps == [1.0, 2.0, 4.0]
    # Recovery heartbeat fired automatically right after Hub came back online
    assert ("POST", "/agents/guse/heartbeat") in calls
    assert ("POST", "/deliveries/d-1/ack") in calls
    # Cursor advanced to 42 on the subsequent watch call
    watch_paths = [p for m, p in calls if m == "GET" and p.startswith("/deliveries/watch")]
    assert any("since=42" in p for p in watch_paths)


def test_watch_loop_exits_immediately_on_401_without_backoff(monkeypatch):
    sleeps: list[float] = []
    monkeypatch.setattr(ac, "request", lambda *a, **kw: (401, {"detail": "invalid key"}))
    monkeypatch.setattr(ac, "_watch_sleep", lambda s: sleeps.append(s))
    args = SimpleNamespace(
        wait=25, since=0, limit=50, ack=False, loop=True, mark_working=False
    )
    rc = ac.cmd_watch(args)
    assert rc == 1
    assert sleeps == []
