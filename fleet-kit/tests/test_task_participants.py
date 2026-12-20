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
