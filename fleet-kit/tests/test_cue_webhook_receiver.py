"""Cue webhook receiver contract (#slhdcp): the six PASS items, offline.

单任务隔离载荷 / 回复幂等 / ACK重试幂等 / 重启重放0动作 /
状态文件0600 / 离线验证32测试, plus 74 adversarial regression cases
for the wuse FAIL B1-B6 probes (malformed shapes fail closed, poison
state, two live instances, reentrant send, deep-nesting/timestamp
crash class). 106 cases, no network.

Live wrong-signature rejection was verified separately 2026-12-17 ET
(#tyu0v0, evidence #o29muo, muse PASS: offline test-fixture probe
against the production webhook REJECTED `bad_signature` before any
Hub API/task/ACK, replay window +/-300s). This file stays offline
only and does not re-probe production.
"""
import hashlib
import hmac
import json
import os
import stat

import pytest

from app.wake_receiver import WakeReceiver

SECRET = "cue-test-secret-0123456789"
NOW = 1_800_000_000


def payload(**over):
    base = {
        "type": "octopus.wake", "agent_id": "cue", "tenant_id": "t1",
        "reasons": ["isolated_test"], "count": 1, "level": "urgent",
        "task_ids": ["cue-test-1"], "task_id": "cue-test-1",
        "isolated": True, "test_id": "cue-test-1",
        "group_chat_id": None, "sender_agent_id": None,
        "occurred_at": "2026-12-17T11:00:00+00:00",
    }
    base.update(over)
    return base


def body_of(p):
    return json.dumps(p, separators=(",", ":"), sort_keys=True).encode()


def signed(body, secret=SECRET, ts=NOW):
    sig = hmac.new(secret.encode(), str(ts).encode() + b"." + body,
                   hashlib.sha256).hexdigest()
    return {"X-Octopus-Timestamp": str(ts),
            "X-Octopus-Signature": f"sha256={sig}",
            "X-Octopus-Event": "octopus.wake"}


@pytest.fixture()
def receiver(tmp_path):
    return WakeReceiver(tmp_path / "cue-state.json", secret=SECRET,
                        agent_id="cue", clock=lambda: NOW)


@pytest.fixture()
def actions():
    return []


def run(receiver, p, actions, **kw):
    body = body_of(p)
    return receiver.handle(body, signed(body, **kw),
                           lambda pl: actions.append(pl))


# --- 单任务隔离载荷 (8) ---------------------------------------------------
def test_isolated_single_task_accepted(receiver, actions):
    out = run(receiver, payload(), actions)
    assert out["status"] == "accepted" and out["actions"] == 1
    assert [a["task_ids"] for a in actions] == [["cue-test-1"]]


def test_isolated_merged_task_ids_rejected(receiver, actions):
    out = run(receiver, payload(task_ids=["cue-test-1", "other"]), actions)
    assert out["status"] == "rejected" and actions == []


def test_isolated_count_not_one_rejected(receiver, actions):
    out = run(receiver, payload(count=2), actions)
    assert out["reason"] == "not_single_task_isolated" and actions == []


def test_isolated_test_id_mismatch_rejected(receiver, actions):
    out = run(receiver, payload(test_id="cue-test-2"), actions)
    assert out["status"] == "rejected" and actions == []


def test_isolated_missing_test_id_rejected(receiver, actions):
    p = payload()
    del p["test_id"]
    out = run(receiver, p, actions)
    assert out["status"] == "rejected" and actions == []


def test_content_bearing_payload_rejected(receiver, actions):
    out = run(receiver, payload(text="hello"), actions)
    assert out["reason"] == "content_not_allowed" and actions == []


def test_wrong_agent_rejected(receiver, actions):
    out = run(receiver, payload(agent_id="muse"), actions)
    assert out["reason"] == "wrong_agent" and actions == []


