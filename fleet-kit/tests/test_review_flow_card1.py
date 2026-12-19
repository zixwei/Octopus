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
    # Exact user confirmation passes only from a user-authenticated
    # actor; an agent actor asserting it is refused (B1).
    assert rf.guard_action({**action, "confirmation": {
        "confirmed_by": "user", "fingerprint": fp}},
        assignee="g1", actor="user") == "pay"
    with pytest.raises(rf.GuardRefusal):
        rf.guard_action({**action, "confirmation": {
            "confirmed_by": "user", "fingerprint": fp}},
            assignee="g1", actor="g3")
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
    assert rf.guard_action(ok, assignee="g1", actor="user") == "pay"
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


# --- B1-B7 rework matrix (wuse review 6422497465) ---------------------------

def _pay_action(assignee="g1", **over):
    action = {"kind": "pay", "target": "vendor", "amount": 5, **over}
    action["confirmation"] = {
        "confirmed_by": "user",
        "fingerprint": rf.action_fingerprint(action, assignee)}
    return action


def test_b1_agent_actor_cannot_assert_user_confirmation(client):
    # Unit: agent actor + self-computed fingerprint + confirmed_by
    # user/owner (any spelling) is always refused; tenant user passes.
    for confirmer in ("user", "owner", "USER", "ｕｓｅｒ", "usеr"):
        action = _pay_action()
        action["confirmation"]["confirmed_by"] = confirmer
        with pytest.raises(rf.GuardRefusal):
            rf.guard_action(action, assignee="g1", actor="g3")
        assert rf.guard_action(action, assignee="g1",
                               actor="user") == "pay"
    # Fingerprint binds exact assignee: g1 confirmation != G1.
    with pytest.raises(rf.GuardRefusal):
        rf.guard_action(_pay_action("g1"), assignee="G1", actor="user")
    # API: agent key g3 creating the run is refused even with a
    # perfectly computed confirmation; tenant key passes once.
    body = {"mode": "commander", "goal": "ship", "commander": "g3",
            "assignments": [{"agent_id": "g1", "instruction": "x",
                             "card": _card(), "action": _pay_action()}],
            "client_idempotency_key": "b1-agent"}
    r = client.post(f"/group-chats/{client.chat_id}/collab-runs",
                    json=body, headers=KEYS["g3"])
    assert r.status_code == 400, r.text
    r = _run(client, {**body, "client_idempotency_key": "b1-tenant"})
    assert r.status_code == 200, r.text
    # Replay: same confirmation in a second run is refused.
    r = _run(client, {**body, "client_idempotency_key": "b1-replay"})
    assert r.status_code == 400, r.text
    # Same-instance retry stays idempotent (same run, no new cards).
    r = _run(client, {**body, "client_idempotency_key": "b1-tenant"})
    assert r.status_code == 200 and r.json()["stored"] is False


@pytest.mark.parametrize("amount", [10 ** 400, 10 ** 16, float("inf"),
                                    float("-inf"), float("nan"), True,
                                    "5", -1, [5], {"v": 5}])
def test_b2_amount_total_over_json(amount):
    with pytest.raises(rf.GuardRefusal):
        rf.guard_action({"kind": "pay", "target": "v", "amount": amount},
                        assignee="g1", actor="user")
    with pytest.raises(rf.GuardRefusal):
        rf.guard_action({"kind": "read", "amount": amount},
                        assignee="g1", actor="g3")


@pytest.mark.parametrize("amount", [0, 1, 10 ** 15, 0.5, 100.0])
def test_b2_amount_legal_unchanged(amount):
    action = {"kind": "pay", "target": "v", "amount": amount}
    action["confirmation"] = {
        "confirmed_by": "user",
        "fingerprint": rf.action_fingerprint(action, "g1")}
    assert rf.guard_action(action, assignee="g1", actor="user") == "pay"


