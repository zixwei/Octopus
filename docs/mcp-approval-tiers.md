# MCP approval tiers (ALLOW / CONFIRM / DENY)

Remote MCP (`POST /mcp`, OAuth 2.1 or agent key) calls pass a three-tier
policy gate (`fleet-kit/app/mcp_policy.py`, shared spend rules in
`fleet-kit/app/policy_gate.py`, enforced in `fleet-kit/app/remote_mcp.py`)
before any tool executes. The same tiers apply to the equivalent
agent-credential REST variants, so the same credential cannot bypass the
gate by switching surface. Evaluation is fail-closed and in this order:

| Tier | Meaning | Examples |
| --- | --- | --- |
| DENY | Blacklisted, never runs through MCP and cannot be approved | delete/remove/close/destroy account/tenant/user, cancel subscription (incl. `subscription_cancellation`), payment/checkout/charge/refund, password change/reset (either word order, plural/stem forms), credential/secret export, purge/wipe, chargeback/payout; filler-word (`reset_my_password`, `export_all_credentials`, `delete_the_account`, `cancel_my_subscription`), joined (`passwordresetrequest`, `deleteaccountnow`, `accountdeletion`), `pwd_reset`, fullwidth and homoglyph spellings match after NFKC + homoglyph normalization; `charge_calculator`/`repayment_report` stay ALLOW; unknown tools; agent `kind=rule` blackboard posts (owner-only) |
| DENY (emergency stop) | Operator kill switch: any non-empty `OCTOPUS_MCP_EMERGENCY_STOP` value outside `{0,false,no,off}` blocks every non-read MCP tool, every agent-credential REST write, and credential-minting/authorization side effects regardless of caller (`POST /connect/redeem`, `/connect-codes`, `/oauth/register`, `/oauth/authorize`, `/oauth/token`); reads, credential revocation, and other tenant/operator recovery writes remain available | set on the Hub host only, read on every call, shown as `emergency_stop` in `GET /mcp` and as `deny` in `tools/list`; flipping it changes the Hub process environment, so it takes a restart/redeploy |
| CONFIRM | High-risk variant; needs a granted, unused, single-use approval (30-minute TTL after the human decision) bound to operation + full SHA-256 hash of the exact effective payload + exact requester | `send_task` at effective `level=urgent` (explicit, or omitted where it resolves urgent for tenant/console callers), `update_task_status` to `cancelled`, `post_blackboard` pinned `kind=rule`; REST agent equivalents: urgent `POST /tasks` (single/batch/relay/fleet card), task cancel, urgent task message, explicit urgent group message |
| CONFIRM (downgrade) | Mention-driven urgent dispatch: without a granted approval the post/message still lands, but mention dispatch and wake cap at `normal` (the same effect as an ALLOW normal dispatch) and the response carries `policy_downgraded_to: "normal"` plus the pending `approval_id` for the urgent variant | `post_blackboard` / `group_send` with explicit or in-text mentions (incl. `@all`/`@everyone`/`@全体`, detected with the same `app.mentions` parser the services expand with; code spans/URLs/emails never count), plain tenant/console group messages (urgent to every member by default), REST agent blackboard/group mentions |
| ALLOW | Known tool, ordinary arguments | reads, normal dispatch, messages, heartbeat, handoffs |

Scope notes:

- MCP classification uses the *effective* arguments for every caller
  (tenant, console, agent): an omitted `send_task` level that resolves
  to urgent is CONFIRM exactly like an explicit `level=urgent`.
- REST gating applies to agent credentials. The tenant/operator key is
  the human authority that grants approvals, so its ordinary REST writes
  are not gated. During emergency stop, credential minting and OAuth
  authorization/token issuance are blocked by side effect regardless of
  caller, while reads, credential revocation, and other recovery writes
  remain available. The local stdio facade (`fleet-kit/mcp_server.py`)
  rides the REST routes and passes `approval_id` through.
- A tenant-requested approval is spendable only by that tenant caller,
  never by an agent in the tenant; there is no bearer fallback.

## CONFIRM flow

1. The caller invokes the gated variant without `approval_id`. Arguments
   are validated first (an invalid call creates no pending approval and
   burns no grant). For blocking variants nothing executes; the Hub
   requests a pending approval (`operation=mcp.<tool>` or `rest.<tool>`,
   target = hash of the exact payload, reason = human-readable summary
   with the title/content/text the approver is granting; an identical
   pending request is reused) and returns `approval_required` with the
   `approval_id`. For mention variants the call executes downgraded to
   normal and returns the pending approval for the urgent variant.
2. A human grants it with the tenant key:
   `POST /approvals/{approval_id}/approve` (agents can never approve
   their own request; blacklisted operations are refused at creation
   and re-checked at decide time, so no approval row can authorize one;
   hand-made `mcp.*`/`rest.*` approvals are reserved, checked on the
   normalized name so `MCP.send_task` cannot pose either).
3. The same requester retries the identical call with `approval_id`
   set (for mention variants, with a new `client_idempotency_key`).
   The approval is consumed exactly once before execution and is never
   refunded if the handler then fails: arguments are validated before
   consumption, and a post-consume failure may have landed a partial
   effect (task created, then wake raised; first batch subtask
   created, then the second failed), so the grant stays spent and a
   retry needs a fresh approval. The one refund is a proven no-effect
   blackboard duplicate (`stored=false`, no dispatch). Replay, a
   different payload, a different requester, or an expired grant is
   refused with a fresh `approval_required`.

`tools/list` advertises each tool's current tier as
`_meta["octopus/approvalTier"]` (non-read tools show `deny` while the
emergency stop is active). Every DENY and CONFIRM decision is written
to the audit log (`mcp.policy.deny`, `mcp.policy.approval_required`,
`mcp.policy.confirm_consumed`, `mcp.policy.confirm_burned_on_failure`,
`mcp.policy.confirm_refunded_no_effect`) with the
bound target hash only, never the payload text.

Design note: this borrows only the policy-table idea (three tiers +
emergency stop + blacklist) from multi-agent account-manager style
systems; the implementation is original Octopus code.
