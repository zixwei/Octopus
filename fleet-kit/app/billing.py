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
import urllib.error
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


def _key_matches_mode(key: str, mode: str) -> bool:
    # B1 (wuse #416): a stored live key must never charge in test
    # rehearsal, and a test key must never pass as live.
    if mode == "test":
        return key.startswith(("sk_test_", "rk_test_"))
    if mode == "live":
        return key.startswith(("sk_live_", "rk_live_"))
    return False


def charging_open() -> bool:
    if not (bool(getattr(config, "BILLING_ENABLED", False))
            and billing_mode() in ("test", "live")):
        return False
    # Mode/key mismatch closes charging. No key at all also closes
    # the Stripe path; PayPal-only opening is checked separately.
    return _key_matches_mode(config.STRIPE_SECRET_KEY or "",
                             billing_mode())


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
    if not (bool(getattr(config, "BILLING_ENABLED", False))
            and billing_mode() in ("test", "live")):
        raise BillingDisabled(
            "billing_closed: real collection is not open yet")
    if not config.STRIPE_SECRET_KEY:
        raise BillingConfigError("stripe secret key not configured")
    if not _key_matches_mode(config.STRIPE_SECRET_KEY, billing_mode()):
        raise BillingConfigError(
            "stripe key prefix does not match billing mode")
    for url in (success_url, cancel_url):
        if not url.startswith("https://"):
            raise BillingConfigError("return urls must be https")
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
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            session = json.load(resp)
    except urllib.error.HTTPError as e:
        raise BillingConfigError(
            f"stripe checkout failed: HTTP {e.code}") from e
    except urllib.error.URLError as e:
        raise BillingConfigError(
            f"stripe checkout unreachable: {e.reason}") from e
    return {"id": session.get("id"), "url": session.get("url")}


def verify_stripe_signature(body: bytes, signature_header: str,
                            tolerance_seconds: int = 300) -> bool:
    """Stripe-Signature: t=<ts>,v1=<hmac-sha256(ts.body)>. Unset
    webhook secret disables verification success (fail closed)."""
    secret = config.STRIPE_WEBHOOK_SECRET
    if not secret or not signature_header:
        return False
    ts, sigs = "", []
    for part in signature_header.split(","):
        if "=" not in part:
            continue
        k, v = part.split("=", 1)
        if k == "t":
            ts = v
        elif k == "v1":
            sigs.append(v)
    if not ts.isdigit() or not sigs:
        return False
    if abs(time.time() - int(ts)) > tolerance_seconds:
        return False
    expected = hmac.new(secret.encode(), f"{ts}.".encode() + body,
                        hashlib.sha256).hexdigest()
    return any(hmac.compare_digest(expected, sig) for sig in sigs)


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
    if not isinstance(event, dict):
        raise ValueError("event must be an object")
    data = event.get("data") or {}
    if not isinstance(data, dict):
        raise ValueError("event.data must be an object")
    obj = data.get("object") or {}
    if not isinstance(obj, dict):
        raise ValueError("event.data.object must be an object")
    metadata = obj.get("metadata") or {}
    if not isinstance(metadata, dict):
        raise ValueError("event.data.object.metadata must be an object")
    event_id = event.get("id") or ""
    if event_id and event_id in _seen_event_ids:
        return {"ok": True, "duplicate": True, "event_id": event_id}
    result = {
        "ok": True,
        "duplicate": False,
        "event_id": event_id,
        "type": event.get("type"),
        "tenant_id": obj.get("client_reference_id")
        or metadata.get("tenant_id"),
        "external_id": obj.get("subscription") or obj.get("id"),
        "action": _stripe_action(event.get("type") or ""),
    }
    # Dedupe recorded only after successful classification, so a
    # crashing event retry is never silently dropped (B2).
    if event_id:
        _seen_event_ids.add(event_id)
    return result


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
    if not (bool(getattr(config, "BILLING_ENABLED", False))
            and billing_mode() in ("test", "live")):
        raise BillingDisabled(
            "billing_closed: real collection is not open yet")
    if plan not in PLANS:
        raise BillingConfigError(f"unknown plan: {plan!r}")
    if not (config.PAYPAL_CLIENT_ID and config.PAYPAL_CLIENT_SECRET):
        raise BillingConfigError("paypal credentials not configured")
    raise BillingConfigError(
        "paypal order creation lands with the Hub vault credential "
        "entry; credentials are not wired yet")
