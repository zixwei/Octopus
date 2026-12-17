"""Cue webhook receiver contract (#slhdcp): the six PASS items, offline.

单任务隔离载荷 / 回复幂等 / ACK重试幂等 / 重启重放0动作 /
状态文件0600 / 离线验证32测试. Exactly 32 cases, no network.

UNKNOWN (TODO #tyu0v0): wrong-signature rejection by the *live* Cue
endpoint is not verified here -- offline rejection is, online is not.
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
    # Offline only; live-endpoint rejection is UNKNOWN (TODO #tyu0v0).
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
