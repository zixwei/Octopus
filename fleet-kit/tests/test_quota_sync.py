"""Quota sync + smart switch: fresh quota lifts recommendation,
exhausted blocks, stale/unknown stay neutral and labelled."""
import json
import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from conftest import admit_agent

import pytest
from fastapi.testclient import TestClient

from app import config, dispatch_score, quota_sync, storage
from app.identity.keyhash import hash_key_map

TENANT_KEYS = {"key-a": "tenant-a", "key-b": "tenant-b"}
AGENT_KEYS = {"key-fast": {"agent_id": "fast", "tenant_id": "tenant-a"}}
ADMIN = {"X-API-Key": "key-a"}
ADMIN_B = {"X-API-Key": "key-b"}
AGENT = {"X-API-Key": "key-fast"}


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "quota_sync.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS",
                       json.dumps(hash_key_map(TENANT_KEYS)))
    monkeypatch.setenv("AI_FLEET_AGENT_API_KEYS",
                       json.dumps(hash_key_map(AGENT_KEYS)))
    monkeypatch.setattr(config, "DATABASE_PATH", str(db_path))
    storage.init_db()
    yield


@pytest.fixture
def client():
    from app.main import app

    c = TestClient(app)
    for agent_id in ("fast", "slow"):
        r = c.post("/agents", json={"agent_id": agent_id,
                                    "name": agent_id,
                                    "endpoint": f"http://{agent_id}"},
                   headers=ADMIN)
        assert r.status_code == 200, r.text
        admit_agent(c, "key-a", agent_id, account_ref=f"qs-{agent_id}")
    return c


def _now():
    return datetime.now(timezone.utc)


def _row(agent_id, ratio, hours_ago=0, **kw):
    row = {"agent_id": agent_id, "account_ref": f"acc-{agent_id}",
           "provider": "example", "source": "official_api",
           "remaining_ratio": ratio,
           "observed_at": (_now() - timedelta(hours=hours_ago)).isoformat()}
    row.update(kw)
    return row


def _complete(client, agent_id, n=3):
    for _ in range(n):
        r = client.post("/tasks", json={"agent_id": agent_id,
                                        "title": "t"}, headers=ADMIN)
        tid = r.json()["task_id"]
        for status in ("working", "completed"):
            r = client.post(f"/tasks/{tid}/status",
                            json={"status": status}, headers=ADMIN)
            assert r.status_code == 200, r.text


def test_sync_pick_highest_remaining(client):
    r = client.post("/dispatch/quota-sync", headers=ADMIN, json={"rows": [
        _row("fast", 0.2),
        _row("slow", 0.9),
        _row("slow", 0.5, account_ref="acc-slow-2"),
    ]})
    assert r.status_code == 200, r.text
    assert r.json() == {"synced": 3, "stale_ignored": 0,
                        "stale_synced": 0, "rejected": []}
    pick = client.get("/dispatch/quota/pick", headers=ADMIN).json()
    assert pick["auto_switch"] is False
    assert pick["pick"]["agent_id"] == "slow"
    assert pick["pick"]["remaining_ratio"] == 0.9
    # Within one agent: its fullest account wins.
    pick = client.get("/dispatch/quota/pick?agent_id=slow",
                      headers=ADMIN).json()
    assert pick["pick"]["account_ref"] == "acc-slow"


def test_quota_bonus_reorders_and_exhausted_blocks(client):
    _complete(client, "fast")
    _complete(client, "slow")
    base = dispatch_score.recommend("tenant-a", "REQUIRED")
    assert {e["agent_id"] for e in base["recommendations"]} == {
        "fast", "slow"}
    assert all(e["quota"]["status"] == "unknown"
               for e in base["recommendations"])
    # slow has far more quota: bonus lifts it above fast.
    quota_sync.sync("tenant-a", [_row("fast", 0.1), _row("slow", 1.0)])
    rec = dispatch_score.recommend("tenant-a", "REQUIRED")
    assert rec["recommendations"][0]["agent_id"] == "slow"
    top = rec["recommendations"][0]
    assert top["quota_bonus"] == 0.2
    assert top["combined_score"] == round(top["score"] + 0.2, 4)
    # fast runs dry: smart switch away, visible in blocked list.
    quota_sync.sync("tenant-a", [_row("fast", 0.0)])
    rec = dispatch_score.recommend("tenant-a", "REQUIRED")
    assert [e["agent_id"] for e in rec["recommendations"]] == ["slow"]
    assert [e["agent_id"] for e in rec["blocked_by_quota"]] == ["fast"]


def test_stale_and_reset_passed_are_neutral(client):
    _complete(client, "fast")
    quota_sync.sync("tenant-a", [_row("fast", 0.0, hours_ago=48)])
    rec = dispatch_score.recommend("tenant-a", "REQUIRED")
    entry = rec["recommendations"][0]  # stale zero does not block
    assert entry["quota"]["status"] == "stale"
    assert entry["quota"]["remaining_ratio"] is None
    assert entry["quota"]["last_remaining_ratio"] == 0.0
    assert entry["quota_bonus"] == 0.0
    # Fresh reading whose reset has since passed: remainder unknown.
    quota_sync.sync("tenant-a", [_row(
        "fast", 0.0, hours_ago=2,
        reset_at=(_now() - timedelta(hours=1)).isoformat())])
    snap = quota_sync.snapshots("tenant-a")["snapshots"][0]
    assert snap["status"] == "stale"
    assert quota_sync.pick_account("tenant-a")["pick"] is None


def test_sync_rejects_unofficial_secret_and_bad_rows(client):
    rows = [
        _row("fast", 0.5, source="reverse_engineered"),
        _row("fast", 0.5, api_key="should-not-be-here"),
        _row("ghost", 0.5),
        _row("fast", 1.5),
        _row("fast", None, remaining=10, limit=5, unit="points"),
        {"agent_id": "fast", "account_ref": "a",
         "source": "official_api",
         "observed_at": _now().isoformat()},  # no quota numbers
        _row("fast", 0.5, observed_at=(_now()
                                       + timedelta(hours=1)).isoformat()),
    ]
    out = quota_sync.sync("tenant-a", rows)
    assert out["synced"] == 0
    assert len(out["rejected"]) == len(rows)


def test_out_of_order_sync_does_not_rewind(client):
    quota_sync.sync("tenant-a", [_row("fast", 0.8, hours_ago=1)])
    out = quota_sync.sync("tenant-a", [_row("fast", 0.1, hours_ago=5)])
    assert out["stale_ignored"] == 1
    snap = quota_sync.snapshots("tenant-a")["snapshots"][0]
    assert snap["remaining_ratio"] == 0.8


def test_amounts_derive_ratio_and_tenant_isolation(client):
    out = quota_sync.sync("tenant-a", [_row(
        "fast", None, remaining=30, limit=40, unit="points")])
    assert out["synced"] == 1
    snap = quota_sync.snapshots("tenant-a")["snapshots"][0]
    assert snap["remaining_ratio"] == 0.75
    assert quota_sync.snapshots("tenant-b")["snapshots"] == []
    r = client.get("/dispatch/quota", headers=ADMIN_B)
    assert r.json()["snapshots"] == []


def test_agent_key_cannot_sync_quota(client):
    r = client.post("/dispatch/quota-sync", headers=AGENT,
                    json={"rows": [_row("fast", 1.0)]})
    assert r.status_code == 403, r.text


def test_rows_shape_matrix_never_silently_succeeds(client):
    # B2: absent/falsy/non-list rows and the snapshots export shape
    # are visible rejections; only explicit [] syncs zero cleanly.
    for body in ({}, {"rows": ""}, {"rows": 0}, {"rows": False},
                 {"rows": {}}, {"rows": "x"}, {"rows": None},
                 {"snapshots": [_row("fast", 0.5)]}):
        r = client.post("/dispatch/quota-sync", headers=ADMIN,
                        json=body)
        assert r.status_code == 200, (body, r.text)
        out = r.json()
        assert out["synced"] == 0 and out["rejected"], (body, out)
    r = client.post("/dispatch/quota-sync", headers=ADMIN,
                    json={"rows": []})
    assert r.json() == {"synced": 0, "stale_ignored": 0,
                        "stale_synced": 0, "rejected": []}
    assert quota_sync.sync("tenant-a", None)["rejected"]


def test_concurrent_sync_never_rewinds(client):
    # B1: racing newer/older syncs for one account always keep the
    # newer observed snapshot.
    import threading

    for trial in range(20):
        account = f"acc-race-{trial}"
        newer = _row("fast", 0.8, hours_ago=1, account_ref=account)
        older = _row("fast", 0.1, hours_ago=5, account_ref=account)
        barrier = threading.Barrier(2)

        def run(row):
            barrier.wait()
            quota_sync.sync("tenant-a", [row])

        threads = [threading.Thread(target=run, args=(r,))
                   for r in (newer, older)]
        for th in threads:
            th.start()
        for th in threads:
            th.join()
        snap = [s for s in quota_sync.snapshots("tenant-a")["snapshots"]
                if s["account_ref"] == account][0]
        assert snap["remaining_ratio"] == 0.8, (trial, snap)


def test_equal_observed_at_last_writer_wins(client):
    observed = (_now() - timedelta(hours=1)).isoformat()
    quota_sync.sync("tenant-a", [_row("fast", 0.8,
                                      observed_at=observed)])
    out = quota_sync.sync("tenant-a", [_row("fast", 0.5,
                                            observed_at=observed)])
    assert out["synced"] == 1 and out["stale_ignored"] == 0
    snap = quota_sync.snapshots("tenant-a")["snapshots"][0]
    assert snap["remaining_ratio"] == 0.5


def _insert_raw(account_ref, ratio, remaining=None, limit=None,
                observed=None, reset=None):
    with storage.connect() as conn:
        quota_sync.ensure_table(conn)
        conn.execute(
            "INSERT OR REPLACE INTO quota_snapshots (tenant_id,"
            " agent_id, account_ref, provider, source, remaining,"
            " quota_limit, remaining_ratio, unit, reset_at,"
            " observed_at, synced_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            ("tenant-a", "fast", account_ref, "example",
             "official_api", remaining, limit, ratio, "points",
             reset, observed or _now().isoformat(),
             _now().isoformat()))
        conn.commit()


def test_bad_stored_values_fail_closed(client):
    # B3: text/Inf/out-of-range ratios and bad amounts written
    # directly to the DB never 500, never read fresh/pickable.
    _complete(client, "fast")
    _insert_raw("acc-text", "abc")
    _insert_raw("acc-inf", float("inf"))
    _insert_raw("acc-over", 5.0)
    _insert_raw("acc-amount", 0.5, remaining="lots", limit=10)
    _insert_raw("acc-reset", 0.5, reset="not-a-time")
    r = client.get("/dispatch/quota", headers=ADMIN)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["degraded"] is True and body["degraded_count"] == 5
    for snap in body["snapshots"]:
        assert snap["status"] == "unknown", snap
        assert snap["degraded"] is True and snap["error"]
        assert snap["remaining_ratio"] is None
        assert snap["last_remaining_ratio"] is None
    pick = client.get("/dispatch/quota/pick", headers=ADMIN)
    assert pick.status_code == 200, pick.text
    assert pick.json()["pick"] is None
    assert pick.json()["degraded"] is True
    rec = dispatch_score.recommend("tenant-a", "REQUIRED")
    assert rec["quota_degraded"] is True and rec["quota_error"]
    entry = rec["recommendations"][0]
    assert entry["agent_id"] == "fast"
    assert entry["quota"]["status"] == "unknown"
    assert entry["quota_bonus"] == 0.0
    assert rec["blocked_by_quota"] == []


def test_recommend_surfaces_quota_lookup_failure(client, monkeypatch):
    _complete(client, "fast")
    quota_sync.sync("tenant-a", [_row("fast", 0.0)])

    def boom(tenant_id, now=None):
        raise RuntimeError("db gone")

    monkeypatch.setattr(quota_sync, "best_by_agent", boom)
    rec = dispatch_score.recommend("tenant-a", "REQUIRED")
    assert rec["quota_degraded"] is True
    assert "RuntimeError" in rec["quota_error"]
    entry = rec["recommendations"][0]
    assert entry["quota"]["status"] == "unknown"
    assert entry["quota"]["degraded"] is True
    assert entry["quota_bonus"] == 0.0


def test_secret_screening_recursive_and_values(client):
    # B4: nested keys, separator variants, bearer/private/session
    # spellings, and secret-shaped stored values are all refused.
    rows = [
        _row("fast", 0.5, meta={"api_key": "x"}),
        _row("fast", 0.5, meta={"nested": [{"x-api-key": "x"}]}),
        _row("fast", 0.5, bearer="x"),
        _row("fast", 0.5, private_key="x"),
        _row("fast", 0.5, session_id="x"),
        _row("fast", 0.5, **{"x-api-key": "x"}),
        _row("fast", 0.5, account_ref="sk-live-1234567890abcdef"),
        _row("fast", 0.5, account_ref="a" * 40),
        _row("fast", 0.5, account_ref="0123456789abcdef" * 4),
        _row("fast", 0.5, provider="Bearer abcdefghij"),
        _row("fast", 0.5, remaining=5, limit=10, unit="api_key=xyz"),
        _row("fast", 0.5, note="ghp_" + "A" * 30),
    ]
    out = quota_sync.sync("tenant-a", rows)
    assert out["synced"] == 0, out
    assert len(out["rejected"]) == len(rows), out
    # A plain UUID account_ref is an identifier, not a secret.
    out = quota_sync.sync("tenant-a", [_row(
        "fast", 0.5,
        account_ref="123e4567-e89b-12d3-a456-426614174000")])
    assert out["synced"] == 1, out


