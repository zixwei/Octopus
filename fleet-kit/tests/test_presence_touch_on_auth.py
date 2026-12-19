"""Presence touch on agent auth (2026-12-15).

last_seen_at was only refreshed by heartbeat / fleet calls, so a member
actively using the API still showed offline after 60s (Cue never
heartbeats; xuse/muse went stale while working). Any successful
agent-key authentication now refreshes last_seen_at (throttled).

Run: python -m pytest tests/test_presence_touch_on_auth.py -q
"""
import json

import pytest
from fastapi.testclient import TestClient

from app.identity.keyhash import hash_key, hash_key_map
from app.main import app

TENANT = {"X-API-Key": "key-a"}


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "presence.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv(
        "AI_FLEET_TENANT_API_KEYS",
        json.dumps(hash_key_map({"key-a": "tenant-a"})),
    )
    monkeypatch.setenv("AI_FLEET_OPERATOR_API_KEY", hash_key("operator-key"))
    import app.config as config

    config.DATABASE_PATH = str(db_path)
    from app import storage as db

    db.init_db()
    from app import identity

    identity._presence_touched_at.clear()
    yield


@pytest.fixture
def client():
    return TestClient(app)


def test_agent_api_call_marks_online_without_heartbeat(client):
    code = client.post("/connect-codes", headers=TENANT, json={
        "agent_id": "cue", "name": "Cue", "vendor": "Cue",
    }).json()["code"]
    data = client.post("/connect/redeem", json={"code": code}).json()
    headers = {"X-API-Key": data["agent_key"]}

    # Never heartbeated: offline before any authenticated call.
    agents = client.get("/agents", headers=TENANT).json()
    cue = [a for a in agents if a["agent_id"] == "cue"][0]
    assert cue["presence"] == "offline"
    assert not cue["last_seen_at"]

    # An ordinary authenticated API call is proof of life.
    assert client.get("/tasks", headers=headers).status_code == 200
    agents = client.get("/agents", headers=TENANT).json()
    cue = [a for a in agents if a["agent_id"] == "cue"][0]
    assert cue["presence"] == "online"
    assert cue["last_seen_at"]


def test_minutes_scale_loop_stays_online(client):
    """2026-12-16 muse/guse: minutes-scale patrol loops must not show
    offline between touches (guse measured 109s old -> offline at the
    old 60s threshold). Within 360s online; past it offline."""
    from datetime import datetime, timedelta, timezone

    from app import storage as db
    from app.registry import ONLINE_THRESHOLD_SECONDS

    code = client.post("/connect-codes", headers=TENANT, json={
        "agent_id": "guse", "name": "guse", "vendor": "Muse",
    }).json()["code"]
    client.post("/connect/redeem", json={"code": code})

    for age, expected in [(109, "online"), (300, "online"),
                          (ONLINE_THRESHOLD_SECONDS + 61, "offline")]:
        seen = (datetime.now(timezone.utc)
                - timedelta(seconds=age)).isoformat()
        db.set_agent_last_seen("guse", seen, tenant_id="tenant-a")
        agents = client.get("/agents", headers=TENANT).json()
        guse = [a for a in agents if a["agent_id"] == "guse"][0]
        assert guse["presence"] == expected, (age, guse)


def test_long_poll_watch_renews_presence(client):
    """A hanging /deliveries/watch connection renews last_seen, so its
    owner does not flicker offline while connected."""
    code = client.post("/connect-codes", headers=TENANT, json={
        "agent_id": "muse", "name": "muse", "vendor": "Muse",
    }).json()["code"]
    data = client.post("/connect/redeem", json={"code": code}).json()
    headers = {"X-API-Key": data["agent_key"]}

    from app import identity

    identity._presence_touched_at.clear()
    resp = client.get("/deliveries/watch?wait=0", headers=headers)
    assert resp.status_code == 200
    agents = client.get("/agents", headers=TENANT).json()
    muse = [a for a in agents if a["agent_id"] == "muse"][0]
    assert muse["presence"] == "online"
    assert muse["last_seen_at"]


