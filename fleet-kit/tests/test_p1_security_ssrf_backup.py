"""P1 #szsi4m pins: security headers fail-closed + CSP report +
SSRF outbound guard + backup manifest/verify.

Design: cloud-slimming conforming v2-v2.5 P1; clause map in
docs/cloud-slim-p1-design-clauses.md. Positive and negative pins
per clause; deleting any single check turns its pin red.
"""
import hashlib
import json
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.testclient import TestClient

from app import backup as backup_mod
from app import security_headers as sh
from app import ssrf_guard as guard

NOW = datetime(2026, 12, 21, tzinfo=timezone.utc)
PUBLIC_IP = "93.184.216.34"


def public_resolver(host):
    return [PUBLIC_IP]


# ---------------------------------------------------------------- headers

def _synthetic_app(tmp_path=None, env=None, header_builder=None):
    app = FastAPI()

    @app.get("/ok")
    def ok():
        return {"ok": True}

    @app.get("/redir")
    def redir():
        return RedirectResponse("/ok", status_code=307)

    @app.get("/unauth")
    def unauth():
        raise HTTPException(status_code=401, detail="nope")

    @app.get("/boom")
    def boom():
        raise RuntimeError("kaboom")

    @app.get("/static")
    def static():
        path = tmp_path / "asset.txt"
        path.write_text("asset")
        return FileResponse(path)

    app.add_middleware(sh.SecurityHeadersMiddleware, env=env or {},
                       header_builder=header_builder)
    return app


def _assert_core_headers(resp):
    assert resp.headers["x-content-type-options"] == "nosniff"
    assert resp.headers["referrer-policy"] == "no-referrer"
    assert resp.headers["permissions-policy"] == \
        "camera=(), microphone=(), geolocation=(), payment=(), usb=()"
    csp = resp.headers.get("content-security-policy-report-only") or \
        resp.headers.get("content-security-policy") or ""
    assert "frame-ancestors 'none'" in csp
    assert "base-uri 'none'" in csp
    assert "form-action 'self'" in csp
    assert "script-src 'self'" in csp


def test_headers_cover_2xx_3xx_4xx_5xx_static_api_error(tmp_path):
    client = TestClient(_synthetic_app(tmp_path),
                        raise_server_exceptions=False)
    for path, status in [("/ok", 200), ("/redir", 307), ("/unauth", 401),
                         ("/missing", 404), ("/boom", 500),
                         ("/static", 200)]:
        resp = client.get(path, follow_redirects=False)
        assert resp.status_code == status, path
        _assert_core_headers(resp)


def test_csp_default_report_only_enforce_only_by_switch():
    client = TestClient(_synthetic_app(), raise_server_exceptions=False)
    resp = client.get("/ok")
    assert "content-security-policy-report-only" in resp.headers
    assert "content-security-policy" not in resp.headers

    client = TestClient(_synthetic_app(env={"OCTOPUS_CSP_MODE": "enforce"}),
                        raise_server_exceptions=False)
    resp = client.get("/ok")
    assert "content-security-policy" in resp.headers
    _assert_core_headers(resp)


def test_core_headers_cannot_be_switched_off_and_bad_config_defaults_on():
    for env in ({"OCTOPUS_CSP_MODE": "off"},
                {"OCTOPUS_CSP_MODE": "garbage!!"},
                {"OCTOPUS_SECURITY_HEADERS": "off"}):
        client = TestClient(_synthetic_app(env=env),
                            raise_server_exceptions=False)
        _assert_core_headers(client.get("/ok"))


def test_middleware_header_failure_fails_closed():
    def broken_builder():
        raise RuntimeError("builder died")

    client = TestClient(_synthetic_app(header_builder=broken_builder),
                        raise_server_exceptions=False)
    resp = client.get("/ok")
    assert resp.status_code == 500
    _assert_core_headers(resp)


def test_real_hub_app_carries_headers_on_404_and_csp_route():
    from app.main import app as hub_app

    client = TestClient(hub_app, raise_server_exceptions=False)
    resp = client.get("/definitely-not-a-route-p1")
    assert resp.status_code == 404
    _assert_core_headers(resp)
    resp = client.post("/csp-report", json={"csp-report": {
        "document-uri": "https://hub.example/app?token=secretvalue",
        "violated-directive": "script-src",
        "effective-directive": "script-src",
        "disposition": "report",
        "status-code": 200,
    }})
    assert resp.status_code == 204


# ---------------------------------------------------------------- CSP store

