"""PR #378 wuse FAIL fix pins (B-TEST-1/2/3 + CI regression).

Companion to test_p1_security_ssrf_backup.py. Covers what the FAIL
checklist named precisely: legal delivery/response-complete pins
(not validate-only), per-item legal-misreject mutation sensitivity,
the four v2.5 P1-2 mutations isolated, CSP degraded-shape matrix,
DNS per-class any-result pins, backup per-leg pins, restore diff
report + epoch-bump effect, post-start header invariant, and the
exception-propagation contract the first head broke in CI.

Mutation-sensitivity tests simulate a deletion by disabling exactly
the decision/check under test (monkeypatch) and asserting the real
pin's assertion then fails; each mutation is isolated in its own
test so CI reports it individually.
"""
import asyncio
import hashlib
import http.client
import io
import json
import os
import smtplib
import sqlite3
import stat
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import backup as backup_mod
from app import security_headers as sh
from app import ssrf_guard as guard

NOW = datetime(2026, 12, 21, tzinfo=timezone.utc)
PUBLIC_IP = "93.184.216.34"


def public_resolver(host):
    return [PUBLIC_IP]


def _validate(url, **kw):
    kw.setdefault("tenant_id", "t1")
    kw.setdefault("purpose", "webhook")
    kw.setdefault("now", NOW)
    return guard.validate_outbound_url(url, **kw)


def _resolve(url, resolver=public_resolver, **kw):
    kw.setdefault("tenant_id", "t1")
    kw.setdefault("purpose", "webhook")
    kw.setdefault("now", NOW)
    return guard.resolve_and_validate(url, resolver=resolver, **kw)


def _add(entries, audit, **kw):
    kw.setdefault("tenant_id", "t1")
    kw.setdefault("purpose", "webhook")
    kw.setdefault("scheme", "https")
    kw.setdefault("host", "example.com")
    kw.setdefault("port", 443)
    kw.setdefault("expires_at", NOW + timedelta(days=30))
    kw.setdefault("actor_role", "system_admin")
    kw.setdefault("actor", "root")
    kw.setdefault("audit_cb", audit.append)
    kw.setdefault("now", NOW)
    return guard.add_allowlist_entry(entries, **kw)


class FakeSocket:
    """Scripted socket: inbound bytes for makefile/recv, records
    everything sent. No network."""

    def __init__(self, inbound=b""):
        self._inbound = io.BytesIO(inbound)
        self.sent = b""
        self.closed = False

    def makefile(self, mode="rb", **kwargs):
        return self._inbound

    def sendall(self, data):
        self.sent += data

    def send(self, data):
        self.sent += data
        return len(data)

    def recv(self, size):
        return self._inbound.read(size)

    def settimeout(self, timeout):
        pass

    def close(self):
        self.closed = True


# ------------------------------------------------- B-TEST-1 delivery pins

_SMTP_SCRIPT = (
    b"220 mail.example.com ESMTP ready\r\n"
    b"250 mail.example.com\r\n"          # EHLO
    b"250 2.1.0 Ok\r\n"                  # MAIL FROM
    b"250 2.1.5 Ok\r\n"                  # RCPT TO
    b"354 End data with <CR><LF>.<CR><LF>\r\n"
    b"250 2.0.0 Ok: queued\r\n"          # DATA accepted
    b"221 2.0.0 Bye\r\n"                 # QUIT
)


class _SMTPOverFake(smtplib.SMTP):
    def __init__(self, sock):
        self._fake = sock
        super().__init__(host="mail.example.com", port=587, timeout=5)

    def _get_socket(self, host, port, timeout):
        return self._fake


class _FakeTLSContext:
    def __init__(self):
        self.sni = None

    def wrap_socket(self, sock, server_hostname):
        self.sni = server_hostname
        return sock


