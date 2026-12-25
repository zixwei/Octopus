"""#yahj8m observability phase 1 pins (wuse PASS conditions)."""
import logging

from app.observability import metrics as m


def test_label_whitelist_rejects_identity():
    r = m.MetricsRegistry()
    r.inc("hub_http_requests_total",
          {"route": "/tasks", "method": "GET", "status_class": "2xx"})
    for bad in ({"tenant_id": "t"}, {"agent_id": "a"},
                {"task_id": "t"}, {"free": "x"}):
        try:
            r.inc("x_total", bad)
            raise AssertionError(bad)
        except ValueError:
            pass
    assert "hub_http_requests_total" in r.render_prometheus()
    assert r.snapshot()["series"] == 1


def test_histogram_dual_format():
    r = m.MetricsRegistry()
    r.observe("hub_http_request_duration_seconds", 0.03,
              {"route": "/tasks"})
    text = r.render_prometheus()
    assert "hub_http_request_duration_seconds_bucket" in text
    assert r.snapshot()["histograms"][0]["count"] == 1


def test_alert_dedup_p0_first_escalation_bypass():
    sent = []
    a = m.AlertDedup(sender=lambda *x: sent.append(x) or True,
                     registry=m.MetricsRegistry())
    assert a.fire("audit", "p1", now=1000)["sent"]
    assert a.fire("audit", "p1", now=1100)["deduped"]
    assert a.fire("audit", "p0", now=1200)["sent"]
    assert a.fire("audit", "p0", now=1200 + 1801)["sent"]
    assert len(sent) == 3


def test_alert_sender_failure_degrades():
    a = m.AlertDedup(sender=lambda *x: False,
                     registry=m.MetricsRegistry())
    assert a.fire("wake", "p0", now=2000)["degraded"]


def test_probe_cache_stale_degraded():
    p = m.ProbeCache()
    p.report("db", "ok", now=100)
    assert p.snapshot(now=100)["db"]["status"] == "ok"
    assert p.snapshot(now=100)["sse"]["status"] == "degraded"
    assert p.snapshot(now=1000)["db"]["status"] == "degraded"


def test_sanitize_and_json_log():
    s = m.sanitize_log_text(
        "Authorization: Bearer abcdefghij token=xyz "
        "https://u:p@h/x Cookie: a=1; b=2")
    assert "abcdefghij" not in s and "xyz" not in s
    assert "u:p" not in s
    rec = logging.LogRecord("x", logging.INFO, "f", 1,
                            "token=abc123", (), None)
    assert "abc123" not in m.JsonLogFormatter().format(rec)
    assert m.LOG_RETENTION_DAYS == 14
