"""Six-field task card + machine gates (2026-12-17 fleet consensus).

原始指令（原话/转述分源）/交付物/验收标准可测/不做什么可判定/
变更记录标影响/结论绑定指令版本+head；租约唯一负责人、领取锁版本、
合入校验、未决项阻断、卡池优先级+堵版。
"""
import pytest

from octopus.fleet import Board, FleetError
from octopus.fleet.models import Instruction
from octopus.fleet.store import _dec_board, _enc_board

SIX = dict(
    instruction=Instruction("把上传入口做进项目面板", "original", "user"),
    deliverables=["PR with upload entry"],
    acceptance_criteria=[{"text": "CI 全绿", "check": "gh pr checks"}],
    non_goals=[{"text": "不改共享文件限额", "judge": "diff 无限额常量"}],
)


def board_with(**kw):
    b = Board()
    b.add_task("T-1", "upload", dispatcher="muse", reviewer="wuse", **{**SIX, **kw})
    return b


def test_relay_must_name_source_and_original_must_be_user():
    b = Board()
    with pytest.raises(FleetError):
        b.add_task("T-1", "x", **{**SIX, "instruction": Instruction("转述", "relay", "user")})
    with pytest.raises(FleetError):
        b.add_task("T-2", "x", **{**SIX, "instruction": Instruction("假原话", "original", "wuse")})
    b.add_task("T-3", "x", **{**SIX, "instruction": Instruction("转述", "relay", "wuse")})


def test_partial_six_field_and_unmeasurable_rejected():
    b = Board()
    with pytest.raises(FleetError):
        b.add_task("T-1", "x", instruction=Instruction("hi"))
    with pytest.raises(FleetError):
        b.add_task("T-2", "x", **{**SIX, "acceptance_criteria": [{"text": "做好", "check": ""}]})
    with pytest.raises(FleetError):
        b.add_task("T-3", "x", **{**SIX, "non_goals": [{"text": "别乱改", "judge": ""}]})


def test_unresolved_blocks_claim_and_priority_blocking_release():
    b = board_with(unresolved=["等 muse 确认官方域名"])
    with pytest.raises(FleetError, match="unresolved"):
        b.claim("T-1", "xuse")
    b2 = Board()
    b2.add_task("T-hi", "堵版", priority=10, blocking_release=True, **SIX)
    b2.add_task("T-lo", "普通", priority=1, **SIX)
    assert [t.id for t in b2.claimable()] == ["T-hi", "T-lo"]
    with pytest.raises(FleetError, match="堵版"):
        b2.claim("T-lo", "xuse")
    b2.claim("T-hi", "xuse")


def test_claim_locks_instruction_version_and_amend_stales_conclusion():
    b = board_with()
    with pytest.raises(FleetError, match="instruction is v1"):
        b.claim("T-1", "xuse", instruction_version=2)
    aid = b.claim("T-1", "xuse", restatement="做上传入口", instruction_version=1)
    assert b.tasks["T-1"].claimed_instruction_version == 1
    b.amend_instruction("T-1", "muse", "加网页材料", "交付物扩大, 已做部分保留",
                        deliverables=["PR", "网页导入"])
    assert b.tasks["T-1"].instruction_version == 2
    assert b.tasks["T-1"].change_log[0]["impact"]
    with pytest.raises(FleetError, match="instruction changed"):
        b.deliver(aid, "xuse", "pr#1", head="abc")


def test_conclusion_binding_and_merge_gate():
    b = board_with()
    aid = b.claim("T-1", "xuse")
    b.deliver(aid, "xuse", "pr#309", head="abc123")
    # B1: delivered but not accepted is never merge-ok.
    gate = b.merge_gate("T-1", "abc123")
    assert gate["ok"] is False
    assert any("not accepted" in x for x in gate["blockers"])
    assert b.merge_gate("T-1", "def456")["ok"] is False
    with pytest.raises(FleetError, match="bound to head"):
        b.review("T-1", "wuse", True, head="def456")
    b.review("T-1", "wuse", True, head="abc123", instruction_version=1)
    assert b.tasks["T-1"].conclusion.verdict == "accepted"
    assert b.merge_gate("T-1", "abc123")["ok"] is True
    assert b.merge_gate("T-1", "def456")["ok"] is False
    # B2: DONE is terminal, amend refused even for the dispatcher.
    with pytest.raises(FleetError, match="terminal"):
        b.amend_instruction("T-1", "muse", "改范围", "结论失效")


def test_merge_gate_after_return_and_amend_stale():
    b = board_with()
    aid = b.claim("T-1", "xuse")
    b.deliver(aid, "xuse", "pr#309", head="abc123")
    b.review("T-1", "wuse", False, note="返修")
    assert b.tasks["T-1"].conclusion.verdict == "returned"
    gate = b.merge_gate("T-1", "abc123")
    assert gate["ok"] is False
    assert any("returned" in x for x in gate["blockers"])
    # Amend during review stales the conclusion; gate stays closed.
    b2 = board_with()
    aid2 = b2.claim("T-1", "xuse")
    b2.deliver(aid2, "xuse", "pr#309", head="abc123")
    b2.amend_instruction("T-1", "muse", "改范围", "结论失效")
    gate2 = b2.merge_gate("T-1", "abc123")
    assert gate2["ok"] is False and any("stale" in x for x in gate2["blockers"])


