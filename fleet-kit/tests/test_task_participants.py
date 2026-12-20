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