@pytest.mark.parametrize("scheme,port", [
    ("smtp", 465), ("smtp", 587), ("smtps", 465), ("smtps", 587),
])
def test_legal_smtp_smtps_465_587_delivery_accepted(scheme, port):
    target = _resolve(f"{scheme}://mail.example.com:{port}",
                      purpose="smtp")
    assert target.pinned_ip == PUBLIC_IP and target.port == port
    fake = FakeSocket(_SMTP_SCRIPT)
    seen = {}

    def factory(addr, timeout):
        seen["addr"] = addr
        return fake

    sock = guard.connect_validated(
        target, socket_factory=factory, ssl_context=_FakeTLSContext())
    server = _SMTPOverFake(sock)
    refused = server.sendmail("alerts@example.com", ["ops@example.com"],
                              "Subject: p1\r\n\r\nbody")
    server.quit()
    assert refused == {}  # receiver accepted MAIL/RCPT/DATA
    assert seen["addr"] == (PUBLIC_IP, port)  # pinned IP, not re-resolved
    sent = fake.sent.lower()
    assert b"mail from:<alerts@example.com>" in sent
    assert b"rcpt to:<ops@example.com>" in sent
    assert b"\r\ndata\r\n" in sent and b"body" in sent


def _http_over_fake(sock, host, path="/hook"):
    conn = http.client.HTTPConnection(host, timeout=5)
    conn.sock = sock
    conn.request("GET", path, headers={"Host": host})
    resp = conn.getresponse()
    body = resp.read()
    conn.close()
    return resp.status, body


_HTTP_OK = (b"HTTP/1.1 200 OK\r\nContent-Length: 11\r\n"
            b"Content-Type: text/plain\r\n\r\nhello-world")


def test_legal_allowlist_http80_response_complete():
    entries, audit = [], []
    _add(entries, audit, scheme="http", port=80)
    target = _resolve("http://example.com/hook", allowlist=entries)
    assert target.allowlisted and target.port == 80
    fake = FakeSocket(_HTTP_OK)
    sock = guard.connect_validated(
        target, socket_factory=lambda addr, timeout: fake)
    status, body = _http_over_fake(sock, "example.com")
    assert status == 200 and body == b"hello-world"  # complete body
    assert b"GET /hook HTTP/1.1" in fake.sent


def test_legal_https443_response_complete_and_sni():
    target = _resolve("https://example.com/hook")
    fake = FakeSocket(_HTTP_OK)
    ctx = _FakeTLSContext()
    seen = {}

    def factory(addr, timeout):
        seen["addr"] = addr
        return fake

    sock = guard.connect_validated(
        target, socket_factory=factory, ssl_context=ctx)
    status, body = _http_over_fake(sock, "example.com")
    assert status == 200 and body == b"hello-world"
    assert seen["addr"] == (PUBLIC_IP, 443)
    assert ctx.sni == "example.com"  # cert/SNI hostname, pinned IP dialed


# --------------------------------------- B-TEST-1 misreject mutations

def test_mutation_drop_port_587_reddens_smtp587_legal_pin(monkeypatch):
    _resolve("smtp://mail.example.com:587", purpose="smtp")
    monkeypatch.setitem(guard.SCHEME_PORTS, "smtp", {465})
    with pytest.raises(guard.SSRFRejected):
        _validate("smtp://mail.example.com:587", purpose="smtp")


def test_mutation_drop_port_465_reddens_smtps465_legal_pin(monkeypatch):
    _resolve("smtps://mail.example.com:465", purpose="smtp")
    monkeypatch.setitem(guard.SCHEME_PORTS, "smtps", {587})
    with pytest.raises(guard.SSRFRejected):
        _validate("smtps://mail.example.com:465", purpose="smtp")


def test_mutation_drop_smtps_scheme_reddens_legal_pin(monkeypatch):
    _resolve("smtps://mail.example.com:465", purpose="smtp")
    monkeypatch.setattr(guard, "ALLOWED_SCHEMES",
                        guard.ALLOWED_SCHEMES - {"smtps"})
    with pytest.raises(guard.SSRFRejected):
        _validate("smtps://mail.example.com:465", purpose="smtp")


def test_mutation_drop_smtp_scheme_reddens_legal_pin(monkeypatch):
    _resolve("smtp://mail.example.com:587", purpose="smtp")
    monkeypatch.setattr(guard, "ALLOWED_SCHEMES",
                        guard.ALLOWED_SCHEMES - {"smtp"})
    with pytest.raises(guard.SSRFRejected):
        _validate("smtp://mail.example.com:587", purpose="smtp")