def test_amend_role_matrix():
    b = board_with(unresolved=["等确认"])
    # Third party and executor cannot amend (clear unresolved / rewrite).
    with pytest.raises(FleetError, match="only the dispatcher"):
        b.amend_instruction("T-1", "cue", "清未决", "无", unresolved=[])
    b2 = board_with()
    b2.claim("T-1", "xuse")
    with pytest.raises(FleetError, match="executor may not amend"):
        b2.amend_instruction("T-1", "xuse", "改标准", "无",
                             acceptance_criteria=[{"text": "x", "check": "y"}])
    # Dispatcher/reviewer may amend; agent may not forge original words.
    with pytest.raises(FleetError, match="only the owner"):
        b2.amend_instruction("T-1", "muse", "伪造原话", "无",
                             instruction=Instruction("假原话", "original", "user"))
    b2.amend_instruction("T-1", "wuse", "转述更新", "范围不变",
                         instruction=Instruction("转述", "relay", "muse"))
    b2.amend_instruction("T-1", "user", "主人改", "范围不变",
                         instruction=Instruction("真原话", "original", "user"))
    assert b2.tasks["T-1"].instruction_version == 3
    # VOID terminal too.
    b3 = board_with()
    b3.transition("T-1", "void", "muse")
    with pytest.raises(FleetError, match="terminal"):
        b3.amend_instruction("T-1", "muse", "改", "无")


def test_bad_shapes_refused_not_mangled():
    b = Board()
    bad = [
        dict(deliverables="PR"),                 # str -> ['P','R'] before
        dict(deliverables=5),
        dict(deliverables=[""]),
        dict(deliverables=["  "]),
        dict(deliverables=[123]),
        dict(priority="x"),
        dict(priority=float("nan")),
        dict(priority=True),
        dict(priority=101),
        dict(blocking_release="false"),
        dict(instruction="text"),
        dict(instruction={"text": "x", "kind": "original", "source": "user",
                          "extra": 1}),
        dict(instruction=Instruction("   ", "original", "user")),
        dict(acceptance_criteria=["x"]),
        dict(acceptance_criteria=[{"text": 1, "check": "y"}]),
        dict(non_goals=[{"text": "x", "judge": "  "}]),
        dict(unresolved="等确认"),
    ]
    for i, kw in enumerate(bad):
        with pytest.raises(FleetError):
            b.add_task(f"T-{i}", "x", **{**SIX, **kw})
    assert not b.tasks
    # Amend bad shapes likewise refused, card untouched.
    b2 = board_with()
    with pytest.raises(FleetError):
        b2.amend_instruction("T-1", "muse", "改", "无", deliverables="PR")
    with pytest.raises(FleetError):
        b2.amend_instruction("T-1", "muse", "", "无")
    assert b2.tasks["T-1"].instruction_version == 1


def test_poisoned_stored_shapes_do_not_poison_board():
    b = board_with(priority=5)
    doc = _enc_board(b)
    t = doc["tasks"]["T-1"]
    t["priority"] = "high"
    t["instruction_version"] = "2"
    t["conclusion"] = {"instruction_version": "1", "head": "h",
                       "verdict": "accepted", "by": "wuse", "stale": "no",
                       "extra_key": 1}
    t["acceptance_criteria"] = ["x", {"text": "ok", "check": "run"}]
    t["deliverables"] = "PR"
    t["change_log"] = ["x", {"change": "c"}]
    b2 = Board()
    _dec_board(b2, doc)
    t2 = b2.tasks["T-1"]
    assert t2.priority == 0 and t2.instruction_version == 1
    assert t2.deliverables == []
    assert t2.acceptance_criteria == [{"text": "ok", "check": "run"}]
    assert t2.conclusion.verdict == "accepted" and t2.conclusion.stale is False
    # Board-wide operations survive the poisoned card.
    assert [x.id for x in b2.claimable()] == ["T-1"]
    from octopus.fleet.board import render_task_card
    assert "Change v1" in render_task_card(t2)
    b2.amend_instruction("T-1", "muse", "修形状", "无",
                         deliverables=["PR"],
                         acceptance_criteria=[{"text": "ok", "check": "run"}],
                         non_goals=[{"text": "n", "judge": "j"}])
    assert t2.instruction_version == 2


def test_store_roundtrip_six_fields_and_legacy_decode():
    b = board_with(priority=5, blocking_release=True)
    aid = b.claim("T-1", "xuse", restatement="复述")
    b.deliver(aid, "xuse", "pr#1", head="h1")
    b2 = Board()
    _dec_board(b2, _enc_board(b))
    t = b2.tasks["T-1"]
    assert t.instruction.kind == "original" and t.priority == 5
    assert t.conclusion.head == "h1" and t.restatement == "复述"
    legacy = _enc_board(Board())
    b3 = Board()
    b3.add_task("T-old", "legacy")
    doc = _enc_board(b3)
    for k in list(doc["tasks"]["T-old"]):
        if k in ("instruction", "deliverables", "conclusion", "priority"):
            del doc["tasks"]["T-old"][k]
    b4 = Board()
    _dec_board(b4, doc)
    assert b4.tasks["T-old"].instruction_version == 1


