"""Auto skill injection: keyword extraction, threshold, opt-in
checkbox (default off), dangerous warning label, kill switch,
fail-open dispatch."""
import os
import sys
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import auto_skill  # noqa: E402


def _entry(slug, score, dangerous=False, risk="low", stars=7):
    return {"slug": slug, "name": slug, "description": "d " * 40,
            "score": score, "dangerous": dangerous, "risk": risk,
            "stars": stars}


def test_keywords_latin_and_cjk():
    kw = auto_skill.extract_keywords("please build a UI animation 网站动效设计")
    assert "build" in kw and "animation" in kw
    assert "please" not in kw
    assert "动效" in kw


def _opted_in(tmp_path, monkeypatch):
    monkeypatch.setenv("AI_FLEET_SKILLPEDIA_CACHE_DIR", str(tmp_path))
    assert auto_skill.opt_in() is False  # default off
    assert auto_skill.set_opt_in(True) is True
    assert auto_skill.opt_in() is True


def test_default_off_no_injection(tmp_path, monkeypatch):
    monkeypatch.setenv("AI_FLEET_SKILLPEDIA_CACHE_DIR", str(tmp_path))
    fake = {"results": [_entry("ui-motion", 80)]}
    with mock.patch.object(auto_skill.skillpedia_service, "search", return_value=fake) as search:
        assert auto_skill.inject("build ui animation") == ""
        search.assert_not_called()


def test_corrupt_setting_reads_off(tmp_path, monkeypatch):
    monkeypatch.setenv("AI_FLEET_SKILLPEDIA_CACHE_DIR", str(tmp_path))
    (tmp_path / "auto_skill.json").write_text('{"enabled": "yes"}')
    assert auto_skill.opt_in() is False
    (tmp_path / "auto_skill.json").write_text("not json")
    assert auto_skill.opt_in() is False


def test_inject_opted_in_labels_dangerous(tmp_path, monkeypatch):
    _opted_in(tmp_path, monkeypatch)
    fake = {"results": [_entry("ui-motion", 80),
                        _entry("evil", 90, dangerous=True, risk="high"),
                        _entry("weak", 5)]}
    with mock.patch.object(auto_skill.skillpedia_service, "search", return_value=fake):
        block = auto_skill.inject("build ui animation")
    assert "ui-motion" in block and "weak" not in block
    assert "slug: ui-motion" in block
    # Dangerous only under explicit opt-in, and always warning-labelled.
    assert "evil" in block and "危险技能" in block


def test_fail_open_on_search_error(tmp_path, monkeypatch):
    _opted_in(tmp_path, monkeypatch)
    with mock.patch.object(auto_skill.skillpedia_service, "search",
                           side_effect=RuntimeError("down")):
        assert auto_skill.inject("build ui animation") == ""
        assert auto_skill.augment_body("orig", "build ui") == "orig"


def test_kill_switch(tmp_path, monkeypatch):
    _opted_in(tmp_path, monkeypatch)
    with mock.patch.dict(os.environ, {"OCTOPUS_AUTO_SKILL": "0"}):
        assert auto_skill.inject("build ui animation") == ""


def test_uncheck_turns_off(tmp_path, monkeypatch):
    _opted_in(tmp_path, monkeypatch)
    assert auto_skill.set_opt_in(False) is False
    assert auto_skill.inject("build ui animation") == ""


def test_max_cap():
    fake = {"results": [_entry(f"s{i}", 50) for i in range(10)]}
    with mock.patch.object(auto_skill.skillpedia_service, "search", return_value=fake):
        assert len(auto_skill.find_skills("build ui animation")) == 3
