"""E2E encrypted sync: envelope crypto, stores, LWW client.

Fast KDF parameters everywhere (iterations=1000); one test pins the
production default so it cannot silently drop.
"""
import copy

import pytest

from app import e2e_sync
from app.e2e_sync import (
    IntegrityError,
    LocalDirBlobStore,
    MalformedEnvelopeError,
    MemoryBlobStore,
    RecordNotFoundError,
    SyncClient,
    SyncError,
    UnsupportedVersionError,
    WebDavBlobStore,
    decrypt_record,
    encrypt_record,
)

FAST = 1000
PASS = "correct horse battery staple"
PAYLOAD = {"note": "fleet memory", "items": [1, 2, 3], "nested": {"ok": True}}


def make_envelope(**overrides):
    kwargs = dict(
        passphrase=PASS, namespace="fleet-memory", record_id="rec-1",
        payload=PAYLOAD, version=3, iterations=FAST,
        updated_at="2026-12-17T00:00:00Z",
    )
    kwargs.update(overrides)
    return encrypt_record(**kwargs)


def test_production_kdf_default_is_owasp_strength():
    assert e2e_sync.KDF_ITERATIONS >= 600_000
    assert e2e_sync.KEY_BYTES == 32  # AES-256


def test_round_trip():
    envelope = make_envelope()
    assert decrypt_record(PASS, envelope) == PAYLOAD
    # Envelope carries no plaintext.
    assert "fleet memory" not in str(envelope)


def test_fresh_nonce_and_salt_each_time():
    a, b = make_envelope(), make_envelope()
    assert a["nonce"] != b["nonce"]
    assert a["ct"] != b["ct"]


def test_wrong_passphrase_raises_integrity():
    with pytest.raises(IntegrityError):
        decrypt_record("wrong passphrase", make_envelope())


def test_tampered_ciphertext_raises_integrity():
    envelope = make_envelope()
    raw = bytearray(e2e_sync._b64d(envelope["ct"], "ct"))
    raw[0] ^= 0x01
    envelope["ct"] = e2e_sync._b64e(bytes(raw))
    with pytest.raises(IntegrityError):
        decrypt_record(PASS, envelope)


@pytest.mark.parametrize("field,value", [
    ("ns", "other-namespace"),
    ("id", "rec-2"),
    ("ver", 99),                       # relay replaying as newer
    ("ts", "2999-01-01T00:00:00Z"),    # relay faking freshness
])
def test_metadata_tamper_breaks_aad(field, value):
    envelope = make_envelope()
    envelope[field] = value
    with pytest.raises(IntegrityError):
        decrypt_record(PASS, envelope)


def test_kdf_downgrade_breaks_aad():
    envelope = make_envelope()
    envelope["kdf"]["iter"] = 1
    with pytest.raises(IntegrityError):
        decrypt_record(PASS, envelope)


def test_expected_record_mismatch():
    envelope = make_envelope()
    with pytest.raises(IntegrityError):
        decrypt_record(PASS, envelope, expect_record_id="rec-2")
    with pytest.raises(IntegrityError):
        decrypt_record(PASS, envelope, expect_namespace="other")


def test_unknown_version_and_kdf():
    envelope = make_envelope()
    envelope["v"] = 99
    with pytest.raises(UnsupportedVersionError):
        decrypt_record(PASS, envelope)
    envelope = make_envelope()
    envelope["kdf"]["name"] = "md5"
    with pytest.raises(UnsupportedVersionError):
        decrypt_record(PASS, envelope)


@pytest.mark.parametrize("mutate", [
    lambda e: e.pop("nonce"),
    lambda e: e.pop("ct"),
    lambda e: e.update(nonce="!!!not-base64!!!"),
    lambda e: e.update(ver=0),
    lambda e: e.update(ns="../escape"),
])
def test_malformed_envelopes(mutate):
    envelope = make_envelope()
    mutate(envelope)
    with pytest.raises((MalformedEnvelopeError, IntegrityError)):
        decrypt_record(PASS, envelope)


