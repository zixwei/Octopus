import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from app.ops_contracts import (alert_level, dedup_alerts, verify_restore,
    validate_envelope, mcp_write_decision, cost_reconcile, route_model,
    AMD_WHITELIST)

def test_alert_mapping():
    assert alert_level("listener_killed", recovered_seconds=30) == "info"
    assert alert_level("listener_killed", recovered_seconds=300) == "warning"
    assert alert_level("db_disconnected") == "critical"
    assert alert_level("backup_overdue") == "warning"
    assert alert_level("cert_expiring", cert_days_left=10) == "info"
    assert alert_level("cert_expiring", cert_days_left=2) == "critical"

def test_dedup_no_spam():
    out = dedup_alerts([{"cause": "db", "level": "critical"}] * 5)
    assert len(out) == 1 and out[0]["count"] == 5

def _counts(): return {"tasks": 10, "agents": 6, "secrets_meta": 3}
def _samples(n=20): return [({"id": i}, {"id": i}) for i in range(n)]

def test_restore_pass_isolated():
    r = verify_restore(_counts(), _counts(), _samples(),
                       isolated=True, overwrites_production=False)
    assert r["verdict"] == "PASS"

def test_restore_fail_variants():
    assert verify_restore(_counts(), _counts(), _samples(),
        isolated=False, overwrites_production=False)["verdict"] == "FAIL"
    assert verify_restore(_counts(), _counts(), _samples(),
        isolated=True, overwrites_production=True)["verdict"] == "FAIL"
    bad = _counts(); bad["tasks"] = 9
    assert verify_restore(_counts(), bad, _samples(),
        isolated=True, overwrites_production=False)["verdict"] == "FAIL"
    s = _samples(); s[0] = ({"id": 0}, {"id": 99})
    assert verify_restore(_counts(), _counts(), s,
        isolated=True, overwrites_production=False)["verdict"] == "FAIL"
    assert verify_restore(_counts(), _counts(), _samples(19),
        isolated=True, overwrites_production=False)["verdict"] == "FAIL"

def _env(v="2.0"):
    return {"version": v, "task_id": "t1", "attempt": 1, "holder": "wuse",
            "lease_until": "2026-12-24T20:00:00-05:00",
            "acceptance": "PASS", "deliverables": []}

def test_envelope_old_and_new():
    assert validate_envelope(_env("1.0"))["ok"]
    assert validate_envelope(_env("2.1"))["ok"]
    e = _env(); e["future_field"] = 1
    assert validate_envelope(e)["ok"]  # unknown ignored
    e = _env(); del e["holder"]
    assert not validate_envelope(e)["ok"]
    assert not validate_envelope(_env("3.0"))["ok"]
    assert not validate_envelope("x")["ok"]
    assert not validate_envelope([])["ok"]

def test_mcp_write():
    base = dict(registered=True, is_write=True, confirmer="guse",
                acceptor="guse", confirmed=True, timed_out=False)
    assert mcp_write_decision(**base)["allow"]
    assert not mcp_write_decision(**{**base, "registered": False})["allow"]
    assert not mcp_write_decision(**{**base, "timed_out": True})["allow"]
    assert not mcp_write_decision(**{**base, "confirmer": "wuse"})["allow"]
    assert mcp_write_decision(**{**base, "is_write": False,
        "confirmed": False})["allow"]

def test_cost_per_unit_no_conversion():
    r = cost_reconcile([
        {"agent": "wuse", "tokens": 100, "points": 2, "usd": None, "gpu_hours": 0},
        {"agent": "wuse", "tokens": 50, "points": 1, "usd": 0.5, "gpu_hours": 0}])
    assert r["totals"] == {"tokens": 150, "points": 3, "usd": 0.5, "gpu_hours": 0}
    assert r["unknown_counts"]["usd"] == 1
    assert r["by_agent"]["wuse"]["tokens"] == 150

def test_routing_whitelist_and_fallback():
    assert route_model("review_second_read")["model"] in AMD_WHITELIST
    r = route_model("code", failed=("Qwen4-35B-A3B",))
    assert r["model"] == "DeepSeek-V4.1-Flash" and r["fallback_used"]
    assert route_model("code", failed=AMD_WHITELIST)["model"] is None
