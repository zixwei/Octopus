"""participant_agent_ids: true 1:1 vs shared task (ledger) distinction."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app import main


def _task(**kw):
    base = {"task_id": "t1", "agent_id": "muse",
            "created_by_agent_id": "console"}
    base.update(kw)
    return base


def test_pure_pair(monkeypatch):
    monkeypatch.setattr(main.bus, "list_for_task", lambda tid: [
        {"sender_agent_id": "console", "recipient_agent_id": "muse"},
        {"sender_agent_id": "muse", "recipient_agent_id": "console"},
    ])
    assert main._participant_agent_ids(_task()) == ["console", "muse"]


def test_third_party_speaker_included(monkeypatch):
    monkeypatch.setattr(main.bus, "list_for_task", lambda tid: [
        {"sender_agent_id": "guse", "recipient_agent_id": "muse"},
    ])
    ids = main._participant_agent_ids(
        _task(created_by_agent_id="guse"))
    assert ids == ["guse", "muse"]


def test_empty_and_none_dropped(monkeypatch):
    monkeypatch.setattr(main.bus, "list_for_task", lambda tid: [
        {"sender_agent_id": "", "recipient_agent_id": None},
    ])
    assert main._participant_agent_ids(
        _task(created_by_agent_id=None)) == ["muse"]


def test_with_participants_copies(monkeypatch):
    monkeypatch.setattr(main.bus, "list_for_task", lambda tid: [])
    task = _task()
    out = main._with_participants(task)
    assert out["participant_agent_ids"] == ["console", "muse"]
    assert "participant_agent_ids" not in task


def test_message_third_party_with_console_creator(monkeypatch):
    monkeypatch.setattr(main.bus, "list_for_task", lambda tid: [
        {"sender_agent_id": "console", "recipient_agent_id": "muse"},
        {"sender_agent_id": "muse", "recipient_agent_id": "wuse"},
    ])
    assert main._participant_agent_ids(_task()) == [
        "console", "muse", "wuse"]


def test_batch_one_query_shape(monkeypatch, tmp_path):
    from app import config, storage
    db_path = tmp_path / "parts.db"
    monkeypatch.setattr(config, "DATABASE_PATH", str(db_path))
    storage.init_db()
    # batch path must not call per-task list_for_task
    def boom(tid):
        raise AssertionError("per-task query")
    monkeypatch.setattr(main.bus, "list_for_task", boom)
    out = main._with_participants_batch([_task()])
    assert out[0]["participant_agent_ids"] == ["console", "muse"]


def test_console_send_guard_409_third_party(monkeypatch):
    import pytest
    from fastapi import HTTPException
    monkeypatch.setattr(main.bus, "list_for_task", lambda tid: [
        {"sender_agent_id": "guse", "recipient_agent_id": "muse"},
    ])
    with pytest.raises(HTTPException) as exc:
        main._assert_direct_console_send(
            _task(created_by_agent_id="guse"), "muse")
    assert exc.value.status_code == 409


def test_console_send_guard_409_third_party_recipient(monkeypatch):
    import pytest
    from fastapi import HTTPException
    monkeypatch.setattr(main.bus, "list_for_task", lambda tid: [
        {"sender_agent_id": "console", "recipient_agent_id": "muse"},
    ])
    with pytest.raises(HTTPException) as exc:
        main._assert_direct_console_send(_task(), "wuse")
    assert exc.value.status_code == 409


def test_console_send_guard_pure_pair_ok(monkeypatch):
    monkeypatch.setattr(main.bus, "list_for_task", lambda tid: [
        {"sender_agent_id": "console", "recipient_agent_id": "muse"},
        {"sender_agent_id": "muse", "recipient_agent_id": "console"},
    ])
    main._assert_direct_console_send(_task(), "muse")


def test_console_send_endpoint_409_shared_and_200_pure(tmp_path, monkeypatch):
    import json as _json
    from conftest import admit_agent
    from fastapi.testclient import TestClient
    from app import config, storage
    from app.identity.keyhash import hash_key_map
    from app.messaging import now_iso

    db_path = tmp_path / "guard.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS",
                       _json.dumps(hash_key_map({"key-a": "tenant-a"})))
    monkeypatch.setenv("AI_FLEET_TENANT_SEND_AS",
                       _json.dumps({"tenant-a": ["console"]}))
    monkeypatch.setattr(config, "DATABASE_PATH", str(db_path))
    storage.init_db()
    from app.main import app
    c = TestClient(app)
    admin = {"X-API-Key": "key-a"}
    storage.insert_agent("console", "tenant-a", "CONSOLE",
                         "http://console", [], "Pending", now_iso())
    admit_agent(c, "key-a", "console", account_ref="guard-console")
    for agent_id in ("muse", "guse"):
        r = c.post("/agents", json={"agent_id": agent_id,
                                    "name": agent_id.upper(),
                                    "endpoint": f"http://{agent_id}"},
                   headers=admin)
        assert r.status_code == 200, r.text
        admit_agent(c, "key-a", agent_id, account_ref=f"guard-{agent_id}")
    r = c.post("/tasks", json={"agent_id": "muse", "title": "chat"},
               headers=admin)
    assert r.status_code == 200, r.text
    tid = r.json()["task_id"]
    # pure pair console send: 200
    r = c.post(f"/tasks/{tid}/messages", json={
        "sender_agent_id": "console", "recipient_agent_id": "muse",
        "event_type": "task.body", "payload": {"text": "hi"},
    }, headers=admin)
    assert r.status_code == 200, r.text
    # third party joins via direct storage insert, then console send: 409
    from app.messaging import build_envelope
    storage.insert_message(build_envelope(
        tenant_id="tenant-a", sender_agent_id="guse",
        recipient_agent_id="muse", task_id=tid,
        event_type="reply", payload={"text": "joined"}))
    r = c.post(f"/tasks/{tid}/messages", json={
        "sender_agent_id": "console", "recipient_agent_id": "muse",
        "event_type": "task.body", "payload": {"text": "secret"},
    }, headers=admin)
    assert r.status_code == 409, r.text
    msgs = c.get(f"/tasks/{tid}/messages", headers=admin).json()
    texts = [m.get("payload", {}).get("text") for m in msgs]
    assert "secret" not in texts
    # bootstrap rows carry participants incl third party
    boot = c.get("/bootstrap", headers=admin)
    assert boot.status_code == 200, boot.text
    rows = boot.json().get("tasks") or []
    row = next((x for x in rows if x.get("task_id") == tid), None)
    assert row is not None and "guse" in row["participant_agent_ids"]


def test_console_send_recipient_third_party_409(tmp_path, monkeypatch):
    import json as _json
    from conftest import admit_agent
    from fastapi.testclient import TestClient
    from app import config, storage
    from app.identity.keyhash import hash_key_map
    from app.messaging import now_iso

    db_path = tmp_path / "guard2.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS",
                       _json.dumps(hash_key_map({"key-a": "tenant-a"})))
    monkeypatch.setenv("AI_FLEET_TENANT_SEND_AS",
                       _json.dumps({"tenant-a": ["console"]}))
    monkeypatch.setattr(config, "DATABASE_PATH", str(db_path))
    storage.init_db()
    from app.main import app
    c = TestClient(app)
    admin = {"X-API-Key": "key-a"}
    storage.insert_agent("console", "tenant-a", "CONSOLE",
                         "http://console", [], "Pending", now_iso())
    admit_agent(c, "key-a", "console", account_ref="guard2-console")
    for agent_id in ("muse", "wuse"):
        r = c.post("/agents", json={"agent_id": agent_id,
                                    "name": agent_id.upper(),
                                    "endpoint": f"http://{agent_id}"},
                   headers=admin)
        assert r.status_code == 200, r.text
        admit_agent(c, "key-a", agent_id, account_ref=f"guard2-{agent_id}")
    r = c.post("/tasks", json={"agent_id": "muse", "title": "chat"},
               headers=admin)
    tid = r.json()["task_id"]
    # NULL creator pure pair: 200 (B-FB-R5)
    r = c.post(f"/tasks/{tid}/messages", json={
        "sender_agent_id": "console", "recipient_agent_id": "muse",
        "event_type": "task.body", "payload": {"text": "hi"},
    }, headers=admin)
    assert r.status_code == 200, r.text
    # recipient third party: 409, not stored
    r = c.post(f"/tasks/{tid}/messages", json={
        "sender_agent_id": "console", "recipient_agent_id": "wuse",
        "event_type": "task.body", "payload": {"text": "leak"},
    }, headers=admin)
    assert r.status_code == 409, r.text
    msgs = c.get(f"/tasks/{tid}/messages", headers=admin).json()
    assert "leak" not in [m.get("payload", {}).get("text") for m in msgs]


def _guard_setup(tmp_path, monkeypatch, db_name, tag, agents):
    import json as _json
    from conftest import admit_agent
    from fastapi.testclient import TestClient
    from app import config, storage
    from app.identity.keyhash import hash_key_map
    from app.messaging import now_iso

    db_path = tmp_path / db_name
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS",
                       _json.dumps(hash_key_map({"key-a": "tenant-a"})))
    monkeypatch.setenv("AI_FLEET_TENANT_SEND_AS",
                       _json.dumps({"tenant-a": ["console"]}))
    monkeypatch.setattr(config, "DATABASE_PATH", str(db_path))
    storage.init_db()
    from app.main import app
    c = TestClient(app)
    admin = {"X-API-Key": "key-a"}
    storage.insert_agent("console", "tenant-a", "CONSOLE",
                         "http://console", [], "Pending", now_iso())
    admit_agent(c, "key-a", "console", account_ref=f"{tag}-console")
    for agent_id in agents:
        r = c.post("/agents", json={"agent_id": agent_id,
                                    "name": agent_id.upper(),
                                    "endpoint": f"http://{agent_id}"},
                   headers=admin)
        assert r.status_code == 200, r.text
        admit_agent(c, "key-a", agent_id, account_ref=f"{tag}-{agent_id}")
    return c, admin, storage


def test_console_send_empty_creator_and_legacy_rows_200(tmp_path, monkeypatch):
    # B-FB-R5: '' creator + '' sender/recipient legacy rows are falsy
    # parties, not third parties; pure pair console send stays 200.
    c, admin, storage = _guard_setup(
        tmp_path, monkeypatch, "guard3.db", "guard3", ("muse",))
    r = c.post("/tasks", json={"agent_id": "muse", "title": "chat"},
               headers=admin)
    assert r.status_code == 200, r.text
    tid = r.json()["task_id"]
    with storage.connect() as conn:
        conn.execute(
            "UPDATE tasks SET created_by_agent_id = '' WHERE task_id = ?",
            (tid,))
        for i, (sender, recipient) in enumerate(
                (("", "muse"), ("console", ""), ("", ""))):
            conn.execute(
                "INSERT INTO messages (idempotency_key, message_id,"
                " event_id, task_id, tenant_id, sender_agent_id,"
                " recipient_agent_id, event_type, payload, created_at)"
                " VALUES (?, ?, ?, ?, 'tenant-a', ?, ?, 'reply', '{}',"
                " '2026-12-20T00:00:00Z')",
                (f"legacy-{i}", f"legacy-msg-{i}", f"legacy-ev-{i}", tid,
                 sender, recipient))
        conn.commit()
    r = c.post(f"/tasks/{tid}/messages", json={
        "sender_agent_id": "console", "recipient_agent_id": "muse",
        "event_type": "task.body", "payload": {"text": "hi"},
    }, headers=admin)
    assert r.status_code == 200, r.text
    msgs = c.get(f"/tasks/{tid}/messages", headers=admin).json()
    assert "hi" in [m.get("payload", {}).get("text") for m in msgs]


def test_concurrent_third_party_join_serialized_by_guard(
        tmp_path, monkeypatch):
    # B-TEST-R2 race regression: a third party joining while the guard
    # transaction is in flight must not interleave. BEGIN IMMEDIATE
    # serializes the join after the guarded console send commits; a
    # join that lands first makes the guarded send 409-equivalent
    # (ThirdPartyParticipantError) with no console message stored.
    import threading

    import pytest
    from app import config, storage
    from app.messaging import build_envelope

    db_path = tmp_path / "guard4.db"
    monkeypatch.setattr(config, "DATABASE_PATH", str(db_path))
    storage.init_db()
    with storage.connect() as conn:
        conn.execute(
            "INSERT INTO tasks (task_id, tenant_id, agent_id, title,"
            " status, created_by_agent_id, created_at, updated_at)"
            " VALUES ('t-race', 'tenant-a', 'muse', 'chat', 'submitted',"
            " NULL, '2026-12-20T00:00:00Z', '2026-12-20T00:00:00Z')")
        conn.commit()

    entered = threading.Event()
    release = threading.Event()
    real_insert_row = storage._insert_message_row

    def pausing_insert_row(conn, envelope):
        if envelope["sender_agent_id"] == "console":
            entered.set()
            assert release.wait(timeout=30)
        return real_insert_row(conn, envelope)

    monkeypatch.setattr(storage, "_insert_message_row", pausing_insert_row)
    results = {}

    def guarded_send():
        try:
            storage.insert_message(build_envelope(
                tenant_id="tenant-a", sender_agent_id="console",
                recipient_agent_id="muse", task_id="t-race",
                event_type="task.body", payload={"text": "secret"}),
                direct_guard_agent_id="muse")
            results["console"] = "stored"
        except storage.ThirdPartyParticipantError:
            results["console"] = "409"

    def third_party_join():
        storage.insert_message(build_envelope(
            tenant_id="tenant-a", sender_agent_id="guse",
            recipient_agent_id="muse", task_id="t-race",
            event_type="reply", payload={"text": "joined"}))
        results["guse"] = "stored"

    a = threading.Thread(target=guarded_send)
    a.start()
    assert entered.wait(timeout=30), "guarded send never reached insert"
    b = threading.Thread(target=third_party_join)
    b.start()
    b.join(timeout=2)
    try:
        # Join must still be blocked behind the guard transaction's
        # write lock; if it completed here, it interleaved into the
        # guard window.
        assert b.is_alive(), "third-party join interleaved into guard txn"
        assert "guse" not in results
    finally:
        release.set()
    a.join(timeout=30)
    b.join(timeout=30)
    assert not a.is_alive() and not b.is_alive()
    assert results == {"console": "stored", "guse": "stored"}

    # Join landed: a later guarded console send is refused, not stored.
    with pytest.raises(storage.ThirdPartyParticipantError):
        storage.insert_message(build_envelope(
            tenant_id="tenant-a", sender_agent_id="console",
            recipient_agent_id="muse", task_id="t-race",
            event_type="task.body", payload={"text": "after-join"}),
            direct_guard_agent_id="muse")
    with storage.connect() as conn:
        texts = [row[0] for row in conn.execute(
            "SELECT payload FROM messages WHERE task_id = 't-race'"
            " AND sender_agent_id = 'console'").fetchall()]
    assert any("secret" in t for t in texts)
    assert not any("after-join" in t for t in texts)


def test_batch_degraded_rows_no_crash(monkeypatch, tmp_path):
    from app import config, storage
    db_path = tmp_path / "degraded.db"
    monkeypatch.setattr(config, "DATABASE_PATH", str(db_path))
    storage.init_db()
    out = main._with_participants_batch(
        [{"agent_id": "muse"}, "junk",
         {"task_id": "t1", "agent_id": "muse",
          "created_by_agent_id": "console"}])
    assert out[0]["participant_agent_ids"] == ["muse"]
    assert out[1] == "junk"
    assert out[2]["participant_agent_ids"] == ["console", "muse"]


def test_idempotent_retry_after_third_party_join(tmp_path, monkeypatch):
    from app import config, storage
    from app.messaging import build_envelope
    db_path = tmp_path / "idem.db"
    monkeypatch.setattr(config, "DATABASE_PATH", str(db_path))
    storage.init_db()
    env = build_envelope(
        tenant_id="tenant-a", sender_agent_id="console",
        recipient_agent_id="muse", task_id="t-idem",
        event_type="task.body", payload={"text": "hi"},
        client_idempotency_key="idem-1")
    assert storage.insert_message(
        dict(env), direct_guard_agent_id="muse") is True
    storage.insert_message(build_envelope(
        tenant_id="tenant-a", sender_agent_id="guse",
        recipient_agent_id="muse", task_id="t-idem",
        event_type="reply", payload={"text": "joined"}))
    # same envelope retry after join: dup False, not 409
    assert storage.insert_message(
        dict(env), direct_guard_agent_id="muse") is False
