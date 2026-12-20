"""#yrqyzz Stage 1 (Hub side) tests. Modeled on
tests/test_s1c08_realtime_events.py's fresh_db/hash_key_map fixture
pattern. Covers the stream auth matrix (A1-A5), outbox rows for all 10
wired hooks (A6-A9's server-side half: task.message / task.status.changed /
task.a2a_push_received / agent.status.changed from part 1, plus
task.created / task.relayed / approval.requested / approval.decided /
artifact.completed / task.webhook_received from the follow-up patch),
duplicate-delivery no-op (A10), and the tasks-filter 400 (legacy issue 4).
A11-A14 (reconnect, long outage, replay overflow, backpressure under a
live Hub) are NOT exercised against a running Hub process by this file --
see "cannot self-verify" list in the patch notes; the backpressure *logic*
(queue-full disconnect) is still unit-tested directly against
app.events.Registry/_publish_to_subscribers without a network socket.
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
AGENT_KEY = "agent-key-plaintext"
OPERATOR_KEY = "operator-key-plaintext"


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    config.DATABASE_PATH = str(tmp_path / "fleet.db")
    db.init_db()
    # Key maps: the established pattern (tests/test_s1c08_realtime_events.py
    # _configure_keys): hashed maps via environment, read fresh per request
    # by app.identity. Plaintext monkeypatched maps are silently dropped by
    # _hashed_entries (fail closed) -- that was D2, all 6 failures' root
    # cause. Keys must be distinct plaintexts (validate_key_config runs at
    # startup and rejects a reused operator key).
    tenant_keys = hash_key_map({TENANT_KEY: TENANT})
    agent_keys = hash_key_map(
        {AGENT_KEY: {"agent_id": "worker-a", "tenant_id": TENANT}}
    )
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS", json.dumps(tenant_keys))
    monkeypatch.setenv("AI_FLEET_AGENT_API_KEYS", json.dumps(agent_keys))
    monkeypatch.setenv("AI_FLEET_OPERATOR_API_KEY", hash_key(OPERATOR_KEY))
    # Tenant-key sends go through AI_FLEET_TENANT_SEND_AS (fail-closed):
    # the tests below post messages as "worker-a" with the tenant key, so
    # the tenant must be allowed to send as worker (test_p11 pattern).
    monkeypatch.setenv(
        "AI_FLEET_TENANT_SEND_AS", json.dumps({TENANT: ["worker-a"]})
    )
    yield


@pytest.fixture
def client():
    return TestClient(app)


def _register_and_approve_worker(client):
    # D3: AgentIn requires endpoint (min_length=1); assert both calls so
    # a registration/approval failure is loud, not silent.
    r = client.post(
        "/agents",
        json={
            "agent_id": "worker-a",
            "tenant_id": TENANT,
            "name": "worker-a",
            "endpoint": "http://worker.invalid",
        },
        headers={"X-API-Key": TENANT_KEY},
    )
    assert r.status_code == 200, r.text
    # #c98gun: approval now requires a verified subscription and an owner
    # confirmation (agent.admit). Setup only -- the same five steps as
    # tests/conftest.py admit_agent, inlined so this file does not depend
    # on the conftest change.
    import hashlib

    r = client.post(
        "/agents/worker-a/subscription",
        json={
            "vendor": "muse",
            "plan_label": "Muse Pro",
            "account_ref_hash": hashlib.sha256(b"test-subscription-account").hexdigest(),
            "reference": "test-receipt-001",
            "expires_at": "2030-01-01T00:00:00Z",
            "notes": "test",
        },
        headers={"X-API-Key": TENANT_KEY},
    )
    assert r.status_code == 200, r.text
    r = client.post(
        "/agents/worker-a/subscription/verify",
        json={"verified_by": "test-admin", "notes": "test verify"},
        headers={"X-API-Key": TENANT_KEY},
    )
    assert r.status_code == 200, r.text
    r = client.post(
        "/approvals",
        json={"operation": "agent.admit", "target": "worker-a", "reason": "test"},
        headers={"X-API-Key": TENANT_KEY},
    )
    assert r.status_code == 200, r.text
    approval_id = r.json()["approval_id"]
    r = client.post(
        f"/approvals/{approval_id}/approve",
        json={"reason": "test"},
        headers={"X-API-Key": TENANT_KEY},
    )
    assert r.status_code == 200, r.text
    r = client.post(
        "/agents/worker-a/approve",
        json={"approval_id": approval_id},
        headers={"X-API-Key": TENANT_KEY},
    )
    assert r.status_code == 200, r.text


def test_a1_stream_authenticates_and_returns_sse_headers(client, monkeypatch):
    # D4: the first frame on an idle stream is the heartbeat, 25s out by
    # default. Shorten it for this test only; server behaviour unchanged.
    from app import events as events_service

    monkeypatch.setattr(events_service, "HEARTBEAT_INTERVAL_SECONDS", 0.2)
    with client.stream(
        "GET", "/events/stream", headers={"X-API-Key": TENANT_KEY}
    ) as resp:
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("text/event-stream")
        first_bytes = next(resp.iter_bytes())
        assert b"ping" in first_bytes or b"event:" in first_bytes


def test_a2_no_key_and_wrong_key_are_401(client):
    assert client.get("/events/stream").status_code == 401
    assert (
        client.get("/events/stream", headers={"X-API-Key": "wrong"}).status_code
        == 401
    )


def test_a3_agent_key_is_401_not_200(client):
    _register_and_approve_worker(client)
    resp = client.get("/events/stream", headers={"X-API-Key": AGENT_KEY})
    assert resp.status_code == 401
    assert resp.json()["detail"] == "tenant credential required"


def test_a4_operator_key_is_401(client):
    resp = client.get("/events/stream", headers={"X-API-Key": OPERATOR_KEY})
    assert resp.status_code == 401


def test_a5_cross_tenant_task_filter_is_400(client, monkeypatch):
    # Second tenant key via the same env-var pattern as the fixture
    # (hash_key_map + setenv); this overrides the fixture's env value
    # for this test only.
    monkeypatch.setenv(
        "AI_FLEET_TENANT_API_KEYS",
        json.dumps(
            hash_key_map({TENANT_KEY: TENANT, "other-key": "other-tenant"})
        ),
    )
    _register_and_approve_worker(client)
    task = client.post(
        "/tasks",
        json={"agent_id": "worker-a", "title": "t"},
        headers={"X-API-Key": TENANT_KEY},
    ).json()
    resp = client.get(
        f"/events/stream?tasks={task['task_id']}",
        headers={"X-API-Key": "other-key"},
    )
    assert resp.status_code == 400


def test_a6_task_message_writes_one_outbox_row_matching_the_envelope(client):
    _register_and_approve_worker(client)
    task = client.post(
        "/tasks",
        json={"agent_id": "worker-a", "title": "t"},
        headers={"X-API-Key": TENANT_KEY},
    ).json()
    resp = client.post(
        f"/tasks/{task['task_id']}/messages",
        json={
            "sender_agent_id": "worker-a",
            "recipient_agent_id": "worker-a",
            "event_type": "note",
            "payload": {"text": "hi"},
        },
        headers={"X-API-Key": TENANT_KEY},
    ).json()
    rows = db.list_hub_events_after(0, tenant_id=TENANT)
    matches = [r for r in rows if r["event_type"] == "task.message"]
    assert len(matches) == 1
    stored_envelope = json.loads(matches[0]["envelope_json"])
    assert stored_envelope["message_id"] == resp["message"]["message_id"]


def test_a10_duplicate_delivery_writes_no_second_event(client):
    _register_and_approve_worker(client)
    task = client.post(
        "/tasks",
        json={"agent_id": "worker-a", "title": "t"},
        headers={"X-API-Key": TENANT_KEY},
    ).json()
    body = {
        "sender_agent_id": "worker-a",
        "recipient_agent_id": "worker-a",
        "event_type": "note",
        "payload": {"text": "hi"},
        "idempotency_key": "retry-1",
    }
    r1 = client.post(
        f"/tasks/{task['task_id']}/messages", json=body, headers={"X-API-Key": TENANT_KEY}
    ).json()
    r2 = client.post(
        f"/tasks/{task['task_id']}/messages", json=body, headers={"X-API-Key": TENANT_KEY}
    ).json()
    assert r1["stored"] is True
    assert r2["stored"] is False
    rows = db.list_hub_events_after(0, tenant_id=TENANT)
    assert len([r for r in rows if r["event_type"] == "task.message"]) == 1


def test_a7_a8_status_change_writes_outbox_row_with_from_to(client):
    _register_and_approve_worker(client)
    task = client.post(
        "/tasks",
        json={"agent_id": "worker-a", "title": "t"},
        headers={"X-API-Key": TENANT_KEY},
    ).json()
    client.post(
        f"/tasks/{task['task_id']}/status",
        json={"status": "working"},
        headers={"X-API-Key": AGENT_KEY},
    )
    client.post(
        f"/tasks/{task['task_id']}/status",
        json={"status": "completed"},
        headers={"X-API-Key": AGENT_KEY},
    )
    rows = [
        json.loads(r["envelope_json"])
        for r in db.list_hub_events_after(0, tenant_id=TENANT)
        if r["event_type"] == "task.status.changed"
    ]
    assert any(
        e["payload"]["from"] == "working" and e["payload"]["to"] == "completed"
        for e in rows
    )
    # legacy issue 3: agent-credential caller -> sender is the acting agent.
    assert all(e["sender_agent_id"] == "worker-a" for e in rows)


def test_task_created_written_in_insert_task_transaction(client):
    _register_and_approve_worker(client)
    task = client.post(
        "/tasks", json={"agent_id": "worker-a", "title": "t"},
        headers={"X-API-Key": TENANT_KEY},
    ).json()
    rows = [
        json.loads(r["envelope_json"])
        for r in db.list_hub_events_after(0, tenant_id=TENANT)
        if r["event_type"] == "task.created"
    ]
    assert any(e["payload"]["task_id"] == task["task_id"] for e in rows)
    # legacy issue 3: no acting agent (tenant key) -> sender is "console".
    assert all(e["sender_agent_id"] == "console" for e in rows)


def test_task_relayed_shares_the_task_created_transaction(client):
    _register_and_approve_worker(client)
    task = client.post(
        "/tasks", json={"agent_id": "worker-a", "title": "t"},
        headers={"X-API-Key": TENANT_KEY},
    ).json()
    client.post(
        f"/tasks/{task['task_id']}/status", json={"status": "working"},
        headers={"X-API-Key": AGENT_KEY},
    )
    client.post(
        f"/tasks/{task['task_id']}/status", json={"status": "completed"},
        headers={"X-API-Key": AGENT_KEY},
    )
    relay = client.post(
        f"/tasks/{task['task_id']}/relay",
        json={"agent_id": "worker-a"},
        headers={"X-API-Key": TENANT_KEY},
    ).json()
    rows = [
        json.loads(r["envelope_json"])
        for r in db.list_hub_events_after(0, tenant_id=TENANT)
    ]
    relayed = [r for r in rows if r["event_type"] == "task.relayed"]
    created_for_new = [
        r for r in rows
        if r["event_type"] == "task.created"
        and r["payload"]["task_id"] == relay["task"]["task_id"]
    ]
    assert len(relayed) == 1
    assert relayed[0]["payload"]["new_task_id"] == relay["task"]["task_id"]
    assert len(created_for_new) == 1


def test_approval_requested_and_decided_write_outbox_rows(client):
    approval = client.post(
        "/approvals",
        json={"operation": "op", "target": "some-target"},
        headers={"X-API-Key": TENANT_KEY},
    ).json()
    client.post(
        f"/approvals/{approval['approval_id']}/approve",
        json={"reason": "ok"},
        headers={"X-API-Key": TENANT_KEY},
    )
    rows = [
        json.loads(r["envelope_json"])
        for r in db.list_hub_events_after(0, tenant_id=TENANT)
    ]
    requested = [r for r in rows if r["event_type"] == "approval.requested"]
    decided = [r for r in rows if r["event_type"] == "approval.decided"]
    assert len(requested) == 1
    assert len(decided) == 1
    assert decided[0]["payload"]["decision"] == "granted"
    # legacy issue 7: target doesn't resolve to a real task -> task_id
    # falls back to the approval_id itself (never blank).
    assert requested[0]["task_id"] == approval["approval_id"]
    assert requested[0]["recipient_agent_id"] == "console"


def test_approval_decided_not_written_when_already_decided(client):
    approval = client.post(
        "/approvals",
        json={"operation": "op", "target": "x"},
        headers={"X-API-Key": TENANT_KEY},
    ).json()
    client.post(
        f"/approvals/{approval['approval_id']}/approve",
        json={}, headers={"X-API-Key": TENANT_KEY},
    )
    # second decision attempt is rejected by approvals_service (status
    # already != "pending") -- must not add a second outbox row.
    client.post(
        f"/approvals/{approval['approval_id']}/deny",
        json={}, headers={"X-API-Key": TENANT_KEY},
    )
    rows = [
        r for r in db.list_hub_events_after(0, tenant_id=TENANT)
        if r["event_type"] == "approval.decided"
    ]
    assert len(rows) == 1


def test_artifact_completed_written_only_on_completed_branch(client):
    _register_and_approve_worker(client)
    task = client.post(
        "/tasks", json={"agent_id": "worker-a", "title": "t"},
        headers={"X-API-Key": TENANT_KEY},
    ).json()
    # Full artifact create+chunk+complete flow is exercised by the
    # existing artifact test suite; here we only assert the outbox
    # contract on the COMPLETED branch via the storage function directly,
    # since constructing a byte-perfect chunk upload is already covered
    # elsewhere and duplicating it fully is out of scope for this file.
    from app import storage as db_mod

    with db_mod.connect() as conn:
        conn.execute(
            "INSERT INTO artifacts (artifact_id, task_id, tenant_id, content_type, "
            "total_size, received_size, status, created_at, updated_at) "
            "VALUES ('art1', ?, ?, 'text/plain', 0, 0, 'UPLOADING', '', '')",
            (task["task_id"], TENANT),
        )
    moved = db_mod.set_artifact_status_cas("art1", "UPLOADING", "COMPLETED")
    assert moved is True
    rows = [
        r for r in db.list_hub_events_after(0, tenant_id=TENANT)
        if r["event_type"] == "artifact.completed"
    ]
    assert len(rows) == 1
    # A VALIDATION_FAILED move must not emit the event.
    with db_mod.connect() as conn:
        conn.execute(
            "INSERT INTO artifacts (artifact_id, task_id, tenant_id, content_type, "
            "total_size, received_size, status, created_at, updated_at) "
            "VALUES ('art2', ?, ?, 'text/plain', 0, 0, 'UPLOADING', '', '')",
            (task["task_id"], TENANT),
        )
    db_mod.set_artifact_status_cas("art2", "UPLOADING", "VALIDATION_FAILED")
    rows_after = [
        r for r in db.list_hub_events_after(0, tenant_id=TENANT)
        if r["event_type"] == "artifact.completed"
    ]
    assert len(rows_after) == 1


def test_webhook_received_written_once_not_on_duplicate(client):
    from app import storage as db_mod

    first = db_mod.insert_delivered_event("evt-1", "task-x", TENANT)
    second = db_mod.insert_delivered_event("evt-1", "task-x", TENANT)
    assert first is True
    assert second is False
    rows = [
        r for r in db.list_hub_events_after(0, tenant_id=TENANT)
        if r["event_type"] == "task.webhook_received"
    ]
    assert len(rows) == 1


def test_agent_status_changed_written_once_and_not_on_noop(client):
    _register_and_approve_worker(client)
    rows_after_approve = [
        r for r in db.list_hub_events_after(0, tenant_id=TENANT)
        if r["event_type"] == "agent.status.changed"
    ]
    assert len(rows_after_approve) == 1
    assert json.loads(rows_after_approve[0]["envelope_json"])["payload"] == {
        "agent_id": "worker-a", "from": "Pending", "to": "Active",
    }
    # Re-approving an already-Active agent must not fire a from==to event
    # (card check would 403 on a re-approve in some setups; here we call
    # the storage function directly to isolate the no-op guard itself).
    from app import storage as db_mod

    db_mod.set_agent_status("worker-a", "Active", tenant_id=TENANT)
    rows_after_noop = [
        r for r in db.list_hub_events_after(0, tenant_id=TENANT)
        if r["event_type"] == "agent.status.changed"
    ]
    assert len(rows_after_noop) == 1


def test_d9_live_fanout_uses_outbox_event_type_not_envelope_inner_type():
    # D9 (found by the live smoke test): a message envelope keeps its own
    # event_type ("note") so `data` stays field-identical to GET /messages
    # (design A6), but the SSE `event:` line must carry the outbox type
    # ("task.message") -- the live path previously published
    # envelope["event_type"], so subscribers filtering on "task.message"
    # never saw a message, while the replay path already used the row type.
    import asyncio

    from app import events as events_mod

    sub = events_mod.Subscriber(TENANT, None)
    events_mod.registry.add(sub)
    try:
        envelope = {
            "event_type": "note",
            "task_id": "t1",
            "payload": {"text": "hi"},
        }
        asyncio.run(
            events_mod._publish_to_subscribers(
                TENANT, "t1", 7, "task.message", envelope
            )
        )
        seq, event_type, got = sub.queue.get_nowait()
        assert (seq, event_type) == (7, "task.message")
        assert got is envelope
        frame = events_mod.sse_frame(event_type, got, event_id=seq)
        assert b"event: task.message\n" in frame
        assert b'"event_type": "note"' in frame
    finally:
        events_mod.registry.remove(sub)


def test_session_normal_end_writes_status_changed_in_report_transaction(client):
    # D6: a normal session end (session_ended -> complete_task_with_report)
    # must emit task.status.changed with from=working, to=completed.
    _register_and_approve_worker(client)
    task = client.post(
        "/tasks", json={"agent_id": "worker-a", "title": "t"},
        headers={"X-API-Key": TENANT_KEY},
    ).json()
    client.post(
        f"/tasks/{task['task_id']}/messages",
        json={
            "sender_agent_id": "worker-a",
            "recipient_agent_id": "worker-a",
            "event_type": "note",
            "payload": {"text": "done: here is the result"},
        },
        headers={"X-API-Key": AGENT_KEY},
    )
    r = client.post(
        f"/tasks/{task['task_id']}/session/started",
        headers={"X-API-Key": AGENT_KEY},
    )
    assert r.status_code == 200, r.text
    r = client.post(
        f"/tasks/{task['task_id']}/session/ended",
        json={"outcome": "normal"},
        headers={"X-API-Key": AGENT_KEY},
    )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "completed"
    rows = [
        json.loads(row["envelope_json"])
        for row in db.list_hub_events_after(0, tenant_id=TENANT)
        if row["event_type"] == "task.status.changed"
    ]
    assert any(
        e["payload"]["from"] == "working"
        and e["payload"]["to"] == "completed"
        and e["payload"]["task_id"] == task["task_id"]
        for e in rows
    )



# --- Codex P2 regressions (PR #49 review, 2026-12-07 12:47 ET) ---


def test_codex_replay_race_event_during_replay_not_lost_nor_doubled(client):
    # Codex P2-1: replay rows were yielded before the Subscriber was
    # registered, so an event the forwarder processed mid-replay was lost
    # (in neither replay nor the live queue). Now the subscriber registers
    # first; an event published while replay is suspended lands in the
    # queue and is delivered after replay. A row that is BOTH replayed
    # and queued must appear exactly once (dedup by seq watermark).
    import asyncio

    from app import events as events_mod

    _register_and_approve_worker(client)
    task = client.post(
        "/tasks", json={"agent_id": "worker-a", "title": "t"},
        headers={"X-API-Key": TENANT_KEY},
    ).json()
    task_id = task["task_id"]

    def _post_msg(text):
        return client.post(
            f"/tasks/{task_id}/messages",
            json={
                "sender_agent_id": "worker-a",
                "recipient_agent_id": "worker-a",
                "event_type": "note",
                "payload": {"text": text},
            },
            headers={"X-API-Key": TENANT_KEY},
        ).json()["message"]["message_id"]

    msg_a = _post_msg("A")
    msg_b = _post_msg("B")
    rows = db.list_hub_events_after(0, tenant_id=TENANT)
    env_b = next(
        json.loads(r["envelope_json"])
        for r in rows
        if r["event_type"] == "task.message"
        and json.loads(r["envelope_json"])["message_id"] == msg_b
    )
    seq_b = next(
        r["tenant_seq"] for r in rows
        if r["event_type"] == "task.message"
        and json.loads(r["envelope_json"])["message_id"] == msg_b
    )
    # Replay cursor: after task.created (seq 1) -- replay returns A, B.
    created_seq = next(
        r["tenant_seq"] for r in rows if r["event_type"] == "task.created"
    )

    async def _drive():
        gen = events_mod.stream_response_body(TENANT, created_seq, None)
        try:
            frame_a = await gen.__anext__()
            # Forwarder publishes B while replay is suspended on frame A.
            await events_mod._publish_to_subscribers(
                TENANT, task_id, seq_b, "task.message", env_b
            )
            # A fabricated later event, also published mid-replay.
            env_c = dict(env_b)
            env_c["message_id"] = "msg-c-fabricated"
            await events_mod._publish_to_subscribers(
                TENANT, task_id, seq_b + 1, "task.message", env_c
            )
            frame_b = await asyncio.wait_for(gen.__anext__(), timeout=2)
            frame_c = await asyncio.wait_for(gen.__anext__(), timeout=2)
            return frame_a, frame_b, frame_c
        finally:
            await gen.aclose()

    frame_a, frame_b, frame_c = asyncio.run(_drive())

    def _data(frame):
        for line in frame.decode("utf-8").splitlines():
            if line.startswith("data: "):
                return json.loads(line[len("data: "):])
        raise AssertionError(f"no data line in {frame!r}")

    assert _data(frame_a)["message_id"] == msg_a
    assert _data(frame_b)["message_id"] == msg_b
    assert _data(frame_c)["message_id"] == "msg-c-fabricated"
    # B was both replayed and queued: exactly once across the stream.
    assert [_data(f)["message_id"] for f in (frame_a, frame_b, frame_c)].count(
        msg_b
    ) == 1


def test_codex_resync_when_tenant_has_no_retained_rows(client):
    # Codex P2-2: with all of a tenant's events purged, MIN(seq) is NULL
    # and the retention check returned False -- no replay, no resync, so
    # a reconnecting client kept stale state. A nonzero cursor with no
    # retained rows must resync; since=0 with no rows is empty replay.
    assert db.hub_event_seq_is_outside_retention(TENANT, 5) is True
    assert db.hub_event_seq_is_outside_retention(TENANT, 0) is False
    with client.stream(
        "GET", "/events/stream?since=5", headers={"X-API-Key": TENANT_KEY}
    ) as resp:
        assert resp.status_code == 200
        first_frame = ""
        for line in resp.iter_lines():
            first_frame += line + "\n"
            if line == "":
                break
    assert "event: resync" in first_frame


def test_codex_approval_target_scoped_to_approval_tenant(client):
    # Codex P2-3: approval-target resolution used unscoped get_task(), so
    # a target matching another tenant's task ID leaked that ID into this
    # tenant's stream. Cross-tenant targets must fall back to approval_id;
    # own-tenant targets still resolve.
    from app.storage import now_iso

    db.insert_task(
        "foreign-task", "other-tenant", "someone", "x", "submitted",
        now_iso(), now_iso(),
    )
    _register_and_approve_worker(client)
    own = client.post(
        "/tasks", json={"agent_id": "worker-a", "title": "t"},
        headers={"X-API-Key": TENANT_KEY},
    ).json()
    foreign = client.post(
        "/approvals",
        json={"operation": "op", "target": "foreign-task"},
        headers={"X-API-Key": TENANT_KEY},
    ).json()
    own_approval = client.post(
        "/approvals",
        json={"operation": "op", "target": own["task_id"]},
        headers={"X-API-Key": TENANT_KEY},
    ).json()
    client.post(
        f"/approvals/{foreign['approval_id']}/approve",
        json={"reason": "ok"}, headers={"X-API-Key": TENANT_KEY},
    )
    client.post(
        f"/approvals/{own_approval['approval_id']}/approve",
        json={"reason": "ok"}, headers={"X-API-Key": TENANT_KEY},
    )
    rows = [
        json.loads(r["envelope_json"])
        for r in db.list_hub_events_after(0, tenant_id=TENANT)
    ]
    requested = {e["payload"]["approval_id"]: e for e in rows if e["event_type"] == "approval.requested"}
    decided = {e["payload"]["approval_id"]: e for e in rows if e["event_type"] == "approval.decided"}
    assert requested[foreign["approval_id"]]["task_id"] == foreign["approval_id"]
    assert decided[foreign["approval_id"]]["task_id"] == foreign["approval_id"]
    assert requested[own_approval["approval_id"]]["task_id"] == own["task_id"]
    assert decided[own_approval["approval_id"]]["task_id"] == own["task_id"]


def test_codex_session_events_carry_acting_agent(client):
    # Codex P2-4: session/started and failed/cancelled session/ended called
    # transition() without acting_agent_id, so the task.status.changed
    # sender was "console" although an authenticated agent acted.
    _register_and_approve_worker(client)
    task = client.post(
        "/tasks", json={"agent_id": "worker-a", "title": "t"},
        headers={"X-API-Key": TENANT_KEY},
    ).json()
    r = client.post(
        f"/tasks/{task['task_id']}/session/started",
        headers={"X-API-Key": AGENT_KEY},
    )
    assert r.status_code == 200, r.text
    r = client.post(
        f"/tasks/{task['task_id']}/session/ended",
        json={"outcome": "failed"},
        headers={"X-API-Key": AGENT_KEY},
    )
    assert r.status_code == 200, r.text
    rows = [
        json.loads(row["envelope_json"])
        for row in db.list_hub_events_after(0, tenant_id=TENANT)
        if row["event_type"] == "task.status.changed"
    ]
    assert len(rows) == 2
    assert all(e["sender_agent_id"] == "worker-a" for e in rows)
    assert {e["payload"]["to"] for e in rows} == {"working", "failed"}
    # Normal end keeps the task's own agent as sender (D6 path).
    task2 = client.post(
        "/tasks", json={"agent_id": "worker-a", "title": "t2"},
        headers={"X-API-Key": TENANT_KEY},
    ).json()
    client.post(
        f"/tasks/{task2['task_id']}/session/started",
        headers={"X-API-Key": AGENT_KEY},
    )
    client.post(
        f"/tasks/{task2['task_id']}/session/ended",
        json={"outcome": "normal"},
        headers={"X-API-Key": AGENT_KEY},
    )
    rows2 = [
        json.loads(row["envelope_json"])
        for row in db.list_hub_events_after(0, tenant_id=TENANT)
        if row["event_type"] == "task.status.changed"
        and row["task_id"] == task2["task_id"]
    ]
    assert len(rows2) == 2
    assert all(e["sender_agent_id"] == "worker-a" for e in rows2)


def test_codex_events_catchup_limit_must_be_positive(client):
    # Codex P2-5: limit=-2 passed validation (only le=500) and sent
    # LIMIT -1 to SQLite (no row limit); rows[:-2] then returned nearly
    # all matching events instead of respecting the 500-event cap.
    assert client.get("/events?limit=-2", headers={"X-API-Key": TENANT_KEY}).status_code == 422
    assert client.get("/events?limit=0", headers={"X-API-Key": TENANT_KEY}).status_code == 422
    assert client.get("/events?limit=1", headers={"X-API-Key": TENANT_KEY}).status_code == 200


# --- Codex P2 regressions, round 2 (PR #49 re-review, 2026-12-07 20:56 ET) ---


def test_codex2_catchup_signals_expired_cursor(client):
    # Codex P2-1 (round 2): GET /events with a cursor older than the
    # 7-day retention window returned only the retained rows with no
    # signal, so a client could treat a partial page as a complete
    # catch-up and keep stale state. It must flag resync, like the
    # stream endpoint does.
    _register_and_approve_worker(client)
    task = client.post(
        "/tasks", json={"agent_id": "worker-a", "title": "t"},
        headers={"X-API-Key": TENANT_KEY},
    ).json()
    for text in ("m1", "m2", "m3"):
        client.post(
            f"/tasks/{task['task_id']}/messages",
            json={
                "sender_agent_id": "worker-a",
                "recipient_agent_id": "worker-a",
                "event_type": "note",
                "payload": {"text": text},
            },
            headers={"X-API-Key": TENANT_KEY},
        )
    # Purge the oldest retained rows by hand: the three admission events
    # (approval.requested, approval.decided, agent.status.changed) plus
    # task.created. (#c98gun: admission writes two approval events, so
    # the setup now starts at seq 4 instead of seq 1.)
    with db.connect() as conn:
        conn.execute(
            "DELETE FROM hub_events WHERE tenant_id = ? AND tenant_seq <= 4",
            (TENANT,),
        )
        conn.commit()
    r = client.get("/events?since=1", headers={"X-API-Key": TENANT_KEY})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["resync"] is True
    assert [e["seq"] for e in body["events"]] == [5, 6, 7]
    # since=0 is "from the beginning", not an expired cursor.
    assert client.get("/events?since=0", headers={"X-API-Key": TENANT_KEY}).json()["resync"] is False
    # No retained rows at all + nonzero cursor: also resync.
    db.purge_hub_events_older_than(0)
    body = client.get("/events?since=5", headers={"X-API-Key": TENANT_KEY}).json()
    assert body["resync"] is True
    assert body["events"] == []


def test_codex2_catchup_preserves_outbox_type(client):
    # Codex P2-2 (round 2): catch-up returned bare envelopes, whose
    # event_type is the inner message type ("note"), so REST consumers
    # could not dispatch an event as "task.message" the way SSE
    # consumers can from the `event:` line. Each item now carries the
    # outbox type (and its tenant_seq) alongside the envelope.
    _register_and_approve_worker(client)
    task = client.post(
        "/tasks", json={"agent_id": "worker-a", "title": "t"},
        headers={"X-API-Key": TENANT_KEY},
    ).json()
    client.post(
        f"/tasks/{task['task_id']}/messages",
        json={
            "sender_agent_id": "worker-a",
            "recipient_agent_id": "worker-a",
            "event_type": "note",
            "payload": {"text": "hi"},
        },
        headers={"X-API-Key": TENANT_KEY},
    )
    items = client.get("/events", headers={"X-API-Key": TENANT_KEY}).json()["events"]
    assert [(i["event_type"], i["seq"]) for i in items] == [
        ("approval.requested", 1),
        ("approval.decided", 2),
        ("agent.status.changed", 3),
        ("task.created", 4),
        ("task.message", 5),
    ]
    assert items[4]["envelope"]["event_type"] == "note"


def test_codex2_tenant_cursors_are_dense_per_tenant(client):
    # Codex P2-3 (round 2): seq was a database-global AUTOINCREMENT
    # exposed as the SSE `id:`, so a tenant could read gaps between its
    # own event IDs and infer other tenants' event volume and timing.
    # The client-facing cursor is now tenant_seq, dense per tenant.
    from app.storage import now_iso

    _register_and_approve_worker(client)
    task = client.post(
        "/tasks", json={"agent_id": "worker-a", "title": "t"},
        headers={"X-API-Key": TENANT_KEY},
    ).json()
    client.post(
        f"/tasks/{task['task_id']}/messages",
        json={
            "sender_agent_id": "worker-a",
            "recipient_agent_id": "worker-a",
            "event_type": "note",
            "payload": {"text": "first"},
        },
        headers={"X-API-Key": TENANT_KEY},
    )
    # An event in another tenant lands between this tenant's events in
    # global seq order, but must not move this tenant's cursor.
    db.insert_task(
        "foreign-task", "other-tenant", "someone", "x", "submitted",
        now_iso(), now_iso(),
    )
    client.post(
        f"/tasks/{task['task_id']}/messages",
        json={
            "sender_agent_id": "worker-a",
            "recipient_agent_id": "worker-a",
            "event_type": "note",
            "payload": {"text": "second"},
        },
        headers={"X-API-Key": TENANT_KEY},
    )
    body = client.get("/events", headers={"X-API-Key": TENANT_KEY}).json()
    assert [e["seq"] for e in body["events"]] == [1, 2, 3, 4, 5, 6]
    assert body["latest_seq"] == 6
    assert all(e["envelope"]["tenant_id"] == TENANT for e in body["events"])
    # SSE ids are the same dense per-tenant cursors.
    with client.stream(
        "GET", "/events/stream?since=0", headers={"X-API-Key": TENANT_KEY}
    ) as resp:
        assert resp.status_code == 200
        ids = []
        for line in resp.iter_lines():
            if line.startswith("id: "):
                ids.append(int(line[len("id: "):]))
            if len(ids) == 6:
                break
    assert ids == [1, 2, 3, 4, 5, 6]


def test_codex2_forwarder_survives_transient_storage_error(client, monkeypatch):
    # Codex P2-4 (round 2): a transient SQLite error (e.g. a lock
    # outlasting connect()'s timeout) exited forwarder_loop and nothing
    # restarted it, leaving live streams heartbeating but event-starved
    # until the Hub restarted. The loop must log, back off, and retry
    # from the same cursor (re-delivery is within at-least-once).
    import asyncio
    import sqlite3

    from app import events as events_mod

    calls = {"n": 0}
    real_list = db.list_hub_events_after

    def _flaky(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise sqlite3.OperationalError("database is locked")
        return []

    monkeypatch.setattr(db, "list_hub_events_after", _flaky)
    with pytest.raises(asyncio.TimeoutError):
        asyncio.run(
            asyncio.wait_for(events_mod.forwarder_loop(), timeout=2.5)
        )
    assert calls["n"] >= 2
    monkeypatch.setattr(db, "list_hub_events_after", real_list)


# --- Codex P2 regressions, round 3 (PR #49 re-review, 2026-12-07 21:14 ET) ---


def test_codex3_tenant_cursor_survives_purge(client):
    # Codex P2-1 (round 3): when the retention purge removed every row
    # for a tenant, MAX(tenant_seq)+1 restarted that tenant's cursor at
    # 1, so a client reconnecting with an older cursor missed the new
    # events (no resync signalled, replay and live both skipped them).
    # The counter now lives in tenant_cursors, which purges never touch.
    _register_and_approve_worker(client)
    task = client.post(
        "/tasks", json={"agent_id": "worker-a", "title": "t"},
        headers={"X-API-Key": TENANT_KEY},
    ).json()
    client.post(
        f"/tasks/{task['task_id']}/messages",
        json={
            "sender_agent_id": "worker-a",
            "recipient_agent_id": "worker-a",
            "event_type": "note",
            "payload": {"text": "before purge"},
        },
        headers={"X-API-Key": TENANT_KEY},
    )
    db.purge_hub_events_older_than(0)
    client.post(
        f"/tasks/{task['task_id']}/messages",
        json={
            "sender_agent_id": "worker-a",
            "recipient_agent_id": "worker-a",
            "event_type": "note",
            "payload": {"text": "after purge"},
        },
        headers={"X-API-Key": TENANT_KEY},
    )
    body = client.get("/events", headers={"X-API-Key": TENANT_KEY}).json()
    assert [e["seq"] for e in body["events"]] == [6]
    # A client at cursor 5 replays the new event normally (no resync
    # needed: nothing was skipped); a cursor ahead of latest resyncs.
    assert client.get("/events?since=5", headers={"X-API-Key": TENANT_KEY}).json()["resync"] is False
    assert client.get("/events?since=999", headers={"X-API-Key": TENANT_KEY}).json()["resync"] is True
    assert db.hub_event_seq_is_outside_retention(TENANT, 999) is True


def test_codex3_tenant_seq_allocation_is_serialized():
    # Codex P2-2 (round 3): two concurrent writers could both read the
    # same MAX(tenant_seq) before either inserted and commit duplicate
    # cursors. Allocation is now a single atomic upsert on
    # tenant_cursors; 40 concurrent inserts must come out dense 1..40
    # with no duplicates and no IntegrityError.
    import threading

    from app.storage import now_iso

    errors = []

    def _insert_batch(n):
        try:
            with db.connect() as conn:
                for i in range(5):
                    db.insert_hub_event(
                        conn, tenant_id=TENANT, task_id="t",
                        event_type="task.message",
                        envelope={
                            "idempotency_key": f"race-{n}-{i}",
                            "created_at": now_iso(),
                        },
                    )
                conn.commit()
        except Exception as exc:  # noqa: BLE001 -- collected, asserted below
            errors.append(exc)

    threads = [threading.Thread(target=_insert_batch, args=(n,)) for n in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    seqs = sorted(r["tenant_seq"] for r in db.list_hub_events_after(0, tenant_id=TENANT))
    assert seqs == list(range(1, 41))


def test_codex3_agent_status_events_chain_under_races(client):
    # Codex P2-3 (round 3): overlapping approve/suspend could both read
    # the same `from` status before either wrote, so the later event
    # reported a stale `from` (or none at all). The status change is now
    # a CAS with a bounded retry, so the emitted events must always form
    # one valid chain whatever the interleaving: each event's `from` is
    # the previous event's `to`, no event has from == to, and the final
    # agent status equals the last event's `to`.
    import threading

    _register_and_approve_worker(client)
    results = []
    barrier = threading.Barrier(4)

    def _race(target):
        barrier.wait(timeout=10)
        results.append(
            db.set_agent_status("worker-a", target, tenant_id=TENANT)
        )

    for _round in range(10):
        threads = [
            threading.Thread(target=_race, args=(t,))
            for t in ("Active", "Suspended", "Active", "Suspended")
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
    assert results and all(results)
    rows = [
        json.loads(r["envelope_json"])
        for r in db.list_hub_events_after(0, tenant_id=TENANT)
        if r["event_type"] == "agent.status.changed"
    ]
    assert rows[0]["payload"] == {"agent_id": "worker-a", "from": "Pending", "to": "Active"}
    for prev, cur in zip(rows, rows[1:]):
        assert cur["payload"]["from"] == prev["payload"]["to"]
        assert cur["payload"]["from"] != cur["payload"]["to"]
    assert db.get_agent("worker-a", tenant_id=TENANT)["status"] == rows[-1]["payload"]["to"]