# ---------- round-2 residuals F1/F2/F3 (review 6391911505) ----------
def test_f1_agent_named_user_or_owner_is_not_owner_principal():
    import os
    import sys

    sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
    from app.fleet import principal_kind_of, role_of

    for token in ("user", "owner", "lead", "sweeper", " User "):
        auth = {"agent_id": token, "auth_kind": "agent"}
        assert role_of(auth) == f"agent:{token.strip().lower()}"
        assert principal_kind_of(auth) == "agent"
    assert role_of({"agent_id": None, "auth_kind": "tenant"}) == "user"
    assert role_of({"agent_id": "xuse", "auth_kind": "agent"}) == "xuse"
    # Board layer: an agent principal named user/owner cannot amend
    # muse's card, clear unresolved, or forge kind=original.
    for token in ("user", "owner"):
        b = board_with(unresolved=["等确认"])
        with pytest.raises(FleetError, match="only the dispatcher"):
            b.amend_instruction("T-1", token, "清未决", "无",
                                unresolved=[], principal_kind="agent")
        with pytest.raises(FleetError):
            b.amend_instruction(
                "T-1", role_of({"agent_id": token, "auth_kind": "agent"}),
                "伪造原话", "无",
                instruction=Instruction("forged owner words", "original",
                                        "user"),
                principal_kind="agent")
        assert b.tasks["T-1"].unresolved == ["等确认"]
        assert b.tasks["T-1"].instruction_version == 1
    # The tenant/owner principal still amends and sets original.
    b = board_with(unresolved=["等确认"])
    b.amend_instruction("T-1", "user", "主人改", "无", unresolved=[],
                        instruction=Instruction("真原话", "original", "user"),
                        principal_kind="tenant")
    assert b.tasks["T-1"].instruction_version == 2


def test_f2_poisoned_sections_do_not_crash_board_load(tmp_path):
    import json

    from octopus.fleet.store import FileStore

    b = board_with()
    doc = _enc_board(b)
    doc["status_table"] = {
        "xuse": {"role": "xuse"},                      # missing status
        "wuse": {"role": "wuse", "status": "bogus"},   # bad enum
        "cue": "not-a-dict",
        "muse": {"role": "muse", "status": "working",
                 "attempt_id": "T-1#1", "at": "2026-12-17T00:00:00+00:00",
                 "lease_expires": None, "progress": "ok"},
    }
    doc["questions"] = {
        "Q-001": {"id": "Q-001"},                     # missing keys
        "Q-002": {"id": "Q-002", "attempt_id": "T-1#1", "raised_by": "xuse",
                  "text": "选哪个", "options": {"a": "A", "b": "B"},
                  "recommendation": "a", "resolver": "muse",
                  "reversible": True, "default_option": "zzz",
                  "default_at": None, "raised_at": None,
                  "switched_to": None, "resolution": "forged",
                  "resolved_by": "xuse"},
        "Q-003": {"id": "Q-003", "attempt_id": "T-1#1", "text": "x",
                  "options": "ab", "resolver": "muse"},
    }
    doc["cards"] = {
        "A-001": {"id": "A-001"},                     # missing keys
        "A-002": {"id": "A-002", "attempt_id": "T-1#1",
                  "proposed_by": "xuse", "action": "rm -rf",
                  "kind": "bogus", "impact": "", "if_not_done": "",
                  "rollback": "", "confirmer": "user",
                  "status": "confirmed", "decided_by": "user",
                  "decided_at": None, "reason": ""},
        "A-003": {"id": "A-003", "attempt_id": "T-1#1",
                  "proposed_by": "xuse", "action": "deploy",
                  "kind": "irreversible", "impact": "", "if_not_done": "",
                  "rollback": "", "confirmer": "user",
                  "status": "bogus", "decided_by": None,
                  "decided_at": None, "reason": ""},
    }
    doc["_q_seq"] = "x"
    doc["_a_seq"] = -5
    b2 = Board()
    _dec_board(b2, doc)  # must not raise KeyError/ValueError
    assert b2.status_table["xuse"].status.value == "idle"
    assert b2.status_table["wuse"].status.value == "idle"
    assert "cue" not in b2.status_table
    assert b2.status_table["muse"].status.value == "working"
    assert set(b2.questions) == {"Q-002"}
    # Forged resolution/default dropped, question still answerable.
    assert b2.questions["Q-002"].resolution is None
    assert b2.questions["Q-002"].default_option is None
    assert set(b2.cards) == {"A-003"}
    # Unknown card status fails closed, never executable.
    assert b2.cards["A-003"].status.value == "rejected"
    with pytest.raises(FleetError):
        b2.guard_action("A-003", "deploy")
    # Seq floors: new Q/A ids cannot collide with stored ones.
    assert b2._q_seq >= 2 and b2._a_seq >= 3
    # Board usable + FileStore.load path equally safe.
    # B5-R1: T-1 has unresolved origin Q-002, so it is not claimable
    # until that question is resolved.
    assert [t.id for t in b2.claimable()] == []
    b2.resolve_question("Q-002", "a", "muse")
    assert [t.id for t in b2.claimable()] == ["T-1"]
    path = tmp_path / "board.json"
    path.write_text(json.dumps(
        {"format": "octopus-fleet-v1", "state": doc}), encoding="utf-8")
    b3 = Board()
    FileStore(str(path)).load(b3)
    assert set(b3.questions) == {"Q-002"} and set(b3.cards) == {"A-003"}


