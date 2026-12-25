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


def test_sanitize_camel_compound_matrix():
    # B2 round 2: camel prefix/suffix compounds redact via key
    # normalization; baselines with values stay verbatim.
    secret = "abc123secretvalue"
    for text in (
            '{"myToken": "%s"}' % secret,
            '{"authToken": "%s"}' % secret,
            '{"tokenValue": "%s"}' % secret,
            '{"csrfToken": "%s"}' % secret,
            '{"sessionId": "%s"}' % secret,
            "myToken=%s" % secret,
            "auth.token=%s" % secret,
            '{"apiKey": "%s"}' % secret,
            '{"privateKey": "%s"}' % secret):
        assert secret not in m.sanitize_log_text(text), text
    for text in (
            "design=abc123", "author=abc123", "keyboard=abc123",
            "signal=abc123", "tokenizer=abc123",
            "secretary=abc123", "sessionCount=3"):
        # sessionCount: session part redacts (fail-closed), the
        # rest are single-part baselines and stay.
        if text.startswith("sessionCount"):
            assert "3" not in m.sanitize_log_text(text).split("=")[1]
        else:
            assert m.sanitize_log_text(text) == text, text


def test_alert_failure_backoff_fixed_anchor_escalation():
    # B1: failed attempt backs off 60s fixed-anchor (probe loop
    # cannot audit-flood); suppressed returns degraded, escalation
    # bypasses, retry after the window sends and commits dedup.
    calls = []

    def sender(*x):
        calls.append(x)
        return len(calls) > 2

    a = m.AlertDedup(sender=sender, registry=m.MetricsRegistry(),
                     probes=m.ProbeCache())
    assert a.fire("wake", "p1", now=3000)["degraded"]
    suppressed = a.fire("wake", "p1", now=3015)
    assert suppressed["degraded"] and suppressed["deduped"]
    assert len(calls) == 1
    assert a.fire("wake", "p0", now=3030)["degraded"]  # escalation
    assert len(calls) == 2
    assert a.fire("wake", "p0", now=3045)["deduped"]
    assert len(calls) == 2
    assert a.fire("wake", "p0", now=3100)["sent"]
    assert a.fire("wake", "p0", now=3200)["deduped"]
    assert len(calls) == 3


def test_alert_sender_no_channel_is_failure(monkeypatch):
    # B1 pin discriminating no_channel: audit-only is failure,
    # queued lead wake is success, no configured lead is failure.
    import json as _json

    from app import main

    monkeypatch.setattr(main.audit, "record", lambda *a, **k: None)
    monkeypatch.setenv(
        "AI_FLEET_FLEET_LEAD_AGENT",
        _json.dumps({"tenant-a": "lead-a"}))
    seen = []
    monkeypatch.setattr(
        main.wake_notify, "notify",
        lambda t, a, r, **k: seen.append((t, a)) or "no_channel")
    assert main._alert_sender("audit_chain", "p0", "x") is False
    assert seen == [("tenant-a", "lead-a")]
    monkeypatch.setattr(
        main.wake_notify, "notify", lambda *a, **k: "queued")
    assert main._alert_sender("audit_chain", "p0", "x") is True
    monkeypatch.setattr(
        main.wake_notify, "notify", lambda *a, **k: "downgraded")
    assert main._alert_sender("audit_chain", "p0", "x") is False
    monkeypatch.delenv("AI_FLEET_FLEET_LEAD_AGENT")
    assert main._alert_sender("audit_chain", "p0", "x") is False


