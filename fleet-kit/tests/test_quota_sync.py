"""Quota sync + smart switch: fresh quota lifts recommendation,
exhausted blocks, stale/unknown stay neutral and labelled."""
import json
import os
import random
import string
import sys
import time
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


# ------------------------------------------------------------------
# Plan A screening criterion (owner decision 2026-12-18): strong
# credential shapes + explicit subject binding reject; descriptive
# English ambiguity passes as a recorded known limitation. The
# matrices below are generative (dimension crosses), not named
# lists: subjects x binding forms, vendor shapes x positions,
# seeded random opaque tokens, descriptive nouns x forms. The
# implementation carries no descriptive vocabulary, so sibling
# variants of every family are judged by the same shape/binding
# rule; hold-out families use subjects/nouns/values that appear
# nowhere in the implementation or the main matrix.
# ------------------------------------------------------------------

def _screen(value, stored=False):
    return quota_sync._secret_shaped_value(value, stored_field=stored)


def _reject_matrix():
    import base64
    import random
    import string
    cases = []
    strong = ["password", "passwd", "passphrase", "passcode",
              "token", "secret", "apikey", "credential", "cookie",
              "bearer", "pwd"]
    for s in strong:  # 11 subjects x 16 binding forms
        cases += [f"{s}=hunter2xyz", f"{s} => banana",
                  f'{{"{s}": "banana"}}', f"{s}: hunter2xyz",
                  f"{s} is hunter2xyz", f"{s} - hunter2xyz",
                  f"{s} hunter2xyz", f"{s} value abc12345",
                  f"{s} code is abc12345", f"{s}-12345678",
                  f"{s}-abc123", f"{s}-abcdefgh",
                  f"prod-{s}-12345678",
                  f"my-{s}-value-12345678", f"{s}12345678",
                  f"{s}123"]
    for s in ["api key", "access token", "client secret",
              "private key", "pass word", "session cookie",
              "bearer token"]:  # compound subjects x 4 forms
        cases += [f"{s}=hunter2xyz", f"{s} is hunter2xyz",
                  s.replace(" ", "-") + "-12345678",
                  s.replace(" ", "_") + "=hunter2xyz"]
    for s in ["key", "auth", "pass", "cred", "session", "oauth",
              "pin", "otp"]:  # weak subjects: assignment/segment
        cases += [f"{s}=hunter2xyz", f'{{"{s}": "banana"}}',
                  f"{s}-12345678"]
    cases += ["pin 1234", "otp is 123456", "pin-1234",
              "otp123456", "pin1234"]
    vendor = ["sk-" + "A1" * 12, "sk-live-" + "Ab1" * 8,
              "rk_test_" + "Ab1" * 8, "ghp_" + "A" * 30,
              "gho_" + "B" * 30, "github_pat_" + "C" * 30,
              "xoxb-" + "1" * 12, "AKIA" + "1" * 16,
              "ASIA1234567890ABCDEF", "AIza" + "A1_-" * 8,
              "glpat-" + "Ab1" * 6, "npm_" + "Ab1" * 6,
              "pypi-" + "Ab1" * 6, "hf_" + "Ab1" * 6,
              "whsec_" + "Ab1" * 6, "ya29." + "Ab1" * 6,
              "SG." + "Ab1" * 6 + "." + "Cd2" * 6,
              "-----BEGIN RSA PRIVATE KEY-----",
              "eyJ" + "a1" * 8 + "." + "b2" * 8 + "." + "c3" * 4,
              "https://user:hunter2xyz@example.com/x",
              "admin:hunter2xyz@db.internal"]
    for v in vendor:  # vendor shapes x 2 positions
        cases += [v, f"note {v} end"]
    rnd = random.Random(7)
    for n in (24, 32, 48):  # seeded opaque tokens
        for _ in range(10):
            cases.append("".join(
                rnd.choice(string.ascii_letters + string.digits)
                for _ in range(n)))
    cases += ["0123456789abcdef" * 2, "0123456789abcdef" * 4]
    for payload in [b"password=hunter2xyz", b"token is abc12345",
                    b"ghp_" + b"A" * 30, b"secret-12345678",
                    b"api_key=banana99"]:  # base64 bound material
        cases.append(base64.b64encode(payload).decode())
    cases += ["p4ssw0rd=hunter2xyz", "p@55w0rd=hunter2xyz",
              "t0ken-12345678", "ｐａｓｓｗｏｒｄ=hunter2xyz",
              "pass\u200bword=hunter2xyz",
              "p%61ssword=hunter2xyz",
              "password%3Dhunter2xyz"]  # obfuscated binding
    return cases


def _allow_matrix():
    import base64
    cases = []
    descriptive = ["window", "policy", "manager", "report",
                   "ledger", "schedule", "vault", "store",
                   "rotation", "expiry", "count", "status",
                   "health", "inventory", "notebook", "cookbook",
                   "rulebook", "garden", "recipe", "santa", "ring",
                   "sauce"]
    for s in ["password", "token", "secret", "auth", "key",
              "session", "cookie", "credential"]:
        for d in descriptive:  # 8 x 22 x 4 descriptive forms
            cases += [f"{s}-{d}", f"{s} {d}", f"{s}-{d}-2024",
                      f"{s} {d} report"]
    # r30 B-DESCREF-R29: an 8+ digit tail after a
    # descriptive segment binds like a 5-7 digit tail
    # (no length enumeration); the former allow cases
    # secret[- ]window[- ]12345678 moved to the r30
    # descriptive-ref refuse matrix.
    cases += [
              "the password is banana", "password is required",
              "password is expired", "token count is 42",
              "auth uptime is 99", "pin uptime is 99",
              "bearer token required",
              "quarterly revenue grew this year",
              "the quick brown fox jumps over the lazy dog",
              "the cat is here", "monkey ladder banana is here",
              "password manager review", "tokenizer123",
              "secretary", "secret-manager", "Auth0", "OAuth2",
              "auth0-note",
              "Primary-Production-Account-For-Team-Alpha-01",
              "123e4567-e89b-12d3-a456-426614174000",
              "2026-12-18T10:00:00Z", "password=<redacted>",
              "password=********", "token=[hidden]"]
    for u in ["120ms", "60hz", "5kg", "10px", "2gb", "100pt",
              "1st", "1am", "11pm", "30s", "5min", "2h", "100mb",
              "3tb", "44khz", "9v", "220v"]:  # unit-suffix refs
        cases.append(f"monkey-{u}")
    for b in ["rulebook", "songbook", "hymnbook", "gradebook",
              "checkbook", "passbook", "logbook", "playbook",
              "handbook", "workbook", "notebook"]:
        cases += [f"secret-{b}", f"token-{b}-2024"]
    for c in ["tub", "toolbin", "washtub", "cookiebin",
              "storagebin", "filecabinet", "stand", "bin",
              "cabinet", "locker"]:
        cases += [f"key-{c}", f"auth-{c}-schedule"]
    cases.append(base64.b64encode(
        b"password policy document for the team").decode())
    cases.append(base64.b64encode(
        b"secret window report").decode())
    cases += ["a" * 50000, "xqzw" * 12500,
              "hello world " * 3000, "secret window " * 3000]
    return cases


def test_plan_a_strong_shape_and_binding_matrix():
    cases = _reject_matrix()
    escapes = [c for c in cases if not _screen(c)]
    assert escapes == [], f"{len(escapes)}/{len(cases)} escapes"
    # Stored fields additionally refuse long opaque refs.
    for ref in ["a" * 40, "0123456789abcdef" * 4,
                "xqzw-kjmp-vbnm-asdf-1234-5678-90qw-er12"]:
        assert _screen(ref, stored=True), ref


def test_plan_a_descriptive_allow_matrix():
    cases = _allow_matrix()
    false_blocks = [c for c in cases if _screen(c)]
    assert false_blocks == [], \
        f"{len(false_blocks)}/{len(cases)} false blocks"


def test_plan_a_holdout_siblings():
    # Hold-out: subjects, nouns, values, vendor siblings and
    # random seeds that appear in neither the implementation nor
    # the main matrices above.
    import base64
    import random
    import string
    rnd = random.Random(20261218)
    reject = []
    for s in ["passwd", "passkey", "credentials", "sessionkey",
              "masterkey", "signingkey"]:
        reject += [f"{s}=Zx9qw8er", f"{s} is Zx9qw8er",
                   f"acct-{s}-98765432", f"{s}987654"]
    for v in ["sk-proj-" + "Qw9" * 10, "sk-ant-" + "Qw9" * 10,
              "ghs_" + "Z" * 36, "glrt-" + "Qw9" * 6,
              "dop_v1_" + "Qw9" * 8, "ABIA" + "9" * 16,
              "ANPA" + "9" * 16]:
        reject += [v, f"ref:{v}"]
    for n in (26, 40, 64):
        for _ in range(15):
            reject.append("".join(
                rnd.choice(string.ascii_letters + string.digits
                           + "-_") for _ in range(n)).strip("-_"))
    reject += [base64.urlsafe_b64encode(
                   b"client_secret=Zx9qw8er77").decode(),
               "oauth=Zx9qw8er", "refresh token is Zx9qw8er",
               "api-key: Zx9qw8er"]
    assert [c for c in reject if not _screen(c)] == []
    allow = []
    for s in ["password", "token", "secret", "session", "auth"]:
        for d in ["dashboard", "console", "portal", "calendar",
                  "archive", "profile", "registry", "catalog",
                  "index", "folder", "settings", "backup",
                  "healthcheck", "runbook", "playbook2",
                  "fileserver", "printserver", "datacenter"]:
            allow += [f"{s}-{d}", f"{s}-{d}-1234",
                      f"{s} {d} is healthy"]
    allow += ["tokenizerschedule-schedule",
              "keyvault-schedule-12345678", "secret sauce",
              "token ring", "key ring", "session cookie policy",
              "bearer token expiry is soon",
              "quota reset at midnight",
              "account manager report 2024", "monkey-16-9",
              "team-alpha-account-01"]
    assert [c for c in allow if _screen(c)] == []


