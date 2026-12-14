# Hub split + persistent job queue (P2)

First slice of breaking up the fleet-kit monoliths
(`app/main.py` 4,350 lines, `app/storage/__init__.py` 5,404 lines):

- `app/routers/costs.py` — cost ledger routes (`/costs*`, `/quota`)
- `app/routers/adapters.py` — adapter/identity routes
  (`/capabilities`, `/agents/{id}/adapter|invoke|digest|hub-identity`,
  `/adapter/runs*`)
- Route paths, auth and responses are unchanged; `app.main` includes
  both routers. Further domains (agents/tasks/group-chats/fleet)
  follow the same pattern in later slices.
- `app/storage/job_queue.py` — SQLite persistent queue (`hub_jobs`):
  dedup on active `dedup_key`, lease-based claim, expired-lease
  recovery after restart/release, exponential-backoff retry up to
  `max_attempts`, terminal `failed` with `last_error` kept.
- `app/job_runner.py` — one daemon worker draining the queue;
  handlers registered by kind. Unknown kinds fail terminally and
  visibly, never silently dropped.
- Adapter auto-wake (`maybe_auto_invoke`) now enqueues
  `adapter_auto_wake` jobs instead of spawning a fire-and-forget
  thread, so a Hub restart no longer loses an in-flight wake.
  `AI_FLEET_JOB_QUEUE=0` disables the queue and restores the legacy
  thread path; enqueue failure also falls back to the thread.

Not in this slice: PostgreSQL (SQLite WAL is enough at current
scale), Alembic migrations, splitting the remaining route domains.
