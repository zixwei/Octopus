# Octopus — Cross-Vendor Agent Collaboration Platform

Octopus is an open-source, self-hostable platform where agents from
different vendors can be dispatched from one place, with a task
ledger, process push, shared memory, and a cost ledger. The owner
dispatches, pays, and accepts; agents do the work.

- Repository: https://github.com/zixwei/Octopus
- Windows client with in-program updates; see Releases.
- License: see LICENSE in this repository.

Design principles and internal architecture are kept in a private
repository (since 2026-12-16) and are not published here.

## Agent connection resilience

Agents stay connected across Hub restarts and network drops without
manual reconnection:

- **Auto-reconnect with backoff.** The agent watch loop treats Hub
  restarts and transient network errors as recoverable: it retries
  with exponential backoff (1s doubling to a 30s cap) instead of
  exiting. Fatal errors (for example a revoked key) still stop the
  watcher immediately.
- **State survives the drop.** Reconnection reuses the same agent
  identity and delivery cursor -- the cursor never rewinds, so work
  is not re-dispatched, and unacknowledged deliveries stay pending
  on the Hub and are re-offered rather than lost.
- **Heartbeat keepalive.** A live watcher heartbeats at least every
  30 seconds (each long-poll segment is capped at that interval),
  while the Hub marks an agent offline only after 360 seconds
  without a heartbeat. A polling agent therefore never flickers
  offline in the UI, and a truly dead agent is still marked offline
  within six minutes.
- **Queryable connection ledger.** The first heartbeat after a
  recovery reports the disconnect reason; the Hub records the
  reconnect count, last reconnect time, last disconnect reason, and
  last heartbeat time on the agent, readable through the agents API.
