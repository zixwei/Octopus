"""Cue-only Octopus wake bridge: untrusted wake -> authenticated Hub reads.

Tests use a fake Hub; they never contact the configured Hub or read its key.
"""
import importlib.util
import json
import os
from pathlib import Path
import threading
import urllib.request

import pytest


SCRIPT = (Path(__file__).resolve().parents[1] / "scripts"
          / "cue_octopus_bridge.py")
SPEC = importlib.util.spec_from_file_location("cue_octopus_bridge_test", SCRIPT)
bridge_module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(bridge_module)

HUB = "https://octopus-hub.tail0ac420.ts.net"
STATE = {
    "hub": HUB,
    "tenant_id": "demo-tenant",
    "agent_id": "cue",
    "agent_key": "test-only-key",
}


def _task(task_id="T-1", **overrides):
    row = {
        "task_id": task_id,
        "tenant_id": "demo-tenant",
        "agent_id": "cue",
        "created_by_agent_id": "owner",
        "status": "working",
        "title": "approved task title",
    }
    row.update(overrides)
    return row


def _delivery(delivery_id="D-1", task_id="T-1", recipient="cue",
              kind="dispatch", ref_id="T-1", status="pending"):
    return {
        "delivery_id": delivery_id,
        "tenant_id": "demo-tenant",
        "task_id": task_id,
        "recipient_agent_id": recipient,
        "kind": kind,
        "ref_id": ref_id,
        "status": status,
    }


def _message(message_id, *, task_id="T-1", sender="wuse", recipient="cue",
             event_type="reply", text="message from authenticated Hub"):
    return {
        "message_id": message_id,
        "task_id": task_id,
        "tenant_id": "demo-tenant",
        "sender_agent_id": sender,
        "recipient_agent_id": recipient,
        "event_type": event_type,
        "payload": {"text": text},
    }


class FakeHub:
    def __init__(self, tasks=None, messages=None, deliveries=None):
        self.tasks = tasks or {}
        self.messages = messages or {}
        self.deliveries = deliveries or {}
        self.calls = []
        self.ack_statuses = {}

    def request(self, method, path, body=None, hub=None, key=None, timeout=30):
        self.calls.append((method, path, body, hub, key, timeout))
        assert hub == HUB
        assert key == STATE["agent_key"]
        if method == "GET" and path.startswith("/tasks/"):
            rest = path[len("/tasks/"):]
            if rest.endswith("/messages"):
                task_id = rest[:-len("/messages")]
                return (200, self.messages[task_id]) if task_id in self.messages else (404, {})
            if rest.endswith("/ledger"):
                task_id = rest[:-len("/ledger")]
                if task_id not in self.tasks:
                    return 404, {}
                return 200, {"task_id": task_id,
                             "deliveries": self.deliveries.get(task_id, [])}
            task_id = rest
            return (200, self.tasks[task_id]) if task_id in self.tasks else (404, {})
        if method == "POST" and path.startswith("/deliveries/") and path.endswith("/ack"):
            delivery_id = path[len("/deliveries/"):-len("/ack")]
            status = self.ack_statuses.get(delivery_id, 200)
            if status == 200:
                matched = None
                for rows in self.deliveries.values():
                    for row in rows:
                        if row["delivery_id"] == delivery_id:
                            row["status"] = "acked"
                            matched = dict(row)
                return 200, {"stored": True, "delivery": matched}
            return status, {"detail": "simulated ack failure"}
        raise AssertionError(f"unexpected Hub request: {method} {path}")


def _make_bridge(tmp_path, fake_hub, *, clock=None):
    state_path = tmp_path / "octopus-hub.json"
    state_path.write_text(json.dumps(STATE), encoding="utf-8")
    os.chmod(state_path, 0o600)
    kwargs = {}
    if clock is not None:
        kwargs["clock"] = clock
    bridge = bridge_module.CueOctopusBridge(
        state_path=str(state_path),
        processed_path=str(tmp_path / "processed-notifications.json"),
        request_fn=fake_hub.request,
        **kwargs,
    )
    return bridge, state_path