LEGAL_REPORT = {"csp-report": {
    "document-uri": "https://hub.example/app/page?token=abc123",
    "violated-directive": "script-src",
    "effective-directive": "script-src",
    "disposition": "report",
    "status-code": 200,
    "script-sample": "alert(document.cookie)",
    "blocked-uri": "https://evil.example/x?token=abc123",
}}


def test_csp_legal_report_accepted_aggregate_and_sanitized():
    store = sh.CSPReportStore()
    status, _ = store.ingest(json.dumps(LEGAL_REPORT).encode(),
                             client_ip="1.2.3.4", tenant_key="t1")
    assert status == 204
    assert store.accepted == 1 and store.dropped == 0
    # document-uri cut to origin+path; non-whitelist fields dropped.
    assert store.last_sanitized == {
        "document-uri": "https://hub.example/app/page",
        "violated-directive": "script-src",
        "effective-directive": "script-src",
        "disposition": "report",
        "status-code": 200,
    }


def test_csp_reporting_api_array_shape_accepted():
    store = sh.CSPReportStore()
    body = json.dumps([{"type": "csp-violation", "body": {
        "document-uri": "https://hub.example/",
        "effective-directive": "img-src",
        "disposition": "enforce",
        "status-code": 200,
    }}]).encode()
    status, _ = store.ingest(body, client_ip="1.2.3.4")
    assert status == 204 and store.accepted == 1


def test_csp_oversized_and_unusable_dropped_with_count():
    store = sh.CSPReportStore()
    big = json.dumps({"csp-report": {
        "document-uri": "https://hub.example/" + "a" * 20000}}).encode()
    assert len(big) > sh.CSP_REPORT_MAX_BYTES
    status, _ = store.ingest(big, client_ip="1.2.3.4")
    assert status == 413 and store.dropped == 1 and store.accepted == 0
    status, _ = store.ingest(b"not json", client_ip="1.2.3.4")
    assert status == 400 and store.dropped == 2


def test_csp_rate_limits_ip_and_tenant():
    store = sh.CSPReportStore()
    body = json.dumps(LEGAL_REPORT).encode()
    for _ in range(sh.CSP_REPORT_IP_LIMIT):
        status, _ = store.ingest(body, client_ip="5.5.5.5",
                                 tenant_key="t1")
        assert status == 204
    status, _ = store.ingest(body, client_ip="5.5.5.5", tenant_key="t1")
    assert status == 429 and store.dropped == 1

    store = sh.CSPReportStore()
    for i in range(sh.CSP_REPORT_TENANT_LIMIT):
        status, _ = store.ingest(body, client_ip=f"10.0.{i // 250}.{i % 250}",
                                 tenant_key="busy")
        assert status == 204
    status, _ = store.ingest(body, client_ip="8.8.8.8", tenant_key="busy")
    assert status == 429


# ---------------------------------------------------------------- SSRF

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


def test_ssrf_legal_https_smtp_smtps_accepted_and_pinned():
    target = _resolve("https://example.com/hook")
    assert target.pinned_ip == PUBLIC_IP
    assert target.sni_host == "example.com" and target.port == 443
    for url, port in [("smtp://mail.example.com:587", 587),
                      ("smtps://mail.example.com:465", 465),
                      ("smtp://mail.example.com:465", 465),
                      ("smtps://mail.example.com:587", 587)]:
        target = _resolve(url, purpose="smtp")
        assert target.port == port and target.pinned_ip == PUBLIC_IP


@pytest.mark.parametrize("url", [
    "ftp://example.com/", "file:///etc/passwd", "gopher://example.com/",
    "https://example.com:8443/", "https://example.com:80/",
    "smtp://mail.example.com:25", "smtps://mail.example.com:993",
    "https://user@example.com/", "https://user:pass@example.com/",
    "https://@example.com/", "http://example.com/",  # http needs allowlist
    "https://exa mple.com/", "https://example..com/",
])
def test_ssrf_bad_scheme_port_userinfo_rejected(url):
    with pytest.raises(guard.SSRFRejected):
        _validate(url)