def test_sanitize_lowercase_compound_and_nested_matrix():
    # B2 round 3: (a) single lowercase concatenated compounds
    # hit the compound set via the joined key; (b) a
    # non-sensitive outer pair rescans its value so nested /
    # query sensitive pairs cannot hide inside it. Full matrix:
    # camel + lowercase concatenated + nested/query + prior
    # forms; baselines stay verbatim.
    secret = "abc123secretvalue"
    for text in (
            # (a) lowercase concatenated compounds (wuse 8)
            "apikey=%s" % secret, "privatekey=%s" % secret,
            "accesstoken=%s" % secret, "refreshtoken=%s" % secret,
            "clientsecret=%s" % secret, "sessionid=%s" % secret,
            "secretkey=%s" % secret, "signingkey=%s" % secret,
            '{"apikey": "%s"}' % secret,
            '{"sessionid": "%s"}' % secret,
            # camel compounds (prior round, regression pin)
            '{"myToken": "%s"}' % secret,
            '{"authToken": "%s"}' % secret,
            '{"tokenValue": "%s"}' % secret,
            '{"csrfToken": "%s"}' % secret,
            '{"sessionId": "%s"}' % secret,
            # (b) nested / query pairs (wuse 5)
            "msg=token=%s" % secret,
            '{"msg": "token=%s"}' % secret,
            "url=https://h/p?token=%s" % secret,
            "a=1&token=%s" % secret,
            "redirect=/cb?sessionid=%s" % secret,
            # hold-out siblings: deeper nesting, fragment,
            # quoted nesting, compound with affixes, other
            # compounds, multi-param query
            "msg=msg=token=%s" % secret,
            "redirect=/cb#token=%s" % secret,
            'msg="x token=%s y"' % secret,
            "note=apikey=%s" % secret,
            "url=https://h/p?a=1&sessionid=%s&b=2" % secret,
            '{"outer": {"msg": "token=%s"}}' % secret,
            "APIKEY=%s" % secret, "x-api-key=%s" % secret,
            "apikeyid=%s" % secret, "accesskey=%s" % secret,
            "sshkey=%s" % secret,
            "secrets=%s" % secret, "tokens=%s" % secret,
            # B2(c) (i) quoted inner key consumed as outer value:
            # sensitive-first quoted-pair scan, not value rescan
            'msg="token":"%s"' % secret,
            'note="apikey":"%s"' % secret,
            "msg=%22token%22%3A%22" + secret + "%22",
            "msg='token':'%s'" % secret,
            'msg="token" : "%s"' % secret,
            'msg="token"=%s' % secret,
            'msg="a":"token":"%s"' % secret,
            'msg=msg="token":"%s"' % secret,
            'token="design":"%s"' % secret,
            # B2(c) (ii) percent-encoded query delimiters decode
            # in the unescape layer before the KV scan
            "redirect=/cb?next=/x%3Ftoken%3D" + secret,
            "url=/x%3Ftoken=" + secret,
            "url=/x%3ftoken=" + secret,
            "url=/x%26token=" + secret,
            "url=/x%23token=" + secret,
            # B2(d) chained quoted value remainder: the whole
            # chain is the sensitive value, never a tail
            'msg="token":"a":"%s"' % secret,
            'msg="token":"a":"b":"%s"' % secret,
            "msg='token':'a':'%s'" % secret,
            'msg="apikey":"x":"%s"' % secret,
            'msg="token"="a"="%s"' % secret,
            'msg="token" : "a" : "%s"' % secret,
            "msg=%22token%22%3A%22a%22%3A%22" + secret + "%22",
            # B2(d) siblings: mixed quotes/separators, nested
            # sensitive in chain, object/array/unquoted and
            # whitespace-quoted remainders, generic KV chain
            "msg=\"token\":'a':\"%s\"" % secret,
            'msg="token":"a"="%s"' % secret,
            'msg="a":"token":"x":"%s"' % secret,
            'msg="token":{"x":1}:"%s"' % secret,
            'msg="token":[1,2]:"%s"' % secret,
            'msg="token":"a":%s' % secret,
            'msg="token":"a" "%s"' % secret,
            'msg="token"::"%s"' % secret,
            'token="a":"%s"' % secret,
            'token="a":%s' % secret,
            'token={"x":1}:"%s"' % secret,
            'token=[1,2]:"%s"' % secret,
            'token="a" "%s"' % secret,
            # rescan depth cap fails closed, never verbatim
            "msg=" * 12 + "token=" + secret):
        assert secret not in m.sanitize_log_text(text), text
    for text in (
            "design=abc123", "author=abc123", "keyboard=abc123",
            "signal=abc123", "tokenizer=abc123",
            "secretary=abc123", "monkey=abc123",
            "url=https://h/p?page=2", "a=1&b=2",
            "note=design=abc123",
            'msg="design":"abc123"',
            'note="author":"abc123"',
            'msg="tokenizer":"abc123"',
            # B2(d) baselines: non-sensitive chains and
            # comma-separated pairs stay verbatim
            'msg="design":"a":"abc123"',
            'msg="author" : "a" : "abc123"',
            '{"design": "abc123", "author": "abc123"}',
            'note="hello" "world"',
            'design="a":"abc123"'):
        assert m.sanitize_log_text(text) == text, text