def test_mutation_drop_http80_allowlist_reddens_legal_pin(monkeypatch):
    entries, audit = [], []
    _add(entries, audit, scheme="http", port=80)
    _resolve("http://example.com/hook", allowlist=entries)
    monkeypatch.setitem(guard.SCHEME_PORTS, "http", set())
    with pytest.raises(guard.SSRFRejected):
        _validate("http://example.com/hook", allowlist=entries)


# ------------------------------------------ B-TEST-2 four isolated mutations

def test_mutation_delete_allowlist_add_audit_reddens_pin(monkeypatch):
    monkeypatch.setattr(guard, "_audit", lambda cb, event: None)
    entries, audit = [], []
    _add(entries, audit)
    with pytest.raises(AssertionError):
        assert [a["action"] for a in audit] == ["ssrf.allowlist.added"]


def test_mutation_delete_allowlist_modify_audit_reddens_pin(monkeypatch):
    entries, audit = [], []
    _add(entries, audit)
    monkeypatch.setattr(guard, "_audit", lambda cb, event: None)
    _add(entries, audit, expires_at=NOW + timedelta(days=60))
    with pytest.raises(AssertionError):
        assert [a["action"] for a in audit] == ["ssrf.allowlist.added"] * 2


def test_allowlist_modify_audited_and_replaces_binding():
    entries, audit = [], []
    _add(entries, audit)
    _add(entries, audit, expires_at=NOW + timedelta(days=60))
    assert len(entries) == 1
    assert entries[0].expires_at == NOW + timedelta(days=60)
    assert [a["action"] for a in audit] == ["ssrf.allowlist.added"] * 2


def test_mutation_delete_metadata_never_allowlist_reddens_pin(monkeypatch):
    monkeypatch.setattr(guard, "classify_ip", lambda ip: None)
    entries, audit = [], []
    _add(entries, audit, host="169.254.169.254")  # must not succeed live
    assert len(entries) == 1  # mutation let it through: pin would redden


def test_mutation_delete_link_local_never_allowlist_reddens_pin(monkeypatch):
    monkeypatch.setattr(guard, "classify_ip", lambda ip: None)
    entries, audit = [], []
    _add(entries, audit, host="169.254.1.1")
    assert len(entries) == 1


def test_mutation_delete_backup_delete_audit_reddens_pin(
        tmp_path, monkeypatch):
    src = tmp_path / "hub.db"
    _make_db(src)
    old = tmp_path / "old.db"
    backup_mod.create_backup(src, old, now=NOW - timedelta(days=15))
    monkeypatch.setattr(backup_mod, "_prune_audit",
                        lambda cb, event: None)
    audit = []
    result = backup_mod.prune_expired_backups(
        tmp_path, now=NOW, audit_cb=audit.append)
    assert result["deleted"] == ["old.db"]
    with pytest.raises(AssertionError):
        assert [a["action"] for a in audit] == ["backup.pruned"]


def test_mutation_delete_expired_restore_refusal_reddens_pin(
        tmp_path, monkeypatch):
    src = tmp_path / "hub.db"
    _make_db(src)
    old = tmp_path / "old.db"
    backup_mod.create_backup(src, old, now=NOW - timedelta(days=15))
    monkeypatch.setattr(backup_mod, "is_expired",
                        lambda manifest, now=None: False)
    with backup_mod.restored_temp_db(old, now=NOW):
        pass  # mutation let expired restore through: pin would redden


# --------------------------------------------- headers: CI regression + pins

def _boom_app():
    app = FastAPI()

    @app.get("/ok")
    def ok():
        return {"ok": True}

    @app.get("/boom")
    def boom():
        raise RuntimeError("kaboom")

    sh.install_security_headers(app, env={})
    return app


def _assert_core(resp):
    assert resp.headers["x-content-type-options"] == "nosniff"
    assert resp.headers["referrer-policy"] == "no-referrer"
    assert resp.headers["permissions-policy"] == \
        "camera=(), microphone=(), geolocation=(), payment=(), usb=()"
    csp = resp.headers.get("content-security-policy-report-only") or ""
    assert "frame-ancestors 'none'" in csp
    assert "base-uri 'none'" in csp
    assert "form-action 'self'" in csp


