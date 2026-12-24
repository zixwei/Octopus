"""Payment entry gates: real collection stays closed by default
(owner ruling 2026-12-23, live Stripe bound but not collecting)."""
import hashlib
import hmac
import json
import time

import pytest

from app import billing, config


@pytest.fixture(autouse=True)
def closed_billing(monkeypatch):
    monkeypatch.setattr(config, "BILLING_ENABLED", False)
    monkeypatch.setattr(config, "BILLING_MODE", "disabled")
    monkeypatch.setattr(config, "STRIPE_SECRET_KEY", "")
    monkeypatch.setattr(config, "STRIPE_WEBHOOK_SECRET", "")
    monkeypatch.setattr(config, "STRIPE_PRICE_MONTHLY", "")
    monkeypatch.setattr(config, "STRIPE_PRICE_YEARLY", "")
    monkeypatch.setattr(config, "PAYPAL_CLIENT_ID", "")
    monkeypatch.setattr(config, "PAYPAL_CLIENT_SECRET", "")
    billing._seen_event_ids.clear()


def test_plans_closed_by_default_no_secrets():
    out = billing.plans()
    assert out["billing_enabled"] is False
    assert out["mode"] == "disabled"
    assert out["channels"] == {"stripe": False, "paypal": False}
    assert [p["plan"] for p in out["plans"]] == ["monthly", "yearly"]


def test_checkout_refused_when_closed():
    with pytest.raises(billing.BillingDisabled):
        billing.create_stripe_checkout_session(
            tenant_id="t1", agent_id="a1", plan="monthly",
            success_url="https://x/ok", cancel_url="https://x/no",
            idempotency_key="k1")


def test_kill_switch_alone_is_not_enough(monkeypatch):
    monkeypatch.setattr(config, "BILLING_ENABLED", True)
    assert billing.charging_open() is False  # mode still disabled
    monkeypatch.setattr(config, "BILLING_MODE", "bogus")
    assert billing.billing_mode() == "disabled"
    assert billing.charging_open() is False


def test_live_without_keys_is_config_error(monkeypatch):
    monkeypatch.setattr(config, "BILLING_ENABLED", True)
    monkeypatch.setattr(config, "BILLING_MODE", "live")
    with pytest.raises(billing.BillingConfigError):
        billing.create_stripe_checkout_session(
            tenant_id="t1", agent_id="a1", plan="monthly",
            success_url="https://x/ok", cancel_url="https://x/no",
            idempotency_key="k1")


def test_paypal_refused_when_closed():
    with pytest.raises(billing.BillingDisabled):
        billing.create_paypal_order(tenant_id="t1", plan="yearly")


def _signed(body: bytes, secret: str, ts=None):
    ts = int(time.time()) if ts is None else ts
    sig = hmac.new(secret.encode(), f"{ts}.".encode() + body,
                   hashlib.sha256).hexdigest()
    return f"t={ts},v1={sig}"


def test_webhook_signature_and_dedupe(monkeypatch):
    monkeypatch.setattr(config, "STRIPE_WEBHOOK_SECRET", "whsec_test")
    body = json.dumps({
        "id": "evt_1", "type": "checkout.session.completed",
        "data": {"object": {"client_reference_id": "t1",
                            "subscription": "sub_1"}}}).encode()
    out = billing.handle_stripe_webhook(body, _signed(body, "whsec_test"))
    assert out["action"] == "activate_after_reconcile"
    assert out["tenant_id"] == "t1"
    again = billing.handle_stripe_webhook(body, _signed(body, "whsec_test"))
    assert again["duplicate"] is True


def test_webhook_bad_signature_fails_closed(monkeypatch):
    monkeypatch.setattr(config, "STRIPE_WEBHOOK_SECRET", "whsec_test")
    with pytest.raises(billing.BillingConfigError):
        billing.handle_stripe_webhook(b"{}", "t=1,v1=deadbeef")
    monkeypatch.setattr(config, "STRIPE_WEBHOOK_SECRET", "")
    assert billing.verify_stripe_signature(b"{}", "t=1,v1=x") is False
