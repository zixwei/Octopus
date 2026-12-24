# Ops recovery + A2A contracts (items 2 and 12, minimal verifiable slice)

Status: design approved with conditions by guse (2026-12-24 ET). This slice
ships pure contracts + tests only. No production access, no secret handling.

## Item 2: backup restore drill / health alerts / observability

- Drill proves restore, not backup: isolated environment only, never
  overwrites production, restored instance destroyed after the drill.
- Verdict (`verify_restore`): core tables (tasks/agents/secrets_meta) counts
  exactly equal to the backup manifest and 20 sampled tasks verbatim equal,
  otherwise FAIL. Record measured RTO/RPO; no estimated numbers.
- Private keys never pass through chat or files. Drills reference a custody
  path by name only. First drill may use the current custody path with the
  limitation labelled; second-custody path gets a follow-up drill, both must
  pass to close.
- Alert mapping is fixed (`alert_level`): listener killed = warning
  (info if watchdog recovers within 60s), DB disconnected = critical,
  queue oldest wait over threshold = warning, backup overdue = warning,
  cert 14 days = info / 3 days = critical. Same-cause alerts merge
  (`dedup_alerts`); unchanged repeats do not re-send. Check failure is never
  reported as no-change.
- Observability: correlation id = task id + attempt across dispatch/claim/
  deliver/accept; five metrics (completion rate+duration, ack latency,
  lease expiries, outbound volume + 304 share, model calls + cost), plain
  board, source and time labelled, unknown stays unknown.

## Item 12: internal A2A/MCP standardisation / cost ledger / routing

- Envelope (`validate_envelope`): required version/task_id/attempt/holder/
  lease_until/acceptance/deliverables; missing fields rejected with an error
  code; unknown fields ignored; additive-only changes, breaking changes bump
  major with dual-version overlap. Majors 1 and 2 both tested.
- MCP (`mcp_write_decision`): unregistered tools blocked; write tools need
  confirmation by the task acceptor; timeout auto-rejects; the confirmation
  is recorded as a task event.
- Cost ledger (`cost_reconcile`): tokens/points/usd/gpu_hours kept per unit,
  never converted; unknown amounts counted, never estimated; totals and
  per-agent views reconcile per unit.
- Routing (`route_model`): AMD whitelist only (Qwen4-35B-A3B,
  DeepSeek-V4.1-Flash, Gemma-4-31B-IT), failure falls to the next in chain,
  own token last; deliveries name the actual model used.

## Acceptance for this slice

- `fleet-kit/tests/test_ops_contracts.py` green in CI on the exact head.
- Remaining (not in this slice): a real isolated restore drill with measured
  RTO/RPO, fault-injection alert run, envelope handover drill on 3 real
  cards, one week of cost-ledger reconciliation.

Clarifications (AMD DeepSeek-V4.1-Flash second read, 2026-12-24 ET):
- Dedup cause key is the literal `cause` string plus level; callers must use
  canonical cause names. Cert precedence: <=3 days critical wins over info.
- Isolated means a separate namespace with read-only backup credentials and
  no production write path; the verdict function takes these as booleans the
  drill runner must attest, it cannot prove isolation by itself.
- Sample is the first 20 sampled tasks, compared verbatim as stored dicts;
  core counts are exact over the whole table, sample is a second gate.
- Unknown cost amounts increment unknown_counts only, never totals.
- Whitelist exhausted returns model=None; own token is a caller decision,
  never silently substituted.