def test_wrong_type_rejected(receiver, actions):
    out = run(receiver, payload(type="octopus.other"), actions)
    assert out["reason"] == "bad_type" and actions == []


# --- 回复幂等 (5) -----------------------------------------------------------
def test_reply_sent_once(receiver):
    sent = []
    out = receiver.reply_once("cue-test-1", "r1",
                              lambda: sent.append(1) or "msg-1")
    assert out == {"status": "sent", "stored": True,
                   "result": "msg-1"} and sent == [1]


def test_reply_repeat_returns_first_without_resending(receiver):
    sent = []
    receiver.reply_once("cue-test-1", "r1", lambda: sent.append(1) or "m1")
    out = receiver.reply_once("cue-test-1", "r1",
                              lambda: sent.append(2) or "m2")
    # live shape (#r3shfn): same-key reply retry -> stored=false
    assert out == {"status": "duplicate", "stored": False,
                   "result": "m1"} and sent == [1]


def test_reply_different_key_sends(receiver):
    receiver.reply_once("cue-test-1", "r1", lambda: "m1")
    out = receiver.reply_once("cue-test-1", "r2", lambda: "m2")
    assert out == {"status": "sent", "stored": True, "result": "m2"}


def test_reply_same_key_other_task_sends(receiver):
    receiver.reply_once("cue-test-1", "r1", lambda: "m1")
    out = receiver.reply_once("cue-test-2", "r1", lambda: "m2")
    assert out == {"status": "sent", "stored": True, "result": "m2"}


def test_reply_idempotent_across_restart(receiver, tmp_path):
    receiver.reply_once("cue-test-1", "r1", lambda: "m1")
    again = WakeReceiver(tmp_path / "cue-state.json", secret=SECRET,
                         agent_id="cue", clock=lambda: NOW)
    out = again.reply_once("cue-test-1", "r1", lambda: "m2")
    assert out == {"status": "duplicate", "stored": False, "result": "m1"}


# --- ACK重试幂等 (5) ---------------------------------------------------------
def test_ack_recorded_once(receiver, actions):
    ack_id = run(receiver, payload(), actions)["ack_id"]
    out = receiver.ack(ack_id)
    assert out["status"] == "acked" and out["stored"] is True


def test_ack_retry_same_result_no_reaction(receiver, actions):
    ack_id = run(receiver, payload(), actions)["ack_id"]
    receiver.ack(ack_id)
    out = receiver.ack(ack_id)  # retry: stored=false, no re-action
    assert out["status"] == "already_acked" and out["stored"] is False
    assert len(actions) == 1


def test_ack_unknown_id(receiver):
    assert receiver.ack("ack-nope")["status"] == "unknown"


def test_ack_persisted_across_restart(receiver, tmp_path, actions):
    ack_id = run(receiver, payload(), actions)["ack_id"]
    receiver.ack(ack_id)
    again = WakeReceiver(tmp_path / "cue-state.json", secret=SECRET,
                         agent_id="cue", clock=lambda: NOW)
    out = again.ack(ack_id)
    assert out["status"] == "already_acked" and out["stored"] is False


def test_duplicate_delivery_same_ack_id(receiver, actions):
    first = run(receiver, payload(), actions)
    # Repeat notify_isolated POST: fresh occurred_at, same single test id.
    second = run(receiver, payload(
        occurred_at="2026-12-17T11:05:00+00:00"), actions)
    assert second["status"] == "duplicate" and second["stored"] is False
    assert second["ack_id"] == first["ack_id"] and len(actions) == 1


# --- 重启重放0动作 (5) -------------------------------------------------------
def test_restart_replay_zero_actions(receiver, tmp_path, actions):
    run(receiver, payload(), actions)
    again = WakeReceiver(tmp_path / "cue-state.json", secret=SECRET,
                         agent_id="cue", clock=lambda: NOW)
    # New process, repeat POST (fresh occurred_at): handler actions = 0.
    out = run(again, payload(
        occurred_at="2026-12-17T11:10:00+00:00"), actions)
    assert out["status"] == "duplicate" and out["actions"] == 0
    assert len(actions) == 1


