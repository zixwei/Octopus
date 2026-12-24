"""In-process event wake for the /deliveries/watch long-poll.

Before this module the watch handler re-queried SQLite every 0.2s per
connected agent (5 queries/s/agent), which saturated the 8-connection
pool under fleet load (queue_full_total 14161 on 2026-12-19). Now a
delivery creation notifies waiters for that (tenant, agent) directly;
the handler only re-queries when woken, plus a slow fallback recheck
that bounds the damage of any missed notify (e.g. a delivery written
by another process) to a few seconds instead of forever.

Single-process by design: the Hub runs one uvicorn worker (see
storage/pool.py deployment constraint). The fallback recheck keeps
correctness if that ever changes; only latency degrades.
"""
import threading

_cond = threading.Condition()
_generations = {}


def generation(tenant_id, agent_id):
    """Current wake generation for one agent. Capture BEFORE querying
    the DB, then pass to wait(): a notify landing between capture and
    wait is not lost."""
    with _cond:
        return _generations.get((tenant_id, agent_id), 0)


def notify(tenant_id, agent_id):
    with _cond:
        key = (tenant_id, agent_id)
        _generations[key] = _generations.get(key, 0) + 1
        _cond.notify_all()


def wait(tenant_id, agent_id, since_generation, timeout):
    """Block until notify() bumps the generation past
    since_generation or timeout expires. Returns True if woken by a
    notify, False on timeout. Safe to call from a threadpool thread."""
    if timeout <= 0:
        return generation(tenant_id, agent_id) != since_generation
    with _cond:
        return _cond.wait_for(
            lambda: _generations.get((tenant_id, agent_id), 0)
            != since_generation,
            timeout=timeout)


_connections = {}  # (tenant, agent) -> {kind: count}


def register_connection(tenant_id, agent_id, kind):
    with _cond:
        entry = _connections.setdefault((tenant_id, agent_id), {})
        entry[kind] = entry.get(kind, 0) + 1


def unregister_connection(tenant_id, agent_id, kind):
    with _cond:
        entry = _connections.get((tenant_id, agent_id)) or {}
        if entry.get(kind, 0) <= 1:
            entry.pop(kind, None)
        else:
            entry[kind] -= 1
        if not entry:
            _connections.pop((tenant_id, agent_id), None)


def connections_snapshot(tenant_id=None):
    """Hub-side health view: who holds a live push connection
    (watch long-poll / SSE stream), no per-agent watchdog needed."""
    with _cond:
        return [
            {"tenant_id": t, "agent_id": a, "connections": dict(kinds)}
            for (t, a), kinds in sorted(_connections.items())
            if tenant_id is None or t == tenant_id]


def reset_for_tests():
    with _cond:
        _generations.clear()
        _connections.clear()
        _cond.notify_all()