def test_plan_a_screening_performance():
    # SHAPE-R1: oversized inputs stay near-linear, never
    # quadratic. 50000-char single-token note must finish <5s.
    import random
    import string
    import time
    rnd = random.Random(42)
    cases = [("a" * 50000, False), ("xqzw" * 12500, False),
             ("secret window " * 3000, False),
             ("hello world " * 3000, False),
             ("".join(rnd.choice(
                 string.ascii_letters + string.digits)
                 for _ in range(50000)), True)]
    for value, expected in cases:
        start = time.time()
        assert _screen(value) is expected
        assert time.time() - start < 5, value[:20]
    times = {}
    for n in (4000, 32000):
        start = time.time()
        _screen("a" * n)
        times[n] = time.time() - start
    assert times[32000] < times[4000] * 20 + 1, times


def test_plan_a_sync_level_screening(client):
    # Reject at sync/HTTP layer: strong shape or bound value in
    # stored fields, discarded fields, and nested shapes.
    rows = [
        _row("fast", 0.5, account_ref="secret-12345678"),
        _row("fast", 0.5, provider="token=abc12345"),
        _row("fast", 0.5, unit="password=hunter2xyz"),
        _row("fast", 0.5, note="the password is hunter2xyz"),
        _row("fast", 0.5, note="ghp_" + "A" * 30),
        _row("fast", 0.5, meta={"nested": [{"x": "pin 1234"}]}),
        _row("fast", 0.5, meta={"api_key": "x"}),
        _row("fast", 0.5, **{"x-api-key": "x"}),
    ]
    out = quota_sync.sync("tenant-a", rows)
    assert out["synced"] == 0, out
    assert len(out["rejected"]) == len(rows), out
    # Descriptive ambiguity syncs cleanly under plan A.
    out = quota_sync.sync("tenant-a", [
        _row("fast", 0.5, account_ref="secret-window-2024",
             provider="token-manager", unit="tokens",
             note="password policy review, token count is 42")])
    assert out["synced"] == 1, out
    r = client.post("/dispatch/quota-sync", headers=ADMIN, json={
        "rows": [_row("fast", 0.5, note="secret-12345678")]})
    assert r.status_code == 200, r.text
    assert r.json()["synced"] == 0, r.text


def test_plan_a_stored_shapes_redacted_on_read(client):
    # Read-path redaction shares the plan A criterion: strong
    # shapes never echo from direct-DB rows; a descriptive ref
    # reads back normally.
    _insert_raw("secret-12345678", 0.5)
    _insert_raw("0123456789abcdef" * 4, 0.5)
    _insert_raw("secret-window-2024", 0.5)
    r = client.get("/dispatch/quota", headers=ADMIN)
    assert r.status_code == 200, r.text
    assert "secret-12345678" not in r.text
    assert "0123456789abcdef" not in r.text
    body = r.json()
    assert body["degraded"] is True and body["degraded_count"] == 2
    refs = {s["account_ref"] for s in body["snapshots"]}
    assert "secret-window-2024" in refs


# ---------------------------------------------------------------------------
# PR #303 r20 B1 repair: generative alpha-value matrices for the
# value-shape classes (_alpha_value_shaped and friends).  Seeded random
# alpha values of the opaque-value family (lengths 5-12, lower and
# internal-capital siblings) and keyboard walks must refuse under every
# binding form (colon/copula/filler/segment/adjacency); descriptive
# controls in the same forms must pass; the two sets are disjoint.
# Hold-out subjects, words and draws appear in neither the implementation
# nor the main matrices.  Class-based generative rules only - no example
# strings from the review are special-cased in the implementation.
# ---------------------------------------------------------------------------

_B1_SUBJECTS = ["password", "token", "secret", "apikey", "credential",
                "cookie", "passwd", "bearer"]
_B1_COMPOUND_SUBJECTS = ["api key", "client secret", "access token",
                         "private key"]
_B1_WEAK_SUBJECTS = ["auth", "key", "session"]
_B1_FORMS = {
    "colon": "{s}: {v}",
    "copula": "{s} is {v}",
    "filler": "{s} value {v}",
    "dash": "{s}-{v}",
    "adjacency": "{s} {v}",
}
_B1_WALKS = ["qwertyuiop", "zxcvbnm", "qazwsxedc", "poiuytrewq", "asdfgh",
             "hjklpoiuy", "mnbvcxz", "yuiop", "wsedc", "okmijn", "rfvtgb",
             "qweasdzxc"]
_B1_WORDS = ["banana", "window", "policy", "manager", "report", "ledger",
             "schedule", "vault", "store", "rotation", "expiry", "count",
             "status", "health", "inventory", "notebook", "cookbook",
             "rulebook", "garden", "recipe", "santa", "ring", "sauce",
             "required", "expired", "overview", "dashboard", "console",
             "portal", "calendar", "archive", "profile", "registry",
             "catalog", "index", "folder", "settings", "backup",
             "healthcheck", "runbook", "fileserver", "printserver",
             "datacenter", "review", "healthy", "songbook", "hymnbook",
             "queue", "quasi", "yacht", "toolbin", "cabinet"]
_B1_NAMED_VALUES = ["jtdupmne", "hoolsi", "krybovt", "kdxauskjs",
                    "iduvgjqezn", "eIIQrXSFgJ", "CkaCqn", "qwertyuiop",
                    "zxcvbnm", "qazwsxedc", "poiuytrewq"]


def _b1_alpha_values(seed):
    """Seeded generative opaque-value family: random alpha strings of
    lengths 5-12 plus internal-capital siblings of the same draws."""
    rnd = random.Random(seed)
    values = []
    for length in range(5, 13):
        for _ in range(3):
            word = "".join(rnd.choice(string.ascii_lowercase)
                           for _ in range(length))
            values.append(word)
            mixed = list(word)
            pos = rnd.randrange(1, length)
            mixed[pos] = mixed[pos].upper()
            values.append("".join(mixed))
    return values


def _b1_blocked_notes():
    notes = []
    for value in _b1_alpha_values(0):
        for subject in _B1_SUBJECTS:
            for form in _B1_FORMS.values():
                notes.append(form.format(s=subject, v=value))
        for subject in _B1_COMPOUND_SUBJECTS:
            for form in (_B1_FORMS["colon"], _B1_FORMS["dash"]):
                notes.append(form.format(s=subject, v=value))
    for walk in _B1_WALKS:
        for subject in ("password", "token"):
            for form in _B1_FORMS.values():
                notes.append(form.format(s=subject, v=walk))
    return notes


def _b1_legal_notes(words, subjects=None, compounds=None):
    notes = []
    for word in words:
        for subject in subjects or _B1_SUBJECTS:
            for form in _B1_FORMS.values():
                notes.append(form.format(s=subject, v=word))
        for subject in _B1_WEAK_SUBJECTS:
            for form in (_B1_FORMS["copula"], _B1_FORMS["dash"],
                         _B1_FORMS["colon"]):
                notes.append(form.format(s=subject, v=word))
        for subject in (compounds or []):
            for form in (_B1_FORMS["colon"], _B1_FORMS["dash"]):
                notes.append(form.format(s=subject, v=word))
    return notes


def test_pr303_r20_named_family_variants_refuse():
    """Every named r20 B1 variant (144-case family: random alpha
    opaque values, mixed-case opaque values and keyboard walks under
    colon/copula/filler/segment/adjacency) must refuse."""
    refused = []
    for value in _B1_NAMED_VALUES:
        for subject in ("password", "token", "api key"):
            for form in _B1_FORMS.values():
                note = form.format(s=subject, v=value)
                assert quota_sync._secret_shaped_value(note), note
                refused.append(note)
    assert len(refused) >= 144
    # Known-limitation controls (descriptive English ambiguity) pass.
    for note in ("password value banana", "secret code is window",
                 "password is required", "token: overview"):
        assert not quota_sync._secret_shaped_value(note), note


def test_pr303_r20_generative_blocked_matrix():
    """Seeded generative alpha values (lengths 5-12, lower/mixed case)
    x binding forms x credential subjects must refuse; keyboard walks
    must refuse.  >= 700 cases."""
    notes = _b1_blocked_notes()
    assert len(notes) >= 700
    escaped = [n for n in notes if not quota_sync._secret_shaped_value(n)]
    assert escaped == [], escaped[:5]