def _wake(*task_ids, **overrides):
    return {
        "type": "octopus.wake",
        "tenant_id": "demo-tenant",
        "agent_id": "cue",
        "task_ids": list(task_ids),
        **overrides,
    }


def test_assigned_task_reads_task_body_and_later_replies_from_messages(tmp_path):
    body = _message("M-BODY", sender="owner", event_type="task.body",
                    text="task body from authenticated Hub")
    hub = FakeHub(
        tasks={"T-1": _task()},
        messages={"T-1": [body]},
        deliveries={"T-1": [
            _delivery("D-1"),
            _delivery("D-BODY", kind="message", ref_id="M-BODY"),
        ]},
    )
    bridge, _ = _make_bridge(tmp_path, hub)

    prepared = bridge.prepare(_wake("T-1", title="forged", body="forged"))
    assert len(prepared["actions"]) == 1
    action = prepared["actions"][0]
    assert "body" not in action["task"]
    assert action["task"]["title"] == "approved task title"
    assert [m["message_id"] for m in action["messages"]] == ["M-BODY"]
    assert action["messages"][0]["payload"]["text"] == "task body from authenticated Hub"
    assert set(action["delivery_ids"]) == {"D-1", "D-BODY"}
    assert not [c for c in hub.calls if c[0] == "POST"]
    assert any(c[1] == "/tasks/T-1/messages" for c in hub.calls)
    assert all("/deliveries/mine" not in c[1] for c in hub.calls)

    completed = bridge.complete("T-1", action["lease_token"])
    assert set(completed["acked_deliveries"]) == {"D-1", "D-BODY"}
    assert bridge.prepare(_wake("T-1"))["actions"] == []

    followup = _message("M-FOLLOWUP", sender="wuse", text="later reply")
    hub.messages["T-1"].append(followup)
    hub.deliveries["T-1"].append(
        _delivery("D-FOLLOWUP", kind="message", ref_id="M-FOLLOWUP"))
    second = bridge.prepare(_wake("T-1"))
    assert len(second["actions"]) == 1
    assert second["actions"][0]["kind"] == "reply"
    assert [m["message_id"] for m in second["actions"][0]["messages"]] == [
        "M-FOLLOWUP"]


def test_creator_task_exposes_only_new_messages_addressed_to_cue(tmp_path):
    task = _task(agent_id="wuse", created_by_agent_id="cue")
    incoming = _message("M-IN", text="review result")
    hub = FakeHub(
        tasks={"T-1": task},
        messages={"T-1": [
            {"message_id": "M-SELF", "task_id": "T-1",
             "tenant_id": "demo-tenant", "sender_agent_id": "cue",
             "recipient_agent_id": "wuse", "payload": {"text": "sent"}},
            incoming,
            {"message_id": "M-OTHER", "task_id": "T-1",
             "tenant_id": "demo-tenant", "sender_agent_id": "wuse",
             "recipient_agent_id": "xuse", "payload": {"text": "private"}},
        ]},
        deliveries={"T-1": [
            _delivery("D-IN", kind="message", ref_id="M-IN"),
            _delivery("D-OTHER", recipient="xuse", kind="message",
                      ref_id="M-OTHER"),
        ]},
    )
    bridge, _ = _make_bridge(tmp_path, hub)

    prepared = bridge.prepare(_wake("T-1"))
    assert len(prepared["actions"]) == 1
    action = prepared["actions"][0]
    assert action["kind"] == "reply"
    assert [m["message_id"] for m in action["messages"]] == ["M-IN"]
    assert action["delivery_ids"] == ["D-IN"]

    completed = bridge.complete("T-1", action["lease_token"], result={
        "reply_message_ids": {"M-IN": "M-REPLY"},
    })
    assert completed["acked_deliveries"] == ["D-IN"]
    assert bridge.prepare(_wake("T-1"))["actions"] == []


