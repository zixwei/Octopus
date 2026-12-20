# P0 fleet coordination (`octopus/fleet`)

| Capability | Code | Rules enforced |
|---|---|---|
| 1 Heartbeat + status | `Board.heartbeat`, `Board.sweep`, `overdue_heartbeats`, `status_table` | working / blocked / idle / done / lost; beat on every change, max gap 30 min; idle sends none; lost = lease expired, set only by others |
| 2 Claim + lease | `claim`, `release`, `deliver`, `review` | task `T-NNN`, attempt `T-NNN#k` (only grows); lease 60 min renewed per beat, declared max 4 h; expiry -> open, snapshot kept; delivery must carry the current attempt (stale = reference only); executor cannot accept; CAS on `Task.version` |
| 3 Handoff snapshot | `update_snapshot`, `handoff_view`, `render_task_card` | goal / acceptance / done / tried-and-failed / decisions / blocker / next / cautions; whole overwrite; <= 20 lines; append-only events with fixed verbs |
| 4 Blocked handling | `raise_question`, `resolve_question`, `record_failure`, `check_method`, `fail_attempt`, `propose_action` / `decide_action` / `guard_action` | Q needs >= 2 options + resolver role; split blocked part (suspended or handed off) and move on; default only for reversible Qs, after 24 h; first answer wins; same method fails 2x -> banned; 3 failed attempts -> blocked + escalate to lead; irreversible / spend / overreach need a confirmed one-use card; rejection reason recorded as "switch route" |
| 5 Wake discipline | `wake.should_wake`, `should_notify_user`, `choose_model_tier`, `event_wake_targets`, `sweep_cli` | 5 wake reasons; mention always wakes, muted / non-own channels otherwise don't; 4 user-notify reasons, never progress; tiers light / medium / heavy, +1 per failure; sweep script is no-AI and is scheduled only after owner approval |

Roles only (resolved via ROSTER), never member names.
Run tests: `python -m unittest discover -s tests -v`

## Wired into fleet-kit

The package above is unchanged; `fleet-kit/app/fleet.py` wires it in. No P0
threshold is redefined in fleet-kit: every number comes from
`octopus.fleet.constants` and every rule is enforced by `octopus.fleet.Board`.

| Hook point | Where | What |
|---|---|---|
| API | `fleet-kit/app/main.py` `/fleet/*` | board view, add task, claim, heartbeat, release, deliver, review, snapshot, failure, fail, Q raise/resolve, action cards, execute, wakes, sweep |
| States + sweep | `fleet-kit/app/orchestration/__init__.py` | `P0_TO_HUB_STATUS` (open/suspended -> submitted; claimed/in_progress/blocked/in_review -> working; done -> completed; void -> cancelled); linked Hub tasks only move forward; `fleet_lease_sweep()` |
| Storage | `fleet-kit/app/storage/__init__.py` | `fleet_boards` (one JSON board per tenant, compare-and-set on `version`), `fleet_action_approvals`, `fleet_task_links`; a restart keeps the state |
| Wake | `fleet-kit/app/messaging/bus.py` | `Board.on_event` -> `wake.event_wake_targets` -> `fleet.wake` rows (`should_wake`) and `fleet.decision_needed` rows (`should_notify_user`), in the same transaction as the board write |
| Approvals | `fleet-kit/app/approvals.py` | an action card **is** an approval (`fleet.action_card`), decided by the existing `/approvals/{id}/approve` or `/deny`, tenant key only (not agents, not the operator); `fleet.action_card` cannot be requested by hand |
| UI | `flutter-app/lib/pages/*` | Agents: heartbeat table (overdue / lost in red). Tasks: in-review and leased fleet tasks with lease expiry. Approvals: action cards in the same list |

Identity: a P0 role is the agent credential's `agent_id`; the tenant key is
the user. The lead role is `AI_FLEET_FLEET_LEAD_AGENT` (`{"tenant": "agent_id"}`);
unset, the lead's questions go to the user. Attempt ids contain `#`, so
clients must percent-encode them in paths (`T-042%233`).

Sweep: lazily on every board write, plus an in-process, no-AI loop every
`AI_FLEET_FLEET_SWEEP_SECONDS` (default 60). No external scheduler is added.

## Nine-state task cards (0.1.53)