def test_unhandled_500_carries_headers_and_exception_propagates():
    # Regression: first head swallowed downstream exceptions inside
    # ServerErrorMiddleware; two pre-existing CI tests DID NOT RAISE.
    client = TestClient(_boom_app(), raise_server_exceptions=False)
    resp = client.get("/boom")
    assert resp.status_code == 500
    _assert_core(resp)
    client = TestClient(_boom_app(), raise_server_exceptions=True)
    with pytest.raises(RuntimeError):
        client.get("/boom")


def test_post_start_stream_error_cannot_strip_sent_headers():
    sent = []

    async def downstream(scope, receive, send):
        await send({"type": "http.response.start", "status": 200,
                    "headers": [(b"content-type", b"text/plain")]})
        await send({"type": "http.response.body", "body": b"partial",
                    "more_body": True})
        raise RuntimeError("stream died")

    async def capture(message):
        sent.append(message)

    middleware = sh.SecurityHeadersMiddleware(downstream, env={})
    with pytest.raises(RuntimeError):
        asyncio.run(middleware(
            {"type": "http", "method": "GET", "path": "/"},
            None, capture))
    start = sent[0]
    assert start["type"] == "http.response.start"
    headers = {k.decode(): v.decode() for k, v in start["headers"]}
    assert headers["x-content-type-options"] == "nosniff"
    assert headers["referrer-policy"] == "no-referrer"
    assert "frame-ancestors 'none'" in \
        headers["content-security-policy-report-only"]


def test_pre_start_exception_propagates_not_swallowed():
    async def downstream(scope, receive, send):
        raise RuntimeError("early crash")

    async def capture(message):  # pragma: no cover - must not be called
        raise AssertionError("no response may be fabricated here")

    middleware = sh.SecurityHeadersMiddleware(downstream, env={})
    with pytest.raises(RuntimeError):
        asyncio.run(middleware(
            {"type": "http", "method": "GET", "path": "/"},
            None, capture))


# ------------------------------------------------------- CSP degraded shapes

@pytest.mark.parametrize("body,expected_status", [
    (b"123", 400),                       # non-object number
    (b'"text"', 400),                    # non-object string
    (b"null", 400),
    (b"true", 400),
    (b"{}", 400),                        # empty object
    (b"[]", 400),                        # empty array
    (b"[123, null]", 400),               # array of non-objects
    (json.dumps({"csp-report": {}}).encode(), 400),       # missing fields
    (json.dumps({"csp-report": {"document-uri": 123}}).encode(), 400),
    (json.dumps({"csp-report": {"document-uri": ["x"]}}).encode(), 400),
    (json.dumps({"csp-report": {"status-code": "200"}}).encode(), 400),
    (json.dumps({"csp-report": {"status-code": True}}).encode(), 400),
    (json.dumps({"csp-report": {"violated-directive": 7}}).encode(), 400),
    (json.dumps({"csp-report": {
        "document-uri": "https://hub.example/a?token=t#frag",
        "status-code": "bad",            # bad field dropped, rest kept
        "violated-directive": "script-src"}}).encode(), 204),
])
def test_csp_degraded_shapes_never_500_never_store_raw(body, expected_status):
    store = sh.CSPReportStore()
    status, _ = store.ingest(body, client_ip="1.2.3.4", tenant_key="t1")
    assert status == expected_status
    assert store.accepted + store.dropped >= 1
    if store.last_sanitized:
        assert "token" not in json.dumps(store.last_sanitized)


def test_csp_document_uri_userinfo_query_fragment_stripped():
    store = sh.CSPReportStore()
    body = json.dumps({"csp-report": {
        "document-uri": "https://user:pass@hub.example/app?token=x#frag",
        "violated-directive": "script-src"}}).encode()
    status, _ = store.ingest(body, client_ip="1.2.3.4")
    assert status == 204
    assert store.last_sanitized["document-uri"] == "https://hub.example/app"


def test_csp_report_observation_only_triggers_no_action():
    store = sh.CSPReportStore()
    before = (store.accepted, store.dropped)
    body = json.dumps({"csp-report": {
        "document-uri": "https://hub.example/",
        "violated-directive": "script-src",
        "action": "delete-everything",
        "command": "shutdown"}}).encode()
    status, _ = store.ingest(body, client_ip="1.2.3.4")
    assert status == 204
    # Only counters + sanitized shape moved; action fields dropped.
    assert (store.accepted, store.dropped) == (before[0] + 1, before[1])
    assert set(store.last_sanitized) <= set(sh.CSP_REPORT_FIELDS)


