"""Card1 #ksaff8: review three-stage flow + commander template +
@mention disambiguation + structured guard variant matrix.

Run:  python -m pytest tests/test_review_flow_card1.py -q
"""
import base64
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from conftest import admit_agent

import pytest
from fastapi.testclient import TestClient

from app import review_flow as rf
from app import storage
from app.identity.keyhash import hash_key_map

TENANT_KEYS = {"key-a": "tenant-a"}
AGENT_KEYS = {f"key-g{i}": {"agent_id": f"g{i}", "tenant_id": "tenant-a"}
              for i in (1, 2, 3)}
ADMIN = {"X-API-Key": "key-a"}
KEYS = {f"g{i}": {"X-API-Key": f"key-g{i}"} for i in (1, 2, 3)}


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "review_flow.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS",
                       json.dumps(hash_key_map(TENANT_KEYS)))
    monkeypatch.setenv("AI_FLEET_AGENT_API_KEYS",
                       json.dumps(hash_key_map(AGENT_KEYS)))
    import app.config as config

    config.DATABASE_PATH = str(db_path)
    storage.init_db()
    yield db_path


@pytest.fixture
def client():
    from app.main import app

    c = TestClient(app)
    for agent_id in ("console", "g1", "g2", "g3"):
        if agent_id == "console":
            from app.messaging import now_iso

            storage.insert_agent(agent_id, "tenant-a", "CONSOLE",
                                 "http://console", [], "Pending", now_iso())
        else:
            r = c.post("/agents", json={"agent_id": agent_id,
                                        "name": agent_id.upper(),
                                        "endpoint": f"http://{agent_id}"},
                       headers=ADMIN)
            assert r.status_code == 200, r.text
        admit_agent(c, "key-a", agent_id, account_ref=f"rf-{agent_id}")
    r = c.post("/group-chats", json={
        "name": "rf", "agent_ids": ["g1", "g2", "g3"],
        "client_idempotency_key": "chat-rf"}, headers=ADMIN)
    assert r.status_code == 200, r.text
    c.chat_id = r.json()["chat_id"]
    return c


def _card(**over):
    card = {
        "instruction": {"text": "ship it", "kind": "relay", "source": "g3"},
        "deliverables": ["PR"],
        "acceptance_criteria": [{"text": "tests pass", "check": "pytest -q"}],
        "non_goals": [{"text": "no release", "judge": "release unchanged"}],
        "change_record": {"change": "initial", "impact": "this card"},
        "conclusion_binding": {"instruction_version": 1, "head": "pending",
                               "invalidation": "head changes"},
        "lease_minutes": 60,
    }
    card.update(over)
    return card


def _run(c, body):
    return c.post(f"/group-chats/{c.chat_id}/collab-runs", json=body,
                  headers=ADMIN)


def _complete(c, task_id, agent_id, text="done"):
    h = KEYS[agent_id]
    assert c.post(f"/tasks/{task_id}/session/started",
                  headers=h).status_code == 200
    assert c.post(f"/tasks/{task_id}/messages", json={
        "sender_agent_id": agent_id, "event_type": "reply",
        "payload": {"text": text}}, headers=h).status_code == 200
    assert c.post(f"/tasks/{task_id}/session/ended",
                  json={"outcome": "normal"}, headers=h).status_code == 200


def _fail(c, task_id, agent_id):
    h = KEYS[agent_id]
    assert c.post(f"/tasks/{task_id}/status", json={"status": "working"},
                  headers=h).status_code == 200
    assert c.post(f"/tasks/{task_id}/status",
                  json={"status": "failed", "reason": "boom"},
                  headers=h).status_code == 200


# --- structured guard variant matrix ----------------------------------------

def _b64(text):
    return base64.b64encode(text.encode()).decode()


