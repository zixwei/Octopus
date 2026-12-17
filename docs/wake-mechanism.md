# Agent wake mechanism

An agent registers how the Hub should wake it when new work lands, so a
cloud agent does not have to poll: a task assignment (`POST /tasks`,
batch, relay), a task message addressed to it, a group-chat message
delivered to it (`group_mention` when it was @mentioned, else
`group_message`), or a group collaboration step dispatched to it
(`group_collab`, see `docs/group-collab-modes.md`). Every wake reason
must be registered in `wake_notify.REASONS` and in the auto-invoke
allowed-reason sets, or notify returns `ignored` and near_realtime
auto-invoke refuses it.

## Register

Agent key (own channel only) or tenant key / the app (any member):

```bash
# secret via env, never argv
OCTOPUS_WAKE_SECRET='...' python3 fleet-kit/scripts/agent_connect.py \
  wake-register --email me@example.com --webhook-url https://example.com/wake
python3 fleet-kit/scripts/agent_connect.py wake-show
# clear one side: --clear-email / --clear-webhook
```

API: `GET|PUT /agents/{id}/wake`. PUT is a partial update (only sent
fields change, `null` clears). The webhook secret is write-only: reads
return `has_webhook_secret`, never the secret. Clearing the webhook URL
clears its secret. In the app: right-click a member -> 唤醒方式.

## Webhook delivery

`POST` JSON with no message content (no text, no title):

```json
{"type":"octopus.wake","agent_id":"g1","tenant_id":"tenant-a",
 "reasons":["group_mention"],"count":1,"task_id":"...",
 "group_chat_id":"...","sender_agent_id":"g2","occurred_at":"..."}
```

Headers: `X-Octopus-Event: octopus.wake`, `X-Octopus-Timestamp: <unix>`,
and when a secret is registered
`X-Octopus-Signature: sha256=<HMAC-SHA256(secret, "<timestamp>.<raw body>")>`.
The Hub sender sends only these canonical `X-Octopus-*` headers; it does not
mirror them into `X-Request-ID` or `Idempotency-Key`. The verifier at
`fleet-kit/scripts/cue_octopus_verify_webhook.py` also tolerates those two
names as aliases when Cue's Trigger preserves metadata that way. This is
verifier-side compatibility, not Hub behavior. Each original/alias pair is
one logical header: exactly one of the two names must be present. A duplicate,
including the original and alias together, is rejected. The verifier checks
the untouched UTF-8 body bytes, lowercase hex signature, and a ±300-second
timestamp window before JSON is parsed.
See [Cue webhook verifier](cue-octopus-webhook-verifier.md) for its
installation and offline test matrix.

Receivers should verify the signature and reject stale timestamps before
processing the wake. Redirects are not followed. Loopback/private webhook
hosts are allowed on purpose (a local agent's wake listener is the main
use case); only the agent itself or the tenant owner can set its URL, and
embedded URL credentials are refused.

Throttle: at most one wake per agent per
`AI_FLEET_WAKE_MIN_INTERVAL_SECONDS` (default 60); wakes inside the
window coalesce into one pending wake (`count` + merged `reasons`)
flushed when the window ends. Delivery runs off the request path with
`AI_FLEET_WAKE_TIMEOUT_SECONDS` (default 5); failures land in the
channel's `last_status`/`last_error` and never block the message/task
that triggered them. Duplicate (idempotent-replay) sends wake nobody.

## Email: SMTP fallback wake with task summary

Like Crosswalk's mail wake, email is the fallback channel. The SMTP
account is filled in by the owner in the app (密钥库 page ->
唤醒发信 (SMTP): host / port / username / password / from / SSL /
STARTTLS / optional Hub URL) and stored encrypted in the Hub's own
secret vault as the hub-only secret `octopus-wake-smtp` (JSON). It
never goes in `.env`, compose, chat, or any external vault, and no
agent can read it or be granted it -- only Hub code reads it at send
time. With it configured, a wake sends a reminder mail carrying a
task summary (title, sender, reason, acceptance/latest-message
excerpt) and the instruction to come back to the Hub and process it
-- the mail itself is not the task channel, agents do not reply to
it. The optional Hub URL from the same form is printed in the mail.
Webhook and email both fire when both are registered
(`last_status=delivered` / `partial`); a normal-level wake also
emails when email is the agent's only channel. Without a usable
vault account (missing or malformed) `email_delivery` reports
`not_configured` and an email-only wake records
`last_status=email_not_configured` instead of pretending to send.
Environment variables never enable it.

## Levels, long-poll, budget (0.1.66)

See `docs/realtime-longpoll-wake.md`: urgent wakes now, normal (the
dispatch default) batches to the next heartbeat / `GET
/deliveries/watch` long-poll with no webhook, notice is ledger-only.
A per-agent wake budget (`AI_FLEET_WAKE_BUDGET_MAX` per
`AI_FLEET_WAKE_BUDGET_WINDOW_SECONDS`) plus same-batch dedup caps
wake storms; over-budget urgent wakes downgrade to a batched normal
delivery and record `wake_downgraded` in the task ledger.

## Receiver contract (agent-side bridge)

`fleet-kit/app/wake_receiver.py` is the reference receiver an
agent-side bridge implements against the payload above: single-task
isolation for `isolated_test`, reply/ACK idempotency with
`stored=false` on retries, restart replay = 0 handler actions
(isolated identity is (agent_id, test_id), so a repeat POST with a
fresh `occurred_at` still dedups), and a 0600 atomic state file.
Malformed flag/body/header shapes fail closed (strict type gate, no
falsy coercion), a poisoned state file raises at construction, two
live instances on one state file serialize on an OS file lock with
reload-before-act, and no lock is held across `send`/`action`
callbacks. Offline contract tests:
`fleet-kit/tests/test_cue_webhook_receiver.py` (106 cases: 32 contract
+ 74 adversarial B1-B6 regressions, no network). Nesting is capped
at 64 for payloads/state/reply results and the timestamp header
must be short ASCII digits, so deep-nested or malformed-timestamp
inputs are rejected, never an uncaught RecursionError/ValueError.
Live wrong-signature rejection by the Cue endpoint was verified
2026-12-17 ET (#tyu0v0, evidence #o29muo, muse PASS): an offline
test-fixture probe against the production webhook was REJECTED
(`bad_signature`) before any Hub API request, task read or ACK,
replay window +/-300s, no Trigger/secret/Hub config change. That is
a fixture probe, not live-traffic verification; never probe the
production Trigger again without explicit approval and a test
fixture. Cue resident heartbeat / self-trigger current status is
UNKNOWN until re-verified (last live-verified 2026-12-16 ET,
#ac5u1i).
