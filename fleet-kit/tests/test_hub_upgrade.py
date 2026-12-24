import sqlite3
from hub_upgrade import *

def test_mirror_replay_10x_one_card():
    conn = sqlite3.connect(":memory:"); ensure_mirror_table(conn)
    ids = [create_mirror_card(conn, "evt1", "hub", "mirror")[0] for _ in range(10)]
    assert len(set(ids)) == 1
    assert conn.execute("SELECT COUNT(*) FROM mirror_cards").fetchone()[0] == 1

def test_cross_tenant_rejected():
    v = TenantVault(b"test-master-key-drill-only")
    v.put("tenant-a", "k", b"v")
    assert v.get("tenant-a", "k") == b"v"
    try:
        v.get("tenant-a", "k", as_tenant="tenant-b"); assert False
    except PermissionError:
        pass
    assert v.audit and v.audit[0]["event"] == "cross_tenant_reject"

def test_rotation_rollback():
    r = Rotation("test-key"); r.advance(); assert r.advance(ok=False) == "rolled_back" and r.step == 0

def test_hardening():
    assert hardening_checklist({"uniform_bucket_level_access":1,"public_access_prevention":"enforced","versioning":1,"lifecycle_rules":[1],"private_key_second_custody":1})["pass"]
    assert not hardening_checklist({})["pass"]

def test_onboarding_idempotent_and_gated():
    p = onboarding_plan("zuse", "ssh-ed25519 AAAAtest zuse")
    assert p["sudo"] is False and not any("google-sudoers" in s for s in p["steps"])
    assert any("grep -qxF" in s for s in p["steps"])  # idempotent key add
    try:
        onboarding_plan("zuse", "-----BEGIN PRIVATE KEY-----"); assert False
    except ValueError:
        pass

def test_key_injection_rejected_and_ip_param():
    try:
        onboarding_plan("zuse", "ssh-ed25519 AAAA'; rm -rf /; echo '"); assert False
    except ValueError:
        pass
    p = onboarding_plan("zuse", "ssh-ed25519 AAAAtest zuse", vm_host="10.0.0.9")
    assert "zuse@10.0.0.9" in p["verify"]

def test_vault_ciphertext_not_plaintext():
    v = TenantVault(b"test-master-key-drill-only")
    v.put("tenant-a", "k", b"secret-value")
    nonce, ciphertext, mac = v._store[("tenant-a", "k")]
    assert b"secret-value" not in ciphertext
    assert v.get("tenant-a", "k") == b"secret-value"

def test_reconciliation_no_bulk_delete():
    cards = [{"id": i, "source_id": "e1", "target": "hub", "card_type": "mirror"} for i in range(3)]
    out = mirror_reconciliation_checklist(cards)
    assert out[0]["action"] == "keep_or_close_after_check"
    assert out[1]["action"] == "review_duplicate"

if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            fn(); print("PASS", name)