def test_encrypt_rejects_bad_inputs():
    with pytest.raises(SyncError):
        make_envelope(payload=["not", "a", "dict"])
    with pytest.raises(SyncError):
        make_envelope(version=0)
    with pytest.raises(SyncError):
        make_envelope(record_id="../escape")
    with pytest.raises(SyncError):
        make_envelope(passphrase="")


def client(store, passphrase=PASS):
    return SyncClient(store, passphrase, "fleet-memory", iterations=FAST)


def test_memory_store_client_lww():
    store = MemoryBlobStore()
    alice = client(store)
    env1 = alice.push("rec-1", {"v": "one"})
    assert env1["ver"] == 1
    env2 = alice.push("rec-1", {"v": "two"})
    assert env2["ver"] == 2
    payload, version, _ = alice.pull("rec-1")
    assert (payload, version) == ({"v": "two"}, 2)
    # Not newer than what we already have -> None, no decrypt needed.
    assert alice.pull_if_newer("rec-1", local_version=2, local_ts=env2["ts"], local_ct=env2["ct"]) is None
    newer = alice.pull_if_newer("rec-1", local_version=1)
    assert newer[0] == {"v": "two"}
    assert store.list_ids("fleet-memory") == ["rec-1"]
    with pytest.raises(RecordNotFoundError):
        alice.pull("missing")


def test_second_device_joins_with_passphrase_only():
    store = MemoryBlobStore()
    client(store).push("rec-1", PAYLOAD)
    # Fresh client, fresh random salt: the envelope's own KDF block
    # is what lets it derive the right key.
    other_device = client(store)
    assert other_device.pull("rec-1")[0] == PAYLOAD
    with pytest.raises(IntegrityError):
        client(store, passphrase="nope").pull("rec-1")


def test_local_dir_store_round_trip(tmp_path):
    store = LocalDirBlobStore(tmp_path / "sync")
    sync = client(store)
    sync.push("rec-1", PAYLOAD)
    sync.push("rec-2", {"x": 1})
    assert store.list_ids("fleet-memory") == ["rec-1", "rec-2"]
    assert sync.pull("rec-1")[0] == PAYLOAD
    # Only envelope JSON on disk, no plaintext, no temp files left.
    files = sorted(p.name for p in (tmp_path / "sync").iterdir())
    assert files == [".e2e-sync.lock", "12-fleet-memory--rec-1.json",
                     "12-fleet-memory--rec-2.json"]
    assert "fleet memory" not in (tmp_path / "sync" / files[1]).read_text()
    with pytest.raises(RecordNotFoundError):
        store.get("fleet-memory", "missing")
    with pytest.raises(MalformedEnvelopeError):
        store.get("fleet-memory", "../escape")


def test_webdav_store_against_mock_transport():
    import httpx

    blobs = {}

    def handler(request):
        name = request.url.path.rsplit("/", 1)[-1]
        if request.method == "PUT":
            blobs[name] = request.content
            return httpx.Response(201)
        if request.method == "GET":
            if name in blobs:
                return httpx.Response(200, content=blobs[name])
            return httpx.Response(404)
        if request.method == "PROPFIND":
            hrefs = "".join(
                f"<d:response><d:href>/sync/{n}</d:href></d:response>" for n in blobs
            )
            return httpx.Response(207, text=f"<d:multistatus>{hrefs}</d:multistatus>")
        return httpx.Response(405)

    store = WebDavBlobStore("https://dav.example/sync", "user", "secret")
    store._client = httpx.Client(
        base_url="https://dav.example/sync/",
        transport=httpx.MockTransport(handler),
    )
    sync = client(store)
    sync.push("rec-1", PAYLOAD)
    assert sync.pull("rec-1")[0] == PAYLOAD
    assert store.list_ids("fleet-memory") == ["rec-1"]
    # The server only ever saw ciphertext envelopes.
    assert b"fleet memory" not in b"".join(blobs.values())
    with pytest.raises(RecordNotFoundError):
        store.get("fleet-memory", "missing")


def test_envelope_is_json_serializable_and_detached():
    store = MemoryBlobStore()
    envelope = client(store).push("rec-1", PAYLOAD)
    snapshot = copy.deepcopy(envelope)
    envelope["ct"] = "tampered-locally"
    # Mutating the returned dict must not corrupt the stored blob.
    assert store.get("fleet-memory", "rec-1") == snapshot