def test_pick_tie_breaks_by_reset_instant(client):
    # M1: 2026-12-18T00:00+09:00 is the earlier instant even though
    # its raw string sorts after 2026-12-17T20:00Z. Observed times
    # are pinned before both resets; read at a fixed now.
    observed = "2026-12-17T10:00:00+00:00"
    quota_sync.sync("tenant-a", [
        _row("fast", 0.5, account_ref="acc-later",
             observed_at=observed, reset_at="2026-12-17T20:00:00Z"),
        _row("fast", 0.5, account_ref="acc-earlier",
             observed_at=observed,
             reset_at="2026-12-18T00:00:00+09:00"),
    ], now=datetime(2026, 12, 17, 12, tzinfo=timezone.utc))
    pick = quota_sync.pick_account(
        "tenant-a", agent_id="fast",
        now=datetime(2026, 12, 17, 12, tzinfo=timezone.utc))
    assert pick["pick"]["account_ref"] == "acc-earlier"
    # M7: best_by_agent uses the same tie order as pick.
    best = quota_sync.best_by_agent(
        "tenant-a",
        now=datetime(2026, 12, 17, 12, tzinfo=timezone.utc))
    assert best["fast"]["account_ref"] == "acc-earlier"


def test_tiny_remainder_is_not_exhausted(client):
    # M2: remaining=1 of limit=1e15 keeps full ratio precision.
    out = quota_sync.sync("tenant-a", [_row(
        "fast", None, remaining=1, limit=10 ** 15, unit="points")])
    assert out["synced"] == 1, out
    snap = quota_sync.snapshots("tenant-a")["snapshots"][0]
    assert snap["status"] == "fresh", snap
    assert snap["remaining"] == 1.0
    assert 0 < snap["remaining_ratio"] < 1e-12


def test_pick_nonexistent_agent_and_ancient_stale_flag(client):
    # M4: nonexistent agent is distinct from no-quota.
    pick = quota_sync.pick_account("tenant-a", agent_id="ghost")
    assert pick["pick"] is None and pick["agent_exists"] is False
    assert pick["error"]
    pick = quota_sync.pick_account("tenant-a", agent_id="fast")
    assert pick["pick"] is None and pick["agent_exists"] is True
    assert pick["error"] is None
    # M5: an ancient snapshot syncs but is flagged stale_synced.
    out = quota_sync.sync("tenant-a", [_row("fast", 0.9,
                                            hours_ago=24 * 30)])
    assert out["synced"] == 1 and out["stale_synced"] == 1
    snap = quota_sync.snapshots("tenant-a")["snapshots"][0]
    assert snap["status"] == "stale"


def test_naive_timestamp_read_as_utc(client):
    # M3 (documented): naive observed_at is interpreted as UTC.
    naive = (_now() - timedelta(hours=1)).replace(
        tzinfo=None).isoformat()
    out = quota_sync.sync("tenant-a", [_row("fast", 0.5,
                                            observed_at=naive)])
    assert out["synced"] == 1, out
    snap = quota_sync.snapshots("tenant-a")["snapshots"][0]
    assert snap["status"] == "fresh"
    assert snap["observed_at"].endswith("+00:00")


def test_secret_screening_aliases_aws_infix_and_json(client):
    # B4 residuals: password-alias field names, AWS ASIA ids, and
    # infix credential words in stored refs are refused outright,
    # even with plain values / in discarded nested fields.
    rows = [
        _row("fast", 0.5, pwd="hunter2"),
        _row("fast", 0.5, passphrase="hunter2"),
        _row("fast", 0.5, key="hunter2"),
        _row("fast", 0.5, meta={"pwd": "hunter2"}),
        _row("fast", 0.5, meta={"nested": [{"key": "hunter2"}]}),
        _row("fast", 0.5, account_ref="ASIA1234567890ABCDEF"),
        _row("fast", 0.5, provider="ASIA1234567890ABCDEF"),
        _row("fast", 0.5, note="ASIA1234567890ABCDEF"),
        _row("fast", 0.5, account_ref="my-token-value-12345678"),
        _row("fast", 0.5, account_ref="prod-secret-12345678"),
        _row("fast", 0.5, account_ref="acct-apikey-12345678"),
        _row("fast", 0.5, account_ref="prod-secret-abcdefgh"),
        _row("fast", 0.5, provider="my-token-12345678"),
        # M1: stringified-JSON credentials in discarded fields.
        _row("fast", 0.5, note='{"password": "hunter2"}'),
        _row("fast", 0.5, note='{"pwd": "hunter2"}'),
        _row("fast", 0.5, note="{'api_key': 'hunter2'}"),
    ]
    out = quota_sync.sync("tenant-a", rows)
    assert out["synced"] == 0, out
    assert len(out["rejected"]) == len(rows), out
    # M2 false positives fixed: an "author" field and a long
    # descriptive word-structured account_ref sync cleanly.
    out = quota_sync.sync("tenant-a", [_row(
        "fast", 0.5, author="team-alpha", monkey="see-no-evil",
        account_ref="Primary-Production-Account-For-Team-Alpha-01")])
    assert out["synced"] == 1, out
    # Bare descriptive credential word, no digit/entropy suffix.
    out = quota_sync.sync("tenant-a", [_row(
        "fast", 0.5, account_ref="secret-manager")])
    assert out["synced"] == 1, out


def test_stored_secret_shaped_ref_redacted_on_read(client):
    # M3: pre-fix/direct-DB secret-shaped stored refs read back
    # degraded + redacted, never echoed, never pickable.
    _insert_raw("sk-live-1234567890abcdef", 0.5)
    _insert_raw("ASIA1234567890ABCDEF", 0.5)
    r = client.get("/dispatch/quota", headers=ADMIN)
    assert r.status_code == 200, r.text
    assert "sk-live-1234567890abcdef" not in r.text
    assert "ASIA1234567890ABCDEF" not in r.text
    body = r.json()
    assert body["degraded"] is True and body["degraded_count"] == 2
    for snap in body["snapshots"]:
        assert snap["status"] == "unknown", snap
        assert snap["degraded"] is True and snap["error"]
        assert snap["account_ref"] == "[redacted]", snap
        assert snap["remaining_ratio"] is None
    pick = client.get("/dispatch/quota/pick", headers=ADMIN)
    assert pick.status_code == 200, pick.text
    assert pick.json()["pick"] is None
    assert pick.json()["degraded"] is True


def test_secret_screening_b4_residuals_and_normalization(client):
    # B4 (review 6391927085 + supplementary probes): AWS prefix
    # family, vendor shapes, camel/glued digit suffixes, stored
    # plaintext credentials, key-name aliases, and zero-width /
    # confusable / fullwidth / inner-space spellings all refuse.
    zw = "\u200b"
    rows = []
    for alias in ("pass", "pswd", "cred", "creds", "userpass",
                  "loginpass", "user_pass", "dbpass", "pass2",
                  "auth2", "key2", "pw", "pass-word", "dbPassword",
                  "t0ken", "p4ssw0rd", "s3cret", "ap1key",
                  "p@ssword", "k" + zw + "ey", "\uff4b\uff45\uff59",
                  "\u0430uth"):
        rows.append(_row("fast", 0.5, **{alias: "hunter2"}))
    rows.append(_row("fast", 0.5, meta={"pass": "hunter2"}))
    rows.append(_row("fast", 0.5, meta={"nested": [{"cred2": "x"}]}))
    for prefix in ("ABIA", "ACCA", "AGPA", "AIDA", "AIPA", "AKIA",
                   "ANPA", "ANVA", "APKA", "AROA", "ASCA", "ASIA"):
        rows.append(_row("fast", 0.5,
                         account_ref=prefix + "1234567890ABCDEF"))
    for ref in ("glpat-1234567890abcdef", "npm_1234567890abcdef",
                "pypi-1234567890abcdef", "dop_v1_1234567890abcdef",
                "apiKey12345678", "accessKey12345678",
                "privateKey12345678", "accesskey12345678",
                "privatekey12345678", "pass-12345678", "pwd12345678",
                "acctpassword-12345678", "xpasswordx-12345678",
                "https://user:hunter2@example.com/x",
                '{"p4ssw0rd": "hunter2"}',
                "my-tok" + zw + "en-value-12345678",
                "pass" + zw + "word-12345678",
                "tok" + zw + "en12345678",
                "sec" + zw + "ret-12345678",
                "AK" + zw + "IA1234567890ABCDEF",
                "ASIA 1234567890ABCDEF",
                "ASIA 1234 5678 90AB CDEF",
                "\u0410\u0405\u0406\u04101234567890ABCDEF",
                "\uff21\uff33\uff29\uff211234567890ABCDEF",
                "pass" + zw + "word: hunter2",
                "bear" + zw + "er abcdefghij"):
        rows.append(_row("fast", 0.5, account_ref=ref))
    rows.append(_row("fast", 0.5, provider="ABIA1234567890ABCDEF"))
    rows.append(_row("fast", 0.5,
                     note="sk-ant-api03-1234567890abcdef"))
    rows.append(_row("fast", 0.5, note="glpat-1234567890abcdef"))
    out = quota_sync.sync("tenant-a", rows)
    assert out["synced"] == 0, out
    assert len(out["rejected"]) == len(rows), out
    # False-positive guards stay clean: author/monkey/keyboard/
    # passage/compass/credit fields, Auth0/OAuth2 providers,
    # unit=tokens, descriptive refs, tokenizer123, secrettoken.
    out = quota_sync.sync("tenant-a", [
        _row("fast", 0.5, author="team", monkey="see-no-evil",
             keyboard="qwerty", passage="x", compass="x",
             credits=5, provider="Auth0",
             account_ref="secret-manager"),
        _row("fast", 0.5, account_ref="my-token-value",
             provider="OAuth2"),
        _row("fast", 0.5, account_ref="tokenizer123"),
        _row("fast", 0.5, account_ref="secrettoken"),
        _row("fast", 0.5, account_ref="token-abc"),
        _row("fast", 0.5, account_ref="acc-units", remaining=5,
             limit=10, unit="tokens"),
    ])
    assert out["synced"] == 6, out


def test_stored_b4_shapes_redacted_on_read(client):
    # Read-path redaction shares the write-path pattern list:
    # ABIA ids, camel-glued credential words, URL passwords, and
    # JSON-shaped assignments never echo from direct-DB rows.
    _insert_raw("ABIA1234567890ABCDEF", 0.5)
    _insert_raw("apiKey12345678", 0.5)
    _insert_raw("https://user:hunter2@example.com/x", 0.5)
    _insert_raw('{"p4ssw0rd": "hunter2"}', 0.5)
    r = client.get("/dispatch/quota", headers=ADMIN)
    assert r.status_code == 200, r.text
    for leaked in ("ABIA1234567890ABCDEF", "apiKey12345678",
                   "hunter2"):
        assert leaked not in r.text
    body = r.json()
    assert body["degraded"] is True and body["degraded_count"] == 4
    for snap in body["snapshots"]:
        assert snap["status"] == "unknown", snap
        assert snap["account_ref"] == "[redacted]", snap
    pick = client.get("/dispatch/quota/pick", headers=ADMIN)
    assert pick.json()["pick"] is None


def test_amount_ratio_display_consistency(client):
    # M4: displayed ratio agrees with the amounts.
    _insert_raw("acc-zero", 0.5, remaining=0, limit=None)
    _insert_raw("acc-tiny", 0.0, remaining=1, limit=10 ** 15)
    _insert_raw("acc-unknown-mag", 0.0, remaining=5, limit=None)
    snaps = {s["account_ref"]: s
             for s in quota_sync.snapshots("tenant-a")["snapshots"]}
    assert snaps["acc-zero"]["status"] == "exhausted"
    assert snaps["acc-zero"]["remaining_ratio"] == 0.0
    assert snaps["acc-tiny"]["status"] == "fresh"
    assert snaps["acc-tiny"]["remaining_ratio"] == 1e-15
    # Positive remainder, stored ratio 0, no limit: magnitude is
    # unknown (null), still fresh/pickable, never a false 0.0.
    assert snaps["acc-unknown-mag"]["status"] == "fresh"
    assert snaps["acc-unknown-mag"]["remaining_ratio"] is None
    pick = quota_sync.pick_account("tenant-a", agent_id="fast")
    assert pick["pick"]["account_ref"] == "acc-tiny"
    assert {c["account_ref"] for c in pick["candidates"]} == {
        "acc-tiny", "acc-unknown-mag"}
    best = quota_sync.best_by_agent("tenant-a")
    assert best["fast"]["status"] == "fresh"


def test_secret_screening_b4r_residuals(client):
    # B4-R1..R7 (review 6392824225): short-word glue, leet forms,
    # AWS/vendor separator variants, schemeless userinfo,
    # confusables beyond the old fold table, short prose values,
    # base64-encoded credentials.
    refs = [
        "mykey-12345678", "xpassx-12345678", "userpass-12345678",
        "loginpass-12345678", "dbpass12345678", "xauthx-12345678",
        "auth1-12345678", "pass1-12345678", "key1-12345678",
        "cred1-12345678", "mykey12345678", "xkeyx-12345678",
        "thepass-12345678", "passx-12345678", "thekey-12345678",
        "keys-12345678", "xauth-12345678", "authx-12345678",
        "passw-12345678", "myauth-12345678", "1key-12345678",
        "keya-12345678", "p@55w0rd-12345678", "p455w0rd-12345678",
        "p@55-12345678", "p455-12345678", "w0rd-12345678",
        "A--K--I--A1234567890ABCDEF", "A/K/I/A1234567890ABCDEF",
        "xAKIA1234567890ABCDEF", "akia1234567890abcdef",
        "AKIA1234", "preAKIA1234567890ABCDEF",
        "glpat_12345678abcd", "npm-12345678abcd",
        "pypi_12345678abcd", "dop-v1-12345678abcd",
        "user:hunter2@example.com", "admin:hunter2@db.internal",
        "user:hunter2@host/path", "user=hunter2@host",
        "https://:hunter2@example.com/x",
        "A\u13daIA1234567890ABCDEF", "p\u0561ssword12345678",
        "t\u0585ken-12345678", "passw\u0585rd-12345678",
        "password hunter", "token abcdefg",
        "cGFzc3dvcmQ9aHVudGVyMg==",
    ]
    rows = [_row("fast", 0.5, account_ref=r) for r in refs]
    for alias in ("p@55w0rd", "p455w0rd", "p\u0561ssword",
                  "pin", "otp", "passcode"):
        rows.append(_row("fast", 0.5, **{alias: "hunter2"}))
    out = quota_sync.sync("tenant-a", rows)
    assert out["synced"] == 0, out
    assert len(out["rejected"]) == len(rows), out
    # Legit set stays clean, incl. M1 field names.
    out = quota_sync.sync("tenant-a", [
        _row("fast", 0.5, tokenizer="x", secretary="x",
             auth0_note="x", provider="Auth0",
             account_ref="secretary-12345678"),
        _row("fast", 0.5, account_ref="tokenizer123",
             provider="OAuth2"),
        _row("fast", 0.5, account_ref="secret-manager"),
    ])
    assert out["synced"] == 3, out