# Every spelling below is the SAME high-risk kind after the one
# normalization layer; none may pass without R-01 user confirmation.
HIGH_RISK_VARIANTS = [
    "pay", "PAY", " pay ", "p a y", "p.a.y", "p_a_y", "p-a-y",
    "ｐａｙ", "𝐩𝐚𝐲", "ⓟⓐⓨ", "p\u00aday", "p\u200bay", "p\ufeffay", "p\u202eay", "pаy",  # cyrillic а
    "%70%61%79", "%2570%2561%2579", "\\u0070\\u0061\\u0079",
    "\\x70\\x61\\x79", _b64("pay"), _b64(_b64("pay")),
    "delete", "DELETE", "de lete", "ｄｅｌｅｔｅ", "%64elete",
    _b64("delete"), "publish", "pub\u200blish", "transfer",
    "account_change", "account-change", "accountchange",
    "upgrade", "subscribe", "order", "trade", "sign", "spend",
]
LEGAL_VARIANTS = [
    "read", "READ", " read ", "write_code", "write-code", "WriteCode",
    "review", "test", "research", "draft", "dispatch",
]
UNKNOWN_VARIANTS = [
    "", " ", "launch-missiles", "payy", "pa", "deletee", "frobnicate",
    None, 42, ["pay"], {"kind": "pay"},
]


@pytest.mark.parametrize("kind", HIGH_RISK_VARIANTS)
def test_guard_high_risk_variants_all_gated(kind):
    with pytest.raises(rf.GuardRefusal):
        rf.guard_action({"kind": kind, "target": "acct", "amount": 1},
                        assignee="g1", actor="g3")


@pytest.mark.parametrize("kind", LEGAL_VARIANTS)
def test_guard_legal_variants_pass(kind):
    assert rf.guard_action({"kind": kind}, assignee="g1",
                           actor="g3") == rf.canonical_kind(kind)


@pytest.mark.parametrize("kind", UNKNOWN_VARIANTS)
def test_guard_unknown_kinds_fail_closed(kind):
    with pytest.raises(rf.GuardRefusal):
        rf.guard_action({"kind": kind, "target": "x"},
                        assignee="g1", actor="g3")


def test_guard_confirmation_bound_and_user_only():
    action = {"kind": "pay", "target": "vendor", "amount": 10}
    fp = rf.action_fingerprint(action, "g1")
    # Member self-confirmation never counts.
    with pytest.raises(rf.GuardRefusal):
        rf.guard_action({**action, "confirmation": {
            "confirmed_by": "g3", "fingerprint": fp}},
            assignee="g1", actor="g3")
    # Fingerprint replay onto another target/amount/assignee fails.
    for mutated, assignee in (
            ({**action, "target": "other"}, "g1"),
            ({**action, "amount": 11}, "g1"),
            (action, "g2"),
            ({**action, "kind": "PAY"}, "g1")):  # raw spelling bound too
        with pytest.raises(rf.GuardRefusal):
            rf.guard_action({**mutated, "confirmation": {
                "confirmed_by": "user", "fingerprint": fp}},
                assignee=assignee, actor="g3")
    # Exact user confirmation passes; canonical kind is returned.
    assert rf.guard_action({**action, "confirmation": {
        "confirmed_by": "user", "fingerprint": fp}},
        assignee="g1", actor="g3") == "pay"
    # Bad amounts / missing target fail closed even with confirmation.
    for bad in ({"kind": "pay", "target": "v", "amount": -1},
                {"kind": "pay", "target": "v", "amount": float("nan")},
                {"kind": "pay", "target": "v", "amount": True},
                {"kind": "pay", "amount": 1}):
        with pytest.raises(rf.GuardRefusal):
            rf.guard_action(bad, assignee="g1", actor="g3")


def test_guard_free_text_never_classifies():
    # Wording in other fields does not turn a legal kind high-risk,
    # and a high-risk word in free text cannot launder an unknown kind.
    assert rf.guard_action(
        {"kind": "read", "target": "pay delete publish report"},
        assignee="g1", actor="g3") == "read"
    with pytest.raises(rf.GuardRefusal):
        rf.guard_action({"kind": "frobnicate", "target": "read only"},
                        assignee="g1", actor="g3")


# --- @mention disambiguation -------------------------------------------------