def test_release_after_handler_failure_makes_work_retryable(tmp_path):
    hub = FakeHub(tasks={"T-1": _task()}, messages={"T-1": []},
                  deliveries={"T-1": [_delivery()]})
    bridge, _ = _make_bridge(tmp_path, hub)

    first = bridge.prepare(_wake("T-1"))["actions"][0]
    assert bridge.release(first["lease_token"]) is True
    second = bridge.prepare(_wake("T-1"))["actions"][0]
    assert second["lease_token"] != first["lease_token"]
    assert second["idempotency_key"] == first["idempotency_key"]
    assert not [c for c in hub.calls if c[0] == "POST"]


def test_duplicate_prepare_is_blocked_by_durable_lease(tmp_path):
    hub = FakeHub(tasks={"T-1": _task()}, messages={"T-1": []},
                  deliveries={"T-1": [_delivery()]})
    bridge, _ = _make_bridge(tmp_path, hub)

    first = bridge.prepare(_wake("T-1"))
    restarted, _ = _make_bridge(tmp_path, hub)
    second = restarted.prepare(_wake("T-1"))
    assert len(first["actions"]) == 1
    assert second["actions"] == []
    assert not [c for c in hub.calls if c[0] == "POST"]


def test_wrong_task_identity_fails_closed_before_ledger_or_ack(tmp_path):
    hub = FakeHub(tasks={"T-1": _task(task_id="T-OTHER")})
    bridge, _ = _make_bridge(tmp_path, hub)

    with pytest.raises(bridge_module.BridgeError, match="task identity"):
        bridge.prepare(_wake("T-1"))
    assert not any(c[1].endswith("/ledger") for c in hub.calls)
    assert not [c for c in hub.calls if c[0] == "POST"]


def test_wrong_tenant_and_non_cue_tasks_are_never_processed(tmp_path):
    other = _task("T-OTHER", agent_id="wuse", created_by_agent_id="owner")
    wrong_tenant = _task("T-BAD", tenant_id="other-tenant")
    hub = FakeHub(tasks={"T-OTHER": other, "T-BAD": wrong_tenant})
    bridge, _ = _make_bridge(tmp_path, hub)

    assert bridge.prepare(_wake("T-OTHER"))["actions"] == []
    with pytest.raises(bridge_module.BridgeError, match="tenant"):
        bridge.prepare(_wake("T-BAD"))
    assert not any(c[1].endswith("/ledger") for c in hub.calls)
    assert not [c for c in hub.calls if c[0] == "POST"]


def test_mismatched_wake_and_untrusted_url_are_rejected(tmp_path):
    hub = FakeHub()
    bridge, state_path = _make_bridge(tmp_path, hub)

    with pytest.raises(bridge_module.BridgeError, match="wake identity"):
        bridge.prepare(_wake("T-1", tenant_id="other-tenant"))
    state_path.write_text(json.dumps({**STATE, "hub": "https://evil.example"}),
                          encoding="utf-8")
    os.chmod(state_path, 0o600)
    with pytest.raises(bridge_module.BridgeError, match="Hub URL"):
        bridge.prepare(_wake("T-1"))
    assert hub.calls == []


def test_bad_delivery_rows_are_never_acked(tmp_path):
    hub = FakeHub(
        tasks={"T-1": _task()},
        messages={"T-1": []},
        deliveries={"T-1": [
            _delivery("D-OTHER-RECIPIENT", recipient="wuse"),
            _delivery("D-OTHER-TASK", task_id="T-2"),
            _delivery("D-ACKED", status="acked"),
            _delivery(delivery_id=""),
        ]},
    )
    bridge, _ = _make_bridge(tmp_path, hub)

    action = bridge.prepare(_wake("T-1"))["actions"][0]
    assert action["delivery_ids"] == []
    assert bridge.complete("T-1", action["lease_token"])["acked_deliveries"] == []
    assert not [c for c in hub.calls if c[0] == "POST"]