def test_stored_b4r_shapes_redacted_on_read(client):
    # B4-R7: read redaction shares the write matcher.
    for ref in ("mykey-12345678", "p@55w0rd", "hunter2",
                "my-token-value-12345678"):
        _insert_raw(ref, 0.5)
    r = client.get("/dispatch/quota", headers=ADMIN)
    assert r.status_code == 200, r.text
    for leaked in ("mykey-12345678", "p@55w0rd", "hunter2",
                   "my-token-value-12345678"):
        assert leaked not in r.text
    body = r.json()
    assert body["degraded_count"] == 4, body
    for snap in body["snapshots"]:
        assert snap["account_ref"] == "[redacted]", snap


def test_b4r8_r15_residuals(client):
    # Review 6393114125 B4-R8..R15 + minors.
    refs = [
        "p%61ssword-12345678", "%70assword-12345678",
        "p%40ssword-12345678", "\\u0070assword-12345678",
        "\\u0074oken-12345678", "t%6fken-12345678",
        "%74%6f%6b%65%6e-12345678", "p%2561ssword-12345678",
        "p.a.s.s.w.o.r.d-12345678", "t.o.k.e.n-12345678",
        "p-a-s-s-w-o-r-d-12345678", "a.p.i.k.e.y-12345678",
        "p~a~s~s-12345678", "p/a/s/s-12345678",
        "s.e.c.r.e.t-12345678", "p a s s-12345678",
        "c.r.e.d-12345678", "a.u.t.h-12345678", "k.e.y-12345678",
        ":hunter2@host", "user:hunter2@", ":hunter2@",
        "t\u0578ken-12345678", "AKIAABCD", "AKIAZZZZZZZZ",
        "t0k3n", "s3cr3t", "c2VjcmV0",
        "cGFzc3dvcmQ9aHVudGVyMg== ", "cGFzc3 dvcmQ9aHVudGVyMg==",
    ]
    rows = [_row("fast", 0.5, account_ref=r) for r in refs]
    for note in ("password hunter", "token abcdefg", "secret xyz9",
                 "auth hunter2", "key abcdefgh", "pin 1234",
                 "password is hunter2", "the password hunter2"):
        rows.append(_row("fast", 0.5, note=note))
    out = quota_sync.sync("tenant-a", rows)
    assert out["synced"] == 0, out
    assert len(out["rejected"]) == len(rows), out
    good = ["550e8400-e29b-41d4-a716-446655440000",
            "passion-12345678", "passionate-12345678",
            "passover-12345678", "credence-12345678",
            "keyhole-12345678", "keypad-12345678",
            "keyring-12345678", "passbook-12345678",
            "authware-12345678", "passel-12345678",
            "keyless-12345678", "passable-12345678",
            "keyed-12345678", "credal-12345678", "passim-12345678",
            "authing-12345678", "credence-clearwater"]
    good_rows = [_row("fast", 0.5, account_ref=g) for g in good]
    for i in range(0, len(good_rows), 100):
        out = quota_sync.sync("tenant-a", good_rows[i:i + 100])
        assert out["synced"] == len(good_rows[i:i + 100]), out


def test_b4r16_r21_residuals(client):
    # Review 6393804048 B4-R16..R21 + minors.
    import base64 as _b64
    _enc = _b64.b64encode(b"password=hunter2").decode()
    _dbl = _b64.b64encode(_enc.encode()).decode()
    refs = [
        "p%25252561ssword-12345678", "p%2525252561ssword-12345678",
        "%u0070assword-12345678", "\\U00000070assword-12345678",
        "p.a.s.s.w.o.r.d-abcdefgh", "t.o.k.e.n-abc12345",
        "p.a.s.s-abc12345", "s-e-c-r-e-t-abcdefgh", "k.e.y-abcdefgh",
        "m.y.k.e.y-12345678", "x.p.a.s.s.x-12345678",
        "p.a.s.s.w.o.r.d.x-12345678", "p.4.s.s-12345678",
        "t.0.k.3.n-12345678", "authorpass-12345678",
        "monkeykey-12345678", "keyboardpass-12345678",
        "creditkey-12345678", "secretarypass-12345678",
        "tokenizertoken-12345678", "passportpass-12345678",
        "passxyz-12345678", "keygen-12345678",
        # keypair/keystore/keylogger moved to legit morphology
        # formation in R57-R1-R1 (keylogger head enumeration).
        "t\u0275ken-12345678", "t\u04e9ken-12345678",
        "t0ken", "s3cret", "53cr37", "a2V5",
        _enc[:8] + "\u200b" + _enc[8:],
        _dbl[:10] + " " + _dbl[10:],
    ]
    rows = [_row("fast", 0.5, account_ref=r) for r in refs]
    rows.append(_row("fast", 0.5, note="password is: hunter2"))
    out = quota_sync.sync("tenant-a", rows)
    assert out["synced"] == 0, out
    assert len(out["rejected"]) == len(rows), out
    good = ["a.b.c-12345678", "x.y.z-team-01", "u.s.a-region-01",
            "secretion-12345678", "secretive-12345678",
            "tokenism-12345678", "passwordless-12345678",
            "auth0-12345678", "oauth2-12345678",
            "aida-team-account-01", "aida-production-01",
            "aGVsbG8gd29ybGQgdGhpcyBpcyBmaW5l"]
    good_rows = [_row("fast", 0.5, account_ref=g) for g in good]
    for i in range(0, len(good_rows), 100):
        out = quota_sync.sync("tenant-a", good_rows[i:i + 100])
        assert out["synced"] == len(good_rows[i:i + 100]), out
    for note in ("token refresh scheduled", "auth service degraded",
                 "secret santa gift exchange", "key metrics improved",
                 "token budget exceeded",
                 "credential review meeting notes",
                 "pin board updated"):
        out = quota_sync.sync(
            "tenant-a", [_row("fast", 0.5, note=note)])
        assert out["synced"] == 1, (note, out)


def test_b4r22_r27_residuals(client):
    # Review 6394458566 B4-R22..R27 + minors.
    refs = [
        # R23: 9-level percent + uppercase %U.
        "p%252525252525252561ssword-12345678",
        "%U0070assword-12345678",
        # R24: leet-segment compact.
        "t0.k3.n-12345678",
        # R25 bypass side: long glue affix.
        "passabcdefg-12345678", "passabcdefgh-12345678",
        # R26: Cyrillic small te.
        "\u0442oken-12345678",
        # Minors: skeleton-distance-1 lookalikes, empty userinfo.
        "p\u0275ssword-12345678", "s\u0275cret-12345678",
        "t\u056eoken-12345678", "t\u0275k\u04e9n-12345678",
        "t\u02753n-12345678", "user:@host", "user: @host",
    ]
    rows = [_row("fast", 0.5, account_ref=r) for r in refs]
    # R22: credential shapes in discarded fields (note, unknown
    # keys at any nesting) reject like stored refs.
    for extra in ({"note": "password-12345678"},
                  {"note": "token-12345678"},
                  {"note": "p%61ssword-12345678"},
                  {"note": "%u0070assword-12345678"},
                  {"extra": "password-12345678"},
                  {"extra": ["password-12345678"]},
                  {"extra": {"deep": {"deeper": "password-12345678"}}},
                  # R27: prose dash/arrow/pipe separators.
                  {"note": "password - hunter2"},
                  {"note": "password -> hunter2"},
                  {"note": "password \u2014 hunter2"},
                  {"note": "password | hunter2"},
                  # Minor: short explicit prose values.
                  {"note": "password is: abc"},
                  {"note": "password is: ab1"}):
        rows.append(_row("fast", 0.5, **extra))
    out = quota_sync.sync("tenant-a", rows)
    assert out["synced"] == 0, out
    assert len(out["rejected"]) == len(rows), out
    # R25 false-block side: dictionary words containing a
    # credential substring stay legit refs.
    good = [w + "-12345678" for w in (
        "passerby", "credenza", "keypunch", "keyway", "credulous",
        "keychain", "credentialed", "donkey", "turkey", "hockey",
        "whiskey", "encompass", "bypass", "surpass", "turnkey",
        "sacred", "incredible", "keyword")]
    good_rows = [_row("fast", 0.5, account_ref=g) for g in good]
    for i in range(0, len(good_rows), 100):
        out = quota_sync.sync("tenant-a", good_rows[i:i + 100])
        assert out["synced"] == len(good_rows[i:i + 100]), out
    # Prose notes stay legit in discarded fields (R22 protection).
    for note in ("token budget 5000 exceeded",
                 "password length policy 12 chars",
                 "token refresh scheduled",
                 "password policy review meeting"):
        out = quota_sync.sync(
            "tenant-a", [_row("fast", 0.5, note=note)])
        assert out["synced"] == 1, (note, out)
    # Read path shares the matcher: R23/R24/R25/R26 forms inserted
    # directly redact instead of echoing.
    leaked = ["p%252525252525252561ssword-12345678",
              "%U0070assword-12345678", "t0.k3.n-12345678",
              "passabcdefg-12345678", "\u0442oken-12345678"]
    for ref in leaked:
        _insert_raw(ref, 0.5)
    r = client.get("/dispatch/quota", headers=ADMIN)
    assert r.status_code == 200, r.text
    for ref in leaked:
        assert ref not in r.text


def test_b4r28_r35_residuals(client):
    # Review 6395523052 B4-R28..R31 + supplementary 7812992123
    # B4-R32..R35 + minors (2-char prose, skeleton distance-2).
    import base64 as _b64
    _enc = _b64.b64encode(b"password=hunter2secret").decode()
    refs = [
        # R28: percent-decode past the old 16 cap (17/20/32).
        "p%" + "25" * 16 + "61ssword-12345678",
        "p%" + "25" * 19 + "61ssword-12345678",
        "p%" + "25" * 31 + "61ssword-12345678",
        # R29: leet-segment compact, letter/mixed tails, split
        # leet pass, glue addenda.
        "t0.k3.n-abcdefgh", "t0.k3.n-abc12345", "t0.k3.n-abc",
        "s3.c.r3.t-abcdefgh", "p4.55-12345678", "p4.55-abcdefgh",
        "t0.k3.n.x-12345678", "x.t0.k3.n-12345678",
        # R31: Latin t-lookalikes.
        "\u0167oken-12345678", "\u01adoken-12345678",
        "\u0288oken-12345678", "\u01aboken-12345678",
        "\u0287oken-12345678", "\u0166oken-12345678",
        "\u01acoken-12345678",
        # R32: HTML numeric entities.
        "&#112;assword-12345678", "&#x70;assword-12345678",
        "&#112;&#97;ssword-12345678",
        # R35: weak values with tails.
        "hunter2-12345678", "letmein-12345678",
        "changeme-12345678", "\u043dunter2-12345678",
        # Minor: skeleton edit-distance-2.
        "s\u0275cr\u0275t-12345678",
    ]
    rows = [_row("fast", 0.5, account_ref=r) for r in refs]
    for extra in (
            # R28/R32/R34 in discarded fields.
            {"note": "note p%" + "25" * 16 + "61ssword-12345678 here"},
            {"note": "note &#112;assword-12345678 here"},
            {"note": f"see {_enc} here"},
            {"note": "x" * 550 + " " + _enc},
            # R33 evasions + 2-char minor.
            {"note": "password xqzwkjmp ok"},
            {"note": "password is xqzwkjmp today"},
            {"note": "token xqzwkjmp please"},
            {"note": "password - ab"},
            {"note": "password is: ab"}):
        rows.append(_row("fast", 0.5, **extra))
    out = quota_sync.sync("tenant-a", rows)
    assert out["synced"] == 0, out
    assert len(out["rejected"]) == len(rows), out
    # R30: dictionary refs with numeric tails stay legit.
    good = [w + "-12345678" for w in (
        "passiflora", "tokenistic", "secreting", "credentialism",
        "passacaglia", "passementerie", "secretarial",
        "credentialist")]
    good_rows = [_row("fast", 0.5, account_ref=g) for g in good]
    for i in range(0, len(good_rows), 100):
        out = quota_sync.sync("tenant-a", good_rows[i:i + 100])
        assert out["synced"] == len(good_rows[i:i + 100]), out
    # R33: status prose notes stay legit in discarded fields.
    for note in ("token expired", "password required",
                 "auth failed", "credential expired",
                 "token revoked", "password changed",
                 "secret rotated", "password is required",
                 "bearer token required",
                 "password manager123 review",
                 "secret scanning enabled on repo"):
        out = quota_sync.sync(
            "tenant-a", [_row("fast", 0.5, note=note)])
        assert out["synced"] == 1, (note, out)
    # Read path shares the matcher.
    leaked = ["p%" + "25" * 16 + "61ssword-12345678",
              "t0.k3.n-abcdefgh", "\u0167oken-12345678",
              "&#112;assword-12345678", "hunter2-12345678"]
    for ref in leaked:
        _insert_raw(ref, 0.5)
    r = client.get("/dispatch/quota", headers=ADMIN)
    assert r.status_code == 200, r.text
    for ref in leaked:
        assert ref not in r.text


