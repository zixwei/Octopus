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
    # Reviewer may amend; tenant/owner may amend.
    r = client.post("/fleet/tasks/T-310/amend", json=amend, headers=reviewer)
    assert r.status_code == 200, r.text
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