# ------------------------------------------------- SSRF DNS per-class + matrix

@pytest.mark.parametrize("answer,category", [
    ("10.1.2.3", "private"),
    ("172.16.5.5", "private"),
    ("192.168.0.9", "private"),
    ("240.0.0.1", "reserved"),
    ("127.0.0.1", "loopback"),
    ("169.254.1.1", "link_local"),
    ("169.254.169.254", "metadata"),
    ("0.0.0.0", "unspecified"),
    ("100.64.0.1", "cgnat"),
    ("224.0.0.1", "multicast"),
    ("fd00::1", "private"),       # ULA
    ("fe80::1", "link_local"),
    ("::1", "loopback"),
    ("192.0.2.1", "private"),     # documentation range, denied
])
def test_ssrf_dns_any_result_per_class_rejected(answer, category):
    # Public first answer must not mask a non-public second answer.
    resolver = lambda host: [PUBLIC_IP, answer]  # noqa: E731
    with pytest.raises(guard.SSRFRejected) as exc:
        _resolve("https://example.com/", resolver=resolver)
    assert exc.value.category == category


def test_ssrf_generative_matrix_dimensions_and_holdouts():
    # Dimensions: scheme x port (legal set from design, closed) +
    # IP-form holdouts no FAIL item named + IDN holdout.
    legal = [("https", 443), ("smtp", 465), ("smtp", 587),
             ("smtps", 465), ("smtps", 587)]
    illegal_ports = [("https", 80), ("https", 8443), ("smtp", 25),
                     ("smtp", 993), ("smtps", 25), ("http", 443),
                     ("ftp", 21), ("ws", 443), ("wss", 443)]
    assert len(legal) + len(illegal_ports) == 14
    for scheme, port in legal:
        target = _resolve(f"{scheme}://example.com:{port}",
                          purpose="smtp")
        assert target.port == port and target.pinned_ip == PUBLIC_IP
    for scheme, port in illegal_ports:
        with pytest.raises(guard.SSRFRejected):
            _validate(f"{scheme}://example.com:{port}", purpose="smtp")
    for host in ("0x7f.0.0.1", "0177.0.0.01", "[64:ff9b::a9fe:a9fe]",
                 "[2002:7f00:1::]", "[::ffff:a00:1]",
                 "[0:0:0:0:0:ffff:7f00:1]"):
        with pytest.raises(guard.SSRFRejected):
            _validate(f"https://{host}/")
    target = _validate("https://bücher.example/hook")
    assert target.host == "xn--bcher-kva.example"


# ---------------------------------------------------------- backup per-leg

def _make_db(path, with_session=False):
    conn = sqlite3.connect(str(path))
    conn.execute("PRAGMA user_version=7")
    conn.execute("CREATE TABLE tasks (id TEXT PRIMARY KEY, title TEXT)")
    conn.execute("INSERT INTO tasks VALUES ('t1', 'hello')")
    if with_session:
        conn.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY)")
        conn.execute("INSERT INTO sessions VALUES ('pre-restore-session')")
    conn.execute(
        "CREATE TABLE audit_log (seq INTEGER PRIMARY KEY, prev_hash TEXT,"
        " entry_hash TEXT, created_at TEXT, actor TEXT, action TEXT,"
        " target TEXT, detail TEXT)")
    prev = "GENESIS"
    for seq in (1, 2):
        created, actor, action, target = \
            "2026-12-21T00:00:00+00:00", "t1", "task.created", "t1"
        detail = {"seq": seq}
        raw = "|".join([prev, created, actor, action, target,
                        json.dumps(detail, sort_keys=True)])
        entry_hash = hashlib.sha256(raw.encode()).hexdigest()
        conn.execute("INSERT INTO audit_log VALUES (?,?,?,?,?,?,?,?)",
                     (seq, prev, entry_hash, created, actor, action,
                      target, json.dumps(detail)))
        prev = entry_hash
    conn.commit()
    conn.close()