def test_f3_poisoned_partial_six_field_fails_merge_gate_and_accept():
    for field, poison in (("instruction", "text"),
                          ("deliverables", "PR"),
                          ("acceptance_criteria", ["x"]),
                          ("non_goals", ["x"])):
        b = board_with()
        aid = b.claim("T-1", "xuse")
        b.deliver(aid, "xuse", "pr#310", head="abc123")
        b.review("T-1", "wuse", True, head="abc123")
        assert b.merge_gate("T-1", "abc123")["ok"] is True
        doc = _enc_board(b)
        doc["tasks"]["T-1"][field] = poison
        b2 = Board()
        _dec_board(b2, doc)
        gate = b2.merge_gate("T-1", "abc123")
        assert gate["ok"] is False, (field, gate)
        assert any("six-field" in x for x in gate["blockers"]), gate
    # Review accept also fails closed on a partial card; return works.
    b = board_with()
    aid = b.claim("T-1", "xuse")
    b.deliver(aid, "xuse", "pr#310", head="abc123")
    doc = _enc_board(b)
    doc["tasks"]["T-1"]["deliverables"] = "PR"
    b2 = Board()
    _dec_board(b2, doc)
    with pytest.raises(FleetError, match="six-field"):
        b2.review("T-1", "wuse", True, head="abc123")
    b2.review("T-1", "wuse", False, note="六字段残缺, 返修")
    assert b2.tasks["T-1"].conclusion.verdict == "returned"
    # Legacy all-empty card keeps current behavior end to end.
    b3 = Board()
    b3.add_task("T-old", "legacy", dispatcher="muse", reviewer="wuse")
    aid3 = b3.claim("T-old", "xuse")
    b3.deliver(aid3, "xuse", "pr#1", head="h1")
    b3.review("T-old", "wuse", True, head="h1")
    assert b3.merge_gate("T-old", "h1")["ok"] is True


