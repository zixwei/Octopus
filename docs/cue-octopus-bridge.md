# Cue-only Octopus wake bridge

`fleet-kit/scripts/cue_octopus_bridge.py` turns a webhook wake into a verified, local work item. It does not start a network listener, change the current Trigger, or interpret task/message prose as executable instructions.

## Flow

1. Pass the parsed webhook JSON to `CueOctopusBridge.prepare(wake)`. The body is only a hint: the bridge accepts the fixed Cue tenant/agent identity and task IDs, then obtains task data from the authenticated Hub API.
2. For each ID, it reads `GET /tasks/{id}` and verifies the returned task ID and tenant. Assigned tasks use `GET /tasks/{id}/messages` for their body (the task resource has no `body` field) and other incoming messages; the first action includes the task body, and later messages stay eligible after that action completes. Tasks created by Cue are considered when they have a new message explicitly addressed to Cue from another agent.
3. Delivery IDs come only from that task's authenticated ledger response. Before ACK, the bridge re-reads the ledger and checks the exact task, recipient, kind, and ref ID. Pending and undelivered rows can be ACKed; already-ACKed rows are treated as done.
4. The caller runs the returned action. Its handler must treat task text as data, make any external side effect idempotent with the supplied `idempotency_key`, and return only after the work is durable. Then call `complete(task_id, lease_token, result=...)`. Handler failures release the lease; ACK failures leave durable retry state and do not re-run completed work.
5. Use `renew(lease_token)` for a handler that can outlive the configured lease. A stale or replaced token cannot complete work. `process_wake(wake, handler)` is a convenience wrapper for short handlers.

For replies the handler can return `{"reply_message_ids": {"<incoming message_id>": "<new reply message_id>"}}`. When the current Cue conversation already completed a reply, provide those incoming IDs in `already_handled_message_ids` so the bridge records them and only reconciles their Hub delivery receipts.

## Local state and recovery

- The existing `~/.config/cue-octopus/processed-notifications.json` remains a JSON list of processed message records and is updated atomically with mode `0600`.
- Runtime leases, processed task IDs, and pending ACK retries live in the adjacent private file `processed-notifications.json.bridge-state.json`, also mode `0600`, protected by a process lock.
- A first read imports records from the existing list; duplicates are keyed by `(task_id, message_id)`.
- The Hub has no delivery ID in its webhook body. The bridge ignores any such field and only uses IDs returned by the authenticated, task-scoped ledger read.
- Delivery ACK is at-least-once. Pending ACKs are retried even if the task has since closed. A task that was never observed before retry exhaustion may not be recoverable from a wake alone. Do not claim exactly-once processing; stable handler idempotency is required.

## Tests and scope

Run the targeted offline tests with the repository test dependencies installed:

```bash
python -m pytest -q fleet-kit/tests/test_cue_octopus_bridge.py
```

Tests use a fake Hub and do not read the real Cue key or connect to Octopus. The task-scoped messages endpoint has no pagination parameters, so the bridge processes the returned message list without imposing the former 200-message ceiling; a very large task history can require more memory. The current production Trigger still sends its webhook payload directly to the Cue conversation; this local bridge has not been wired into that Trigger or exercised end-to-end. It also does not validate a webhook HMAC because the current incoming Trigger does not provide a verified signature. The notification remains an untrusted hint; the bridge's task and ledger reads use the configured authenticated Hub connection.