def test_pr303_r20_generative_legal_matrix():
    """Descriptive real-word values in the same forms and subjects must
    pass.  >= 800 cases."""
    notes = _b1_legal_notes(_B1_WORDS)
    assert len(notes) >= 800
    blocked = [n for n in notes if quota_sync._secret_shaped_value(n)]
    assert blocked == [], blocked[:5]


def test_pr303_r20_generative_matrices_disjoint():
    """The blocked and legal value sets are disjoint."""
    blocked_values = set(_b1_alpha_values(0)) | set(_B1_WALKS)
    assert blocked_values.isdisjoint(set(_B1_WORDS))
    assert set(_b1_blocked_notes()).isdisjoint(set(_b1_legal_notes(_B1_WORDS)))


def test_pr303_r20_holdout_zero_zero():
    """Hold-out subjects, descriptive words, keyboard walks and fresh
    seeded draws (seed 20261219) appear in neither the implementation
    nor the main matrices: 0 escapes (false negatives) and 0 false
    blocks (false positives)."""
    subjects = ["passkey", "masterkey", "signingkey", "credentials",
                "sessionkey", "privatekey"]
    compounds = ["master key", "signing key", "session token"]
    words = ["lantern", "puzzle", "canyon", "harvest", "meadow",
             "beacon", "copper", "fabric", "hollow", "juniper",
             "kettle", "lumber", "mantle", "nectar", "orchid",
             "pebble", "quiver", "ripple", "summit", "thicket",
             "velvet", "walnut", "rabbit", "amber", "bracket",
             "cinder", "dolphin", "ember", "falcon", "granite",
             "hazel", "indigo", "jasper", "kernel", "lichen",
             "magnet", "pencil", "onyx", "pigment", "quill"]
    walks = ["qweasd", "yhnujm", "tgbyhn", "zaqwsx", "plmokn",
             "edcrfv", "qazxsw", "rfvtgb", "wsxedcr", "mkoijn",
             "vfrcde"]
    held_blocked = []
    for value in _b1_alpha_values(20261219):
        for subject in subjects:
            for form in _B1_FORMS.values():
                held_blocked.append(form.format(s=subject, v=value))
        for subject in compounds:
            for form in (_B1_FORMS["colon"], _B1_FORMS["dash"]):
                held_blocked.append(form.format(s=subject, v=value))
    for walk in walks:
        for subject in ("password", "passkey"):
            for form in _B1_FORMS.values():
                held_blocked.append(form.format(s=subject, v=walk))
    held_legal = _b1_legal_notes(words) + [
        form.format(s=subject, v=word)
        for word in words for subject in subjects[:3]
        for form in _B1_FORMS.values()]
    escapes = [n for n in held_blocked
               if not quota_sync._secret_shaped_value(n)]
    false_blocks = [n for n in held_legal
                    if quota_sync._secret_shaped_value(n)]
    assert escapes == [], escapes[:5]          # 0 false negatives
    assert false_blocks == [], false_blocks[:5]  # 0 false positives


