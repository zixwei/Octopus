"""#yahj8m observability phase 1: metrics registry, health probes,
alert dedup, structured-log sanitize (wuse PASS conditions).

- Dual format: Prometheus text + JSON, operator-only endpoint.
- Label whitelist hard rule: route/method/status_class/event_type/
  channel/result only. tenant/agent/task/trace ids never labels.
- Alert dedup 30-minute window; P0 first alert never swallowed;
  severity escalation bypasses dedup; sender failure degrades health.
- External audit anchor is a later card (wuse decision); this module
  only reports in-chain probe state, never pretends anchoring exists.
- Log retention default 14 days rotation (deployment-side config).
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time

LOG_RETENTION_DAYS = 14
LABEL_WHITELIST = frozenset({
    "route", "method", "status_class", "event_type", "channel",
    "result", "check", "severity",
})
_FORBIDDEN_LABELS = frozenset({
    "tenant_id", "agent_id", "task_id", "trace_id", "message_id",
})
_MAX_SERIES = 5000
_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0)


def _check_labels(labels):
    labels = dict(labels or {})
    bad = set(labels) - LABEL_WHITELIST
    if bad:
        raise ValueError(f"label not whitelisted: {sorted(bad)}")
    if set(labels) & _FORBIDDEN_LABELS:
        raise ValueError("identity label forbidden")
    return {k: str(v)[:128] for k, v in sorted(labels.items())}


class MetricsRegistry:
    """Process-local registry; restart resets (HELP says so)."""

    def __init__(self):
        self._lock = threading.Lock()
        self.started = time.time()
        self._counters = {}
        self._gauges = {}
        self._histograms = {}
        self._help = {}

    def _key(self, name, labels):
        return (name, tuple(_check_labels(labels).items()))

    def _room(self, store, key):
        return key in store or len(store) < _MAX_SERIES

    def inc(self, name, labels=None, value=1.0, help_text=""):
        key = self._key(name, labels)
        with self._lock:
            if not self._room(self._counters, key):
                return False
            self._counters[key] = self._counters.get(key, 0.0) + value
            if help_text:
                self._help[name] = help_text
            return True

    def set_gauge(self, name, value, labels=None, help_text=""):
        key = self._key(name, labels)
        with self._lock:
            if not self._room(self._gauges, key):
                return False
            self._gauges[key] = float(value)
            if help_text:
                self._help[name] = help_text
            return True

    def observe(self, name, value, labels=None, help_text=""):
        key = self._key(name, labels)
        with self._lock:
            if not self._room(self._histograms, key):
                return False
            h = self._histograms.setdefault(
                key, {"buckets": [0] * len(_BUCKETS),
                      "sum": 0.0, "count": 0})
            for i, bound in enumerate(_BUCKETS):
                if value <= bound:
                    h["buckets"][i] += 1
            h["sum"] += float(value)
            h["count"] += 1
            if help_text:
                self._help[name] = help_text
            return True

    def snapshot(self):
        with self._lock:
            def rows(store):
                return [{"name": n, "labels": dict(lb), "value": v}
                        for (n, lb), v in sorted(store.items())]
            hist = []
            for (n, lb), h in sorted(self._histograms.items()):
                hist.append({"name": n, "labels": dict(lb),
                             "buckets": [
                                 {"le": b, "count": c}
                                 for b, c in zip(_BUCKETS, h["buckets"])],
                             "sum": h["sum"], "count": h["count"]})
            return {
                "process_start_time_seconds": self.started,
                "counting": "per-process; resets on restart",
                "counters": rows(self._counters),
                "gauges": rows(self._gauges),
                "histograms": hist,
                "series": (len(self._counters) + len(self._gauges)
                           + len(self._histograms)),
            }

    def render_prometheus(self):
        snap = self.snapshot()
        lines = [
            "# HELP process_start_time_seconds Process start (unix); "
            "counters reset on restart.",
            "# TYPE process_start_time_seconds gauge",
            f"process_start_time_seconds {snap['process_start_time_seconds']}",
        ]
        seen = set()

        def label_text(labels):
            if not labels:
                return ""
            inner = ",".join(
                f'{k}="{v.replace(chr(92), chr(92)*2).replace(chr(34), chr(92)+chr(34))}"'
                for k, v in labels.items())
            return "{" + inner + "}"

        for kind, rows in (("counter", snap["counters"]),
                           ("gauge", snap["gauges"])):
            for row in rows:
                if row["name"] not in seen:
                    seen.add(row["name"])
                    lines.append(
                        f"# HELP {row['name']} "
                        f"{self._help.get(row['name'], row['name'])}")
                    lines.append(f"# TYPE {row['name']} {kind}")
                lines.append(
                    f"{row['name']}{label_text(row['labels'])} "
                    f"{row['value']}")
        for row in snap["histograms"]:
            if row["name"] not in seen:
                seen.add(row["name"])
                lines.append(f"# HELP {row['name']} "
                             f"{self._help.get(row['name'], row['name'])}")
                lines.append(f"# TYPE {row['name']} histogram")
            for bucket in row["buckets"]:
                lb = dict(row["labels"], le=str(bucket["le"]))
                lines.append(f"{row['name']}_bucket{label_text(lb)} "
                             f"{bucket['count']}")
            lb = dict(row["labels"], le="+Inf")
            lines.append(f"{row['name']}_bucket{label_text(lb)} "
                         f"{row['count']}")
            lines.append(f"{row['name']}_sum{label_text(row['labels'])} "
                         f"{row['sum']}")
            lines.append(f"{row['name']}_count{label_text(row['labels'])} "
                         f"{row['count']}")
        return "\n".join(lines) + "\n"


REGISTRY = MetricsRegistry()


class ProbeCache:
    """Cached health probes: /health and /ops/metrics never query DB
    on the request path; stale probe = degraded, failed = down."""

    def __init__(self, stale_after_seconds=120.0):
        self._lock = threading.Lock()
        self._checks = {}
        self.stale_after = stale_after_seconds

    def report(self, name, status, reason="", now=None):
        if status not in ("ok", "degraded", "down"):
            raise ValueError(f"bad probe status {status!r}")
        with self._lock:
            self._checks[name] = {
                "status": status, "reason": str(reason)[:200],
                "at": time.time() if now is None else now}

    def snapshot(self, now=None):
        now = time.time() if now is None else now
        out = {}
        with self._lock:
            items = dict(self._checks)
        for name in ("db", "audit_chain", "outbox", "sse"):
            row = items.get(name)
            if row is None:
                out[name] = {"status": "degraded",
                             "reason": "probe not run yet"}
            elif now - row["at"] > self.stale_after and row["status"] == "ok":
                out[name] = {"status": "degraded",
                             "reason": "probe stale"}
            else:
                out[name] = {"status": row["status"],
                             "reason": row["reason"]}
        return out

    @staticmethod
    def overall(checks):
        statuses = {c["status"] for c in checks.values()}
        if "down" in statuses:
            return "down"
        if "degraded" in statuses:
            return "degraded"
        return "ok"


PROBES = ProbeCache()


class AlertDedup:
    """30-minute dedup window. First alert (incl. P0) always sends;
    repeats inside the window are counted, not sent; a severity
    escalation bypasses dedup. Sender failure is counted and marks
    health degraded via the returned flag (caller reports probe)."""

    WINDOW_SECONDS = 30 * 60
    _SEVERITY_RANK = {"notice": 0, "warning": 1, "p1": 2, "p0": 3}

    def __init__(self, sender=None, registry=None):
        self._lock = threading.Lock()
        self._last = {}
        self.sender = sender  # callable(rule, severity, detail) -> bool
        self.registry = registry or REGISTRY

    def fire(self, rule, severity, detail="", now=None):
        now = time.time() if now is None else now
        rank = self._SEVERITY_RANK.get(str(severity).lower(), 1)
        key = str(rule)[:128]
        with self._lock:
            last = self._last.get(key)
            if (last is not None
                    and now - last["at"] < self.WINDOW_SECONDS
                    and rank <= last["rank"]):
                self.registry.inc(
                    "hub_alert_deduped_total",
                    {"result": "deduped", "severity": str(severity)})
                return {"sent": False, "deduped": True,
                        "degraded": False}
            self._last[key] = {"at": now, "rank": rank}
        sent, degraded = True, False
        if self.sender is not None:
            try:
                sent = bool(self.sender(key, severity, detail))
            except Exception:
                sent = False
            degraded = not sent
        self.registry.inc(
            "hub_alert_total",
            {"result": "ok" if sent else "fail",
             "severity": str(severity)})
        if degraded:
            PROBES.report("outbox", "degraded",
                          "alert sender failed (system.notice/wake)")
        return {"sent": sent, "deduped": False, "degraded": degraded}


ALERTS = AlertDedup()

# --- structured log sanitize: same caliber as client #419 ---
_HEADER_RE = re.compile(
    r"(?i)\b(authorization|proxy-authorization|authentication|"
    r"www-authenticate|cookie|set-cookie|cookie2|set-cookie2)"
    r"(\s*[:=]\s*|\s+)[^\r\n]*")
_SENSITIVE_KEY_RE = re.compile(
    r"(?i)\b(token|secret|password|passwd|pwd|api[_-]?key|"
    r"access[_-]?key|private[_-]?key|signature|sig|assertion|"
    r"credential|session|csrf|xsrf|totp|bearer|hmac|nonce|jwt)"
    r"(\s*[:=]\s*)(\"[^\"]*\"|'[^']*'|[^\s,;}\]]+)")
_BARE_SCHEME_RE = re.compile(
    r"(?i)\b(Bearer|Basic|Digest|Negotiate|NTLM)\s+[A-Za-z0-9._~+/=-]{8,}")
_URL_USERINFO_RE = re.compile(r"(://)[^/@\s:]+:[^/@\s]+@")


def sanitize_log_text(text):
    """Whole-header opaque + sensitive-key whole-value redaction.
    Never returns secret originals; safe on any input type."""
    out = str(text if text is not None else "")
    out = _HEADER_RE.sub(lambda m: m.group(1) + m.group(2) + "[redacted]",
                         out)
    out = _SENSITIVE_KEY_RE.sub(
        lambda m: m.group(1) + m.group(2) + "[redacted]", out)
    out = _BARE_SCHEME_RE.sub(lambda m: m.group(1) + " [redacted]", out)
    out = _URL_USERINFO_RE.sub(r"\1[redacted]@", out)
    return out[:4000]


class JsonLogFormatter(logging.Formatter):
    """One JSON object per line; msg sanitized; no null fields."""

    def format(self, record):
        row = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(
                record.created)) + f".{int(record.msecs):03d}Z",
            "level": record.levelname.lower(),
            "logger": record.name,
            "msg": sanitize_log_text(record.getMessage()),
        }
        for field in ("request_id", "trace_id", "correlation_id",
                      "tenant_id", "agent_id", "task_id",
                      "event_type", "duration_ms", "error_code"):
            value = getattr(record, field, None)
            if value is not None:
                row[field] = (sanitize_log_text(value)
                              if isinstance(value, str) else value)
        return json.dumps(row, ensure_ascii=False)


class MetricsMiddleware:
    """HTTP RED metrics. Route label is templated by the caller-
    supplied template function (traffic.route_template); raw ids
    never recorded. Fail-open: metrics never break requests."""

    def __init__(self, app, route_template=None, registry=None):
        self.app = app
        self.route_template = route_template or (lambda p: "/{other}")
        self.registry = registry or REGISTRY

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        started = time.monotonic()
        status = {"code": 500}

        async def capture(message):
            if message["type"] == "http.response.start":
                status["code"] = message.get("status", 500)
            await send(message)

        try:
            await self.app(scope, receive, capture)
        finally:
            try:
                route = self.route_template(scope.get("path") or "/")
                labels = {"route": route,
                          "method": scope.get("method", "GET"),
                          "status_class":
                              f"{min(status['code'] // 100, 5)}xx"}
                self.registry.inc("hub_http_requests_total", labels,
                                  help_text="HTTP requests by route")
                self.registry.observe(
                    "hub_http_request_duration_seconds",
                    time.monotonic() - started, {"route": route},
                    help_text="HTTP request duration seconds")
                if status["code"] == 500:
                    self.registry.inc("hub_http_5xx_total",
                                      {"route": route})
            except Exception:
                pass
