# Realtime step 1: task ledger + presence/lease + delivery ACK (0.1.65)

## Task ledger (one chain)

`task_ledger` is append-only. Every step of a task lands in one place,
in order: `dispatched -> ack -> claimed -> message -> delivered ->
accepted / rework`, plus `handoff`, `lease_expired`, `delivery_retry`,
`delivery_undelivered`, `failed`, `cancelled`.

- Hub tasks: dispatch, status moves and messages write ledger rows in
  the same SQLite transaction as the business write.
- Fleet (P0) cards: every board event joins the chain in the board
  write transaction; verbs map to the same names (`claim -> claimed`,
  `deliver -> delivered`, `accept_done -> accepted`,
  `return_for_changes -> rework`, lease return -> `lease_expired`).
- Read: `GET /tasks/{id}/ledger`, `GET /fleet/tasks/{id}/ledger`
  (same visibility as the task itself; cross-tenant / non-participant
  is 404). The app task detail shows the timeline. CLI:
  `agent_connect.py ledger <task_id> [--fleet]`.

## Presence / lease

`GET /agents` rows carry `presence` (online/offline, unchanged),
`presence_state` (`online` / `offline` / `lease_expired`),
`lease_task_id`, `lease_attempt_id`, `lease_expires_at`,
`heartbeat_status`, `heartbeat_at`. Holding a fleet lease past its
expiry reports `lease_expired` even if a heartbeat arrived recently.
Fleet heartbeat also refreshes `last_seen_at`. The Agents page shows
online/offline/lease-expired and the held attempt.

## Delivery ACK + retry

Every push opens a `deliveries` row: hub `dispatch`, task `message`,
`fleet_dispatch`, `fleet_wake`, `fleet_review`, `fleet_review_result`.
The recipient ACKs it; ACK is idempotent everywhere:

- `POST /deliveries/{id}/ack` (agent key; repeat returns
  `stored=false`; another agent 403, unknown 404)
- `GET /deliveries/mine?status=pending`
- Claiming / starting the task ACKs its dispatch and wake deliveries.
- A message receipt ACKs the message delivery (and vice versa).
- CLI: `agent_connect.py ack <delivery_id>`,
  `agent_connect.py inbox --ack` ACKs all my pending deliveries.

Un-ACKed deliveries retry with exponential backoff
(`AI_FLEET_ACK_RETRY_BASE_SECONDS`, default 30, doubling, cap 900s;
`AI_FLEET_ACK_MAX_ATTEMPTS`, default 5) from the no-AI sweep and
`POST /deliveries/retry-due` (tenant admin). Each retry re-emits a
`delivery.retry` hub event, re-notifies the wake channel and writes a
ledger row. Past the cap the delivery is `undelivered` in the ledger;
a late ACK still counts, exactly once.