def test_failed_ack_is_retried_without_reprocessing_task(tmp_path):
    hub = FakeHub(tasks={"T-1": _task()}, messages={"T-1": []},
                  deliveries={"T-1": [_delivery()]})
    hub.ack_statuses["D-1"] = 503
    bridge, _ = _make_bridge(tmp_path, hub)
    action = bridge.prepare(_wake("T-1"))["actions"][0]

    with pytest.raises(bridge_module.BridgeError, match="ACK"):
        bridge.complete("T-1", action["lease_token"])
    restarted, _ = _make_bridge(tmp_path, hub)
    prepared = restarted.prepare(_wake("T-1"))
    assert prepared["actions"] == []
    assert prepared["ack_retries"][0]["retried"] == ["D-1"]
    assert [c[1] for c in hub.calls if c[0] == "POST"] == [
        "/deliveries/D-1/ack", "/deliveries/D-1/ack"]
    hub.ack_statuses["D-1"] = 200
    recovered = restarted.prepare(_wake("T-1"))
    assert recovered["actions"] == []
    assert recovered["ack_retries"][0]["errors"] == []
    assert restarted.store.read()["ack_pending"] == {}
    assert [c[1] for c in hub.calls if c[0] == "POST"] == [
        "/deliveries/D-1/ack", "/deliveries/D-1/ack",
        "/deliveries/D-1/ack"]


def test_store_is_private_and_legacy_processed_messages_are_kept(tmp_path):
    hub = FakeHub(
        tasks={"T-1": _task(agent_id="wuse", created_by_agent_id="cue")},
        messages={"T-1": [{
            "message_id": "M-OLD", "task_id": "T-1",
            "tenant_id": "demo-tenant", "sender_agent_id": "wuse",
            "recipient_agent_id": "cue", "payload": {"text": "old"},
        }]},
        deliveries={"T-1": [_delivery("D-OLD", kind="message",
                                      ref_id="M-OLD")]},
    )
    bridge, _ = _make_bridge(tmp_path, hub)
    processed_path = Path(bridge.processed_path)
    processed_path.write_text(json.dumps([{
        "task_id": "T-1", "message_id": "M-OLD",
        "processed_at": "2026-12-15T00:00:00Z",
        "reply_message_id": "M-REPLY",
    }]), encoding="utf-8")
    os.chmod(processed_path, 0o600)

    prepared = bridge.prepare(_wake("T-1"))
    assert prepared["actions"] == []
    assert [c[1] for c in hub.calls if c[0] == "POST"] == [
        "/deliveries/D-OLD/ack"]
    assert processed_path.stat().st_mode & 0o777 == 0o600
    stored = json.loads(processed_path.read_text(encoding="utf-8"))
    assert isinstance(stored, list)
    assert stored[0]["message_id"] == "M-OLD"


def test_process_wake_passes_stable_idempotency_key_to_handler(tmp_path):
    hub = FakeHub(
        tasks={"T-1": _task(agent_id="wuse", created_by_agent_id="cue")},
        messages={"T-1": [{
            "message_id": "M-ONCE", "task_id": "T-1",
            "tenant_id": "demo-tenant", "sender_agent_id": "wuse",
            "recipient_agent_id": "cue", "payload": {"text": "reply"},
        }]},
        deliveries={"T-1": [_delivery("D-ONCE", kind="message",
                                      ref_id="M-ONCE")]},
    )
    bridge, _ = _make_bridge(tmp_path, hub)
    seen = []

    def handler(action):
        seen.append(action["idempotency_key"])
        return {"reply_message_ids": {"M-ONCE": "M-REPLY"}}

    first = bridge_module.process_wake(_wake("T-1"), handler, bridge=bridge)
    second = bridge_module.process_wake(_wake("T-1"), handler, bridge=bridge)
    assert len(first["results"]) == 1
    assert second["results"] == []
    assert len(seen) == 1
    assert seen[0].startswith("octopus-message:")
    assert [c[1] for c in hub.calls if c[0] == "POST"] == [
        "/deliveries/D-ONCE/ack"]


def test_process_wake_handler_failure_releases_without_ack(tmp_path):
    hub = FakeHub(
        tasks={"T-1": _task(agent_id="wuse", created_by_agent_id="cue")},
        messages={"T-1": [{
            "message_id": "M-FAIL", "task_id": "T-1",
            "tenant_id": "demo-tenant", "sender_agent_id": "wuse",
            "recipient_agent_id": "cue", "payload": {"text": "reply"},
        }]},
        deliveries={"T-1": [_delivery("D-FAIL", kind="message",
                                      ref_id="M-FAIL")]},
    )
    bridge, _ = _make_bridge(tmp_path, hub)
    keys = []

    def fail(action):
        keys.append(action["idempotency_key"])
        raise RuntimeError("simulated handler failure")

    with pytest.raises(RuntimeError, match="simulated"):
        bridge_module.process_wake(_wake("T-1"), fail, bridge=bridge)
    retried = bridge.prepare(_wake("T-1"))["actions"][0]
    assert retried["idempotency_key"] == keys[0]
    assert not [c for c in hub.calls if c[0] == "POST"]


