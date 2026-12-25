"""#yahj8m observability phase 1: metrics registry, health probes,
alert dedup, structured-log sanitize (wuse PASS conditions).

- Dual format: Prometheus text + JSON, operator-only endpoint.
- Label whitelist hard rule: route/method/status_class/event_type/
  channel/result/check/severity only, values normalized at the
  registry layer (whitelists + unknown/other buckets + distinct
  caps). tenant/agent/task/trace ids never labels.
- Alert dedup 30-minute window; P0 first alert never swallowed;
  severity escalation bypasses dedup; dedup commits only on sender
  success (failure retry is never deduped away); sender failure
  degrades health.
- External audit anchor is a later card (wuse decision); this module
  only reports in-chain probe state, never pretends anchoring exists.
- Log retention default 14 days rotation (deployment-side config).
  JsonLogFormatter is installed on the hub logger by main.py.
"""
from __future__ import annotations

import json
import logging
import math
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
_METRIC_NAME_RE = re.compile(r"^[a-zA-Z_:][a-zA-Z0-9_:]{0,127}$")
# B3: label VALUES are normalized here, one layer, never free-form.
_VALUE_WHITELISTS = {
    "method": frozenset({
        "GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS",
        "TRACE", "CONNECT"}),
    "status_class": frozenset({"1xx", "2xx", "3xx", "4xx", "5xx"}),
    "result": frozenset({
        "ok", "fail", "deduped", "backoff", "timeout", "duplicate",
        "degraded",
        "down", "unknown"}),
    "severity": frozenset({"notice", "warning", "p1", "p0"}),
    "channel": frozenset({
        "sse", "wake_email", "webhook", "longpoll", "wake", "email"}),
    "check": frozenset({"db", "audit_chain", "outbox", "sse"}),
}
_VALUE_FALLBACK = {"method": "OTHER"}
# Free-ish values (route templates, registered event types) still get
# format checks + a distinct-value cap folding to "other", so a
# client cannot mint unbounded series until the series cap drops
# legitimate ones.
_DISTINCT_CAPS = {"route": 256, "event_type": 128}
_ROUTE_RE = re.compile(r"^/[A-Za-z0-9_./{}()\-]{0,127}$")
_EVENT_TYPE_RE = re.compile(r"^[a-z][a-z0-9_.\-]{0,63}$")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")