# --- Regression tests for wuse review of PR #302 (B1-B5 + minors) ---

def _plant(store, namespace, record_id, envelope):
    store._blobs[e2e_sync._blob_name(namespace, record_id)] = envelope


def test_b1_push_rejects_forged_current_and_writes_nothing():
    store = MemoryBlobStore()
    fake = make_envelope(version=5)
    fake["kdf"]["iter"] = 1
    fake["ct"] = e2e_sync._b64e(b"\x00" * 32)
    _plant(store, "fleet-memory", "rec-1", fake)
    with pytest.raises(IntegrityError):
        client(store).push("rec-1", {"v": "new"})
    assert store.get("fleet-memory", "rec-1") == fake  # untouched


def test_b1_push_never_adopts_iter_below_client_floor():
    store = MemoryBlobStore()
    weak = encrypt_record(PASS, "fleet-memory", "rec-1", {"v": 1},
                          version=1, iterations=10)
    _plant(store, "fleet-memory", "rec-1", weak)
    env = client(store).push("rec-1", {"v": 2})  # client floor is FAST
    assert env["ver"] == 2
    assert env["kdf"]["iter"] == FAST
    assert decrypt_record(PASS, env) == {"v": 2}


@pytest.mark.parametrize("bad_iter", [2_000_000_000, 10_000_001, "1000", 1000.0, True, None, {}, []])
def test_b2_b3_iter_validated_before_deriving(bad_iter):
    envelope = make_envelope()
    envelope["kdf"]["iter"] = bad_iter
    with pytest.raises(SyncError):
        decrypt_record(PASS, envelope)


@pytest.mark.parametrize("mutate", [
    lambda e: e["kdf"].update(salt=e2e_sync._b64e(b"\x01" * 8)),       # salt too short
    lambda e: e["kdf"].update(salt=e2e_sync._b64e(b"\x01" * 65)),      # salt too long
    lambda e: e.update(ct=e2e_sync._b64e(b"\x01" * (e2e_sync.PAYLOAD_MAX_BYTES + 17))),
    lambda e: e.update(ct="A" * (e2e_sync.PAYLOAD_MAX_BYTES * 2)),     # encoded cap first
    lambda e: e.update(nonce=e2e_sync._b64e(b"\x01" * 13)),
    lambda e: e.update(extra="field"),                                  # unknown field
    lambda e: e["kdf"].update(extra=1),                                 # unknown kdf field
    lambda e: e.update(ct=e["ct"] + "=="),                              # non-canonical b64
    lambda e: e.update(ts="garbage"),
    lambda e: e.update(ts=123),
    lambda e: e.update(ts="2026-13-40T99:99:99Z"),
    lambda e: e.update(ver=True),
    lambda e: e.update(ver="3"),
    lambda e: e.update(v=True),
    lambda e: e.update(v="1"),
    lambda e: e.update(ns=123),
    lambda e: e.update(kdf="pbkdf2"),
    lambda e: e.update(kdf={"name": "pbkdf2-sha256", "iter": FAST}),
])
def test_b2_b3_bad_envelope_shapes_fail_typed(mutate):
    envelope = make_envelope()
    mutate(envelope)
    with pytest.raises(SyncError):
        decrypt_record(PASS, envelope)


@pytest.mark.parametrize("bad", [[], "envelope", 42, True])
def test_b3_non_dict_envelope_every_entry(bad):
    store = MemoryBlobStore()
    _plant(store, "fleet-memory", "rec-1", bad)
    sync = client(store)
    with pytest.raises(SyncError):
        decrypt_record(PASS, bad)
    with pytest.raises(SyncError):
        sync.pull("rec-1")
    with pytest.raises(SyncError):
        sync.pull_if_newer("rec-1", local_version=0)
    with pytest.raises(SyncError):
        sync.push("rec-1", {"v": 1})


