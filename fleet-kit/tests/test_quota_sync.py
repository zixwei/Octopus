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
        _row("fast", 0.5, provider="Bearer abc12345"),
        _row("fast", 0.5, remaining=5, limit=10, unit="api_key=xyz"),
    ]
    out = quota_sync.sync("tenant-a", rows)
    assert out["synced"] == 0, out
    assert len(out["rejected"]) == len(rows), out
    # v2.6.1 ruling 2: extra-field values are not scanned, not
    # stored, not echoed -- a strong shape in a note syncs and
    # never appears in the snapshot projection.
    out = quota_sync.sync("tenant-a", [_row(
        "fast", 0.5, account_ref="acc-note",
        note="ghp_" + "A" * 30)])
    assert out["synced"] == 1, out
    assert "ghp_" not in json.dumps(
        quota_sync.snapshots("tenant-a"))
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
    # Credential-alias field names refuse at any depth (key scan
    # retained); AWS ASIA ids refuse in provider (strong shape)
    # and as account_ref (format gate: uppercase). Infix subject
    # segments in a slug account_ref are format-legal now
    # (v2.6.1: account_ref refuses only format/N1), and
    # extra-field values are not scanned (ruling 2).
    rows = [
        _row("fast", 0.5, pwd="hunter2"),
        _row("fast", 0.5, passphrase="hunter2"),
        _row("fast", 0.5, key="hunter2"),
        _row("fast", 0.5, meta={"pwd": "hunter2"}),
        _row("fast", 0.5, meta={"nested": [{"key": "hunter2"}]}),
        _row("fast", 0.5, account_ref="ASIA1234567890ABCDEF"),
        _row("fast", 0.5, provider="ASIA1234567890ABCDEF"),
        _row("fast", 0.5, provider="my-token-12345678"),
    ]
    out = quota_sync.sync("tenant-a", rows)
    assert out["synced"] == 0, out
    assert len(out["rejected"]) == len(rows), out
    # Slug refs with descriptive subject segments sync cleanly;
    # author/monkey extra fields are benign keys.
    for ref in ("my-token-value-12345678", "prod-secret-12345678",
                "acct-apikey-12345678", "prod-secret-abcdefgh",
                "secret-manager",
                "primary-production-account-01"):
        out = quota_sync.sync("tenant-a", [_row(
            "fast", 0.5, author="team-alpha", monkey="see-no-evil",
            account_ref=ref,
            note='{"password": "hunter2"}')])
        assert out["synced"] == 1, (ref, out)
    assert "hunter2" not in json.dumps(
        quota_sync.snapshots("tenant-a"))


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
# Design v2.6.1 format-allowlist criterion (PR #303, comments
# 7882894787 design + 7883015753 finalized): account_ref is a
# slug/UUID format gate plus the N1 closed sk-/rk- long-prefix
# refusal; provider/unit refuse strong shapes or subject-bound
# values (N2 explicit binding refuses any token, adjacency/
# segment binding refuses only N3 structural value shapes, pure-
# letter descriptive tokens pass); the whole row is scanned only
# for credential keys, depth, and N6 numeric bounds. The r20-r30
# word-shape matrices are retired with that criterion and
# replaced by the format/binding matrices below (generative
# crosses + an independent hold-out seed), the deletion
# regression, and pipeline invariants -- gate four pieces.
# ------------------------------------------------------------------

def _screen(value):
    return quota_sync._secret_shaped_value(value)


def _reject_matrix():
    import base64
    cases = []
    strong = ["password", "passwd", "passphrase", "passcode",
              "token", "secret", "apikey", "credential", "cookie",
              "bearer", "pwd"]
    for s in strong:  # subjects x binding forms; explicit forms
        # refuse pure-letter values too (N2), adjacency/segment
        # forms refuse structural values (N3)
        cases += [f"{s}=hunter2xyz", f"{s} => banana",
                  f'{{"{s}": "banana"}}', f"{s}: hunter2xyz",
                  f"{s}: banana", f"{s}=banana", f"{s} is banana",
                  f"{s} are banana", f"{s} is hunter2xyz",
                  f"{s} - hunter2xyz", f"{s} hunter2xyz",
                  f"{s} value abc12345", f"{s} code is abc12345",
                  f"{s}-12345678", f"{s}-abc123",
                  f"prod-{s}-12345678", f"my-{s}-value-12345678",
                  f"{s}12345678", f"{s}123"]
    for s in ["api key", "access token", "client secret",
              "private key", "pass word", "session cookie",
              "bearer token"]:  # compound subjects x forms
        cases += [f"{s}=hunter2xyz", f"{s} is banana",
                  s.replace(" ", "-") + "-12345678",
                  s.replace(" ", "_") + "=banana"]
    for s in ["key", "auth", "pass", "cred", "session", "oauth",
              "pin", "otp"]:  # weak subjects, same N2/N3 layers
        cases += [f"{s}=hunter2xyz", f'{{"{s}": "banana"}}',
                  f"{s}=banana", f"{s}-12345678", f"{s} abc123"]
    cases += ["pin 1234", "otp is 123456", "pin-1234",
              "otp123456", "pin1234",
              # N2 follow-up examples (7883015753 suggestion 1)
              "token = banana", 'api_key="<redacted>"',
              "api_key=<redacted>", "token=banana",
              "(token)=banana", "[api_key]: banana"]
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
                    b"api_key=banana"]:  # base64 bound material
        cases.append(base64.b64encode(payload).decode())
    cases += ["p4ssw0rd=hunter2xyz", "p@55w0rd=hunter2xyz",
              "t0ken-12345678", "ｐａｓｓｗｏｒｄ=hunter2xyz",
              "pass\u200bword=hunter2xyz",
              "p%61ssword=hunter2xyz",
              "password%3Dhunter2xyz",
              # N6 decode fixed point: double percent, entity,
              # entity-after-percent combinations still refuse
              "p%2561ssword=hunter2xyz",
              "&#112;assword=hunter2xyz",
              "%26%23112%3Bassword=hunter2xyz",
              "\\u0070assword=hunter2xyz"]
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
        for d in descriptive:  # adjacency/segment pure-letter
            cases += [f"{s}-{d}", f"{s} {d}", f"{s}-{d}-2024",
                      f"{s} {d} report"]
    cases += [
              # N2/N3 boundary + descriptive forms
              "token banana", "tokenizer banana",
              "my-token banana", "Secret Manager",
              "Token Bucket", "key 管理", "token 管理",
              "token-abcdefgh", "secret-window-12345678",
              "token value banana", "password manager review",
              "token count is 42", "auth uptime is 99",
              "pin uptime is 99", "bearer token required",
              "quarterly revenue grew this year",
              "the quick brown fox jumps over the lazy dog",
              "the cat is here", "monkey ladder banana is here",
              "tokenizer123", "secretary", "secret-manager",
              "Auth0", "OAuth2", "auth0-note",
              "Primary-Production-Account-For-Team-Alpha-01",
              "123e4567-e89b-12d3-a456-426614174000",
              "2026-12-18T10:00:00Z",
              # explicit slot with no token does not trigger
              "token=", "token=***", "token: ", "password = ---"]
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


def test_v261_strong_shape_and_binding_matrix():
    cases = _reject_matrix()
    escapes = [c for c in cases if not _screen(c)]
    assert escapes == [], f"{len(escapes)}/{len(cases)} escapes"


def test_v261_descriptive_allow_matrix():
    cases = _allow_matrix()
    false_blocks = [c for c in cases if _screen(c)]
    assert false_blocks == [], \
        f"{len(false_blocks)}/{len(cases)} false blocks"