def _finite_number(value, *, allow_negative):
    """B5: reject bool/NaN/Inf (and negatives where meaningless)
    fail-closed; nothing is stored for a rejected value."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"numeric value required, got {type(value).__name__}")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("non-finite numeric value rejected")
    if not allow_negative and number < 0:
        raise ValueError("negative value rejected")
    return number


def _check_metric_name(name):
    if not isinstance(name, str) or not _METRIC_NAME_RE.match(name):
        raise ValueError(f"bad metric name {name!r}")
    return name


def _clean_help(help_text, fallback):
    text = _CONTROL_RE.sub(" ", str(help_text or fallback))[:200]
    return text.strip() or fallback


class MetricsRegistry:
    """Process-local registry; restart resets (HELP says so)."""

    def __init__(self):
        self._lock = threading.Lock()
        self.started = time.time()
        self._counters = {}
        self._gauges = {}
        self._histograms = {}
        self._help = {}
        self._seen_values = {k: set() for k in _DISTINCT_CAPS}

    def _normalize_labels(self, labels):
        labels = dict(labels or {})
        bad = set(labels) - LABEL_WHITELIST
        if bad:
            raise ValueError(f"label not whitelisted: {sorted(bad, key=str)}")
        if set(labels) & _FORBIDDEN_LABELS:
            raise ValueError("identity label forbidden")
        out = {}
        for key, raw in labels.items():
            value = _CONTROL_RE.sub("", str(raw)).strip()[:128]
            whitelist = _VALUE_WHITELISTS.get(key)
            if whitelist is not None:
                candidate = value.upper() if key == "method" \
                    else value.lower()
                out[key] = candidate if candidate in whitelist \
                    else _VALUE_FALLBACK.get(key, "unknown")
            elif key == "route":
                if value in ("(unmatched)", "/{other}"):
                    out[key] = value
                elif _ROUTE_RE.match(value):
                    out[key] = self._fold_distinct(key, value)
                else:
                    out[key] = "other"
            elif key == "event_type":
                out[key] = self._fold_distinct(key, value) \
                    if _EVENT_TYPE_RE.match(value) else "unknown"
            else:  # pragma: no cover - whitelist covers all keys
                out[key] = "unknown"
        return dict(sorted(out.items()))

    def _fold_distinct(self, key, value):
        seen = self._seen_values[key]
        if value in seen or len(seen) < _DISTINCT_CAPS[key]:
            seen.add(value)
            return value
        return "other"

    def _key(self, name, labels):
        return (_check_metric_name(name),
                tuple(self._normalize_labels(labels).items()))

    def _room(self, store, key):
        return key in store or len(store) < _MAX_SERIES

    def inc(self, name, labels=None, value=1.0, help_text=""):
        amount = _finite_number(value, allow_negative=False)
        with self._lock:
            key = self._key(name, labels)
            if not self._room(self._counters, key):
                return False
            self._counters[key] = self._counters.get(key, 0.0) + amount
            if help_text:
                self._help[name] = _clean_help(help_text, name)
            return True

    def set_gauge(self, name, value, labels=None, help_text=""):
        number = _finite_number(value, allow_negative=True)
        with self._lock:
            key = self._key(name, labels)
            if not self._room(self._gauges, key):
                return False
            self._gauges[key] = number
            if help_text:
                self._help[name] = _clean_help(help_text, name)
            return True

    def observe(self, name, value, labels=None, help_text=""):
        number = _finite_number(value, allow_negative=False)
        with self._lock:
            key = self._key(name, labels)
            if not self._room(self._histograms, key):
                return False
            h = self._histograms.setdefault(
                key, {"buckets": [0] * len(_BUCKETS),
                      "sum": 0.0, "count": 0})
            for i, bound in enumerate(_BUCKETS):
                if number <= bound:
                    h["buckets"][i] += 1
            h["sum"] += number
            h["count"] += 1
            if help_text:
                self._help[name] = _clean_help(help_text, name)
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

        def escape(value):
            # Prometheus label-value escaping, defense in depth even
            # though values are normalized at write time (B3).
            return (str(value).replace("\\", "\\\\")
                    .replace('"', '\\"')
                    .replace("\n", "\\n").replace("\r", "\\r"))

        def label_text(labels):
            if not labels:
                return ""
            inner = ",".join(
                f'{k}="{escape(v)}"' for k, v in labels.items())
            return "{" + inner + "}"

        for kind, rows in (("counter", snap["counters"]),
                           ("gauge", snap["gauges"])):
            for row in rows:
                if row["name"] not in seen:
                    seen.add(row["name"])
                    lines.append(
                        f"# HELP {row['name']} "
                        f"{_clean_help(self._help.get(row['name']), row['name'])}")
                    lines.append(f"# TYPE {row['name']} {kind}")
                lines.append(
                    f"{row['name']}{label_text(row['labels'])} "
                    f"{row['value']}")
        for row in snap["histograms"]:
            if row["name"] not in seen:
                seen.add(row["name"])
                lines.append(f"# HELP {row['name']} "
                             f"{_clean_help(self._help.get(row['name']), row['name'])}")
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
    on the request path; stale probe = degraded, failed = down.
    The background probe loop in main.py reports all four checks."""

    NAMES = ("db", "audit_chain", "outbox", "sse")

    def __init__(self, stale_after_seconds=120.0):
        self._lock = threading.Lock()
        self._checks = {}
        self.stale_after = stale_after_seconds

    def report(self, name, status, reason="", now=None):
        if name not in self.NAMES:
            raise ValueError(f"bad probe name {name!r}")
        if status not in ("ok", "degraded", "down"):
            raise ValueError(f"bad probe status {status!r}")
        with self._lock:
            previous = self._checks.get(name, {}).get("status")
            self._checks[name] = {
                "status": status, "reason": str(reason)[:200],
                "at": time.time() if now is None else now}
        return previous

    def snapshot(self, now=None):
        now = time.time() if now is None else now
        out = {}
        with self._lock:
            items = dict(self._checks)
        for name in self.NAMES:
            row = items.get(name)
            if row is None:
                out[name] = {"status": "degraded",
                             "reason": "probe not run yet"}
            elif now - row["at"] > self.stale_after \
                    and row["status"] == "ok":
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
    escalation bypasses dedup. B4: the dedup window commits ONLY on
    sender success -- a failed P0 at t retries at t+100 and sends,
    never deduped away. Sender failure degrades health."""

    WINDOW_SECONDS = 30 * 60
    # B1: a failed attempt (e.g. wake no_channel) does not commit
    # the dedup window, but the 15s probe loop must not re-attempt
    # (and audit-record) every tick. Fixed-anchor backoff: within
    # 60s of the failed attempt, same/lower severity returns
    # degraded without calling the sender; escalation bypasses and
    # re-anchors. Retry at t+100 still sends (B4).
    FAILURE_BACKOFF_SECONDS = 60
    _SEVERITY_RANK = {"notice": 0, "warning": 1, "p1": 2, "p0": 3}

    def __init__(self, sender=None, registry=None, probes=None):
        self._lock = threading.Lock()
        self._last = {}
        self._last_failure = {}
        self.sender = sender  # callable(rule, severity, detail) -> bool
        self.registry = registry or REGISTRY
        self.probes = probes or PROBES

    def fire(self, rule, severity, detail="", now=None):
        now = time.time() if now is None else now
        severity_key = str(severity).lower()
        rank = self._SEVERITY_RANK.get(severity_key, 1)
        key = _CONTROL_RE.sub("", str(rule))[:128] or "unknown"
        with self._lock:
            last = self._last.get(key)
            if (last is not None
                    and now - last["at"] < self.WINDOW_SECONDS
                    and rank <= last["rank"]):
                deduped = True
            else:
                deduped = False
        if deduped:
            self.registry.inc(
                "hub_alert_deduped_total",
                {"result": "deduped", "severity": severity_key})
            return {"sent": False, "deduped": True, "degraded": False}
        with self._lock:
            failure = self._last_failure.get(key)
            backed_off = (
                failure is not None
                and now - failure["at"] < self.FAILURE_BACKOFF_SECONDS
                and rank <= failure["rank"])
        if backed_off:
            self.registry.inc(
                "hub_alert_deduped_total",
                {"result": "backoff", "severity": severity_key})
            return {"sent": False, "deduped": True, "degraded": True}
        sent = True
        if self.sender is not None:
            try:
                sent = bool(self.sender(key, severity_key, detail))
            except Exception:
                sent = False
        degraded = not sent
        if not sent:
            with self._lock:
                self._last_failure[key] = {"at": now, "rank": rank}
        if sent:
            with self._lock:
                self._last_failure.pop(key, None)
            # Commit the window only now (B4). A concurrent newer
            # success is never rewound.
            with self._lock:
                last = self._last.get(key)
                if last is None or now >= last["at"]:
                    self._last[key] = {"at": now, "rank": rank}
        self.registry.inc(
            "hub_alert_total",
            {"result": "ok" if sent else "fail",
             "severity": severity_key})
        if degraded:
            self.probes.report("outbox", "degraded",
                               "alert sender failed (system.notice/wake)")
        return {"sent": sent, "deduped": False, "degraded": degraded}


ALERTS = AlertDedup()

# --- structured log sanitize: same caliber as client #419 ---
# Pipeline, not per-variant patches (B2): multi-layer unescape to a
# stable detection form, then whole-header opaque redaction,
# sensitive-key whole-value redaction (JSON / escaped JSON / camel /
# underscore / hyphen / compound keys), bare schemes, URL userinfo,
# JWT and long-opaque fallbacks. Baseline words (design, author,
# keyboard, signal) are not redacted: no bare "auth"/"sig" stem
# matches inside a longer word.
_HEADER_RE = re.compile(
    r"(?i)\b(authorization|proxy-authorization|authentication|"
    r"www-authenticate|cookie|set-cookie|cookie2|set-cookie2)"
    r"(\s*[:=]\s*|\s+)[^\r\n]*")
# B2 root fix at the key-normalization layer (same normalization
# as envelope secret scan): split the key on camel/underscore/
# hyphen/dot into parts once; sensitive when any part is a stem
# or a consecutive-part join is a compound. Camel compounds
# (myToken, authToken, tokenValue, csrfToken, sessionId) redact;
# single-part baselines (design, author, keyboard, signal,
# tokenizer, secretary) do not.
_SENSITIVE_PARTS = frozenset({
    "token", "secret", "password", "passwd", "pwd", "credential",
    "credentials", "session", "csrf", "xsrf", "totp", "hmac",
    "nonce", "signature", "assertion", "jwt", "bearer",
    "tokens", "secrets", "passwords", "cookies",
    "authorization", "cookie",
})
_SENSITIVE_COMPOUNDS = frozenset({
    "apikey", "accesskey", "privatekey", "secretkey",
    "signingkey", "encryptionkey", "clientsecret", "accesstoken",
    "refreshtoken", "sessiontoken", "sessionid", "sshkey",
    "masterkey", "bearertoken", "tokenvalue", "secretvalue",
    "passwordhash", "authorizationheader",
})
_KV_RE = re.compile(
    r"(?<![A-Za-z0-9_.-])"
    r"([\"']?[A-Za-z_][A-Za-z0-9_.-]*[\"']?)"
    r"(\s*[:=]\s*)"
    # B2(c): a quoted value followed by :/= quoted pairs is one
    # chained value, never a value plus an unscanned remainder
    # (msg="token":"<v>", token="design":"<v>"). The rescan in
    # _redact_kv judges each chained key; non-sensitive chains
    # reconstruct verbatim.
    r"((?:\{[^{}]*\}|\[[^\[\]]*\]|\"[^\"]*\"|'[^']*'"
    r"|[^\s,;}\]]+)"
    # B2(d): the chained remainder after any first value form
    # is part of the same value, whatever atom follows each
    # separator (quoted/object/array/unquoted, repeated
    # separators, whitespace-quoted remainder). The chain
    # stops at comma/semicolon, so normal JSON/query pairs
    # are never swallowed; every iteration consumes a
    # separator or a quoted atom, never empty.
    r"(?:(?:\s*[:=])+\s*"
    r"(?:\{[^{}]*\}|\[[^\[\]]*\]|\"[^\"]*\"|'[^']*'"
    r"|[^\s,;}\]]+)"
    r"|\s+(?:\"[^\"]*\"|'[^']*')"
    r"|\s*[}\]]+(?=(?:\s*[:=])+\s*\S))*)")
# B2(c) sensitive-first quoted-pair scan: a quoted sensitive key
# pair is judged before any generic outer match can consume the
# quoted key as its value (msg="token":"<v>"). Non-sensitive
# quoted pairs advance one character so a sensitive pair nested
# inside/after them is still found (msg="a":"token":"<v>").
_QUOTED_KV_RE = re.compile(
    r"([\"'])([^\"'\r\n]{1,80}?)\1"
    r"(\s*[:=]\s*)"
    r"(\{[^{}]*\}|\[[^\[\]]*\]|\"[^\"]*\"|'[^']*'"
    r"|[^\s,;}\]]+)")
# B2(d): chained remainder after a sensitive quoted pair
# (msg="token":"a":"<v>"): redacting only the first quoted
# value left the remainder unscanned. The sensitive branch
# consumes the whole chain -- repeated :/= separators plus
# quoted/object/array/unquoted atoms, whitespace-quoted
# atoms, and stray closers of a nested object/array value
# when a separator chain follows them. Consumption happens
# only on the sensitive branch, so non-sensitive chains keep
# the advance-one scan (no quadratic rescan of a long chain)
# and comma/semicolon-separated pairs are never swallowed.
_CHAIN_RE = re.compile(
    r"(?:(?:\s*[:=])+\s*"
    r"(?:\{[^{}]*\}|\[[^\[\]]*\]|\"[^\"]*\"|'[^']*'"
    r"|[^\s,;}\]]+)"
    r"|\s+(?:\"[^\"]*\"|'[^']*')"
    r"|\s*[}\]]+(?=(?:\s*[:=])+\s*\S))")


def _key_parts(key):
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", key)
    spaced = re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])", "_", spaced)
    return [part for part in
            re.split(r"[^A-Za-z0-9]+", spaced.lower()) if part]


def _is_sensitive_key(key):
    parts = _key_parts(key.strip("\"'"))
    if any(part in _SENSITIVE_PARTS for part in parts):
        return True
    # B2(a) root fix at the normalization layer: the joined key
    # itself is a candidate, so a single lowercase concatenated
    # part (apikey=, accesstoken=) hits the compound set exactly
    # like its camel/underscore spellings. Explicit compounds
    # also match as a substring of the joined key (apikeyid,
    # useraccesstoken); stems never substring-match, so the
    # baselines tokenizer/secretary/monkey/keyboard stay verbatim.
    joined = "".join(parts)
    if joined in _SENSITIVE_COMPOUNDS:
        return True
    joins = {"".join(parts[i:j])
             for i in range(len(parts))
             for j in range(i + 1, len(parts) + 1)}
    if joins & _SENSITIVE_COMPOUNDS:
        return True
    return any(compound in joined
               for compound in _SENSITIVE_COMPOUNDS)


def _redact_kv(match, _depth=0):
    if _is_sensitive_key(match.group(1)):
        return match.group(1) + match.group(2) + "[redacted]"
    # B2(b) root fix, one pipeline: a non-sensitive outer pair
    # must not swallow a nested sensitive pair in its value
    # (msg=token=..., url=...?token=..., a=1&token=...,
    # {"msg": "token=..."}). Rescan the value with bounded
    # recursion; each level scans a strictly shorter string.
    if _depth >= 8:
        # Fail closed at the rescan cap: an unscanned deep
        # remainder is redacted, never returned verbatim.
        return match.group(1) + match.group(2) + "[redacted]"
    value = match.group(3)
    rescanned = _KV_RE.sub(
        lambda inner: _redact_kv(inner, _depth + 1), value)
    return match.group(1) + match.group(2) + rescanned


_BARE_SCHEME_RE = re.compile(
    r"(?i)\b(Bearer|Basic|Digest|Negotiate|NTLM|Token|ApiKey)"
    r"\s+[A-Za-z0-9._~+/=-]{8,}")
_URL_USERINFO_RE = re.compile(r"(://)[^/@\s:]+:[^/@\s]+@")
_JWT_RE = re.compile(
    r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")
_PEM_RE = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?"
    r"(?:-----END [A-Z ]*PRIVATE KEY-----|$)")
_LONG_OPAQUE_RE = re.compile(
    r"\b(?=[A-Za-z0-9._~+/=-]{32,}\b)"
    r"(?=[A-Za-z0-9._~+/=-]*[A-Za-z])"
    r"(?=[A-Za-z0-9._~+/=-]*[0-9])[A-Za-z0-9._~+/=-]{32,}\b")
def _redact_quoted_pairs(text):
    out = []
    pos = 0
    while True:
        match = _QUOTED_KV_RE.search(text, pos)
        if match is None:
            out.append(text[pos:])
            return "".join(out)
        if _is_sensitive_key(match.group(2)):
            out.append(text[pos:match.start()])
            out.append(match.group(1) + match.group(2)
                       + match.group(1) + match.group(3)
                       + "[redacted]")
            # B2(d): consume the chained remainder whole;
            # it is part of the sensitive value, never an
            # unscanned tail.
            pos = match.end()
            while True:
                chain = _CHAIN_RE.match(text, pos)
                if chain is None or chain.end() == pos:
                    break
                pos = chain.end()
        else:
            # Advance one character, not past the pair: the
            # quoted key/value may contain or precede a nested
            # sensitive pair that a whole-pair skip would hide.
            out.append(text[pos:match.start() + 1])
            pos = match.start() + 1


_ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\ufeff]")
_UNICODE_ESCAPE_RE = re.compile(r"\\u([0-9a-fA-F]{4})")
_HEX_ESCAPE_RE = re.compile(r"\\x([0-9a-fA-F]{2})")
_PERCENT_RE = re.compile(r"%([0-9a-fA-F]{2})")


def _percent_decode_printable(match):
    code = int(match.group(1), 16)
    # B2(c): percent-encoded structural delimiters decode in the
    # same unescape layer as %22/%3A/%3D already did, so a query
    # pair cannot stay glued to %3F/%26/%23/%2F and dodge the KV
    # lookbehind. Printable ASCII only: control bytes (e.g. %0A)
    # are never minted into the log line.
    return chr(code) if 0x20 <= code <= 0x7E else match.group(0)


def _unescape_layers(text):
    out = _ZERO_WIDTH_RE.sub("", text)
    for _ in range(4):
        before = out
        out = _UNICODE_ESCAPE_RE.sub(
            lambda m: chr(int(m.group(1), 16)), out)
        out = _HEX_ESCAPE_RE.sub(
            lambda m: chr(int(m.group(1), 16)), out)
        out = _PERCENT_RE.sub(_percent_decode_printable, out)
        out = (out.replace('\\"', '"').replace("\\'", "'")
               .replace("\\/", "/")
               .replace("&quot;", '"').replace("&#34;", '"')
               .replace("&#x22;", '"').replace("&apos;", "'"))
        if out == before:
            break
    return out


def sanitize_log_text(text):
    """Whole-header opaque + sensitive-key whole-value redaction,
    #419 caliber. Never returns secret originals; any input type."""
    out = _unescape_layers(str(text if text is not None else ""))
    out = _PEM_RE.sub("[redacted]", out)
    out = _HEADER_RE.sub(
        lambda m: m.group(1) + m.group(2) + "[redacted]", out)
    out = _redact_quoted_pairs(out)
    out = _KV_RE.sub(_redact_kv, out)
    out = _BARE_SCHEME_RE.sub(lambda m: m.group(1) + " [redacted]", out)
    out = _URL_USERINFO_RE.sub(r"\1[redacted]@", out)
    out = _JWT_RE.sub("[redacted]", out)
    out = _LONG_OPAQUE_RE.sub("[redacted]", out)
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
        if record.exc_info and record.exc_info[0] is not None:
            row["exc"] = sanitize_log_text(
                self.formatException(record.exc_info))
        return json.dumps(row, ensure_ascii=False)


def install_json_logging(logger_name="agent_fleet_hub"):
    """B1 wiring: install the JSON formatter on the hub logger once.
    Idempotent across TestClient restarts; returns the handler."""
    logger = logging.getLogger(logger_name)
    for handler in logger.handlers:
        if getattr(handler, "_yahj8m_json", False):
            return handler
    handler = logging.StreamHandler()
    handler.setFormatter(JsonLogFormatter())
    handler._yahj8m_json = True
    logger.addHandler(handler)
    if logger.level == logging.NOTSET:
        logger.setLevel(logging.INFO)
    return handler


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
                code = status["code"]
                code = code if isinstance(code, int) else 500
                labels = {"route": route,
                          "method": scope.get("method", "GET"),
                          "status_class":
                              f"{min(max(code // 100, 1), 5)}xx"}
                self.registry.inc("hub_http_requests_total", labels,
                                  help_text="HTTP requests by route")
                self.registry.observe(
                    "hub_http_request_duration_seconds",
                    time.monotonic() - started, {"route": route},
                    help_text="HTTP request duration seconds")
                if code >= 500:
                    self.registry.inc("hub_http_5xx_total",
                                      {"route": route})
            except Exception:
                pass