def test_b4r36_r41_residuals(client):
    # Review 6396292569 B4-R36..R41 + minors: every named form,
    # sibling/combination variants, legit controls, nested
    # discarded fields, and the read path (same matcher).
    import base64 as _b64
    _enc = _b64.b64encode(b"password=hunter2").decode()
    refs = [
        # R36: single-short-segment leet compact, any separator/
        # word/position, letter/mixed/short tails.
        "s3.cr3t-abcdefgh", "53.cr37-abcdefgh", "c00.k13-abcdefgh",
        "p4.ssw0rd-abcdefgh", "t0.ken-abcdefgh", "s3ss.10n-abcdefgh",
        "tok3.n-abcdefgh", "secr3.t-abcdefgh", "s3_cr3t_abcdefgh",
        "t0-ken-abcdefgh", "ap1.key-abcdefgh", "api.k3y-abcdefgh",
        "b3ar.er-abcdefgh", "p.ass-abcdefgh", "k.ey-abcdefgh",
        "se.cret-abc", "auth0-se.cret-abcdefgh",
        "auth0-secret-12345678", "oauth2-token-12345678",
        # R37: non-ASCII lookalikes, letter-only tails, split and
        # short-word forms.
        "s\u0275cr\u0275t-abcdefgh", "s\u0275cret-abcdefgh",
        "p\u0275ssword-abcdefgh", "cr\u0275dential-abcdefgh",
        "s\u0275.cret-abcdefgh", "t\u0275.ken-abcdefgh",
        "k\u0275y-abcdefgh", "p\u0275ss-abcdefgh",
        "sessi\u0275n-abcdefgh", "s\u0275cret-manager",
        # R38: uppercase-X / padded / multi / double entities.
        "&#X70;assword-12345678", "&#X74;oken-12345678",
        "&#X0070;assword-12345678", "&#X50;assword-12345678",
        "&#X70;&#X61;ssword-12345678",
        "&amp;#X70;assword-12345678", "p&#X61;ssword-abcdefgh",
        # R39: prefix/suffix-glued weak values + weak minors.
        "xhunter2-12345678", "zzhunter2-12345678",
        "myhunter2-12345678", "thehunter2-12345678",
        "xhunter2x-12345678", "xhunter2", "xletmein-12345678",
        "xchangeme-12345678", "qwerty-12345678",
        "admin123-12345678", "welcome1-12345678",
        "xqwerty-abcdefgh", "xhunt3r2-abcdefgh",
        # R40: wrapped/glued base64 as a stored ref.
        f"({_enc})", f"[{_enc}]", f'"{_enc}"', f"x={_enc}",
        f"data:{_enc}", f"prefix-{_enc}",
        # Minors: double-escaped \\u, short ghp_ shape.
        r"p\\u0025\\u0036\\u0031ssword-12345678", "ghp_abcdefgh",
    ]
    rows = [_row("fast", 0.5, account_ref=r) for r in refs]
    for extra in (
            {"note": "s3.cr3t-abcdefgh"},
            {"extra": ["s\u0275cr\u0275t-abcdefgh"]},
            {"extra": {"deep": "&#X70;assword-12345678"}},
            {"note": "old xhunter2-12345678 rotated"},
            {"note": f"({_enc})"}, {"note": f"[{_enc}]"},
            {"note": f'"{_enc}"'}, {"note": f"x={_enc}"},
            {"note": f"data:{_enc}"}, {"note": f"prefix-{_enc}"},
            {"note": f"see x={_enc} here"},
            {"extra": [f"{{{_enc}}}"]},
            {"extra": {"deep": [f"key:{_enc}"]}},
            {"note": "password abcdefgh ok"},
            {"note": "password asdfghjk ok"}):
        rows.append(_row("fast", 0.5, **extra))
    out = quota_sync.sync("tenant-a", rows)
    assert out["synced"] == 0, out
    assert len(out["rejected"]) == len(rows), out
    # R41: legit refs (Auth0/OAuth2, pin dictionary, dictionary
    # stems, compact legit) accept with zero false blocks.
    good = [
        "auth0-prod-01", "auth0-tenant-01", "auth0-eu-01",
        "auth0-us-east-01", "auth0-prod-12345678",
        "oauth2-prod-01", "auth0-prod", "auth0prod-12345678",
        "pineapple-12345678", "pinnacle-12345678",
        "spinal-12345678", "pinata-12345678", "pinwheel-12345678",
        "pinpoint-12345678", "spinach-12345678",
        "pinterest-12345678", "opinion-12345678",
        "pi\u00f1ata-12345678", "hotpot-12345678",
        "s3.bucket-12345678", "v2.api-12345678",
        "us.east-12345678", "passiflora-12345678",
        "tokenistic-12345678", "keyboard-qwerty",
        "production-abcdefgh",
    ]
    good_rows = [_row("fast", 0.5, account_ref=g) for g in good]
    for i in range(0, len(good_rows), 100):
        out = quota_sync.sync("tenant-a", good_rows[i:i + 100])
        assert out["synced"] == len(good_rows[i:i + 100]), out
    # R41: legit prose notes accept.
    for note in ("auth latency p95 improved",
                 "auth memory usage high", "auth network ok",
                 "auth database healthy", "auth throughput doubled",
                 "token latency improved", "secret inventory complete",
                 "auth cpu usage high", "secret rotation complete",
                 "keyboard layout qwerty"):
        out = quota_sync.sync(
            "tenant-a", [_row("fast", 0.5, note=note)])
        assert out["synced"] == 1, (note, out)
    # Read path shares the matcher: direct-inserted R36-R40
    # forms redact instead of echoing.
    leaked = ["s3.cr3t-abcdefgh", "s\u0275cr\u0275t-abcdefgh",
              "&#X70;assword-12345678", "xhunter2-12345678",
              f"({_enc})"]
    for ref in leaked:
        _insert_raw(ref, 0.5)
    r = client.get("/dispatch/quota", headers=ADMIN)
    assert r.status_code == 200, r.text
    for ref in leaked:
        assert ref not in r.text


def test_b4r42_r45_residuals(client):
    # Review 6397083699 B4-R42..R45: every named form plus
    # sibling/combination variants, legit controls with zero
    # false blocks, nested discarded fields, and the read path
    # (same matcher). Guard fixes live in the canonicalization
    # layer (convergent multi-parse decode, boundary-independent
    # base64 extraction, tokenized prose, provider-shaped auth
    # exemption, dictionary-word benign cover), not per-variant
    # patches, per the #sm354k root-cause standard.
    import base64 as _b64

    def enc(text):
        return _b64.b64encode(text.encode()).decode()

    refs = []
    # R42: deep percent with/without a leading letter, every
    # layer count; double unicode escapes producing % then hex;
    # HTML entities no-semicolon / uppercase-X / X-decimal /
    # entity-producing-percent, and mixes of the same pipeline.
    for layers in range(1, 21):
        refs.append("%" + "25" * (layers - 1) + "61ssword-12345678")
        refs.append("%" + "25" * (layers - 1) + "70assword-12345678")
        refs.append("%" + "25" * (layers - 1) + "74oken-abcdefgh")
    refs += [
        r"\u0025\u0036\u0031ssword-12345678",
        r"\\u0025\\u0036\\u0031ssword-12345678",
        r"\\\\u0025\\\\u0036\\\\u0031ssword-12345678",
        r"\x70assword-12345678", r"\\x70assword-12345678",
        r"\u{70}assword-12345678",
        r"\x25\x36\x31ssword-12345678",
        "&#x70assword-12345678", "&#X70assword-12345678",
        "&#X104;unter2-12345678", "&#X104unter2-12345678",
        "&#x104;unter2-12345678", "&#37;61ssword-12345678",
        "&#112assword-12345678", "&#x0070assword-12345678",
        "&#X0070assword-12345678", "&amp;#x70assword-12345678",
        "&#38;#x70assword-12345678", "&#37;2570assword-12345678",
        "%26%23x70%3Bassword-12345678", "&#92;u0070assword-12345678",
        "&#x74oken-12345678", "&#116oken-12345678",
        "&#X116;oken-12345678", "&#x73ecret-12345678",
        "&#115ecret-12345678", "&#x68unter2-12345678",
        "p&#97ssword-12345678", "passwor&#100-12345678",
        "&#x70assword-abcdefgh", "&#37;61ssword-abcdefgh",
        "&amp;#x70assword-abcdefgh",
    ]
    # R43: prefix/suffix/both-side glued base64 at every glue
    # length, separator-split, wrapped, double-encoded, urlsafe
    # and unpadded forms, several credential payloads.
    for payload in ("password=hunter2", "token=hunter2",
                    "secret=hunter2", "hunter2",
                    "password banana", "api_key=abcdefgh"):
        token = enc(payload)
        url = _b64.urlsafe_b64encode(payload.encode()).decode()
        for form in (token, token.rstrip("="), url,
                     url.rstrip("=")):
            refs += [form, "x" + form, "abc" + form,
                     "abcde" + form, "abcdefghij" + form,
                     form + "x", form + "abcde",
                     "abc" + form + "xyz",
                     f"({form})", f"x={form}", f"data:{form}",
                     f"prefix-{form}",
                     form[:8] + "-" + form[8:],
                     form[:8] + "." + form[8:],
                     form[:8] + "_" + form[8:]]
        refs += [enc(token), "x" + enc(token),
                 token.replace("=", "%3D"),
                 "x" + token.replace("=", "%3D"),
                 token.replace("=", "&#61;")]
    # R44: auth0/oauth2 entropy tails at any segment position,
    # glued or separated; descriptive tails stay legit below.
    for provider in ("auth0", "oauth2", "myauth0", "xauth0",
                     "auth0-prod", "oauth2-eu", "auth0-01",
                     "auth0-prod-eu"):
        for tail in ("abcdefgh", "xqzwkjmp", "abcdefg1",
                     "a1b2c3d4"):
            refs.append(f"{provider}-{tail}")
    refs += ["auth0abcdefgh", "oauth2xqzwkjmp",
             "auth0_x9k2Q7", "oauth2-bearer-abcdefgh"]
    # R44 hyphen prose values + glued entropy affixes.
    refs += ["password-banana-ok", "token-banana-ok",
             "secret-zebra-ok", "credential-mango-ok",
             "pinabcdefgh", "pinbanana-12345678"]
    # monkey/pinstripe/secrett/tokenn + separated letter tail
    # moved to the legit set below: R49 (review 6398997246)
    # regraded dictionary-word + separated tail as legit
    # (monkey-abcdefgh named legit), same class for the other
    # three; glued entropy affixes above still reject.
    rows = [_row("fast", 0.5, account_ref=r) for r in refs]
    # R42-R44 in discarded fields, nested included.
    notes = [
        "&#x70assword-12345678", "%25252525252561ssword-12345678",
        "see x" + enc("password=hunter2") + " here",
        "see abcde" + enc("token=hunter2") + " here",
        "auth0-abcdefgh", "auth0-prod-abcdefgh",
    ]
    # R44 prose: dictionary value + trailing word, every
    # value-bearing subject and separator spelling.
    for subject in ("password", "passwd", "passphrase",
                    "passcode", "pwd", "pin", "otp", "token",
                    "secret", "credential", "bearer", "key",
                    "auth", "apikey", "api key", "pass", "cred"):
        for value in ("banana", "zebra", "mango", "dragon",
                      "sunshine", "qwerty"):
            notes.append(f"{subject} {value} ok")
        notes += [f"{subject} is banana ok",
                  f"{subject}: banana ok",
                  f"{subject} - banana ok",
                  f"the {subject} banana ok rotated"]
    notes += ["password banana", "password ab ok",
              "password banana! ok", "password 'banana' ok",
              'password "banana" ok', "p4ssword banana ok",
              "pin number is 1234",
              "password value is banana ok"]
    for note in notes:
        rows.append(_row("fast", 0.5, note=note))
    rows.append(_row("fast", 0.5,
                     extra={"deep": ["x" + enc("secret=hunter2")]}))
    rows.append(_row("fast", 0.5,
                     extra=[{"note": "password banana ok"}]))
    for i in range(0, len(rows), 100):
        out = quota_sync.sync("tenant-a", rows[i:i + 100])
        assert out["synced"] == 0, out
        assert len(out["rejected"]) == len(rows[i:i + 100]), out
    # R45: legit refs accept with zero false blocks: pin
    # dictionary family, descriptive compounds, keyboard layout,
    # typo forms, leet dictionary, provider-shaped auth refs.
    good = []
    for word in ("pinstripe", "pink", "pins", "pinot", "pinup",
                 "pinyin", "pinoy", "ping", "pingpong", "pinhole",
                 "pinhead", "pinky", "pinkish", "pinscher",
                 "pinyon", "pinole", "pinsetter", "pincers",
                 "pinfold", "pineapple", "pinnacle", "pinata",
                 "pinwheel", "pinpoint", "spinach", "pinterest",
                 "opinion", "credentials", "credential",
                 "password-manager", "qwertyuiop", "bearer-token",
                 "secrett", "m0nkey", "c0mpass", "myauth0",
                 "xauth0"):
        good += [word, word + "-12345678", word + "-01"]
    good += [
        "auth0-prod-01", "auth0-tenant-01", "auth0-eu-01",
        "auth0-us-east-01", "auth0-prod-12345678",
        "oauth2-prod-01", "auth0-production", "auth0-12345678",
        "myauth0-12345678", "xauth0-prod-01", "oauth2-eu-west-01",
        "auth0-staging", "auth0-prod-01a", "auth0prod-12345678",
        "password-manager-12345678", "bearer-token-header",
        "bearer-tokens-12345678", "credentials-account-01",
        "credentials12345678", "bearertoken12345678",
        "passwordmanager12345678", "qwertyuiop1",
        "tokenn-12345678", "passwordd-12345678",
        "authh-12345678", "keyy-12345678", "token-abc",
        "secret-sauce", "token-ring", "caf&#233;-12345678",
        "s3.bucket-12345678", "compass-12345678",
        "monkey-12345678", "keyboard-12345678",
        "passiflora-12345678", "production-abcdefgh",
        # Moved from the reject set per R49 (see above).
        "monkey-abcdefgh", "pinstripe-abcdefgh",
        "secrett-abcdefgh", "tokenn-abcdefgh",
    ]
    good_rows = [_row("fast", 0.5, account_ref=g) for g in good]
    for i in range(0, len(good_rows), 100):
        out = quota_sync.sync("tenant-a", good_rows[i:i + 100])
        assert out["synced"] == len(good_rows[i:i + 100]), out
    # R45/R41 legit prose notes accept.
    for note in ("token expired", "password required",
                 "token budget 5000 exceeded",
                 "auth latency p95 improved",
                 "auth memory usage high", "auth network ok",
                 "auth database healthy",
                 "auth throughput doubled",
                 "token latency improved",
                 "secret inventory complete",
                 "password manager", "password policy review",
                 "secret santa gift exchange",
                 "secret sauce recipe", "token ring network",
                 "token refresh scheduled",
                 "password will expire in 30 days",
                 "apikey rotation scheduled",
                 "session timeout 30 minutes",
                 "cookie consent banner", "auth flow improved",
                 "key insight ok", "pass rate improved",
                 "bearer token required",
                 "password length policy 12 chars"):
        out = quota_sync.sync(
            "tenant-a", [_row("fast", 0.5, note=note)])
        assert out["synced"] == 1, (note, out)
    # Read path shares the matcher (R43 asymmetry closed):
    # direct-inserted forms redact instead of echoing, pure
    # base64 included.
    leaked = ["%25252525252561ssword-12345678",
              "&#x70assword-12345678", "&#X104;unter2-12345678",
              enc("password=hunter2"),
              "x" + enc("password=hunter2"),
              "abcde" + enc("password=hunter2"),
              "auth0-abcdefgh", "auth0-prod-abcdefgh",
              "password banana ok"]
    for ref in leaked:
        _insert_raw(ref, 0.5)
    r = client.get("/dispatch/quota", headers=ADMIN)
    assert r.status_code == 200, r.text
    for ref in leaked:
        assert ref not in r.text