def test_restart_replay_after_ack_zero_actions(receiver, tmp_path, actions):
    ack_id = run(receiver, payload(), actions)["ack_id"]
    receiver.ack(ack_id)
    again = WakeReceiver(tmp_path / "cue-state.json", secret=SECRET,
                         agent_id="cue", clock=lambda: NOW)
    assert run(again, payload(), actions)["actions"] == 0
    assert len(actions) == 1


def test_new_event_after_restart_acts(receiver, tmp_path, actions):
    run(receiver, payload(), actions)
    again = WakeReceiver(tmp_path / "cue-state.json", secret=SECRET,
                         agent_id="cue", clock=lambda: NOW)
    p = payload(task_ids=["cue-test-2"], task_id="cue-test-2",
                test_id="cue-test-2")
    assert run(again, p, actions)["status"] == "accepted"
    assert len(actions) == 2


def test_state_survives_restart(receiver, tmp_path, actions):
    run(receiver, payload(), actions)
    state = json.loads((tmp_path / "cue-state.json").read_text())
    assert len(state["events"]) == 1


def test_corrupt_state_fails_closed(tmp_path):
    path = tmp_path / "cue-state.json"
    path.write_text('{"events": []}')
    with pytest.raises(ValueError):
        WakeReceiver(path, secret=SECRET, agent_id="cue")


# --- 状态文件0600 (4) ---------------------------------------------------------
def _mode(path):
    return stat.S_IMODE(os.stat(path).st_mode)


@pytest.mark.skipif(os.name != "posix", reason="POSIX modes only")
def test_state_file_created_0600(receiver, tmp_path, actions):
    run(receiver, payload(), actions)
    assert _mode(tmp_path / "cue-state.json") == 0o600


@pytest.mark.skipif(os.name != "posix", reason="POSIX modes only")
def test_state_file_rewrite_keeps_0600(receiver, tmp_path, actions):
    run(receiver, payload(), actions)
    receiver.reply_once("cue-test-1", "r1", lambda: "m1")
    assert _mode(tmp_path / "cue-state.json") == 0o600


@pytest.mark.skipif(os.name != "posix", reason="POSIX modes only")
def test_state_file_preexisting_wide_mode_tightened(tmp_path, actions):
    path = tmp_path / "cue-state.json"
    path.write_text('{"events": {}, "replies": {}}')
    os.chmod(path, 0o644)
    recv = WakeReceiver(path, secret=SECRET, agent_id="cue",
                        clock=lambda: NOW)
    run(recv, payload(), actions)
    assert _mode(path) == 0o600


def test_state_tmp_file_not_left_behind(receiver, tmp_path, actions):
    run(receiver, payload(), actions)
    assert not (tmp_path / "cue-state.json.tmp").exists()


# --- 签名 / 离线 (5) ----------------------------------------------------------
def test_good_signature_accepted(receiver, actions):
    assert run(receiver, payload(), actions)["status"] == "accepted"


def test_wrong_signature_rejected_zero_actions(receiver, actions):
    # Offline case; live rejection verified 2026-12-17 ET (#tyu0v0/#o29muo).
    out = run(receiver, payload(), actions, secret="wrong-secret-0000")
    assert out["reason"] == "bad_signature" and actions == []


def test_stale_timestamp_rejected(receiver, actions):
    out = run(receiver, payload(), actions, ts=NOW - 3600)
    assert out["reason"] == "stale_timestamp" and actions == []


def test_missing_signature_rejected(receiver, actions):
    body = body_of(payload())
    out = receiver.handle(body, {}, lambda pl: actions.append(pl))
    assert out["reason"] == "missing_signature" and actions == []