def test_b3_partial_card_failure_no_orphan(client, monkeypatch):
    from app import fleet as fleet_service
    real_add = fleet_service.add_task
    calls = {"n": 0}

    def flaky(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 2:
            from octopus.fleet import FleetError
            raise FleetError("injected second-card failure")
        return real_add(*args, **kwargs)

    monkeypatch.setattr(fleet_service, "add_task", flaky)
    body = {"mode": "commander", "goal": "ship", "commander": "g3",
            "assignments": [
                {"agent_id": "g1", "instruction": "a", "card": _card()},
                {"agent_id": "g2", "instruction": "b",
                 "card": _card(deliverables=["other"])}],
            "client_idempotency_key": "b3-partial"}
    r = _run(client, body)
    assert r.status_code == 400, r.text
    board = client.get("/fleet/board", headers=ADMIN).json()["tasks"]
    live = [t for t in board if t["task_id"].startswith("T-cmd-")
            and t["status"] != "void"]
    assert live == [], live  # first card voided, no orphan
    # Retry with different payload: only its own legal cards land.
    monkeypatch.setattr(fleet_service, "add_task", real_add)
    changed = {**body, "assignments": [
        {"agent_id": "g1", "instruction": "a2",
         "card": _card(deliverables=["new"])}]}
    r = _run(client, changed)
    assert r.status_code == 200, r.text
    board = client.get("/fleet/board", headers=ADMIN).json()["tasks"]
    live = [t for t in board if t["task_id"].startswith("T-cmd-")
            and t["status"] != "void"]
    assert len(live) == 1


def test_b3_concurrent_same_key_single_card_set(client):
    import threading
    body = {"mode": "commander", "goal": "ship", "commander": "g3",
            "assignments": [{"agent_id": "g1", "instruction": "a",
                             "card": _card()}],
            "client_idempotency_key": "b3-concurrent"}
    results = []
    threads = [threading.Thread(
        target=lambda: results.append(_run(client, body).status_code))
        for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert results == [200] * 4
    board = client.get("/fleet/board", headers=ADMIN).json()["tasks"]
    live = [t for t in board if t["task_id"].startswith("T-cmd-")
            and t["status"] != "void"]
    assert len(live) == 1


def _complete_payload(c, task_id, agent_id, payload):
    h = KEYS[agent_id]
    assert c.post(f"/tasks/{task_id}/session/started",
                  headers=h).status_code == 200
    assert c.post(f"/tasks/{task_id}/messages", json={
        "sender_agent_id": agent_id, "event_type": "reply",
        "payload": payload}, headers=h).status_code == 200
    assert c.post(f"/tasks/{task_id}/session/ended",
                  json={"outcome": "normal"}, headers=h).status_code == 200


def test_b4_review_returned_redispatches_draft_never_finalizes(client):
    run = _run(client, {"mode": "review_flow", "goal": "doc",
                        "drafter": "g1", "reviewer": "g2",
                        "finalizer": "g3",
                        "client_idempotency_key": "b4-return"}).json()
    _complete(client, run["steps"][0]["task_id"], "g1", "draft v1")
    view = client.get(
        f"/group-chats/{client.chat_id}/collab-runs/{run['run_id']}",
        headers=ADMIN).json()
    _complete_payload(client, view["steps"][1]["task_id"], "g2",
                      {"text": "needs rework",
                       "review_outcome": "returned"})
    view = client.get(
        f"/group-chats/{client.chat_id}/collab-runs/{run['run_id']}",
        headers=ADMIN).json()
    assert [s["role"] for s in view["steps"]] == [
        "draft", "review", "draft", "review", "finalize"]
    assert [d["agent_id"] for d in view["newly_dispatched"]] == ["g1"]
    assert view["steps"][4]["task_id"] is None  # finalize never ran
    # Second round completes: review passes, finalize dispatches.
    _complete(client, view["steps"][2]["task_id"], "g1", "draft v2")
    view = client.get(
        f"/group-chats/{client.chat_id}/collab-runs/{run['run_id']}",
        headers=ADMIN).json()
    assert [d["agent_id"] for d in view["newly_dispatched"]] == ["g2"]
    _complete_payload(client, view["steps"][3]["task_id"], "g2",
                      {"text": "pass", "review_outcome": "completed"})
    view = client.get(
        f"/group-chats/{client.chat_id}/collab-runs/{run['run_id']}",
        headers=ADMIN).json()
    assert [d["agent_id"] for d in view["newly_dispatched"]] == ["g3"]


def test_b4_free_text_returned_does_not_roll_back(client):
    run = _run(client, {"mode": "review_flow", "goal": "doc",
                        "drafter": "g1", "reviewer": "g2",
                        "finalizer": "g3",
                        "client_idempotency_key": "b4-text"}).json()
    _complete(client, run["steps"][0]["task_id"], "g1")
    view = client.get(
        f"/group-chats/{client.chat_id}/collab-runs/{run['run_id']}",
        headers=ADMIN).json()
    _complete(client, view["steps"][1]["task_id"], "g2",
              "RETURNED: needs rework")
    view = client.get(
        f"/group-chats/{client.chat_id}/collab-runs/{run['run_id']}",
        headers=ADMIN).json()
    # No structured outcome: completed review, finalize dispatches.
    assert [d["agent_id"] for d in view["newly_dispatched"]] == ["g3"]


@pytest.mark.parametrize("plan_json", [
    '{"assignments": {"a": 1}}', '{"assignments": [{"card": "x"}]}',
    '{"assignments": "x"}', '{"assignments": [1, null, "s"]}',
    '{"assignments": [{"card": [1]}]}', '[]', '"str"', '42', 'null',
    '{bad json', '{"assignments": [{"card_id": 7, "card": null}]}',
])
def test_b5_degraded_plan_json_never_500(client, plan_json):
    run = _run(client, {"mode": "commander", "goal": "ship",
                        "commander": "g3",
                        "assignments": [{"agent_id": "g1",
                                         "instruction": "a",
                                         "card": _card()}],
                        "client_idempotency_key": "b5"}).json()
    from app import storage as db
    with db.connect() as conn:
        conn.execute(
            "UPDATE group_collab_runs SET plan_json = ? WHERE run_id = ?",
            (plan_json, run["run_id"]))
        conn.commit()
    for method, path in (
            ("get", f"/group-chats/{client.chat_id}/collab-runs/"
                    f"{run['run_id']}"),
            ("post", f"/group-chats/{client.chat_id}/collab-runs/"
                     f"{run['run_id']}/advance"),
            ("get", f"/group-chats/{client.chat_id}/collab-runs")):
        r = getattr(client, method)(path, headers=ADMIN)
        assert r.status_code == 200, (plan_json, path, r.text)


SPOOF_SOURCES = ["ｕｓｅｒ", "usеr", "us\u200ber", "us\u00a0er",
                 "usér", "%75ser", _b64("user"), "us er", "u.s.e.r",
                 "𝐮𝐬𝐞𝐫", "us\ufeffer", "oｗner", _b64("owner"),
                 "ow ner", "\\u0075ser"]


@pytest.mark.parametrize("source", SPOOF_SOURCES)
def test_b6_relay_source_spoof_matrix_rejected(source):
    card = _card(instruction={"text": "x", "kind": "relay",
                              "source": source})
    with pytest.raises(ValueError):
        rf.validate_commander_card(card)


@pytest.mark.parametrize("kind,source,want_kind,want_source", [
    ("original", "ｕｓｅｒ", "original", "user"),
    ("ｏｒｉｇｉｎａｌ", "User", "original", "user"),
    (_b64("relay"), "g3", "relay", "g3"),
    ("relay", "Wuse", "relay", "wuse"),
    ("RELAY", "ｇ３", "relay", "g3"),
])
def test_b6_legit_variants_normalize(kind, source, want_kind, want_source):
    out = rf.validate_commander_card(
        _card(instruction={"text": "x", "kind": kind, "source": source}))
    assert out["instruction"]["kind"] == want_kind
    assert out["instruction"]["source"] == want_source


def test_b7_shared_prefix_candidate_tokens_unique_and_resolve():
    members = [
        {"agent_id": "muse-aa1", "name": "muse", "channel": "hub"},
        {"agent_id": "muse-ab2", "name": "muse", "channel": "hub"},
        {"agent_id": "muse-aa9", "name": "muse", "channel": "hub"},
    ]
    with pytest.raises(rf.AmbiguousMention) as exc:
        rf.resolve_mention("@muse", members)
    tokens = [c["token"] for c in exc.value.candidates]
    assert len(set(tokens)) == 3, tokens
    for cand in exc.value.candidates:
        assert rf.resolve_mention(cand["token"], members) == \
            cand["agent_id"]


# --- attempt #3 sibling families (B7-R3/B6-R3/B3-R3/B4-R3/B5-R3) ----------
# Generated per family: dimensions + novel hold-outs + legal baseline.

def _members(*specs):
    return [{"agent_id": a, "name": n, "channel": c} for a, n, c in specs]


@pytest.mark.parametrize("ids", [
    ("g1", "G1"), ("muse-aa1", "MUSE-AA1"), ("a", "A"), ("ab", "aB"),
    ("muse-aa", "muse-aa1"), ("x-1", "x-2"), ("agent01", "agent02"),
])
def test_b7r3_exact_id_case_and_generated_tokens_resolve(ids):
    members = _members(*[(i, "muse", "hub") for i in ids])
    for agent_id in ids:  # exact id, case included
        assert rf.resolve_mention("@" + agent_id, members) == agent_id
    with pytest.raises(rf.AmbiguousMention) as exc:
        rf.resolve_mention("@muse", members)
    tokens = [c["token"] for c in exc.value.candidates]
    assert len(set(tokens)) == len(ids), tokens
    for cand in exc.value.candidates:  # generated token -> exactly itself
        assert rf.resolve_mention(cand["token"], members) == cand["agent_id"]


def test_b7r3_case_only_id_variant_never_folds_to_wrong_member():
    members = _members(("g1", "g1", "hub"))
    with pytest.raises(ValueError):
        rf.resolve_mention("@G1", members)


def _nest(text, fn, times):
    for _ in range(times):
        text = fn(text)
    return text


SPOOF_R3 = (
    # Armenian / Cherokee / other-script confusables (skeleton folds)
    ["\u057dser", "u\u057der".replace("\u057d", "s"), "\u0585wner",
     "own\u0565r", "us\u13acr", "us\u0435r", "\u03bfwner"]
    # deep nesting past the old 6-iteration bound, every encoding
    + [_nest("user", _b64, n) for n in (7, 8, 10)]
    + [_nest("owner", lambda t: "".join(f"%{ord(c):02x}" for c in t), n)
       for n in (3, 4)]
    + [_nest("user", lambda t: t.replace("%", "%25") if "%" in t
             else "".join(f"%{ord(c):02x}" for c in t), 8)]
    + [_b64("user")[:4] + "\n" + _b64("user")[4:],
       _b64("owner")[:3] + " " + _b64("owner")[3:],
       "&#117;ser", "&#x75;ser", "&Tab;user", "us&#101;r",
       "\\\\U00000075ser", _b64("&#117;ser"), "&#37;75ser"]
)


@pytest.mark.parametrize("source", SPOOF_R3)
def test_b6r3_relay_source_spoof_holdouts_rejected(source):
    card = _card(instruction={"text": "x", "kind": "relay",
                              "source": source})
    with pytest.raises(ValueError):
        rf.validate_commander_card(card)


@pytest.mark.parametrize("kind,source,want", [
    ("original", "\u057dser", "user"),      # Armenian folds to user
    ("original", "\u0585wner", "owner"),
    ("relay", "Wuse", "wuse"), ("relay", "g3", "g3"),
    ("relay", "\uff47\uff13", "g3"),
])
def test_b6r3_legit_variants_still_normalize(kind, source, want):
    out = rf.validate_commander_card(
        _card(instruction={"text": "x", "kind": kind, "source": source}))
    assert out["instruction"]["source"] == want


def test_b3r3_commander_assignee_case_variant_refused_at_plan(client):
    r = _run(client, {"mode": "commander", "goal": "ship",
                      "commander": "G1",
                      "assignments": [{"agent_id": "g1",
                                       "instruction": "a",
                                       "card": _card()}],
                      "client_idempotency_key": "b3r3-case"})
    assert r.status_code == 400, r.text


def test_b3r3_any_exception_compensates_created_cards(client, monkeypatch):
    from app import fleet as fleet_service
    from app import group_collab
    real_add = fleet_service.add_task
    calls = {"n": 0}

    def flaky(*a, **kw):
        calls["n"] += 1
        if calls["n"] == 2:
            raise ValueError("board plain ValueError (not FleetError)")
        return real_add(*a, **kw)

    monkeypatch.setattr(fleet_service, "add_task", flaky)
    r = _run(client, {"mode": "commander", "goal": "ship",
                      "commander": "g3",
                      "assignments": [
                          {"agent_id": "g1", "instruction": "a",
                           "card": _card()},
                          {"agent_id": "g2", "instruction": "b",
                           "card": _card()}],
                      "client_idempotency_key": "b3r3-orphan"})
    assert r.status_code == 400, r.text
    board = client.get("/fleet/board", headers=ADMIN).json()["tasks"]
    live = [t for t in board if t["task_id"].startswith("T-cmd-")
            and t["status"] != "void"]
    assert live == [], live  # first card voided, no orphan


@pytest.mark.parametrize("outcome", [
    "rejected", "REJECTED", "return", {"x": 1}, ["returned"], 7, True,
    "", "  ", "ret urned x",
])
def test_b4r3_unknown_structured_outcome_never_finalizes(client, outcome):
    run = _run(client, {"mode": "review_flow", "goal": "doc",
                        "drafter": "g1", "reviewer": "g2",
                        "finalizer": "g3",
                        "client_idempotency_key":
                            f"b4r3-{abs(hash(str(outcome))) % 99999}"}).json()
    _complete(client, run["steps"][0]["task_id"], "g1")
    view = client.get(
        f"/group-chats/{client.chat_id}/collab-runs/{run['run_id']}",
        headers=ADMIN).json()
    _complete_payload(client, view["steps"][1]["task_id"], "g2",
                      {"text": "?", "review_outcome": outcome})
    view = client.get(
        f"/group-chats/{client.chat_id}/collab-runs/{run['run_id']}",
        headers=ADMIN).json()
    assert view["steps"][-1]["task_id"] is None, view["steps"]
    assert view["status"] == "failed", view["status"]


@pytest.mark.parametrize("plan_json", [
    '{"drafter": {"x": 1}, "reviewer": ["g2"], "finalizer": 7}',
    '{"drafter": null, "reviewer": {"a": []}, "commander": ["g3"]}',
    '{"participants": "g1", "chain": {"a": 1}, "lead_reviewer": []}',
    '{"assignments": [{"agent_id": {}, "instruction": [],'
    ' "card": {"lease_minutes": "60"}, "card_id": 7}]}',
    '{"drafter": ["g1"], "reviewer": "g2", "finalizer": "g3",'
    ' "stages": "draft"}',
])
def test_b5r3_degraded_plan_role_fields_never_500(client, plan_json):
    run = _run(client, {"mode": "review_flow", "goal": "doc",
                        "drafter": "g1", "reviewer": "g2",
                        "finalizer": "g3",
                        "client_idempotency_key":
                            f"b5r3-{abs(hash(plan_json)) % 99999}"}).json()
    _complete(client, run["steps"][0]["task_id"], "g1")
    view = client.get(
        f"/group-chats/{client.chat_id}/collab-runs/{run['run_id']}",
        headers=ADMIN).json()
    from app import storage as db
    with db.connect() as conn:
        conn.execute(
            "UPDATE group_collab_runs SET plan_json = ? WHERE run_id = ?",
            (plan_json, run["run_id"]))
        conn.commit()
    # Returned outcome with degraded plan: rollback derives roles
    # from steps, advance stays 200, finalize never dispatches.
    _complete_payload(client, view["steps"][1]["task_id"], "g2",
                      {"text": "rework", "review_outcome": "returned"})
    for method, path in (
            ("get", f"/group-chats/{client.chat_id}/collab-runs/"
                    f"{run['run_id']}"),
            ("post", f"/group-chats/{client.chat_id}/collab-runs/"
                     f"{run['run_id']}/advance"),
            ("get", f"/group-chats/{client.chat_id}/collab-runs")):
        r = getattr(client, method)(path, headers=ADMIN)
        assert r.status_code == 200, (plan_json, path, r.text)
    view = client.get(
        f"/group-chats/{client.chat_id}/collab-runs/{run['run_id']}",
        headers=ADMIN).json()
    assert all(s["task_id"] is None for s in view["steps"]
               if s["role"] == "finalize")


# --- attempt #5 sibling families (B3-R5/B4-R5/B7-R5) ---------------------
# Generative matrices: dimensions x shapes, incl. novel hold-outs.

_B7_NAMES = [
    "muse", "John Doe", "Bot(x)", "@bot", "a#b", "John-Doe", "JohnDoe",
    "a%20b", "100%", "mus\u0435", "\u5168\u4f53 bot", "all", "...",
    "a/b\\c:d;e", "bot\U0001f916", "e\u0301clair", " lead", "trail ",
    "a\tb", "a\nb", "(x)", "#", "@", " ",
]
_B7_CHANNELS = [
    "hub", "h#b", "h b", "h(b)", "h@b", "h%b", "h/b", "\u9891\u9053 1",
    " hub ", "#", "a\tb",
]


def test_b7r5_generated_tokens_round_trip_name_channel_shapes():
    # Every name x channel shape, each with a same-name+same-channel
    # peer sharing an id prefix: generated token must resolve and
    # parse back to exactly its member.
    members = []
    for ni, name in enumerate(_B7_NAMES):
        for ci, channel in enumerate(_B7_CHANNELS):
            for peer in ("a", "b"):
                members.append({
                    "agent_id": f"id{ni:02d}{ci:02d}{peer}x",
                    "name": name, "channel": channel})
    tokens = [rf.mention_token(m, members) for m in members]
    assert len(set(tokens)) == len(members)
    for member, token in zip(members, tokens):
        assert rf.resolve_mention(token, members) == member["agent_id"], token
        assert rf.parse_mentions(f"hi {token} go", members) == \
            [member["agent_id"]], token


def test_b7r5_separator_only_and_percent_names_stay_distinct():
    members = _members(
        ("n1", "John Doe", "hub"), ("n2", "John-Doe", "hub"),
        ("n3", "JohnDoe", "hub"), ("n4", "a b", "hub"),
        ("n5", "a%20b", "hub"), ("n6", "a%2520b", "hub"))
    for member in members:
        token = rf.mention_token(member, members)
        assert rf.resolve_mention(token, members) == member["agent_id"]
        assert rf.parse_mentions(token, members) == [member["agent_id"]]
    # Ordinary spelling unchanged (back-compat).
    plain = _members(("muse-a1", "muse", "hub"))
    assert rf.mention_token(plain[0], plain) == "@muse(hub#muse-a)"
    assert rf.resolve_mention("@muse(hub#muse-a)", plain) == "muse-a1"


def test_b7r5_ambiguous_candidates_resolve_for_odd_names():
    members = _members(("k1", "John Doe", "h#b"), ("k2", "John Doe", "h#b"))
    with pytest.raises(rf.AmbiguousMention) as exc:
        rf.resolve_mention("@John%20Doe", members)
    assert len(exc.value.candidates) == 2
    for cand in exc.value.candidates:
        assert rf.resolve_mention(cand["token"], members) == \
            cand["agent_id"]
        assert rf.parse_mentions(cand["token"], members) == \
            [cand["agent_id"]]


_B4_VALUES = ["completed", "returned", "COMPLETED", " returned ",
              None, 7, True, "", "  ", ["completed"], {"x": 1},
              "rejected"]


def test_b4r5_dual_key_semantics_matrix():
    from app.group_collab import _structured_outcome
    assert _structured_outcome({"text": "x"}) is None
    assert _structured_outcome("not-a-dict") is None
    for value in _B4_VALUES:
        single = _structured_outcome({"review_outcome": value})
        legacy = _structured_outcome({"outcome": value})
        assert single == legacy
        if isinstance(value, str) and value.strip():
            assert single == rf.canonical_kind(value)
        else:
            assert single == "nonascii:malformed-outcome"
    for left in _B4_VALUES:
        for right in _B4_VALUES:
            got = _structured_outcome(
                {"review_outcome": left, "outcome": right})
            canon = [rf.canonical_kind(v) if isinstance(v, str) else ""
                     for v in (left, right)]
            if all(canon) and canon[0] == canon[1]:
                assert got == canon[0], (left, right)
            else:
                assert got == "nonascii:malformed-outcome", (left, right)


def _review_run_with_payload(client, key, payload):
    run = _run(client, {"mode": "review_flow", "goal": "doc",
                        "drafter": "g1", "reviewer": "g2",
                        "finalizer": "g3",
                        "client_idempotency_key": key}).json()
    _complete(client, run["steps"][0]["task_id"], "g1")
    view = client.get(
        f"/group-chats/{client.chat_id}/collab-runs/{run['run_id']}",
        headers=ADMIN).json()
    _complete_payload(client, view["steps"][1]["task_id"], "g2", payload)
    return client.get(
        f"/group-chats/{client.chat_id}/collab-runs/{run['run_id']}",
        headers=ADMIN).json()


@pytest.mark.parametrize("payload", [
    {"review_outcome": "completed", "outcome": "returned"},
    {"review_outcome": "returned", "outcome": "completed"},
    {"review_outcome": "COMPLETED", "outcome": " returned "},
    {"review_outcome": "completed", "outcome": None},
    {"review_outcome": None, "outcome": "completed"},
    {"review_outcome": None, "outcome": "returned"},
    {"review_outcome": "completed", "outcome": 7},
    {"review_outcome": True, "outcome": "completed"},
    {"review_outcome": "completed", "outcome": ""},
    {"review_outcome": "  ", "outcome": "returned"},
    {"review_outcome": "completed", "outcome": ["completed"]},
    {"review_outcome": {"x": 1}, "outcome": "completed"},
])
def test_b4r5_conflicting_or_null_dual_key_never_finalizes(client, payload):
    view = _review_run_with_payload(
        client, f"b4r5-{abs(hash(json.dumps(payload, default=str))) % 99999}",
        {"text": "?", **payload})
    assert view["status"] == "failed", view
    assert all(s["task_id"] is None for s in view["steps"]
               if s["role"] == "finalize")


@pytest.mark.parametrize("payload,want", [
    ({"review_outcome": "completed", "outcome": "COMPLETED"}, "finalize"),
    ({"review_outcome": " completed ", "outcome": "completed"},
     "finalize"),
    ({"outcome": "completed"}, "finalize"),
    ({"review_outcome": "returned", "outcome": "RETURNED"}, "rollback"),
    ({"outcome": "returned"}, "rollback"),
])
def test_b4r5_consistent_dual_key_and_legacy_proceed(client, payload, want):
    view = _review_run_with_payload(
        client, f"b4r5-ok-{abs(hash(json.dumps(payload))) % 99999}",
        {"text": "done", **payload})
    if want == "finalize":
        assert [d["agent_id"] for d in view["newly_dispatched"]] == ["g3"]
    else:
        assert view["status"] == "running"
        assert [s["role"] for s in view["steps"]] == [
            "draft", "review", "draft", "review", "finalize"]
        assert view["steps"][-1]["task_id"] is None


def _commander_body(key):
    action = {"kind": "pay", "target": "vendor", "amount": 5}
    action["confirmation"] = {
        "confirmed_by": "user",
        "fingerprint": rf.action_fingerprint(action, "g1")}
    return {"mode": "commander", "goal": "ship", "commander": "g3",
            "assignments": [
                {"agent_id": "g1", "instruction": "a", "card": _card(),
                 "action": action},
                {"agent_id": "g2", "instruction": "b", "card": _card()}],
            "client_idempotency_key": key}


def _live_cmd_cards(client):
    board = client.get("/fleet/board", headers=ADMIN).json()["tasks"]
    return [t for t in board if t["task_id"].startswith("T-cmd-")
            and t["status"] != "void"]


@pytest.mark.parametrize("fault", [
    "stopped", "cap", "check_raise", "envelope_raise",
])
def test_b3r5_post_landing_failure_voids_and_retry_reuses(client, fault,
                                                            monkeypatch):
    body = _commander_body(f"b3r5-{fault}")
    restore = []
    if fault == "stopped":
        r = client.post(f"/group-chats/{client.chat_id}/relay-policy",
                        json={"stopped": True}, headers=ADMIN)
        assert r.status_code == 200, r.text
    elif fault == "cap":
        r = client.post(f"/group-chats/{client.chat_id}/relay-policy",
                        json={"max_rounds": 1, "stopped": False},
                        headers=ADMIN)
        assert r.status_code == 200, r.text
    elif fault == "check_raise":
        from app import room_ops
        restore.append((room_ops, "check_run_allowed",
                        room_ops.check_run_allowed))
        monkeypatch.setattr(
            room_ops, "check_run_allowed",
            lambda *a, **kw: (_ for _ in ()).throw(
                ValueError("injected post-landing failure")))
    else:
        from app import group_collab
        restore.append((group_collab.db, "insert_hub_event",
                        group_collab.db.insert_hub_event))
        monkeypatch.setattr(
            group_collab.db, "insert_hub_event",
            lambda *a, **kw: (_ for _ in ()).throw(
                ValueError("injected envelope failure")))
    r = _run(client, body)
    assert r.status_code in (400, 409), r.text  # stopped/cap = 409
    assert _live_cmd_cards(client) == []  # no orphans
    # Clear the fault: same key + same confirmation must retry clean
    # (confirmation released, void cards not reused).
    for obj, attr, original in restore:
        monkeypatch.setattr(obj, attr, original)
    if fault in ("stopped", "cap"):
        r = client.post(f"/group-chats/{client.chat_id}/relay-policy",
                        json={"max_rounds": None, "stopped": False},
                        headers=ADMIN)
        assert r.status_code == 200, r.text
    r = _run(client, body)
    assert r.status_code == 200, r.text
    live = _live_cmd_cards(client)
    assert len(live) == 2, live
    step_cards = {s["card_id"] for s in r.json()["steps"] if s.get("card_id")}
    assert step_cards == {t["task_id"] for t in live}


def test_b3r5_void_failure_surfaces_in_error(client, monkeypatch):
    from app import fleet as fleet_service
    from app import room_ops
    monkeypatch.setattr(
        room_ops, "check_run_allowed",
        lambda *a, **kw: (_ for _ in ()).throw(
            ValueError("injected post-landing failure")))
    monkeypatch.setattr(
        fleet_service, "transition",
        lambda *a, **kw: (_ for _ in ()).throw(
            RuntimeError("board void unavailable")))
    r = _run(client, _commander_body("b3r5-voidfail"))
    assert r.status_code == 400, r.text
    assert "unvoided orphan cards" in r.text


def test_b4r5_outcome_key_spelling_variants_same_field():
    from app.group_collab import _structured_outcome
    for key in ("Review_Outcome", " review_outcome ", "review-outcome",
                "review outcome", "OUTCOME", " outcome "):
        assert _structured_outcome({key: "returned"}) == "returned"
        # A variant-spelled conflicting key still fails closed.
        assert _structured_outcome(
            {"review_outcome": "completed", key: "returned"}) == \
            "nonascii:malformed-outcome"
    assert _structured_outcome({"review": {"outcome": "returned"}}) is None
    assert _structured_outcome({"outcomes": "returned"}) is None


# --- attempt #7 member-shape dimension (B7-R7/B-TEST-R7) ------------------
# Generated: invalid entry shapes x invalid container shapes x the
# three public entries. Every malformed shape must fail closed with
# the ValueError family -- never KeyError/TypeError/AttributeError --
# and mixed valid+invalid lists must keep resolving the valid member.

_B7R7_VALID = {"agent_id": "g1", "name": "muse", "channel": "hub"}
_B7R7_PEER = {"agent_id": "g2", "name": "muse", "channel": "hub"}


class _B7R7EvilDict(dict):
    def get(self, *args, **kwargs):
        raise RuntimeError("evil accessor")


_B7R7_BAD_ENTRIES = [
    "str", None, 123, 4.5, True, b"g1", ["g1"], ("g1",),
    {"name": "x"}, {"channel": "hub"}, {},
    {"agent_id": None}, {"agent_id": ""}, {"agent_id": 123},
    {"agent_id": True}, {"agent_id": ["g1"]},
    {"agent_id": {"id": "g1"}}, {"agent_id": b"g1"},
    _B7R7EvilDict(agent_id="g1", name="muse"),
]
_B7R7_BAD_CONTAINERS = [
    None, "x", 123, 4.5, True, b"x", bytearray(b"x"),
    {"agent_id": "g1", "name": "muse"}, object(),
]


def test_b7r7_named_variant_list_fails_closed():
    # The reviewer's exact list (7866365889).
    for members in ([{"name": "x"}], ["str"], [None], None, "x", 123):
        with pytest.raises(ValueError):
            rf.resolve_mention("@g1", members)
    with pytest.raises(ValueError):
        rf.mention_token("str", [])
    with pytest.raises(ValueError):
        rf.parse_mentions("hi @g1", 123)


def test_b7r7_invalid_entry_shapes_all_entries():
    for bad in _B7R7_BAD_ENTRIES:
        # Sole entry: target present only as an invalid shape.
        with pytest.raises(ValueError):
            rf.resolve_mention("@g1", [bad])
        with pytest.raises(ValueError):
            rf.parse_mentions("hi @g1", [bad])
        # As the member itself.
        with pytest.raises(ValueError):
            rf.mention_token(bad, [])
        with pytest.raises(ValueError):
            rf.mention_token(bad, [_B7R7_VALID])
        # As a peer: dropped, valid member still tokenizes/resolves.
        token = rf.mention_token(_B7R7_VALID, [bad, _B7R7_VALID])
        assert rf.resolve_mention(token, [bad, _B7R7_VALID]) == "g1"


def test_b7r7_invalid_container_shapes_all_entries():
    for bad in _B7R7_BAD_CONTAINERS:
        with pytest.raises(ValueError):
            rf.resolve_mention("@g1", bad)
        with pytest.raises(ValueError):
            rf.parse_mentions("hi @g1", bad)
        if bad is not None:  # mention_token members=None is the default
            with pytest.raises(ValueError):
                rf.mention_token(_B7R7_VALID, bad)
    # mention_token's members=None default stays valid.
    assert rf.mention_token(_B7R7_VALID) == "@muse(hub#g1)"
    assert rf.mention_token(_B7R7_VALID, []) == "@muse(hub#g1)"


def test_b7r7_mixed_valid_invalid_lists_still_resolve():
    for bad in _B7R7_BAD_ENTRIES:
        for members in ([bad, _B7R7_VALID], [_B7R7_VALID, bad],
                        [bad, _B7R7_VALID, bad]):
            assert rf.resolve_mention("@g1", members) == "g1"
            assert rf.parse_mentions("hi @g1", members) == ["g1"]
            token = rf.mention_token(_B7R7_VALID, members)
            assert rf.resolve_mention(token, members) == "g1"
    # Ambiguity clarification survives invalid entries mixed in.
    members = ["str", _B7R7_VALID, None, _B7R7_PEER, {"name": "x"}]
    with pytest.raises(rf.AmbiguousMention) as exc:
        rf.resolve_mention("@muse", members)
    assert {c["agent_id"] for c in exc.value.candidates} == {"g1", "g2"}
    for cand in exc.value.candidates:
        assert rf.resolve_mention(cand["token"], members) == \
            cand["agent_id"]


def test_b7r7_iterable_container_shapes_resolve():
    members = [_B7R7_VALID, _B7R7_PEER]
    for container in (tuple(members), iter(members),
                      (m for m in members)):
        assert rf.resolve_mention("@g1", container) == "g1"
    assert rf.parse_mentions("hi @g2", tuple(members)) == ["g2"]
    token = rf.mention_token(_B7R7_VALID, iter(members))
    assert rf.resolve_mention(token, members) == "g1"


# --- attempt #8 hostile-method / raising-repr dimension -----------------
# B7-R8: a str subclass whose __str__ returns self must not survive
# the snapshot in ANY of agent_id/name/channel; B8-R8: the malformed-
# member error must not repr the caller's object. Generated: hostile
# field x three public entries, asserting resolve-or-ValueError,
# never a non-ValueError leak.


class _B7R8EvilStr(str):
    """__str__ returns self; eq/casefold/startswith all raise."""

    def __str__(self):
        return self

    def __eq__(self, other):
        raise RuntimeError("evil eq")

    def casefold(self):
        raise RuntimeError("evil casefold")

    def startswith(self, *args, **kwargs):
        raise RuntimeError("evil startswith")


class _B7R8BoolStr(str):
    """Sibling: truthiness itself is hostile."""

    def __str__(self):
        return self

    def __bool__(self):
        raise RuntimeError("evil bool")

    def __len__(self):
        raise RuntimeError("evil len")


def _b7r8_member(field, value):
    member = dict(_B7R7_VALID)
    member[field] = value
    return member


def test_b7r8_evil_str_each_field_all_entries():
    # Reviewer's probe family (7866758601): EvilStr in each field.
    for field, plain in (("agent_id", "g1"), ("name", "muse"),
                         ("channel", "hub")):
        member = _b7r8_member(field, _B7R8EvilStr(plain))
        members = [member]
        resolved = rf.resolve_mention("@g1", members)
        assert resolved == "g1" and type(resolved) is str
        assert rf.resolve_mention("@muse", members) == "g1"
        assert rf.parse_mentions("hi @g1", members) == ["g1"]
        token = rf.mention_token(member, members)
        assert token == "@muse(hub#g1)"
        assert rf.resolve_mention(token, members) == "g1"
        assert rf.parse_mentions(f"hi {token}", members) == ["g1"]


def test_b7r8_evil_str_peer_and_ambiguity():
    # Evil peer fields must not break ambiguity clarification.
    for field, plain in (("agent_id", "g2"), ("name", "muse"),
                         ("channel", "hub")):
        peer = dict(_B7R7_PEER)
        peer[field] = _B7R8EvilStr(plain)
        members = [_B7R7_VALID, peer]
        with pytest.raises(rf.AmbiguousMention) as exc:
            rf.resolve_mention("@muse", members)
        assert {c["agent_id"] for c in exc.value.candidates} == \
            {"g1", "g2"}
        for cand in exc.value.candidates:
            assert rf.resolve_mention(cand["token"], members) == \
                cand["agent_id"]
        token = rf.mention_token(peer, members)
        assert rf.resolve_mention(token, members) == "g2"


def test_b7r8_hostile_bool_len_and_empty_variants():
    for field, plain in (("agent_id", "g1"), ("name", "muse"),
                         ("channel", "hub")):
        member = _b7r8_member(field, _B7R8BoolStr(plain))
        assert rf.resolve_mention("@g1", [member]) == "g1"
        assert rf.parse_mentions("hi @g1", [member]) == ["g1"]
        assert rf.mention_token(member, [member]) == "@muse(hub#g1)"
    # Empty evil name/channel fall back; empty evil id is unusable.
    member = _b7r8_member("name", _B7R8EvilStr(""))
    assert rf.mention_token(member, []) == "@g1(hub#g1)"
    member = _b7r8_member("channel", _B7R8EvilStr(""))
    assert rf.mention_token(member, []) == "@muse(hub#g1)"
    member = _b7r8_member("agent_id", _B7R8EvilStr(""))
    with pytest.raises(ValueError):
        rf.resolve_mention("@g1", [member])
    with pytest.raises(ValueError):
        rf.parse_mentions("hi @g1", [member])
    with pytest.raises(ValueError):
        rf.mention_token(member, [])


def test_b7r8_coerced_name_returning_evil_str():
    # Sibling: non-str name whose __str__ returns a hostile subclass
    # instance -- the coercion result is exactified too.
    class _NameObj:
        def __str__(self):
            return _B7R8EvilStr("muse")

    member = _b7r8_member("name", _NameObj())
    assert rf.resolve_mention("@muse", [member]) == "g1"
    assert rf.mention_token(member, [member]) == "@muse(hub#g1)"


class _B8R8ReprDict(dict):
    def __repr__(self):
        raise RuntimeError("evil repr")


class _B8R8KeyReprDict(dict):
    def __repr__(self):
        raise KeyError("evil repr")


class _B8R8ReprObj:
    def __repr__(self):
        raise RuntimeError("evil repr")


def test_b8r8_raising_repr_member_fails_closed():
    # Reviewer's list (7866758601): dict subclass repr raising
    # RuntimeError / KeyError, non-dict object repr raising.
    bad_members = [
        _B8R8ReprDict(), _B8R8ReprDict(agent_id=123),
        _B8R8KeyReprDict(), _B8R8KeyReprDict(name="x"),
        _B8R8ReprObj(),
    ]
    for bad in bad_members:
        with pytest.raises(ValueError) as exc:
            rf.mention_token(bad, [])
        assert type(bad).__name__ in str(exc.value)
        with pytest.raises(ValueError):
            rf.mention_token(bad, [_B7R7_VALID])
        # As a peer entry it is dropped; the valid member resolves
        # and its token generates without touching the repr.
        members = [bad, _B7R7_VALID]
        assert rf.resolve_mention("@g1", members) == "g1"
        assert rf.parse_mentions("hi @g1", members) == ["g1"]
        assert rf.mention_token(_B7R7_VALID, members) == \
            "@muse(hub#g1)"


# --- attempt #9 metaclass / __class__ dimension (B8-R9/B-TEST-R9) -------
# The normalization/error path must not touch caller-controlled class
# attributes unguarded: a metaclass __name__ that raises, returns a
# hostile-__format__ str subclass, or returns a hostile-__format__
# plain object, and a members container whose __class__ raises, all
# leaked non-ValueError errors. Generated: hostile shape x three
# public entries (resolve_mention / mention_token / parse_mentions),
# asserting ValueError-or-resolve, never a non-ValueError leak.


class _B8R9MetaRaise(type):
    @property
    def __name__(cls):
        raise RuntimeError("metaname boom")


class _B8R9MetaObj(metaclass=_B8R9MetaRaise):
    pass


class _B8R9MetaDict(dict, metaclass=_B8R9MetaRaise):
    pass


class _B8R9FmtStr(str):
    def __format__(self, spec=""):
        raise RuntimeError("format boom")


class _B8R9MetaFmtStr(type):
    @property
    def __name__(cls):
        return _B8R9FmtStr("FmtObj")


class _B8R9FmtObj(metaclass=_B8R9MetaFmtStr):
    pass


class _B8R9FmtPlain:
    def __format__(self, spec=""):
        raise KeyError("fmt key boom")


class _B8R9MetaFmtPlain(type):
    @property
    def __name__(cls):
        return _B8R9FmtPlain()


class _B8R9Obj2(metaclass=_B8R9MetaFmtPlain):
    pass


class _B8R9RaiseClass:
    @property
    def __class__(self):
        raise RuntimeError("class boom")


def _b8r9_hostile_shapes():
    # Reviewer's named family (7867163581) plus generated siblings:
    # __name__ returning non-str shapes, __class__ returning a
    # non-type, and a combined raising-__name__ + raising-__class__.
    shapes = [
        _B8R9MetaObj(), _B8R9MetaDict(name="x"), _B8R9MetaDict(),
        _B8R9FmtObj(), _B8R9Obj2(), _B8R9RaiseClass(),
    ]
    for returned in (123, None, b"X", ["X"]):
        meta = type("MetaRet", (type,), {
            "__name__": property(
                lambda cls, r=returned: r)})
        shapes.append(meta("RetObj", (), {})())

    class _ClassInt:
        @property
        def __class__(self):
            return 123

    class _Combined(metaclass=_B8R9MetaRaise):
        @property
        def __class__(self):
            raise RuntimeError("class boom")

    shapes += [_ClassInt(), _Combined()]
    return shapes


def test_b8r9_hostile_class_attrs_all_entries():
    for bad in _b8r9_hostile_shapes():
        # As the member argument: malformed, ValueError only.
        with pytest.raises(ValueError):
            rf.mention_token(bad, [])
        with pytest.raises(ValueError):
            rf.mention_token(bad, [_B7R7_VALID])
        # As the members container: malformed, ValueError only.
        with pytest.raises(ValueError):
            rf.resolve_mention("@muse", bad)
        with pytest.raises(ValueError):
            rf.parse_mentions("hi @muse", bad)
        with pytest.raises(ValueError):
            rf.mention_token(_B7R7_VALID, bad)
        # As a peer entry it is dropped; the valid member resolves
        # and its token generates without touching the hostile attrs.
        members = [bad, _B7R7_VALID]
        assert rf.resolve_mention("@g1", members) == "g1"
        assert rf.parse_mentions("hi @g1", members) == ["g1"]
        assert rf.mention_token(_B7R7_VALID, members) == \
            "@muse(hub#g1)"


def test_b8r9_legitimate_labels_unchanged():
    # Positive controls: well-formed shapes keep real type labels
    # and behavior -- no over-failing from the safe-label helper.
    with pytest.raises(ValueError, match="got NoneType"):
        rf.resolve_mention("@muse", None)
    with pytest.raises(ValueError, match="got dict"):
        rf.resolve_mention("@muse", {})
    with pytest.raises(ValueError, match="got str"):
        rf.resolve_mention("@muse", "muse")
    with pytest.raises(ValueError, match="got int"):
        rf.resolve_mention("@muse", 42)
    with pytest.raises(ValueError, match="malformed member, got int"):
        rf.mention_token(42, [])
    assert rf.mention_token(_B7R7_VALID, [_B7R7_VALID]) == \
        "@muse(hub#g1)"
    assert rf.resolve_mention("@muse", [_B7R7_VALID]) == "g1"
    assert rf.parse_mentions("hi @muse", [_B7R7_VALID]) == ["g1"]
    # Raising-__class__ text argument: same fail-closed shape as
    # non-str text, no leak.
    assert rf.parse_mentions(_B8R9RaiseClass(), [_B7R7_VALID]) == []


# --- B8-R10 / B-TEST-R10: parse_mentions text dimension ----------
# The text guard exactifies once at the parse_mentions entry: a
# __class__-spoofing non-str, and str subclasses with hostile
# __bool__/__len__, must fail closed ([] or resolve) and never leak
# a non-ValueError from truthiness/regex over the caller's object.

class _B8R10SpoofStr:
    @property
    def __class__(self):
        return str


class _B8R10BoolStr(str):
    def __bool__(self):
        raise RuntimeError("text bool boom")


class _B8R10LenStr(str):
    def __len__(self):
        raise RuntimeError("text len boom")


class _B8R10SpoofBool:
    @property
    def __class__(self):
        return str

    def __bool__(self):
        raise RuntimeError("spoof bool boom")


def test_b8r10_text_guard_named_shapes():
    # Reviewer's named family (7867519110), exact outcomes: spoofs
    # are not text -> []; real subclasses snapshot and resolve.
    assert rf.parse_mentions(_B8R10SpoofStr(), [_B7R7_VALID]) == []
    assert rf.parse_mentions(
        _B8R10BoolStr("hi @g1"), [_B7R7_VALID]) == ["g1"]
    assert rf.parse_mentions(
        _B8R10LenStr("hi @g1"), [_B7R7_VALID]) == ["g1"]
    assert rf.parse_mentions(_B8R10SpoofBool(), [_B7R7_VALID]) == []


def test_b8r10_text_guard_sibling_shapes():
    # Generated siblings of the same dimension: hostile-method str
    # subclasses resolve from the exact snapshot; non-str shapes
    # (incl. bytes spoofing str) return []; nothing leaks.
    class _PlainSub(str):
        pass

    class _EvilSub(str):
        def __str__(self):
            raise RuntimeError("str boom")

        def __eq__(self, other):
            raise RuntimeError("eq boom")

        def __hash__(self):
            raise RuntimeError("hash boom")

        def __format__(self, spec=""):
            raise RuntimeError("format boom")

    class _BytesSpoof(bytes):
        @property
        def __class__(self):
            return str

    class _ClassIntSub(str):
        @property
        def __class__(self):
            return int

    class _RaiseClassSub(str):
        @property
        def __class__(self):
            raise RuntimeError("class boom")

    resolves = [
        _PlainSub("hi @g1"), _EvilSub("hi @g1"),
        _ClassIntSub("hi @g1"), _RaiseClassSub("hi @g1"),
        _B8R10BoolStr("hi @muse"), _B8R10LenStr("hi @muse"),
    ]
    for text in resolves:
        assert rf.parse_mentions(text, [_B7R7_VALID]) == ["g1"]
    empties = [
        _BytesSpoof(b"hi @g1"), _B8R10BoolStr(""),
        _B8R10LenStr(""), None, 42, b"hi @g1",
        bytearray(b"hi @g1"), ["hi @g1"], {"text": "hi @g1"},
    ]
    for text in empties:
        assert rf.parse_mentions(text, [_B7R7_VALID]) == []
    # Code-span discipline unchanged for subclass text.
    assert rf.parse_mentions(
        _PlainSub("`@g1` hi"), [_B7R7_VALID]) == []


def test_b8r10_text_positive_controls():
    # Well-formed input unchanged: plain str subclass text resolves,
    # non-str text returns [], malformed members still fail closed
    # with ValueError (normalization order preserved).
    class _PlainSub(str):
        pass

    assert rf.parse_mentions(
        _PlainSub("hi @muse please"), [_B7R7_VALID]) == ["g1"]
    assert rf.parse_mentions("hi @muse", [_B7R7_VALID]) == ["g1"]
    assert rf.parse_mentions(None, [_B7R7_VALID]) == []
    with pytest.raises(ValueError):
        rf.parse_mentions(None, None)