# ---------- HTTP layer: amend authorization + merge gate (B1/B2) ----------
def test_http_amend_role_matrix_and_merge_gate(tmp_path, monkeypatch):
    import json
    import os
    import sys
    from urllib.parse import quote

    sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
    from conftest import admit_agent
    from fastapi.testclient import TestClient

    from app.identity.keyhash import hash_key, hash_key_map

    tenant_keys = {"key-a": "tenant-a"}
    agent_keys = {
        "key-coder": {"agent_id": "coder", "tenant_id": "tenant-a"},
        "key-reviewer": {"agent_id": "reviewer", "tenant_id": "tenant-a"},
        # F1 legacy agent carrying a principal-token id.
        "key-user": {"agent_id": "user", "tenant_id": "tenant-a"},
    }
    db_path = tmp_path / "six-field.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS",
                       json.dumps(hash_key_map(tenant_keys)))
    monkeypatch.setenv("AI_FLEET_AGENT_API_KEYS",
                       json.dumps(hash_key_map(agent_keys)))
    monkeypatch.setenv("AI_FLEET_OPERATOR_API_KEY", hash_key("op-key-six"))
    import app.config as config

    config.DATABASE_PATH = str(db_path)
    from app import storage as db
    from app.main import app

    db.init_db()
    client = TestClient(app)
    admin = {"X-API-Key": "key-a"}
    coder = {"X-API-Key": "key-coder"}
    reviewer = {"X-API-Key": "key-reviewer"}
    for agent_id in ("coder", "reviewer"):
        r = client.post("/agents", json={"agent_id": agent_id, "name": agent_id,
                                         "endpoint": f"http://{agent_id}"},
                        headers=admin)
        assert r.status_code == 200, r.text
        admit_agent(client, "key-a", agent_id,
                    account_ref=f"six-field-{agent_id}")

    payload = {
        "task_id": "T-310", "title": "upload", "reviewer": "reviewer",
        "instruction": {"text": "把上传入口做进项目面板",
                        "kind": "original", "source": "user"},
        "deliverables": ["PR"],
        "acceptance_criteria": [{"text": "CI 全绿", "check": "gh pr checks"}],
        "non_goals": [{"text": "不改限额", "judge": "diff 无限额常量"}],
        "unresolved": ["等确认"],
    }
    r = client.post("/fleet/tasks", json=payload, headers=admin)
    assert r.status_code == 200, r.text
    amend = {"change": "清未决", "impact": "可领取", "unresolved": []}
    # Third-party/executor-to-be agent key cannot amend or clear unresolved.
    r = client.post("/fleet/tasks/T-310/amend", json=amend, headers=coder)
    assert r.status_code == 409, r.text
    # F1: registering a principal-token agent id is refused; a legacy
    # agent named "user" with its own key still cannot amend the
    # owner's card or forge kind=original.
    r = client.post("/agents", json={"agent_id": "user", "name": "user",
                                     "endpoint": "http://user"},
                    headers=admin)
    assert r.status_code == 400, r.text
    # F1r: every reserved system/principal id refused over HTTP too.
    from octopus.fleet.constants import RESERVED_AGENT_IDS

    for token in RESERVED_AGENT_IDS + (" Console ", "WORKER"):
        r = client.post("/agents", json={"agent_id": token, "name": token,
                                         "endpoint": "http://x"},
                        headers=admin)
        assert r.status_code == 400, (token, r.text)
    from app import registry

    registry.register_agent("tenant-a", "user", "user", "http://user", [],
                            allow_reserved=True)  # seed legacy row
    admit_agent(client, "key-a", "user", account_ref="six-field-user")
    fake_owner = {"X-API-Key": "key-user"}
    r = client.post("/fleet/tasks/T-310/amend", json=amend,
                    headers=fake_owner)
    assert r.status_code == 409, r.text
    r = client.post("/fleet/tasks/T-310/amend", headers=fake_owner, json={
        "change": "伪造原话", "impact": "x", "unresolved": [],
        "instruction": {"text": "forged owner words", "kind": "original",
                        "source": "user"}})
    assert r.status_code == 409, r.text
    # Reviewer may amend; tenant/owner may amend.
    r = client.post("/fleet/tasks/T-310/amend", json=amend, headers=reviewer)
    assert r.status_code == 200, r.text
    # S-F2: lease overflow is 422, never 500.
    r = client.post("/fleet/tasks/T-310/claim",
                    json={"lease_minutes": 10 ** 18}, headers=coder)
    assert r.status_code == 422, r.text
    r = client.post("/fleet/tasks/T-310/claim", json={}, headers=coder)
    assert r.status_code == 200, r.text
    attempt = r.json()["attempt_id"]
    # Holder (executor) may not amend its own card.
    r = client.post("/fleet/tasks/T-310/amend",
                    json={"change": "自改", "impact": "x"}, headers=coder)
    assert r.status_code == 409, r.text
    r = client.post(f"/fleet/attempts/{quote(attempt, safe='')}/deliver",
                    json={"output_ref": "pr#310", "head": "abc123"},
                    headers=coder)
    assert r.status_code == 200, r.text
    # Merge gate stays red before acceptance, green after.
    gate = client.get("/fleet/tasks/T-310/merge-gate",
                      params={"head": "abc123"}, headers=admin).json()
    assert gate["ok"] is False
    r = client.post("/fleet/tasks/T-310/review",
                    json={"accept": True, "head": "abc123"}, headers=reviewer)
    assert r.status_code == 200, r.text
    gate = client.get("/fleet/tasks/T-310/merge-gate",
                      params={"head": "abc123"}, headers=admin).json()
    assert gate["ok"] is True, gate
    # DONE card refuses amendment even from the owner.
    r = client.post("/fleet/tasks/T-310/amend",
                    json={"change": "事后改", "impact": "x"}, headers=admin)
    assert r.status_code == 409, r.text


# ---------- round-3 residuals F1r/F2r/F3r (review 6392563909) ----------
def test_f1r_reserved_system_ids_refused_at_registry():
    import os
    import sys

    sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
    from app import registry
    from octopus.fleet.constants import RESERVED_AGENT_IDS

    for token in RESERVED_AGENT_IDS + (" Console ", "WORKER", "Orchestrator"):
        with pytest.raises(ValueError, match="reserved_agent_id"):
            registry.register_agent("tenant-a", token, token, "http://x", [])


def test_f2r_poisoned_shapes_do_not_crash_load(tmp_path):
    import json

    from octopus.fleet.store import FileStore

    for lease in (float("inf"), float("-inf"), float("nan"), 1e18,
                  -5, "3600", 10 ** 400):
        b = board_with()
        doc = _enc_board(b)
        doc["tasks"]["T-1"]["lease_length"] = lease
        b2 = Board()
        _dec_board(b2, doc)  # must not raise
        assert b2.tasks["T-1"].lease_length is None, lease
    # Unhashable default/resolution + non-ASCII / oversize seq ids.
    b = board_with()
    doc = _enc_board(b)
    q = {"attempt_id": "T-1#1", "raised_by": "xuse", "text": "选哪个",
         "options": {"a": "A", "b": "B"}, "recommendation": "a",
         "resolver": "muse", "reversible": True, "default_at": None,
         "raised_at": None, "switched_to": None, "resolved_by": "xuse"}
    doc["questions"] = {
        "Q-²": dict(q, id="Q-²", default_option=[], resolution={}),
        "Q-" + "9" * 5000: dict(q, id="Q-" + "9" * 5000,
                                default_option={"x": 1}, resolution=["a"]),
        "Q-７": dict(q, id="Q-７", default_option="a", resolution="b"),
        "Q-007": dict(q, id="Q-007", default_option="a", resolution=None),
    }
    doc["cards"] = {"A-٣": {"id": "A-٣"}}
    path = tmp_path / "board.json"
    path.write_text(json.dumps(
        {"format": "octopus-fleet-v1", "state": doc}), encoding="utf-8")
    b2 = Board()
    FileStore(str(path)).load(b2)  # must not raise TypeError/ValueError
    assert b2.questions["Q-²"].default_option is None
    assert b2.questions["Q-²"].resolution is None
    assert b2._q_seq >= 7  # ASCII floor still honored, poison ignored


