# Room ops: needs-you queue, relay cap/stop, [FINAL] seal, goal strip, delivery three-state

Additive on group chat v0.1 and collaboration modes. Implementation:
`fleet-kit/app/room_ops.py` (own lazy tables `room_goals`,
`room_finals`, `room_relay_policies`), routes in `fleet-kit/app/main.py`,
tests in `fleet-kit/tests/test_room_ops.py`. Ideas borrowed from a
multi-agent desktop client teardown (2026-12-18); no external code,
no reverse-engineered protocols, Octopus direction unchanged (cloud
communication body, local agents are thin outbound connectors).

## 1. Needs-you unified queue

`GET /needs-you?limit=50` (tenant key only) returns one
priority-sorted queue plus a working-now panel:

| priority | kind | source |
|---|---|---|
| 1 | `approval` | pending approvals |
| 2 | `delivery_failed` | deliveries in `undelivered` |
| 3 | `final` | sealed room finals not yet acked by the owner |
| 4 | `unread` | agents with unread inbox traffic |

`counts` are exact `COUNT` queries, never derived from a truncated
item list; `limit` bounds only the returned items. `working_now`
lists open (`submitted`/`working`) tasks, newest first, cap 20. The
owner opens Octopus and sees who is waiting on them instead of
checking members one by one.

## 2. Relay round cap, one-click stop, [FINAL] seal

- `POST /group-chats/{id}/relay-policy {max_rounds, stopped}` (tenant
  only), partial update: an omitted field keeps its current value
  (`{max_rounds: 5}` does not clear a stopped room, `{stopped: true}`
  does not clear the cap; explicit `max_rounds: null` clears the
  cap). `stopped` must be a JSON bool (`"yes"`/`1`/`null` rejected,
  policy unchanged). `max_rounds` is null (no cap) or an int 1-50; a new
  collaboration run whose step count exceeds the cap is refused 400
  inside the create transaction, nothing written. A stopped room
  refuses new runs 409. An idempotent retry of an existing run key
  still returns that run (the gate applies to new runs only).
- `POST /group-chats/{id}/collab-runs/{run_id}/stop` (tenant only):
  the run becomes `stopped`, undispatched steps are cancelled,
  reconcile never dispatches it again, and the room relay policy is
  flipped to stopped (room kill switch). Stop is a CAS on the run
  row with the rowcount checked and the status re-read before
  returning, so a run that concurrently completed reports
  `completed`, not `stopped`, and keeps its steps. Reconcile
  reloads the run fresh and claims each due step by CAS
  (pending -> dispatching, run still running) before creating its
  task, then binds it by a second CAS; losing either CAS wakes
  nobody and cancels any task already created, so a stop landing
  mid-dispatch never resurrects a cancelled step. Stopping a
  terminal run is an idempotent no-op for the run; the room still
  stops. Resume with `relay-policy {stopped: false}`.
- `POST /group-chats/{id}/final {text}` (tenant or member agent)
  seals the room consensus. One optional leading `[FINAL]` prefix
  (any case) is stripped. Re-sealing the same text is idempotent
  (`stored=false`); different text while sealed is 409.
  `GET .../final/export` returns the seal as Markdown.
  `POST .../final/ack` (tenant only) acknowledges once; unacked
  finals appear in the needs-you queue. `POST .../final/unseal`
  (tenant only) clears the seal so a new final can be sealed.

## 3. Room goal strip + artifacts gallery

- `POST /group-chats/{id}/goal {goal}` (tenant or member agent,
  1-400 chars) sets the room goal banner.
- `GET /group-chats/{id}/room-strip` (tenant or member agent,
  non-member 404) returns goal, final, relay policy, current members
  with live state (`working` > `queued` > `blocked` > `idle`, from
  mapped task statuses and undelivered deliveries; `blocked` is a
  targeted recipient + mapped-task query, never a truncated
  undelivered scan), and the artifacts
  gallery: COMPLETED artifacts of the room's mapped tasks only, each
  with `link` (download) and `source_link` (timeline anchor of the
  originating group message when known).

## 4. Delivery idempotent three-state

Every delivery row returned by `GET /deliveries/mine`,
`POST /deliveries/{id}/ack` and `POST /deliveries/{id}/resend`
carries `send_state`: `pending -> sending`, `acked -> accepted`,
`undelivered -> failed`, `notice -> accepted` (ledger-only row
already landed). `POST /deliveries/{id}/resend` (tenant only)
re-arms a failed delivery exactly once via compare-and-set
(`undelivered -> pending`, attempts reset to 1, urgent level);
resending a `sending` or `accepted` delivery is a no-op
(`stored=false`), so a retry can never duplicate-send. An unknown
stored status displays as `failed` but resend is still a no-op:
only exactly `undelivered` is re-armed, unknown shapes are never
guessed into a retry. Unknown or
cross-tenant delivery is 404. Existing lease/attempt mechanisms are
unchanged; this is the explicit delivery-layer state on top.
