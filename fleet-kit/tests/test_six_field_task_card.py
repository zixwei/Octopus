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
    assert b.merge_gate("T-1", "abc123")["ok"] is True
    assert b.merge_gate("T-1", "def456")["ok"] is False
    with pytest.raises(FleetError, match="bound to head"):
        b.review("T-1", "wuse", True, head="def456")
    b.review("T-1", "wuse", True, head="abc123", instruction_version=1)
    assert b.tasks["T-1"].conclusion.verdict == "accepted"
    b.amend_instruction("T-1", "muse", "改范围", "结论失效")
    gate = b.merge_gate("T-1", "abc123")
    assert gate["ok"] is False and any("stale" in x for x in gate["blockers"])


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
