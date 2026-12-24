# Payment entry + Neon account database (guse, 2026-12-24)

Owner rulings: 2026-12-20 payment architecture; 2026-12-23 start now,
merge after muse acceptance; live US Stripe bound, NO real collection
yet; PayPal personal account untouched, separate Business account +
Live app created, credentials owner-held until the Hub vault entry
lands. Octopus/Skillpedia are internal codenames: rename + trademark
check before commercial launch, this PR does not open charging.

## Channels

- iOS: App Store IAP only (StoreKit 2 + App Store Server
  Notifications V2), writes subscriptions source=apple. Not in this PR.
- Windows/Mac web: US Stripe primary (Checkout subscription mode,
  cards + Apple Pay + Google Pay), PayPal supplementary independent
  button (one-time plan period first). Hong Kong Stripe is backup.
- Entitlement only ever reads subscriptions validity, never channel.

## Fail-closed gates (app/billing.py)

1. AI_FLEET_BILLING_ENABLED default off (kill switch).
2. AI_FLEET_BILLING_MODE disabled|test|live, default disabled;
   malformed refuses. Both checked on every charge call.
3. Live/test also require provider keys in env/vault. Secrets are
   never committed, logged, or returned by /billing/plans.
4. Amounts/price ids are server config only. Checkout requires an
   idempotency key, forwarded to Stripe.
5. Stripe webhook: signature verified (tolerance 300s), deduped by
   event id, classified to a Neon action, grants nothing itself.
   Reconcile-before-grant: the Neon writer re-fetches the
   subscription from Stripe before marking paid. Refund/dispute maps
   to revoke_or_flag. PayPal capture is server-side only, never
   client-triggered; order creation lands with the Hub vault entry.

Routes (entitlement-allowlisted /billing/ prefix): GET
/billing/plans, POST /billing/checkout-session, POST
/billing/webhook/stripe, POST /billing/paypal/order. UI: PWA
subscription tab, buy buttons disabled while collection is closed.

## Neon account database (source of truth)

Existing: Neon project octopus-entitlements (Postgres, US West),
connection string in Hub vault, Hub reads it via the 1b sync
(app/entitlement.py, entitlement_cache + minute pull + webhook).
Schema below is the account-side source the sync reads from; apply
with the owner-held connection string, never commit it.

```sql
create table if not exists users (
  id bigint generated always as identity primary key,
  email varchar unique,
  password_hash varchar,
  apple_user_id varchar,
  tenant_id varchar unique,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);
create table if not exists subscriptions (
  id bigint generated always as identity primary key,
  user_id bigint references users(id),
  tenant_id varchar not null,
  agent_id varchar,
  plan varchar not null,               -- monthly | yearly
  status varchar not null,             -- active|trialing|past_due|canceled|expired|revoked
  source varchar not null,             -- apple | stripe | paypal
  external_id varchar unique,          -- stripe subscription / apple original txn / paypal order
  external_customer_id varchar,
  current_period_start timestamptz,
  current_period_end timestamptz,      -- entitlement expiry, the key field
  cancel_at_period_end boolean not null default false,
  canceled_at timestamptz,
  trial_end timestamptz,
  raw_data jsonb,
  version bigint not null default 1,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);
create index if not exists subscriptions_tenant_status
  on subscriptions (tenant_id, status);
create index if not exists subscriptions_period_end
  on subscriptions (current_period_end);
create table if not exists payment_events (
  id bigint generated always as identity primary key,
  provider varchar not null,           -- stripe | paypal | apple
  provider_event_id varchar unique,    -- webhook dedupe, exactly-once
  tenant_id varchar,
  subscription_external_id varchar,
  event_type varchar not null,
  amount_cents bigint,
  currency varchar,
  raw_data jsonb,
  created_at timestamptz not null default now()
);
```

Entitlement rule: a subscriptions row with status in
(active, trialing) and current_period_end > now() is valid. The 1b
sync maps rows to entitlement_cache (tenant_id/agent_id/
subscription_id/status/plan/expires_at/updated_at/version/source/
payment_ref); revocation lands within 5 minutes.

## Opening collection (owner only, later)

1. Rename + trademark/domain check done.
2. Stripe Product/Price created, price ids + webhook secret into
   vault/env; webhook endpoint registered to /billing/webhook/stripe.
3. PayPal credentials into Hub vault entry.
4. Test mode end-to-end (checkout, webhook, Neon write, 1b sync,
   entitlement status), then owner flips BILLING_ENABLED + mode=live.