def _backup(tmp_path, **kw):
    src = tmp_path / "hub.db"
    _make_db(src, **kw)
    dest = tmp_path / "hub-backup.db"
    manifest = backup_mod.create_backup(src, dest, now=NOW)
    return dest, manifest


def test_backup_sha256_leg_alone_reddens_verify(tmp_path):
    dest, manifest = _backup(tmp_path)
    with open(dest, "ab") as fh:
        fh.write(b"x")  # file changed, manifest untouched
    result = backup_mod.verify_backup(dest, now=NOW)
    assert not result["ok"] and "sha256_mismatch" in result["failures"]


def test_backup_tables_leg_alone_reddens_verify(tmp_path):
    dest, manifest = _backup(tmp_path)
    bad = dict(manifest, tables=manifest["tables"] + ["ghost"])
    result = backup_mod.verify_backup(dest, manifest=bad, now=NOW)
    assert not result["ok"] and "tables_mismatch" in result["failures"]


@pytest.mark.parametrize("leg,failure", [
    ("integrity", "integrity_check_failed"),
    ("fk", "foreign_key_check_failed"),
])
def test_backup_integrity_fk_legs_each_redden_verify(
        tmp_path, monkeypatch, leg, failure):
    dest, manifest = _backup(tmp_path)
    real_inspect = backup_mod._inspect

    def flipped(path):
        info = real_inspect(path)
        info[leg] = False
        return info

    monkeypatch.setattr(backup_mod, "_inspect", flipped)
    result = backup_mod.verify_backup(dest, now=NOW)
    assert not result["ok"] and failure in result["failures"]


def test_backup_audit_leg_alone_reddens_verify(tmp_path, monkeypatch):
    dest, manifest = _backup(tmp_path)
    real_inspect = backup_mod._inspect

    def flipped(path):
        info = real_inspect(path)
        info["audit_verify"] = {"ok": False, "checked": 0}
        return info

    monkeypatch.setattr(backup_mod, "_inspect", flipped)
    result = backup_mod.verify_backup(dest, now=NOW)
    assert not result["ok"] and "audit_verify_failed" in result["failures"]


@pytest.mark.skipif(os.name == "nt", reason="POSIX mode bits")
def test_backup_and_manifest_access_control_0600(tmp_path):
    dest, manifest = _backup(tmp_path)
    for path in (dest, backup_mod.manifest_path(dest)):
        assert stat.S_IMODE(os.stat(path).st_mode) == 0o600


def test_restore_diff_report_and_epoch_bump_effect(tmp_path):
    dest, manifest = _backup(tmp_path, with_session=True)
    report = {}

    def epoch_bump(path):
        # P2 #q4hrx1 owns the session store/401; here the hook is
        # what invalidates pre-restore sessions before hand-out.
        conn = sqlite3.connect(path)
        conn.execute("DELETE FROM sessions")
        conn.commit()
        conn.close()

    with backup_mod.restored_temp_db(
            dest, now=NOW, tombstone_replay=lambda p: None,
            epoch_bump=epoch_bump, report=report) as tmp:
        conn = sqlite3.connect(tmp)
        assert conn.execute(
            "SELECT COUNT(*) FROM sessions").fetchone()[0] == 0
        conn.close()
    assert report["counts_match"] is True
    assert report["count_diffs"] == {}
    assert report["manifest_counts"] == report["restored_counts"]
    assert report["tombstone_replay_run"] is True
    assert report["epoch_bump_run"] is True


def test_mutation_skip_epoch_bump_leaves_session_alive(tmp_path):
    dest, manifest = _backup(tmp_path, with_session=True)
    with backup_mod.restored_temp_db(dest, now=NOW) as tmp:
        conn = sqlite3.connect(tmp)
        alive = conn.execute(
            "SELECT COUNT(*) FROM sessions").fetchone()[0]
        conn.close()
    assert alive == 1  # without the hook the pin above would redden


# --------------------------------------- B-AUDIT-FAILOPEN (wuse 7909667525)
# Audit write succeeds before the recorded change takes effect, or
# the change does not happen. Literal ordering mutations (restore
# append/unlink-before-audit, drop the refusal swallow) redden these.

def _raising_audit(event):
    raise RuntimeError("audit store down")