def test_expired_lease_can_be_reclaimed(tmp_path):
    now = [1000.0]
    hub = FakeHub(tasks={"T-1": _task()}, messages={"T-1": []},
                  deliveries={"T-1": [_delivery()]})
    bridge, _ = _make_bridge(tmp_path, hub, clock=lambda: now[0])
    bridge.lease_seconds = 10

    first = bridge.prepare(_wake("T-1"))["actions"][0]
    now[0] += 11
    second = bridge.prepare(_wake("T-1"))["actions"][0]
    assert second["lease_token"] != first["lease_token"]
    with pytest.raises(bridge_module.BridgeError, match="lease token"):
        bridge.complete("T-1", first["lease_token"])


def test_concurrent_workers_create_only_one_live_lease(tmp_path):
    hub = FakeHub(tasks={"T-1": _task()}, messages={"T-1": []},
                  deliveries={"T-1": [_delivery()]})
    first, _ = _make_bridge(tmp_path, hub)
    second, _ = _make_bridge(tmp_path, hub)
    results = [None, None]

    def prepare(index, bridge):
        results[index] = bridge.prepare(_wake("T-1"))

    threads = [threading.Thread(target=prepare, args=(0, first)),
               threading.Thread(target=prepare, args=(1, second))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=5)
    assert all(not thread.is_alive() for thread in threads)
    assert sum(len(result["actions"]) for result in results) == 1
    assert not [c for c in hub.calls if c[0] == "POST"]


def test_session_already_completed_message_is_recorded_and_only_acked(tmp_path):
    hub = FakeHub(
        tasks={"T-1": _task(agent_id="wuse", created_by_agent_id="cue")},
        messages={"T-1": [{
            "message_id": "M-DONE", "task_id": "T-1",
            "tenant_id": "demo-tenant", "sender_agent_id": "wuse",
            "recipient_agent_id": "cue", "payload": {"text": "done"},
        }]},
        deliveries={"T-1": [_delivery("D-DONE", kind="message",
                                      ref_id="M-DONE")]},
    )
    bridge, _ = _make_bridge(tmp_path, hub)

    result = bridge.prepare(_wake("T-1"),
                            already_handled_message_ids=["M-DONE"])
    assert result["actions"] == []
    assert result["ack_retries"][0]["retried"] == ["D-DONE"]
    state = bridge.store.read()
    assert bridge._processed_message(state, "T-1", "M-DONE")
    assert [c[1] for c in hub.calls if c[0] == "POST"] == [
        "/deliveries/D-DONE/ack"]


def test_default_transport_is_pinned_https_direct_and_refuses_redirects(
        tmp_path, monkeypatch):
    hub = FakeHub()
    bridge, _ = _make_bridge(tmp_path, hub)
    bridge.request_fn = None
    captured = {}

    class Response:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return b'{"ok":true}'

    class Opener:
        def open(self, request, timeout):
            captured["url"] = request.full_url
            captured["headers"] = request.headers
            captured["timeout"] = timeout
            return Response()

    def build_opener(*handlers):
        assert any(isinstance(h, urllib.request.ProxyHandler)
                   and h.proxies == {} for h in handlers)
        assert any(isinstance(h, bridge_module._NoRedirect)
                   for h in handlers)
        return Opener()

    monkeypatch.setattr(bridge_module.urllib.request, "build_opener",
                        build_opener)
    assert bridge._request("GET", "/health", timeout=7) == {"ok": True}
    assert captured["url"] == HUB + "/health"
    assert captured["headers"]["X-api-key"] == STATE["agent_key"]
    assert captured["timeout"] == 7
    assert bridge_module._NoRedirect().redirect_request(None, None, None,
                                                         None, None, None) is None


