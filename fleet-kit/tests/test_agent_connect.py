"""agent_connect.py inbox must keep the #91 read-message capability:
listing open tasks alone hides a DM's text, which lives in the task.body
message. Inbox fetches each open task's messages and surfaces the text.
It must also surface tasks I sent (created_by_agent_id == me) with their
messages, or the DM sender can never read the reply (#90 review)."""
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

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


class _FakeHub:
    """Minimal Hub stand-in: POST /tasks stamps created_by_agent_id from
    the caller's identity (mod.AGENT_ID, as the real Hub derives it from
    the agent credential) and stores body as a task.body message."""

    def __init__(self, mod):
        self.mod = mod
        self.tasks = []
        self.messages = {}

    def request(self, method, path, body=None, hub=None, key=None):
        if method == "POST" and path == "/tasks":
            task = {"task_id": f"t{len(self.tasks) + 1}",
                    "agent_id": body["agent_id"], "title": body["title"],
                    "status": "submitted",
                    "created_by_agent_id": self.mod.AGENT_ID}
            self.tasks.append(task)
            self.messages[task["task_id"]] = [{
                "sender_agent_id": self.mod.AGENT_ID,
                "recipient_agent_id": body["agent_id"],
                "event_type": "task.body",
                "payload": {"text": body["body"]},
            }]
            return 200, task
        if method == "GET" and path == "/tasks":
            return 200, [dict(t) for t in self.tasks]
        if method == "GET" and path == "/group-chats":
            return 200, []
        if path.startswith("/tasks/") and path.endswith("/messages"):
            task_id = path.split("/")[2]
            if method == "GET":
                return 200, list(self.messages.get(task_id, []))
            if method == "POST":
                self.messages[task_id].append({
                    "sender_agent_id": body["sender_agent_id"],
                    "recipient_agent_id": None,
                    "event_type": body["event_type"],
                    "payload": body["payload"],
                })
                return 200, {"ok": True}
        raise AssertionError((method, path))


def test_dm_roundtrip_sender_reads_reply(monkeypatch, capsys):
    mod = _load()
    monkeypatch.setattr(mod, "request", _FakeHub(mod).request)
    long_dm = "please review the full plan: " + "x" * 120
    long_reply = "reviewed, here is the whole answer: " + "y" * 120
    assert len(long_dm) > 80 and len(long_reply) > 80

    # A DMs B; the title is truncated to 80 chars, the body is not.
    mod.AGENT_ID = "agent-a"
    assert mod.cmd_dm(SimpleNamespace(agent="agent-b", text=long_dm)) == 0
    task_id = json.loads(capsys.readouterr().out)["task_id"]

    # B's inbox shows the full DM text, not the truncated title.
    mod.AGENT_ID = "agent-b"
    assert mod.cmd_inbox(None) == 0
    out = json.loads(capsys.readouterr().out)
    assert [t["task_id"] for t in out["open_tasks"]] == [task_id]
    assert out["sent_tasks"] == []
    assert [m["text"] for m in out["open_tasks"][0]["messages"]] == [long_dm]

    # B replies; A reads the full reply back via inbox sent_tasks and
    # via the messages command.
    assert mod.cmd_reply(SimpleNamespace(task_id=task_id,
                                         text=long_reply)) == 0
    capsys.readouterr()
    mod.AGENT_ID = "agent-a"
    assert mod.cmd_inbox(None) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["open_tasks"] == []
    assert [t["task_id"] for t in out["sent_tasks"]] == [task_id]
    texts = [m["text"] for m in out["sent_tasks"][0]["messages"]]
    assert texts == [long_dm, long_reply]

    assert mod.cmd_messages(SimpleNamespace(task_id=task_id)) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["task_id"] == task_id
    assert [m["text"] for m in out["messages"]] == [long_dm, long_reply]


def test_messages_error_path_surfaces(monkeypatch, capsys):
    # Non-participant 403 (Hub participant check) and unknown-task 404
    # must surface as a nonzero exit with the Hub detail, not empty text.
    mod = _load()
    for status, detail in (
        (403, "agent is not a participant of this task"),
        (404, "task not found"),
    ):
        monkeypatch.setattr(
            mod, "request",
            lambda *a, s=status, d=detail, **k: (s, {"detail": d}))
        assert mod.cmd_messages(SimpleNamespace(task_id="t9")) == 1
        assert detail in capsys.readouterr().out


def test_inbox_self_dm_not_duplicated(monkeypatch, capsys):
    mod = _load()
    monkeypatch.setattr(mod, "request", _FakeHub(mod).request)
    mod.AGENT_ID = "agent-a"
    assert mod.cmd_dm(SimpleNamespace(agent="agent-a", text="note to self")) == 0
    task_id = json.loads(capsys.readouterr().out)["task_id"]
    assert mod.cmd_inbox(None) == 0
    out = json.loads(capsys.readouterr().out)
    assert [t["task_id"] for t in out["open_tasks"]] == [task_id]
    assert out["sent_tasks"] == []


def test_request_carries_serveo_skip_warning_header(monkeypatch):
    """#95 follow-up R4: serveo anonymous tunnels show a browser warning
    page; API requests must carry serveo-skip-browser-warning or redeem /
    heartbeat via a serveo address can be answered by the warning page."""
    mod = _load()
    captured = {}

    class FakeResp:
        status = 200

        def read(self):
            return b"{}"

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    class FakeOpener:
        def open(self, req, timeout=None):
            captured["headers"] = dict(req.header_items())
            return FakeResp()

    monkeypatch.setattr(
        mod.urllib.request, "build_opener", lambda *a, **k: FakeOpener())
    status, _ = mod.request("POST", "/agents/redeem", {"code": "x"},
                            hub="https://x.serveousercontent.com")
    assert status == 200
    # urllib capitalizes header names.
    assert captured["headers"].get("Serveo-skip-browser-warning") == "true"
