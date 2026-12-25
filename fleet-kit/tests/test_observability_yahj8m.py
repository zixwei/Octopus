"""#yahj8m observability phase 1 pins (wuse PASS + FAIL B1-B5)."""
import logging
import math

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


def test_label_values_normalized_no_injection_no_cardinality():
    # B3: newline method renders no forged series; arbitrary
    # methods fold to OTHER; bad status_class folds to unknown.
    r = m.MetricsRegistry()
    r.inc("hub_http_requests_total",
          {"route": "/tasks", "method": "GET\nforged_total 1",
           "status_class": "9xx"})
    for i in range(50):
        r.inc("hub_http_requests_total",
              {"route": "/tasks", "method": f"BREW{i}",
               "status_class": "2xx"})
    text = r.render_prometheus()
    assert "\nforged_total" not in text
    assert 'method="OTHER"' in text
    assert 'status_class="unknown"' in text
    assert r.snapshot()["series"] == 2
    try:
        r.inc("bad-name\nforged 1")
        raise AssertionError("metric name")
    except ValueError:
        pass


def test_numeric_validity_fail_closed():
    # B5: NaN/Inf/negative/bool rejected, nothing stored.
    r = m.MetricsRegistry()
    for call in (
            lambda: r.inc("x_total", value=math.nan),
            lambda: r.inc("x_total", value=math.inf),
            lambda: r.inc("x_total", value=-1),
            lambda: r.inc("x_total", value=True),
            lambda: r.observe("h_seconds", -5),
            lambda: r.observe("h_seconds", math.nan),
            lambda: r.set_gauge("g", math.inf)):
        try:
            call()
            raise AssertionError(call)
        except ValueError:
            pass
    assert r.snapshot()["series"] == 0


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
                     registry=m.MetricsRegistry(),
                     probes=m.ProbeCache())
    assert a.fire("audit", "p1", now=1000)["sent"]
    assert a.fire("audit", "p1", now=1100)["deduped"]
    assert a.fire("audit", "p0", now=1200)["sent"]
    assert a.fire("audit", "p0", now=1200 + 1801)["sent"]
    assert len(sent) == 3


def test_alert_sender_failure_retry_not_deduped():
    # B4: failure at t must not dedupe the retry at t+100.
    calls = []

    def sender(*x):
        calls.append(x)
        return len(calls) > 1

    a = m.AlertDedup(sender=sender, registry=m.MetricsRegistry(),
                     probes=m.ProbeCache())
    assert a.fire("wake", "p0", now=2000)["degraded"]
    assert a.fire("wake", "p0", now=2100)["sent"]
    assert a.fire("wake", "p0", now=2200)["deduped"]
    assert len(calls) == 2


def test_probe_cache_stale_degraded():
    p = m.ProbeCache()
    p.report("db", "ok", now=100)
    assert p.snapshot(now=100)["db"]["status"] == "ok"
    assert p.snapshot(now=100)["sse"]["status"] == "degraded"
    assert p.snapshot(now=1000)["db"]["status"] == "degraded"
    for name in ("audit_chain", "outbox", "sse"):
        p.report(name, "ok", now=100)
    assert p.overall(p.snapshot(now=100)) == "ok"


def test_sanitize_json_escaped_camel_matrix():
    # B2: JSON / escaped / camel / underscore / hyphen forms.
    secret = "abc123secretvalue"
    for text in (
            '{"token": "%s"}' % secret,
            '{"access_token": "%s"}' % secret,
            '{\\"token\\": \\"%s\\"}' % secret,
            "accessToken=%s" % secret,
            "client-secret: %s" % secret,
            "refreshToken='%s'" % secret,
            '{"my_api_key_value": "%s"}' % secret,
            '{"token": {"nested": "%s"}}' % secret,
            "Authorization: Bearer %s" % secret,
            "Cookie: session=%s" % secret,
            "https://user:%s@example.com/x" % secret):
        assert secret not in m.sanitize_log_text(text), text
    # Baseline words are not redacted.
    baseline = "design author keyboard signal tokenizer secretary"
    assert m.sanitize_log_text(baseline) == baseline


def test_sanitize_and_json_log():
    s = m.sanitize_log_text(
        "Authorization: Bearer abcdefghij token=xyz "
        "https://u:p@h/x Cookie: a=1; b=2")
    assert "abcdefghij" not in s and "xyz" not in s
    assert "u:p" not in s
    rec = logging.LogRecord("x", logging.INFO, "f", 1,
                            '{"token": "abc123"}', (), None)
    assert "abc123" not in m.JsonLogFormatter().format(rec)
    assert m.LOG_RETENTION_DAYS == 14
    handler = m.install_json_logging("yahj8m_test_logger")
    assert m.install_json_logging("yahj8m_test_logger") is handler