def test_f3r_total_six_field_wipe_fails_gate_and_accept():
    # Accepted DONE card, all four fields poisoned away on decode:
    # genuine conclusion survives but merge gate must stay red.
    b = board_with()
    aid = b.claim("T-1", "xuse")
    b.deliver(aid, "xuse", "pr#310", head="abc123")
    b.review("T-1", "wuse", True, head="abc123")
    assert b.merge_gate("T-1", "abc123")["ok"] is True
    doc = _enc_board(b)
    doc["tasks"]["T-1"].update(
        instruction="text", deliverables="PR",
        acceptance_criteria=["x"], non_goals="x")
    del doc["tasks"]["T-1"]["six_field_seen"]  # pre-flag stored card
    b2 = Board()
    _dec_board(b2, doc)
    gate = b2.merge_gate("T-1", "abc123")
    assert gate["ok"] is False and any("wiped" in x for x in gate["blockers"])
    # Roundtrip keeps the wipe visible (seen flag persisted).
    b2b = Board()
    _dec_board(b2b, _enc_board(b2))
    assert b2b.merge_gate("T-1", "abc123")["ok"] is False
    # IN_REVIEW total wipe: accept refused, return still works.
    b3 = board_with()
    aid3 = b3.claim("T-1", "xuse")
    b3.deliver(aid3, "xuse", "pr#310", head="abc123")
    doc3 = _enc_board(b3)
    doc3["tasks"]["T-1"].update(
        instruction="text", deliverables="PR",
        acceptance_criteria=["x"], non_goals="x")
    b4 = Board()
    _dec_board(b4, doc3)
    with pytest.raises(FleetError, match="wiped"):
        b4.review("T-1", "wuse", True, head="abc123")
    b4.review("T-1", "wuse", False, note="六字段全毁, 返修")
    # In-memory wipe of a seen card also fails closed.
    b5 = board_with()
    aid5 = b5.claim("T-1", "xuse")
    b5.deliver(aid5, "xuse", "pr#310", head="abc123")
    b5.review("T-1", "wuse", True, head="abc123")
    t5 = b5.tasks["T-1"]
    t5.instruction, t5.deliverables = Instruction(), []
    t5.acceptance_criteria, t5.non_goals = [], []
    assert b5.merge_gate("T-1", "abc123")["ok"] is False
    # Legacy all-empty card unchanged end to end (also via store).
    b6 = Board()
    b6.add_task("T-old", "legacy", dispatcher="muse", reviewer="wuse")
    aid6 = b6.claim("T-old", "xuse")
    b6.deliver(aid6, "xuse", "pr#1", head="h1")
    b7 = Board()
    _dec_board(b7, _enc_board(b6))
    b7.review("T-old", "wuse", True, head="h1")
    assert b7.merge_gate("T-old", "h1")["ok"] is True


def test_supp_s_f1_s_f3_s_f4():
    # S-F1: working heartbeat with garbage at loads; overdue survives.
    b = board_with()
    doc = _enc_board(b)
    doc["status_table"] = {"xuse": {"role": "xuse", "status": "working",
                                    "attempt_id": "T-1#1", "at": "garbage",
                                    "lease_expires": None, "progress": ""}}
    b2 = Board()
    _dec_board(b2, doc)
    assert b2.overdue_heartbeats() == []
    # S-F3: third party cannot resume (direct or via transition).
    b3 = board_with()
    b3.claim("T-1", "xuse")
    b3.suspend("T-1", "muse", "暂停")
    with pytest.raises(FleetError, match="may resume"):
        b3.resume("T-1", "gemini")
    with pytest.raises(FleetError, match="may resume"):
        b3.transition("T-1", "open", "gemini")
    b3.resume("T-1", "muse")
    assert b3.tasks["T-1"].status.value == "open"
    # S-F4: ZWSP-only six-field content is blank at creation and gate.
    zw = "\u200b\ufeff"
    with pytest.raises(FleetError):
        Board().add_task("T-z", "x", instruction=Instruction(zw, "original", "user"),
                         deliverables=[zw],
                         acceptance_criteria=[{"text": zw, "check": zw}],
                         non_goals=[{"text": zw, "judge": zw}])
    b4 = board_with()
    aid = b4.claim("T-1", "xuse")
    b4.deliver(aid, "xuse", "pr#310", head="abc123")
    b4.review("T-1", "wuse", True, head="abc123")
    doc4 = _enc_board(b4)
    doc4["tasks"]["T-1"].update(
        instruction={"text": zw, "kind": "original", "source": "user"},
        deliverables=[zw],
        acceptance_criteria=[{"text": zw, "check": zw}],
        non_goals=[{"text": zw, "judge": zw}])
    b5 = Board()
    _dec_board(b5, doc4)
    assert b5.merge_gate("T-1", "abc123")["ok"] is False