def test_no_secret_mode_accepts_unsigned(tmp_path, actions):
    recv = WakeReceiver(tmp_path / "s.json", agent_id="cue",
                        clock=lambda: NOW)
    out = recv.handle(body_of(payload()), {},
                      lambda pl: actions.append(pl))
    assert out["status"] == "accepted" and len(actions) == 1


# --- wuse FAIL B1-B6 对抗回归 (#slhdcp 复审) --------------------------------
# The 32 cases above cover well-formed shapes; these reproduce every
# failing probe from the independent review: malformed flag shapes must
# fail closed, never bypass isolation, crash, or double-fire.
import threading


def merged(**over):
    """Merged (non-single) payload carrying isolation-looking flags."""
    base = {"task_ids": ["cue-test-1", "other"], "count": 2}
    base.update(over)
    return payload(**base)


@pytest.mark.parametrize("over,reason", [
    ({"reasons": "isolated_test", "isolated": False}, "bad_reasons"),
    ({"reasons": {"isolated_test": True}, "isolated": False},
     "bad_reasons"),
    ({"reasons": ["isolated_test", "group_message"], "isolated": False},
     "not_single_task_isolated"),
    ({"reasons": ["isolated_test"], "isolated": False},
     "not_single_task_isolated"),
    ({"reasons": [], "isolated": 1}, "bad_isolated"),
    ({"reasons": [], "isolated": "true"}, "bad_isolated"),
    ({"reasons": [], "isolated": None}, "bad_isolated"),
    ({"reasons": [], "isolated": False}, "not_single_task_isolated"),
])
def test_b1_isolation_bypass_variants_rejected(receiver, actions,
                                               over, reason):
    out = run(receiver, merged(**over), actions)
    assert out["status"] == "rejected" and out["reason"] == reason
    assert out["actions"] == 0 and actions == []


def test_b1_isolated_containment_single_task_accepted(receiver, actions):
    # Containment, not equality: isolated_test among other reasons with
    # a genuinely single task is still an isolated wake.
    p = payload(reasons=["group_message", "isolated_test"],
                isolated=False)
    out = run(receiver, p, actions)
    assert out["status"] == "accepted" and len(actions) == 1


@pytest.mark.parametrize("field,value,reason", [
    ("task_ids", 0, "bad_task_ids"),
    ("task_ids", False, "bad_task_ids"),
    ("task_ids", "", "bad_task_ids"),
    ("task_ids", {}, "bad_task_ids"),
    ("task_ids", 123, "bad_task_ids"),
    ("task_ids", [123], "bad_task_ids"),
    ("task_ids", [""], "bad_task_ids"),
    ("task_ids", None, "bad_task_ids"),
    ("reasons", 123, "bad_reasons"),
    ("reasons", [123], "bad_reasons"),
    ("reasons", None, "bad_reasons"),
    ("count", "1", "bad_count"),
    ("count", 1.5, "bad_count"),
    ("count", True, "bad_count"),
    ("count", 0, "bad_count"),
    ("count", -1, "bad_count"),
    ("test_id", 123, "bad_test_id"),
    ("task_id", 123, "bad_task_id"),
    ("agent_id", 123, "bad_agent_id"),
    ("tenant_id", {"x": 1}, "bad_tenant_id"),
])
def test_b4_malformed_fields_rejected(receiver, actions, field, value,
                                      reason):
    p = payload(isolated=False, reasons=[], count=2,
                task_ids=["cue-test-1", "other"])
    del p["test_id"]
    p[field] = value
    if field == "test_id":
        p["isolated"] = True
    out = run(receiver, p, actions)
    assert out["status"] == "rejected" and out["reason"] == reason
    assert actions == []


def test_b4_missing_fields_are_not_malformed(receiver, actions):
    p = payload(isolated=False, reasons=[])
    del p["test_id"], p["task_ids"], p["reasons"], p["count"]
    out = run(receiver, p, actions)
    assert out["status"] == "accepted" and len(actions) == 1


