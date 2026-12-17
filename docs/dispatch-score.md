# Dispatch score ledger (记账 / 算分 / 推荐)

Owner order 2026-12-17. No auto-dispatch this phase: recommendation
only, coordinator approves before dispatch.

- Record: Hub task create/complete/fail/return/rework events append to
  `dispatch_ledger` automatically (agent, task type = task_class,
  duration, rework count). Scoring never blocks dispatch.
- Score: `GET /dispatch/scores?window_days=7&task_type=` per task type
  and agent: dispatched/completed/failed/returned/rework, sample,
  success rate, median duration. Sample < 3: score null, not ranked.
  Weights adjustable via env OCTOPUS_DISPATCH_W_SUCCESS /
  _W_SPEED / _W_REWORK; scores recompute on read as new data lands.
- Recommend: `GET /dispatch/recommend?task_type=` ranked agents plus
  insufficient-sample list; `auto_dispatch: false` always.
- Backfill: `POST /dispatch/import-history` {rows:[{source,
  external_id, agent_id, task_type, event, created_at, duration_s,
  rework_count}]}. Sources: crosswalk / notion / feishu /
  google-drive / github / telegram / hub. Source stored verbatim; dedup on
  (tenant, source, external_id, event); rows with missing agent/time
  or unknown outcome are rejected and reported, never guessed.

- Telegram backfill (2026-12-17): local archive of the Agent Fleet
  group, 735 messages (msg 787-1530, 2026-12-12 to 12-13; the user
  account is frozen, Bot API cannot fetch earlier history). Only
  verifiable rows are recorded: explicit dispatch (new task with
  named assignee / reassignment), the reviewer's own PASS conclusion,
  the acceptor's own acceptance-merge, and the author's own
  rework-fixed report. Acks, requests, pending/quoted PASS and
  BLOCKED are excluded; duplicates by PR+head and cards already in
  the Crosswalk set are dropped. Result: 52 telegram rows
  (3 dispatched, 40 completed, 9 rework) appended to the backfill
  dataset (1356 crosswalk + 52 telegram = 1408 rows).
