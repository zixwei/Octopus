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


# --- real router output shape (octopus-skill-router @ 8b387cd) ---
REAL_TRADING = {
    "task": "自动下单交易股票并付款", "task_type": "trading",
    "keywords": ["trading", "stock", "options", "broker"],
    "index_count": 17423,
    "candidates": [
        {"slug": "trading-broker", "score": 4, "action": "strong-warning",
         "risk_hits": [{"label": "spend-money", "action": "strong-warning"},
                       {"label": "trade", "action": "strong-warning"}],
         "confirmations_required": 3},
        {"slug": "trading-data", "score": 4, "action": "block",
         "risk_hits": [{"label": "credentials", "action": "block"},
                       {"label": "trade", "action": "strong-warning"}]},
        {"slug": "trading-insiders", "score": 4, "action": "block",
         "risk_hits": [{"label": "spend-money", "action": "strong-warning"},
                       {"label": "credentials", "action": "block"},
                       {"label": "insider", "action": "block"}]},
        {"slug": "trading-plan", "score": 4, "action": "ok",
         "risk_hits": []},
        {"slug": "tradingagents-astock", "score": 4,
         "action": "strong-warning",
         "risk_hits": [{"label": "spend-money",
                        "action": "strong-warning"}],
         "confirmations_required": 3}],
    "recommended": "trading-plan",
    "pending_confirmation": ["trading-broker", "tradingagents-astock"],
    "blocked_count": 2,
}

REAL_CSV = {
    "task": "分析这份 CSV 数据做图表", "task_type": "data-analysis",
    "keywords": ["data analysis", "csv", "chart", "spreadsheet", "pandas"],
    "candidates": [
        {"slug": "spreadsheet", "score": 4, "action": "ok", "risk_hits": []},
        {"slug": "gridcraft-spreadsheets", "score": 3,
         "action": "strong-warning",
         "risk_hits": [{"label": "spend-money",
                        "action": "strong-warning"}],
         "confirmations_required": 3}],
    "recommended": "spreadsheet",
    "pending_confirmation": ["gridcraft-spreadsheets"],
    "blocked_count": 0,
}


def test_real_trading_output_maps_all_five_types():
    events = harness.map_router_output(REAL_TRADING)
    types = [e["event_type"] for e in events]
    assert set(types) == set(harness.ROUTER_EVENT_TYPES)
    understood = [e for e in events
                  if e["event_type"] == "task_understood"][0]
    assert understood["detail"]["intent"] == "trading"
    search = [e for e in events if e["event_type"] == "skill_search"][0]
    assert search["detail"]["query"] == "trading stock options broker"
    blocked = {e["detail"]["slug"]: e["detail"] for e in events
               if e["event_type"] == "risk_blocked"}
    assert blocked["trading-data"]["risk"] == "credentials,trade"
    assert blocked["trading-insiders"]["risk"] == \
        "spend-money,credentials,insider"
    assert blocked["trading-broker"]["risk"] == \
        "strong-warning:spend-money,trade"
    assert blocked["trading-broker"]["pending_confirmation"] is True
    assert blocked["trading-broker"]["confirmations_required"] == 3
    selected = [e["detail"]["slug"] for e in events
                if e["event_type"] == "skill_selected"]
    assert selected == ["trading-plan"]


def test_real_csv_strong_warning_pending_not_allowed():
    events = harness.map_router_output(REAL_CSV)
    blocked = {e["detail"]["slug"]: e["detail"] for e in events
               if e["event_type"] == "risk_blocked"}
    assert blocked["gridcraft-spreadsheets"]["risk"] == \
        "strong-warning:spend-money"
    allowed = {e["detail"]["slug"] for e in events
               if e["event_type"] == "risk_allowed"}
    assert "gridcraft-spreadsheets" not in allowed
    selected = [e["detail"]["slug"] for e in events
                if e["event_type"] == "skill_selected"]
    assert selected == ["spreadsheet"]


def test_real_recommended_string_never_selects_blocked():
    payload = dict(REAL_TRADING, recommended="trading-data")
    events = harness.map_router_output(payload)
    selected = [e["detail"]["slug"] for e in events
                if e["event_type"] == "skill_selected"]
    assert selected == []
    json.dumps(events, ensure_ascii=False)