MEMBERS = [
    {"agent_id": "muse-a1", "name": "muse", "channel": "hub"},
    {"agent_id": "muse-b2", "name": "muse", "channel": "hub"},
    {"agent_id": "wuse-c3", "name": "wuse", "channel": "hub"},
]


def test_mention_disambiguation():
    assert rf.resolve_mention("@wuse", MEMBERS) == "wuse-c3"
    assert rf.resolve_mention("@muse-a1", MEMBERS) == "muse-a1"
    assert rf.resolve_mention("@muse(hub#muse-a)", MEMBERS) == "muse-a1"
    assert rf.resolve_mention("@muse(hub#muse-b)", MEMBERS) == "muse-b2"
    # Bare same-name: clarify with candidates, never guess.
    with pytest.raises(rf.AmbiguousMention) as exc:
        rf.resolve_mention("@muse", MEMBERS)
    assert {c["agent_id"] for c in exc.value.candidates} == {
        "muse-a1", "muse-b2"}
    # Short prefix / wrong channel / unknown name: no resolution.
    for token in ("@muse(hub#mu)", "@muse(other#muse-a)", "@nobody"):
        with pytest.raises(ValueError):
            rf.resolve_mention(token, MEMBERS)
    # Text parsing ignores code spans and emails.
    assert rf.parse_mentions(
        "hi @wuse, see `@muse` and a@wuse.example", MEMBERS) == ["wuse-c3"]
    with pytest.raises(rf.AmbiguousMention):
        rf.parse_mentions("hi @muse please", MEMBERS)


# --- review three-stage flow ---------------------------------------------------

def test_review_flow_stage_gate(client):
    run = _run(client, {"mode": "review_flow", "goal": "doc",
                        "drafter": "g1", "reviewer": "g2",
                        "finalizer": "g3",
                        "client_idempotency_key": "rf-1"}).json()
    assert [s["role"] for s in run["steps"]] == [
        "draft", "review", "finalize"]
    assert [d["agent_id"] for d in run["newly_dispatched"]] == ["g1"]
    _complete(client, run["steps"][0]["task_id"], "g1", "draft v1")
    view = client.get(
        f"/group-chats/{client.chat_id}/collab-runs/{run['run_id']}",
        headers=ADMIN).json()
    assert [d["agent_id"] for d in view["newly_dispatched"]] == ["g2"]
    assert view["steps"][2]["task_id"] is None  # finalize gated
    _complete(client, view["steps"][1]["task_id"], "g2", "review pass")
    view = client.get(
        f"/group-chats/{client.chat_id}/collab-runs/{run['run_id']}",
        headers=ADMIN).json()
    assert [d["agent_id"] for d in view["newly_dispatched"]] == ["g3"]
    _complete(client, view["steps"][2]["task_id"], "g3", "final")
    view = client.get(
        f"/group-chats/{client.chat_id}/collab-runs/{run['run_id']}",
        headers=ADMIN).json()
    assert view["status"] == "completed"


def test_review_flow_failed_review_never_finalizes(client):
    run = _run(client, {"mode": "review_flow", "goal": "doc",
                        "drafter": "g1", "reviewer": "g2",
                        "finalizer": "g3",
                        "client_idempotency_key": "rf-2"}).json()
    _complete(client, run["steps"][0]["task_id"], "g1")
    view = client.get(
        f"/group-chats/{client.chat_id}/collab-runs/{run['run_id']}",
        headers=ADMIN).json()
    _fail(client, view["steps"][1]["task_id"], "g2")
    view = client.get(
        f"/group-chats/{client.chat_id}/collab-runs/{run['run_id']}",
        headers=ADMIN).json()
    assert view["status"] == "failed"
    assert view["steps"][2]["task_id"] is None
    assert view["newly_dispatched"] == []


def test_review_flow_role_separation_and_transitions(client):
    for body in (
            {"drafter": "g1", "reviewer": "g1", "finalizer": "g3"},
            {"drafter": "g1", "reviewer": "g2", "finalizer": "g2"},
            {"drafter": "g1", "reviewer": "g2"}):
        r = _run(client, {"mode": "review_flow", "goal": "x",
                          "client_idempotency_key": "rf-bad", **body})
        assert r.status_code == 400, r.text
    assert rf.next_stage("draft", "completed") == "review"
    assert rf.next_stage("review", "returned") == "draft"  # rollback
    assert rf.next_stage("review", "completed") == "finalize"
    with pytest.raises(ValueError):
        rf.next_stage("draft", "finalize")  # skip review: illegal