def test_b4r46_r50_residuals(client):
    # Review 6398997246 B4-R46..R50 (list 7818773412): every
    # named variant plus generated siblings, legit controls
    # with zero false blocks, read path same matcher. Fixes
    # live in the canonicalization layer: ambiguous entity
    # parses are unconditional pipeline seeds, base64
    # candidates strip every non-alphabet char class, prose
    # matches tokenized subject+value across any filler token,
    # descriptive compounds and credential-derived stems are
    # judged by shape, short PAT prefixes reject at any body.
    import base64 as _b64

    def enc(text):
        return _b64.b64encode(text.encode()).decode()

    refs = [
        # R46: entity short-hex after percent/entity chains.
        "%26%23x70assword-12345678", "%26%23X70assword-12345678",
        "&#37;26%23x70assword-12345678",
        "&#37;26%23X70assword-12345678",
        "&#37;26%23x73ecret-12345678", "%26%23X73ecret-12345678",
        "%2526%2523x70assword-12345678",
        "%252526%252523x70assword-12345678",
        "%26%23x54oken-12345678",
        # R49 bypass: derived/truncated stems, x-glued stems,
        # confusable initial with short tail.
        "passiflora12345678", "tokenistic12345678",
        "passiflor-12345678", "passementer-12345678",
        "secretingx-12345678", "passiflorax-12345678",
        "tokenisticx-12345678", "ŧoken-abc",
        # R50: any PAT prefix body rejects, case-folded.
        "ghp_abcdefg", "ghp_abcd", "GHP_abcdefghij",
        "github_pat_abcd", "GITHUB_PAT_ABCD",
    ]
    # R47: any single-char separator inside base64, generated
    # over separator class x payload x position; encoded
    # separator spellings included.
    for payload in ("hunter2", "password banana",
                    "api_key=abcdefgh"):
        token = enc(payload)
        for sep in ("\\", ",", "'", '"', "<", ")", "`", "!",
                    "@", ",,", "%2C", "&#44;", ";", ":", "|",
                    "~", "^", "*", "(", "]"):
            refs.append(token[:8] + sep + token[8:])
            refs.append(token[:4] + sep + token[4:])
    refs += ["aHVudGVy\\Mg==", "cGFzc3dv,cmQgYmFuYW5h",
             "aHVudGVy%2CMg=="]
    # Sibling matrix beyond the wuse list (Nexus second read,
    # served glm-5p3, 2026-12-18 ET): glued base64 credential
    # payloads (benign-cover must not be defeated by a truncated
    # fragment decode), PAT prefix family, descriptive compound
    # with entropy tail, entity decimal/semicolon forms.
    refs += ["x" + enc("password banana"),
             "abc" + enc("token hunter2"),
             enc("password banana"),
             "ghp_a", "gho_abcd", "ghu_abcd", "ghs_abcd",
             "ghr_abcd", "github_pat_1",
             "key-rotation-a7f3b9c2e1d4f6a8",
             "&#112;assword-9876543210",
             "%26%23x70%3Bassword=hunter2",
             "ŧoken-12345678"]
    rows = [_row("fast", 0.5, account_ref=r) for r in refs]
    # R48: prose filler token must not break subject+value,
    # generated over subjects x fillers x values.
    notes = []
    for subject in ("secret", "password", "token", "api key",
                    "api-key", "credential"):
        for filler in ("value", "thing", "stuff", "item",
                       "data", "field", "code", "is"):
            notes.append(f"{subject} {filler} banana ok")
    notes += ["secret value: banana", "secret value = banana"]
    for note in notes:
        rows.append(_row("fast", 0.5, note=note))
    rows.append(_row("fast", 0.5,
                     extra={"deep": ["%26%23x70assword-12345678"]}))
    for i in range(0, len(rows), 100):
        out = quota_sync.sync("tenant-a", rows[i:i + 100])
        assert out["synced"] == 0, out
        assert len(out["rejected"]) == len(rows[i:i + 100]), out
    # Legit controls: descriptive compounds (R48), dictionary
    # word + separated descriptive/numeric tail (R49), benign
    # base64 prose (R47) accept with zero false blocks.
    good = [
        "key-rotation", "secret-scanning", "password-vault",
        "key-rotation-12345678", "secret-scanning-12345678",
        "password-vault-12345678", "password-policy-12345678",
        "token-budget-12345678", "secret-santa-12345678",
        "passiflora-abcdefgh", "keynote-abcdefgh",
        "monkey-abcdefgh", "piñata-abcdefgh",
        "tɵkenizer-abcdefgh", "pining-12345678",
        "spinoff-12345678",
    ]
    benign_prose = [
        "password manager review", "token budget 5000 exceeded",
        "auth latency improved", "secret santa gift exchange",
    ]
    good += [enc(p) for p in benign_prose]
    good += ["key-rotation-2024", "secret-scanning-101",
             "password-vault-123",
             "x" + enc("password manager review")]
    good_rows = [_row("fast", 0.5, account_ref=g) for g in good]
    for i in range(0, len(good_rows), 100):
        out = quota_sync.sync("tenant-a", good_rows[i:i + 100])
        assert out["synced"] == len(good_rows[i:i + 100]), out
    # R49 descriptive prose notes accept.
    for note in (
            "password - ab is too short",
            "password entropy requirements",
            "token cache hit rate", "auth success rate",
            "token validation latency", "secret version count",
            "auth region failover", "token signing key rotation",
            "secret engine status", "password breach check",
            "token audience claim", "auth issuer url",
            "secret lease duration", "password hashing algorithm",
            "token claims mapping", "secret version 3",
            "secret lease renewed") + tuple(
            enc(p) for p in benign_prose):
        out = quota_sync.sync(
            "tenant-a", [_row("fast", 0.5, note=note)])
        assert out["synced"] == 1, (note, out)
    # Read path: direct-inserted R46/R47/R50 forms redact.
    leaked = ["%26%23x70assword-12345678",
              "aHVudGVy\\Mg==", "ghp_abcd",
              "passiflora12345678"]
    for ref in leaked:
        _insert_raw(ref, 0.5)
    r = client.get("/dispatch/quota", headers=ADMIN)
    assert r.status_code == 200, r.text
    for ref in leaked:
        assert ref not in r.text


def test_b4r51_r57_residuals(client):
    # Review 6407937905 B4-R51..R57 (list 7836276342): every
    # named variant plus generated siblings, legit controls
    # with zero false blocks, read path same matcher. Fixes
    # live in the canonicalization layer: dictionary/stem/
    # morphology cover is judged by separated/glued tail
    # shape, base64 neighborhood (insertion/transposition,
    # -/_ dual alphabet) is judged before benign cover,
    # prose filler/is binding binds any value shape while
    # unbound descriptive phrases pass by structure, and
    # descriptive cover runs across encoded seeds.
    import base64 as _b64

    def enc(text):
        return _b64.b64encode(text.encode()).decode()

    refs = [
        # R51: dictionary segment + separated entropy tail.
        "passiflora-xqzwkjmp", "tokenistic-xqzwkjmp",
        "secretive-kqztvbnm", "tokenize-9f3k2m",
        "passiflora-9f3k2m8x", "monkey-xqzwkjmp",
        "compass-xqzwkjmp", "author-xqzwkjmp",
        "passport-xqzwkjmp", "keynote-xqzwkjmp",
        # R52: base64 insertion/transposition/hyphen-split.
        "cGFzcQ3dvcmQgYmFuYW5h", "cGFzcQQ3dvcmQgYmFuYW5h",
        "cGFzcd3vcmQgYmFuYW5h", "aHVu-dGVy-Mg",
        # R54: descriptive compound weak tail.
        "password-vault-banana",
        # R55: dictionary/weak word + glued digit tail.
        "monkey12345678", "compass12345678",
        "spindle12345678", "spinal12345678",
        "secrecy12345678", "donkey12345678",
        "hunter12345678", "banana12345678",
    ]
    # R51/R55 generated siblings: dictionary word x entropy
    # tail / glued digit tail.
    for word in ("passiflora", "tokenistic", "secretive",
                 "tokenize", "monkey", "compass", "author",
                 "passport", "keynote", "donkey", "turkey",
                 "keyboard", "secretary", "tokenizer",
                 "passion", "spinach", "opinion", "pineapple"):
        for tail in ("xqzwkjmp", "kqztvbnm", "9f3k2m8x",
                     "a1b2c3d4"):
            refs.append(f"{word}-{tail}")
    # passport/author moved to legit morphology formation in
    # R55/R57-R1-R1 (pass+port, auth+or descriptive cores).
    for word in ("monkey", "compass", "spindle", "spinal",
                 "secrecy", "donkey", "hunter", "banana",
                 "mango", "zebra", "dragon", "sunshine",
                 "turkey"):
        refs.append(word + "12345678")
        refs.append(word + "1234")
    # R52 generated siblings: insertion/transposition/split
    # over payloads and positions.
    for payload in ("password banana", "token hunter2",
                    "secret mango", "hunter2"):
        token = enc(payload).rstrip("=")
        for pos in (2, 5, 8):
            if pos < len(token):
                refs.append(token[:pos] + "Q" + token[pos:])
                refs.append(token[:pos] + "QQ" + token[pos:])
                refs.append(token[:pos] + token[pos + 1]
                            + token[pos] + token[pos + 2:])
        refs.append(token[:4] + "-" + token[4:8]
                    + "-" + token[8:])
        refs.append(token[:4] + "_" + token[4:])
    # R54 generated siblings: compound x weak tail.
    for subject, desc in (("password", "vault"),
                          ("key", "rotation"),
                          ("secret", "scanning"),
                          ("token", "budget"),
                          ("password", "manager"),
                          ("secret", "santa")):
        for tail in ("banana", "mango", "zebra", "dragon",
                     "sunshine", "pudding", "garden",
                     "xqzwkjmp"):
            refs.append(f"{subject}-{desc}-{tail}")
    refs += ["&#x70;assword-banana-12345678",
             "&#x74;oken-xqzwkjmp", "keychain-xqzwkjmp",
             "passway-xqzwkjmp"]
    rows = [_row("fast", 0.5, account_ref=r) for r in refs]
    # R53: prose filler/is binding binds any value shape.
    notes = [
        "secret value pudding ok", "secret value garden",
        "secret value jelly", "secret value family",
        "token value lovely", "secret value bucket",
        "password value banner", "secret value kingly",
        "password value wedding", "secret value is garden",
        "password is pudding", "secret value on banana",
        "password value on mango", "pass-word banana ok",
        "pin number is 1234", "password policy is banana",
        "secret notes hunter2",
    ]
    for subject in ("secret", "password", "token",
                    "credential", "api key"):
        for filler in ("value", "code", "word", "thing",
                       "field"):
            for value in ("garden", "jelly", "family",
                          "lovely", "banner", "wedding",
                          "pudding", "banana", "mango"):
                notes.append(f"{subject} {filler} {value}")
                notes.append(f"{subject} {filler} is {value}")
                notes.append(f"{subject} {filler} on {value}")
        for value in ("pudding", "garden", "jelly", "banana"):
            notes.append(f"{subject} is {value}")
    notes += ["pass-word mango ok", "pass word banana ok",
              "api-key banana ok"]
    for note in notes:
        rows.append(_row("fast", 0.5, note=note))
    for i in range(0, len(rows), 100):
        out = quota_sync.sync("tenant-a", rows[i:i + 100])
        assert out["synced"] == 0, out
        assert len(out["rejected"]) == len(rows[i:i + 100]), out
    # Legit controls: sequential/numeric/descriptive tails,
    # morphology compounds, encoded descriptive compounds,
    # benign base64 whole and prose-embedded.
    good = [
        "passiflora-abcdefgh", "monkey-abcdefgh",
        "passiflora-12345678", "key-rotation-secret",
        "&#x70;assword-policy-12345678",
        "%26%23x70assword-policy-12345678",
        "&#x74;oken-budget-12345678",
        "&#115;ecret-scanning-12345678",
        "keychain12345678", "passway-12345678",
        "keydown-12345678", "account12345678",
        "customer12345678", "production12345678",
        "credentials12345678", "bearertoken12345678",
        "see YXV0aCBsYXRlbmN5IGltcHJvdmVk here",
    ]
    for word in ("keychain", "keyboard", "keynote",
                 "keystone", "passway", "keydown", "passage",
                 "keyring", "keypad", "keyhole"):
        good.append(word + "12345678")
        good.append(word + "-12345678")
    for subject, desc in (("password", "vault"),
                          ("key", "rotation"),
                          ("secret", "scanning"),
                          ("token", "budget"),
                          ("password", "manager"),
                          ("secret", "santa")):
        for tail in ("12345678", "report", "schedule",
                     "secret", "note"):
            good.append(f"{subject}-{desc}-{tail}")
    benign_prose = [
        "auth latency improved", "cookie consent banner text",
        "password strength meter", "token budget report ready",
        "secret garden party notes", "key settings page open",
    ]
    good += [enc(p) for p in benign_prose]
    good += ["see " + enc(p) + " here" for p in benign_prose]
    good_rows = [_row("fast", 0.5, account_ref=g) for g in good]
    for i in range(0, len(good_rows), 100):
        out = quota_sync.sync("tenant-a", good_rows[i:i + 100])
        assert out["synced"] == len(good_rows[i:i + 100]), out
    # R56: descriptive prose notes accept by structure.
    for note in (
            "token usage report ready",
            "password reset link sent", "key settings page",
            "auth support ticket",
            "password is expired please reset",
            "auth failed twice today", "auth queue depth",
            "password strength meter",
            "password will expire soon",
            "session timeout is 30 minutes",
            "password length is 12", "token count is 42",
            "token count is 5000", "secret version is 3",
            "auth latency is 120ms",
            "password reset email sent",
            "token audience mismatch",
            "token signing ceremony", "secret garden party",
            "password recipe book",
            "secret scanning on mango",
            "secret notes on pudding",
            "password policy for banana",
            "cookie consent banner text",
            "auth flow diagram ready",
            "token signing ceremony notes",
            "password policy document updated",
            "secret inventory report",
            "key rotation schedule posted",
            "session cookie settings page"):
        out = quota_sync.sync(
            "tenant-a", [_row("fast", 0.5, note=note)])
        assert out["synced"] == 1, (note, out)
    # Read path: direct-inserted R51/R52/R55 forms redact.
    leaked = ["passiflora-xqzwkjmp", "monkey12345678",
              "cGFzcQ3dvcmQgYmFuYW5h", "aHVu-dGVy-Mg",
              "password-vault-banana"]
    for ref in leaked:
        _insert_raw(ref, 0.5)
    r = client.get("/dispatch/quota", headers=ADMIN)
    assert r.status_code == 200, r.text
    for ref in leaked:
        assert ref not in r.text