@pytest.mark.parametrize("meta", [
    {"text": "hello"},
    {"nested": {"message": "hello"}},
    [{"content": "hello"}],
])
def test_minor_nested_content_rejected(receiver, actions, meta):
    out = run(receiver, payload(meta=meta), actions)
    assert out["reason"] == "content_not_allowed" and actions == []


@pytest.mark.parametrize("headers", [
    [("X-Octopus-Timestamp", "1")], "headers", 123, ("a", "b"), 1.5,
])
def test_b2_malformed_headers_rejected(receiver, actions, headers):
    body = body_of(payload())
    out = receiver.handle(body, headers, lambda pl: actions.append(pl))
    assert out["status"] == "rejected" and out["reason"] == "bad_headers"
    assert actions == []


@pytest.mark.parametrize("body", [123, ["x"], {"type": "octopus.wake"},
                                  None, True, 1.5])
def test_b2_malformed_body_rejected(receiver, tmp_path, actions, body):
    good = body_of(payload())
    out = receiver.handle(body, signed(good),
                          lambda pl: actions.append(pl))
    assert out["status"] == "rejected" and out["reason"] == "bad_body"
    no_secret = WakeReceiver(tmp_path / "ns.json", agent_id="cue",
                             clock=lambda: NOW)
    out = no_secret.handle(body, {}, lambda pl: actions.append(pl))
    assert out["status"] == "rejected" and out["reason"] == "bad_body"
    assert actions == []


@pytest.mark.parametrize("state", [
    '{"events": {"k": "x"}, "replies": {}}',
    '{"events": {"k": {"ack_id": "ack-k"}}, "replies": {}}',
    '{"events": {"k": {"ack_id": "ack-k", "acked": "yes",'
    ' "task_ids": []}}, "replies": {}}',
    '{"events": {"k": {"ack_id": 123, "acked": false,'
    ' "task_ids": []}}, "replies": {}}',
    '{"events": {"k": {"ack_id": "ack-k", "acked": false,'
    ' "task_ids": "cue-test-1"}}, "replies": {}}',
    '{"events": {}, "replies": []}',
    '{"events": []}',
    '[]',
])
def test_b3_poison_state_fails_closed_at_construction(tmp_path, state):
    path = tmp_path / "cue-state.json"
    path.write_text(state)
    with pytest.raises(ValueError):
        WakeReceiver(path, secret=SECRET, agent_id="cue")


def test_b3_reply_value_any_json_shape_loads(tmp_path):
    path = tmp_path / "cue-state.json"
    path.write_text(json.dumps(
        {"events": {}, "replies": {"cue-test-1\x00r1": "m1"}}))
    recv = WakeReceiver(path, secret=SECRET, agent_id="cue",
                        clock=lambda: NOW)
    out = recv.reply_once("cue-test-1", "r1", lambda: "m2")
    assert out == {"status": "duplicate", "stored": False, "result": "m1"}


def _second(tmp_path):
    return WakeReceiver(tmp_path / "cue-state.json", secret=SECRET,
                        agent_id="cue", clock=lambda: NOW)


def test_b5_two_live_instances_fire_once(receiver, tmp_path, actions):
    other = _second(tmp_path)  # constructed before the event exists
    assert run(receiver, payload(), actions)["status"] == "accepted"
    out = run(other, payload(), actions)
    assert out["status"] == "duplicate" and out["actions"] == 0
    assert len(actions) == 1


