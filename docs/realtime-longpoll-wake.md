# Realtime step 2: long-poll push + wake levels + wake-storm budget (0.1.66)

Stacked on step 1 (0.1.65, PR #172: task ledger + presence/lease +
delivery ACK/retry). Merge order: #172 first, then this. No release in
this PR (pubspec bump only, update-manifest untouched).

## Long-poll endpoint (kills high-frequency inbox polling)

`GET /deliveries/watch?wait=25&since=<cursor>&limit=50` (agent key)

- One hanging connection per agent. Returns as soon as pending
  deliveries for that agent land past the `since` cursor, merged into
  one batch (`events` + `batch{count, task_ids, kinds, levels,
  highest_level, batched_wakes}` + `next_cursor`).
- Nothing new: hangs up to `wait` seconds (clamped to
  `AI_FLEET_LONGPOLL_MAX_WAIT_SECONDS`, default 55), then returns an
  empty batch with `timed_out: true`. A timeout consumes nothing: no
  wake budget, no ledger row, cursor unchanged.
- Deliveries stay `pending` until ACK (step 1 semantics). Pass
  `next_cursor` back as `since` so the same un-ACKed batch is not
  handed out twice; a fresh `since=0` re-reads everything pending.
- CLI: `agent_connect.py watch [--wait 25] [--since CURSOR] [--ack]
  [--loop]`. `--loop` re-hangs forever, one JSON batch per line.
  This replaces polling `inbox` on a timer.

## Wake levels: urgent / normal / notice

Tasks and messages carry a level (`level` on `POST /tasks`, batch,
relay, `POST /tasks/{id}/messages`, `POST /fleet/tasks`,
`POST /group-chats/{id}/messages`; CLI `dm|reply|group-send --level`).
An omitted level resolves by sender: owner/console dispatches are
**urgent**, agent dispatches are **normal**; pass an explicit level to
override. Invalid levels are 422. The level is stored on the delivery row and in the
ledger `dispatched` / `message` detail.

| level | webhook/email wake | watch / heartbeat | ledger |
|---|---|---|---|
| urgent | immediate push + wake (budget permitting) | returned merged | yes |
| normal | none | batched, delivered merged at next heartbeat or watch | yes |
| notice | none | never pushed (delivery status `notice`, no retry) | yes, only |

- Heartbeat delivers the batch too: `POST /agents/{id}/heartbeat` and
  `POST /fleet/heartbeat` return `pending_deliveries`,
  `pending_count` and the merged `batched_wakes` summary. Heartbeat
  delivers, it does not ACK.
- Group chat default: an @mention is urgent, and so is a plain
  (no-@) owner/console message; a plain agent group message is
  normal; an explicit `level` overrides both.
- Un-ACKed delivery retries (step 1) escalate as urgent, still subject
  to the budget below. Fleet wake deliveries are normal, except
  block/escalate which are urgent.

## Anti wake-storm: budget + dedup merge + downgrade

- Per-agent budget: at most `AI_FLEET_WAKE_BUDGET_MAX` (default 10)
  dispatched wakes per `AI_FLEET_WAKE_BUDGET_WINDOW_SECONDS` (default
  300). `GET /agents/{id}/wake` reports `wake_budget_max`,
  `wake_budget_window_seconds`, `wake_budget_used`,
  `wake_budget_remaining`.
- Same-batch dedup: wakes with the same reason + task + group + sender
  merge into one wake (the webhook payload carries `count`, `levels`,
  `task_ids`, `deduped`); the existing min-interval coalescing
  (`AI_FLEET_WAKE_MIN_INTERVAL_SECONDS`, default 60) still applies.
- Over budget: an urgent wake downgrades to a batched normal delivery
  (handed over at the next heartbeat/watch, merged with the rest of
  the batch) and records `wake_downgraded` in the task ledger,
  deduped per budget window + task + reason so the ledger cannot
  flood either. A coalesced wake that flushes after the budget is
  spent downgrades the same way.
- Budget/throttle state is process-local (single uvicorn worker, same
  as the pre-existing throttle); the downgrade ledger rows persist.

Real-device verification: UNKNOWN (not verified on a real device;
recheck after the unified release).
