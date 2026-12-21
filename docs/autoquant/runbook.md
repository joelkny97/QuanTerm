# AutoQuant runbook

How to run, watch, tune and stop AutoQuant. For what it does and why, see [README.md](README.md).

## Start

| Setup | What runs AutoQuant |
|---|---|
| Local, no broker | The API's thread pool. `QUANTERM_DB_PATH=artifacts/quanterm.sqlite3 .venv/bin/python -m flask --app services.api run --port 5001` |
| Local, with Celery | `celery -A quanterm.tasks.celery_app worker -Q autoquant -c 1 -n autoquant@%h`, plus `beat` for sweeps and artifact pruning |
| Docker | `docker compose up` starts `worker-autoquant`, which has the `autoquant-artifacts` volume |

Health check: `python -m quanterm.autoquant.evals` should print `6/6 evaluations passed`.

## Submit and watch

In the app: open **Assistant** and choose **AutoQuant · Workflow** in the agent-mode dropdown (see [assistant.md](../assistant.md#agent-mode-assistant-or-autoquant)). The same actions with curl:

```bash
curl -s localhost:5001/v1/autoquant/catalog            # stages, defaults, feature palette, solver bounds, mode cap, quota left
curl -s -X POST localhost:5001/v1/autoquant/runs -H 'Content-Type: application/json' \
  -d '{"request": "mean reversion in megacap tech", "universe": ["AAPL","MSFT","NVDA"],
       "config": {"feature_universes": ["technical"], "model": "auto"}}'
curl -s localhost:5001/v1/autoquant/runs/<job id>      # live stage + the full record when done
curl -s -X POST localhost:5001/v1/autoquant/runs/<job id>/cancel   # stops at the next stage boundary
```

To read a run record:
- **`status`** is one of `passed`, `rejected` (a gate said no), `failed` (a work stage couldn't finish), `error` (a bug or infrastructure fault; see the worker logs) or `cancelled`.
- **`stages[]`** gives each stage's verdict and a one-line summary. Gate summaries list every failed criterion.
- **`agents[]`** shows, for each agent, whether the model was used or which fallback ran and why. **`budget`** shows the calls used against the run's limits.
- **`artifacts[]`** holds handle metadata only. The files are under `artifacts/autoquant/<run_id>/` (the `autoquant-artifacts` volume in Docker).
- **`candidate`** appears for passing runs and carries its id, mode, weights and key metrics.

Traces: with Langfuse tracing on, each run is one trace named `autoquant` with one span per stage.

## Candidates and promotion

```bash
curl -s localhost:5001/v1/autoquant/candidates
curl -s -X POST localhost:5001/v1/autoquant/candidates/<id>/promote -H 'Content-Type: application/json' \
  -d '{"to": "paper", "confirm": true}'
curl -s -X POST .../promote -d '{"to": "candidate", "confirm": true, "note": "three months of paper signals matched the backtest"}'
```

The ladder is `shadow → paper → candidate → live_eligible`, one step at a time. `retired` pauses the candidate's signals. Paper signals appear with QuanTerm's other live signals, named `AutoQuant · <feature> · <symbol>`.

## Sweeps (always-on)

```bash
curl -s -X POST localhost:5001/v1/autoquant/sweeps -H 'Content-Type: application/json' \
  -d '{"name": "Nightly megacap MR", "every_hours": 24, "request": {"request": "mean reversion in megacap tech", "universe": ["AAPL","MSFT"]}}'
curl -s -X POST localhost:5001/v1/autoquant/sweeps/<id>/run      # run now
curl -s -X PATCH localhost:5001/v1/autoquant/sweeps/<id> -d '{"enabled": false}' -H 'Content-Type: application/json'
```

Beat checks every `QUANTERM_AUTOQUANT_SWEEP_EVERY` seconds (default 900). A failed submission, such as hitting the quota, is recorded in the sweep's `last_error`. For n8n instead of or alongside sweeps, see [n8n-workflows/](n8n-workflows/README.md).

## Switches

| Variable | Default | Effect |
|---|---|---|
| `QUANTERM_AUTOQUANT_MODE` | `shadow` | The most any run may do. `paper` lets runs (and promotions) arm paper signals |
| `QUANTERM_AUTOQUANT_DAILY_RUNS` | `25` | Runs per user per UTC day (HTTP 429 beyond it) |
| `QUANTERM_AUTOQUANT_SWEEP_EVERY` | `900` | Seconds between sweep checks |
| `QUANTERM_AUTOQUANT_KEEP_DAYS` | `30` | Artifact retention (pruned daily on the `autoquant` queue) |
| `QUANTERM_AUTOQUANT_DIR` | `artifacts/autoquant` | Artifact root |
| `QUANTERM_AUTOQUANT_WEBHOOK_URL` / `_SECRET` | unset | Run-finished webhook and its HMAC key |
| `QUANTERM_LLM_PROVIDER` and the assistant's other LLM settings | — | The model agents use when `config.model` is `auto` |
| `QUANTERM_AUTOQUANT_KNOWLEDGE` | `auto` | `auto` embeds the knowledge into the vector index on the first model-using run, then retrieves by vector search. `keyword` never embeds and ranks rules by keyword overlap |

Per-run `config` fields are listed by `GET /v1/autoquant/catalog`. The ones you'll change most:
- `feature_universes`
- `history_days`
- `gate_min_dsr`
- `gate_min_oos_sharpe`
- `max_model_calls`
- `max_context_tokens`
- `model`
- `runtime` (sandbox runtime id)
- `data_max_lag_sessions` (default 2), `allow_stale_data` (default false) and `refresh_live_data` (default true); see [Fresh data](#fresh-data)

## Fresh data

A run never uses stale data without saying so:
- **History.** The `data_pull` stage checks every dataset. If the cache answered because the provider was down, or the last bar is more than `data_max_lag_sessions` sessions before `as_of`, it fetches the history again with the cache bypassed. A symbol that is still behind fails, with the reason in the stage summary. Set `"allow_stale_data": true` to keep it instead; it is then marked stale. Every symbol's provenance (source, fetch time, cached, stale, lag, refetched) is in the stage output.
- **Options and news.** For a run as of today, the feature stage captures the options chain (unless a capture is under 15 minutes old) and fetches news before reading options or social features. A run as of a past date never captures, because today's snapshot would be look-ahead for it.
- **Fundamentals** come from SEC filings cached for at most a day, so nothing extra is needed.

## Knowledge: rules and instruction mappings

[`quanterm/autoquant/knowledge.json`](../../quanterm/autoquant/knowledge.json) holds:
- **Rules:** what each agent must respect. Thresholds are written as `{config_field}` placeholders and filled from the gate defaults.
- **Instruction mappings:** request wording mapped to the feature families and presets that test it.

Each entry is a document in the assistant's vector index (kind `autoquant_knowledge`). Each agent receives the top three for its step inside its context budget, plus the request's mapping as a preference. Every rule's `probe` and every mapping's `examples` are evaluation cases.

To add one:
1. Add the entry to the JSON file.
2. Run `python -m quanterm.autoquant.evals`. The new entry's cases must pass.
3. Sync it into the index with any of these:
   - the **Knowledge** tab's sync button
   - `POST /v1/autoquant/knowledge/sync`
   - `python -m quanterm.autoquant.knowledge sync`
   - the next run that uses a model, which syncs automatically

An edited entry is re-embedded and a deleted one is removed. Without a working embedder, retrieval falls back to keyword ranking and the run record says so.

## Rollout

1. **Shadow** (the default). Runs only report. Compare their candidates with manual research for a few weeks.
2. **Paper.** Set `QUANTERM_AUTOQUANT_MODE=paper`. Promote chosen candidates to `paper`, or let runs with `"mode": "paper"` arm signals directly. Run `/security-review` before this step in a shared deployment.
3. **Always-on.** Enable sweeps or the n8n nightly workflow. Keep promotion beyond `paper` human-only.

To roll back, set `QUANTERM_AUTOQUANT_MODE=shadow` and retire the candidates whose signals you want paused.

## Triage

| Symptom | Likely cause and fix |
|---|---|
| Every run `rejected at backtest_gate` with a low deflated Sharpe | Too little evidence for the search size. Widen `history_days`, narrow `feature_universes` or let the scout prune presets (fewer trials), or relax `gate_min_dsr` for that run and record why |
| `rejected at feature_build` | No feature beat `feature_min_t` in-sample. This is the usual, correct verdict on noise |
| `failed at data_pull` with "not fresh after a forced refresh" | The provider is down or has not published the recent sessions. Retry later, or set `allow_stale_data` for that run and record why |
| `rejected at qc_gate` | Read the per-symbol reasons: stale data (`qc_max_stale_days`), gaps, extreme jumps |
| `error at <stage>` | A bug or infrastructure fault. The run record shows a safe message; the traceback is in the worker log |
| `agents[]` says "model unavailable" | The configured LLM is unreachable. The run continued on deterministic rules. Fix the provider, or set `model: off` to skip the attempt |
| HTTP 429 on submit | The daily quota. It resets at 00:00 UTC |
| Run stuck in `queued` | No worker is consuming the `autoquant` queue. Start `worker-autoquant` |
| Sandbox "busy" | All sandboxes on that runtime are in use. Wait, or point `runtime` at another saved runtime |
