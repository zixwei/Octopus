"""Payment entry (Windows/Mac web): US Stripe primary, PayPal
supplementary, Neon Postgres entitlement source of truth.

Safety contract (owner ruling 2026-12-23): live Stripe key is stored,
but NO real collection until the owner explicitly opens it. Every
charge path is therefore fail-closed behind two independent gates,
checked on each call (not only at import):

1. AI_FLEET_BILLING_ENABLED (default off) -- global kill switch.
2. AI_FLEET_BILLING_MODE = disabled | test | live (default disabled).
   Malformed or unset mode refuses. Live mode additionally requires
   the provider keys to be present in the environment/vault.

Amounts and price ids come from server config only, never from the
client. Webhooks verify provider signatures and dedupe by provider
event id before any entitlement change; entitlement itself is only
ever written to Neon (users/subscriptions/payment_events, see
docs/payment-entry-neon.md) and reaches the Hub through the existing
1b Neon->Hub sync (app/entitlement.py). This module never grants
entitlement directly and never logs secret values.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import time
import urllib.parse
import urllib.request

from app import config

PLANS = ("monthly", "yearly")
MODES = frozenset({"disabled", "test", "live"})


class BillingDisabled(Exception):
    """Charging is closed (kill switch off or mode disabled)."""


class BillingConfigError(Exception):
    """Billing is enabled but provider config is incomplete."""


def billing_mode() -> str:
    mode = (getattr(config, "BILLING_MODE", "") or "").strip().lower()
    return mode if mode in MODES else "disabled"


def charging_open() -> bool:
    return bool(getattr(config, "BILLING_ENABLED", False)) \
        and billing_mode() in ("test", "live")


def plans() -> dict:
    """Public plan catalogue for the payment entry UI. Price ids are
    server-side config; unset means the plan is not purchasable yet.
    No secret material is ever included."""
    return {
        "billing_enabled": charging_open(),
        "mode": billing_mode(),
        "channels": {
            "stripe": bool(config.STRIPE_SECRET_KEY),
            "paypal": bool(config.PAYPAL_CLIENT_ID
                           and config.PAYPAL_CLIENT_SECRET),
        },
        "plans": [
            {"plan": "monthly",
             "stripe_price_configured": bool(config.STRIPE_PRICE_MONTHLY)},
            {"plan": "yearly",
             "stripe_price_configured": bool(config.STRIPE_PRICE_YEARLY)},
        ],
    }


def _require_open() -> None:
    if not charging_open():
        raise BillingDisabled(
            "billing_closed: real collection is not open yet")


def _stripe_price_id(plan: str) -> str:
    if plan not in PLANS:
        raise BillingConfigError(f"unknown plan: {plan!r}")
    price = (config.STRIPE_PRICE_MONTHLY if plan == "monthly"
             else config.STRIPE_PRICE_YEARLY)
    if not price:
        raise BillingConfigError(f"stripe price not configured: {plan}")
    return price


def create_stripe_checkout_session(*, tenant_id: str, agent_id: str,
                                   plan: str, success_url: str,
                                   cancel_url: str,
                                   idempotency_key: str) -> dict:
    """Create a Stripe Checkout subscription session. Refuses unless
    both gates are open; the caller maps BillingDisabled to 403 and
    BillingConfigError to 503. client_reference_id carries the tenant
    so the webhook can attribute the subscription in Neon."""
    _require_open()
    if not config.STRIPE_SECRET_KEY:
        raise BillingConfigError("stripe secret key not configured")
    if not idempotency_key:
        raise BillingConfigError("idempotency_key required")
    form = {
        "mode": "subscription",
        "line_items[0][price]": _stripe_price_id(plan),
        "line_items[0][quantity]": "1",
        "success_url": success_url,
        "cancel_url": cancel_url,
        "client_reference_id": tenant_id,
        "metadata[tenant_id]": tenant_id,
        "metadata[agent_id]": agent_id or "",
        "metadata[plan]": plan,
        "subscription_data[metadata][tenant_id]": tenant_id,
        "subscription_data[metadata][plan]": plan,
    }
    req = urllib.request.Request(
        "https://api.stripe.com/v1/checkout/sessions",
        data=urllib.parse.urlencode(form).encode(),
        headers={
            "Authorization": f"Bearer {config.STRIPE_SECRET_KEY}",
            "Idempotency-Key": idempotency_key,
            "Content-Type": "application/x-www-form-urlencoded",
        }, method="POST")
    with urllib.request.urlopen(req, timeout=30) as resp:
        session = json.load(resp)
    return {"id": session.get("id"), "url": session.get("url")}


def verify_stripe_signature(body: bytes, signature_header: str,
                            tolerance_seconds: int = 300) -> bool:
    """Stripe-Signature: t=<ts>,v1=<hmac-sha256(ts.body)>. Unset
    webhook secret disables verification success (fail closed)."""
    secret = config.STRIPE_WEBHOOK_SECRET
    if not secret or not signature_header:
        return False
    parts = dict(p.split("=", 1) for p in signature_header.split(",")
                 if "=" in p)
    ts, sig = parts.get("t", ""), parts.get("v1", "")
    if not ts.isdigit() or not sig:
        return False
    if abs(time.time() - int(ts)) > tolerance_seconds:
        return False
    expected = hmac.new(secret.encode(), f"{ts}.".encode() + body,
                        hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, sig)


# Provider event ids already handled in this process. Durable dedupe
# is the payment_events unique constraint in Neon; this set only
# short-circuits replays before the Neon write is attempted.
_seen_event_ids: set = set()


def handle_stripe_webhook(body: bytes, signature_header: str) -> dict:
    """Verify, dedupe, and classify a Stripe webhook. Returns the
    entitlement action for the Neon writer; grants nothing itself.
    Reconcile-before-grant: the Neon writer must re-fetch the
    subscription from Stripe before marking it paid."""
    if not verify_stripe_signature(body, signature_header):
        raise BillingConfigError("bad_signature")
    event = json.loads(body or b"{}")
    event_id = event.get("id") or ""
    if event_id and event_id in _seen_event_ids:
        return {"ok": True, "duplicate": True, "event_id": event_id}
    if event_id:
        _seen_event_ids.add(event_id)
    obj = (event.get("data") or {}).get("object") or {}
    return {
        "ok": True,
        "duplicate": False,
        "event_id": event_id,
        "type": event.get("type"),
        "tenant_id": obj.get("client_reference_id")
        or (obj.get("metadata") or {}).get("tenant_id"),
        "external_id": obj.get("subscription") or obj.get("id"),
        "action": _stripe_action(event.get("type") or ""),
    }


def _stripe_action(event_type: str) -> str:
    return {
        "checkout.session.completed": "activate_after_reconcile",
        "invoice.paid": "extend_after_reconcile",
        "customer.subscription.updated": "sync_after_reconcile",
        "customer.subscription.deleted": "revoke",
        "charge.refunded": "revoke_or_flag",
        "charge.dispute.created": "revoke_or_flag",
    }.get(event_type, "record_only")


def create_paypal_order(*, tenant_id: str, plan: str) -> dict:
    """Supplementary PayPal channel (one-time purchase of a plan
    period; personal/Business account auto-renew is weak). Same two
    gates as Stripe; capture is server-side only after webhook
    reconciliation, never client-triggered."""
    _require_open()
    if plan not in PLANS:
        raise BillingConfigError(f"unknown plan: {plan!r}")
    if not (config.PAYPAL_CLIENT_ID and config.PAYPAL_CLIENT_SECRET):
        raise BillingConfigError("paypal credentials not configured")
    raise BillingConfigError(
        "paypal order creation lands with the Hub vault credential "
        "entry; credentials are not wired yet")
