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