def test_f4r_content_free_six_fields_refused_at_creation_and_gate():
    # F4r: Cc / blank-glyph / combining-only / unassigned+private-use
    # text is blank, same as ZWSP. Each class alone in every six field
    # must be refused at creation and must fail merge_gate + accept
    # when poisoned into a stored card.
    classes = [
        "\x00\x01\x1b\x7f",          # Cc control
        "\u2800\u3164\uffa0\u115f\u1160",  # blank glyphs
        "\u0301\u034f\ufe0f",          # combining marks, no base
        "\u2065\ue000",                # Cn unassigned + Co private-use
    ]
    for junk in classes:
        with pytest.raises(FleetError):
            Board().add_task(
                "T-j", "x",
                instruction=Instruction(junk, "original", "user"),
                deliverables=[junk],
                acceptance_criteria=[{"text": junk, "check": junk}],
                non_goals=[{"text": junk, "judge": junk}])
        # Relay source of junk only fails attribution too.
        with pytest.raises(FleetError):
            Board().add_task(
                "T-j2", "x",
                **{**SIX, "instruction": Instruction("转述", "relay", junk)})
        b = board_with()
        aid = b.claim("T-1", "xuse")
        b.deliver(aid, "xuse", "pr#310", head="abc123")
        doc = _enc_board(b)
        doc["tasks"]["T-1"].update(
            instruction={"text": junk, "kind": "original", "source": "user"},
            deliverables=[junk],
            acceptance_criteria=[{"text": junk, "check": junk}],
            non_goals=[{"text": junk, "judge": junk}])
        b2 = Board()
        _dec_board(b2, doc)
        assert b2.merge_gate("T-1", "abc123")["ok"] is False
        with pytest.raises(FleetError):
            b2.review("T-1", "wuse", True, head="abc123")
    # Real text plus such padding still passes end to end.
    pad = classes[0] + classes[1] + classes[2]
    b3 = Board()
    b3.add_task("T-p", "x",
                instruction=Instruction(pad + "做上传入口" + pad,
                                        "original", "user"),
                deliverables=[pad + "PR"],
                acceptance_criteria=[{"text": "CI 全绿", "check": "gh" + pad}],
                non_goals=[{"text": "不改限额", "judge": "diff" + pad}])
    aid3 = b3.claim("T-p", "xuse")
    b3.deliver(aid3, "xuse", "pr#310", head="abc123")
    b3.review("T-p", "wuse", True, head="abc123")
    assert b3.merge_gate("T-p", "abc123")["ok"] is True


def test_f5r_lone_surrogate_stored_state_degrades_and_save_survives(tmp_path):
    # F5r: a lone surrogate in stored state (FileStore JSON poison)
    # loads degraded, the six-field gate stays closed, and later saves
    # + unrelated mutations succeed instead of UnicodeEncodeError
    # freezing persistence for the whole board.
    import json as _json

    from octopus.fleet.store import FileStore

    b = board_with()
    aid = b.claim("T-1", "xuse")
    b.deliver(aid, "xuse", "pr#310", head="abc123")
    b.review("T-1", "wuse", True, head="abc123")
    assert b.merge_gate("T-1", "abc123")["ok"] is True
    doc = _enc_board(b)
    lone = "\ud800"
    doc["tasks"]["T-1"].update(
        title=f"upload{lone}",
        instruction={"text": lone, "kind": "original", "source": "user"},
        acceptance_criteria=[{"text": "CI", "check": lone}],
        change_log=[{"at": "2026-12-17", "by": "muse",
                     "change": f"c{lone}", "impact": "i",
                     "instruction_version": 1}],
        unresolved=[lone],
        conclusion={"instruction_version": 1, "head": f"abc123{lone}",
                    "verdict": "accepted", "by": "wuse", "stale": False})
    path = tmp_path / "fleet.json"
    # ensure_ascii=True writes the \ud800 escape, like a legacy file.
    path.write_text(_json.dumps({"format": "octopus-fleet-v1", "state": doc}),
                    encoding="utf-8")
    b2 = Board()
    store = FileStore(str(path))
    fp = store.load(b2)
    t = b2.tasks["T-1"]
    # Degraded, not armed: no surrogate survives anywhere in the doc.
    assert lone not in _json.dumps(_enc_board(b2), ensure_ascii=False)
    _json.dumps(_enc_board(b2), ensure_ascii=False).encode("utf-8")
    assert b2.merge_gate("T-1", "abc123")["ok"] is False
    with pytest.raises(FleetError):
        b2.review("T-1", "wuse", True, head="abc123")
    # Save + unrelated mutation succeed; reload is clean.
    b2.add_task("T-2", "clean card")
    fp2 = store.save(b2, fp)
    assert fp2
    b3 = Board()
    store.load(b3)
    assert "T-2" in b3.tasks
    assert lone not in path.read_text(encoding="utf-8")