def test_event_list_is_bounded_and_deduplicated(tmp_path):
    hub = FakeHub(tasks={"T-1": _task()}, messages={"T-1": []},
                  deliveries={"T-1": [_delivery()]})
    bridge, _ = _make_bridge(tmp_path, hub)

    assert len(bridge.prepare(_wake("T-1", "T-1"))["actions"]) == 1
    with pytest.raises(bridge_module.BridgeError, match="too many"):
        bridge.prepare(_wake(*[f"T-{i}" for i in range(201)]))


def test_repeated_hub_message_rows_are_deduplicated(tmp_path):
    incoming = _message("M-DUP")
    hub = FakeHub(
        tasks={"T-1": _task()},
        messages={"T-1": [incoming, dict(incoming)]},
        deliveries={"T-1": [_delivery()]},
    )
    bridge, _ = _make_bridge(tmp_path, hub)

    action = bridge.prepare(_wake("T-1"))["actions"][0]
    assert [m["message_id"] for m in action["messages"]] == ["M-DUP"]


def test_assigned_task_processes_more_than_200_messages(tmp_path):
    messages = [_message(f"M-{i}", text=f"item {i}") for i in range(201)]
    hub = FakeHub(
        tasks={"T-1": _task()},
        messages={"T-1": messages},
        deliveries={"T-1": [_delivery()]},
    )
    bridge, _ = _make_bridge(tmp_path, hub)

    prepared = bridge.prepare(_wake("T-1"))
    assert len(prepared["actions"]) == 1
    assert len(prepared["actions"][0]["messages"]) == 201
    assert len({m["message_id"] for m in prepared["actions"][0]["messages"]}) == 201


def test_task_idempotency_key_is_stable_when_ledger_order_changes(tmp_path):
    hub = FakeHub(
        tasks={"T-1": _task()},
        messages={"T-1": []},
        deliveries={"T-1": [_delivery("D-A"), _delivery("D-B")]},
    )
    bridge, _ = _make_bridge(tmp_path, hub)

    first = bridge.prepare(_wake("T-1"))["actions"][0]
    first_key = first["idempotency_key"]
    bridge.complete("T-1", first["lease_token"])
    hub.deliveries["T-1"].reverse()

    second = bridge.prepare(_wake("T-1"))
    assert second["actions"] == []
    assert first_key.startswith("octopus-task:")


def test_pending_ack_is_retried_after_task_closes(tmp_path):
    hub = FakeHub(tasks={"T-1": _task()}, messages={"T-1": []},
                  deliveries={"T-1": [_delivery()]})
    hub.ack_statuses["D-1"] = 503
    bridge, _ = _make_bridge(tmp_path, hub)
    action = bridge.prepare(_wake("T-1"))["actions"][0]

    with pytest.raises(bridge_module.BridgeError, match="ACK"):
        bridge.complete("T-1", action["lease_token"])
    hub.tasks["T-1"]["status"] = "completed"
    hub.ack_statuses["D-1"] = 200

    result = bridge.prepare(_wake("T-1"))
    assert result["actions"] == []
    assert result["ack_retries"][0]["retried"] == ["D-1"]
    assert result["ack_retries"][0]["errors"] == []
    assert bridge.store.read()["ack_pending"] == {}



def test_incoming_message_must_match_requested_task_and_tenant(tmp_path):
    hub = FakeHub(
        tasks={"T-1": _task(agent_id="wuse", created_by_agent_id="cue")},
        messages={"T-1": [{
            "message_id": "M-BAD", "task_id": "T-2",
            "tenant_id": "demo-tenant", "sender_agent_id": "wuse",
            "recipient_agent_id": "cue", "payload": {"text": "bad"},
        }]},
        deliveries={"T-1": []},
    )
    bridge, _ = _make_bridge(tmp_path, hub)

    with pytest.raises(bridge_module.BridgeError, match="message identity"):
        bridge.prepare(_wake("T-1"))
    assert not [c for c in hub.calls if c[0] == "POST"]
