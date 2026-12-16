"""Blackboard -> hub_events outbox (SSE / replay) tests.

Blackboard writes used to land with no outbox row, so neither the SSE
stream nor GET /events replay ever carried blackboard changes and the
desktop only refreshed on unrelated events. Covers:
- insert_blackboard_post writes blackboard.posted in the same
  transaction (payload = post snapshot, task_id column = post_id).
- Idempotent retry (stored=False) writes no second event.
- set_blackboard_pinned emits blackboard.pinned/unpinned only on an
  actual change; no-op re-pin and missing post emit nothing, and a
  pin -> unpin -> pin cycle emits all three transitions.
- Replay: GET /events?since=0 returns the blackboard events in
  tenant_seq order, and a since-cursor past them returns none.
- Rollback atomicity: if the outbox insert fails, the post itself is
  not committed either.
"""
import json

import pytest
from fastapi.testclient import TestClient

from app import config
from app import storage as db
from app.identity.keyhash import hash_key, hash_key_map
from app.main import app

TENANT = "demo-tenant"
TENANT_KEY = "tenant-key-plaintext"
OPERATOR_KEY = "operator-key-plaintext"
HEADERS = {"X-API-Key": TENANT_KEY}


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    config.DATABASE_PATH = str(tmp_path / "fleet.db")
    db.init_db()
    monkeypatch.setenv(
        "AI_FLEET_TENANT_API_KEYS",
        json.dumps(hash_key_map({TENANT_KEY: TENANT})),
    )
    monkeypatch.setenv("AI_FLEET_OPERATOR_API_KEY", hash_key(OPERATOR_KEY))
    yield


@pytest.fixture
def client():
    return TestClient(app)


def _insert(post_id="bb-1", **overrides):
    kwargs = dict(
        post_id=post_id,
        tenant_id=TENANT,
        author="owner",
        kind="fact",
        title="hello",
        content="shared fact",
        mentions=[],
        pinned=False,
        task_id=None,
        created_at="2026-12-16T20:00:00+00:00",
    )
    kwargs.update(overrides)
    return db.insert_blackboard_post(**kwargs)


def _blackboard_rows():
    return [
        r for r in db.list_hub_events_after(0, tenant_id=TENANT)
        if r["event_type"].startswith("blackboard.")
    ]


def test_post_writes_posted_outbox_row():
    post, stored = _insert()
    assert stored is True
    rows = _blackboard_rows()
    assert [r["event_type"] for r in rows] == ["blackboard.posted"]
    row = rows[0]
    # Entity scope in the NOT NULL task_id column, like group.* chat_id.
    assert row["task_id"] == post["post_id"]
    envelope = json.loads(row["envelope_json"])
    assert envelope["event_type"] == "blackboard.posted"
    assert envelope["tenant_id"] == TENANT
    assert envelope["payload"]["post_id"] == post["post_id"]
    assert envelope["payload"]["content"] == "shared fact"
    assert envelope["payload"]["pinned"] is False
    assert "client_idempotency_key" not in envelope["payload"]


def test_idempotent_retry_writes_no_second_event():
    post, stored = _insert(client_idempotency_key="retry-1")
    assert stored is True
    again, stored_again = _insert(
        post_id="bb-2", client_idempotency_key="retry-1")
    assert stored_again is False
    assert again["post_id"] == post["post_id"]
    assert [r["event_type"] for r in _blackboard_rows()] == [
        "blackboard.posted"]


def test_pin_unpin_cycle_emits_each_transition_once():
    _insert()
    assert db.set_blackboard_pinned(TENANT, "bb-1", True)["pinned"] is True
    # No-op re-pin: returns the post, emits nothing.
    assert db.set_blackboard_pinned(TENANT, "bb-1", True)["pinned"] is True
    assert db.set_blackboard_pinned(TENANT, "bb-1", False)["pinned"] is False
    assert db.set_blackboard_pinned(TENANT, "bb-1", False)["pinned"] is False
    # Second pin is a real transition again and must emit (a
    # post+state idempotency key would collide here).
    assert db.set_blackboard_pinned(TENANT, "bb-1", True)["pinned"] is True
    rows = _blackboard_rows()
    assert [r["event_type"] for r in rows] == [
        "blackboard.posted",
        "blackboard.pinned",
        "blackboard.unpinned",
        "blackboard.pinned",
    ]
    payloads = [json.loads(r["envelope_json"])["payload"] for r in rows]
    assert [p["pinned"] for p in payloads] == [False, True, False, True]
    seqs = [r["tenant_seq"] for r in rows]
    assert seqs == sorted(seqs) and len(set(seqs)) == len(seqs)


def test_pin_missing_post_emits_nothing():
    assert db.set_blackboard_pinned(TENANT, "bb-missing", True) is None
    assert _blackboard_rows() == []


def test_outbox_failure_rolls_back_the_post(monkeypatch):
    def _boom(conn, post, event_type):
        raise RuntimeError("outbox down")

    monkeypatch.setattr(db, "_insert_blackboard_event", _boom)
    with pytest.raises(RuntimeError):
        _insert()
    # Same transaction: no post without its event, no event without post.
    assert db.get_blackboard_post(TENANT, "bb-1") is None
    assert _blackboard_rows() == []


def test_replay_via_events_catchup(client):
    r = client.post(
        "/blackboard",
        json={"title": "t", "content": "via http",
              "client_idempotency_key": "http-1"},
        headers=HEADERS,
    )
    assert r.status_code == 200, r.text
    post_id = r.json()["post_id"]
    # Idempotent HTTP retry: no second posted event in replay.
    r = client.post(
        "/blackboard",
        json={"title": "t", "content": "via http",
              "client_idempotency_key": "http-1"},
        headers=HEADERS,
    )
    assert r.status_code == 200, r.text
    assert r.json()["stored"] is False
    r = client.patch(
        f"/blackboard/{post_id}/pin", json={"pinned": True}, headers=HEADERS)
    assert r.status_code == 200, r.text
    r = client.patch(
        f"/blackboard/{post_id}/pin", json={"pinned": False}, headers=HEADERS)
    assert r.status_code == 200, r.text

    body = client.get("/events?since=0", headers=HEADERS).json()
    events = [e for e in body["events"]
              if e["event_type"].startswith("blackboard.")]
    assert [e["event_type"] for e in events] == [
        "blackboard.posted", "blackboard.pinned", "blackboard.unpinned"]
    assert [e["envelope"]["payload"]["post_id"] for e in events] == [
        post_id] * 3
    seqs = [e["seq"] for e in events]
    assert seqs == sorted(seqs)

    # Cursor at the last replayed seq: nothing blackboard left to replay.
    body = client.get(
        f"/events?since={body['latest_seq']}", headers=HEADERS).json()
    assert [e for e in body["events"]
            if e["event_type"].startswith("blackboard.")] == []
