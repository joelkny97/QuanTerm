# Phase 1 — Service foundation & job plumbing

> **Status: implemented.** See [As built](#as-built) at the end for what shipped, where it
> deviates from the plan below, and how to run it. The plan text is kept for review history.

**Goal:** stand up AutoQuant as a real background service with durable, observable, cancellable
runs — **before any agent logic**. At the end of Phase 1 you can submit an AutoQuant run that
does nothing but walk a stubbed set of stages, and watch it progress, persist and trace.

## Scope

**In:** new package + service + queue + job kind + API + progress events + run record.
**Out:** agents, sandboxes, gates, features (Phases 2+). Stages are no-op stubs here.

## Reuse (do not reinvent)

- `quanterm/tasks/celery_app.py` — add an `autoquant` queue to `QUEUES`; register a
  `quanterm.run_autoquant` task that mirrors the existing `run_job` pattern.
- `quanterm/tasks/kinds.py` — add an `AUTOQUANT` `JobKind` (`encode`/`describe`/`run`/`complete`/
  `load`) so AutoQuant runs reuse the whole existing job lifecycle, `JobStore` and dedup.
- `quanterm/tasks/events.py` `EventPublisher` — reuse verbatim for stage progress (`progress(pct, msg)`).
- `quanterm/storage/jobs.py` `JobStore` — run state lives here; no new datastore.
- `services/api/jobs.py` — model the AutoQuant API blueprint on this; reuse auth + job polling.

## Add

```
quanterm/autoquant/
  __init__.py
  run.py          # AutoQuantRun dataclass: id, as_of, request, universe, config, stage states
  stages.py       # Stage protocol + an ordered STAGES registry (stubs in Phase 1)
  config.py       # AutoQuantConfig: budgets, enabled gates, universe spec, limits
  service.py      # orchestrator entrypoint: run(run_id) -> advances stages, publishes progress
services/autoquant/
  __init__.py
  __main__.py     # optional standalone loop; Phase 1 can rely on the Celery worker only
  api.py          # Flask blueprint: POST /v1/autoquant/runs, GET .../runs/<id>, DELETE (cancel)
```

Compose: add an `autoquant` worker service (clone of `worker`, `-Q autoquant`) and, later, wire
`services/autoquant/api.py` into the existing `api` app as a blueprint (no new web container
needed in Phase 1).

### Run record (typed, the single source of truth)

`AutoQuantRun` is persisted through `JobStore` as the job payload + result:
- `id`, `created_at`, `as_of` (tz-aware), `owner`
- `request` (prompt/intent), `universe` (symbols or a universe query), `config`
- `stages`: ordered list of `{name, status: pending|running|passed|failed|skipped, summary, artifacts, started_at, ended_at}`
- `result`: final signal/candidate handle (null until Phase 6+)

## Guardrails touchpoints

- **Additive only.** The only edits to existing files are: append `'autoquant'` to `QUEUES`,
  register one task, append one `JobKind`. Each is a pure addition with no behavior change to
  existing kinds — call this out explicitly in review.
- **Budgets exist from day one.** `AutoQuantConfig` carries `RunLimits` even though no model is
  called yet, so later phases can't "forget" to bound themselves.
- **Cancellable & bounded.** Reuse the soft/hard time limits already on the Celery app; a run
  that stalls a stage is killed and recorded as failed, not hung.

## Acceptance criteria

- `POST /v1/autoquant/runs` enqueues a run on the `autoquant` queue and returns an id.
- The worker advances the stubbed stages, publishing progress; `GET .../runs/<id>` shows live
  stage status; the final record persists in `JobStore` and survives a restart.
- Cancel marks the run failed/cancelled and stops the worker task.
- A Langfuse trace exists for the run with one span per stage.
- No existing test changes; new unit tests cover the `JobKind` round-trip and stage advancement.

## Risks / notes

- Keep the orchestrator a plain Python state machine in Phase 1 — do **not** pull in LangGraph
  yet. Swapping the stub orchestrator for the LangGraph graph is Phase 3 and should be a drop-in
  behind `service.run`.
- One worker concurrency to start; AutoQuant runs are long and few, unlike backtests.

## As built

### What shipped

| File | Role |
|---|---|
| `quanterm/autoquant/config.py` | `AutoQuantConfig` (per-run budgets → `RunLimits`, plus `max_context_tokens`) and `validate_request` |
| `quanterm/autoquant/stages.py` | Stage contract (`Stage`, `StageContext`, `StageOutcome`), the ordered `PIPELINE`, Phase 1 stub `STAGES`, and `with_stage` for later phases to plug in real stages |
| `quanterm/autoquant/run.py` | The typed run record (`AutoQuantRun`, `StageState`) |
| `quanterm/autoquant/service.py` | `AutoQuantService.run(params, progress, store)` — the orchestrator, with the `JobKind.run` signature |
| `quanterm/autoquant/tracing.py` | `RunTrace`: one Langfuse trace per run, one span per stage; no-op when tracing is off, never fails a run |
| `services/autoquant/api.py` | Blueprint: catalog, submit, list, get, cancel |
| `tests/test_autoquant_service.py` | 21 tests (validation, gates, errors, tracing, job kind, API, real Celery routing) |

Edits to existing files, all pure additions: one `AUTOQUANT` `JobKind` appended to `KINDS`
(`quanterm/tasks/kinds.py`), `'autoquant'` appended to `QUEUES` plus a docstring line
(`quanterm/tasks/celery_app.py`), the blueprint registered in `services/api/app.py`, and a
`worker-autoquant` service in `compose.yaml`. No existing behavior changed; the full suite passes
apart from two date-sensitive tests that fail identically on a clean checkout.

### Deviations from the plan (all simplifications)

- **No dedicated Celery task.** The plan proposed `quanterm.run_autoquant`. Unnecessary: the existing
  generic `quanterm.run_job` task dispatches by `KINDS[record['kind']]`, and `CeleryJobs` sends each
  kind to its own queue. Adding the `JobKind` and the queue was enough.
- **No `services/autoquant/__main__.py`.** The Celery worker is the runtime; a standalone loop would
  duplicate it. The blueprint lives in the existing API process.
- **Result storage.** The run record is saved through `ResultStore` exactly like other job kinds;
  status/progress/stage stay in the shared `jobs` table.

### Run status semantics

Any non-`passed` outcome stops the run and marks later stages `skipped`:

| Run status | Meaning |
|---|---|
| `passed` | every stage passed, or was skipped by design |
| `rejected` | a **gate** stage failed — a research verdict, the idea did not survive |
| `failed` | a **work** stage failed — the work could not be completed |
| `error` | a stage **raised** — a bug or infrastructure fault; domain errors (`ValueError`/`KeyError`/`TypeError`) are shown, anything else says "see the worker logs" |

The *job* still ends `succeeded` in all four cases: the harness ran and persisted an auditable
record. Job `failed` is reserved for harness faults (time limit, unreadable input).

### Running it

```bash
# API (runs execute in the API's thread pool when QUANTERM_BROKER_URL is unset)
QUANTERM_DB_PATH=artifacts/quanterm.sqlite3 .venv/bin/python -m flask --app services.api run --port 5001

# With Celery: a worker that consumes only AutoQuant runs (compose: worker-autoquant)
celery -A quanterm.tasks.celery_app worker -Q autoquant -c 1 -n autoquant@%h

curl -s localhost:5001/v1/autoquant/catalog
curl -s -X POST localhost:5001/v1/autoquant/runs -H 'Content-Type: application/json' \
     -d '{"request": "mean reversion in megacaps", "universe": ["AAPL", "MSFT"]}'
curl -s localhost:5001/v1/autoquant/runs/<id>          # job status + the run record when done
curl -s -X POST localhost:5001/v1/autoquant/runs/<id>/cancel
```

Optional request fields: `as_of` (timezone-aware ISO-8601, default now) and `config` (any
`AutoQuantConfig` field). Unknown fields are rejected.

### Known limitations (carried into later phases)

- **Cancelling a running run** follows the existing job semantics: Celery `revoke` skips a queued
  run; a running one finishes and its result is discarded; the local thread pool cannot cancel a
  running job. Stubs finish instantly, so this is moot now. Cooperative between-stage cancellation
  belongs in Phase 3, when stages become long — `JobKind.run` does not receive the job id today, so
  it needs a small, additive change to the worker contract or a cancel token in the params.
- **Budgets are carried, not yet enforced.** `AutoQuantConfig.limits()` produces `RunLimits`, but
  nothing calls a model until Phase 3, where the `WorkflowAgentService` host enforces them.
