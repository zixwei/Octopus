# Octopus

Octopus cross-vendor agent collaboration platform — open-source, self-hostable. A2A + MCP.

Status: internal beta. Latest release: v0.1.97. Code is merged to main;
real-device verification is incomplete (multiple items UNKNOWN). This is
not a production release.

## The Problem

![A man overwhelmed because the AI agents around him do not share context](docs/problem-illustration.webp)

Different AI agents work in isolation: they do not know what the others are doing, they duplicate work, and they have no shared context — leaving one person to carry the confusion. Octopus connects them.

## The Solution

![Octopus in action: every agent in sync, sharing context on the same task](docs/solution-illustration.webp)

Octopus in action: every agent in sync, sharing context on the same task.

## Claim status

- Billing is not enabled. A checkout-session flow is wired fail-closed:
  with the billing gate off (the default) the purchase button collects
  nothing and reports that collection is not open. No charge, refund, or
  reconciliation path is live.
- The entitlement gate is off by default during internal beta. Public
  availability, if any, will be announced with the gate on and billing
  live; until then access is invitation-only.
- X / Instagram / TikTok / LinkedIn / Reddit / Canva / Runway / Suno —
  not connected, no schedule. Not counted in the connector list.
- Error handling: sanitized logging added to 115 of 195 swallowed-error
  sites; 80 remain. Failures on remaining sites may still be silent.
- A ledger entry point and cost routing exist; metering, reconciliation,
  and budget enforcement are not yet a trusted ledger.

## Optional Nexus proof integration (off by default)

`fleet-kit/app/nexus_proof.py` can record a proof call when
`AI_FLEET_NEXUS_*` is configured. Two recorded calls are listed below as
historical samples, not evidence of a running pipeline.
Classification/review/variant work is done by fleet agents, not by an
Octopus model layer.

| Date (ET) | Requested | Served | Result |
| --- | --- | --- | --- |
| 2026-12-15 00:42 | `auto` | `glm-5p3-flash` | HTTP 200, 1658 ms, audit seq 1906 |
| 2026-12-17 | `auto` | `deepseek-v4p1-flash-1214-ultrafast` | 1875 ms (recorded call) |

- [`fleet-kit/app/nexus_proof.py`](fleet-kit/app/nexus_proof.py) — env-configured
  (`AI_FLEET_NEXUS_*`, off by default); the API key is injected from the
  environment/vault at runtime and is never persisted, logged, or returned.
- [`fleet-kit/scripts/nexus_proof.py`](fleet-kit/scripts/nexus_proof.py) — one-shot
  runner that makes one minimal Nexus call and writes the proof log.
- `GET /nexus/status` and `POST /nexus/proof` — the Hub reports Nexus proof
  state (no secrets) and lets a connected agent register a proof record.

Evidence discipline and reproduction steps:
[docs/buildathon-nexus-proof.md](docs/buildathon-nexus-proof.md).

## Contents

- [WHITEPAPER.md](WHITEPAPER.md) — short overview: dispatch, task/cost ledgers, shared memory, evidence-based dispatch. Architecture details are not published in this repository.
- [docs/ENVIRONMENT.md](docs/ENVIRONMENT.md) — environment freeze: PostgreSQL 18.7, Valkey 9.1.2.
- [prototype/](prototype/) — stage 0 prototype: FastAPI + SQLite + in-process message bus, see [prototype/README.md](prototype/README.md).
- [fleet-kit/](fleet-kit/) — **Fleet Kit 1.0** forkable collaboration kit (Hub + MCP facade + `./demo.sh`), see [fleet-kit/README.md](fleet-kit/README.md).
- [fleet-kit-docs/](fleet-kit-docs/) — Fleet Kit 1.0 **how it works** (architecture, message flow, identity, MCP, acceptance), see [fleet-kit-docs/README.md](fleet-kit-docs/README.md).
