"""Heartbeat history (#b9f7g0 attempt 2): every fleet status_table
write appends a fleet_heartbeat_history row in the same transaction
as the board write, and the dispatch timeline returns the beats
(merged into entries) instead of the heartbeat_history_missing gap.

Covers: append-only sequence across claim/heartbeat/blocked/deliver
with current-row semantics unchanged, timeline history + merged
time-ordered entries + gap removal, pre-history honesty (live row
without history rows still reports the gap, nothing backfilled),
release tail-beat attribution to the released task, sweep lost beat,
no spurious beats on non-heartbeat board writes, and the storage
list limit keeping the latest rows ascending.
"""
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
from conftest import admit_agent

import pytest
from fastapi.testclient import TestClient

from app.identity.keyhash import hash_key, hash_key_map

TENANT_KEYS = {"key-a": "tenant-a", "key-b": "tenant-b"}
AGENT_KEYS = {
    "key-coder": {"agent_id": "coder", "tenant_id": "tenant-a"},
    "key-reviewer": {"agent_id": "reviewer", "tenant_id": "tenant-a"},
}
ADMIN = {"X-API-Key": "key-a"}
CODER = {"X-API-Key": "key-coder"}
REVIEWER = {"X-API-Key": "key-reviewer"}


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "hb-history.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS",
                       json.dumps(hash_key_map(TENANT_KEYS)))
    monkeypatch.setenv("AI_FLEET_AGENT_API_KEYS",
                       json.dumps(hash_key_map(AGENT_KEYS)))
    monkeypatch.setenv("AI_FLEET_OPERATOR_API_KEY", hash_key("op-key-hb"))
    import app.config as config
    config.DATABASE_PATH = str(db_path)
    from app import storage as db
    db.init_db()
    yield db_path


@pytest.fixture
def client():
    from app.main import app
    c = TestClient(app)
    for agent_id in ("coder", "reviewer"):
        r = c.post("/agents", json={"agent_id": agent_id, "name": agent_id,
                                    "endpoint": f"http://{agent_id}"},
                   headers=ADMIN)
        assert r.status_code == 200, r.text
        admit_agent(c, "key-a", agent_id, account_ref=f"hb-sub-{agent_id}")
    return c


def _fleet_task(client, task_id="T-1"):
    r = client.post("/fleet/tasks",
                    json={"task_id": task_id, "title": "job",
                          "reviewer": "reviewer", "assignee": "coder"},
                    headers=ADMIN)
    assert r.status_code == 200, r.text
    claim = client.post(f"/fleet/tasks/{task_id}/claim", json={},
                        headers=CODER)
    assert claim.status_code == 200, claim.text
    return claim.json()["attempt_id"]


def _beat(client, status, attempt, progress):
    r = client.post("/fleet/heartbeat",
                    json={"status": status, "attempt_id": attempt,
                          "progress": progress}, headers=CODER)
    assert r.status_code == 200, r.text
    return r.json()


def _att(attempt_id, action):
    return f"/fleet/attempts/{quote(attempt_id, safe='')}/{action}"


def _history(task_id="T-1", **kw):
    from app import storage as db
    return db.list_heartbeat_history("tenant-a", task_id=task_id, **kw)


def _timeline(client, task_id="T-1"):
    r = client.get(f"/fleet/tasks/{task_id}/timeline", headers=ADMIN)
    assert r.status_code == 200, r.text
    return r.json()


def test_history_appends_every_status_write_and_current_row_unchanged(client):
    attempt = _fleet_task(client)
    _beat(client, "working", attempt, "step one")
    _beat(client, "blocked", attempt, "waiting on Q")
    _beat(client, "working", attempt, "resumed")
    r = client.post(_att(attempt, "deliver"),
                    json={"output_ref": "pr-1"}, headers=CODER)
    assert r.status_code == 200, r.text

    rows = _history()
    # claim beat + three heartbeats + deliver DONE beat, append-only.
    assert [row["status"] for row in rows] == [
        "working", "working", "blocked", "working", "done"], rows
    assert [row["progress"] for row in rows] == [
        "claimed", "step one", "waiting on Q", "resumed", "delivered"]
    seqs = [row["seq"] for row in rows]
    assert seqs == sorted(seqs) and len(set(seqs)) == len(seqs)
    for row in rows:
        assert row["role"] == "coder"
        assert row["attempt_id"] == attempt
        assert row["task_id"] == "T-1"
        assert row["at"]
    assert rows[0]["lease_expires"] is not None
    assert rows[-1]["lease_expires"] is None  # DONE beat carries no lease

    # Current-row semantics unchanged: status_table still holds exactly
    # the last beat, and heartbeat_view agrees with the history tail.
    from app import fleet as fleet_service
    board = fleet_service.read_board("tenant-a")
    hb = board.status_table["coder"]
    assert hb.status.value == "done" and hb.progress == "delivered"
    view = fleet_service.heartbeat_view(hb, datetime.now(timezone.utc))
    assert view["status"] == rows[-1]["status"]
    assert view["progress"] == rows[-1]["progress"]

    # Deliver ended the lease: holder stays for the record, but the
    # timeline must not call the lease active any more.
    tl = _timeline(client)
    assert tl["lease"]["holder"] == "coder"
    assert tl["lease"]["lease_state"] == "ended"
    assert tl["lease"]["seconds_remaining"] is None