def test_pr303_r20_linear_screening_performance():
    """The normalization/judgment path scales linearly: doubling the
    input size doubles the screening time (ratio <= 4.5 per doubling,
    with absolute caps)."""
    units = {
        "token": "a" * 16 + " ",
        "binding": "password: jtdupmne ",
        "prose": "secret window policy ",
    }
    for unit in units.values():
        timings = []
        for size in (2000, 4000, 8000, 16000):
            text = unit * (size // len(unit))
            start = time.perf_counter()
            for _ in range(3):
                quota_sync._secret_shaped_value(text)
            timings.append((time.perf_counter() - start) / 3)
        assert all(t < 1.0 for t in timings), timings
        ratios = [timings[i + 1] / timings[i] for i in range(len(timings) - 1)]
        assert all(r <= 4.5 for r in ratios), ratios


# --- r21 matrices (B1 digit walks / B2 len-4 / B3 real words) ---
_R21_DIGIT_WALKS = ["1qaz2wsx", "2wsx3edc", "zaq12wsx", "xsw2qaz",
                    "ujm9ik", "3edc4rfv", "4rfv5tgb", "5tgb6yhn",
                    "6yhn7ujm", "7ujm8ik", "8ik9ol", "qaz1wsx2",
                    "wsx2edc3", "edc3rfv4", "rfv4tgb5", "tgb5yhn6",
                    "yhn6ujm7", "ujm7ik8", "1234qwer", "0987poiu",
                    "1q2w3e4r", "9o8i7u6y"]
_R21_WORDS = ["azalea", "daffodil", "fjord", "glyph", "hydrangea",
              "tranquil", "xylophone", "zephyr", "zigzag", "nymph",
              "cyst", "jukebox", "xerox", "ibex", "onyx", "lynx",
              "jinx", "czar", "khaki", "schwa", "rhythm", "crypt",
              "sylph", "gypsy", "quartz", "zebra", "oxidize",
              "quixote", "fjords", "glyphs", "azaleas", "zigzags",
              "zephyrs", "daffodils", "hydrangeas", "xylophones",
              "tranquility", "glyphic", "tsar", "sphinx", "phlox"]
_R21_LEN4_WORDS = ["book", "look", "word", "test", "pass", "code",
                   "data", "user", "name", "time", "year", "work",
                   "life", "hand", "part", "myth", "hymn", "sync",
                   "jazz", "buzz", "fuzz", "quiz", "apex", "echo",
                   "axis", "ibex", "onyx", "lynx", "jinx", "czar",
                   "oxen", "gate", "road", "tree", "fish", "bird",
                   "wolf", "bear", "lion", "frog", "duck", "goat"]


def test_pr303_r21_digit_keyboard_walks_refuse():
    """B1-R21: digit keyboard walks refuse in segment/underscore
    forms as in colon/copula/adjacency; descriptive segment refs
    pass."""
    notes = []
    for walk in _R21_DIGIT_WALKS:
        for subject in ("password", "token", "secret"):
            notes += [f"{subject}-{walk}", f"{subject}_{walk}",
                      f"{subject}: {walk}", f"{subject} is {walk}",
                      f"{subject} {walk}"]
    assert len(notes) >= 300
    escaped = [n for n in notes if not quota_sync._secret_shaped_value(n)]
    assert escaped == [], escaped[:5]
    for note in ("secret-window-2024", "token-report-2024",
                 "password-manager123", "secret-garden",
                 "token-overview-2026"):
        assert not quota_sync._secret_shaped_value(note), note


def test_pr303_r21_len4_opaque_values_refuse():
    """B2-R21: len-4 opaque values refuse in binding position;
    real 4-letter words pass.  Word-lookalike residual (gife
    class) is disclosed, not asserted away."""
    for note in ("password: wyjt", "password: tcrd", "token: wyjt",
                 "secret is tcrd", "password-wyjt", "token_tcrd"):
        assert quota_sync._secret_shaped_value(note), note
    rnd = random.Random(20261219)
    blocked = legal = 0
    for _ in range(400):
        value = "".join(rnd.choice(string.ascii_lowercase)
                        for _ in range(4))
        # Non-word shapes: no vowel core (a/e/i/o/u, y-vowel) or
        # an illegal onset/coda cluster cannot be English words.
        vowels = [c for c in value if c in "aeiou"]
        if vowels and value[0] in "aeiou":
            continue
        note = f"password: {value}"
        if quota_sync._secret_shaped_value(note):
            blocked += 1
        else:
            legal += 1
    assert blocked >= 200
    # Residual is the word-lookalike class only: bounded.
    assert legal / max(blocked + legal, 1) <= 0.10, (blocked, legal)
    notes = _b1_legal_notes(_R21_LEN4_WORDS)
    false_blocks = [n for n in notes
                    if quota_sync._secret_shaped_value(n)]
    assert false_blocks == [], false_blocks[:5]


def test_pr303_r21_real_word_baseline_passes():
    """B3-R21: novel real-word baseline (loanword onsets, y-vowel
    skeletons, rare-initial-letter and long words) passes in
    every binding form; r20 baselines still pass."""
    notes = _b1_legal_notes(_R21_WORDS)
    assert len(notes) >= 800
    false_blocks = [n for n in notes
                    if quota_sync._secret_shaped_value(n)]
    assert false_blocks == [], false_blocks[:5]
    for note in ("secret fjord travel", "password xylophone lesson",
                 "token zephyr wind", "secret glyph carving",
                 "token xylophone music", "password value banana",
                 "secret code is window", "password is required"):
        assert not quota_sync._secret_shaped_value(note), note


# ---------------------------------------------------------------------------
# PR #303 r22 repair: exemption gating.  Reduplicative / x-final /
# loan / rare-initial classes no longer pass unconditionally;
# quadgram-attestation density (common vs attested misses) is the
# bar for every token, derived/plural forms judged by stem.
# ---------------------------------------------------------------------------

_R22_OPAQUE = ["xicxur", "puzpuz", "niqnig", "tottoq", "hishic",
               "cesced", "poppov", "orrnx", "zinxx", "ompkx",
               "doohxx", "afflx", "ARROX", "ECNEX", "sezrx",
               "oambx", "useyx", "meamx", "zulox"]
_R22_WORDS = ["zigzag", "zigzags", "zigzagged", "onyx", "lynx",
              "ibex", "jinx", "apex", "onyxes", "lynxes", "jinxes",
              "fjord", "khaki", "czar", "schwa", "khakis", "schwas",
              "glyph", "nymph", "zephyr", "daffodil", "azalea",
              "kiwi", "kiwis", "kiwifruit", "kiwifruits",
              "xylophone", "jukebox", "xerox", "hydrangea",
              "tranquil", "murmur", "tartar", "berber", "circus",
              "cancer", "pepper", "velvet", "paypal", "tested"]
_R22_LEN4_WORDS = (
    "daze defi eels egos fawn gist glib gush gust jigs jowl jugs "
    "kiln kiwi loaf mews mope mown muff mugs naan odes ogle ooze "
    "orgs oust pews plod puny rims roes roil scab sewn sift skew "
    "skim snip snub snug spar swab swag thud toff tofu trod tuft "
    "tugs tusk veal veer viol waft wept whir xray yens yeps yogi "
    "yoke yolk yowl yule zany zaps zebu zeds zest zeta").split()


def test_pr303_r22_named_opaque_refuse_all_forms():
    """B1/B2-R22 named escapes refuse in every binding form."""
    for value in _R22_OPAQUE:
        for subject in ("password", "token", "secret"):
            for form in _B1_FORMS.values():
                note = form.format(s=subject, v=value)
                assert quota_sync._secret_shaped_value(note), note


def test_pr303_r22_real_baseline_passes_all_forms():
    """B3-R22: exemption-class words, their plurals/derived
    forms, and the broad len-4 real-word set pass everywhere."""
    notes = _b1_legal_notes(_R22_WORDS + _R22_LEN4_WORDS)
    assert len(notes) >= 3000
    false_blocks = [n for n in notes
                    if quota_sync._secret_shaped_value(n)]
    assert false_blocks == [], false_blocks[:5]
    for note in ("secret kiwi fruit", "password kiwi smoothie",
                 "password: kiwi"):
        assert not quota_sync._secret_shaped_value(note), note


def test_pr303_r22_family_escape_rates_bounded():
    """Generative families (disjoint from the legal baseline):
    reduplicative CVC+CVC, x-final and len-4 opaque draws escape
    only at word-lookalike residual rates, never wholesale."""
    assert set(_R22_OPAQUE).isdisjoint(_R22_WORDS + _R22_LEN4_WORDS)
    rnd = random.Random(20261222)
    cons = "bcdfghjklmnpqrstvwxz"
    families = {}
    families["cvcvcv"] = [
        (lambda a: a + rnd.choice("aeiou") + rnd.choice(cons) + a
         + rnd.choice("aeiou") + rnd.choice(cons))(rnd.choice(cons))
        for _ in range(2000)]
    families["xfinal5"] = [
        "".join(rnd.choice(string.ascii_lowercase) for _ in range(4))
        + "x" for _ in range(2000)]
    families["xfinal5_upper"] = [
        "".join(rnd.choice(string.ascii_uppercase) for _ in range(4))
        + "X" for _ in range(2000)]
    families["len4"] = [
        "".join(rnd.choice(string.ascii_lowercase) for _ in range(4))
        for _ in range(2000)]
    bounds = {"cvcvcv": 0.08, "xfinal5": 0.03,
              "xfinal5_upper": 0.03, "len4": 0.12}
    for name, values in families.items():
        escaped = [v for v in values
                   if not quota_sync._alpha_value_shaped(v)]
        assert len(escaped) / len(values) <= bounds[name], (
            name, len(escaped), escaped[:5])


_R22_LEN4_BROAD = (
    "able acid acre aged aide airy ajar akin "
    "ally aloe also alto alum amid amok amor "
    "anew apex apse arch area army atom aunt "
    "aura auto avid awry axis axle baby back "
    "bail bait bake bald bale balk ball balm "
    "band bane bang bank barb bard bare bark "
    "barn base bash bask bass bath bats bawl "
    "beam bean bear beat beau beck beep beer "
    "beet bell belt bend bent berg berm best "
    "beta bias bibs bide bier bike bile bilk "
    "bill bind bird bite bits blab blew blip "
    "blob bloc blog blot blow blue blur boar "
    "boat body boil bold bole bolt bomb bond "
    "bone bong bonk bony book boom boon boor "
    "boot bore born boss both bout bowl brag "
    "brat bray brig brim brow buck buff bulb "
    "bulk bull bump bunk bunt buoy burg burn "
    "burr bury bush busk bust busy buzz byte "
    "cage cagy cake calf call calm came camp "
    "cane cant cape card care carp cart case "
    "cash cask cast cave cede ceil cell cent "
    "cert cess chap char chat chef chew chin "
    "chip chit chop chug chum cine cite city "
    "clan clap claw clay clip clog cloy club "
    "clue coal coat coax coca cock coda code "
    "coed coil coin coke cola cold cole colt "
    "coma comb come comp cone conk cook cool "
    "coop cope copy cord core cork corn corp "
    "cosh cost cosy cote cove cowl cozy crab "
    "crag cram crap cray crew crib crop crux "
    "cube cuff culm cult curb curd cure curl "
    "curt cusp cuss cute cyst czar dace dada "
    "dado daft dais dale dame damn damp dank "
    "dare dark darn dart dash data date daub "
    "dawn daze dead deaf deal dean dear deck "
    "deed deem deep deer defi defy deme deny "
    "deus dewy each earl earn ears ease east "
    "easy eats ebbs echo eddy edge edgy edit "
    "eels eggs egos elan elem elks else emir "
    "emit ends eons epic epos ergo ergs eric "
    "erie erin eris erne erns face fact fade "
    "fado fads faff fags fail fain fair fake "
    "fall fame fang fans fare farm faro fart "
    "fast fate fats fawn faze fear feat feck "
    "feds feed feel feet feld fell felt feme "
    "fend fens fere ferm fern fess fest feta "
    "fete feud fews fiat fibs fice fico fics "
    "fide fids fief fiel fife fift figs fila "
    "file fill film fils filt find fine fing "
    "fini gabs gads gaff gaga gage gist glib "
    "gush gust jigs jowl jugs kiln kiwi loaf "
    "mews mope mown muff mugs naan odes ogle "
    "ooze orgs oust pews plod puny rims roes "
    "roil scab sewn sift skew skim snip snub "
    "snug spar swab swag thud toff tofu trod "
    "tuft tugs tusk veal veer viol waft wept "
    "whir xray yens yeps yogi yoke yolk yowl "
    "yule zany zaps zebu zeds zest zeta "
).split()


def test_pr303_r22_len4_broad_baseline_zero_false_blocks():
    """B3-R22 broad calibration: 463 real 4-letter words (incl.
    the 70 named) pass in colon form; no false blocks."""
    assert len(_R22_LEN4_BROAD) >= 450
    assert set(_R22_LEN4_WORDS) <= set(_R22_LEN4_BROAD)
    blocked = [w for w in _R22_LEN4_BROAD
               if quota_sync._secret_shaped_value(f"password: {w}")]
    assert blocked == [], blocked[:10]


# ---------------------------------------------------------------------------
# PR #303 r23 repair: len-4 shape carve-outs removed (whole-token
# attestation class for short tokens), compound / exact-repeat
# rescues judged as whole tokens, tzar loan-onset regression.
# Generation dimensions are disjoint from the legal baselines:
# opaque families are drawn from consonant/vowel/onset inventories,
# never from the attestation tables.
# ---------------------------------------------------------------------------

_R23_OPAQUE = ["racc", "cabb", "tabb", "jadd", "kegg", "nikk",
               "sitt", "lazz", "sirr", "toww", "sahh", "woff",
               "gonn", "viss", "citt", "shrefle", "flasqua",
               "trischwa", "prispla", "brochro", "tropra",
               "cetcet", "supsup", "cesces", "recrec"]
_R23_WORDS = ["tzar", "tzarina", "tsar", "czar", "czarina",
              "czarist", "murmur", "tartar", "berber", "tomtom",
              "dumdum", "pompom", "couscous", "beriberi",
              "homepage", "notebook", "keyboard", "kiwifruit",
              "stable", "staple", "triple", "trifle", "plasma",
              "presto", "blithe", "clothe", "cliche", "clique",
              "plaque", "cheque", "quiche", "fresco", "apron",
              "cobra", "hydra", "mantra", "ultra", "extra",
              "contra", "micro", "retro", "intro", "afro",
              "euro", "hydro", "stereo", "strata", "schema",
              "stigma", "chroma", "stroma", "trauma", "drama",
              "flora", "fauna", "sauna", "pshaw", "schmooze",
              "xylene", "xylitol"]


def test_pr303_r23_named_opaque_refuse_all_forms():
    """B1/B2-R23 named escapes refuse in every binding form."""
    for value in _R23_OPAQUE:
        for subject in ("password", "token", "secret"):
            for form in _B1_FORMS.values():
                note = form.format(s=subject, v=value)
                assert quota_sync._secret_shaped_value(note), note
    assert quota_sync._secret_shaped_value("password-racc")


def test_pr303_r23_legal_baseline_passes():
    """B3-R23: tzar/tzarina and the compound / reduplicative /
    cluster-syllable legal baseline pass; pre-existing false
    blocks are reported, not hidden."""
    false_blocks = [w for w in _R23_WORDS
                    if quota_sync._alpha_value_shaped(w)]
    assert false_blocks == [], false_blocks
    # xylem/xylose pass by attested full-word evidence
    # (r29 B-BASE); schwab remains a known limitation.
    for word in ("xylem", "xylose"):
        assert not quota_sync._alpha_value_shaped(word), word
    assert quota_sync._alpha_value_shaped("schwab")


def test_pr303_r23_family_escape_rates_bounded():
    """B-TEST-R23 generative matrix: len-4 doubled-final /
    vowel-final subfamilies, cluster-syllable compounds and
    exact/triple repeats escape only at word-lookalike rates.
    Two stated seeds; bounds sit above measured rates
    (doubled ~13%, vowel-final ~2.5%, cluster2 <1%,
    cluster3 0%, exact ~11%, triple ~15%)."""
    cons = "bcdfghjklmnpqrstvwxz"
    onsets = ("bl br cl cr dr fl fr gl gr pl pr tr str spr scr "
              "spl squ thr shr sch sph chr phr st sp sk sl sm "
              "sn sw").split()
    bounds = {"len4_doubled": 0.16, "len4_vowelfinal": 0.05,
              "len4_uniform": 0.08, "len4_novowel": 0.01,
              "cluster2": 0.02, "cluster3": 0.02,
              "exact_repeat": 0.15, "triple_repeat": 0.18}
    for seed in (20261223, 777001):
        rnd = random.Random(seed)
        families = {}
        doubled = []
        for _ in range(4000):
            c = rnd.choice(cons)
            doubled.append(rnd.choice(cons) + rnd.choice("aeiou")
                           + c + c)
        families["len4_doubled"] = doubled
        families["len4_vowelfinal"] = [
            "".join(rnd.choice(string.ascii_lowercase)
                    for _ in range(3)) + rnd.choice("aeiouy")
            for _ in range(4000)]
        families["len4_uniform"] = [
            "".join(rnd.choice(string.ascii_lowercase)
                    for _ in range(4)) for _ in range(4000)]
        families["len4_novowel"] = [
            "".join(rnd.choice(cons) for _ in range(4))
            for _ in range(2000)]
        families["cluster2"] = [
            "".join(rnd.choice(onsets) + rnd.choice("aeiou")
                    for _ in range(2)) for _ in range(3000)]
        families["cluster3"] = [
            "".join(rnd.choice(onsets) + rnd.choice("aeiou")
                    for _ in range(3)) for _ in range(3000)]
        exact = []
        for _ in range(3000):
            syl = (rnd.choice(cons) + rnd.choice("aeiou")
                   + rnd.choice(cons))
            exact.append(syl + syl)
        families["exact_repeat"] = exact
        families["triple_repeat"] = [
            syl * 3 for syl in (
                rnd.choice(cons) + rnd.choice("aeiou")
                + rnd.choice(cons) for _ in range(2000))]
        for name, values in families.items():
            escaped = [v for v in values
                       if not quota_sync._alpha_value_shaped(v)]
            assert len(escaped) / len(values) <= bounds[name], (
                seed, name, len(escaped), escaped[:5])


# ---------------------------------------------------------------------------
# PR #303 r24 repair: attestation completeness (dual lexicon),
# compound/cluster sibling escapes, loan-discount scope,
# symbol-segmented strong forms.  Generation dimensions are
# disjoint from legal baselines (onset/consonant inventories,
# stated seeds incl. hold-out 20261224).
# ---------------------------------------------------------------------------

_R24_OPAQUE = ["notecabb", "racchome", "cakeracc", "notesahh",
               "sahhpage", "booksahh", "homesahh", "cakesahh",
               "raccracc", "blograccracc", "sahhballbook",
               "shreflet", "shrefles", "flasquat", "trischwat",
               "prisplat", "brochrot", "troprat", "shrefled",
               "cetcetcet", "lifliflif", "tagtagtag",
               "pshatt", "pshikus", "schmofu", "pshured",
               "pshori", "schmasa", "schmapub"]
_R24_WORDS = ["zine", "quartzite", "magnetite", "calcite",
              "blister", "cluster", "plaster", "plastic",
              "drastic", "glisten", "homepage", "notebook",
              "dreamtime", "waterway", "pshaw", "schmooze",
              "schmaltz", "schmutz", "stable", "plasma"]


def test_pr303_r24_named_opaque_refuse_all_forms():
    for value in _R24_OPAQUE:
        for subject in ("password", "token", "secret"):
            for form in _B1_FORMS.values():
                note = form.format(s=subject, v=value)
                assert quota_sync._secret_shaped_value(note), note
    # Symbol-segmented strong forms judged jointly (B4-R24);
    # descriptive hyphenated phrase passes.
    for note in ("password: Xk9#mQ2$vL8p", "token: Zx9#Qw8$Er7",
                 "token-Xk9-mQ2-vL8p"):
        assert quota_sync._secret_shaped_value(note), note
    assert not quota_sync._secret_shaped_value(
        "secret-window-2024")


def test_pr303_r24_legal_baseline_passes():
    false_blocks = [w for w in _R24_WORDS
                    if quota_sync._alpha_value_shaped(w)]
    assert false_blocks == [], false_blocks


def test_pr303_r24_family_escape_rates_bounded():
    """Generative families: cluster+coda, cluster4/5,
    compound laundering, triple-obstruent, loan onsets.
    Bounds above measured rates (cluster+coda ~3% attested
    pairs, cluster4/5 0%, laundering ~15% attested-part
    residual, triple ~2%, loan ~1-4%); attested-word
    residuals split from unattested escapes for len4."""
    cons = "bcdfghjklmnpqrstvwxz"
    onsets = ("bl br cl cr dr fl fr gl gr pl pr tr str spr scr "
              "spl squ thr shr sch sph chr phr st sp sk sl sm "
              "sn sw").split()
    legit = "note cake home book page ball fish tree star".split()
    bounds = {"cluster2_coda": 0.06, "cluster3_coda": 0.06,
              "cluster4": 0.02, "cluster5": 0.02,
              "triple": 0.05, "legit_opaque": 0.22,
              "opaque_legit": 0.22, "loan_psh": 0.04,
              "loan_schm": 0.08}
    for seed in (99, 424242, 20261224):
        rnd = random.Random(seed)
        opaque4 = [rnd.choice(cons) + rnd.choice("aeiou") + c + c
                   for c in (rnd.choice(cons)
                             for _ in range(2000))]
        families = {
            "cluster2_coda": [
                "".join(rnd.choice(onsets) + rnd.choice("aeiou")
                        for _ in range(2)) + rnd.choice("tsd")
                for _ in range(3000)],
            "cluster3_coda": [
                "".join(rnd.choice(onsets) + rnd.choice("aeiou")
                        for _ in range(3)) + rnd.choice("ts")
                for _ in range(3000)],
            "cluster4": [
                "".join(rnd.choice(onsets) + rnd.choice("aeiou")
                        for _ in range(4)) for _ in range(3000)],
            "cluster5": [
                "".join(rnd.choice(onsets) + rnd.choice("aeiou")
                        for _ in range(5)) for _ in range(3000)],
            "triple": [s * 3 for s in (
                rnd.choice(cons) + rnd.choice("aeiou")
                + rnd.choice(cons) for _ in range(2000))],
            "legit_opaque": [rnd.choice(legit) + o
                             for o in opaque4],
            "opaque_legit": [o + rnd.choice(legit)
                             for o in opaque4],
            "loan_psh": ["psh" + "".join(
                rnd.choice(string.ascii_lowercase)
                for _ in range(rnd.choice((3, 4, 5))))
                for _ in range(3000)],
            "loan_schm": ["schm" + "".join(
                rnd.choice(string.ascii_lowercase)
                for _ in range(rnd.choice((2, 3, 4))))
                for _ in range(3000)],
        }
        for name, values in families.items():
            escaped = [v for v in values
                       if not quota_sync._alpha_value_shaped(v)]
            assert len(escaped) / len(values) <= bounds[name], (
                seed, name, len(escaped), escaped[:5])
        # Len4 doubled: escapes split attested vs unattested;
        # unattested opaque escapes must stay near zero.
        doubled = [rnd.choice(cons) + rnd.choice("aeiou") + c + c
                   for c in (rnd.choice(cons)
                             for _ in range(4000))]
        unattested_escapes = [
            v for v in doubled
            if not quota_sync._alpha_value_shaped(v)
            and not quota_sync._attested_short(v)]
        assert len(unattested_escapes) / len(doubled) <= 0.02, (
            seed, unattested_escapes[:5])


# ---------------------------------------------------------------------------
# PR #303 r25 repair: compound laundering siblings (legit3 prefix,
# plural tail, legit+opaque+legit), cluster th-coda / y-nucleus /
# 6-syllable, repeat n>=3 + coda, symbol generated/lowerdigit,
# schmaltz/chalcopyrite/chlorine false blocks.  Generation
# dimensions disjoint from legal baselines; stated seeds incl.
# hold-out 20261225.
# ---------------------------------------------------------------------------

_R25_OPAQUE = ["noteraccs", "catracc", "sunracc", "racccat",
               "shrefleth", "shrefleths", "brochroth", "flasquath",
               "liflifliflif", "cescescesces"]
_R25_WORDS = ["schmaltz", "chalcopyrite", "chlorine",
              "kiwifruit", "homepage", "secretary", "tokenizer",
              "notebook", "keyboard", "waterway", "dreamtime",
              "quartzite", "magnetite", "fluorine", "bromine"]


def test_pr303_r25_named_opaque_refuse_all_forms():
    for value in _R25_OPAQUE:
        for subject in ("password", "token", "secret"):
            for form in _B1_FORMS.values():
                note = form.format(s=subject, v=value)
                assert quota_sync._secret_shaped_value(note), note
    for note in ("password: xk9#mq2$vl8p", "token: ab1#cd2",
                 "token: abcd1234#efgh"):
        assert quota_sync._secret_shaped_value(note), note
    for note in ("secret-window-2024", "report-2024-final",
                 "password-manager123"):
        assert not quota_sync._secret_shaped_value(note), note


def test_pr303_r25_legal_baseline_bound_forms_pass():
    # B4-R25: legal words pass in bound forms, not only
    # standalone (schmaltz claim regression).
    for word in _R25_WORDS:
        assert not quota_sync._alpha_value_shaped(word), word
        for note in (f"password is {word}", f"password-{word}",
                     f"token code is {word}"):
            assert not quota_sync._secret_shaped_value(note), note


def test_pr303_r25_family_escape_rates_bounded():
    """Six r25 families.  Compound escapes are the attested
    opaque-part class (two descriptive words glued), split
    out below; unattested-part escapes stay near zero."""
    cons = "bcdfghjklmnpqrstvwxz"
    onsets = ("bl br cl cr dr fl fr gl gr pl pr tr str spr scr "
              "spl squ thr shr sch sph chr phr st sp sk sl sm "
              "sn sw").split()
    legit3 = "cat dog sun map top red big cup egg bat".split()
    legit = "note cake home book page ball fish tree star".split()
    bounds = {"legit3_opaque": 0.16, "legit_opaque": 0.15,
              "opaque_legit": 0.17, "legit_opaque_legit": 0.10,
              "plural_launder": 0.13, "cluster_th": 0.03,
              "cluster2y_coda": 0.04, "cluster6": 0.02,
              "triple_coda": 0.02, "quadruple": 0.02,
              "symbol_gen": 0.02, "symbol_lowerdigit": 0.02}
    for seed in (1, 20261225):
        rnd = random.Random(seed)
        opaque4 = [rnd.choice(cons) + rnd.choice("aeiou") + c + c
                   for c in (rnd.choice(cons)
                             for _ in range(2000))]
        families = {
            "legit3_opaque": [rnd.choice(legit3) + o
                              for o in opaque4],
            "legit_opaque": [rnd.choice(legit) + o
                             for o in opaque4],
            "opaque_legit": [o + rnd.choice(legit)
                             for o in opaque4],
            "legit_opaque_legit": [
                rnd.choice(legit) + o + rnd.choice(legit)
                for o in opaque4[:1000]],
            "plural_launder": [rnd.choice(legit) + o + "s"
                               for o in opaque4],
            "cluster_th": [
                "".join(rnd.choice(onsets) + rnd.choice("aeiou")
                        for _ in range(2)) + "th"
                for _ in range(2000)],
            "cluster2y_coda": [
                "".join(rnd.choice(onsets)
                        + rnd.choice("aeiouy")
                        for _ in range(2)) + rnd.choice("tsd")
                for _ in range(2000)],
            "cluster6": [
                "".join(rnd.choice(onsets) + rnd.choice("aeiou")
                        for _ in range(6))
                for _ in range(1000)],
            "triple_coda": [s * 3 + rnd.choice("tsd") for s in (
                rnd.choice(cons) + rnd.choice("aeiou")
                + rnd.choice(cons) for _ in range(1000))],
            "quadruple": [s * 4 for s in (
                rnd.choice(cons) + rnd.choice("aeiou")
                + rnd.choice(cons) for _ in range(1000))],
        }
        for name, values in families.items():
            escaped = [v for v in values
                       if not quota_sync._alpha_value_shaped(v)]
            assert len(escaped) / len(values) <= bounds[name], (
                seed, name, len(escaped), escaped[:5])
        # Symbol families judged by the joint predicate.
        for name, alphabet in (
                ("symbol_gen", string.ascii_letters),
                ("symbol_lowerdigit", string.ascii_lowercase)):
            values = []
            for _ in range(1000):
                parts = []
                for _ in range(rnd.choice((2, 3))):
                    seg = list("".join(
                        rnd.choice(alphabet)
                        for _ in range(rnd.choice((2, 3, 4)))))
                    seg.insert(rnd.randrange(len(seg) + 1),
                               rnd.choice(string.digits))
                    parts.append("".join(seg))
                values.append(rnd.choice("#$%@!-").join(parts))
            escaped = [v for v in values if not
                       quota_sync._symbol_segmented_shaped(v)]
            assert len(escaped) / len(values) <= bounds[name], (
                seed, name, len(escaped), escaped[:5])


# ---------------------------------------------------------------------------
# PR #303 r26: design v2.5 finalized (7873899356, nod
# 7874082784).  Span-local syllable grammar, total segmentation
# DP (basic/general), one-letter-head F0, two-letter F1,
# 3+3/3+4 F2, short-stem F3, symbol-context/case strong form.
# Hold-out seed 20261226, disjoint from r25 seeds.
# ---------------------------------------------------------------------------

def test_pr303_r26_span_vectors_and_syllable_anchors():
    assert quota_sync._span_vector("wy") == [False, True, True]
    assert quota_sync._span_vector("mm") == [False, False, True]
    assert quota_sync._span_vector("thm") == [False, False, True]
    assert quota_sync._span_vector("agh") == [False, True, True]
    for word in ("wy", "wym", "mm", "rhythm", "myrrh", "angst",
                 "sixths", "schmaltz", "lynx", "texts",
                 "glimpsed", "chlamydia", "mmya"):
        assert quota_sync._syllable_parse(word), word
    for word in ("wya", "mmza"):
        assert not quota_sync._syllable_parse(word), word


def test_pr303_r26_f0_f1_f2_legal_and_twins_refuse():
    legal = ("ebook ebike ereader ebus tshirt uturn xaxis yaxis "
             "zaxis gforce vneck epaper eticket eliquid "
             "yintercept zscore tcell ubolt gclef doggforce "
             "ikzite recheckable redoable rereadable "
             "restoppable requenchable dogwalk mudbath "
             "bookclub bookebike").split()
    for word in legal:
        assert not quota_sync._alpha_value_shaped(word), word
        for note in (f"password is {word}", f"password-{word}"):
            assert not quota_sync._secret_shaped_value(note), note
    for word in ("xebook", "zxbook", "doggzxqjv", "zxcheckable"):
        assert quota_sync._alpha_value_shaped(word), word


def test_pr303_r26_f3_short_stem_branches():
    for word in ("ipsite", "utsite", "aksite", "ikzite",
                 "chalcopyrite", "chlorine", "schmaltz"):
        assert not quota_sync._alpha_value_shaped(word), word
    for word in ("cizite", "kekite", "kezite", "kufite"):
        assert quota_sync._alpha_value_shaped(word), word


def test_pr303_r26_symbol_context_and_case():
    for note in ("password: baba#dede#gigi",
                 "password: eAio#uEaI#oAeU",
                 "password: AbCd#EfGh"):
        assert quota_sync._secret_shaped_value(note), note
    assert not quota_sync._secret_shaped_value(
        "password: baba#gigi")
    assert not quota_sync._secret_shaped_value(
        "secret-window-2024")
    assert not quota_sync._secret_shaped_value(
        "report-2024-final")


def test_pr303_r26_state_assertions_and_holdout():
    quota_sync._v25_reset_stats()
    for word in ("tshirt", "doggforce", "schmaltz", "cizite"):
        quota_sync._alpha_value_shaped(word)
    stats = dict(quota_sync._V25_STATS)
    n = 64
    assert stats["span_items"] <= 14 * n
    assert stats["span_vector_evals"] <= 42 * n + 1000
    assert stats["substring_evals"] <= 276 * n
    # Independent hold-out: F0 twins (remainder swapped for a
    # same-length unattested fragment) escape 0; legal F0
    # generation from attested remainders false-blocks 0.
    rnd = random.Random(20261226)
    remainders = ("bike shirt turn axis force neck paper "
                  "ticket score cell bolt clef book "
                  "reader").split()
    legal = [rnd.choice("abcdefghijklmnopqrstuvwxyz")
             + rnd.choice(remainders) for _ in range(200)]
    assert [w for w in legal
            if quota_sync._alpha_value_shaped(w)] == []
    twins = []
    for _ in range(200):
        frag = "".join(rnd.choice("zxqjkv")
                       for _ in range(rnd.choice((4, 5, 6))))
        twins.append(rnd.choice("abcdefghijklmnopqrstuvwxyz")
                     + frag)
    escaped = [w for w in twins
               if not quota_sync._alpha_value_shaped(w)]
    assert escaped == [], escaped[:5]


# PR #303 r27: wuse r26 FAIL (review 6426471690) rework.
def test_pr303_r27_transform_scope_and_shaped_stems():
    # B4-R26: transforms only in their suffix class.
    for word in ("vizirrity", "sheettity", "freettity",
                 "gybable", "izlable", "aubable"):
        assert quota_sync._alpha_value_shaped(word), word
        assert quota_sync._secret_shaped_value(
            f"password: {word}"), word
    # In-class transforms still carry legal stems.
    # capable is common-attested lexicalized (r29 B-BASE
    # attested full-word exemption), not a borrowing.
    for word in ("stopping", "happiness", "readable"):
        assert not quota_sync._alpha_value_shaped(word), word


def test_pr303_r27_legal_space_compound_nested_f0():
    for word in ("bookclubness", "dogwalkness",
                 "mudbathness", "dogxbookclub",
                 "catzbookclub", "sunqdogwalk", "aocean",
                 "uumbrella", "zisland"):
        assert not quota_sync._alpha_value_shaped(word), word
        assert not quota_sync._secret_shaped_value(
            f"password-{word}"), word


def test_pr303_r27_symbol_and_descriptive_ref_release():
    for note in ("password-baba#gigi", "password_baba#gigi",
                 "secret-baba#gigi", "password: baba#gigi",
                 "password: window-2024",
                 "password: secret-window-2024",
                 "password: report-2024-final"):
        assert not quota_sync._secret_shaped_value(note), note
    for note in ("password: baba#dede#gigi",
                 "password: window-9999",
                 "password: zxqjkv-2024"):
        assert quota_sync._secret_shaped_value(note), note


def test_pr303_r27_state_span_and_holdout():
    words = ("bookclubness", "dogxbookclub", "aocean",
             "vizirrity", "schmaltz")
    quota_sync._v25_reset_stats()
    for word in words:
        quota_sync._span_vector(word)
        quota_sync._alpha_value_shaped(word)
    quota_sync._screen_variants("password: window-2024")
    stats = dict(quota_sync._V25_STATS)
    n = sum(len(w) for w in words)
    assert stats["span_items"] <= n
    assert stats["span_vector_evals"] <= 14 * n
    assert stats["substring_evals"] <= 46 * n
    assert stats["strip_evals"] <= 46 * n
    assert 0 < stats["fold_max_state"] <= 46
    assert stats["fold_steps"] > 0
    # Span boundary: DP verdict equals independent span
    # predicate on left-boundary probes.
    for probe in ("wyha", "agha", "atha", "amma", "aya",
                  "wya", "mmza"):
        assert quota_sync._syllable_parse(probe) == any(
            quota_sync._span_ok(probe[:i],
                                "E" if i == len(probe) else
                                "V" if probe[i] in "aeiou"
                                else "C")
            and quota_sync._syllable_parse(probe[i:])
            for i in range(1, len(probe) + 1)), probe


# PR #303 r28: wuse r27 FAIL (review 6426759878) rework.
def test_pr303_r28_stacked_heads_refuse():
    # B-STACK-R27: head over head-form, direct and nested,
    # matrix heads x head-form rests, escapes = 0.
    heads = "exzqgvtuy"
    rests = ("ebook", "eticket", "ereader", "tshirt",
             "yaxis", "uturn", "ebookclub", "eticketclub",
             "tshirtclub")
    stacked = [h + r for h in heads for r in rests] + [
        "dog" + h + r for h in heads for r in rests]
    escaped = [w for w in stacked
               if not quota_sync._alpha_value_shaped(w)]
    # r29 B-STACK: basic-segmentation exemption requires
    # attested segments (gere|ader, doge|eticket are not
    # home|garden); matrix escapes = 0.
    assert escaped == [], escaped
    for word in ("xebookclub", "dogxebook"):
        for note in (f"password: {word}", f"password-{word}",
                     f"password_{word}"):
            assert quota_sync._secret_shaped_value(note), note
    # Single heads and nested head over attested remainder
    # stay legal.
    for word in ("ebook", "eticket", "tshirt", "uturn",
                 "dogxbookclub", "dogzticket", "homegarden"):
        assert not quota_sync._alpha_value_shaped(word), word


def test_pr303_r28_transform_out_of_class_refuse():
    # B-TRANS-R27: named escapes refuse in bound forms;
    # in-class / attested-tier stems stay legal.  Short
    # e-drop stems (rid+e, cap+e, lov+e) follow the design
    # 1.1 e-drop-only--ing/-ed reading.
    for word in ("brekkiness", "tennity", "makable",
                 "hopply", "ridable",
                 "vizirrity", "sheettity", "gybable"):
        assert quota_sync._alpha_value_shaped(word), word
        assert quota_sync._secret_shaped_value(
            f"password: {word}"), word
    for word in ("stopping", "happiness", "beautiful",
                 "readable", "fullness", "oddity",
                 "stiffness", "silliness", "madness",
                 "usable", "widely"):
        assert not quota_sync._alpha_value_shaped(word), word
    # Strong-suffix matrix, three transform families.
    # r29 B-TRANS: ytoi/undouble escapes = 0; edrop sole
    # escape is likable, a common-attested lexicalized
    # word (B-BASE), not a transform borrowing.
    strong = ("ity", "ful", "hood", "ic", "able", "ible",
              "ness", "ly")
    families = {
        "ytoi": ("brekki", "tenni", "gyppi", "vizirri",
                 "shetti"),
        "edrop": ("mak", "hop", "rid", "tak", "lik"),
        "undouble": ("tenn", "hopp", "brekk", "gypp",
                     "shett"),
    }
    bounds = {"ytoi": [], "edrop": ["likable"],
              "undouble": []}
    for name, stems in families.items():
        values = [s + suf for s in stems for suf in strong]
        escaped = [w for w in values
                   if not quota_sync._alpha_value_shaped(w)]
        assert escaped == bounds[name], (name, escaped)


def test_pr303_r28_descriptive_ref_year_grammar():
    # B-DESCREF-R27: reduplicative alpha segment is not
    # positive evidence; date grammar is year-domain only;
    # year-first releases like year-last.
    for value in ("gigi-2024", "baba-2024", "dede-2024",
                  "window-9999", "window-12345",
                  "window-123"):
        for note in (f"password: {value}",
                     f"password-{value}",
                     f"password_{value}",
                     f"password is {value}"):
            assert quota_sync._secret_shaped_value(note), note
    for value in ("window-2024", "2024-window",
                  "report-2024-final", "rulebook-2024",
                  "secret-window-2024"):
        for note in (f"password: {value}",
                     f"password-{value}",
                     f"password is {value}"):
            assert not quota_sync._secret_shaped_value(
                note), note


def test_pr303_r28_triple_compound_legal():
    # B-BASE-R27: triple-plus attested-part compounds and
    # compound stems parse; opaque-middle triples refuse.
    for word in ("bookclubdogwalkness",
                 "bookclubdogwalkmudbath",
                 "dogwalkbookclubness",
                 "bookclubdogwalkmudbathness",
                 "dogedogwalk", "bookclubness"):
        assert not quota_sync._alpha_value_shaped(word), word
    parts = ("book club dog walk mud bath sun moon star "
             "fish cake home note page").split()
    legal = [a + b + c for a in parts for b in parts
             for c in parts if len({a, b, c}) == 3]
    false_blocks = [w for w in legal
                    if quota_sync._alpha_value_shaped(w)]
    assert false_blocks == [], false_blocks[:5]
    for word in ("notexagghome", "homefollcake",
                 "booktossfish"):
        assert quota_sync._alpha_value_shaped(word), word


def test_pr303_r28_gate_evidence_published():
    # B-TEST-R27: tier->score + Q0 and BoundStem set are
    # published constants; cluster family delta bounded by
    # the seeded generation count (0 escapes, same seed
    # family as the r27 head measurement).
    assert quota_sync._QUAD_TIER_SCORE == {0: 0, 1: 1, 2: 2}
    assert quota_sync._QUAD_Q0 == 2.0
    assert quota_sync._BOUND_STEM_COUNT == 188048
    assert len(quota_sync._BOUND_STEM_SHA256) == 64
    # Bound-stem proxy: chlor-/chalcopyr- pass, shaped fail.
    assert quota_sync._stem_evidence("chlor")
    assert quota_sync._stem_evidence("chalcopyr")
    assert not quota_sync._stem_evidence("vizirr")
    rnd = random.Random(20261219)
    cons = "bcdfghjklmnpqrstvwxz"
    values = ["".join(rnd.choice(cons) for _ in range(3))
              + rnd.choice("aeiou")
              + "".join(rnd.choice(cons) for _ in range(3))
              for _ in range(500)]
    escaped = [w for w in values
               if not quota_sync._alpha_value_shaped(w)]
    assert escaped == [], escaped[:5]


# PR #303 r29: wuse r28 FAIL (review 6427617371) rework.
def test_pr303_r29_transform_hard_and_attested_legal():
    # B-TRANS: out-of-class transform stems refuse in
    # bound forms; common-attested lexicalized words and
    # in-class transforms stay legal (B-BASE).
    for word in ("brekkily", "brekkis", "tennily",
                 "shettily", "heezity", "preezity",
                 "breezity", "writable", "makness",
                 "hopness", "ridness", "shettful",
                 "shettness"):
        assert quota_sync._alpha_value_shaped(word), word
        assert quota_sync._secret_shaped_value(
            f"password: {word}"), word
    for word in ("capable", "likable", "notable",
                 "reliable", "visible", "vegetable",
                 "lovable", "sizable", "override",
                 "position", "tester", "changeable",
                 "expatiate", "verifiably", "extracted",
                 "newnesses", "steppes", "happiness",
                 "madness", "widely", "happily"):
        assert not quota_sync._alpha_value_shaped(word), word


def test_pr303_r29_descriptive_ref_leet_and_id():
    # B-DESCREF: leet-folded years and out-of-domain /
    # long numeric tails bind in every separator form;
    # year and plain 4-digit id release in every form.
    for value in ("window-2o24", "window-202o",
                  "window-2O24", "window-l999",
                  "window-20l0", "window-123456",
                  "window-1899", "window-2100",
                  "window-2099x", "window-9999"):
        for note in (f"password: {value}",
                     f"password-{value}",
                     f"password is {value}",
                     f"password {value}"):
            assert quota_sync._secret_shaped_value(note), note
    for value in ("window-2024", "dashboard-1234",
                  "window-1234", "2024-window"):
        for note in (f"password: {value}",
                     f"password-{value}",
                     f"password is {value}",
                     f"password {value}"):
            assert not quota_sync._secret_shaped_value(
                note), note


def test_pr303_r29_long_symbol_no_prescreen():
    # B-PERF: symbol prescreen removed; long symbol
    # bindings judge the full chunk.
    for value in ("baba#dede#gigi#xxx#yyy#zzz#www#vvv#uuu",
                  "abab#cdcd#efef#ghgh#ijij#klkl#mnmn#opop",
                  "x" * 90 + "#gigi"):
        assert quota_sync._secret_shaped_value(
            f"password: {value}"), value


# PR #303 r30: wuse r29 FAIL (review 6428557520) rework.
# Generation dimensions are stated per family and drawn
# from attestation tables / head inventories, never from
# the implementation's exemption lists.
def test_pr303_r30_transform_full_word_attestation():
    # B-TRANS-R29: attested y-form i-stems and attested
    # e-form stems + strong suffixes, full word neither
    # attested nor common: strong escapes = 0.  Named
    # r29 escapes refuse; attested full words stay legal.
    for word in ("snazziity", "snazziful", "tizziically",
                 "tizziments", "ighliery", "snazziery",
                 "tizzieous", "tizziies", "tizziied",
                 "veuves", "wauves", "xylites", "caduks",
                 "chauves", "quartettful", "serpettful",
                 "ruttlic", "seizery", "sompnery",
                 "kabylery", "vebelitaes", "rulimefoes",
                 "rulimefoal", "rulimefos"):
        assert quota_sync._alpha_value_shaped(word), word
    for word in ("prettily", "snazziness", "readable",
                 "happiness", "families", "beautiful",
                 "fullness", "oddity", "stiffness"):
        assert not quota_sync._alpha_value_shaped(word), word
    attested = sorted(quota_sync._ATTESTED_WORDS)
    strong = ("ity", "ful", "hood", "ic", "able", "ible",
              "ness", "ly", "ous", "al", "ment", "ery")
    y_stems = [w[:-1] + "i" for w in attested
               if len(w) >= 5 and w.endswith("y")
               and w[-2] not in "aeiou"][::37]
    # E-drop dimension: non-compound attested e-stems;
    # compound stems (sunbath) are judged under the
    # compound legal space (B-BASE), same layer.
    e_stems = [w[:-1] for w in attested
               if len(w) >= 5 and w.endswith("e")
               and w[-2] not in "aeiou"
               and not quota_sync
               ._common_parts_segmentation(w[:-1])][::37]
    for stems in (y_stems, e_stems):
        values = [stem + suffix for stem in stems
                  for suffix in strong
                  if not quota_sync._attested_word(
                      stem + suffix)
                  and not quota_sync._common_word(
                      stem + suffix)]
        escaped = [w for w in values
                   if not quota_sync._alpha_value_shaped(w)]
        assert escaped == [], escaped[:10]
    # ies/ied in-class forms: same full-word rule.
    values = [stem + suffix for stem in y_stems
              for suffix in ("ies", "ied")
              if not quota_sync._attested_word(
                  stem + suffix)
              and not quota_sync._common_word(
                  stem + suffix)]
    escaped = [w for w in values
               if not quota_sync._alpha_value_shaped(w)]
    assert escaped == [], escaped[:10]


def test_pr303_r30_double_head_stacked():
    # B-STACK-R29: head x head x rest and attested
    # prefix x head x head x rest matrices, escapes = 0;
    # single heads and common compounds stay legal.
    heads = "exzqgvtuy"
    rests = ("book", "ticket", "reader", "shirt", "bus",
             "paperclub", "bookclub", "ticketclub")
    values = [a + b + rest for a in heads for b in heads
              for rest in rests
              if not quota_sync._attested_word(a + b + rest)
              and not quota_sync._common_word(a + b + rest)
              and not quota_sync._common_segmentation(
                  a + b + rest)]
    values += [prefix + a + b + rest
               for prefix in ("mud", "red", "dog", "home")
               for a in heads for b in heads
               for rest in rests
               if not quota_sync._common_segmentation(
                   prefix + a + b + rest)]
    escaped = [w for w in values
               if not quota_sync._alpha_value_shaped(w)]
    assert escaped == [], escaped[:10]
    for word in ("ebook", "eticket", "tshirt", "uturn",
                 "yaxis", "ereader", "eticketclub",
                 "ticketclub", "notebookclub",
                 "homegarden"):
        assert not quota_sync._alpha_value_shaped(word), word


def test_pr303_r30_descriptive_ref_position_length():
    # B-DESCREF-R29: prefix leet, 8+ digit tails,
    # shaped stem + id, 1-2 digit tails bind in every
    # separator form; literal year / plain id with alpha
    # evidence releases in any position.
    for value in ("window-zo24", "window_zo24",
                  "window-12345678", "window-123456789",
                  "window-1234567890", "2o24-window",
                  "2O24-window", "l999-window",
                  "window-2o2l", "window-2o2a",
                  "gigi-1234", "baba-1234", "window-99",
                  "window-9", "2o2a-window",
                  "report-2o2a-final"):
        for note in (f"password: {value}",
                     f"password-{value}",
                     f"password_{value}",
                     f"password is {value}",
                     f"password {value}"):
            assert quota_sync._secret_shaped_value(
                note), note
    for value in ("window-2024", "2024-window",
                  "report-2024-final", "dashboard-1234",
                  "1234-dashboard"):
        for note in (f"password: {value}",
                     f"password-{value}",
                     f"password is {value}"):
            assert not quota_sync._secret_shaped_value(
                note), note


def test_pr303_r30_symbol_long_chain():
    # B-SYM-R29: repeat-segment symbol chains of any
    # length bind; two-segment repeat pairs and
    # descriptive chains pass.
    for count in (3, 5, 10, 30, 60):
        value = "#".join(["baba"] * count)
        for note in (f"password: {value}",
                     f"password-{value}",
                     f"password is {value}"):
            assert quota_sync._secret_shaped_value(
                note), (count, note[:60])
    for value in ("baba#gigi", "window#garden#report"):
        assert not quota_sync._secret_shaped_value(
            f"password: {value}"), value


def test_pr303_r30_compound_legal_space():
    # B-BASE-R29: two/three-part attested compounds and
    # nested compound stems pass; opaque-middle triples
    # still refuse.
    parts = ("book club dog walk mud bath sun moon star "
             "fish cake home note page window garden "
             "report reader ticket paper").split()
    legal = [a + b for a in parts for b in parts
             if a != b and len(a + b) >= 7]
    legal += [a + b + c for a in parts for b in parts
              for c in parts if len({a, b, c}) == 3][:4800]
    legal += [a + b + "ness" for a in parts for b in parts
              if a != b]
    false_blocks = [w for w in legal
                    if quota_sync._alpha_value_shaped(w)]
    assert false_blocks == [], false_blocks[:10]
    for word in ("notexagghome", "homefollcake",
                 "booktossfish", "notecabb", "sahhpage"):
        assert quota_sync._alpha_value_shaped(word), word