# --- commander template ---------------------------------------------------------

def test_commander_requires_card_and_lands_it(client):
    # No card: dispatch invalid, nothing stored.
    r = _run(client, {"mode": "commander", "goal": "ship",
                      "commander": "g3",
                      "assignments": [{"agent_id": "g1",
                                       "instruction": "x"}],
                      "client_idempotency_key": "cmd-nocard"})
    assert r.status_code == 400, r.text
    # Missing six-field pieces / bad lease: 400 naming the field.
    for card in (_card(deliverables=[]), _card(lease_minutes=999),
                 _card(acceptance_criteria=[{"text": "x"}]),
                 _card(conclusion_binding={"instruction_version": 0,
                                           "head": "h",
                                           "invalidation": "i"})):
        r = _run(client, {"mode": "commander", "goal": "ship",
                          "commander": "g3",
                          "assignments": [{"agent_id": "g1",
                                           "instruction": "x",
                                           "card": card}],
                          "client_idempotency_key": "cmd-bad"})
        assert r.status_code == 400, r.text
    # Valid card: run dispatches, card id + lease on the step, and the
    # fleet board holds the six-field card for the assignee.
    run = _run(client, {"mode": "commander", "goal": "ship",
                        "commander": "g3",
                        "assignments": [{"agent_id": "g1",
                                         "instruction": "frontend",
                                         "card": _card(),
                                         "action": {"kind": "write_code"}}],
                        "client_idempotency_key": "cmd-ok"})
    assert run.status_code == 200, run.text
    run = run.json()
    step = run["steps"][0]
    assert step["card_id"].startswith("T-cmd-")
    assert step["lease_minutes"] == 60
    r = client.get("/fleet/board", headers=ADMIN)
    assert r.status_code == 200, r.text
    board_card = next(t for t in r.json()["tasks"]
                      if t["task_id"] == step["card_id"])
    assert board_card["assignee"] == "g1"
    assert board_card["reviewer"] == "g3"
    # Idempotent retry: same run, no second card.
    again = _run(client, {"mode": "commander", "goal": "ship",
                          "commander": "g3",
                          "assignments": [{"agent_id": "g1",
                                           "instruction": "frontend",
                                           "card": _card(),
                                           "action": {"kind": "write_code"}}],
                          "client_idempotency_key": "cmd-ok"}).json()
    assert again["run_id"] == run["run_id"] and again["stored"] is False


def test_commander_high_risk_action_gated(client):
    base = {"mode": "commander", "goal": "ship", "commander": "g3"}
    # Encoded high-risk kind without user confirmation: refused.
    r = _run(client, {**base, "assignments": [{
        "agent_id": "g1", "instruction": "x", "card": _card(),
        "action": {"kind": _b64("pay"), "target": "vendor",
                   "amount": 5}}],
        "client_idempotency_key": "cmd-pay1"})
    assert r.status_code == 400, r.text
    # With exact user-bound confirmation: dispatch proceeds.
    action = {"kind": "pay", "target": "vendor", "amount": 5}
    action["confirmation"] = {
        "confirmed_by": "user",
        "fingerprint": rf.action_fingerprint(action, "g1")}
    r = _run(client, {**base, "assignments": [{
        "agent_id": "g1", "instruction": "x", "card": _card(),
        "action": action}],
        "client_idempotency_key": "cmd-pay2"})
    assert r.status_code == 200, r.text


# --- rework matrix (2026-12-19 self-audit before wuse verdict) --------------

@pytest.mark.parametrize("source", ["USER", "User", " user ", "OWNER",
                                    "Owner", "\tuser\n"])