def test_presence_boundary_and_future_skew(monkeypatch):
    """Exact 360s boundary (M2) and bounded future skew (F1): presence
    is "seen within the last 360s", so a future last_seen_at beyond a
    small skew -- dead agent, corrupt row, or server clock rollback --
    is offline, not online until wall time catches up."""
    from datetime import datetime, timedelta, timezone

    from app import registry

    now = datetime(2026, 12, 16, 20, 0, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(registry, "now_iso", lambda: now.isoformat())
    skew = registry.FUTURE_SKEW_SECONDS
    threshold = registry.ONLINE_THRESHOLD_SECONDS
    cases = [
        (109, "online"), (300, "online"),
        (threshold - 1, "online"), (threshold, "online"),
        (threshold + 1, "offline"),
        (-1, "online"), (-skew, "online"), (-skew - 1, "offline"),
        (-3600, "offline"), (-86400, "offline"),  # +1h / +1d future
    ]
    for age, expected in cases:
        seen = (now - timedelta(seconds=age)).isoformat()
        assert registry.presence_for({"last_seen_at": seen}) == expected, age
    # Non-UTC offsets are honoured, not treated as naive or as UTC.
    plus530 = timezone(timedelta(hours=5, minutes=30))
    seen = (now - timedelta(seconds=10)).astimezone(plus530).isoformat()
    assert registry.presence_for({"last_seen_at": seen}) == "online"
    seen = (now + timedelta(hours=1)).astimezone(plus530).isoformat()
    assert registry.presence_for({"last_seen_at": seen}) == "offline"
    # Trailing Z (the stored UTC form) still parses.
    seen = (now - timedelta(seconds=10)).isoformat().replace("+00:00", "Z")
    assert registry.presence_for({"last_seen_at": seen}) == "online"


def test_presence_bad_last_seen_is_offline_not_crash(monkeypatch):
    """F2: naive / date-only / non-string last_seen_at must read
    offline, never raise (one bad SQLite TEXT row used to 500 the
    whole agents list on naive-vs-aware subtraction)."""
    from datetime import datetime, timezone

    from app import registry

    now = datetime(2026, 12, 16, 20, 0, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(registry, "now_iso", lambda: now.isoformat())
    bad_values = [
        "2026-12-16T20:39:00",        # naive ISO
        "2026-12-16",                 # date-only
        "1234567890",                 # numeric string
        '{"last_seen_at": "x"}',      # JSON-string object
        '"2026-12-16T20:00:00+00:00"',  # quoted ISO
        "", "   ", None,
        1234567890, 1.5, True,        # direct non-strings (bool incl.)
        ["2026-12-16T20:00:00+00:00"],
        {"last_seen_at": "2026-12-16T20:00:00+00:00"},  # nested/export
        b"2026-12-16T20:00:00+00:00",
    ]
    for value in bad_values:
        assert registry.presence_for({"last_seen_at": value}) == "offline", value
    assert registry.presence_for({}) == "offline"
    assert registry.presence_for(None) == "offline"
    assert registry.presence_for("2026-12-16T20:00:00+00:00") == "offline"


def test_agents_list_survives_naive_last_seen_row(client):
    """F2 end to end through SQLite TEXT: a naive / date-only stored
    row shows offline and GET /agents still returns 200."""
    from app import storage as db

    code = client.post("/connect-codes", headers=TENANT, json={
        "agent_id": "guse", "name": "guse", "vendor": "Muse",
    }).json()["code"]
    client.post("/connect/redeem", json={"code": code})

    for stored in ("2026-12-16T20:39:00", "2026-12-16"):
        db.set_agent_last_seen("guse", stored, tenant_id="tenant-a")
        resp = client.get("/agents", headers=TENANT)
        assert resp.status_code == 200, stored
        guse = [a for a in resp.json() if a["agent_id"] == "guse"][0]
        assert guse["presence"] == "offline", (stored, guse)


def test_long_poll_loop_renews_presence_after_25s(monkeypatch):
    """M1: the 25s renewal branch inside the watch loop itself (the
    wait=0 test above only proves the auth touch). Fake monotonic
    clock: no renewal on entry, exactly one renewal once the hanging
    connection is 26s old, then the pending event ends the poll."""
    import asyncio

    from app import main as main_module

    clock = {"now": 1000.0}
    touches = []
    watch_calls = {"n": 0}

    def fake_event_wait(tenant_id, agent_id, gen, timeout):
        # Event wake replaced the 0.2s sleep-poll (2026-12-19);
        # simulate the fallback recheck firing 26s later.
        clock["now"] += 26.0
        return False

    def fake_watch(tenant_id, agent_id, since, limit):
        watch_calls["n"] += 1
        if watch_calls["n"] == 1:
            return []
        return [{"task_id": "t1", "kind": "normal",
                 "level": "normal", "cursor": 1}]

    from types import SimpleNamespace

    monkeypatch.setattr(main_module, "time",
                        SimpleNamespace(monotonic=lambda: clock["now"]))
    monkeypatch.setattr(main_module.delivery_wake, "wait",
                        fake_event_wait)
    monkeypatch.setattr(main_module.identity, "touch_presence",
                        lambda t, a: touches.append((t, a)))
    monkeypatch.setattr(main_module.db, "watch_deliveries", fake_watch)
    monkeypatch.setattr(main_module.wake_notify, "peek_batched",
                        lambda t, a: None)

    result = asyncio.run(main_module.watch_deliveries(
        wait=60, since=0, limit=50,
        auth={"tenant_id": "tenant-a", "agent_id": "muse"}))
    assert touches == [("tenant-a", "muse")]
    assert result["timed_out"] is False
    assert result["next_cursor"] == 1


def test_presence_touch_throttle_writes_again_after_30s(monkeypatch):
    """M1 companion: loop renewals actually write last_seen once the
    30s touch throttle has elapsed (and not before)."""
    from app import identity, storage as db

    writes = []
    clock = {"now": 1000.0}
    from types import SimpleNamespace

    monkeypatch.setattr(identity, "time",
                        SimpleNamespace(monotonic=lambda: clock["now"]))
    monkeypatch.setattr(
        db, "set_agent_last_seen",
        lambda agent_id, seen, tenant_id=None: writes.append(agent_id))
    identity._presence_touched_at.clear()

    identity.touch_presence("tenant-a", "muse")
    clock["now"] += 25.0   # loop renewal attempt, still throttled
    identity.touch_presence("tenant-a", "muse")
    assert writes == ["muse"]
    clock["now"] += 6.0    # 31s after the write: renewal writes again
    identity.touch_presence("tenant-a", "muse")
    assert writes == ["muse", "muse"]