def test_v261_holdout_siblings():
    # Hold-out: subjects, nouns, values, vendor siblings and
    # random seeds that appear in neither the implementation nor
    # the main matrices above.
    import base64
    rnd = random.Random(20261218)
    reject = []
    for s in ["passwd", "passkey", "credentials", "sessionkey",
              "masterkey", "signingkey"]:
        reject += [f"{s}=Zx9qw8er", f"{s} is banana",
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
        b"client_secret=Zx9qw8er").decode(),
               "oauth=banana", "refresh token is banana",
               "api-key: banana"]
    assert [c for c in reject if not _screen(c)] == []
    allow = []
    for s in ["password", "token", "secret", "session", "auth"]:
        for d in ["dashboard", "console", "portal", "calendar",
                  "archive", "profile", "registry", "catalog",
                  "index", "folder", "settings", "backup",
                  "healthcheck", "runbook",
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


def test_v261_screening_performance():
    # Oversized inputs stay near-linear, never quadratic; the
    # screened write/read strings are <=128 chars (constant
    # bound), row screening is linear in row size (N6).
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


def test_v261_sync_level_screening(client):
    # Reject at sync layer: bound value in provider/unit,
    # credential keys at any depth. Slug account_refs and
    # extra-field values pass (format gate + ruling 2).
    rows = [
        _row("fast", 0.5, provider="token=banana"),
        _row("fast", 0.5, unit="password=banana"),
        _row("fast", 0.5, meta={"api_key": "x"}),
        _row("fast", 0.5, **{"x-api-key": "x"}),
    ]
    out = quota_sync.sync("tenant-a", rows)
    assert out["synced"] == 0, out
    assert len(out["rejected"]) == len(rows), out
    out = quota_sync.sync("tenant-a", [
        _row("fast", 0.5, account_ref="secret-12345678",
             provider="token-manager", unit="tokens",
             note="the password is hunter2xyz")])
    assert out["synced"] == 1, out
    assert "hunter2xyz" not in json.dumps(
        quota_sync.snapshots("tenant-a"))
    r = client.post("/dispatch/quota-sync", headers=ADMIN, json={
        "rows": [_row("fast", 0.5, provider="token=banana")]})
    assert r.status_code == 200, r.text
    assert r.json()["synced"] == 0, r.text


def test_v261_stored_shapes_redacted_on_read(client):
    # Read path: format gate + N1 for account_ref; a slug ref
    # with a subject segment reads back normally.
    _insert_raw("secret-12345678", 0.5)
    _insert_raw("0123456789abcdef" * 4, 0.5)
    _insert_raw("secret-window-2024", 0.5)
    _insert_raw("sk-" + "a" * 21, 0.5)
    r = client.get("/dispatch/quota", headers=ADMIN)
    assert r.status_code == 200, r.text
    assert "0123456789abcdef" * 4 not in r.text
    assert "sk-" + "a" * 21 not in r.text
    body = r.json()
    assert body["degraded"] is True and body["degraded_count"] == 2
    refs = {s["account_ref"] for s in body["snapshots"]}
    assert "secret-window-2024" in refs
    assert "secret-12345678" in refs
    assert "[redacted]" in refs


_FORMAT_REASON = (
    "account_ref format invalid: use a lowercase slug (a-z, "
    "0-9, single hyphens between segments, 1-32 chars, e.g. "
    "claude-acc-01) or a canonical lowercase UUID (8-4-4-4-12)")
_PREFIX_REASON = ("account_ref format invalid: reserved "
                  "credential-shaped prefix")


def test_v261_account_ref_format_and_n1(client):
    ok = ["a", "123", "acc-slow-2", "claude-acc-01", "sk-01",
          "a" * 32, "0123456789abcdef" * 2,
          "123e4567-e89b-12d3-a456-426614174000",
          "sk-" + "a" * 20, "rk-" + "b" * 20, "secret-manager"]
    for ref in ok:  # 32-hex passes: recorded residual (N1)
        out = quota_sync.sync("tenant-a", [
            _row("fast", 0.5, account_ref=ref)])
        assert out["synced"] == 1, (ref, out)
    bad = ["a" * 33, "Acc-slow", "acc_slow", "acc@slow",
           "acc.slow", "acc slow", "账户一", "acc%20slow",
           "acc--slow", "-acc", "acc-",
           "123E4567-E89B-12D3-A456-426614174000",
           "{123e4567-e89b-12d3-a456-426614174000}",
           "urn:uuid:123e4567-e89b-12d3-a456-426614174000",
           "primary-production-account-for-team-alpha-01"]
    for ref in bad:
        out = quota_sync.sync("tenant-a", [
            _row("fast", 0.5, account_ref=ref)])
        assert out["synced"] == 0, (ref, out)
        assert out["rejected"][0]["reason"] == _FORMAT_REASON, out
        if len(ref) > 8:
            assert ref not in out["rejected"][0]["reason"]
    for ref in ["sk-" + "a" * 21, "rk-" + "b" * 21,
                "sk-live-" + "c" * 16]:
        out = quota_sync.sync("tenant-a", [
            _row("fast", 0.5, account_ref=ref)])
        assert out["synced"] == 0, (ref, out)
        assert out["rejected"][0]["reason"] == _PREFIX_REASON, out
    # Write path strips, then stores the normalized slug.
    out = quota_sync.sync("tenant-a", [
        _row("fast", 0.5, account_ref=" acc-strip ")])
    assert out["synced"] == 1, out
    refs = {s["account_ref"]
            for s in quota_sync.snapshots("tenant-a")["snapshots"]}
    assert "acc-strip" in refs


def test_v261_n2_n3_layering():
    # Explicit refuses any token; adjacency/segment pure-letter
    # passes, structural refuses. Same example both layers.
    for value in ["Secret Manager", "Token Bucket", "key 管理"]:
        assert not _screen(value), value
    for value in ["secret=Manager", "token=Bucket", "key=管理",
                  "token = banana", 'api_key="<redacted>"',
                  "token是banana", "token为banana"]:
        assert _screen(value), value
    for value, expected in [
            ("tokenizer banana", False), ("token banana", False),
            ("token=banana", True), ("my-token banana", False),
            ("my-token=banana", True), ("token abc123", True),
            ("token abc#def", True), ("token-abc123", True),
            ("token-abcdefgh", False), ("monkey banana", False),
            ("author banana", False)]:
        assert _screen(value) is expected, value


def _view_row(**kw):
    row = {"agent_id": "fast", "account_ref": "acc-1",
           "provider": "example", "source": "official_api",
           "unit": "points", "remaining": None,
           "quota_limit": None, "remaining_ratio": 0.5,
           "reset_at": None,
           "observed_at": _now().isoformat()}
    row.update(kw)
    return row


def test_v261_read_path_non_text_and_invalid():
    # N4: non-str stored values (None = empty) degrade + redact
    # with the pinned note, never echo, never raise.
    now = _now()
    ttl = quota_sync._ttl()
    for name in ("agent_id", "account_ref", "provider",
                 "source", "unit"):
        for value in (12345, b"bytes-value", ["list-value"],
                      {"k": "dict-value"}, True):
            view = quota_sync._view(
                _view_row(**{name: value}), now, ttl)
            assert view["degraded"] is True, (name, value, view)
            assert view[name] == "[redacted]", (name, view)
            assert f"{name} not text" in view["error"], view
            assert "bytes-value" not in json.dumps(view)
            assert "list-value" not in json.dumps(view)
            assert "dict-value" not in json.dumps(view)
    # None: provider/unit empty is legal; account/agent/source
    # empty degrades with the invalid note.
    view = quota_sync._view(
        _view_row(provider=None, unit=None), now, ttl)
    assert view["degraded"] is False, view
    for name in ("agent_id", "account_ref", "source"):
        view = quota_sync._view(_view_row(**{name: None}), now, ttl)
        assert view["degraded"] is True, (name, view)
        assert view[name] == "[redacted]", view
        assert f"{name} invalid (redacted)" in view["error"], view
    # Over-long, source outside allowlist, whitespace-padded and
    # trailing-newline account_ref (read path never strips).
    for name, value in [("provider", "p" * 129),
                        ("unit", "u" * 129),
                        ("source", "reverse_engineered"),
                        ("account_ref", " acc-1"),
                        ("account_ref", "acc-1 "),
                        ("account_ref", "acc-1\n"),
                        ("account_ref", "")]:
        view = quota_sync._view(_view_row(**{name: value}), now, ttl)
        assert view["degraded"] is True, (name, value, view)
        assert view[name] == "[redacted]", view
        assert f"{name} invalid (redacted)" in view["error"], view
    view = quota_sync._view(
        _view_row(provider="token=banana"), now, ttl)
    assert view["provider"] == "[redacted]"
    assert "provider secret-shaped (redacted)" in view["error"]
    assert "banana" not in json.dumps(view)


def test_v261_pinned_reasons_and_bounds(client):
    def reason(row):
        out = quota_sync.sync("tenant-a", [row])
        assert out["synced"] == 0, out
        return out["rejected"][0]["reason"]

    assert reason("not-a-row") == "row must be an object"
    assert reason(_row("fast", 0.5, api_key="x")) == (
        "secret-shaped field refused: quota sync never "
        "carries credentials")
    deep = {}
    cur = deep
    for _ in range(40):
        cur["x"] = {}
        cur = cur["x"]
    assert reason(_row("fast", 0.5, meta=deep)) == \
        "row nesting too deep"
    assert reason(_row("fast", 0.5, **{"a" * 129: 1})) == \
        "row key too long"
    wide = _row("fast", 0.5)
    for i in range(520):
        wide[f"k{i}"] = i
    assert reason(wide) == "row has too many keys"
    assert reason(_row("fast", 0.5, pad="x" * 70000)) == \
        "row too large"
    cycle = _row("fast", 0.5)
    cycle["self"] = cycle
    assert reason(cycle) == "row not serializable"
    assert reason(_row("fast", 0.5, pad={"a", "b"})) == \
        "row not serializable"
    assert reason(_row("fast", 0.5, provider=123)) == \
        "provider must be a string"
    assert reason(_row("fast", 0.5, account_ref="a" * 129)) == \
        "account_ref too long"
    assert reason(_row("", 0.5)) == "missing agent_id/account_ref"
    assert reason(_row("fast", 0.5, account_ref="Bad Ref")) == \
        _FORMAT_REASON
    assert reason(_row("fast", 0.5,
                       account_ref="sk-" + "a" * 21)) == \
        _PREFIX_REASON
    r = reason(_row("fast", 0.5, provider="token=bananaXYZ"))
    assert r == ("secret-shaped value refused in provider: "
                 "quota sync never carries credentials")
    assert "bananaXYZ" not in r
    r = reason(_row("fast", 0.5, source="evil-source-xyz"))
    assert r == ("source not in allowlist; only "
                 "official/authorized quota interfaces may sync")
    assert "evil-source-xyz" not in r
    assert reason(_row("ghost", 0.5)) == \
        "agent_id is not an agent of this tenant"
    # Retained numeric/timestamp reasons, verbatim.
    assert reason(_row("fast", 1.5)) == \
        "remaining_ratio must be a number in [0, 1]"
    assert reason(_row("fast", None, remaining=-1, limit=5,
                       unit="points")) == \
        "remaining must be a finite number >= 0"
    assert reason(_row("fast", None, remaining=1, limit=0,
                       unit="points")) == \
        "limit must be a finite number > 0"
    assert reason(_row("fast", None, remaining=10, limit=5,
                       unit="points")) == "remaining exceeds limit"
    assert reason(_row("fast", 0.9, remaining=1, limit=10,
                       unit="points")) == \
        "remaining_ratio disagrees with remaining/limit"
    assert reason({"agent_id": "fast", "account_ref": "a",
                   "source": "official_api",
                   "observed_at": _now().isoformat()}) == (
        "need remaining_ratio, or remaining + limit; "
        "unknown quota is not guessed")
    assert reason(_row("fast", None, remaining=1, limit=10)) == \
        "unit required with remaining/limit amounts"
    assert reason(_row("fast", 0.5, observed_at="nope")) == \
        "observed_at must be an ISO timestamp"
    assert reason(_row(
        "fast", 0.5,
        observed_at=(_now() + timedelta(hours=1)).isoformat())) == \
        "observed_at is in the future"
    assert reason(_row("fast", 0.5, reset_at="nope")) == \
        "reset_at must be an ISO timestamp or null"
    # N6 boundaries pass exactly at the bound.
    out = quota_sync.sync("tenant-a", [
        _row("fast", 0.5, account_ref="acc-key128",
             **{"a" * 128: 1})])
    assert out["synced"] == 1, out
    base = _row("fast", 0.5, account_ref="acc-wide")
    for i in range(512 - len(base)):
        base[f"k{i}"] = i
    assert len(base) == 512
    out = quota_sync.sync("tenant-a", [base])
    assert out["synced"] == 1, out
    sized = _row("fast", 0.5, account_ref="acc-sized", pad="")
    pad = 65536 - len(json.dumps(
        sized, ensure_ascii=False).encode("utf-8"))
    sized["pad"] = "x" * pad
    assert len(json.dumps(
        sized, ensure_ascii=False).encode("utf-8")) == 65536
    out = quota_sync.sync("tenant-a", [sized])
    assert out["synced"] == 1, out
    sized["pad"] += "x"
    assert reason(sized) == "row too large"
    # Pipeline order: earliest layer wins on multi-fault rows.
    assert reason(_row("fast", 0.5, account_ref="Bad Ref",
                       api_key="x")).startswith(
        "secret-shaped field refused")
    assert reason(_row("", 0.5, account_ref="Bad Ref")) == \
        "missing agent_id/account_ref"
    assert reason(_row("fast", 0.5, account_ref="Bad Ref",
                       provider="token=banana")) == _FORMAT_REASON
    assert reason(_row("fast", 0.5, provider="token=banana",
                       source="evil")) .startswith(
        "secret-shaped value refused in provider")


def test_v261_deletion_regression():
    # Gate piece: word-shape family and attestation tables are
    # gone -- no identifiers in the module, no lzma data, no
    # regen script; retained set references none of them.
    here = os.path.dirname(__file__)
    src = open(os.path.join(
        here, "..", "app", "quota_sync.py")).read()
    for ident in ("_alpha_value_shaped", "_descriptive_parse",
                  "_basic_parse", "_compound_parts",
                  "_transform_hard", "_descriptive_ref_release",
                  "_symbol_segmented_shaped", "_symbol_context",
                  "_syllable_parse", "_quad_", "_cluster_",
                  "_attested_", "_common_word", "_span_",
                  "_stem_evidence", "_part_evidence",
                  "_keyboard_pattern", "_word_skeleton",
                  "_case_shape", "attested_dwyl",
                  "attested_common", "lzma"):
        assert ident not in src, ident
        assert not hasattr(quota_sync, ident.rstrip("_")), ident
    for rel in ("app/attested_dwyl.lzma",
                "app/attested_common.lzma",
                "scripts/regen_attested.py"):
        assert not os.path.exists(
            os.path.join(here, "..", rel)), rel
    # B-TEST-R35: the retained leet/guided/reassembly
    # tables exist and are load-bearing -- deleting or
    # altering any of them breaks a named verdict below.
    assert quota_sync._LEET_DETERMINISTIC == {
        "0": "o", "3": "e", "4": "a", "5": "s", "6": "b",
        "7": "t", "8": "b", "9": "g", "@": "a", "$": "s"}
    assert quota_sync._LEET_AMBIGUOUS == frozenset("1!|")
    assert quota_sync._LEET_GLYPHS == (
        frozenset(quota_sync._LEET_DETERMINISTIC)
        | quota_sync._LEET_AMBIGUOUS)
    for glyph in "013456789@!$|":
        assert quota_sync._LEET_GLYPH_RE.search(glyph), glyph
    assert "69".translate(
        quota_sync._LEET_AGGRESSIVE_I) == "bg"
    assert "69".translate(
        quota_sync._LEET_AGGRESSIVE_L) == "bg"
    assert quota_sync._GUIDED_RUN_MAX == 256
    index = quota_sync._guided_vocab_index()
    assert "signing" in index["s"]
    assert "bearer" in index["b"]
    assert quota_sync._guided_run("si9nin9") == "signing"
    assert quota_sync._guided_run("6earer") == "bearer"
    assert quota_sync._REASSEMBLY_CONCAT_MAX == 32
    # B-TEST-R37: the whole-variant bound is retired
    # (windowed judgment only) and the trailing-gap /
    # prefix-pruning helpers are load-bearing.
    assert not hasattr(
        quota_sync, "_REASSEMBLY_VARIANT_MAX")
    assert quota_sync._trailing_gap_glyphs(
        "cr-3d3n7!4! = x", 10, 15) == "!"
    assert quota_sync._trailing_gap_glyphs(
        "t-oken=!banana", 6, 8) == ""
    assert quota_sync._concat_prefix_possible("token")
    assert quota_sync._concat_prefix_possible("credentia")
    assert not quota_sync._concat_prefix_possible(
        "tokenizer")
    assert not quota_sync._concat_prefix_possible("auth0")
    assert quota_sync._tail_operator_value("t-oken=是", 6)
    assert not quota_sync._tail_operator_value(
        "t-oken是", 6)
    assert quota_sync._reassembled_subject("token") == (
        "token", False)
    assert quota_sync._reassembled_subject(
        "cr3d3nt141") == ("credential", False)
    assert quota_sync._reassembled_subject(
        "tokenizer") is None
    # B-TEST-R36: separator gap membership is category-
    # decided; the boundary exclusion set is closed and
    # load-bearing (deleting it crosses value boundaries,
    # deleting the category rule reopens Unicode splits).
    assert quota_sync._VALUE_BOUNDARY_GAP_CHARS == \
        frozenset("=:<>\"'")
    assert quota_sync._GAP_BOUNDARY_CATEGORIES == \
        frozenset(("Ps", "Pe", "Pi", "Pf"))
    for sep in "–·•∕‿;,%^&`€©":
        assert quota_sync._is_separator_gap_char(sep), sep
    for ch in "=:<>\"'()[]{}«»aZ09":
        assert not quota_sync._is_separator_gap_char(ch), ch
    assert quota_sync._reassembled_subject("t!oken") == (
        "token", False)
    assert quota_sync._reassembled_subject(
        "cr3d3nt!41") == ("credential", False)


def test_v261_independent_holdout_generative():
    # Gate piece: hold-out seed disjoint from the matrices;
    # expectations derived from the format grammar / N2-N3
    # layers directly, zero misjudgments.
    rnd = random.Random(303261)
    letters = string.ascii_lowercase
    misjudged = []
    for _ in range(300):
        segs = ["".join(rnd.choice(letters + string.digits)
                        for _ in range(rnd.randint(1, 8)))
                for _ in range(rnd.randint(1, 3))]
        ref = "-".join(segs)[:32].rstrip("-")
        if not ref or ref.startswith(("sk-", "rk-")):
            continue
        if not quota_sync._account_ref_format_ok(ref):
            misjudged.append(("slug", ref))
        for bad in (ref.upper(), ref.replace("-", "_", 1),
                    ref + "-"):
            if bad != ref and \
                    quota_sync._account_ref_format_ok(bad):
                misjudged.append(("bad-ref", bad))
    for _ in range(200):
        word = "".join(rnd.choice(letters)
                       for _ in range(rnd.randint(3, 10)))
        if word in ("value", "code", "string", "text"):
            continue
        if _screen(f"token {word}"):
            misjudged.append(("adjacency", word))
        if not _screen(f"token={word}"):
            misjudged.append(("explicit", word))
        if _screen(f"token-{word}"):
            misjudged.append(("segment", word))
        digits = "".join(rnd.choice(string.digits)
                         for _ in range(rnd.randint(1, 8)))
        if not _screen(f"token-{word}{digits}"):
            misjudged.append(("segment-digit", word + digits))
    assert misjudged == [], misjudged[:10]


def test_r30_filler_separator_cross():
    # B-BIND-R30: explicit binding filler separated by space,
    # hyphen, or underscore, repeatable, operator optionally
    # preceded by a separator. Expectations derived from the
    # N2/N3 grammar: explicit operator/copula refuses any
    # token; adjacency without an operator refuses only a
    # structural value.
    subjects = ["token", "secret", "password", "key", "auth",
                "api_key", "access_token", "client_secret"]
    fillers = ["value", "code", "string", "text"]
    reject = []
    for s in subjects:
        for sep in (" ", "_", "-"):
            for n in (0, 1, 2):
                glue = "".join(sep + fillers[i % len(fillers)]
                               for i in range(n))
                for op in ("=banana", ": banana", "=>banana",
                           " is banana", "=abc12345"):
                    reject.append(f"{s}{glue}{op}")
        for pre in ("-", "_", "--", "-_", " - "):
            reject += [f"{s}{pre}=banana", f"{s}{pre}:banana"]
    reject += ['{"token_value": "banana"}',
               "{'secret_code': 'banana'}",
               "(token_value)=banana",
               "token_value_is_banana",
               "token--value--code=>banana",
               # separator siblings beyond the checklist cross
               "token.value=banana", "token/value=banana",
               "token(value)=banana", "token, value = banana",
               "token.=banana", "token: value",
               "secret code: code"]
    escapes = [c for c in reject if not _screen(c)]
    assert escapes == [], f"{len(escapes)}/{len(reject)} escapes"
    allow = []
    for s in subjects:
        for sep in (" ", "_", "-"):
            for n in (0, 1, 2):
                glue = "".join(sep + fillers[i % len(fillers)]
                               for i in range(n))
                allow.append(f"{s}{glue}{sep}banana")
    allow += ["token values = banana", "token valuex = banana",
              "Secret Manager", "token-abcdefgh"]
    false_blocks = [c for c in allow if _screen(c)]
    assert false_blocks == [], \
        f"{len(false_blocks)}/{len(allow)} false blocks"
    # Adjacency through repeated fillers still refuses a
    # structural value (segment layer).
    for c in ["token value code abc12345",
              "token-value-code-abc12345",
              "token_value_code_abc12345"]:
        assert _screen(c), c


def test_r30_filler_holdout_generative():
    # Independent hold-out for B-BIND-R30: seed disjoint from
    # the main cross and from seed 303261; hold-out subjects
    # and random pure-letter values.
    rnd = random.Random(303312)
    subjects = ["passwd", "passkey", "credentials",
                "sessionkey", "masterkey", "cookie", "bearer"]
    fillers = ["value", "code", "string", "text"]
    misjudged = []
    for _ in range(300):
        s = rnd.choice(subjects)
        sep = rnd.choice((" ", "_", "-"))
        n = rnd.randint(0, 3)
        glue = "".join(sep + rnd.choice(fillers)
                       for _ in range(n))
        word = "".join(rnd.choice(string.ascii_lowercase)
                       for _ in range(rnd.randint(3, 10)))
        if word in fillers:
            continue
        op = rnd.choice(("=", ": ", "=>", " is "))
        if not _screen(f"{s}{glue}{op}{word}"):
            misjudged.append(("explicit", s, glue, op, word))
        # Adjacency in space form: a long hyphenated random
        # string is judged by the strong-shape layer, which
        # is not the adjacency expectation under test here
        # (hyphen/underscore adjacency allow is in the main
        # cross above).
        spaced = " ".join([s] + [f for f in
                                 glue.replace("_", " ")
                                 .replace("-", " ").split()]
                          + [word])
        if _screen(spaced):
            misjudged.append(("adjacency", spaced))
    assert misjudged == [], misjudged[:10]


def test_r30_read_path_sentinel_literal():
    # B-READ-R30: a stored literal "[redacted]" failing its
    # field consistency check must degrade with a note, never
    # read fresh/pickable; fields whose consistency rule the
    # literal satisfies keep their ordinary verdict.
    now = _now()
    ttl = quota_sync._ttl()
    for name in ("account_ref", "source"):
        view = quota_sync._view(
            _view_row(**{name: "[redacted]"}), now, ttl)
        assert view["degraded"] is True, (name, view)
        assert view["status"] == "unknown", (name, view)
        assert view[name] == "[redacted]", (name, view)
        assert f"{name} invalid (redacted)" in view["error"], view
    # Split stop-loss: "[redacted]" brackets are outside the
    # provider/unit charset, so the literal now degrades as
    # invalid there too; agent_id keeps its ordinary verdict.
    for name in ("provider", "unit"):
        view = quota_sync._view(
            _view_row(**{name: "[redacted]"}), now, ttl)
        assert view["degraded"] is True, (name, view)
        assert view[name] == "[redacted]", (name, view)
        assert f"{name} invalid (redacted)" in view["error"], view
    view = quota_sync._view(
        _view_row(agent_id="[redacted]"), now, ttl)
    assert view["degraded"] is False, view
    assert view["agent_id"] == "[redacted]", view
    # Combination: non-text field plus sentinel literal in a
    # consistency-checked field notes both, once each.
    view = quota_sync._view(
        _view_row(provider=12345, source="[redacted]"),
        now, ttl)
    assert view["degraded"] is True, view
    assert view["status"] == "unknown", view
    assert "provider not text" in view["error"], view
    assert "source invalid (redacted)" in view["error"], view
    assert view["error"].count("provider") == 1, view
    assert "12345" not in json.dumps(view)


def test_r30_reserved_prefix_reason_order(client):
    # M-TEXT-R30: shape failure reports the format reason even
    # when the value also carries a reserved prefix; only a
    # shape-compliant reserved value reports the prefix reason.
    for ref in ["sk-" + "_" * 21, "rk-" + "A" * 21,
                "sk-" + "a" * 30]:
        out = quota_sync.sync("tenant-a", [
            _row("fast", 0.5, account_ref=ref)])
        assert out["synced"] == 0, (ref, out)
        assert out["rejected"][0]["reason"] == _FORMAT_REASON, out
    out = quota_sync.sync("tenant-a", [
        _row("fast", 0.5, account_ref="sk-" + "a" * 21)])
    assert out["rejected"][0]["reason"] == _PREFIX_REASON, out


def test_r32_span_binding_cross():
    # B-BIND-R31: segment layer keeps span explicitness.
    # Expectations derived from the N2/N3 grammar: subject
    # (strong/weak/compound) x separator family (space/_/-/
    # camelCase/mixed) x filler count x operator-preceding
    # punctuation x operator x value -- explicit operator in
    # the subject-to-value span refuses any token; the same
    # dimensions without an operator refuse only a structural
    # value, pure-letter adjacency passes.
    subjects = ["token", "secret", "password", "key", "auth"]
    fillers = ["value", "code", "string", "text"]
    reject, allow = [], []
    for s in subjects:
        for family in (" ", "_", "-", "camel", "mixed"):
            for n in (0, 1, 2, 3):
                if family == "camel":
                    head = s + "".join(
                        f.capitalize()
                        for f in fillers[:n])
                elif family == "mixed":
                    head = s + "".join(
                        (f.capitalize() if k % 2 == 0
                         else "_" + f)
                        for k, f in enumerate(fillers[:n]))
                else:
                    head = s + "".join(
                        family + f for f in fillers[:n])
                for pre in ("", " ", "-", "_", ".", ",", ";",
                            "|", "+", "{}", "<>", '""'):
                    for op in ("=banana", "=>banana",
                               ": banana", "==banana",
                               ":=banana", " is banana",
                               " are banana",
                               " equals banana",
                               " was banana", "是banana",
                               "为banana", "=abc12345"):
                        reject.append(f"{head}{pre}{op}")
                # Adjacency, no operator: pure-letter passes,
                # structural refuses (segment layer). Long
                # camel heads are opaque-shaped on their own
                # (retained strong-shape layer), so the allow
                # expectation applies below that length.
                if len(head) < 20:
                    allow.append(f"{head} banana")
                reject.append(f"{head} abc12345")
    # Compound subjects across separator families.
    for head in ("api_key", "apiKey", "api-key_value",
                 "apiKeyValue", "access_token",
                 "accessTokenValue", "client_secret",
                 "clientSecretValue", "access-token-code"):
        for op in ("=banana", ": banana", " is banana",
                   ",=banana", " == banana"):
            reject.append(f"{head}{op}")
        allow.append(f"{head} banana")
    # Checklist named surface + bracketed filler forms.
    reject += [
        "tokenValue=banana", "TokenValue=banana",
        "tokenVALUE=banana", "secretCode: banana",
        "passwordValue=banana", "apiKeyValue=banana",
        "tokenValueCode=banana", "accessTokenValue=banana",
        "clientSecretValue=banana",
        '{"tokenValue": "banana"}', "tokenValue_code=banana",
        "token_valueCode=banana", "tokenValue-code=banana",
        "token-valueCode=banana", "token{value}=banana",
        "token<value>=banana", "{token_value}=banana",
        "token_value}=banana", 'token_value""=banana',
        "token == banana", "token := banana",
        "token = = banana", "tokenValue=code",
        "token,=value", "tokenValue is code",
        "token = (banana)", "token(value)=banana"]
    allow += [
        "token count = 42", "token_data=banana",
        "token value banana", "tokenValue banana",
        "Secret Manager", "token-abcdefgh",
        "token = -- banana",
        "token -> banana", "token values = banana",
        "token value data = banana", "secret window: banana"]
    escapes = [c for c in reject if not _screen(c)]
    assert escapes == [], \
        f"{len(escapes)}/{len(reject)} escapes: {escapes[:10]}"
    false_blocks = [c for c in allow if _screen(c)]
    assert false_blocks == [], \
        f"{len(false_blocks)}/{len(allow)} false blocks: " \
        f"{false_blocks[:10]}"


def test_r32_span_holdout_generative():
    # Independent hold-out for B-BIND-R31: seed disjoint from
    # the main cross and from 303261/303312; hold-out
    # subjects, random separator family / filler count /
    # operator-preceding punctuation / operator / value.
    rnd = random.Random(303432)
    subjects = ["passwd", "passkey", "credentials",
                "sessionkey", "masterkey", "cookie", "bearer",
                "privatekey", "signingkey"]
    fillers = ["value", "code", "string", "text"]
    misjudged = []
    for _ in range(600):
        s = rnd.choice(subjects)
        family = rnd.choice((" ", "_", "-", "camel", "mixed"))
        n = rnd.randint(0, 3)
        chosen = [rnd.choice(fillers) for _ in range(n)]
        if family == "camel":
            head = s + "".join(f.capitalize() for f in chosen)
        elif family == "mixed":
            head = s + "".join(
                (f.capitalize() if k % 2 == 0 else "_" + f)
                for k, f in enumerate(chosen))
        else:
            head = s + "".join(family + f for f in chosen)
        word = "".join(rnd.choice(string.ascii_lowercase)
                       for _ in range(rnd.randint(3, 10)))
        if word in fillers:
            continue
        pre = rnd.choice(("", " ", "-", "_", ".", ",", ";",
                          "|", "+", "{}", "<>", '""', "#",
                          "@", "~"))
        op = rnd.choice(("=", "=>", ": ", "==", ":=",
                         " is ", " are ", " equals ",
                         " was ", "是", "为"))
        if not _screen(f"{head}{pre}{op}{word}"):
            misjudged.append(
                ("explicit", head, pre, op, word))
        if len(head) < 20 and _screen(f"{head} {word}"):
            misjudged.append(("adjacency", head, word))
    assert misjudged == [], misjudged[:10]


def test_r33_glued_vocab_cross():
    # B-BIND-R32: a letter run that decomposes completely
    # into the closed subject/filler/copula vocabulary is
    # split at those word boundaries (any case pattern),
    # then the r32 span rule decides unchanged. Dimensions:
    # subject (strong/weak/compound) x glued filler count
    # x case pattern (lower/upper/mixed/alternating) x
    # operator-preceding punctuation x operator; filler+
    # filler glue behind a separated subject; glued
    # adjacency (pure-letter passes, structural refuses).
    subjects = ["token", "secret", "password", "cookie",
                "bearer", "credential", "credentials",
                "apikey", "accesstoken", "clientsecret",
                "passkey", "authkey", "sessionkey",
                "key", "keys", "auth", "oauth", "session",
                "cred", "creds", "pass", "pin", "otp", "pw"]
    fillers = ["value", "code", "string", "text"]

    def case_forms(words):
        glued = "".join(words)
        return [
            glued,
            glued.upper(),
            words[0].upper() + "".join(words[1:]),
            words[0] + "".join(w.upper() for w in words[1:]),
            words[0].capitalize() + "".join(words[1:]),
            "".join(c.upper() if i % 2 else c
                    for i, c in enumerate(glued)),
        ]

    reject, allow = [], []
    for s in subjects:
        for n in (1, 2, 3):
            words = [s] + fillers[:n]
            for head in case_forms(words):
                for pre in ("", " ", "-", "_", ".", ",",
                            ";", "|", "+", "{}", "<>",
                            '""', "]", "`"):
                    for op in ("=banana", "=>banana",
                               ": banana", "==banana",
                               ":=banana", " is banana",
                               " are banana",
                               " equals banana",
                               " was banana", "是banana",
                               "为banana", "=abc12345"):
                        reject.append(f"{head}{pre}{op}")
                # Glued adjacency: pure-letter passes
                # (below the retained opaque-shape length),
                # structural refuses.
                if len(head) < 20:
                    allow.append(f"{head} banana")
                reject.append(f"{head} abc12345")
                reject.append(f"{head}-ufa62518")
    # Filler+filler glue behind a separated subject, and
    # subject+filler glue behind a separated compound
    # first part.
    for s in ("token", "secret", "auth", "key"):
        for pair in (("value", "code"), ("code", "text"),
                     ("string", "text"), ("text", "value"),
                     ("value", "value")):
            for head in case_forms(list(pair)):
                reject.append(f"{s} {head}=banana")
                reject.append(f"{s},{head},== banana")
                reject.append(f"{s} {head} abc12345")
                allow.append(f"{s} {head} banana")
    for head in ("access tokenvalue", "api keyvalue",
                 "client secretcode", "bearer tokenvalue",
                 "session cookievalue", "pass wordvalue",
                 "private keycode", "valuetoken",
                 "codetexttoken", "tokensecret"):
        reject.append(f"{head}=banana")
        if len(head) < 20:
            allow.append(f"{head} banana")
    # Glued copula is itself the explicit binding:
    # token is value / token value is, filler bound.
    reject += ["tokenisvalue banana",
               "tokenvalueis banana",
               "tokenisvalue=banana",
               "tokenvalueis=banana"]
    # Checklist named surface.
    reject += [
        "TOKENVALUE=banana", "tokenvalue=banana",
        "secretcode=banana",
        "authstringText` = yrqosfkov",
        "CookieStringCodetext]=aipkpkpqz",
        "ACCESSTOKENTEXTVALUETEXT,== dkx",
        "cookiestring-ufa62518",
        "tokenvalue1=banana", "passwordishunter2",
        "tokenisabc123", "apikeyisXYZ"]
    # Cannot fully decompose -> never split; benign
    # compounds and whole descriptive forms pass, as do
    # bare subject+filler glue (no bound value) and the
    # recorded weak glued-digit limit.
    allow += [
        "tokenvalue banana", "tokenizer=banana",
        "monkey=banana", "secretary=banana",
        "secretariat=banana", "tokens", "tokens=banana",
        "auth0=banana", "oauth2=banana", "key123456",
        "tokenvalues=banana", "secretcodes=banana",
        "tokenissue=banana", "keycode", "authcode",
        "keyvalue", "codetext", "valuecode"]
    escapes = [c for c in reject if not _screen(c)]
    assert escapes == [], \
        f"{len(escapes)}/{len(reject)} escapes: {escapes[:10]}"
    false_blocks = [c for c in allow if _screen(c)]
    assert false_blocks == [], \
        f"{len(false_blocks)}/{len(allow)} false blocks: " \
        f"{false_blocks[:10]}"


def test_r33_glued_vocab_holdout_generative():
    # Independent hold-out for B-BIND-R32: seed disjoint
    # from the main cross and from 303261/303312/303432;
    # hold-out subjects, random glued filler sequence and
    # case pattern, operator-preceding punctuation,
    # operator and value. Explicit glued binding refuses;
    # glued adjacency refuses only a structural value.
    rnd = random.Random(303533)
    subjects = ["passwd", "passphrase", "passcode",
                "refreshtoken", "authtoken", "privatekey",
                "secretkey", "accesskey", "masterkey",
                "signingkey", "encryptionkey", "pwd",
                "pswd"]
    fillers = ["value", "code", "string", "text"]
    misjudged = []
    for _ in range(800):
        s = rnd.choice(subjects)
        chosen = [rnd.choice(fillers)
                  for _ in range(rnd.randint(1, 3))]
        words = [s] + chosen
        glued = "".join(words)
        form = rnd.randrange(6)
        if form == 0:
            head = glued
        elif form == 1:
            head = glued.upper()
        elif form == 2:
            head = s.upper() + "".join(chosen)
        elif form == 3:
            head = s + "".join(w.upper() for w in chosen)
        elif form == 4:
            head = s.capitalize() + "".join(chosen)
        else:
            head = "".join(
                c.upper() if i % 2 else c
                for i, c in enumerate(glued))
        word = "".join(rnd.choice(string.ascii_lowercase)
                       for _ in range(rnd.randint(3, 10)))
        if word in fillers:
            continue
        pre = rnd.choice(("", " ", "-", "_", ".", ",", ";",
                          "|", "+", "{}", "<>", '""', "#",
                          "@", "~", "]", "`"))
        op = rnd.choice(("=", "=>", ": ", "==", ":=",
                         " is ", " are ", " equals ",
                         " was ", "是", "为"))
        if not _screen(f"{head}{pre}{op}{word}"):
            misjudged.append(
                ("explicit", head, pre, op, word))
        if len(head) < 20 and _screen(f"{head} {word}"):
            misjudged.append(("adjacency", head, word))
        if not _screen(f"{head}-{word}12345"):
            misjudged.append(("structural", head, word))
    assert misjudged == [], misjudged[:10]


def test_r34_digit_boundary_and_leet_cross():
    # B-BIND-R33a: digit<->letter boundary segmentation in
    # the single spanned-segment pipeline. Dimensions:
    # digit prefix length x strong/weak subject x
    # operator/copula x value, digit infix before the
    # subject, benign digit identifiers and the weak
    # glued-digit limit on the allow face.
    # B-BIND-R33b: leet 1->l beside 1->i, plain and
    # aggressive, subject and filler positions.
    strong = ["token", "secret", "password", "cookie",
              "bearer", "credential", "credentials",
              "apikey", "accesstoken", "clientsecret",
              "passkey", "authkey", "sessionkey", "pwd"]
    weak = ["key", "keys", "auth", "oauth", "session",
            "cred", "creds", "pass", "pin", "otp", "pw"]
    reject, allow = [], []
    for s in strong + weak:
        for prefix in ("1", "9", "12", "123", "2024",
                       "value1", "abc123", "sha256",
                       "x9y8"):
            for op in ("=banana", "=>banana", ": banana",
                       "==banana", ":=banana",
                       " is banana", " are banana",
                       " equals banana", " was banana",
                       "是banana", "为banana"):
                reject.append(f"{prefix}{s}{op}")
            reject.append(f"{prefix}{s} abc12345")
            reject.append(f"{prefix}{s}value=banana")
            reject.append(f"{prefix}{s}code is banana")
            if s in weak:
                allow.append(f"{prefix}{s} banana")
    # Checklist named surface.
    reject += [
        "1token=banana", "value1token=banana",
        "abc123token=banana", "9password=banana",
        "sha256token=banana", "1token is banana",
        "value1secretcode=banana", "3cookie=banana",
        "1key=banana", "1auth=banana", "2session=banana",
        "oauth2token=banana", "auth0token=banana",
        "auth0secret=banana", "password1=banana",
        "1key abc12345", "1token abc12345",
        "auth1key=banana", "api1key=banana",
        "client1secret=banana", "keyvalue1=banana"]
    allow += [
        "oauth2=banana", "auth0=banana", "sha256=banana",
        "gpt4=banana", "v2=banana", "claude3=banana",
        "key123456", "key2=banana", "session2=banana",
        "key2value=banana", "1key banana",
        "auth0value=banana", "oauth2value=banana",
        "auth0code=banana", "gpt4o=banana",
        "claude3opus=banana", "sha256sum=banana",
        "StrongPass1=banana", "valuekey1=banana",
        "oauth2 flow", "auth0 tenant", "window-2024",
        "secret-window-2024", "token window 2024"]
    # Leet alternation: 1->l in subject and filler
    # positions, 1->i kept, both plain (between letters)
    # and aggressive (edge) forms, case patterns.
    reject += [
        "c1ientsecret=banana", "credentia1s=banana",
        "t0kenva1ue=banana", "va1uetoken=banana",
        "c1ientsecretvalue=banana", "p1nvalue=banana",
        "C1IENTSECRET=banana", "CREDENTIA1S=banana",
        "tokenva1ue=banana", "secretc0de=banana",
        "va1ue token=banana", "c0detoken=banana",
        "credentia1=banana", "1c1ientsecret=banana",
        "2credentia1s=banana", "sess10n=banana",
        "ap1key=banana", "passw0rd=banana",
        "c1ient secret=banana", "c1ientsecret is banana"]
    allow += [
        "c1ient=banana", "va1ue=banana", "g1t4=banana",
        "s1gnature=banana", "auth0=banana",
        "oauth2=banana", "window-2024"]
    escapes = [c for c in reject if not _screen(c)]
    assert escapes == [], \
        f"{len(escapes)}/{len(reject)} escapes: {escapes[:10]}"
    false_blocks = [c for c in allow if _screen(c)]
    assert false_blocks == [], \
        f"{len(false_blocks)}/{len(allow)} false blocks: " \
        f"{false_blocks[:10]}"


def test_r34_digit_leet_holdout_generative():
    # Independent hold-out for B-BIND-R33a/R33b: seed
    # disjoint from the main cross and from
    # 303261/303312/303432/303533; random digit prefix,
    # subject, operator and value for the digit family,
    # and random 1-substitution (i-position or l-position)
    # in subject/filler for the leet family.
    rnd = random.Random(303634)
    subjects = ["passwd", "passphrase", "passcode",
                "refreshtoken", "authtoken", "privatekey",
                "secretkey", "accesskey", "masterkey",
                "signingkey", "encryptionkey", "pswd",
                "token", "secret", "cookie"]
    misjudged = []
    for _ in range(800):
        s = rnd.choice(subjects)
        prefix = "".join(
            rnd.choice(string.digits + string.ascii_lowercase)
            for _ in range(rnd.randint(1, 6)))
        if not any(c.isdigit() for c in prefix):
            prefix += rnd.choice(string.digits)
        # The prefix must end in a digit so the subject is
        # reached across a digit boundary, and must not
        # itself end in a subject/filler word.
        if prefix[-1].isalpha():
            prefix += rnd.choice(string.digits)
        word = "".join(rnd.choice(string.ascii_lowercase)
                       for _ in range(rnd.randint(3, 10)))
        op = rnd.choice(("=", "=>", ": ", "==", ":=",
                         " is ", " are ", " equals ",
                         " was ", "是", "为"))
        if not _screen(f"{prefix}{s}{op}{word}"):
            misjudged.append(
                ("digit", prefix, s, op, word))
        # Leet: substitute one i or l in subject+filler
        # with 1; the matching fold must recover it.
        filler = rnd.choice(
            ("value", "code", "string", "text", ""))
        glued = s + filler
        spots = [i for i, c in enumerate(glued)
                 if c in "il"]
        if spots:
            i = rnd.choice(spots)
            leet = glued[:i] + "1" + glued[i + 1:]
            if not _screen(f"{leet}{op}{word}"):
                misjudged.append(
                    ("leet", leet, op, word))
    assert misjudged == [], misjudged[:10]


def test_r35_mixed_ambiguous_boundary_leet_cross():
    # B-BIND-R34a: mixed ambiguous glyphs (1/!/|) in one
    # token -- i-positions and l-positions coexist, the
    # guided per-run DP fold chooses each position
    # independently. Dimensions: subject+filler word x
    # glyph per ambiguous position x operator; adjacency
    # with a pure-letter token stays descriptive.
    import itertools
    reject, allow = [], []
    for word in ("pinvalue", "credentialvalue",
                 "clientsecretvalue", "pincredential",
                 "valuepin", "credentialpin",
                 "signingkeyvalue", "privatekeyvalue",
                 "sessionkeyvalue", "cookievalue",
                 "pinstring", "credentialstring"):
        spots = [i for i, c in enumerate(word) if c in "il"]
        for glyphs in itertools.product("1!|", repeat=len(spots)):
            spelled = list(word)
            for i, g in zip(spots, glyphs):
                spelled[i] = g
            spelled = "".join(spelled)
            reject += [f"{spelled}=banana",
                       f"{spelled} is banana",
                       f"{spelled} abc12345"]
    # Checklist named surface (a).
    reject += [
        "cr3d3nt141=banana", "p1nva1ue=banana",
        "p1ncredentia1=banana", "va1uep1n=banana",
        "cr3d3nt141value=banana", "p1ncredentia!=banana",
        "c1ientsecret=banana", "p1nvalue=banana",
        "t0kenva1ue=banana"]
    allow += ["p!n banana", "c!ientsecret banana",
              "p|n banana", "c|ientsecret banana",
              "p1n banana", "token banana"]
    # B-BIND-R34b: boundary digit segment x continuous /
    # tail leet subject. Dimensions: boundary segment
    # (incl. 0/73/130) x leet subject x prefix/suffix x
    # filler; identifier protections keep their verdicts.
    for subject in ("s35510n", "p455w0rd", "credentia1",
                    "va1uecredentia1", "c1ientsecret",
                    "t0ken", "s3cr3t", "c00kie", "b34r3r",
                    "p1n", "53ss10nkey", "cr3d3nt141"):
        for boundary in ("0", "8", "9", "73", "130", "42"):
            reject += [
                f"{boundary}{subject}=banana",
                f"{subject}{boundary}=banana",
                f"{boundary}{subject}value=banana",
                f"{subject}value{boundary}=banana"]
    # Checklist named surface (b).
    reject += [
        "73s35510nkey=banana", "s35510nkey73=banana",
        "73p455w0rd=banana", "p455w0rd73=banana",
        "8va1uecredentia1=banana",
        "va1uecredentia1130=banana", "1s35510n=banana",
        "s35510n9=banana", "credentia10=banana",
        "s35510n0=banana", "0va1uecredentia1=banana",
        "73t0ken=banana", "73token=banana",
        "token73=banana"]
    allow += [
        "oauth2=banana", "auth0=banana", "sha256=banana",
        "gpt4=banana", "claude3=banana", "pass2=banana",
        "key2=banana", "session2=banana", "key123456",
        "4uth0=banana", "04uth2=banana",
        "window-2024", "secret-window-2024",
        "auth0value=banana", "oauth2value=banana"]
    # B-BIND-R34c: !->l and | in the glyph closed set,
    # dual-mapped on every route; filler alone and
    # descriptive spellings stay allowed.
    reject += [
        "c!ientsecret=banana", "credentia!s=banana",
        "va!uetoken=banana", "c!ientsecretvalue=banana",
        "p!n=banana", "s!gningkey=banana",
        "c|ientsecret=banana", "credentia|s=banana",
        "va|uetoken=banana", "p|n=banana",
        "s|gningkey=banana", "token|value=banana"]
    allow += [
        "c1ient=banana", "va1ue=banana", "1value=banana",
        "4code=banana", "3text=banana",
        "s1gnature=banana", "g1t4=banana",
        "tokenizer=banana", "secretary=banana"]
    escapes = [c for c in reject if not _screen(c)]
    assert escapes == [], \
        f"{len(escapes)}/{len(reject)} escapes: {escapes[:10]}"
    false_blocks = [c for c in allow if _screen(c)]
    assert false_blocks == [], \
        f"{len(false_blocks)}/{len(allow)} false blocks: " \
        f"{false_blocks[:10]}"
    # Performance bound: multi-ambiguous long tokens stay
    # near-linear (guided DP is linear in run length, no
    # per-position combination enumeration).
    for value in ("p1nva1ue" * 16 + "=banana",
                  "1!|" * 42 + "=banana",
                  "cr3d3nt141va1uep1n" * 6 + "=banana",
                  "a1" * 64 + "=banana"):
        start = time.time()
        _screen(value)
        assert time.time() - start < 1, value[:24]


def test_r35_mixed_leet_holdout_generative():
    # Independent hold-out for B-BIND-R34a/b/c: seed
    # disjoint from the main cross and from
    # 303261/303312/303432/303533/303634; random subject +
    # filler with every i/l position randomly spelled
    # 1/!/|, random deterministic leet, random boundary
    # digit segment on either side, explicit binding.
    rnd = random.Random(303735)
    subjects = ["password", "passwd", "passphrase",
                "passcode", "passkey", "apikey",
                "accesstoken", "refreshtoken", "authtoken",
                "clientsecret", "privatekey", "secretkey",
                "accesskey", "masterkey", "signingkey",
                "encryptionkey", "sessionkey", "authkey",
                "secret", "token", "credential",
                "credentials", "cookie", "bearer",
                "session", "pin"]
    deterministic = {"o": "0", "e": "3", "a": "4",
                     "s": "5", "t": "7", "b": "8"}
    misjudged = []
    for _ in range(800):
        glued = rnd.choice(subjects) + rnd.choice(
            ("value", "code", "string", "text", ""))
        spelled = []
        for c in glued:
            if c in "il":
                spelled.append(rnd.choice("1!|"))
            elif c in deterministic and rnd.random() < 0.7:
                spelled.append(deterministic[c])
            else:
                spelled.append(c)
        spelled = "".join(spelled)
        boundary = rnd.choice(
            ("", "0", "8", "9", "73", "130", "42", "2024"))
        if rnd.random() < 0.5:
            spelled = boundary + spelled
        else:
            spelled = spelled + boundary
        op = rnd.choice(("=", "=>", ": ", "== ", " is ",
                         " equals ", "是", "为"))
        word = "".join(rnd.choice(string.ascii_lowercase)
                       for _ in range(rnd.randint(3, 10)))
        if not _screen(f"{spelled}{op}{word}"):
            misjudged.append((spelled, op, word))
    assert misjudged == [], misjudged[:10]


def test_r36_separator_split_and_standard_leet_cross():
    # B-BIND-R35a: separator-split subjects. Dimensions:
    # every subject x every split position x separator
    # {- _ . /} x plain/leet spelling, long chains, and
    # double splits on short subjects; adjacency with a
    # pure-letter token stays descriptive, the protection
    # surface keeps its verdicts.
    import itertools
    reject, allow = [], []
    leet = {"o": "0", "e": "3", "a": "4", "s": "5",
            "t": "7", "b": "6", "g": "9", "i": "1",
            "l": "1"}
    subjects = (list(quota_sync._STRONG_SUBJECTS)
                + list(quota_sync._WEAK_SUBJECTS))
    for subject in subjects:
        spelled = "".join(leet.get(c, c) for c in subject)
        for sep in "-_./":
            for i in range(1, len(subject)):
                reject += [
                    f"{subject[:i]}{sep}{subject[i:]}=banana",
                    f"{spelled[:i]}{sep}{spelled[i:]}=banana"]
            reject.append(sep.join(subject) + "=banana")
            if len(subject) <= 8:
                for i, j in itertools.combinations(
                        range(1, len(subject)), 2):
                    reject.append(
                        f"{subject[:i]}{sep}{subject[i:j]}"
                        f"{sep}{subject[j:]}=banana")
    # Checklist named surface (a) + sibling separators.
    reject += [
        "t-oken=banana", "se-cret=banana",
        "enc-ryptionkey=banana", "cr3d3nt-141=banana",
        "t-o-k-e-n=banana", "t oken = banana",
        "pass*word=banana", "t-oken-value=banana",
        "token-va-lue=banana", "cli-ent-secret=banana",
        "ke-y=banana", "se-cret abc123",
        "cr3-d3n7!41svalu3=banana",
        "c|!en/ts3cr37=banana",
        "encrypt10nk3y/va|/u3=banana"]
    allow += [
        "se-cret banana", "t-oken banana", "ke-y banana",
        "tokenizer=banana", "token-izer=banana",
        "to-ken-izer=banana", "secretary=banana",
        "sec-retary=banana", "example.com/token",
        "example.com/to-ken", "path/to/secret",
        "secret-window-2024", "secret-window=banana",
        "t-oken-window=banana", "oauth2=banana",
        "auth0=banana", "au-th0=banana",
        "ses-sion2=banana", "key6=banana"]
    # B-BIND-R35b: 6->b / 9->g standard mappings in the
    # deterministic set, word-initial included; digit-
    # segment exemptions judged on the original spelling.
    for word in subjects + ["bearervalue", "signingvalue",
                            "signingkeyvalue"]:
        for ch, rep in (("b", "6"), ("g", "9")):
            spots = [i for i, c in enumerate(word) if c == ch]
            for r in range(1, len(spots) + 1):
                for combo in itertools.combinations(spots, r):
                    spelled = list(word)
                    for i in combo:
                        spelled[i] = rep
                    reject.append(
                        "".join(spelled) + "=banana")
    reject += ["6earer=banana", "6earervalue=banana",
               "si9nin9=banana", "signing=banana"]
    allow += [
        "sha256=banana", "sha-256=banana", "ipv6=banana",
        "win1999=banana", "1999 token", "gpt4=banana",
        "pass2=banana", "session2=banana",
        "key123456", "key123456=banana",
        "signing banana", "signing ceremony"]
    escapes = [c for c in reject if not _screen(c)]
    assert escapes == [], \
        f"{len(escapes)}/{len(reject)} escapes: {escapes[:10]}"
    false_blocks = [c for c in allow if _screen(c)]
    assert false_blocks == [], \
        f"{len(false_blocks)}/{len(allow)} false blocks: " \
        f"{false_blocks[:10]}"
    # Performance bound: long split chains and many-segment
    # descriptive text stay near-linear (reassembly DP is
    # bounded by concat length, no subsequence explosion).
    for value in ("t-" * 60 + "oken=banana",
                  "a-" * 60 + "=banana",
                  "x " * 60 + "=banana",
                  "-".join("credentialvalue") + "=banana"):
        start = time.time()
        _screen(value)
        assert time.time() - start < 1, value[:24]


def test_r36_split_leet_holdout_generative():
    # Independent hold-out for B-BIND-R35a/b: seed disjoint
    # from the main cross and from 303261/303312/303432/
    # 303533/303634/303735; random subject + filler, random
    # deterministic leet (6/9 included) and ambiguous
    # glyphs, 1-3 random separator splits, explicit
    # binding. Benign compounds split the same way stay
    # allowed.
    rnd = random.Random(303836)
    subjects = [s for s in quota_sync._STRONG_SUBJECTS]
    deterministic = {"o": "0", "e": "3", "a": "4",
                     "s": "5", "t": "7", "b": "6",
                     "g": "9"}
    misjudged = []
    for _ in range(800):
        glued = rnd.choice(subjects) + rnd.choice(
            ("value", "code", "string", "text", ""))
        spelled = []
        for c in glued:
            if c in "il" and rnd.random() < 0.7:
                spelled.append(rnd.choice("1!|"))
            elif c in deterministic and rnd.random() < 0.7:
                spelled.append(deterministic[c])
            else:
                spelled.append(c)
        spelled = "".join(spelled)
        cuts = sorted(rnd.sample(
            range(1, len(spelled)),
            min(len(spelled) - 1, rnd.randint(1, 3))))
        pieces, prev = [], 0
        for cut in cuts:
            pieces.append(spelled[prev:cut])
            prev = cut
        pieces.append(spelled[prev:])
        split = pieces[0]
        for piece in pieces[1:]:
            split += rnd.choice("-_./") + piece
        op = rnd.choice(("=", "=>", ": ", "== ", " is ",
                         " equals ", "是", "为"))
        word = "".join(rnd.choice(string.ascii_lowercase)
                       for _ in range(rnd.randint(3, 10)))
        if not _screen(f"{split}{op}{word}"):
            misjudged.append((split, op, word))
    for _ in range(200):
        benign = rnd.choice(
            ("tokenizer", "secretary", "secretariat"))
        cut = rnd.randint(1, len(benign) - 1)
        split = (benign[:cut] + rnd.choice("-_./")
                 + benign[cut:])
        if _screen(f"{split}=banana"):
            misjudged.append(("benign", split))
    assert misjudged == [], misjudged[:10]


# Separator alphabet by Unicode general category
# (B-TEST-R36): every entry's category is asserted in
# the matrix, so the dimension is the category, not a
# character list. ASCII non-operator punctuation rides
# the same categories (Po/Sk).
_R37_SEPARATORS = {
    "Pd": "‐‑‒–—―",
    "Pc": "‿⁀⁔",
    "Po": "·•‧・、。;,.#%&?¡¿′″",
    "Sm": "∕⁄⧵⧸~+×÷→",
    "Sk": "^`¨¯´¸",
    "Sc": "€£¥¢",
    "So": "©®°",
    "Zs": "      　",
    "Zl": " ",
    "Zp": " ",
}


def test_r37_unicode_separator_gap_cross():
    # B-BIND-R36a: gap membership by Unicode category.
    # Dimensions: every subject x every split position x
    # one separator per category, plus every separator in
    # every category on the named subjects, long chains,
    # glyph-gap dual reading, and the protection surface.
    import unicodedata
    for category, seps in _R37_SEPARATORS.items():
        for sep in seps:
            assert unicodedata.category(sep) == category, (
                sep, category)
            assert quota_sync._is_separator_gap_char(sep), sep
    # Value-boundary exclusion set stays closed: operators
    # and ASCII quotes by character, brackets/quotes by
    # category, letters/numbers never separators.
    for ch in "=:<>\"'":
        assert not quota_sync._is_separator_gap_char(ch), ch
    for ch in "()[]{}«»‹›“”‘’":
        assert not quota_sync._is_separator_gap_char(ch), ch
    for ch in "aZ09为是":
        assert not quota_sync._is_separator_gap_char(ch), ch
    subjects = (list(quota_sync._STRONG_SUBJECTS)
                + list(quota_sync._WEAK_SUBJECTS))
    representatives = [seps[0]
                       for seps in _R37_SEPARATORS.values()]
    reject, allow = [], []
    for subject in subjects:
        for sep in representatives:
            for i in range(1, len(subject)):
                reject.append(
                    f"{subject[:i]}{sep}{subject[i:]}=banana")
    for seps in _R37_SEPARATORS.values():
        for sep in seps:
            for subject in ("token", "secret", "password",
                            "credential", "apikey"):
                for i in range(1, len(subject)):
                    reject.append(
                        f"{subject[:i]}{sep}"
                        f"{subject[i:]}=banana")
            reject.append(sep.join("token") + "=banana")
    # Checklist named surface + ASCII siblings + glyph-gap
    # dual reading (glyph as separator, glyph as spelling).
    reject += [
        "t–oken=banana", "t·oken=banana", "t•oken=banana",
        "t∕oken=banana", "t;oken=banana", "t,oken=banana",
        "t#oken=banana", "t%oken=banana", "t^oken=banana",
        "t&oken=banana", "t`oken=banana",
        "t!oken=banana", "t@oken=banana", "t$oken=banana",
        "t|oken=banana", "pass!word=banana",
        "cr3-d3n7!41svalu3=banana", "se;cret abc123",
        "cli;ent-secret=banana", "t–o–k–e–n=banana"]
    allow += [
        "se;cret banana", "t–oken banana", "ke·y banana",
        "tokenizer=banana", "token-izer=banana",
        "to-ken-izer=banana", "secretary=banana",
        "sec;retary=banana", "example.com/token",
        "example.com/to-ken", "path/to/secret",
        "secret-window-2024", "secret-window=banana",
        "oauth2=banana", "auth0=banana", "au-th0=banana",
        "ses-sion2=banana", "sha256=banana", "gpt4=banana",
        "pass2=banana", "session2=banana",
        "key123456=banana", "signing banana"]
    escapes = [c for c in reject if not _screen(c)]
    assert escapes == [], \
        f"{len(escapes)}/{len(reject)} escapes: {escapes[:10]}"
    false_blocks = [c for c in allow if _screen(c)]
    assert false_blocks == [], \
        f"{len(false_blocks)}/{len(allow)} false blocks: " \
        f"{false_blocks[:10]}"
    for value in ("t–" * 60 + "oken=banana",
                  "x; " * 40 + "=banana"):
        start = time.time()
        _screen(value)
        assert time.time() - start < 1, value[:24]


def test_r37_separator_holdout_generative():
    # Independent hold-out for B-BIND-R36a: seed disjoint
    # from 303261/303312/303432/303533/303634/303735/
    # 303836; separators drawn by category, random subject
    # + filler, random leet, 1-3 splits, explicit binding.
    # Benign compounds split the same way stay allowed.
    rnd = random.Random(303937)
    subjects = [s for s in quota_sync._STRONG_SUBJECTS]
    deterministic = {"o": "0", "e": "3", "a": "4",
                     "s": "5", "t": "7", "b": "6",
                     "g": "9"}
    all_seps = "".join(_R37_SEPARATORS.values())
    misjudged = []
    for _ in range(800):
        glued = rnd.choice(subjects) + rnd.choice(
            ("value", "code", "string", "text", ""))
        spelled = []
        for c in glued:
            if c in "il" and rnd.random() < 0.7:
                spelled.append(rnd.choice("1!|"))
            elif c in deterministic and rnd.random() < 0.7:
                spelled.append(deterministic[c])
            else:
                spelled.append(c)
        spelled = "".join(spelled)
        cuts = sorted(rnd.sample(
            range(1, len(spelled)),
            min(len(spelled) - 1, rnd.randint(1, 3))))
        pieces, prev = [], 0
        for cut in cuts:
            pieces.append(spelled[prev:cut])
            prev = cut
        pieces.append(spelled[prev:])
        split = pieces[0]
        for piece in pieces[1:]:
            split += rnd.choice(all_seps) + piece
        op = rnd.choice(("=", "=>", ": ", "== ", " is ",
                         " equals ", "是", "为"))
        word = "".join(rnd.choice(string.ascii_lowercase)
                       for _ in range(rnd.randint(3, 10)))
        if not _screen(f"{split}{op}{word}"):
            misjudged.append((split, op, word))
    # Benign splits use non-whitespace separators only:
    # a whitespace split leaves a whole subject segment
    # explicitly bound to the value (token izer=banana),
    # which the explicit layer refuses by design.
    benign_seps = "".join(
        seps for category, seps in _R37_SEPARATORS.items()
        if category not in ("Zs", "Zl", "Zp"))
    for _ in range(200):
        benign = rnd.choice(
            ("tokenizer", "secretary", "secretariat"))
        cut = rnd.randint(1, len(benign) - 1)
        split = (benign[:cut] + rnd.choice(benign_seps)
                 + benign[cut:])
        if _screen(f"{split}=banana"):
            misjudged.append(("benign", split))
    assert misjudged == [], misjudged[:10]


def test_r38_trailing_glyph_copula_value_and_cap_cross():
    # B-BIND-R37a/b/c: trailing-gap glyph family,
    # copula-word-as-value family, variant-cap padding
    # family. Dimensions cross split position, trailing
    # gap form, operator, filler, and padding length on
    # both sides of the retired 512 bound.
    subjects = (list(quota_sync._STRONG_SUBJECTS)
                + list(quota_sync._WEAK_SUBJECTS))
    reject, allow = [], []
    # (a) Last letter spelled by a trailing-gap glyph:
    # stem split at every position, glyph in every
    # trailing gap form, every operator spelling.
    glyph_last = {"credential": "!", "credentials": "$",
                  "pass": "$"}
    trailing_forms = ("{g}", "-{g}", "{g}-", " {g} ",
                      "{g}{g}", "–{g}", "{g}–{g}")
    for subject, glyph in glyph_last.items():
        stem = subject[:-1]
        for cut in range(1, len(stem)):
            split = stem[:cut] + "-" + stem[cut:]
            for form in trailing_forms:
                tail = form.format(g=glyph)
                for op in ("=", "为", ": ", "=>"):
                    reject.append(f"{split}{tail}{op}banana")
    reject += [
        "cr-3d3n7!4!为sjje", "cr-3d3n7!4!=sjje",
        "cr3-d3n7!4!为banana", "cr-3d3n7!4 ! = sjje",
        "cr-3d3n7!4!!=sjje", "cr-3d3n7!4–!=sjje",
        "cr-3d3n7!4! abc12345", "credentia-!=banana",
        "cr-3d3n7!4!中文=banana"]
    allow += [
        "tok!enizer=banana", "secre!tary=banana",
        "tokenizer!=banana", "secretary!=banana",
        "secre-tary!=banana", "tok-enizer!=banana",
        "user@example.com", "price $5 token",
        "cr-3d3n7!4! banana", "t-oken! banana",
        "password is", "pass;word is"]
    # (b) Copula word as the only bound value, and a
    # copula character as the only tail value.
    for subject in subjects:
        split = subject[:2] + "-" + subject[2:]
        for copula in ("is", "are", "equals", "was"):
            for op in ("=", ":", "=>", "==", "为", "是"):
                reject.append(f"{split}{op}{copula}")
                reject.append(f"{split} value{op}{copula}")
            allow.append(f"{split} {copula}")
            allow.append(f"{split} value {copula}")
            allow.append(f"{split}=-- {copula}")
        for tail in ("=是", "=为", "为是", "是为",
                     " value=是", " code=为", "=中文"):
            reject.append(split + tail)
        allow += [split + "是", split + "为",
                  split + "=", split + "=。"]
    reject += [
        "t-oken=was", "t-oken为was", "t-oken是is",
        "se-cret=was", "t-oken value=was", "t-oken=是",
        "t-oken=为", "t-oken=are", "t-oken=equals",
        "pass;word为was", "pass;word为是"]
    # (c) Padding across the retired variant bound:
    # split and whole subjects at total lengths on both
    # sides of 512, head padding, and the other two
    # families under padding.
    for subject in subjects:
        split = subject[:2] + "-" + subject[2:]
        for total in (511, 512, 513, 600, 2000):
            pad = total - len(split) - len("=banana")
            reject.append(split + "=banana" + "x" * pad)
            pad = total - len(subject) - len("=banana")
            reject.append(subject + "=banana" + "x" * pad)
    reject += [
        "t–oken=banana" + "x" * 500,
        "t-oken=banana" + "x" * 600,
        "x" * 600 + " t-oken=banana",
        "cr-3d3n7!4!=sjje" + "x" * 600,
        "t-oken=was" + " x" * 300]
    allow += ["banana" + "x" * 600,
              "secret-window-2024" + "x" * 600]
    escapes = [c for c in reject if not _screen(c)]
    assert escapes == [], \
        f"{len(escapes)}/{len(reject)} escapes: " \
        f"{[c[:60] for c in escapes[:10]]}"
    false_blocks = [c for c in allow if _screen(c)]
    assert false_blocks == [], \
        f"{len(false_blocks)}/{len(allow)} false " \
        f"blocks: {[c[:60] for c in false_blocks[:10]]}"
    # M-PERF-R37 retest: separator-dense cold shapes
    # stay bounded by the concatenation window.
    for value in ("t-" * 255, "a-" * 255,
                  "t-o-k-e-n-" * 60):
        quota_sync._segment_binding_hit.cache_clear()
        quota_sync._reassembled_subject.cache_clear()
        quota_sync._concat_prefix_possible.cache_clear()
        start = time.time()
        _screen(value)
        assert time.time() - start < 1, value[:24]


def test_r38_trailing_copula_cap_holdout_generative():
    # Independent hold-out for B-BIND-R37a/b/c: seed
    # disjoint from 303261/303312/303432/303533/303634/
    # 303735/303836/303937. Each round draws one of the
    # three families at random; benign compounds and
    # operator-free copula adjacency stay allowed.
    rnd = random.Random(304038)
    subjects = list(quota_sync._STRONG_SUBJECTS)
    misjudged = []
    for _ in range(800):
        subject = rnd.choice(subjects)
        cut = rnd.randint(1, len(subject) - 1)
        split = subject[:cut] + rnd.choice("-–·;_") \
            + subject[cut:]
        family = rnd.randrange(3)
        if family == 0 and subject[-1] in "ls":
            glyph = "!" if subject[-1] == "l" else "$"
            stem = subject[:-1]
            cut = rnd.randint(1, len(stem) - 1)
            split = stem[:cut] + "-" + stem[cut:]
            tail = rnd.choice(
                (glyph, "-" + glyph, glyph + "-",
                 " " + glyph + " ", glyph * 2))
            case = split + tail + rnd.choice(
                ("=", "为", ": ")) + "banana"
        elif family == 1:
            case = split + rnd.choice(
                ("", " value", " code")) \
                + rnd.choice(("=", ":", "为", "是")) \
                + rnd.choice(
                    ("is", "are", "equals", "was",
                     "是", "为"))
        else:
            case = split + "=banana" + "x" * rnd.randint(
                480, 900)
        if not _screen(case):
            misjudged.append(case[:80])
    for _ in range(200):
        benign = rnd.choice(
            ("tokenizer", "secretary", "secretariat"))
        cut = rnd.randint(1, len(benign) - 1)
        split = benign[:cut] + "-" + benign[cut:]
        case = rnd.choice((
            split + "!=banana",
            split + " was",
            split + " value was"))
        if _screen(case):
            misjudged.append(("benign", case))
    assert misjudged == [], misjudged[:10]


# --- Split stop-loss (2026-12-20, r38 FAIL trigger) ---
# Stripped surface: binding-layer completion (per-glyph
# dual-reading alignment, B-BIND-R38a) is NOT in this head.
# provider/unit charset allowlist makes the R37 three
# families + R38a mixed-reading family unreachable on the
# write path (format-rejection evidence below) and redacted
# on read; the binding layer stays as defense in depth and
# its current escapes are pinned strict-xfail, one case per
# pin, so completing the binding layer turns them XPASS-red
# and forces pin removal. Follow-up card carries the
# binding-layer completion under design v2.6.1 对照.

_SPLIT_ESCAPES = [
    "credentia@!=banana",          # mixed: @ deleted, ! -> l
    "credentia$!=banana",          # mixed: $ deleted, ! -> l
    "credentia@$!=banana",         # two deletion glyphs + fold
    "cred-entia@!=banana",         # split subject + mixed
    "credentia@!=was",             # copula value cross
    "credentia@!=是",              # CJK copula value cross
    "cred-entia@@@@@@@!=banana",   # 7 glyphs (under 8-cap)
    "cred-entia@@@@@@@@!=banana",  # 8 glyphs (at cap)
    "cred-entia@@@@@@@@@!=banana",  # 9 glyphs (past cap)
    "cr3d3n7!4@l=sjje",            # inter-segment mixed
]


@pytest.mark.parametrize("case", _SPLIT_ESCAPES,
                         ids=[f"escape-{i}" for i in range(
                             len(_SPLIT_ESCAPES))])
@pytest.mark.xfail(
    strict=True,
    reason="split pin B-BIND-R38a: binding layer mixed-reading "
           "escape, unreachable via provider/unit charset; "
           "remove pin when dual-reading alignment lands")
def test_split_binding_escape_pin(case):
    # The pin asserts the binding layer SHOULD refuse; today
    # it escapes (xfail). Asserting the exact predicate (not
    # just any failure) keeps the pin from going hollow.
    assert _screen(case) is True, case


def test_split_provider_unit_charset_format_evidence(client):
    # Format-rejection evidence: every stripped family is
    # outside the charset/length gate for BOTH fields, and
    # sync refuses it (exact reason class, nothing stored).
    families = _SPLIT_ESCAPES + [
        "cred-entia-!=banana",        # R37a trailing glyph
        "cr-3d3n7!4!=banana",         # R37a inter-segment
        "t-oken=was",                 # R37b copula value
        "t-oken=是",                   # R37b copula char value
        "se-cret=equals",             # R37b whole subject
        "t-oken=banana" + "x" * 90,   # R37c padding > 64
        "token=banana" + "x" * 600,   # R37c past 512
        "credentia@!=banana" + "x" * 600,
        "token：banana",               # fullwidth colon operator
        "token＝banana",               # fullwidth equals
        "user@example.com",           # @ outside charset
        "Acme: Cloud",                # colon vendor boundary
        "Provider+Plus",              # + outside charset
        "100% Cloud",                 # % outside charset
        "云服务商",                     # CJK outside charset
        "Provider\tCloud",            # tab outside charset
    ]
    for value in families:
        for name in ("provider", "unit"):
            assert not quota_sync._provider_unit_format_ok(
                name, value), (name, value[:40])
    for i, value in enumerate(families):
        out = quota_sync.sync("tenant-a", [_row(
            "fast", 0.5, account_ref=f"acc-split-{i}",
            provider=value)])
        assert out["synced"] == 0, (value[:40], out)
        reason = out["rejected"][0]["reason"]
        assert ("format invalid" in reason
                or "secret-shaped" in reason
                or "too long" in reason), (value[:40], reason)
        assert value[:24] not in reason or len(value) <= 24
    stored = json.dumps(quota_sync.snapshots("tenant-a"))
    assert "credentia" not in stored
    # Length boundaries exactly at / past the caps.
    ok_provider = "Abcd " * 12 + "Abcd"      # 64 chars
    ok_unit = "ab " * 10 + "ab"              # 32 chars
    assert len(ok_provider) == 64 and len(ok_unit) == 32
    assert quota_sync._provider_unit_format_ok(
        "provider", ok_provider)
    assert quota_sync._provider_unit_format_ok("unit", ok_unit)
    assert not quota_sync._provider_unit_format_ok(
        "provider", ok_provider + "x")
    assert not quota_sync._provider_unit_format_ok(
        "unit", ok_unit + "x")
    out = quota_sync.sync("tenant-a", [_row(
        "fast", 0.5, account_ref="acc-split-cap",
        provider=ok_provider + "x")])
    assert out["rejected"][0]["reason"] == (
        "provider format invalid: use ASCII letters, digits, "
        "space, . _ - / ( ) only, at most 64 chars"), out
    out = quota_sync.sync("tenant-a", [_row(
        "fast", 0.5, account_ref="acc-split-cap2",
        unit=ok_unit + "x")])
    assert out["rejected"][0]["reason"] == (
        "unit format invalid: use ASCII letters, digits, "
        "space, . _ - / ( ) only, at most 32 chars"), out
    # Empty legal; padded / spaces-only stored forms are
    # non-conforming (write path strips).
    assert quota_sync._provider_unit_format_ok("provider", "")
    for value in (" provider", "provider ", "   "):
        assert not quota_sync._provider_unit_format_ok(
            "provider", value), repr(value)


def test_split_legitimate_baseline_no_false_blocks(client):
    # Real provider names + units inside the charset sync
    # cleanly (wuse re-measures this baseline in split scope,
    # including the colon-name boundary pinned above).
    providers = [
        "OpenAI", "Anthropic", "Google Cloud",
        "Google Cloud (GCP)", "Amazon Web Services",
        "Microsoft Azure", "xAI", "DeepSeek", "Alibaba Cloud",
        "Volcano Engine", "Fireworks AI", "AMD Developer Cloud",
        "Ant Digital", "MiniMax", "Moonshot AI (Kimi)",
        "Zhipu AI", "Baidu Cloud", "Tencent Cloud",
        "Oracle Cloud Infrastructure (OCI)", "IBM watsonx",
        "Hugging Face", "Together AI", "Groq", "Mistral AI",
        "Cohere", "Perplexity", "OpenRouter", "SiliconCloud",
        "token-manager", "Secret Manager", "example",
    ]
    units = ["tokens", "requests", "credits", "USD", "points",
             "tokens/day", "req/min", "tokens (input)",
             "vCPU hours", "characters", ""]
    rows = [_row("fast", 0.5, account_ref=f"acc-base-{i}",
                 provider=p, unit=units[i % len(units)])
            for i, p in enumerate(providers)]
    out = quota_sync.sync("tenant-a", rows)
    assert out["synced"] == len(rows), out
    assert out["rejected"] == [], out


def test_split_read_path_charset_redaction():
    now = _now()
    ttl = quota_sync._ttl()
    for name, value in [("provider", "Acme: Cloud"),
                        ("provider", "credentia@!=banana"),
                        ("provider", "p" * 65),
                        ("unit", "tokens/day:"),
                        ("unit", "u" * 33),
                        ("provider", " padded"),
                        ("unit", "   ")]:
        view = quota_sync._view(
            _view_row(**{name: value}), now, ttl)
        assert view["degraded"] is True, (name, value, view)
        assert view[name] == "[redacted]", (name, view)
        assert f"{name} invalid (redacted)" in view["error"], \
            view
        if value.strip():
            assert value.strip() not in json.dumps(view)
    # Secret-shaped keeps its pinned note (order preserved).
    view = quota_sync._view(
        _view_row(provider="token=banana"), now, ttl)
    assert "provider secret-shaped (redacted)" in view["error"]
    # Legit stored labels read back undegraded.
    view = quota_sync._view(
        _view_row(provider="Google Cloud (GCP)",
                  unit="tokens/day"), now, ttl)
    assert view["degraded"] is False, view
    assert view["provider"] == "Google Cloud (GCP)"


def test_split_mixed_reading_holdout_format_coverage():
    # B-TEST-R38: mixed-reading family (deletion positions x
    # fold positions x glyph-run length 1-12 spanning the
    # 8-cap) covered by format rejection; seed disjoint from
    # 304038 and all prior holdout seeds.
    rnd = random.Random(304139)
    checked = 0
    for _ in range(800):
        glyphs = "".join(rnd.choice("@$!|")
                         for _ in range(rnd.randint(1, 12)))
        stem = rnd.choice(
            ("credentia", "cred-entia", "passwor", "secre"))
        case = stem + glyphs + rnd.choice(
            ("=banana", "=was", ": banana", "=是"))
        for name in ("provider", "unit"):
            assert not quota_sync._provider_unit_format_ok(
                name, case), (name, case)
        checked += 1
    assert checked == 800


def test_split_tail_operator_value_linear():
    # M-PERF-R38: semantics pinned, pure-operator tail linear.
    for value, expected in [
            ("=banana", True), ("=-- was", False),
            ("==banana", True), ("=-- =banana", True),
            ("=。", False), ("=--", False), ("为是", True),
            ("= -- x", False), ("", False), ("banana", False)]:
        assert quota_sync._tail_operator_value(
            value, 0) is expected, value
    start = time.time()
    assert quota_sync._tail_operator_value(
        "=" * 10000, 0) is False
    assert time.time() - start < 1