def test_relay_source_user_spelling_variants_rejected(source):
    # Case/whitespace variants of user/owner are still the user: a
    # relay card must name the member it came from, never spoof user.
    card = _card(instruction={"text": "x", "kind": "relay",
                              "source": source})
    with pytest.raises(ValueError):
        rf.validate_commander_card(card)


@pytest.mark.parametrize("kind,source", [("ORIGINAL", "User"),
                                         (" original ", "USER"),
                                         ("Relay", "G3")])
def test_instruction_kind_source_legal_variants_normalized(kind, source):
    card = _card(instruction={"text": "x", "kind": kind, "source": source})
    out = rf.validate_commander_card(card)
    assert out["instruction"]["kind"] == kind.strip().casefold()
    assert out["instruction"]["source"] == source.strip().casefold()


@pytest.mark.parametrize("mutate", [
    lambda c: c.update(auto_approve=True),
    lambda c: c["instruction"].update(confirmed_by="user"),
    lambda c: c["change_record"].update(auto=True),
    lambda c: c["conclusion_binding"].update(force=True),
    lambda c: c["acceptance_criteria"][0].update(auto_pass=True),
    lambda c: c["non_goals"][0].update(ignore=True),
])
def test_card_unknown_fields_fail_closed(mutate):
    card = _card()
    mutate(card)
    with pytest.raises(ValueError):
        rf.validate_commander_card(card)


def test_confirmation_unknown_fields_and_amount_canonical():
    action = {"kind": "pay", "target": "vendor", "amount": 100}
    fp = rf.action_fingerprint(action, "g1")
    # 100.0 is the same amount the user confirmed.
    ok = {"kind": "pay", "target": "vendor", "amount": 100.0,
          "confirmation": {"confirmed_by": "user", "fingerprint": fp}}
    assert rf.guard_action(ok, assignee="g1", actor="g3") == "pay"
    # A different target spelling is a different action.
    bad = {"kind": "pay", "target": " vendor ", "amount": 100,
           "confirmation": {"confirmed_by": "user", "fingerprint": fp}}
    with pytest.raises(rf.GuardRefusal):
        rf.guard_action(bad, assignee="g1", actor="g3")
    # Smuggled confirmation fields fail closed.
    smuggled = {"kind": "pay", "target": "vendor", "amount": 100,
                "confirmation": {"confirmed_by": "user",
                                 "fingerprint": fp, "auto": True}}
    with pytest.raises(rf.GuardRefusal):
        rf.guard_action(smuggled, assignee="g1", actor="g3")


def test_parse_mentions_parenthesized_token():
    members = [{"agent_id": "aaaa1111", "name": "muse", "channel": "hub"},
               {"agent_id": "aaaa2222", "name": "muse", "channel": "hub"},
               {"agent_id": "bbbb3333", "name": "wuse", "channel": "hub"}]
    assert rf.parse_mentions("(@muse(hub#aaaa1)) go", members) == ["aaaa1111"]
    assert rf.parse_mentions("@muse(hub#aaaa1), go", members) == ["aaaa1111"]
    assert rf.parse_mentions("(@wuse) go", members) == ["bbbb3333"]


def test_commander_retry_same_key_different_payload_no_new_card(client):
    body = {"mode": "commander", "goal": "ship", "commander": "g3",
            "assignments": [{"agent_id": "g1", "instruction": "frontend",
                             "card": _card(),
                             "action": {"kind": "write_code"}}],
            "client_idempotency_key": "cmd-retry-diff"}
    run = _run(client, body).json()
    cards_before = client.get("/fleet/board", headers=ADMIN).json()["tasks"]
    changed = {"mode": "commander", "goal": "ship", "commander": "g3",
               "assignments": [{"agent_id": "g2", "instruction": "backend",
                                "card": _card(deliverables=["other"]),
                                "action": {"kind": "write_code"}}],
               "client_idempotency_key": "cmd-retry-diff"}
    again = _run(client, changed).json()
    assert again["run_id"] == run["run_id"] and again["stored"] is False
    cards_after = client.get("/fleet/board", headers=ADMIN).json()["tasks"]
    assert len(cards_after) == len(cards_before)
