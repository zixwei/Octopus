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
    assert alice.pull_if_newer("rec-1", local_version=2, local_ts=env2["ts"]) is None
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
    assert files == ["fleet-memory--rec-1.json", "fleet-memory--rec-2.json"]
    assert "fleet memory" not in (tmp_path / "sync" / files[0]).read_text()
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
