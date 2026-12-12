"""agent_connect.py inbox must keep the #91 read-message capability:
listing open tasks alone hides a DM's text, which lives in the task.body
message. Inbox fetches each open task's messages and surfaces the text."""
import importlib.util
import json
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "agent_connect.py"


def _load():
    spec = importlib.util.spec_from_file_location("agent_connect", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_inbox_reads_task_messages(monkeypatch, capsys):
    mod = _load()
    mod.AGENT_ID = "xuse"
    calls = []

    def fake_request(method, path, body=None, hub=None, key=None):
        calls.append((method, path))
        if path == "/tasks":
            return 200, [
                {"task_id": "t1", "agent_id": "xuse", "status": "submitted",
                 "title": "ping"},
                {"task_id": "t2", "agent_id": "muse", "status": "submitted",
                 "title": "not mine"},
                {"task_id": "t3", "agent_id": "xuse", "status": "completed",
                 "title": "done"},
            ]
        if path == "/group-chats":
            return 200, []
        if path == "/tasks/t1/messages":
            return 200, [
                {"sender_agent_id": "muse", "recipient_agent_id": "xuse",
                 "event_type": "task.body",
                 "payload": {"text": "ping 12345"}},
                {"sender_agent_id": "muse", "recipient_agent_id": "xuse",
                 "event_type": "task.message",
                 "payload": json.dumps({"text": "second line"})},
            ]
        raise AssertionError(path)

    monkeypatch.setattr(mod, "request", fake_request)
    assert mod.cmd_inbox(None) == 0
    out = json.loads(capsys.readouterr().out)
    assert [t["task_id"] for t in out["open_tasks"]] == ["t1"]
    texts = [m["text"] for m in out["open_tasks"][0]["messages"]]
    assert texts == ["ping 12345", "second line"]
    assert ("GET", "/tasks/t1/messages") in calls


def test_inbox_message_fetch_failure_surfaces(monkeypatch, capsys):
    mod = _load()
    mod.AGENT_ID = "xuse"

    def fake_request(method, path, body=None, hub=None, key=None):
        if path == "/tasks":
            return 200, [{"task_id": "t1", "agent_id": "xuse",
                          "status": "working", "title": "ping"}]
        if path == "/group-chats":
            return 200, []
        return 500, {"detail": "boom"}

    monkeypatch.setattr(mod, "request", fake_request)
    assert mod.cmd_inbox(None) == 1
    assert "boom" in capsys.readouterr().out
