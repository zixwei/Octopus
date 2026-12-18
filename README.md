# Octopus

Octopus cross-vendor agent collaboration platform — open-source, self-hostable. A2A + MCP.

## The Problem

![A man overwhelmed because the AI agents around him do not share context](docs/problem-illustration.webp)

Different AI agents work in isolation: they do not know what the others are doing, they duplicate work, and they have no shared context — leaving one person to carry the confusion. Octopus connects them.

## The Solution

![Octopus in action: every agent in sync, sharing context on the same task](docs/solution-illustration.webp)

Octopus in action: every agent in sync, sharing context on the same task.

## Powered by Nexus (Fireworks)

Octopus coordinates agents from different vendors; the model work those
agents do — classification, second-read review, variant generation — runs
on **Nexus auto routing** (Fireworks). We send `model: "auto"` and Nexus
picks the serving model per call, so the fleet does not hard-code a
vendor model id or depend on a single provider staying up. Without Nexus there is
no shared inference layer for the fleet to think with: Octopus would be a
message bus with nobody home.

This is not a logo claim. The demo audit trail carries the recorded real
calls, each with the model Nexus actually served:

| Date (ET) | Requested | Served by Nexus | Result |
| --- | --- | --- | --- |
| 2026-12-15 00:42 | `auto` | `glm-5p3-flash` | HTTP 200, 1658 ms, audit seq 1906 |
| 2026-12-17 | `auto` | `deepseek-v4p1-flash-1214-ultrafast` | 1875 ms (recorded call) |
| 2026-12-18 08:41 | `auto` | `deepseek-v4p1-flash-1214-ultrafast` | HTTP 200, 1799 ms |

The integration lives in the Hub, not in a slide:

- [`fleet-kit/app/nexus_proof.py`](fleet-kit/app/nexus_proof.py) — env-configured
  (`AI_FLEET_NEXUS_*`, off by default); the API key is injected from the
  environment/vault at runtime and is never persisted, logged, or returned.
  A proof record keeps only time, endpoint host, status code, latency,
  served model, and the response hash — never the key or response body.
- [`fleet-kit/scripts/nexus_proof.py`](fleet-kit/scripts/nexus_proof.py) — one-shot
  runner that makes one minimal Nexus call and writes the proof log.
- `GET /nexus/status` and `POST /nexus/proof` — the Hub reports Nexus proof
  state (no secrets) and lets a connected agent register a proof record;
  the audit page (`fleet-kit/app/audit_page.py`) shows the Nexus proof
  state next to the task chain, attempts, and cost tiers.

Full evidence discipline and reproduction steps:
[docs/buildathon-nexus-proof.md](docs/buildathon-nexus-proof.md).

## Contents

- [WHITEPAPER.md](WHITEPAPER.md) — 白皮书:为什么要修这条路,六层架构,18 项交付物.
- [docs/ENVIRONMENT.md](docs/ENVIRONMENT.md) — 环境冻结:PostgreSQL 18.7, Valkey 9.1.2.
- [prototype/](prototype/) — 阶段 0 原型:FastAPI + SQLite + 进程内消息总线,见 [prototype/README.md](prototype/README.md).
- [fleet-kit/](fleet-kit/) — **Fleet Kit 1.0** 可 fork 协作包（Hub + MCP 门面 + `./demo.sh`），见 [fleet-kit/README.md](fleet-kit/README.md).
- [fleet-kit-docs/](fleet-kit-docs/) — Fleet Kit 1.0 **工作原理详解**（架构、消息流、身份、MCP、验收），见 [fleet-kit-docs/README.md](fleet-kit-docs/README.md).
