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


Agents reconnect automatically after Hub restarts or network drops
and heartbeat to stay present; connection state is queryable through
the agents API. Design details are kept in the private repository.