def test_b3_store_returning_none_fails_typed_on_push():
    class NoneStore:
        def get(self, ns, rid):
            return None

        def put(self, ns, rid, envelope):
            raise AssertionError("must not write")

        def list_ids(self, ns):
            return []

    sync = SyncClient(NoneStore(), PASS, "fleet-memory", iterations=FAST)
    with pytest.raises(SyncError):
        sync.push("rec-1", {"v": 1})
    with pytest.raises(SyncError):
        sync.pull("rec-1")
    with pytest.raises(SyncError):
        decrypt_record(PASS, None)


@pytest.mark.parametrize("mutate", [
    lambda e: e.pop("ver"),
    lambda e: e.pop("ts"),
    lambda e: e.update(ver="9"),
    lambda e: e.update(ts=999),
    lambda e: e.pop("kdf"),
    lambda e: e["kdf"].update(iter="abc"),
    lambda e: e["kdf"].update(iter={}),
])
def test_b3_store_controlled_shapes_fail_typed_on_client_paths(mutate):
    store = MemoryBlobStore()
    envelope = make_envelope()
    mutate(envelope)
    _plant(store, "fleet-memory", "rec-1", envelope)
    sync = client(store)
    with pytest.raises(SyncError):
        sync.pull_if_newer("rec-1", local_version=0)
    with pytest.raises(SyncError):
        sync.push("rec-1", {"v": 1})
    with pytest.raises(SyncError):
        sync.pull("rec-1")


@pytest.mark.parametrize("overrides", [
    dict(passphrase=123), dict(passphrase=b"bytes"), dict(passphrase=None),
    dict(payload={"x": object()}), dict(payload={1: "int key"}),
    dict(payload={"x": float("nan")}),
    dict(iterations="1000"), dict(iterations=True), dict(iterations=0),
    dict(iterations=10_000_001), dict(salt="string-salt-1234"),
    dict(salt=b"short"), dict(version=True), dict(version=1.5),
    dict(updated_at=123), dict(updated_at="garbage"),
    dict(namespace=123), dict(record_id=None),
])
def test_b3_encrypt_side_bad_inputs_fail_typed(overrides):
    with pytest.raises(SyncError):
        make_envelope(**overrides)


def test_b3_client_and_pull_if_newer_bad_local_inputs():
    store = MemoryBlobStore()
    client(store).push("rec-1", {"v": 1})
    sync = client(store)
    for kwargs in (dict(local_version=True), dict(local_version="1"),
                   dict(local_version=1, local_ts=123),
                   dict(local_version=1, local_ts="garbage"),
                   dict(local_version=1, local_ct=123)):
        with pytest.raises(SyncError):
            sync.pull_if_newer("rec-1", **kwargs)
    with pytest.raises(SyncError):
        SyncClient(store, 123, "fleet-memory", iterations=FAST)
    with pytest.raises(SyncError):
        SyncClient(store, PASS, "fleet-memory", iterations="1000")
    with pytest.raises(SyncError):
        SyncClient(None, PASS, "fleet-memory", iterations=FAST)


def test_b4_blob_name_collision_pair_isolated():
    store = MemoryBlobStore()
    a = SyncClient(store, PASS, "a--b", iterations=FAST)
    b = SyncClient(store, PASS, "a", iterations=FAST)
    a.push("c", {"who": "first"})
    b.push("b--c", {"who": "second"})
    assert a.pull("c")[0] == {"who": "first"}
    assert b.pull("b--c")[0] == {"who": "second"}
    assert store.list_ids("a--b") == ["c"]
    assert store.list_ids("a") == ["b--c"]
    assert e2e_sync._blob_name("a--b", "c") != e2e_sync._blob_name("a", "b--c")


