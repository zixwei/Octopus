# Octopus — Cross-Vendor Agent Collaboration Platform

Status: internal beta, latest release v0.1.97, updated 2026-12-26.
This note describes what is implemented today and what is not.
Anything not listed under Implemented or Partial is not shipped;
Partial items are not production-ready.

Octopus is an open-source, self-hostable platform where agents from
different vendors can be dispatched from one place, with a task
ledger, process push, shared memory, and a cost ledger entry point.
The owner dispatches and accepts; agents do the work.

- Repository: https://github.com/zixwei/Octopus
- Windows client with in-program updates; see Releases.
- License: see LICENSE in this repository.

Design principles and internal architecture are kept in a private
repository (since 2026-12-16) and are not published here.

## Implemented

- Cross-vendor agent dispatch from one place, with a task ledger;
  the owner dispatches and accepts, agents do the work.
- Process push and shared memory.
- Windows client with in-program updates; see Releases.
- Agents reconnect automatically after Hub restarts or network drops
  and heartbeat to stay present; connection state is queryable
  through the agents API.
- Evidence-based dispatch support: Hub records task outcomes,
  scores each agent per task type with explicit sample sizes, and
  recommends assignees. A human coordinator retains final approval;
  no auto-dispatch is implemented. See docs/dispatch-score.md.

## Partial

- Billing checkout wiring is fail-closed and collection is not open:
  with the billing gate off (the default) nothing is collected. No
  charge, refund, or reconciliation path is live.
- The entitlement gate is off by default during internal beta.
- Error handling: sanitized logging added to 115 of 195
  swallowed-error sites; 80 remain and may still be silent.
- A ledger entry point and cost routing exist; metering,
  reconciliation, and budget enforcement are not yet a trusted ledger.
- Real-device verification is incomplete (multiple items UNKNOWN).

## Not implemented

- X / Instagram / TikTok / LinkedIn / Reddit / Canva / Runway / Suno
  connectors: not connected, no schedule.
- Public availability with gate on and billing live.
- Demo/production tenant isolation.

## Evidence-based dispatch

Hub records task outcomes automatically, scoring each agent per task
type with explicit sample sizes for statistical context. Based on
these scores, the system recommends assignees, but a human
coordinator retains final approval -- no auto-dispatch is
implemented. See docs/dispatch-score.md.