@pytest.mark.parametrize("host", [
    "127.0.0.1", "10.0.0.5", "172.16.0.1", "192.168.1.1", "169.254.169.254",
    "100.64.0.1", "0.0.0.0", "224.0.0.1", "240.0.0.1", "255.255.255.255",
    "192.0.2.1", "198.18.0.1", "[::1]", "[::]", "[fe80::1]", "[fd00::1]",
    "[ff02::1]", "[::ffff:127.0.0.1]", "[::ffff:169.254.169.254]",
    "0177.0.0.1", "0x7f000001", "2130706433", "127.1", "0x7f.1",
    "metadata.google.internal", "localhost", "foo.localhost",
])
def test_ssrf_non_public_ip_literals_rejected(host):
    with pytest.raises(guard.SSRFRejected):
        _validate(f"https://{host}/")


def test_ssrf_dns_any_private_result_rejected():
    mixed = lambda host: [PUBLIC_IP, "10.1.2.3"]  # noqa: E731
    with pytest.raises(guard.SSRFRejected):
        _resolve("https://example.com/", resolver=mixed)
    metadata = lambda host: ["169.254.169.254"]  # noqa: E731
    with pytest.raises(guard.SSRFRejected) as exc:
        _resolve("https://example.com/", resolver=metadata)
    assert exc.value.category == "metadata"
    with pytest.raises(guard.SSRFRejected):
        _resolve("https://example.com/", resolver=lambda host: [])


def test_ssrf_idn_and_trailing_dot_normalized():
    target = _validate("https://EXAMPLE.com./hook")
    assert target.host == "example.com"
    target = _validate("https://münchen.example/hook")
    assert target.host == "xn--mnchen-3ya.example"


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


def test_allowlist_system_admin_public_add_audited_then_usable():
    entries, audit = [], []
    _add(entries, audit, scheme="http", port=80)
    assert [a["action"] for a in audit] == ["ssrf.allowlist.added"]
    target = _resolve("http://example.com/hook", allowlist=entries)
    assert target.allowlisted and target.pinned_ip == PUBLIC_IP


def test_allowlist_tenant_admin_refused_and_audited():
    entries, audit = [], []
    for host in ("192.168.1.10", "example.com"):
        with pytest.raises(guard.SSRFRejected):
            _add(entries, audit, host=host, actor_role="tenant_admin")
    assert entries == []
    assert [a["action"] for a in audit] == ["ssrf.allowlist.refused"] * 2


def test_allowlist_metadata_link_local_never_for_anyone():
    entries, audit = [], []
    for host in ("169.254.169.254", "169.254.1.1", "fe80::1",
                 "metadata.google.internal"):
        with pytest.raises(guard.SSRFRejected):
            _add(entries, audit, host=host)
        # Even a hand-forged entry cannot allowlist it at use time.
        forged = [guard.AllowlistEntry(
            "t1", "webhook", "https",
            guard.normalize_host(host), 443, NOW + timedelta(days=1))]
        with pytest.raises(guard.SSRFRejected):
            _validate(f"https://[{host}]/" if ":" in host
                      else f"https://{host}/", allowlist=forged)


def test_allowlist_binding_expiry_and_private_system_admin():
    entries, audit = [], []
    _add(entries, audit, host="192.168.1.10")  # private, system admin
    target = _validate("https://192.168.1.10/hook", allowlist=entries)
    assert target.allowlisted
    # Wrong tenant / wrong purpose / expired: binding does not apply.
    with pytest.raises(guard.SSRFRejected):
        _validate("https://192.168.1.10/hook", allowlist=entries,
                  tenant_id="other")
    with pytest.raises(guard.SSRFRejected):
        _validate("https://192.168.1.10/hook", allowlist=entries,
                  purpose="smtp")
    with pytest.raises(guard.SSRFRejected):
        _validate("https://192.168.1.10/hook", allowlist=entries,
                  now=NOW + timedelta(days=31))
    # Expiry beyond 90 days cannot be created.
    with pytest.raises(guard.SSRFRejected):
        _add([], [], expires_at=NOW + timedelta(days=91))


def test_ssrf_redirect_revalidated_each_hop():
    target = guard.validate_redirect_chain(
        "https://example.com/a", ["/b", "https://other.example/c"],
        tenant_id="t1", purpose="webhook", resolver=public_resolver,
        now=NOW)
    assert target.host == "other.example"
    for bad in (["https://127.0.0.1/admin"], ["//169.254.169.254/latest"],
                ["http://example.com/downgrade"],
                ["https://user@example.com/"]):
        with pytest.raises(guard.SSRFRejected):
            guard.validate_redirect_chain(
                "https://example.com/a", bad, tenant_id="t1",
                purpose="webhook", resolver=public_resolver, now=NOW)


