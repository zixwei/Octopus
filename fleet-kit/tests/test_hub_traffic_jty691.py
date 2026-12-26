"""Hub traffic root-cause fix (card #jty691).

D->V->test map (M7):
D1 ETag/304: V1 test_etag_304_roundtrip_and_empty_list,
  V2 test_etag_changes_on_nested_change, V3 test_etag_cross_identity,
  V4 test_etag_agent_vs_tenant, M1 test_unauthenticated_beats_304,
  test_if_none_match_forms_and_garbage, test_volatile_fields_excluded
D2 incremental: V5 test_updated_after_tiebreak_advance,
  V6 test_updated_after_validation_matrix,
  V7 test_since_cursor_incremental
D3 default page: V8 test_default_limit_50_and_boundaries
D4 gzip: V9 test_gzip_floor_and_304_no_encoding
D5 rate limit: V10 test_rate_limit_bucket_and_304_exempt,
  test_rate_limit_per_credential_isolation
D6 client: flutter test/api_etag_cache_test.dart (M5)
D7 counters: V11 test_ops_traffic_auth_and_counters
Pattern route /tasks/{id}/messages (2026-12-25):
  test_task_messages_etag_304_and_change,
  test_task_messages_pattern_boundaries,
  test_task_messages_auth_and_tenant_beat_304,
  test_task_messages_since_query_etag,
  test_task_messages_rate_limit_and_counter_template
V12 regression: existing tasks/deliveries/events/watch suites in CI.
Degradation (M7): test_malformed_body_etag_never_500,
  test_limiter_fault_fails_open.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest
from fastapi.testclient import TestClient

from app import config, main, storage, traffic


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "traffic.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setattr(config, "DATABASE_PATH", str(db_path))
    storage.init_db()
    main.app.dependency_overrides[main.require_api_key] = lambda: {
        "tenant_id": "t-traffic", "agent_id": None}
    main.app.dependency_overrides[main.require_agent_auth] = lambda: {
        "tenant_id": "t-traffic", "agent_id": "agent-a"}
    traffic.BUCKET._state.clear()
    yield
    main.app.dependency_overrides.clear()


@pytest.fixture()
def client():
    with TestClient(main.app) as c:
        yield c


def _seed_tasks(n=5, tenant="t-traffic", same_second=False):
    with storage.connect() as conn:
        for i in range(n):
            ts = ("2026-01-01T00:00:00Z" if same_second
                  else f"2026-01-0{i + 1}T00:00:00Z")
            conn.execute(
                "INSERT INTO tasks (task_id, tenant_id, agent_id, title,"
                " status, created_at, updated_at) VALUES (?,?,?,?,?,?,?)",
                (f"task-{i}", tenant, "agent-a", f"t{i}", "working",
                 ts, ts))
        conn.commit()


def test_etag_304_roundtrip_and_empty_list(client):
    r = client.get("/tasks")
    assert r.status_code == 200 and r.json() == []
    etag = r.headers["etag"]
    assert etag.startswith('W/"')
    assert r.headers["cache-control"] == "private, no-cache"
    r2 = client.get("/tasks", headers={"If-None-Match": etag})
    assert r2.status_code == 304 and r2.content == b""
    assert r2.headers["etag"] == etag
    assert "content-encoding" not in r2.headers
    assert "content-type" not in r2.headers


def test_etag_changes_on_nested_change(client):
    _seed_tasks(2)
    etag = client.get("/tasks").headers["etag"]
    with storage.connect() as conn:
        conn.execute("UPDATE tasks SET title='changed' "
                     "WHERE task_id='task-1'")
        conn.commit()
    r = client.get("/tasks", headers={"If-None-Match": etag})
    assert r.status_code == 200 and r.headers["etag"] != etag


def test_etag_cross_identity(client):
    _seed_tasks(2)
    etag = client.get("/tasks").headers["etag"]
    main.app.dependency_overrides[main.require_api_key] = lambda: {
        "tenant_id": "t-other", "agent_id": None}
    r = client.get("/tasks", headers={"If-None-Match": etag})
    assert r.status_code == 200 and r.json() == []


def test_etag_agent_vs_tenant(client):
    _seed_tasks(2)
    # Non-participant task: tenant sees 3 rows, agent-a sees 2,
    # so the tenant ETag must not 304 the agent view (V4).
    with storage.connect() as conn:
        conn.execute(
            "INSERT INTO tasks (task_id, tenant_id, agent_id, title,"
            " status, created_at, updated_at) VALUES (?,?,?,?,?,?,?)",
            ("task-x", "t-traffic", "agent-b", "x", "working",
             "2026-01-01T00:00:00Z", "2026-01-01T00:00:00Z"))
        conn.commit()
    tenant_etag = client.get("/tasks").headers["etag"]
    main.app.dependency_overrides[main.require_api_key] = lambda: {
        "tenant_id": "t-traffic", "agent_id": "agent-a"}
    r = client.get("/tasks", headers={"If-None-Match": tenant_etag})
    assert r.status_code == 200
    assert len(r.json()) == 2


def test_unauthenticated_beats_304(client):
    _seed_tasks(1)
    etag = client.get("/tasks").headers["etag"]
    main.app.dependency_overrides.clear()
    r = client.get("/tasks", headers={"If-None-Match": etag,
                                      "X-API-Key": "bogus-key-value"})
    assert r.status_code == 401


def test_if_none_match_forms_and_garbage(client):
    _seed_tasks(1)
    etag = client.get("/tasks").headers["etag"]
    strong = etag[2:]
    for header in (etag, strong, f'"other", {etag}', "*"):
        r = client.get("/tasks", headers={"If-None-Match": header})
        assert r.status_code == 304, header
    for header in ("garbage", 'W/"deadbeef"', ""):
        r = client.get("/tasks", headers={"If-None-Match": header})
        assert r.status_code == 200, header


def test_volatile_fields_excluded():
    a = traffic.etag_for_body(
        b'{"id":1,"last_seen":"2026-01-01T00:00:00Z",'
        b'"nested":{"now":1,"v":2}}')
    b = traffic.etag_for_body(
        b'{"nested":{"v":2,"now":999},"last_seen":"2027-01-01",'
        b'"id":1}')
    assert a == b
    c = traffic.etag_for_body(b'{"id":1,"nested":{"v":3}}')
    assert c != a
    # Minor (wuse): timing fields must not churn the ETag.
    assert traffic.etag_for_body(
        b'{"id":1,"duration_ms":5,"elapsed_ms":1}') == \
        traffic.etag_for_body(
            b'{"id":1,"duration_ms":999,"elapsed_ms":2}')


def test_malformed_body_etag_never_500():
    assert traffic.etag_for_body(b"not json{{{").startswith('W/"')
    assert traffic.etag_for_body(b"").startswith('W/"')
    assert not traffic.if_none_match_matches("{{{", 'W/"x"')


def test_updated_after_tiebreak_advance(client):
    _seed_tasks(5, same_second=True)
    cursor = traffic.encode_updated_cursor("2026-01-01T00:00:00Z",
                                           "task-1")
    r = client.get("/tasks", params={"updated_after": cursor,
                                     "limit": 2})
    assert r.status_code == 200
    assert [t["task_id"] for t in r.json()] == ["task-2", "task-3"]
    assert r.headers["x-has-more"] == "true"
    nxt = r.headers["x-next-cursor"]
    r2 = client.get("/tasks", params={"updated_after": nxt})
    assert [t["task_id"] for t in r2.json()] == ["task-4"]
    # Bare ISO form: everything strictly after that second.
    r3 = client.get("/tasks", params={
        "updated_after": "2025-12-31T00:00:00Z"})
    assert len(r3.json()) == 5


def test_updated_after_validation_matrix(client):
    _seed_tasks(1)
    bad = ["garbage", "2026-01-01T00:00:00",  # no timezone
           "2999-01-01T00:00:00Z", "u1.!!!notbase64"]
    for value in bad:
        r = client.get("/tasks", params={"updated_after": value})
        assert r.status_code == 422, value
    r = client.get("/tasks?updated_after=2026-01-01T00:00:00Z"
                   "&updated_after=2026-01-02T00:00:00Z")
    assert r.status_code == 422
    r = client.get("/tasks", params={
        "updated_after": "2026-01-01T00:00:00Z",
        "before_task_id": "task-0"})
    assert r.status_code == 422


def _seed_deliveries(n=4):
    with storage.connect() as conn:
        cols = [r[1] for r in conn.execute(
            "PRAGMA table_info(deliveries)").fetchall()]
        for i in range(n):
            row = {"delivery_id": f"del-{i}",
                   "tenant_id": "t-traffic", "kind": "task",
                   "last_attempt_at": "2026-01-01T00:00:00Z",
                   "recipient_agent_id": "agent-a",
                   "task_id": f"task-{i}", "ref_id": f"ref-{i}",
                   "status": "pending",
                   "created_at": "2026-01-01T00:00:00Z",
                   "updated_at": "2026-01-01T00:00:00Z"}
            row = {k: v for k, v in row.items() if k in cols}
            conn.execute(
                f"INSERT INTO deliveries ({','.join(row)}) "
                f"VALUES ({','.join('?' * len(row))})",
                tuple(row.values()))
        conn.commit()


def test_since_cursor_incremental(client):
    _seed_deliveries(4)
    r = client.get("/deliveries/mine", params={"since_cursor": 0,
                                               "limit": 2})
    assert r.status_code == 200 and len(r.json()) == 2
    cursors = [d["cursor"] for d in r.json()]
    assert cursors == sorted(cursors)  # ascending incremental
    nxt = r.headers["x-next-cursor"]
    r2 = client.get("/deliveries/mine",
                    params={"since_cursor": nxt})
    assert len(r2.json()) == 2
    assert all(d["cursor"] > int(nxt) for d in r2.json())
    r3 = client.get("/deliveries/mine", params={
        "since_cursor": 0, "before_cursor": 1})
    assert r3.status_code == 422
    r4 = client.get("/deliveries/mine?since_cursor=0&since_cursor=1")
    assert r4.status_code == 422


def test_default_limit_50_and_boundaries(client):
    _seed_tasks(51)
    r = client.get("/tasks")
    assert len(r.json()) == 50
    assert r.headers["x-total-count"] == "51"
    assert r.headers["x-has-more"] == "true"
    assert len(client.get("/tasks", params={"limit": 50}).json()) == 50
    assert len(client.get("/tasks", params={"limit": 500}).json()) == 51
    for bad in ("0", "-1", "501", "abc"):
        assert client.get("/tasks",
                          params={"limit": bad}).status_code == 422


def test_gzip_floor_and_304_no_encoding(client):
    _seed_tasks(20)
    r = client.get("/tasks", headers={"Accept-Encoding": "gzip"})
    assert r.headers.get("content-encoding") == "gzip"
    etag = r.headers["etag"]
    r2 = client.get("/tasks", headers={"Accept-Encoding": "gzip",
                                       "If-None-Match": etag})
    assert r2.status_code == 304
    assert "content-encoding" not in r2.headers


def test_rate_limit_bucket_and_304_exempt(client, monkeypatch):
    _seed_tasks(1)
    monkeypatch.setattr(traffic, "BUCKET",
                        traffic.TokenBucket(capacity=2,
                                            refill_per_second=0.001))
    h = {"X-API-Key": "cred-one"}
    assert client.get("/tasks", headers=h).status_code == 200
    etag = client.get("/tasks", headers=h).headers["etag"]
    # 304 does not consume the bucket.
    for _ in range(5):
        assert client.get("/tasks", headers={
            **h, "If-None-Match": etag}).status_code == 304
    r = client.get("/tasks", headers=h)
    assert r.status_code == 429
    assert int(r.headers["retry-after"]) >= 1


def test_rate_limit_per_credential_isolation(client, monkeypatch):
    _seed_tasks(1)
    monkeypatch.setattr(traffic, "BUCKET",
                        traffic.TokenBucket(capacity=1,
                                            refill_per_second=0.001))
    assert client.get("/tasks", headers={
        "X-API-Key": "cred-a"}).status_code == 200
    assert client.get("/tasks", headers={
        "X-API-Key": "cred-a"}).status_code == 429
    assert client.get("/tasks", headers={
        "X-API-Key": "cred-b"}).status_code == 200
    # Exempt route never limited by this bucket.
    assert client.get("/tasks/counts", headers={
        "X-API-Key": "cred-a"}).status_code == 200


def test_limiter_fault_fails_open(client, monkeypatch):
    _seed_tasks(1)

    class Boom:
        def consume(self, key, now=None):
            raise RuntimeError("limiter down")

    monkeypatch.setattr(traffic, "BUCKET", Boom())
    assert client.get("/tasks").status_code == 200


def test_ops_traffic_auth_and_counters(client):
    _seed_tasks(3)
    client.get("/tasks")
    etag = client.get("/tasks").headers["etag"]
    client.get("/tasks", headers={"If-None-Match": etag})
    # No operator credential: dependency is not overridden here.
    r = client.get("/ops/traffic")
    assert r.status_code in (401, 403)
    main.app.dependency_overrides[main.require_operator_auth] = \
        lambda: {"auth_kind": "operator"}
    r = client.get("/ops/traffic")
    assert r.status_code == 200
    body = r.json()
    assert body["uptime_seconds"] >= 0
    row = body["routes"]["/tasks"]
    assert row["requests"] >= 3
    assert row["not_modified_304"] >= 1
    assert row["identity_bytes"] > 0
    assert "wire_bytes_estimate" in row
    assert all("{id}" in k or "task-" not in k
               for k in body["routes"])


def test_if_none_match_present_counter_deltas(client):
    """Zero-304 fix: /ops/traffic distinguishes "client never sent
    If-None-Match" from "sent but mismatched" per route template,
    recording no raw ETag/user/tenant."""
    _seed_tasks(1)

    def row():
        return traffic.COUNTERS.snapshot()["routes"].get(
            "/tasks", {"requests": 0, "not_modified_304": 0,
                       "if_none_match_present": 0})

    before = row()
    etag = client.get("/tasks").headers["etag"]  # no INM sent
    mid = row()
    assert mid["requests"] - before["requests"] == 1
    assert mid["if_none_match_present"] \
        - before["if_none_match_present"] == 0
    # Sent but mismatched: present +1, 304 flat, full 200 body.
    r = client.get("/tasks",
                   headers={"If-None-Match": 'W/"mismatch"'})
    assert r.status_code == 200
    after_mismatch = row()
    assert after_mismatch["if_none_match_present"] \
        - mid["if_none_match_present"] == 1
    assert after_mismatch["not_modified_304"] \
        - mid["not_modified_304"] == 0
    # Sent and matching: present +1 and 304 +1.
    r = client.get("/tasks", headers={"If-None-Match": etag})
    assert r.status_code == 304
    after_match = row()
    assert after_match["if_none_match_present"] \
        - after_mismatch["if_none_match_present"] == 1
    assert after_match["not_modified_304"] \
        - after_mismatch["not_modified_304"] == 1
    # The raw ETag value never lands in the counters snapshot.
    assert etag not in str(traffic.COUNTERS.snapshot())
    # /ops/traffic exposes the field on the route row.
    main.app.dependency_overrides[main.require_operator_auth] = \
        lambda: {"auth_kind": "operator"}
    body = client.get("/ops/traffic").json()
    assert body["routes"]["/tasks"]["if_none_match_present"] >= 2


def test_if_none_match_strict_grammar(client):
    """Zero-304 fix: unquoted entity-tags never match; only *,
    quoted, or W/-quoted candidates can produce a 304."""
    _seed_tasks(1)
    etag = client.get("/tasks").headers["etag"]
    bare = etag[2:].strip('"')
    for header in (bare, f"W/{bare}", f'"{bare}', f'W/"{bare}'):
        r = client.get("/tasks", headers={"If-None-Match": header})
        assert r.status_code == 200, header
    for header in (etag, etag[2:], "*"):
        r = client.get("/tasks", headers={"If-None-Match": header})
        assert r.status_code == 304, header


def test_b1_sse_passthrough_not_buffered():
    """B1 pin: non-polling GET (SSE) first chunk arrives before
    stream end; middleware must not capture."""
    import asyncio

    sent = []

    async def inner(scope, receive, send):
        await send({"type": "http.response.start", "status": 200,
                    "headers": [(b"content-type",
                                 b"text/event-stream")]})
        await send({"type": "http.response.body",
                    "body": b"data: first\n\n", "more_body": True})
        await asyncio.sleep(0.2)
        await send({"type": "http.response.body", "body": b""})

    async def collect(message):
        sent.append(message)

    async def run():
        mw = traffic.TrafficMiddleware(inner)
        task = asyncio.create_task(mw(
            {"type": "http", "method": "GET",
             "path": "/events/stream", "headers": []},
            None, collect))
        await asyncio.sleep(0.05)
        assert len(sent) == 2  # start + first chunk already out
        await task

    asyncio.run(run())


def test_b2_cursor_timezone_forms(client):
    """B2 pin: +08:00 / Z / fractional forms compare by instant."""
    with storage.connect() as conn:
        for tid, ts in (("task-a", "2026-01-01T00:00:00Z"),
                        ("task-b", "2026-01-01T00:00:00.500000+00:00"),
                        ("task-c", "2026-01-01T08:00:01+08:00")):
            conn.execute(
                "INSERT INTO tasks (task_id, tenant_id, agent_id,"
                " title, status, created_at, updated_at)"
                " VALUES (?,?,?,?,?,?,?)",
                (tid, "t-traffic", "agent-a", tid, "working", ts, ts))
        conn.commit()
    # Same instant as task-a in +08:00 form, tiebreak past it.
    cursor = traffic.encode_updated_cursor(
        "2026-01-01T08:00:00+08:00", "task-a")
    r = client.get("/tasks", params={"updated_after": cursor})
    assert [t["task_id"] for t in r.json()] == ["task-b", "task-c"]
    # Bare Z second: fractional row must not be skipped.
    r = client.get("/tasks", params={
        "updated_after": "2026-01-01T00:00:00Z"})
    assert "task-b" in [t["task_id"] for t in r.json()]


def test_b3_route_template_no_id_leak():
    """B3 pin: short ids and unknown paths collapse."""
    assert traffic.route_template("/tasks/jty691") == "/tasks/{id}"
    assert traffic.route_template("/agents/agent-a") == "/agents/{id}"
    assert traffic.route_template("/tasks/task-1") == "/tasks/{id}"
    assert traffic.route_template("/nope/x") == "/{other}"
    assert traffic.route_template("/deliveries/mine") == \
        "/deliveries/mine"
    counters = traffic.TrafficCounters()
    for i in range(300):
        counters.record(f"/unknown-{i}/x", 404, 1, 1)
    assert len(counters.snapshot()["routes"]) == 1


def test_b2_cursor_microsecond_no_skip(client):
    """B2 pin: same-millisecond microsecond gaps + reversed ids.

    julianday() quantized .000100/.000200 to the same float, so the
    later row with the smaller id was skipped forever. Integer
    epoch-microsecond comparison must return it, in exact order,
    and advancing the cursor must neither drop nor repeat rows.
    """
    rows = (("task-z", "2026-01-01T00:00:00.000100+00:00"),
            ("task-a", "2026-01-01T00:00:00.000200+00:00"),
            ("task-b", "2026-01-01T00:00:00.000900Z"),
            ("task-y", "2026-01-01T00:00:00.000001+00:00"),
            ("task-x", "2026-01-01T00:00:00.000010+08:00"),
            ("task-w", "2026-01-01T08:00:00.000050+08:00"))
    with storage.connect() as conn:
        for tid, ts in rows:
            conn.execute(
                "INSERT INTO tasks (task_id, tenant_id, agent_id,"
                " title, status, created_at, updated_at)"
                " VALUES (?,?,?,?,?,?,?)",
                (tid, "t-traffic", "agent-a", tid, "working", ts, ts))
        conn.commit()
    # task-x is 2025-12-31T16:00:00.000010Z (before the cursor);
    # task-w is 2026-01-01T00:00:00.000050Z (also before).
    cursor = traffic.encode_updated_cursor(
        "2026-01-01T00:00:00.000100+00:00", "task-z")
    r = client.get("/tasks", params={"updated_after": cursor})
    assert [t["task_id"] for t in r.json()] == ["task-a", "task-b"]
    # Bare whole-second cursor: microsecond rows after it all return,
    # sorted by exact instant then id (w .000050 < z .000100 ...).
    r = client.get("/tasks", params={
        "updated_after": "2026-01-01T00:00:00Z"})
    assert [t["task_id"] for t in r.json()] == [
        "task-y", "task-w", "task-z", "task-a", "task-b"]
    # Advance one row at a time: no drop, no repeat.
    seen, cur = [], "2026-01-01T00:00:00Z"
    for _ in range(6):
        r = client.get("/tasks", params={
            "updated_after": cur, "limit": 1})
        batch = [t["task_id"] for t in r.json()]
        if not batch:
            break
        seen.extend(batch)
        cur = r.headers["x-next-cursor"]
    assert seen == ["task-y", "task-w", "task-z", "task-a", "task-b"]


def _seed_mixed_forms():
    rows = (("task-z", "2026-01-01T00:00:00.000100+00:00"),
            ("task-a", "2026-01-01T00:00:00.000200+00:00"),
            ("task-b", "2026-01-01T00:00:00.000900z"),
            ("task-y", "2026-01-01T00:00:00.000001+0000"),
            ("task-w", "2026-01-01T08:00:00.000050+08"),
            ("task-c", " 2026-01-01T00:00:00Z "),
            ("task-d", "2026-01-01 00:00:00+00:00"),
            ("task-e", "2026-01-01T00:00:00.5Z"))
    with storage.connect() as conn:
        for tid, ts in rows:
            conn.execute(
                "INSERT INTO tasks (task_id, tenant_id, agent_id,"
                " title, status, created_at, updated_at)"
                " VALUES (?,?,?,?,?,?,?)",
                (tid, "t-traffic", "agent-a", tid, "working",
                 ts, ts))
        conn.commit()
    return ["task-c", "task-d", "task-y", "task-w", "task-z",
            "task-a", "task-b", "task-e"]


def test_b2_walk_limit1_terminates_exact_once(client):
    """B2 pin: limit=1 walk over mixed stored forms + same
    second + microsecond rows returns the full set exactly
    once and terminates (u2 epoch_us composite cursor)."""
    expected = _seed_mixed_forms()
    seen, cur = [], "2025-12-31T00:00:00Z"
    for _ in range(20):
        r = client.get("/tasks", params={
            "updated_after": cur, "limit": 1})
        assert r.status_code == 200
        batch = [t["task_id"] for t in r.json()]
        if not batch:
            break
        seen.extend(batch)
        cur = r.headers["x-next-cursor"]
        assert cur.startswith("u2.")
        if r.headers["x-has-more"] == "false":
            # One more page must be empty: walk terminates.
            r2 = client.get("/tasks", params={
                "updated_after": cur, "limit": 1})
            assert r2.json() == []
            break
    else:
        raise AssertionError("walk did not terminate")
    assert seen == expected


def test_b3_cursor_forms_normalized_or_422(client):
    """B3 pin: +0000/+00/z/spaces/space-separator bare forms
    normalize and return rows (never silent []); garbage,
    naive, future and bad u1/u2 payloads are 422."""
    expected = _seed_mixed_forms()
    for value in ("2026-01-01T00:00:00+0000",
                  "2026-01-01T00:00:00+00",
                  "2026-01-01T00:00:00z",
                  " 2026-01-01T00:00:00Z ",
                  "2026-01-01 00:00:00Z",
                  "2026-01-01T08:00:00+0800"):
        r = client.get("/tasks", params={"updated_after": value})
        assert r.status_code == 200, value
        assert [t["task_id"] for t in r.json()] == expected, value
    for value in ("garbage", "2026-01-01T00:00:00",
                  "2999-01-01T00:00:00Z", "u1.!!!", "u2.!!!",
                  "u2.e30"):
        r = client.get("/tasks", params={"updated_after": value})
        assert r.status_code == 422, value


def test_b4_bounded_fetch_limit_in_sql(client):
    """B4 pin: old cursor over many rows fetches only the page:
    SQL carries LIMIT and the page is exact."""
    with storage.connect() as conn:
        for i in range(500):
            conn.execute(
                "INSERT INTO tasks (task_id, tenant_id, agent_id,"
                " title, status, created_at, updated_at)"
                " VALUES (?,?,?,?,?,?,?)",
                (f"bulk-{i:04d}", "t-traffic", "agent-a", "x",
                 "working", "2025-01-01T00:00:00Z",
                 "2025-01-01T00:00:00Z"))
        conn.commit()
    r = client.get("/tasks", params={
        "updated_after": "2024-01-01T00:00:00Z", "limit": 50})
    assert r.status_code == 200 and len(r.json()) == 50
    assert r.json()[0]["task_id"] == "bulk-0000"
    assert r.headers["x-has-more"] == "true"
    import inspect
    src = inspect.getsource(storage.list_tasks)
    assert "ORDER BY _epoch_us, task_id LIMIT ?" in src


def _insert_message(task_id="task-0", message_id="msg-1",
                    text="hi"):
    import json as _json
    with storage.connect() as conn:
        conn.execute(
            "INSERT INTO messages (idempotency_key, message_id,"
            " event_id, task_id, tenant_id, sender_agent_id,"
            " recipient_agent_id, event_type, payload, created_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)",
            (f"idem-{message_id}", message_id, f"ev-{message_id}",
             task_id, "t-traffic", "agent-a", "console", "note",
             _json.dumps({"text": text}),
             "2026-01-01T00:00:00Z"))
        conn.commit()


def test_task_messages_etag_304_and_change(client):
    """Pattern route: empty list ETags, unchanged poll 304s with
    empty body, a new message changes the ETag and serves 200."""
    _seed_tasks(1)
    r = client.get("/tasks/task-0/messages")
    assert r.status_code == 200 and r.json() == []
    etag = r.headers["etag"]
    assert etag.startswith('W/"')
    assert r.headers["cache-control"] == "private, no-cache"
    r2 = client.get("/tasks/task-0/messages",
                    headers={"If-None-Match": etag})
    assert r2.status_code == 304 and r2.content == b""
    assert r2.headers["etag"] == etag
    _insert_message()
    r3 = client.get("/tasks/task-0/messages",
                    headers={"If-None-Match": etag})
    assert r3.status_code == 200
    assert r3.headers["etag"] != etag
    assert len(r3.json()) == 1
    # Garbage conditional never 500s, serves the body.
    r4 = client.get("/tasks/task-0/messages",
                    headers={"If-None-Match": "garbage"})
    assert r4.status_code == 200


def test_task_messages_pattern_boundaries(client):
    """Only exactly /tasks/{id}/messages is a polling route:
    deeper paths, the bare task read and sibling subroutes keep
    passing through without ETag capture."""
    assert traffic.is_polling_route("/tasks/task-0/messages")
    assert traffic.is_polling_route("/tasks/counts/messages")
    assert not traffic.is_polling_route("/tasks/task-0")
    assert not traffic.is_polling_route("/tasks/messages")
    assert not traffic.is_polling_route(
        "/tasks/task-0/messages/msg-1/receipt")
    assert not traffic.is_polling_route("/tasks/task-0/ledger")
    assert not traffic.is_polling_route("/tasks//messages")
    assert traffic.route_template("/tasks/task-0/messages") == \
        "/tasks/{id}/messages"
    # Two different ids collapse to the one counter template.
    assert traffic.route_template("/tasks/other-9/messages") == \
        traffic.route_template("/tasks/task-0/messages")
    _seed_tasks(1)
    r = client.get("/tasks/task-0/ledger")
    assert "etag" not in r.headers


def test_task_messages_auth_and_tenant_beat_304(client):
    """401/404 beat 304 on the pattern route: an ETag never
    confirms a task to another tenant or an unauthenticated
    caller."""
    _seed_tasks(1)
    etag = client.get("/tasks/task-0/messages").headers["etag"]
    main.app.dependency_overrides[main.require_api_key] = \
        lambda: {"tenant_id": "t-other", "agent_id": None}
    r = client.get("/tasks/task-0/messages",
                   headers={"If-None-Match": etag})
    assert r.status_code == 404
    main.app.dependency_overrides.clear()
    r = client.get("/tasks/task-0/messages",
                   headers={"If-None-Match": etag,
                            "X-API-Key": "bogus-key-value"})
    assert r.status_code == 401


def test_task_messages_since_query_etag(client):
    """The ?since= incremental shape ETags on its own body:
    conditional revalidation 304s, and its ETag differs from
    the bare-list ETag so shapes never cross-304."""
    _seed_tasks(1)
    _insert_message()
    bare_etag = client.get(
        "/tasks/task-0/messages").headers["etag"]
    r = client.get("/tasks/task-0/messages",
                   params={"since": 0})
    assert r.status_code == 200
    since_etag = r.headers["etag"]
    assert since_etag != bare_etag
    r2 = client.get("/tasks/task-0/messages",
                    params={"since": 0},
                    headers={"If-None-Match": since_etag})
    assert r2.status_code == 304 and r2.content == b""
    r3 = client.get("/tasks/task-0/messages",
                    params={"since": 0},
                    headers={"If-None-Match": bare_etag})
    assert r3.status_code == 200


def test_task_messages_rate_limit_and_counter_template(
        client, monkeypatch):
    """Pattern route shares the polling bucket (304 exempt)
    and counts under /tasks/{id}/messages, raw id never in
    the counter keys."""
    _seed_tasks(1)
    before = traffic.COUNTERS.snapshot()["routes"].get(
        "/tasks/{id}/messages", {"requests": 0,
                                  "not_modified_304": 0})
    monkeypatch.setattr(traffic, "BUCKET",
                        traffic.TokenBucket(capacity=1,
                                            refill_per_second=0.001))
    h = {"X-API-Key": "cred-msg"}
    r = client.get("/tasks/task-0/messages", headers=h)
    assert r.status_code == 200
    etag = r.headers["etag"]
    for _ in range(3):
        assert client.get("/tasks/task-0/messages", headers={
            **h, "If-None-Match": etag}).status_code == 304
    r = client.get("/tasks/task-0/messages", headers=h)
    assert r.status_code == 429
    assert int(r.headers["retry-after"]) >= 1
    routes = traffic.COUNTERS.snapshot()["routes"]
    row = routes["/tasks/{id}/messages"]
    assert row["requests"] - before["requests"] == 5
    assert row["not_modified_304"] \
        - before["not_modified_304"] == 3
    assert row["rate_limited_429"] >= 1
    assert all("task-0" not in k for k in routes)


def test_bootstrap_etag_304_and_counter(client):
    """INM0 fix: /bootstrap is a polling route: ETag issued,
    matching If-None-Match 304s, counters record the route."""
    main.app.dependency_overrides[main.require_tenant_auth] = \
        lambda: {"tenant_id": "t-traffic", "agent_id": None}
    before = traffic.COUNTERS.snapshot()["routes"].get(
        "/bootstrap", {"requests": 0, "not_modified_304": 0})
    r = client.get("/bootstrap")
    assert r.status_code == 200
    etag = r.headers["etag"]
    r = client.get("/bootstrap", headers={"If-None-Match": etag})
    assert r.status_code == 304
    row = traffic.COUNTERS.snapshot()["routes"]["/bootstrap"]
    assert row["requests"] - before["requests"] == 2
    assert row["not_modified_304"] - before["not_modified_304"] == 1


def test_caller_split_accounting(client):
    """INM0 fix: counters split desktop/script/anonymous so the
    304 gate is measurable per caller; version value and raw
    credential never recorded, classes are the fixed enum."""
    _seed_tasks(1)

    def crow(caller):
        row = traffic.COUNTERS.snapshot()["routes"].get("/tasks", {})
        return row.get("by_caller", {}).get(caller, {
            "requests": 0, "not_modified_304": 0,
            "if_none_match_present": 0, "gzip_accepted": 0})

    before = {c: crow(c) for c in traffic.CALLER_CLASSES}
    desktop = {"X-Octopus-Client-Version": "0.1.98",
               "X-API-Key": "tenant-key", "Accept-Encoding": "gzip"}
    etag = client.get("/tasks", headers=desktop).headers["etag"]
    assert client.get("/tasks", headers={
        **desktop, "If-None-Match": etag}).status_code == 304
    client.get("/tasks", headers={"X-API-Key": "agent-key"})
    client.get("/tasks")
    after = {c: crow(c) for c in traffic.CALLER_CLASSES}
    assert after["desktop"]["requests"] \
        - before["desktop"]["requests"] == 2
    assert after["desktop"]["not_modified_304"] \
        - before["desktop"]["not_modified_304"] == 1
    assert after["desktop"]["if_none_match_present"] \
        - before["desktop"]["if_none_match_present"] == 1
    assert after["desktop"]["gzip_accepted"] \
        - before["desktop"]["gzip_accepted"] == 2
    assert after["script"]["requests"] \
        - before["script"]["requests"] == 1
    assert after["script"]["if_none_match_present"] \
        - before["script"]["if_none_match_present"] == 0
    assert after["anonymous"]["requests"] \
        - before["anonymous"]["requests"] == 1
    snap = str(traffic.COUNTERS.snapshot())
    assert "0.1.98" not in snap
    assert "tenant-key" not in snap and "agent-key" not in snap
    assert traffic.caller_class(
        {"x-octopus-client-version": "9.9"}) == "desktop"
    assert traffic.caller_class({"x-api-key": "k"}) == "script"
    assert traffic.caller_class({}) == "anonymous"