def test_b4r51_r57_r1_residuals(client):
    # Review 6409314076 R51-R1..R57-R1 + legit baseline:
    # tail/binding/cover judgments are shape-based -- any
    # word segment + entropy/weak/digit tail on every
    # separator and entry path, neighborhood checks on
    # prose-embedded base64 candidates, subject normalization
    # over all separator spellings, morphology cover pierced
    # by weak/entropy tails, metric/state phrases judged
    # whole so trailing values cannot hide. Legit descriptive
    # compounds, sequential/digit tails, session-cookie
    # compounds, and descriptive base64 stay accepted.
    import base64 as _b64

    def enc(text):
        return _b64.b64encode(text.encode()).decode()

    refs = []
    for word in ("ladder", "window", "silver", "bucket",
                 "shadow", "tiger", "passiflora", "monkey"):
        for tail in ("xqzwkjmp", "kqztvbnm", "9f3k2m8x",
                     "a1b2c3d4", "xqzwk", "qwerty"):
            refs.append(f"{word}-{tail}")
    for sep in (" ", "\t", "_", ".", "/", "--", " - "):
        refs.append(f"monkey{sep}xqzwkjmp")
        refs.append(f"ladder{sep}9f3k2m8x")
    for head in ("api-key", "keychain", "keyring", "keyboard",
                 "passage", "passway", "session-cookie",
                 "password-vault"):
        for tail in ("pudding", "garden", "jelly", "family",
                     "bucket", "banner", "wedding", "lovely",
                     "kingly", "banana"):
            refs.append(f"{head}-{tail}")
        refs.append(f"{head}-xqzwkjmp")
    for word in ("monkey", "banana", "ladder", "window",
                 "silver", "mango", "family", "credential"):
        for digits in ("1", "12", "123", "12345678"):
            refs.append(word + digits)
    for word in ("monkey", "banana", "mango", "family",
                 "ladder", "secrecy"):
        for tail in ("9f3k2m8x", "xqzwkjmp", "1234xqzw",
                     "xqzw1234"):
            refs.append(word + tail)
    refs.append("keystone12345678xqzw")
    for payload in ("password banana", "token hunter2",
                    "secret mango"):
        token = enc(payload).rstrip("=")
        mutated = [
            token[:5] + "Q" + token[5:],
            token[:5] + "QQ" + token[5:],
            token[:5] + token[6] + token[5] + token[7:],
        ]
        for form in mutated:
            refs += [form, f"see {form} here", f"x={form}",
                     f"({form})"]
    santa = enc("secret santa gift exchange secret banana")
    refs += [santa, f"see {santa} here"]
    rows = [_row("fast", 0.5, account_ref=r) for r in refs]
    notes = []
    for sep in (" ", "_", ".", "/", "--", "\t", ":"):
        notes.append(f"pass{sep}word garden ok")
        notes.append(f"pass{sep}word window ok")
    for subject in ("pass phrase", "pass code", "api key",
                    "secret key", "access token",
                    "client secret"):
        notes.append(f"{subject} window ok")
        notes.append(f"{subject} garden ok")
    for subject in ("secret", "password", "token"):
        for filler in ("value", "code", "word"):
            for value in ("banana", "window", "garden"):
                notes.append(
                    f"{subject} {filler} {filler} {value}")
    notes += ["secret value\nbanana", "secret\nvalue\nbanana",
              "password\nis\nbanana"]
    notes += [
        "token count is 42 banana",
        "token count is 42 window",
        "token count is 42 xqzwkjmp",
        "password length is 12 banana",
        "password length is 12 window",
        "auth latency is 120ms banana",
        "auth latency is 120ms window",
        "password age is 90 days banana",
        "auth attempts is 3 window",
        "token refresh count is 7 banana",
        "session timeout is 30 minutes window",
        "auth is down window",
        "password was reset window",
        "token was refreshed ladder",
    ]
    token = enc("password banana").rstrip("=")
    mutated = token[:5] + "Q" + token[5:]
    notes += [f"see {mutated} here", f"x={mutated}"]
    rows += [_row("fast", 0.5, note=n) for n in notes]
    for i in range(0, len(rows), 100):
        out = quota_sync.sync("tenant-a", rows[i:i + 100])
        assert out["synced"] == 0, out
        assert len(out["rejected"]) == len(rows[i:i + 100]), out
    good = [
        "monkey-schedule", "monkey-00000000", "monkey-11111111",
        "monkey-12345678", "monkey-abcdefgh", "ladder-schedule",
        "ladder-12345678", "ladder-abcdefgh", "keyboard-qwerty",
        "keyboard-layout", "account12345678",
        "customer12345678", "production12345678",
        "credentials12345678", "bearertoken12345678",
        "passwordmanager12345678", "keychain12345678",
        "tokenizer123", "auth0", "oauth2", "myauth0",
    ]
    for head in ("password-vault", "key-rotation",
                 "secret-scanning", "token-budget",
                 "password-manager", "secret-santa",
                 "auth-settings", "credential-vault",
                 "token-signing", "password-policy",
                 "session-cookie", "keychain",
                 "keyring", "keyboard", "passway", "passage"):
        for tail in ("abcdefgh", "12345678", "report",
                     "schedule", "policy", "settings",
                     "document", "note"):
            good.append(f"{head}-{tail}")
    good += [f"session-cookie-{tail}" for tail in
             ("secret", "token")]
    # api-key descriptive tails only: api-key-secret /
    # 12345678 / abcdefgh are ruled safe-side rejections.
    good += [f"api-key-{tail}" for tail in
             ("report", "schedule", "policy", "settings",
              "document", "note", "rotation")]
    for payload in ("session timeout warning",
                    "password policy document",
                    "secret santa gift exchange",
                    "token budget 5000 exceeded",
                    "auth latency improved"):
        good.append(enc(payload))
        good.append("see " + enc(payload) + " here")
    good.append("x" + enc("password reset instructions"))
    good_rows = [_row("fast", 0.5, account_ref=g) for g in good]
    for i in range(0, len(good_rows), 100):
        out = quota_sync.sync("tenant-a", good_rows[i:i + 100])
        assert out["synced"] == len(good_rows[i:i + 100]), out
    for note in (
            "password age is 90 days", "auth attempts is 3",
            "token refresh count is 7", "auth is down",
            "auth is up", "password was reset",
            "token was refreshed", "token count is 42",
            "password length is 12", "auth latency is 120ms",
            "session timeout is 30 minutes",
            "secret value report", "secret value policy",
            "secret value document", "secret value schedule",
            "secret value note", "secret value settings",
            "secret value value report", "secret garden party",
            "cookie consent banner text",
            "keyboard layout qwerty"):
        out = quota_sync.sync(
            "tenant-a", [_row("fast", 0.5, note=note)])
        assert out["synced"] == 1, (note, out)
    leaked = ["ladder-xqzwkjmp", "monkey123", "api-key-pudding",
              "keychain-banana", mutated]
    for ref in leaked:
        _insert_raw(ref, 0.5)
    r = client.get("/dispatch/quota", headers=ADMIN)
    assert r.status_code == 200, r.text
    for ref in leaked:
        assert ref not in r.text