def test_connect_validated_uses_pinned_ip_and_sni():
    target = _resolve("https://example.com/hook")
    seen = {}

    class FakeSock:
        pass

    def factory(addr, timeout):
        seen["addr"] = addr
        return FakeSock()

    class FakeCtx:
        def wrap_socket(self, sock, server_hostname):
            seen["sni"] = server_hostname
            return sock

    guard.connect_validated(target, socket_factory=factory,
                            ssl_context=FakeCtx())
    assert seen == {"addr": (PUBLIC_IP, 443), "sni": "example.com"}


# ---------------------------------------------------------------- backup

def _make_db(path):
    conn = sqlite3.connect(str(path))
    conn.execute("PRAGMA user_version=7")
    conn.execute("CREATE TABLE tasks (id TEXT PRIMARY KEY, title TEXT)")
    conn.execute("INSERT INTO tasks VALUES ('t1', 'hello')")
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


def test_backup_manifest_and_restore_drill_positive(tmp_path):
    src = tmp_path / "hub.db"
    _make_db(src)
    dest = tmp_path / "backups" / "hub-20261221.db"
    manifest = backup_mod.create_backup(src, dest, now=NOW)
    assert set(manifest) == {"tables", "counts", "schema_version",
                             "created_at", "sha256", "integrity", "fk",
                             "audit_verify"}
    assert manifest["counts"] == {"audit_log": 2, "tasks": 1}
    assert manifest["schema_version"] == 7
    assert manifest["integrity"] is True and manifest["fk"] is True
    assert manifest["audit_verify"]["ok"] is True

    calls = []
    with backup_mod.restored_temp_db(
            dest, now=NOW,
            tombstone_replay=lambda p: calls.append("replay"),
            epoch_bump=lambda p: calls.append("epoch")) as tmp:
        conn = sqlite3.connect(tmp)
        assert conn.execute(
            "SELECT title FROM tasks WHERE id='t1'").fetchone() == ("hello",)
        conn.close()
        tmp_path_seen = tmp
    assert calls == ["replay", "epoch"]  # G1 order: replay, then epoch
    import os
    assert not os.path.exists(tmp_path_seen)  # temp destroyed


def test_backup_tamper_and_half_consistent_refused(tmp_path):
    src = tmp_path / "hub.db"
    _make_db(src)
    dest = tmp_path / "hub-backup.db"
    backup_mod.create_backup(src, dest, now=NOW)

    # Half-consistent: truncated file.
    data = dest.read_bytes()
    truncated = tmp_path / "truncated.db"
    truncated.write_bytes(data[: len(data) // 2])
    manifest = json.loads(
        backup_mod.manifest_path(dest).read_text())
    result = backup_mod.verify_backup(truncated, manifest=manifest, now=NOW)
    assert not result["ok"]

    # Count tampering in the manifest is caught against the file.
    bad_manifest = dict(manifest, counts={"audit_log": 2, "tasks": 99})
    result = backup_mod.verify_backup(dest, manifest=bad_manifest, now=NOW)
    assert not result["ok"] and "counts_mismatch" in result["failures"]

    # Audit-chain tampering inside the file is caught.
    conn = sqlite3.connect(str(dest))
    conn.execute("UPDATE audit_log SET action='forged' WHERE seq=1")
    conn.commit()
    conn.close()
    result = backup_mod.verify_backup(dest, now=NOW)
    assert not result["ok"]
    assert "audit_verify_failed" in result["failures"]
    with pytest.raises(RuntimeError):
        with backup_mod.restored_temp_db(dest, now=NOW):
            pass


def test_backup_retention_prune_and_expired_restore_refused(tmp_path):
    src = tmp_path / "hub.db"
    _make_db(src)
    old = tmp_path / "old.db"
    fresh = tmp_path / "fresh.db"
    backup_mod.create_backup(src, old, now=NOW - timedelta(days=15))
    backup_mod.create_backup(src, fresh, now=NOW - timedelta(days=13))

    with pytest.raises(RuntimeError):
        with backup_mod.restored_temp_db(old, now=NOW):
            pass

    audit = []
    result = backup_mod.prune_expired_backups(
        tmp_path, now=NOW, audit_cb=audit.append)
    assert result["deleted"] == ["old.db"]
    assert "fresh.db" in result["kept"] and "hub.db" in result["skipped"]
    assert not old.exists()
    assert not backup_mod.manifest_path(old).exists()
    assert fresh.exists()  # unexpired not deleted
    assert [a["action"] for a in audit] == ["backup.pruned"]
