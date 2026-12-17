# MCP approval tiers (ALLOW / CONFIRM / DENY)

Remote MCP (`POST /mcp`, OAuth 2.1 or agent key) calls pass a three-tier
policy gate (`fleet-kit/app/mcp_policy.py`, enforced in
`fleet-kit/app/remote_mcp.py`) before any tool executes. Evaluation is
fail-closed and in this order:

| Tier | Meaning | Examples |
| --- | --- | --- |
| DENY | Blacklisted, never runs through MCP and cannot be approved | delete account/tenant/user, cancel subscription, payment/checkout, password change/reset, credential/secret export, purge/wipe; unknown tools |
| DENY (emergency stop) | Operator kill switch: `OCTOPUS_MCP_EMERGENCY_STOP=1` blocks every non-read tool; read-only tools keep working for inspection | set on the Hub host only, read on every call, shown as `emergency_stop` in `GET /mcp` |
| CONFIRM | High-risk argument variant; needs a granted, unused, single-use human approval bound to operation + target + requester | `send_task` with `level=urgent`, `update_task_status` to `cancelled`, `post_blackboard` pinned `kind=rule` |
| ALLOW | Known tool, ordinary arguments | reads, normal dispatch, messages, heartbeat, handoffs |

## CONFIRM flow

1. Agent calls the gated variant without `approval_id`. Nothing executes.
   The Hub requests a pending approval (`operation=mcp.<tool>`, target =
   the concrete task/agent/rule-content hash; an identical pending
   request is reused) and returns `approval_required` with the
   `approval_id`.
2. A human grants it with the tenant key:
   `POST /approvals/{approval_id}/approve` (agents can never approve
   their own request).
3. Agent retries the same call with `approval_id` set. The approval is
   consumed exactly once before execution; replay, a different target,
   or a different requester is refused with a fresh `approval_required`.

Blacklisted operations are also refused at `POST /approvals`
(`403 operation_blacklisted`), so no approval row can ever authorize one.

`tools/list` advertises each tool's base tier as
`_meta["octopus/approvalTier"]`. Every DENY and CONFIRM decision is
written to the audit log (`mcp.policy.deny`,
`mcp.policy.approval_required`, `mcp.policy.confirm_consumed`).

Design note: this borrows only the policy-table idea (three tiers +
emergency stop + blacklist) from multi-agent account-manager style
systems; the implementation is original Octopus code.
