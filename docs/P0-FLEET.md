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