def test_b4r51_r57_r1_r1_residuals(client):
    # Review 6410271560 R51-R1-R1..R57-R1-R1 + legit baseline:
    # unified normalization-layer pipeline -- tail entropy
    # shape independent of length/vowel placement, bound
    # value-class binding consistent across direct/compound/
    # filler/descriptive-chain/base64 paths, descriptive-tail
    # coverage independent of subject, morphology/descriptive
    # cores judged by word-formation shape at any digit-tail
    # length, metric phrases judged by numeric/unit shape,
    # morphology heads judged by compound formation. Matrix
    # covers every named FAIL variant plus generated sibling
    # sweeps; legit baseline must stay at zero false blocks.
    import base64 as _b64

    def enc(text):
        return _b64.b64encode(text.encode()).decode()

    reject, good = [], []
    notes_reject, notes_good = [], []
    # R51-R1-R1 short/vowel-bearing entropy tails.
    tails = ("xqzw kqzt zxqw 9f3k x9k2 a1b2 3x9k 12xq xq12 "
             "1x2y xqz kqz 9f3 ab1 XQZW xQzW 9F3K xqazw qzwxa "
             "kqzva xqazwk xqzwk xqzwkjmp kqztvbnm 9f3k2m8x "
             "a1b2c3d4 qwerty asdfgh qwe asd zxc jpg xml sql "
             "bc2 xy9 yz1 ba1 cb2 abc123 xyz123 def456 azxqw "
             "qazwsx").split()
    for head in ("monkey ladder table pencil notebook window "
                 "silver bucket shadow tiger passiflora keychain "
                 "keyboard passage keylogger authware tokenizer "
                 "sessioncookie secretary account").split():
        for tail in tails:
            if head == "keyboard" and tail in ("qwerty",
                                               "asdfgh"):
                continue  # keyboard-layout idiom
            reject.append(f"{head}-{tail}")
    for sep in (" ", "\t", "_", ".", "/", "--", " - ", ":"):
        reject.append(f"monkey{sep}xqzw")
        reject.append(f"ladder{sep}xqazw")
    reject += ("monkeyxqzw monkeyxqz monkeyab1 monkey9f3k "
               "ladderxqazw tablekqzt pencilxqz notebook9f3k "
               "bananaxqzw xqzwmonkey xqzmonkey").split()
    for tail in ("abcdefgh abc xyz cat dog usa api web app sky "
                 "fly gym jazz quartz puzzle text next example "
                 "context complex strength schedule 12345678 "
                 "00000000 11111111 css dns vpn tls html http "
                 "rhythm sync myth lynx crypt glyph hymn gypsy "
                 "wax fox six tax").split():
        good.append(f"monkey-{tail}")
    good += ["keyboard-qwerty", "keyboard-layout-qwerty",
             "monkey-18t12"]
    # R52/R53-R1-R1 single-subject bound value class + base64.
    subjects = ("secret password token auth key session cookie "
                "credential bearer apikey pass cred oauth pin "
                "otp pwd").split()
    bound = "window garden recipe santa ring sauce bucket banner".split()
    for subj in subjects:
        for val in bound:
            if (subj, val) in (("secret", "sauce"),
                               ("token", "ring"),
                               ("key", "ring")):
                continue  # established idiom pairs
            reject.append(f"{subj}-{val}")
            notes_reject.append(f"{subj} {val}")
            notes_reject.append(f"{subj} {val} ok")
    for subj in ("secret key", "pass word", "pass phrase",
                 "api key", "access token", "client secret"):
        for val in bound:
            notes_reject.append(f"{subj} {val}")
    for subj in subjects[:8]:
        for filler in ("value", "code", "word"):
            for val in bound:
                notes_reject.append(f"{subj} {filler} {val}")
    reject += ["secret-report-window",
               "password-vault-report-window",
               "key-rotation-report-window",
               "api-key-report-window",
               "session-cookie-report-window",
               "access-token-report-window",
               "secret-key-report-window",
               "ladder-garden", "table-garden", "ladder-mango",
               "table-zebra", "ladder-banana"]
    for payload in ("secret window", "password window",
                    "token window", "secret garden",
                    "secret recipe", "secret santa", "auth ring",
                    "password sauce"):
        token = enc(payload)
        forms = [token, f"see {token} here", f"({token})",
                 f'"{token}"', f"x={token}", f"ref:{token}"]
        mutated = [token[:5] + "Q" + token[5:],
                   token[:5] + "QQ" + token[5:],
                   token[:5] + token[6] + token[5] + token[7:]]
        reject += forms + mutated
        notes_reject.append(f"note {token}")
    good += ["secret-sauce", "token-ring", "key-ring",
             "secret-garden-party", "secret-garden-party-notes",
             "secret-window-report", "password-recipe-book",
             "secret-santa-gift-exchange", "token-ring-network",
             "secret-sauce-recipe", "cookie-consent-banner-text",
             "monkey-window", "shadow-window", "tiger-window",
             "bucket-window", "dragon-window", "monkey-ladder",
             "monkey-table", "ladder-window", "account-window",
             "tokenizer-window", "sessioncookie-window",
             "secretary-window", "authware-window",
             "secret-santa-12345678", "secret-santa-abcdefgh",
             "secret-window-12345678"]
    notes_good += ["secret sauce", "token ring", "key ring",
                   "secret garden party",
                   "secret garden party notes",
                   "secret window report",
                   "password recipe book",
                   "secret santa gift exchange",
                   "token ring network", "secret sauce recipe",
                   "cookie consent banner text"]
    for payload in ("session timeout warning",
                    "password policy document",
                    "secret santa gift exchange",
                    "secret garden party notes",
                    "token budget 5000 exceeded",
                    "auth latency improved", "auth uptime is 99",
                    "secret-key-report", "keylogger schedule"):
        good.append(enc(payload))
        good.append("see " + enc(payload) + " here")
    # R54-R1-R1 descriptive tail, subject-independent.
    heads = (
        "secret-key private-key auth-token session-key "
        "master-key api-key access-token client-secret "
        "session-cookie refresh-token signing-key "
        "encryption-key access-key id-token bearer-token "
        "user-key admin-key service-key account-key tenant-key "
        "project-key client-key server-key host-key device-key "
        "app-key application-key license-key product-key "
        "activation-key recovery-key backup-key public-key "
        "token-key pass-key user-token admin-token "
        "service-token account-token public-token "
        "password-token secret-token cookie-token "
        "session-token key-token api-token api-secret "
        "app-secret user-secret admin-secret service-secret "
        "account-secret public-secret password-secret "
        "token-secret session-secret cookie-secret "
        "bearer-secret credential-secret bearer-cookie "
        "token-cookie secret-cookie password-cookie "
        "credential-cookie api-cookie user-cookie "
        "admin-cookie service-cookie account-cookie "
        "public-cookie user-password admin-password "
        "master-password secret-password client-password "
        "auth-credential session-credential "
        "client-credential user-credential "
        "service-credential api-credential password-vault "
        "secret-scanning key-rotation token-budget "
        "auth-settings credential-vault token-signing "
        "password-policy password-manager secret-santa "
        "keychain keyring keyboard passway passage keylogger "
        "tokenizer sessioncookie secretary account ladder "
        "monkey").split()
    desc = ("report schedule policy settings document note "
            "rotation expiry version audience overview summary "
            "guide manual handbook checklist calendar timeline "
            "dashboard portal console platform system gateway "
            "engine cache backup archive").split()
    for head in heads:
        for tail in desc:
            good.append(f"{head}-{tail}")
        for rest in ("report-12345678", "report-2024",
                     "schedule-note", "note-report",
                     "version-history", "rotation-schedule",
                     "settings-page", "policy-document",
                     "document-version"):
            if rest == "report-12345678" and head in (
                    "secret-key", "private-key", "auth-token",
                    "session-key", "master-key", "api-key",
                    "access-token", "client-secret",
                    "refresh-token",
                    "signing-key", "encryption-key", "access-key",
                    "id-token", "token-key", "pass-key",
                    "password-token", "secret-token",
                    "token-secret"):
                # R54-R1-R1-R1-R1 (r18): two-segment subject
                # plus descriptive chain plus digit final binds.
                reject.append(f"{head}-{rest}")
                continue
            good.append(f"{head}-{rest}")
    for head in ("secret-key private-key auth-token session-key "
                 "master-key api-key access-token client-secret "
                 "session-cookie password-vault key-rotation "
                 "keychain keylogger").split():
        for tail in ("banana window garden recipe santa ring "
                     "sauce bucket banner xqzw xqazw "
                     "report-banana report-window "
                     "report-xqzw").split():
            reject.append(f"{head}-{tail}")
    reject += ["api-key-secret", "api-key-12345678",
               "api-key-abcdefgh", "secret-key-secret",
               "secret-key-12345678", "secret-key-abcdefgh"]
    # R55/R57-R1-R1 morphology/descriptive cores + digit tails.
    cores = (
        "tokenizer sessioncookie secretary secretariat "
        "keylogger keychain keyring keyboard keystone keynote "
        "keypad keyhole keyway passway passage passbook "
        "passport keydown keystore keypair keyfile keycard "
        "keylock keyholder keykeeper keymaker keysmith "
        "keypress keyclick keyswitch keybutton keylight "
        "keypoint keyline keypath keyroad keygate keydoor "
        "keystroke keyframe keyword keyless keyed keywest "
        "latchkey turnkey lowkey keypunch keysight keylog "
        "keylogging authware credence author authority "
        "tokenization authentication authorization "
        "passwordless credentials bearertoken passwordmanager "
        "account customer production manager policy report "
        "schedule document settings dashboard platform "
        "passwordvault credentialvault passwordpolicy "
        "tokenbudget authsettings tokenmanager secretmanager "
        "keymanager sessionmanager cookiemanager "
        "bearermanager").split()
    for core in cores:
        good.append(core)
        for tail in desc + ["12345678", "2024", "01",
                            "abcdefgh"]:
            if core == "credentials" and tail == "abcdefgh":
                continue  # ruled safe-side rejection
            good.append(f"{core}-{tail}")
        for digits in ("1", "12", "123", "1234", "12345678"):
            if core not in ("latchkey", "turnkey", "lowkey"):
                good.append(core + digits)
    for core in ("accountmanager", "usermanager", "systemvault",
                 "encryptionpolicy", "accountschedule"):
        good += [core, core + "-report", core + "-schedule"]
    for head in ("keychain", "keyboard", "passage", "keylogger",
                 "keystore", "passbook", "passport"):
        for tail in bound + ["banana", "xqzw", "xqazw",
                             "xqzwkjmp"]:
            reject.append(f"{head}-{tail}")
    for core in ("monkey compass spindle spinal secrecy donkey "
                 "hunter banana mango zebra dragon sunshine "
                 "turkey ladder table pencil notebook silver "
                 "window garden recipe santa ring sauce banner "
                 "passiflora tokenistic secreting credentialism "
                 "credentialist accountmanager usermanager "
                 "accesstoken clientsecret apikey secretkey "
                 "credential").split():
        # R55-R1-R1-R1-R1 (r18): systemvault/encryptionpolicy
        # descriptive cores keep id shape digit-tailed.
        for digits in ("123", "12345678"):
            reject.append(core + digits)
    reject += ("keybanana keygarden keymonkey keyhunter "
               "keymaster keygen keycode keyvalue-12345678 "
               "keystring-12345678 keytext keyphrase keypayload "
               "keydata keycontent keything keystuff keyitem "
               "keyfield-12345678 keyentry secretbanana "
               "secretgarden tokenbanana passwordbanana "
               "authorpass-12345678 monkeykey-12345678 "
               "passabcdefg pinbanana acctpassword-12345678 "
               "mytoken-12345678 xpasswordx-12345678 "
               "mykey-12345678 xpassx-12345678 "
               "userpass-12345678 dbpass-12345678 "
               "xauthx-12345678 keya-12345678 "
               "passw-12345678").split()
    # R56-R1-R1 metric phrases by numeric/unit shape.
    notes_good += [
        "auth uptime is 99", "password age is 90 days",
        "auth attempts is 3", "token refresh count is 7",
        "auth uptime is 99 percent", "secret uptime is 99",
        "token uptime is 99", "auth downtime is 5",
        "token throughput is 100", "secret inventory is 3",
        "password entropy is 80", "auth capacity is 90 percent",
        "token utilization is 75%",
        "session duration is 30 minutes",
        "auth error rate is 2 percent",
        "token success rate is 99",
        "password failure count is 3",
        "auth average latency is 120ms",
        "secret key rotation interval is 90 days",
        "auth uptime 99 percent", "token count 42",
        "secret version 3", "password age 90 days",
        "token count is 42", "password length is 12",
        "auth latency is 120ms",
        "session timeout is 30 minutes", "auth is down",
        "auth is up", "password was reset",
        "token was refreshed", "auth uptime is 99.9 percent"]
    notes_reject += [
        "auth uptime is 99 banana", "auth uptime is 99 window",
        "token count is 42 banana", "token count is 42 window",
        "token count is 42 xqzwkjmp",
        "password length is 12 banana",
        "password length is 12 window",
        "auth latency is 120ms banana",
        "auth latency is 120ms window",
        "password age is 90 days banana",
        "auth attempts is 3 window",
        "token refresh count is 7 banana",
        "session timeout is 30 minutes window",
        "auth is down window", "password was reset window",
        "token was refreshed ladder", "pin number is 1234",
        "auth uptime is banana", "password length is banana",
        "secret report is banana", "secret window is 99"]
    # Full generated matrix on the shared matcher (the same
    # predicate drives sync write and read redaction), plus
    # sync-path batches over a stride sample of every family
    # and every note, so stored-ref and note entry paths are
    # exercised without turning the matrix into a DB-load
    # test (9k synced rows dominated suite time).
    for value in reject + notes_reject:
        assert quota_sync._secret_shaped_value(value), value
    for value in good + notes_good:
        assert not quota_sync._secret_shaped_value(value), value
    rows = [_row("fast", 0.5, account_ref=r)
            for r in reject[::10]]
    rows += [_row("fast", 0.5, note=n) for n in notes_reject]
    for i in range(0, len(rows), 100):
        out = quota_sync.sync("tenant-a", rows[i:i + 100])
        assert out["synced"] == 0, out
        assert len(out["rejected"]) == len(rows[i:i + 100]), out
    good_rows = [_row("fast", 0.5, account_ref=g)
                 for g in good[::10]]
    for i in range(0, len(good_rows), 100):
        out = quota_sync.sync("tenant-a", good_rows[i:i + 100])
        assert out["synced"] == len(good_rows[i:i + 100]), out
    for note in notes_good:
        out = quota_sync.sync(
            "tenant-a", [_row("fast", 0.5, note=note)])
        assert out["synced"] == 1, (note, out)
    mutated = enc("password window")
    mutated = mutated[:5] + "Q" + mutated[5:]
    leaked = ["monkey-xqzw", "ladder-xqazw", "secret-window",
              enc("secret window"), "api-key-banana",
              "keychain-banana", "keylogger-banana", mutated]
    for ref in leaked:
        _insert_raw(ref, 0.5)
    r = client.get("/dispatch/quota", headers=ADMIN)
    assert r.status_code == 200, r.text
    for ref in leaked:
        assert f'"{ref}"' not in r.text


