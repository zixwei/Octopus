# Group-chat collaboration modes + shared context

Additive on group chat v0.1 (`docs/group-chat-spec-v0.1.md`). Every step is
an ordinary single-agent task; `POST /tasks` is unchanged. Progression is
reconcile-on-read: `GET .../collab-runs/{run_id}` (or `POST .../advance`)
dispatches whatever became due, idempotently, so no step is ever dispatched
twice.

## Modes (`POST /group-chats/{id}/collab-runs`)

| mode | body | behaviour |
|---|---|---|
| `parallel` | `participants[]` | all dispatched at once; run completes only if all complete, fails if any fails/cancels once all are terminal |
| `review` | `participants[]`, `lead_reviewer` | executors in parallel; when all are terminal the lead reviewer (never an executor) is dispatched with every outcome and closes the run |
| `relay` | `chain[]` | A2A chain, one link at a time, `relayed_from_task_id` set; a failed/cancelled link fails the run and stops the chain |
| `commander` | `commander`, `assignments[{agent_id, instruction, card, action?}]` | assignments in parallel; when all are terminal the commander (never an assignee) aggregates and closes. Every assignment MUST carry a six-field task card + lease (below); no card = invalid dispatch |
| `review_flow` | `drafter`, `reviewer`, `finalizer` | three stages in order draft -> review -> finalize; finalize dispatches only after the review task completes, a failed/cancelled draft or review fails the run and finalize never dispatches. Reviewer != drafter, finalizer != reviewer |

All modes take `goal` (1-4000 chars) and `client_idempotency_key`; a retry
with the same key returns the same run with `stored=false`. Participants
must be current, Active members. Access: tenant key or member agent key;
non-members get 404. Responses carry `steps[]` (role, agent, task_id,
task_status) and `newly_dispatched[]` (steps dispatched by this call).

## Shared context

- `GET /group-chats/{id}/shared-context` -> `{version, entries[]}`.
- `POST /group-chats/{id}/shared-context/ops` with
  `{op: "append"|"clear", text?, expected_version?, client_idempotency_key}`.
  A repeated key changes nothing (`stored=false`). `expected_version` is an
  optimistic lock: a stale writer gets 409 naming the current version.
  Each accepted op bumps the version by one and emits
  `group.context.updated`. Caps: 100 entries / 32000 chars / 4000 per entry.
- Dispatched step bodies embed the current shared-context snapshot
  (version + last 20 entries) and the ops endpoint, so members can read
  and append as they work.

Implementation: `fleet-kit/app/group_collab.py` (own tables, created
lazily), routes in `fleet-kit/app/main.py`, tests in
`fleet-kit/tests/test_group_collab.py`.

Dispatch-time rules (wuse review F1-F6): membership is re-checked when a
step becomes due and again immediately before its task is created, not
only at create -- a due step whose agent was removed mid-run (including
while its dispatch body / context snapshot was being built) is never
dispatched (no task, no context snapshot) and the run
fails with `failure_reason=member_removed:...`; re-adding the member does
not resurrect a terminal run. Closer / commander / next-relay-link bodies
embed every earlier step's outcome (report text -- for a failed/cancelled
step, its agent's latest message, since `report_message_id` is only
written on completion -- `failure_reason`, COMPLETED artifact
links), since agent keys cannot read predecessor tasks. Budget or
not-Active refusals are isolated per step: the step stays `pending` with
`dispatch_blocked` set, GET run/list stay readable, and a later reconcile
retries. `GET .../collab-runs` (list) wakes/auto-invokes whatever it
dispatches, like GET run / advance, and returns `newly_dispatched`.

Wake / auto-invoke (F7): every dispatch path (create, GET run, list,
advance) wakes the dispatched agent with reason `group_collab`, which is
registered in `wake_notify.REASONS` (email label included) and in every
auto-invoke allowed-reason set (`api_adapter.maybe_auto_invoke`,
`codex_runner`, `vendor_runners`) -- an unregistered reason is silently
`ignored` by notify and refused by auto-invoke, so near_realtime API
agents would never start. Wake failures are isolated per step/channel
and never fail the committed dispatch or read; an unexpected
`create_task` failure is isolated per step (`dispatch_blocked=
dispatch_failed:<type>`, retried by a later reconcile) and one run's
reconcile failure never hides the rest of a list. Known window (M1): a
removal landing between the last membership re-check and `create_task`
can still create that step's task, but its body snapshot predates the
removal, so no post-removal context leaks; removal does not cancel
in-flight tasks (v0.1 `remove_member` semantics).

## Commander template, structured guard, @mention disambiguation (card1)

Mechanism rewrite inspired by ldjx7/multi-agent-account-manager
(Apache-2.0, ideas only; no code copied). Implementation:
`fleet-kit/app/review_flow.py`, tests
`fleet-kit/tests/test_review_flow_card1.py` (variant matrix included).

- **Six-field card + lease**: each commander assignment carries
  `card{instruction{text,kind,source}, deliverables[],
  acceptance_criteria[{text,check}], non_goals[{text,judge}],
  change_record{change,impact},
  conclusion_binding{instruction_version,head,invalidation},
  lease_minutes}` (lease 5-240, default 60). The card is created on
  the fleet board (`T-cmd-...`, reviewer = commander) before any hub
  dispatch; step views carry `card_id` + `lease_minutes`. A dispatch
  without a card, or with a malformed one, is 400 and stores nothing.
- **Structured guard, no keywords**: an assignment may declare
  `action{kind,target,amount,confirmation}`. `kind` is canonicalised
  at one normalization layer (fixpoint percent/escape/base64 decode,
  NFKC, casefold, confusable folding, separator stripping) and then
  classified: allowlisted kinds (read/research/draft/write_code/
  review/test/dispatch/summarize/translate) pass; R-01 kinds (spend,
  pay, purchase, upgrade, subscribe, order, trade, transfer, sign,
  account/identity change, delete, publish, create/delete bot,
  merge, deploy) require `confirmation{confirmed_by: user|owner,
  fingerprint}` where the fingerprint binds canonical kind + raw
  spelling + target + amount + exact assignee. Confirmation validity
  binds the authenticated actor class: only a user-authenticated
  (tenant-key) request may assert user confirmation -- an
  agent-authenticated dispatch can never confirm by computing the
  (unkeyed) fingerprint. Each confirmation is consumed once, bound
  to its dispatch instance (chat + client key + assignment index);
  replay in another run is refused, same-instance retry is
  idempotent. Unknown/malformed kinds fail closed. Free-text
  wording never classifies an action, which makes declaring the
  structured `action` the dispatcher's duty: an undeclared
  high-risk instruction is not classified here and downstream
  execution-side R-01 still applies.
- **@mention disambiguation**: same-name members are addressed as
  `@name(channel#id-prefix)` (prefix >= 4 chars) or by exact agent
  id. A bare `@name` matching several members raises a clarification
  error listing the unambiguous candidate tokens; it never guesses a
  dispatch target. `review_flow.resolve_mention` / `parse_mentions`
  (code spans, URLs and emails never count as mentions).
- **Review three-stage**: `review_flow.next_stage` is the stage
  machine (draft -> review -> finalize, review may return work to
  draft); the collab run enforces the same gate at dispatch time.
  The reviewer outcome is structured: reply payload
  `{text, review_outcome: "completed" | "returned"}`. `returned`
  inserts a new draft + review round before finalize and finalize
  never runs on a return (cap 10 returns, then the run fails);
  free text alone never decides the outcome.

Real-device behaviour is UNKNOWN until verified on the desktop app;
the API above is covered by tests only.