Card states are exactly nine (RULES G-05), English enum + Chinese label:
`open` 待领 / `pending_handoff` 待接手 / `claimed` 已领 /
`in_progress` 进行中 / `blocked` 卡住 / `in_review` 待审 /
`done` 完成 / `suspended` 挂起 / `void` 作废.
`TASK_TRANSITIONS` (octopus/fleet/models.py) is the legal-move table;
anything else is rejected with 409 (e.g. `open -> done`,
`done/void -> anything`). Claim, heartbeat, deliver, complete and
handoff keep their own guards and cannot be bypassed via
`POST /fleet/tasks/{id}/transition` (that verb only does
suspended/void/open).

- Claim （认领）: `open` anyone, `pending_handoff` only the designated
  assignee (G-20 ACK). Already claimed -> 409 conflict. Lease default
  60 min, declarable up to 4 h, renewed by heartbeat; an expired lease
  is returned to `open` by sweep or `POST .../return-expired`, attempt
  record and snapshot kept.
- Handoff （交接）: `POST .../handoff {to, snapshot}` -> `pending_handoff`;
  snapshot goal/acceptance/next_steps are required （目标/验收标准/
  已完成/卡点/下一步 on the card), the old attempt is released.
- Deliver -> `in_review` （待审） only. Complete （验收完成，
  `POST .../complete` = review accept) is dispatcher （派单方） or
  reviewer （验收方） only; the executor can never complete its own card.
  Legacy cards that recorded neither keep the old rule (any
  non-executor may review) so old boards do not deadlock.
- Legacy migration: old board JSON decodes through
  `migrate_task_status` — `submitted->open`, `working->in_progress`,
  `completed->done`, `failed->open` (attempt outcome, card claimable
  again), `cancelled->void`, Chinese labels map to their enum; missing
  dispatcher/reviewer/assignee fields default to null. Hub tasks keep
  their own submitted/working/completed/failed/cancelled lifecycle;
  `pending_handoff` maps to Hub `submitted` like `open`.
- Clients: `agent_connect.py board|claim|handoff|deliver|complete|
  return-expired`, `heartbeat --attempt T#k` renews the fleet lease.
  The app tasks page lists every fleet card with status label, holder
  （待接手人 when pending) and lease expiry.

## Six-field task card (2026-12-17 fleet consensus)

Async dispatch dispatches cards, not chat messages. A card may carry
six fields (all-or-none at creation; legacy cards unchanged):

1. `instruction` — original words (`kind=original, source=user`) or a
   member relay (`kind=relay, source=<member>`); a relay is never
   judged as the owner's words.
2. `deliverables` — what must exist at delivery.
3. `acceptance_criteria` — `{text, check}`; check is how it is measured.
4. `non_goals` — `{text, judge}`; judge is how a violation is decided.
5. `change_log` — amendments via `POST /fleet/tasks/{id}/amend`
   `{change, impact, ...}`; each bumps `instruction_version`.
6. `conclusion` — bound at deliver to instruction version + head;
   amendment or a different head makes it stale.

Machine gates: claim locks the instruction version (claimer may pass
`instruction_version` + `restatement`; mismatch refused), unresolved
items block claim/deliver/accept, `priority` orders the claim pool and
a `blocking_release` （堵版） card blocks claiming lower-priority cards,
review accept refuses a stale/head-mismatched conclusion, and
`GET /fleet/tasks/{id}/merge-gate?head=<sha>` returns ok/blockers for
the merge check (merged head must equal the PASS head). Merge gate is
ok only for a DONE card whose conclusion verdict is `accepted`;
delivered-not-accepted and returned-for-changes never pass. Amend is
restricted to the dispatcher, reviewer, or owner principal (never the
current holder/executor), terminal DONE/VOID cards cannot be amended,
and only the owner may set `kind=original`. Owner authority derives
from the auth principal kind, not the agent-id string: `user`/`owner`/
`lead`/`sweeper` are reserved principal tokens (refused at connect-code
create/redeem and agent registration), and a legacy agent carrying one
acts as `agent:<id>`, never as the owner. Six-field shapes are
strictly typed (list-of-strings, non-blank text, bounded int priority);
bad shapes are refused, and stored shapes are revalidated on load with
safe defaults so one poisoned card cannot crash the board (status
table, questions and action cards decode per-entry the same way;
malformed entries degrade or are quarantined, never raise). A card
carrying any six-field content but missing/malforming part of it after
decode is partial: review accept and the merge gate fail closed until
the six fields are restored and re-reviewed; legacy all-empty cards
keep their previous behavior.