def test_b5_local_dir_concurrent_puts_no_tmp_race(tmp_path):
    import threading

    store = LocalDirBlobStore(tmp_path / "sync")
    envelope = make_envelope()
    errors = []

    def writer():
        try:
            for _ in range(10):
                store.put("fleet-memory", "rec-1", envelope)
        except Exception as exc:  # noqa: BLE001 - collected and asserted
            errors.append(exc)

    threads = [threading.Thread(target=writer) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert store.get("fleet-memory", "rec-1") == envelope
    assert sorted(p.name for p in (tmp_path / "sync").iterdir()) == [
        ".e2e-sync.lock", "12-fleet-memory--rec-1.json",
    ]


def test_b5_local_dir_oserror_wrapped_as_store_error(tmp_path, monkeypatch):
    store = LocalDirBlobStore(tmp_path / "sync")

    def boom(*args, **kwargs):
        raise OSError("disk gone")

    monkeypatch.setattr(e2e_sync.os, "replace", boom)
    with pytest.raises(e2e_sync.StoreError):
        store.put("fleet-memory", "rec-1", make_envelope())


def test_b5_concurrent_push_retries_instead_of_losing_write():
    # Interleave: the first compare_and_put is preceded by a competing
    # authentic write, so our CAS must fail and push must retry at
    # ver+1 rather than silently overwriting the competitor.
    inner = MemoryBlobStore()
    alice = client(inner)
    alice.push("rec-1", {"v": "base"})
    competitor = client(inner)

    class RacingStore:
        def __init__(self):
            self.raced = False

        def get(self, ns, rid):
            return inner.get(ns, rid)

        def put(self, ns, rid, envelope):
            return inner.put(ns, rid, envelope)

        def list_ids(self, ns):
            return inner.list_ids(ns)

        def compare_and_put(self, ns, rid, envelope, expected_ct):
            if not self.raced:
                self.raced = True
                competitor.push(rid, {"v": "competitor"})
            return inner.compare_and_put(ns, rid, envelope, expected_ct)

    env = SyncClient(RacingStore(), PASS, "fleet-memory",
                     iterations=FAST).push("rec-1", {"v": "mine"})
    assert env["ver"] == 3  # base 1, competitor 2, retry 3: nothing lost
    assert alice.pull("rec-1")[0] == {"v": "mine"}


def test_b5_push_verify_retry_without_cas():
    inner = MemoryBlobStore()
    alice = client(inner)
    alice.push("rec-1", {"v": "base"})
    competitor = client(inner)

    class RacingStore:  # no compare_and_put: verify-and-retry path
        def __init__(self):
            self.raced = False

        def get(self, ns, rid):
            return inner.get(ns, rid)

        def put(self, ns, rid, envelope):
            inner.put(ns, rid, envelope)
            if not self.raced:
                self.raced = True
                competitor.push(rid, {"v": "competitor"})

        def list_ids(self, ns):
            return inner.list_ids(ns)

    env = SyncClient(RacingStore(), PASS, "fleet-memory",
                     iterations=FAST).push("rec-1", {"v": "mine"})
    # base 1, our first write 2, competitor 3, verified retry 4.
    assert env["ver"] == 4
    assert alice.pull("rec-1")[0] == {"v": "mine"}


def test_b5_equal_ver_ts_tie_breaks_by_ct():
    store = MemoryBlobStore()
    env_a = make_envelope(payload={"v": "a"}, version=2)
    env_b = make_envelope(payload={"v": "b"}, version=2)
    winner, loser = sorted([env_a, env_b], key=lambda e: e["ct"], reverse=True)
    _plant(store, "fleet-memory", "rec-1", winner)
    sync = client(store)
    # Same (ver, ts), local ct is the loser's: winner is newer.
    got = sync.pull_if_newer("rec-1", local_version=2,
                             local_ts=winner["ts"], local_ct=loser["ct"])
    assert got is not None and got[1] == 2
    # Exact same tuple: not newer.
    assert sync.pull_if_newer("rec-1", local_version=2,
                              local_ts=winner["ts"],
                              local_ct=winner["ct"]) is None


def test_minor_webdav_http_requires_explicit_opt_in():
    with pytest.raises(SyncError):
        WebDavBlobStore("http://dav.example/sync", "user", "secret")
    with pytest.raises(SyncError):
        WebDavBlobStore("ftp://dav.example/sync", "user", "secret",
                        allow_http=True)
    store = WebDavBlobStore("http://127.0.0.1:8080/sync", "user", "secret",
                            allow_http=True)
    store._client.close()


def test_b2_store_get_envelope_size_cap(tmp_path):
    store = LocalDirBlobStore(tmp_path / "sync")
    target = tmp_path / "sync" / e2e_sync._blob_name("fleet-memory", "rec-1")
    target.write_bytes(b'{"ct": "' + b"A" * (e2e_sync.ENVELOPE_MAX_BYTES + 1) + b'"}')
    with pytest.raises(SyncError):
        store.get("fleet-memory", "rec-1")
    target.write_text("[1, 2, 3]")
    sync = client(store)
    with pytest.raises(SyncError):
        sync.pull("rec-1")


# --- Regression tests for wuse re-review of PR #302 (R1-R4 + minors) ---

def test_r1_nested_and_giant_int_plants_fail_typed(tmp_path):
    store = LocalDirBlobStore(tmp_path / "sync")
    target = tmp_path / "sync" / e2e_sync._blob_name("fleet-memory", "rec-1")
    sync = client(store)
    for plant in (b"[" * 100_000 + b"]" * 100_000,
                  b'{"ver": ' + b"9" * 5_000 + b"}",
                  b'{"ct": "a", "ct": "b"}'):
        target.write_bytes(plant)
        with pytest.raises(SyncError):
            store.get("fleet-memory", "rec-1")
        with pytest.raises(SyncError):
            sync.pull("rec-1")
        # CAS over the plant: typed False (never matches), no crash.
        assert store.compare_and_put(
            "fleet-memory", "rec-1", make_envelope(), None) is False
    deep = current = {}
    for _ in range(5_000):
        current["x"] = {}
        current = current["x"]
    with pytest.raises(SyncError):
        MemoryBlobStore().put("fleet-memory", "rec-1", deep)


def test_r2_cas_and_propfind_reads_are_capped(tmp_path, monkeypatch):
    store = LocalDirBlobStore(tmp_path / "sync")
    target = tmp_path / "sync" / e2e_sync._blob_name("fleet-memory", "rec-1")
    target.write_bytes(b"A" * (e2e_sync.ENVELOPE_MAX_BYTES + 1024))
    assert store.compare_and_put(
        "fleet-memory", "rec-1", make_envelope(), None) is False
    import httpx
    monkeypatch.setattr(e2e_sync, "PROPFIND_MAX_BYTES", 1024)
    dav = WebDavBlobStore("https://dav.example/sync", "user", "secret")
    dav._client = httpx.Client(
        base_url="https://dav.example/sync/",
        transport=httpx.MockTransport(
            lambda request: httpx.Response(207, text="x" * 4096)),
    )
    with pytest.raises(SyncError):
        dav.list_ids("fleet-memory")


def test_r3_case_fold_namespaces_and_ids_coexist(tmp_path):
    assert e2e_sync._blob_name("Fleet", "Rec-1").lower() != \
        e2e_sync._blob_name("fleet", "rec-1").lower()
    assert e2e_sync._blob_name("a_b", "c") != e2e_sync._blob_name("aB", "c")
    store = LocalDirBlobStore(tmp_path / "sync")
    upper = SyncClient(store, PASS, "Fleet", iterations=FAST)
    lower = SyncClient(store, PASS, "fleet", iterations=FAST)
    upper.push("Rec-1", {"who": "upper"})
    lower.push("rec-1", {"who": "lower"})
    assert upper.pull("Rec-1")[0] == {"who": "upper"}
    assert lower.pull("rec-1")[0] == {"who": "lower"}
    assert store.list_ids("Fleet") == ["Rec-1"]
    assert store.list_ids("fleet") == ["rec-1"]


def test_r4_two_process_push_no_silent_loss(tmp_path):
    import os
    import subprocess
    import sys
    root = tmp_path / "sync"
    client(LocalDirBlobStore(root)).push("rec-1", {"who": "seed"})
    fleet_kit = os.path.join(os.path.dirname(__file__), "..")
    script = (
        "import sys; sys.path.insert(0, sys.argv[1]);"
        "from app.e2e_sync import LocalDirBlobStore, SyncClient;"
        "SyncClient(LocalDirBlobStore(sys.argv[2]), sys.argv[4],"
        " 'fleet-memory', iterations=1000).push('rec-1', {'who': sys.argv[3]})"
    )
    procs = [
        subprocess.Popen(
            [sys.executable, "-c", script, fleet_kit, str(root), who, PASS],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        for who in ("proc-a", "proc-b")
    ]
    for proc in procs:
        _out, err = proc.communicate(timeout=120)
        assert proc.returncode == 0, err
    payload, version, _ts = client(LocalDirBlobStore(root)).pull("rec-1")
    # Seed ver1 + both acknowledged pushes: neither was silently lost.
    assert version == 3
    assert payload["who"] in ("proc-a", "proc-b")


def test_r_minors_constructors_and_long_names(tmp_path):
    for bad_root in (None, 123):
        with pytest.raises(SyncError):
            LocalDirBlobStore(bad_root)
    for bad_url in ("https://", "https://exa mple/sync"):
        with pytest.raises(SyncError):
            WebDavBlobStore(bad_url, "user", "secret")
    for bad_timeout in (float("nan"), float("inf")):
        with pytest.raises(SyncError):
            WebDavBlobStore("https://dav.example/sync", timeout=bad_timeout)
    store = LocalDirBlobStore(tmp_path / "sync")
    long_ns, long_id = "n" * 100, "r" * 100
    store.put(long_ns, long_id, make_envelope(namespace=long_ns,
                                             record_id=long_id))
    assert store.list_ids(long_ns) == [long_id]
    assert e2e_sync.KDF_ITERATIONS_MAX <= 2_000_000


def test_r_minor_decrypt_rejects_non_finite_payload():
    import json as _json
    import os as _os
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    envelope = make_envelope()
    salt = e2e_sync._b64d(envelope["kdf"]["salt"], "salt")
    key = e2e_sync.derive_key(PASS, salt, FAST)
    nonce = _os.urandom(e2e_sync.NONCE_BYTES)
    ct = AESGCM(key).encrypt(
        nonce, _json.dumps({"x": float("nan")}).encode(),
        e2e_sync._aad(e2e_sync._meta_of(envelope)))
    forged = {**envelope, "nonce": e2e_sync._b64e(nonce),
              "ct": e2e_sync._b64e(ct)}
    with pytest.raises(IntegrityError):
        decrypt_record(PASS, forged)


def test_r1a_giant_ints_fail_typed_on_every_entry_path():
    # The rejection path must not format the raw int: str(10**5000)
    # raises ValueError past Python's 4300-digit int-string limit.
    for giant in (10**4301, 10**5000, -(10**5000)):
        for mutate in (
            lambda e, g=giant: e["kdf"].update(iter=g),
            lambda e, g=giant: e.update(v=g),
        ):
            bad = make_envelope()
            mutate(bad)
            with pytest.raises(SyncError):
                decrypt_record(PASS, bad)

            class DictStore:
                def get(self, namespace, record_id):
                    return bad

                def put(self, namespace, record_id, envelope):
                    raise AssertionError("must not write")

            sync = client(DictStore())
            with pytest.raises(SyncError):
                sync.pull("rec-1")
            with pytest.raises(SyncError):
                sync.pull_if_newer("rec-1", 0)
            with pytest.raises(SyncError):
                sync.push("rec-1", {"y": 2})
        with pytest.raises(SyncError):
            encrypt_record(PASS, "fleet-memory", "rec-1", PAYLOAD, 1,
                           iterations=giant)
        with pytest.raises(SyncError):
            e2e_sync.derive_key(PASS, b"0" * 16, giant)
        with pytest.raises(SyncError):
            SyncClient(MemoryBlobStore(), PASS, "fleet-memory",
                       iterations=giant)


def test_r1b_constructors_fail_typed_on_bad_caller_input(tmp_path):
    import os as _os
    for bad_url in (
        "https://[::1/sync",               # invalid IPv6 literal
        "https://dav.example:abc/sync",    # non-numeric port
        "https://dav.example:99999/sync",  # port out of range
        "https://dav\x01.example/sync",    # control char in host
        "https://dav.example/sync\x7f",    # DEL in path
    ):
        with pytest.raises(SyncError):
            WebDavBlobStore(bad_url, "user", "secret")
    for bad_timeout in (10**5000, 1e308, 3601):
        with pytest.raises(SyncError):
            WebDavBlobStore("https://dav.example/sync", timeout=bad_timeout)

    class BadPath(_os.PathLike):
        def __fspath__(self):
            return 123

    class BytesPath(_os.PathLike):
        def __fspath__(self):
            return b"/tmp/sync"

    for bad_root in ("/tmp/\x00x", "", BadPath(), BytesPath()):
        with pytest.raises(SyncError):
            LocalDirBlobStore(bad_root)
    # A regular file as root is a typed error, not a later crash.
    file_root = tmp_path / "a-file"
    file_root.write_text("x")
    with pytest.raises(SyncError):
        LocalDirBlobStore(file_root)


def test_r1_minors_cas_sentinel_and_non_dict_put(tmp_path):
    envelope = make_envelope()
    for plant in ({"no": "ct"}, {"ct": None}, {"ct": 123}):
        memory = MemoryBlobStore()
        memory._blobs[e2e_sync._blob_name("fleet-memory", "rec-1")] = plant
        assert memory.compare_and_put(
            "fleet-memory", "rec-1", envelope, None) is False
        local = LocalDirBlobStore(tmp_path / "sync")
        target = tmp_path / "sync" / e2e_sync._blob_name("fleet-memory", "rec-1")
        import json as _json
        target.write_text(_json.dumps(plant))
        assert local.compare_and_put(
            "fleet-memory", "rec-1", envelope, None) is False
    for bad in (None, [], "envelope", 123):
        with pytest.raises(SyncError):
            MemoryBlobStore().put("fleet-memory", "rec-1", bad)


def test_r1_minor_fifo_blob_fails_typed_not_blocks(tmp_path):
    import os as _os
    if not hasattr(_os, "mkfifo"):
        pytest.skip("no mkfifo on this platform")
    store = LocalDirBlobStore(tmp_path / "sync")
    target = tmp_path / "sync" / e2e_sync._blob_name("fleet-memory", "rec-1")
    _os.mkfifo(target)
    with pytest.raises(SyncError):
        store.get("fleet-memory", "rec-1")
    assert store.compare_and_put(
        "fleet-memory", "rec-1", make_envelope(), None) is False


def test_r1_minor_store_lock_wait_is_bounded(tmp_path):
    import os as _os
    if _os.name == "nt":
        pytest.skip("flock semantics are POSIX here")
    import fcntl
    store = LocalDirBlobStore(tmp_path / "sync")
    store.LOCK_TIMEOUT_SECONDS = 0.2
    lock_path = tmp_path / "sync" / ".e2e-sync.lock"
    fd = _os.open(lock_path, _os.O_CREAT | _os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(SyncError):
            store.put("fleet-memory", "rec-1", make_envelope())
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        _os.close(fd)


def test_r1_minor_lone_surrogate_payload_rejected_both_sides():
    with pytest.raises(SyncError):
        encrypt_record(PASS, "fleet-memory", "rec-1", {"x": "\ud800"}, 1,
                       iterations=FAST)
    import os as _os
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    envelope = make_envelope()
    salt = e2e_sync._b64d(envelope["kdf"]["salt"], "salt")
    key = e2e_sync.derive_key(PASS, salt, FAST)
    nonce = _os.urandom(e2e_sync.NONCE_BYTES)
    ct = AESGCM(key).encrypt(
        nonce, b'{"x": "\\ud800"}',
        e2e_sync._aad(e2e_sync._meta_of(envelope)))
    forged = {**envelope, "nonce": e2e_sync._b64e(nonce),
              "ct": e2e_sync._b64e(ct)}
    with pytest.raises(IntegrityError):
        decrypt_record(PASS, forged)


def test_r1_minor_oversized_envelope_rejected_before_dumps():
    envelope = make_envelope()
    envelope["ct"] = "A" * (e2e_sync.ENVELOPE_MAX_BYTES + 1)
    with pytest.raises(SyncError):
        MemoryBlobStore().put("fleet-memory", "rec-1", envelope)
    # Unsupported-kdf errors must not embed an unbounded name.
    bad = make_envelope()
    bad["kdf"]["name"] = "x" * 100_000
    with pytest.raises(SyncError) as excinfo:
        decrypt_record(PASS, bad)
    assert len(str(excinfo.value)) < 500
