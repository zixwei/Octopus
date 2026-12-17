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
  rework_count}]}. Sources (allowlist): crosswalk / notion / feishu /
  google-drive / github / telegram. hub is rejected on import
  (hub rows come only from real task events); bad-shaped rows are
  rejected per-row with reasons, never 500 the batch; dedup on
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

- Verified-before-counted (owner order 2026-12-17): historical rows
  are verified against their source before recording or counting.
  Import accepts only `verified: true` rows; unverified rows and
  placeholder task types are rejected and reported; scoring reads
  verified rows only. Live Hub events are first-party observations
  and recorded verified.
- Verification pass 2026-12-17 over the 1408-row set (1356 crosswalk
  + 52 telegram) plus the Notion Agent-Fleet board (63 cards, read
  live via the Notion connector): crosswalk agent/time/duration all
  matched card originals; the REQUIRED task_type placeholder was
  unverified and relabeled `unclassified` (never used for per-type
  recommendation); 238 crosswalk rows assigned to owner/hub/user
  were excluded from agent stats. Telegram 52 rows matched archive
  originals. Notion: 54 dispatched rows verified (assignee +
  created time); 39 done cards have no verified completion
  timestamp and 9 cards have no assignee, all excluded and listed
  separately. Verified dataset: 1224 rows (1118 crosswalk,
  52 telegram, 54 notion); unverified list kept apart, never counted.
- Telegram wuse-archive backfill 2026-12-17: wuse archive
  (wuse-messages.jsonl, 1533 messages msg 141-2119, file library
  tg-archive/) merged with the guse local 735 and deduped to 1647
  unique messages; wuse ts verified as UTC against local epoch.
  Same extraction rule as above (first-person dispatch / reviewer
  PASS / acceptor acceptance / author rework only; acks, requests,
  FAIL/BLOCKED and relays excluded). Result: 51 new verified
  telegram rows (2 dispatched, 33 completed, 16 rework); verified
  dataset now 1275 rows (1118 crosswalk, 103 telegram, 54 notion).
- Google Drive backfill check 2026-12-17 (Drive connector, connected):
  searched fleet docs (name/fullText: fleet, division, task board,
  handoff, health check, briefing, quota, dispatch). Found:
  Agent-Fleet混合方案 (shared rules/division doc, 2026-11-03 to
  11-21), 舰队体检报告（试点） (framework research report,
  2026-11-04), FL-022-verification-report-2026-11-14.md (wuse
  verification deliverable, date only, no dispatch/completion
  timestamps), YPP division chart and Fleet-API sheet (no task
  events). Drive holds rules and deliverables, not a task-event
  ledger: no verifiable dispatched/completed/rework rows with
  agent + timestamp, so 0 google-drive rows enter the verified
  set. The FL-022 deliverable is listed unverified (date-only,
  no dispatch record; already tracked via the Notion board).

## Quota sync + smart account switching

Idea borrowed (not code) from multi-agent account managers: prefer
the account with the most quota left. Octopus only syncs snapshots
the tenant obtained through an official/authorized interface; it
never calls a provider, never reverse-engineers a private interface,
and never accepts credentials (secret-shaped fields are rejected).

- Sync: `POST /dispatch/quota-sync` (tenant-admin only; an agent key
  gets 403) with `{rows:[{agent_id, account_ref, provider, source,
  remaining_ratio | remaining+limit+unit, reset_at, observed_at}]}`.
  Source allowlist: official_api / official_dashboard_export /
  authorized_connector / manual_verified. Bad rows are rejected
  per-row with reasons; an older observed_at never overwrites a
  newer snapshot; unknown agent / future timestamps / remaining
  over limit are rejected, never guessed.
- Freshness: snapshots older than OCTOPUS_QUOTA_TTL_HOURS (default
  24h), or read before a reset_at that has since passed, are stale:
  shown with age and last ratio, excluded from scoring and picking.
  No snapshot = unknown: neutral, no bonus and no penalty.
