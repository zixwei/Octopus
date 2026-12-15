"""Router event harness (#b9f7g0 attempt 6): router JSON -> #179
ledger contract mapping, validation, and the in-process timeline /
audit-page integration path. Samples are synthetic harness inputs,
not router-core output (#tqjxcm code is not in this repo yet)."""
import importlib.util
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

import pytest

_spec = importlib.util.spec_from_file_location(
    "router_event_harness",
    os.path.join(os.path.dirname(__file__), "..", "scripts",
                 "router_event_harness.py"))
harness = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(harness)


def test_map_covers_all_five_types_for_blocking_sample():
    events = harness.map_router_output(harness.SYNTHETIC_SAMPLES["trading"])
    types = [e["event_type"] for e in events]
    assert types[0] == "task_understood" and types[1] == "skill_search"
    assert set(types) == set(harness.ROUTER_EVENT_TYPES)
    blocked = [e for e in events if e["event_type"] == "risk_blocked"]
    assert len(blocked) == 4
    assert all(e["detail"]["risk"] == "live-trading" for e in blocked)
    selected = [e for e in events if e["event_type"] == "skill_selected"]
    assert [e["detail"]["slug"] for e in selected] == ["trading-plan"]


def test_blocked_wins_over_selected():
    events = harness.map_router_output({
        "task": "t", "query": "q",
        "hits": [{"slug": "x", "score": 1}],
        "selected": {"slug": "x", "score": 1, "reason": "r"},
        "blocked": [{"slug": "x", "risk": "money", "reason": "paid"}]})
    types = [e["event_type"] for e in events]
    assert "risk_blocked" in types and "skill_selected" not in types


def test_validate_rejects_unknown_type_and_sensitive_keys():
    with pytest.raises(ValueError):
        harness.validate_events([{"event_type": "nope", "detail": {}}])
    with pytest.raises(ValueError):
        harness.validate_events([{
            "event_type": "skill_selected",
            "detail": {"slug": "x", "score": 1, "reason": "r",
                       "api_token": "leak"}}])
    with pytest.raises(ValueError):
        harness.validate_events([{
            "event_type": "risk_blocked",
            "detail": {"slug": "x", "risk": "money"}}])  # reason missing


def test_map_output_is_json_serialisable():
    for sample in harness.SYNTHETIC_SAMPLES.values():
        json.dumps(harness.map_router_output(sample), ensure_ascii=False)


def test_selftest_end_to_end():
    # Subprocess isolation: the selftest rewires Hub env keys + DB path,
    # which must not leak into the rest of the suite (CI caught exactly
    # that leak: later smoke/skillpedia tests 401'd on the harness keys).
    import subprocess
    script = os.path.join(os.path.dirname(__file__), "..", "scripts",
                          "router_event_harness.py")
    r = subprocess.run([sys.executable, script, "selftest"],
                       capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "HARNESS SELFTEST PASS" in r.stdout