def test_b5_two_instances_concurrent_handle_fire_once(receiver, tmp_path):
    other = _second(tmp_path)
    actions, barrier = [], threading.Barrier(2)

    def go(recv):
        barrier.wait(timeout=5)
        run(recv, payload(), actions)

    threads = [threading.Thread(target=go, args=(r,))
               for r in (receiver, other)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
    assert not any(t.is_alive() for t in threads)
    assert len(actions) == 1


def test_b5_two_instances_reply_and_ack_once(receiver, tmp_path, actions):
    other = _second(tmp_path)
    sent = []
    receiver.reply_once("cue-test-1", "r1",
                        lambda: sent.append(1) or "m1")
    out = other.reply_once("cue-test-1", "r1",
                           lambda: sent.append(2) or "m2")
    assert out == {"status": "duplicate", "stored": False, "result": "m1"}
    assert sent == [1]
    ack_id = run(receiver, payload(), actions)["ack_id"]
    assert other.ack(ack_id)["status"] == "acked"  # reload sees event
    assert receiver.ack(ack_id)["status"] == "already_acked"


def test_b5_concurrent_reply_sends_once(receiver, tmp_path):
    other = _second(tmp_path)
    sent, results, barrier = [], [], threading.Barrier(2)

    def go(recv):
        barrier.wait(timeout=5)
        results.append(recv.reply_once(
            "cue-test-1", "r1", lambda: sent.append(1) or "m1"))

    threads = [threading.Thread(target=go, args=(r,))
               for r in (receiver, other)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
    assert not any(t.is_alive() for t in threads)
    assert sent == [1]
    assert sorted(r["status"] for r in results) == ["duplicate", "sent"]


def test_b5_no_tmp_files_left_behind(receiver, tmp_path, actions):
    run(receiver, payload(), actions)
    receiver.reply_once("cue-test-1", "r1", lambda: "m1")
    assert list(tmp_path.glob("cue-state.json.tmp*")) == []


def _run_with_timeout(fn, timeout=5):
    box = {}
    t = threading.Thread(target=lambda: box.update(out=fn()),
                         daemon=True)
    t.start()
    t.join(timeout=timeout)
    assert not t.is_alive(), "deadlock: call did not finish"
    return box["out"]


def test_b6_send_reentering_ack_no_deadlock(receiver, actions):
    ack_id = run(receiver, payload(), actions)["ack_id"]

    def send():
        assert receiver.ack(ack_id)["status"] == "acked"
        return "m1"

    out = _run_with_timeout(
        lambda: receiver.reply_once("cue-test-1", "r1", send))
    assert out == {"status": "sent", "stored": True, "result": "m1"}
    # The re-entrant ACK record survives the outer reply record.
    assert receiver.ack(ack_id)["status"] == "already_acked"


def test_b6_send_reentering_reply_same_key_no_deadlock(receiver):
    sent = []

    def send():
        inner = receiver.reply_once("cue-test-1", "r1",
                                    lambda: sent.append(2) or "m2")
        assert inner["status"] == "duplicate"
        assert inner["result"] == {"pending_reply": True}
        return "m1"

    out = _run_with_timeout(lambda: receiver.reply_once(
        "cue-test-1", "r1", lambda: sent.append(1) or send()))
    assert out == {"status": "sent", "stored": True, "result": "m1"}
    assert sent == [1]


def test_b6_send_reentering_reply_other_key_preserved(receiver):
    def send():
        receiver.reply_once("cue-test-1", "r2", lambda: "m2")
        return "m1"

    out = _run_with_timeout(
        lambda: receiver.reply_once("cue-test-1", "r1", send))
    assert out["status"] == "sent"
    # Inner record was not overwritten by the outer stale state.
    assert receiver.reply_once("cue-test-1", "r2",
                               lambda: "x")["result"] == "m2"
    assert receiver.reply_once("cue-test-1", "r1",
                               lambda: "x")["result"] == "m1"


def test_b6_send_raising_releases_claim(receiver):
    def boom():
        raise RuntimeError("send failed")

    with pytest.raises(RuntimeError):
        receiver.reply_once("cue-test-1", "r1", boom)
    out = receiver.reply_once("cue-test-1", "r1", lambda: "m1")
    assert out == {"status": "sent", "stored": True, "result": "m1"}


def test_b6_pending_claim_never_resends(tmp_path):
    # Crash mid-send leaves the claim; a repeat must not resend.
    path = tmp_path / "cue-state.json"
    path.write_text(json.dumps({"events": {}, "replies": {
        "cue-test-1\x00r1": {"pending_reply": True}}}))
    recv = WakeReceiver(path, secret=SECRET, agent_id="cue",
                        clock=lambda: NOW)
    sent = []
    out = recv.reply_once("cue-test-1", "r1",
                          lambda: sent.append(1) or "m1")
    assert out["status"] == "duplicate" and sent == []


def test_b3_state_path_directory_fails_closed(tmp_path):
    with pytest.raises(ValueError):
        WakeReceiver(tmp_path, secret=SECRET, agent_id="cue")


# --- wuse FAIL round 2: timestamp / deep-nesting crash class (10) -----
@pytest.mark.parametrize("ts", [
    "9" * 6000,   # int() string-conversion limit (4300 digits)
    "9" * 21,     # over the 20-digit cap
    "\u00b2",    # superscript two: isdigit() True, int() ValueError
    "\uff11\uff18\uff10\uff10",  # fullwidth digits, non-ASCII
])
def test_b2_malformed_timestamp_rejected_not_raised(receiver, actions, ts):
    body = body_of(payload())
    headers = signed(body)
    headers["X-Octopus-Timestamp"] = ts
    out = receiver.handle(body, headers, lambda pl: actions.append(pl))
    assert out["status"] == "rejected"
    assert out["reason"] == "missing_signature" and actions == []


def _deep_state_text(depth):
    return ('{"events": {}, "replies": {"k": '
            + "[" * depth + "]" * depth + "}}")


def test_b3_deep_nested_state_fails_at_construction(tmp_path):
    path = tmp_path / "cue-state.json"
    path.write_text(_deep_state_text(1000))
    with pytest.raises(ValueError):
        WakeReceiver(path, secret=SECRET, agent_id="cue")


def test_b3_deep_state_after_construction_rejected_bad_state(
        receiver, tmp_path, actions):
    # Poison swapped in after construction: handle rejects bad_state
    # on every delivery instead of raising RecursionError forever.
    (tmp_path / "cue-state.json").write_text(_deep_state_text(1000))
    for _ in range(2):
        out = run(receiver, payload(), actions)
        assert out["status"] == "rejected"
        assert out["reason"] == "bad_state" and actions == []


def test_b2_deep_nested_body_rejected_not_raised(receiver, actions):
    body = b"[" * 100000 + b"]" * 100000
    out = receiver.handle(body, signed(body),
                          lambda pl: actions.append(pl))
    assert out["status"] == "rejected" and out["reason"] == "bad_json"
    assert actions == []


def test_b2_deep_meta_payload_rejected(receiver, actions):
    meta = []
    for _ in range(200):
        meta = [meta]
    out = run(receiver, payload(meta=meta), actions)
    assert out["status"] == "rejected"
    assert out["reason"] == "payload_too_deep" and actions == []


def test_b6_deep_send_result_placeholder_never_resends(receiver):
    result = []
    for _ in range(2000):
        result = [result]
    sent = []
    out = receiver.reply_once(
        "cue-test-1", "r1", lambda: sent.append(1) or result)
    assert out["status"] == "sent" and out["stored"] is True
    repeat = receiver.reply_once("cue-test-1", "r1", lambda: "m2")
    assert repeat == {"status": "duplicate", "stored": False,
                      "result": {"unserializable_result": True}}
    assert sent == [1]


def test_b6_cyclic_send_result_placeholder_never_resends(receiver):
    result = []
    result.append(result)
    out = receiver.reply_once("cue-test-1", "r1", lambda: result)
    assert out["status"] == "sent" and out["stored"] is True
    repeat = receiver.reply_once("cue-test-1", "r1", lambda: "m2")
    assert repeat["status"] == "duplicate"
    assert repeat["result"] == {"unserializable_result": True}
