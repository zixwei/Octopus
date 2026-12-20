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