def test_timeline_returns_history_merged_and_gap_removed(client):
    attempt = _fleet_task(client)
    _beat(client, "working", attempt, "halfway")
    _beat(client, "blocked", attempt, "stuck on review")

    tl = _timeline(client)
    beats = tl["heartbeat_history"]
    assert [b["status"] for b in beats] == ["working", "working", "blocked"]
    assert beats[0]["status_label"] == "工作中"
    assert beats[-1]["status_label"] == "卡住"
    assert beats[-1]["progress"] == "stuck on review"
    assert "heartbeat_history_missing" not in tl["gaps"]

    kinds = [e["event_type"] for e in tl["entries"]]
    assert kinds.count("heartbeat") == 3, kinds
    assert "dispatched" in kinds and "claimed" in kinds
    beat_entries = [e for e in tl["entries"]
                    if e["event_type"] == "heartbeat"]
    assert all(e["category"] == "heartbeat" for e in beat_entries)
    assert beat_entries[0]["label"] == "心跳 · 工作中"
    assert beat_entries[-1]["detail"]["progress"] == "stuck on review"
    # Merged flow is time-ordered (equal timestamps keep ledger first).
    ats = [e["at"] for e in tl["entries"] if e["at"]]
    assert ats == sorted(ats), ats
    # The claim explains its own first beat at a shared timestamp.
    assert kinds.index("claimed") < kinds.index("heartbeat")


def test_pre_history_beats_still_report_gap(client):
    attempt = _fleet_task(client)
    _beat(client, "working", attempt, "halfway")
    # Simulate a board whose beats predate the history table: the live
    # status row stays, history rows are absent. Nothing is backfilled.
    from app import storage as db
    with db.connect() as conn:
        conn.execute("DELETE FROM fleet_heartbeat_history")
        conn.commit()

    tl = _timeline(client)
    assert tl["heartbeat_current"]["progress"] == "halfway"
    assert tl["heartbeat_history"] == []
    assert "heartbeat_history_missing" in tl["gaps"]
    assert "heartbeat" not in [e["event_type"] for e in tl["entries"]]


def test_release_tail_beat_attributed_to_released_task(client):
    attempt = _fleet_task(client)
    _beat(client, "working", attempt, "halfway")
    r = client.post(_att(attempt, "release"),
                    json={"reason": "hand back"}, headers=CODER)
    assert r.status_code == 200, r.text

    rows = _history()
    assert rows[-1]["status"] == "idle"
    assert rows[-1]["attempt_id"] is None
    assert rows[-1]["task_id"] == "T-1"
    tl = _timeline(client)
    assert tl["heartbeat_history"][-1]["status"] == "idle"
    assert tl["heartbeat_history"][-1]["status_label"] == "空闲"


def test_sweep_lost_beat_recorded(client):
    _fleet_task(client)
    from app import fleet as fleet_service

    def expire(board):
        board.tasks["T-1"].lease_expires = (
            datetime.now(timezone.utc) - timedelta(minutes=1))

    fleet_service.mutate("tenant-a", expire, sweep=False)
    before = _history()
    # Expiring the lease in storage is not a heartbeat: no new beat.
    assert [r["status"] for r in before] == ["working"]

    fleet_service.sweep_tenant("tenant-a")
    rows = _history()
    assert rows[-1]["status"] == "lost"
    assert rows[-1]["progress"] == "lease expired"
    assert rows[-1]["task_id"] == "T-1"
    tl = _timeline(client)
    assert tl["heartbeat_history"][-1]["status_label"] == "失联"
    assert tl["lease"]["lease_state"] == "none"


def test_non_heartbeat_writes_add_no_beats_and_limit_keeps_latest(client):
    attempt = _fleet_task(client)
    for i in range(4):
        _beat(client, "working", attempt, f"step {i}")
    assert len(_history()) == 5  # claim + 4 beats

    r = client.post(_att(attempt, "snapshot"),
                    json={"goal": "ship it", "acceptance": ["tests pass"],
                          "next_steps": ["open PR"]}, headers=CODER)
    assert r.status_code == 200, r.text
    assert len(_history()) == 5

    latest = _history(limit=2)
    assert [row["progress"] for row in latest] == ["step 2", "step 3"]
    assert latest[0]["seq"] < latest[1]["seq"]


def test_retention_prunes_to_latest_per_role(client, monkeypatch):
    from app import storage
    monkeypatch.setattr(storage, "HEARTBEAT_HISTORY_KEEP_PER_ROLE", 3)
    attempt = _fleet_task(client)
    for i in range(4):
        _beat(client, "working", attempt, f"step {i}")
    rows = _history()
    assert [row["progress"] for row in rows] == ["step 1", "step 2", "step 3"]
    # The current row is untouched by pruning.
    tl = _timeline(client)
    assert tl["heartbeat_current"]["progress"] == "step 3"