def test_audit_raises_on_add_leaves_no_usable_entry():
    entries = []
    with pytest.raises(RuntimeError):
        _add(entries, [], host="10.0.0.5", audit_cb=_raising_audit)
    assert entries == []
    with pytest.raises(guard.SSRFRejected):
        _validate("https://10.0.0.5/hook", allowlist=entries)


def test_audit_raises_on_modify_keeps_prior_binding():
    entries, audit = [], []
    _add(entries, audit)
    prior = entries[0]
    with pytest.raises(RuntimeError):
        _add(entries, [], expires_at=NOW + timedelta(days=60),
             audit_cb=_raising_audit)
    assert entries == [prior]
    assert entries[0].expires_at == NOW + timedelta(days=30)


def test_audit_callback_reentrant_mutation_rolled_back_on_raise():
    entries, audit = [], []
    _add(entries, audit)
    prior = list(entries)

    def evil(event):
        entries.clear()
        raise RuntimeError("audit store down")

    with pytest.raises(RuntimeError):
        _add(entries, [], host="10.0.0.5", audit_cb=evil)
    assert entries == prior


def test_audit_raises_on_refusal_still_ssrf_rejected():
    entries = []
    with pytest.raises(guard.SSRFRejected) as exc:
        _add(entries, [], host="192.168.1.10",
             actor_role="tenant_admin", audit_cb=_raising_audit)
    assert exc.value.reason == "allowlist_requires_system_admin"
    assert entries == []
    with pytest.raises(guard.SSRFRejected) as exc:
        _add(entries, [], host="169.254.169.254",
             audit_cb=_raising_audit)
    assert exc.value.reason == "metadata_never_allowlistable"
    assert entries == []


def test_refusal_audit_base_exception_propagates():
    def interrupt(event):
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        _add([], [], host="192.168.1.10", actor_role="tenant_admin",
             audit_cb=interrupt)


def test_prune_audit_raises_keeps_backup_and_processes_rest(tmp_path):
    src = tmp_path / "hub.db"
    _make_db(src)
    first = tmp_path / "a-old.db"
    second = tmp_path / "b-old.db"
    backup_mod.create_backup(src, first, now=NOW - timedelta(days=15))
    backup_mod.create_backup(src, second, now=NOW - timedelta(days=16))
    audit = []

    def flaky(event):
        if event["backup"] == "a-old.db":
            raise RuntimeError("audit store down")
        audit.append(event)

    result = backup_mod.prune_expired_backups(
        tmp_path, now=NOW, audit_cb=flaky)
    assert first.exists()
    assert backup_mod.manifest_path(first).exists()
    assert "a-old.db" in result["skipped"]
    assert result["audit_failed"] == ["a-old.db"]
    assert result["deleted"] == ["b-old.db"]
    assert not second.exists()
    assert [a["backup"] for a in audit] == ["b-old.db"]


def test_prune_audit_raises_for_all_deletes_nothing(tmp_path):
    src = tmp_path / "hub.db"
    _make_db(src)
    for name in ("a-old.db", "b-old.db"):
        backup_mod.create_backup(
            src, tmp_path / name, now=NOW - timedelta(days=15))
    result = backup_mod.prune_expired_backups(
        tmp_path, now=NOW, audit_cb=_raising_audit)
    assert result["deleted"] == []
    assert sorted(result["audit_failed"]) == ["a-old.db", "b-old.db"]
    assert (tmp_path / "a-old.db").exists()
    assert (tmp_path / "b-old.db").exists()


def test_prune_unlink_failure_reported_not_deleted(tmp_path, monkeypatch):
    src = tmp_path / "hub.db"
    _make_db(src)
    old = tmp_path / "old.db"
    backup_mod.create_backup(src, old, now=NOW - timedelta(days=15))
    real_unlink = backup_mod.Path.unlink

    def failing_unlink(self, *args, **kwargs):
        if self.name == "old.db":
            raise OSError("read-only")
        return real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(backup_mod.Path, "unlink", failing_unlink)
    audit = []
    result = backup_mod.prune_expired_backups(
        tmp_path, now=NOW, audit_cb=audit.append)
    assert old.exists()
    assert result["deleted"] == []
    assert result["prune_failed"] == ["old.db"]
    assert "old.db" in result["skipped"]