- Recommend: `GET /dispatch/recommend` now carries per-agent quota
  (best account), quota_bonus = OCTOPUS_DISPATCH_W_QUOTA (default
  0.2) x fresh remaining_ratio, and combined_score = base score +
  bonus (base score untouched). A fresh exhausted (ratio 0) agent
  moves to blocked_by_quota instead of recommendations.
- Pick: `GET /dispatch/quota` lists snapshots with status;
  `GET /dispatch/quota/pick?agent_id=` returns the fresh account
  with the most quota left (ties: sooner reset first),
  auto_switch=false. Coordinator approval still required; nothing
  is switched or dispatched automatically.

- Quota sync hardening (PR #303 review fixes): `rows` is required
  and must be a list -- absent/falsy/non-list rows and the
  `{"snapshots": [...]}` export shape are visible rejections, only
  an explicit `[]` syncs zero. Concurrent syncs cannot rewind a
  snapshot (conditional upsert inside BEGIN IMMEDIATE); an older
  observed_at is stale_ignored, equal observed_at is
  last-writer-wins. Accepted-but-already-stale rows are counted as
  stale_synced. Secret screening is recursive over nested keys with
  separator-normalized matching (api-key/bearer/private_key/
  session_id spellings, password aliases pwd/passphrase/pass/pswd/
  cred, digit-suffixed aliases pass2/auth2/key2, and a bare key
  segment included; innocuous author/monkey/keyboard fields pass)
  and rejects secret-shaped values in stored text fields
  (account_ref/provider/unit), including the full AWS key-id
  prefix family (AKIA/ASIA/ABIA/ACCA/AGPA/AIDA/AIPA/ANPA/ANVA/
  APKA/AROA/ASCA), common vendor token shapes (glpat-/npm_/pypi-/
  dop_v1_/sk-ant-), URL-embedded passwords, JSON-shaped
  assignments, credential words anywhere in a ref with a
  digit/entropy suffix (my-token-value-12345678, apiKey12345678,
  acctpassword-12345678), and stringified-JSON credentials in
  discarded fields. Matching runs on a normalized form (NFKD,
  zero-width/format characters stripped, Cyrillic/Greek
  confusables and leet spellings folded), so zero-width,
  fullwidth, homoglyph, and inner-space spellings do not slip
  past; Auth0, unit=tokens, tokenizer123, and descriptive
  word-structured hyphenated refs stay allowed.
- Quota read path is fail-closed: a stored row with a non-finite or
  out-of-[0,1] ratio, bad amounts, or unparseable timestamps reads
  as status unknown with degraded=true and an error reason -- never
  fresh, pickable, or bonus-bearing, and never a 500. Snapshots,
  pick, and recommend expose degraded/quota_degraded plus
  quota_error instead of silently labelling agents unknown. A
  secret-shaped stored text value (pre-fix/direct-DB row) likewise
  reads degraded with the value redacted, never echoed. Exhaustion
  is derived from remaining == 0 when amounts are present and
  ratios keep full precision, so remaining=1 of limit=1e15 is
  fresh, not exhausted; the displayed ratio is derived from
  remaining/limit when a limit is present, is 0.0 when remaining
  is 0, and is null when a positive remainder has no limit to
  cross-check a stored ratio of 0 (magnitude unknown, still
  fresh/pickable, ranked below known ratios, no bonus).
- Quota conventions: naive/date-only timestamps are interpreted as
  UTC (explicit offsets recommended); TTL env is clamped to
  1..720h and the quota bonus weight to 0..10; pick and
  best-by-agent share one tie order (highest usable ratio, sooner
  reset instant, then account_ref); pick for a nonexistent agent
  returns agent_exists=false with an error, distinct from an
  existing agent with no usable quota. Audit limitation (M6): only
  the latest snapshot per account is retained with
  source/observed_at/synced_at; no actor/history/rejection log yet.