def test_f5r_surrogate_title_and_fields_sanitized_before_persist(tmp_path):
    # Board API entry: surrogate title/instruction/etc. are sanitized
    # (or refused when content-free), never persisted raw.
    import json as _json

    from octopus.fleet.store import FileStore

    lone = "\udfff"
    b = Board()
    t = b.add_task("T-1", f"title{lone}here", dispatcher="muse",
                   reviewer="wuse",
                   instruction=Instruction(f"do it{lone}", "original", "user"),
                   deliverables=[f"PR{lone}"],
                   acceptance_criteria=[{"text": "CI", "check": f"gh{lone}"}],
                   non_goals=[{"text": "no", "judge": "diff"}])
    assert lone not in t.title
    _json.dumps(_enc_board(b), ensure_ascii=False).encode("utf-8")
    store = FileStore(str(tmp_path / "fleet.json"))
    store.save(b)
    # Surrogate-only six fields are refused at creation.
    with pytest.raises(FleetError):
        Board().add_task(
            "T-j", "x",
            instruction=Instruction(lone, "original", "user"),
            deliverables=[lone],
            acceptance_criteria=[{"text": lone, "check": lone}],
            non_goals=[{"text": lone, "judge": lone}])
    # Trust fields cannot be minted by surrogate insertion: stripping
    # would make these "original"/"user"; replacement must not.
    doc = _enc_board(board_with())
    doc["tasks"]["T-1"]["instruction"] = {
        "text": "把上传入口做进项目面板", "kind": "orig\ud800inal",
        "source": "us\ud800er"}
    b2 = Board()
    _dec_board(b2, doc)
    assert b2.tasks["T-1"].instruction.text == ""
    assert b2.merge_gate("T-1", "abc123")["ok"] is False
    # Direct attribute mutation cannot arm a save crash either
    # (_enc_board encode guard), and a valid surrogate pair passed as
    # two code units combines into its astral character.
    b.tasks["T-1"].title = f"mutated{lone}"
    b.tasks["T-1"].unresolved.append(lone)
    _json.dumps(_enc_board(b), ensure_ascii=False).encode("utf-8")
    store.save(b)
    pair = Board().add_task("T-e", "emoji \ud83d\ude00")
    assert "\U0001f600" in pair.title


def test_f3_residual_blank_list_entries_close_merge_gate():
    # F3-residual (PR310 round 8): stored deliverables=["PR", ""]
    # decoded to ["PR"] (blank entries silently dropped) and passed
    # merge_gate. Blank/whitespace/non-str entries in deliverables,
    # criteria, non_goals and unresolved are a partial wipe: decode
    # preserves them and the gate stays closed. Sibling shapes all
    # covered, not just the named deliverables case.
    import copy

    def gate_after(mutate):
        b = board_with()
        aid = b.claim("T-1", "xuse")
        b.deliver(aid, "xuse", "pr#310", head="abc123")
        b.review("T-1", "wuse", True, head="abc123", instruction_version=1)
        assert b.merge_gate("T-1", "abc123")["ok"] is True
        doc = _enc_board(b)
        mutate(doc["tasks"]["T-1"])
        b2 = Board()
        _dec_board(b2, copy.deepcopy(doc))
        return b2.merge_gate("T-1", "abc123")

    for bad in (["PR", ""], ["PR", "  "], ["PR", None], ["PR", 7],
                ["", "PR"], ["\u200b", "PR"]):
        gate = gate_after(lambda t, bad=bad: t.update(deliverables=bad))
        assert gate["ok"] is False, bad
    for field, key in (("acceptance_criteria", "check"),
                       ("non_goals", "judge")):
        for bad in ([{"text": "x", key: "y"}, {"text": "", key: "y"}],
                    [{"text": "x", key: "y"}, {"text": "x", key: " "}],
                    [{"text": "x", key: "y"}, "junk"],
                    [{"text": "x", key: "y"}, {"text": "x"}]):
            gate = gate_after(
                lambda t, f=field, bad=bad: t.update({f: bad}))
            assert gate["ok"] is False, (field, bad)
    gate = gate_after(lambda t: t.update(unresolved=[""]))
    assert gate["ok"] is False
    # In-memory mutation shape (no decode round-trip) also closed.
    b = board_with()
    aid = b.claim("T-1", "xuse")
    b.deliver(aid, "xuse", "pr#310", head="abc123")
    b.review("T-1", "wuse", True, head="abc123", instruction_version=1)
    b.tasks["T-1"].deliverables = ["PR", ""]
    assert b.merge_gate("T-1", "abc123")["ok"] is False