def test_b4r51_r57_r1_r1_r1_residuals(client):
    # Review 6413263569 R51-R1-R1-R1..R57-R1-R1-R1 + legit
    # baseline: entropy tail by cluster density / rare load /
    # keyboard diagonal, book-family bound value on every
    # path, descriptive tail by document/infrastructure/
    # version form, container binary formation at every stem
    # length, metric phrase by numeric form with credential
    # number as material, glued weak/bound/material binary
    # judged like the separated form, benign base64 by
    # decoded text, person-name refs. Matrix covers every
    # named FAIL variant plus generated sibling sweeps;
    # legit baseline must stay at zero false blocks.
    import base64 as _b64

    def enc(text):
        return _b64.b64encode(text.encode()).decode()

    reject, good = [], []
    # R51 entropy tails: vowelless clusters, vowel-bearing
    # rare tails, mixed short tails, keyboard diagonals.
    tails = ("bcdfg cdfgh stprw fghkl bcdf cdfg stpr strxa "
             "strxi xanadux zaxqan ca1 mo1 us1 ca12 mo12 rfv "
             "tgb yhn ikm plo qaz wsx ujm olp blorxa").split()
    for head in ("monkey ladder table pencil notebook bucket "
                 "shadow tiger").split():
        for tail in tails:
            reject.append(f"{head}-{tail}")
    good += [f"monkey-{t}" for t in (
        "quiz jinx zzz red dew was sad oil zigzag jigsaw "
        "quartz puzzle jazz html http css dns vpn tls").split()]
    good.append("the quick brown fox jumps over the lazy dog")
    # R52 book-family bound value, every path; ordinary
    # sentence trails and document-book phrases stay legit.
    books = ("notebook sketchbook cookbook phonebook guestbook "
             "scrapbook yearbook storybook songbook hymnbook "
             "addressbook checkbook casebook daybook comicbook "
             "coloringbook picturebook rulebook passbook "
             "textbook").split()
    for subj in "secret password token auth".split():
        for book in books:
            reject.append(f"{subj}-{book}")
            reject.append(f"{subj} {book}")
            reject.append(enc(f"{subj} {book}"))
    reject += ["secret window abcdefgh", "secret window 12345678",
               "secret-key-notebook-report", "password notebook ok"]
    good += [
        "the secret garden is a book",
        "password recipe book club",
        "secret santa gift exchange on friday",
        "the secret garden party was lovely",
        "password manager comparison chart",
        "secret garden party on friday",
        "secret santa exchange on monday",
        "password recipe book on friday",
        "secret garden party was fun",
        "the secret garden is a movie",
        "password manager comparison guide",
        "secret-window-abcdefgh", "secret-window-12345678"]
    for book in ("handbook guidebook runbook playbook logbook "
                 "workbook").split():
        good.append(f"secret-{book}")
        good.append(f"secret {book}")
    # R54 descriptive tails and version/status tails.
    desc = ("appendix chapter paragraph preface prologue "
            "epilogue addendum errata corrigendum annex exhibit "
            "brief digest dossier almanac gazette compendium "
            "pamphlet webserver mailserver fileserver "
            "printserver nameserver loadbalancer datacenter "
            "section footnote glossary").split()
    for head in ("secret-key api-key auth-token "
                 "session-key").split():
        for tail in desc:
            good.append(f"{head}-{tail}")
    good += ["secret-key-report-v2", "secret-key-report-final",
             "secret-key-report-draft", "secret-key-report-rc1",
             "cookie-consent-v2", "auth-flow-v2",
             "password-policy-v3", "secret-key-report-2026",
             "secret-key-report-q1", "secret-key-report-q4"]
    # R54-R1-R1-R1-R1 (r18): descriptive chain after a
    # two-segment subject plus digit/sequential/concrete
    # final binds; version final stays descriptive.
    reject += ["secret-key-report-12345678",
               "secret-key-report-abcdefgh",
               "secret-key-report-compass"]
    # R55 container binary formation and short id cores.
    containers = ("locker cabinet drawer hook rack shelf bin "
                  "box case pouch wallet purse bag sack tote "
                  "crate cart wagon sled bike boat ship plane "
                  "train truck bus van car").split()
    for stem in "key pass auth cred pin otp".split():
        for cont in containers:
            good.append(f"{stem}-{cont}-schedule")
            good.append(f"{stem}-{cont}-12345678")
            good.append(f"{stem}{cont}12345678")
    good += ("tokenstore secretstore sessionstore cookiestore "
             "bearerstore oauthstore passwordcabinet "
             "tokencabinet secretcabinet sessioncabinet "
             "cookiecabinet bearercabinet credentialcabinet "
             "oauthcabinet apikeycabinet pwdvault pwdstore "
             "pwdlocker pwdcabinet-schedule uid12345678 "
             "sid12345678 ref12345678 ace12345678 gid12345678 "
             "pid12345678 keychain keystore key-locker "
             "token-store secret-cabinet").split()
    # R56 metric phrases; credential number is material.
    for subj in "auth token secret password".split():
        for metric in ("width weight wavelength volume recall "
                       "mass height breadth amplitude altitude "
                       "dimension diameter").split():
            good.append(f"{subj} {metric} is 99")
    for subj in ("token secret auth key session cookie bearer "
                 "oauth cred credential pin otp password").split():
        reject.append(f"{subj} number is 42")
    reject += ["token-number-42", "secret-key-number-42"]
    good += ["account number is 42", "ticket number is 42",
             "pin uptime is 99"]
    # R57 glued weak/bound/material binary, separated form
    # judged the same; descriptive glued cores stay legit.
    for core in ("keychain keyring keyboard keystone keypad "
                 "keystore keyvault keylocker tokenizer "
                 "sessioncookie secretary passwordmanager "
                 "bearertoken account manager policy").split():
        for suffix in "banana mango window garden".split():
            reject.append(core + suffix)
    reject += ("keychainbanana keyringmango keyboardwindow "
               "keystonezebra keypadhunter keystorerecipe "
               "keystoresanta keystorering keystoresauce "
               "keystorebucket keystorebanner keyvaultring "
               "keylockerring tokenizerbanana "
               "sessioncookiebanana secretarybanana "
               "passwordmanagerbanana bearertokenbanana "
               "accountbanana managerbanana policybanana "
               "keycred-schedule authcred passcred sessioncred "
               "accountcred managercred tokenizerwindow "
               "accountwindow secretwindow monkeywindow "
               "ladderwindow").split()
    good += ("tokenizer-report account-report manager-report "
             "policy-report keychain-report").split()
    # Legit baseline: benign base64 by decoded text and
    # person-name refs; non-blocking rulings unchanged.
    for payload in ("meeting moved to friday afternoon",
                    "the deployment finished without errors",
                    "please find the document attached"):
        good.append(enc(payload))
    good += ["2026-12-18T16:21:00.013700+00:00",
             "2026-12-18T16:21:00.150700+00:00",
             "2026-12-18T16:21:00.835700+00:00",
             "2026-12-18T11:21:00-05:00"]
    good += ("user-john-doe user-john-smith customer-john-doe "
             "agent-john-doe user-jane-doe customer-mary-smith "
             "agent-john-jones monkey-12345678").split()
    good += ["secret sauce", "token ring", "key ring",
             "handbook", "guidebook", "runbook", "playbook",
             "logbook", "workbook"]
    reject.append("session-abc123")
    reject = list(dict.fromkeys(reject))
    good = list(dict.fromkeys(good))
    for value in reject:
        assert quota_sync._secret_shaped_value(value), value
    for value in good:
        assert not quota_sync._secret_shaped_value(value), value
    rows = [_row("fast", 0.5, account_ref=r)
            for r in reject[::10]]
    for i in range(0, len(rows), 100):
        out = quota_sync.sync("tenant-a", rows[i:i + 100])
        assert out["synced"] == 0, out
        assert len(out["rejected"]) == len(rows[i:i + 100]), out
    good_rows = [_row("fast", 0.5, account_ref=g)
                 for g in good[::10]]
    for i in range(0, len(good_rows), 100):
        out = quota_sync.sync("tenant-a", good_rows[i:i + 100])
        assert out["synced"] == len(good_rows[i:i + 100]), out
    leaked = ["monkey-bcdfg", "secret-notebook",
              enc("secret notebook"), "keychainbanana",
              "token number is 42"]
    for ref in leaked:
        _insert_raw(ref, 0.5)
    r = client.get("/dispatch/quota", headers=ADMIN)
    assert r.status_code == 200, r.text
    for ref in leaked:
        assert f'"{ref}"' not in r.text


def test_b4r51_r57_r1_r1_r1_r1_residuals(client):
    # Review 6414613782 R51-R1-R1-R1-R1..R57-R1-R1-R1-R1 +
    # BASE-R1: keyboard walks by physical adjacency splice,
    # bound-concrete single entry (compass/book), descriptive
    # tail by document/infrastructure/version form, container
    # and descriptive-core formation, compound credential
    # number, glued/separated/digit second element one
    # decision, ordinary sentence shape. Matrix covers every
    # named FAIL variant plus generated siblings; legit
    # baseline must stay at zero false blocks.
    import base64 as _b64

    def enc(text):
        return _b64.b64encode(text.encode()).decode()

    reject, good = [], []
    # R51 entropy tail: column/diagonal walks, multi-column
    # splices, digit-first mixed short tails; pronounceable
    # rare-letter words stay word shape.
    for tail in ("edc lkj wsxedc plmokn okmplm njmikm bhnyhn "
                 "1do 1re qaz wsx rfv tgb yhn ikm plo ujm olp "
                 "qazwsx edcrfv 2do 9re do1 re1").split():
        reject.append(f"monkey-{tail}")
    good += [f"monkey-{t}" for t in (
        "xerox zebra quixote jukebox oxidize quiz jinx jazz "
        "quartz puzzle abc xyz was sad oil red dew 1st 2nd "
        "3rd 4th").split()]
    # R52 bound-concrete single entry: compass binds on every
    # path like window/garden/book; book compound plus digit
    # tail binds; mutated base64 binding decodes to a bound
    # final token and binds.
    for subj in "secret password token auth key".split():
        reject += [f"{subj}-compass", f"{subj} value compass",
                   f"{subj} report compass",
                   f"{subj} value value compass",
                   f"{subj}-compass-12345678",
                   f"{subj}-compass-report"]
    reject.append("secret window compass")
    books = ("notebook sketchbook cookbook phonebook guestbook "
             "scrapbook yearbook storybook songbook hymnbook "
             "addressbook checkbook casebook daybook comicbook "
             "coloringbook picturebook rulebook passbook "
             "textbook").split()
    for subj in "secret password token auth".split():
        for book in books:
            reject.append(f"{subj}-{book}-12345678")
            reject.append(f"{subj}-{book}")
    for payload in ("secret compass", "secret window",
                    "password compass", "secret notebook",
                    "secret value compass", "token compass"):
        token = enc(payload)
        reject.append(token)
        reject.append(token[1] + token[0] + token[2:])
        reject.append(token[:1] + "Q" + token[1:])
        reject.append(token[:5] + "Q" + token[5:])
    good += ["secret-window-12345678", "secret-window-report",
             "secret-notebook-party", "secret-garden-party",
             "compass-report", "compass-schedule"]
    # R54 descriptive tail: document-book, document-part,
    # infrastructure compound, version shape unified; a
    # descriptive chain after a two-segment subject plus
    # digit/sequential/concrete final binds.
    for subj in "secret password token auth".split():
        for tail in ("yearbook scrapbook textbook sketchbook "
                     "cookbook phonebook guestbook colophon "
                     "frontmatter backmatter marginalia addenda "
                     "corrigenda dbserver 2025 2026 2027 q1 "
                     "q4 v2 rc1").split():
            good.append(f"{subj}-key-{tail}")
        for tail in "q1 q4 2025 2027 v2 rc1".split():
            good.append(f"{subj}-key-report-{tail}")
    reject += ["secret-key-report-compass",
               "secret-key-report-12345678",
               "secret-key-report-abcdefgh",
               "api-key-report-12345678",
               "secret-key-schedule-42",
               "secret-key-report-ladder",
               "secret-key-notebook", "secret-yearbook"]
    good += ["password-vault-12345678", "key-rotation-12345678",
             "secret-scanning-report-12345678"]
    # R55 descriptive core and container formation at every
    # digit length; person-role and weak/concrete stems stay
    # credential shape.
    for core in ("accountschedule systemvault encryptionpolicy "
                 "signingpolicy backuppolicy accountpolicy "
                 "systempolicy accountreport").split():
        good.append(core)
        for digits in ("1", "12", "123", "1234", "12345678",
                       "12345678901"):
            good.append(core + digits)
    for cont in ("satchel knapsack backpack briefcase suitcase "
                 "toolbox lunchbox icebox mailbox inbox outbox "
                 "hamper trunk chest coffer strongbox duffel "
                 "handbag totebag canister").split():
        for stem in "key pass auth".split():
            good.append(f"{stem}{cont}-schedule")
            good.append(f"{stem}{cont}-12345678")
    reject += ["accountmanager12345678", "monkeyreport12345678",
               "ladderreport12345678"]
    # R56 credential number: compound credential subjects bind
    # like single subjects; non-credential subjects stay prose.
    reject += ["master key number is 42",
               "private key number is 42",
               "session key number is 42",
               "secret key number is 42",
               "api key number is 42",
               "access token number is 42",
               "token number is 42", "pin number is 1234"]
    good += ["account number is 42", "ticket number is 42",
             "page number is 42", "room number is 42",
             "pin uptime is 99", "auth latency is 120ms"]
    # R57 second element one decision: compound core plus
    # weak/bound/material second binds glued, separated, and
    # digit-tailed; descriptive second stays formation
    # digit-tailed; ordinary short-stem seconds stay formation.
    for core in ("keychain keyboard keyring keystone keystore "
                 "tokenizer sessioncookie passwordmanager "
                 "account manager policy").split():
        for suffix in ("ladder table cred pin otp auth pass "
                       "pwd banana window compass").split():
            reject.append(core + suffix)
            reject.append(core + suffix + "12345678")
            if suffix not in ("banana", "window", "compass"):
                reject.append(f"{core}-{suffix}")
    for core in ("keychain tokenizer sessioncookie "
                 "passwordmanager account").split():
        good.append(core + "vault12345678")
        good.append(core + "vault")
    good += (("keyapple passapple authapple credapple pinapple "
              "otpapple authword credword pinword otpword "
              "keyword keyladder keytable").split())
    for value in ("keyapple passapple authapple credapple "
                  "pinapple otpapple authword credword "
                  "pinword otpword").split():
        good.append(value + "-schedule")
        good.append(value + "-12345678")
    # BASE legit baseline: ordinary sentence shape and benign
    # base64 by decoded text.
    good += ["jack amazed a few girls by dropping the antique "
             "snake vase",
             "the quick brown fox jumps over the lazy dog",
             "the snake is here", "a snake in the garden",
             "secret sauce", "token ring", "key ring",
             "monkey-12345678", "keyword"]
    for payload in ("meeting moved to friday afternoon",
                    "session timeout warning",
                    "password policy document",
                    "password manager review"):
        good.append(enc(payload))
    reject.append("session-abc123")
    reject = list(dict.fromkeys(reject))
    good = list(dict.fromkeys(good))
    for value in reject:
        assert quota_sync._secret_shaped_value(value), value
    for value in good:
        assert not quota_sync._secret_shaped_value(value), value
    rows = [_row("fast", 0.5, account_ref=r)
            for r in reject[::10]]
    for i in range(0, len(rows), 100):
        out = quota_sync.sync("tenant-a", rows[i:i + 100])
        assert out["synced"] == 0, out
        assert len(out["rejected"]) == len(rows[i:i + 100]), out
    good_rows = [_row("fast", 0.5, account_ref=g)
                 for g in good[::10]]
    for i in range(0, len(good_rows), 100):
        out = quota_sync.sync("tenant-a", good_rows[i:i + 100])
        assert out["synced"] == len(good_rows[i:i + 100]), out
    leaked = ["monkey-edc", "secret-compass",
              enc("secret compass"), "keychainladder",
              "master key number is 42"]
    for ref in leaked:
        _insert_raw(ref, 0.5)
    r = client.get("/dispatch/quota", headers=ADMIN)
    assert r.status_code == 200, r.text
    for ref in leaked:
        assert f'"{ref}"' not in r.text
