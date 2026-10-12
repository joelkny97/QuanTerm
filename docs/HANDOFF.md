# QuanTerm terminal redesign — handoff

_Last updated: 2026-10-11 · branch `redesign/phase-1-shell` (not pushed, not merged)_

## Status at a glance

| Phase | Commit | State |
|---|---|---|
| 1 Design system + app shell | `2d2e766` | done |
| 2 Celery + Redis durable jobs | `e8987ca` | done |
| 3 Global markets home + shared live stream | `d45e26b` | done |
| 4 Portfolio summary, auto-marks, tabbed portfolio | `88e107c` | done |
| 5 Research lab: rules builder + statistics | `382b6a4` | done |
| 6a Data connectors (files/URLs, FRED, crypto) | `bea0d77` | done |
| 6b ML model lab + model registry | `7b08047` | done |
| 6c Forecast lab (projections, forecasts, stress tests) | `40e1b6e` | done |
| 6d Strategy SDK (local Python modules) | `bf693fa` | done |
| 6e C++ acceleration | — | **profiling done, no code yet** |
| 7 Backtest + live signals, shorts, multi-instrument | — | not started |

Working tree was clean at handoff. Test status at `bf693fa`: backend 320 passed / 1 skipped;
frontend unit 19/19; Playwright 31/31.

Full original plan: `~/.claude/plans/i-want-to-start-stateless-lollipop.md` (phases 1–7). The
user later changed scope in phase 6 (see "Decisions").

## Decisions made by the user

- Look: hybrid — IBKR-style dark panels + Bloomberg-style command bar, monospace numbers, light toggle.
- Live data: shared upstream hub + **WebSocket** stream service.
- Background jobs: **Celery + Redis** (thread-pool fallback when `QUANTERM_BROKER_URL` is unset).
- Database: **keep SQLite/Postgres for now**. DuckDB was proposed and explicitly skipped ("skip the db for now").
- Forecasting scope: strategy projections, price/return forecasts, scenarios & stress tests, ML signal models — all four.
- Data sources: files & URLs, FRED, crypto exchanges (CCXT). SQL-database connector not requested.
- SDK defaults: modules only from local `./user_strategies/` (`QUANTERM_STRATEGY_PATH`), run in workers with time limits,
  may use the model registry, scikit-learn only (no LightGBM/XGBoost), shorting opt-in per strategy (phase 7).
- "Explore C++ bind objects for numerical acceleration wherever required" → phase 6e.

## How to run locally

```bash
# API (Flask, port 5001)
QUANTERM_DB_PATH=artifacts/quanterm.sqlite3 .venv/bin/python -m flask --app services.api run --port 5001
# Live market stream (WebSocket, port 5002) — needed for live prices on the Markets home
.venv/bin/python -m services.stream.server
# Optional Celery (needs Redis): export QUANTERM_BROKER_URL=redis://127.0.0.1:6379/0 for API and workers
.venv/bin/celery -A quanterm.tasks.celery_app worker -Q backtest,research,data
.venv/bin/celery -A quanterm.tasks.celery_app worker -Q ml -c 1
# Frontend (Next.js 16)
cd frontend && npm run dev            # or: npm run build && npm run start
```

Docker: `compose.yaml` has db, redis, api, worker, worker-ml, beat, stream, frontend (model artifacts on a shared volume).
Not yet exercised end to end (no Docker/Redis on the dev machine; Celery was tested with the in-memory broker).

Environment variables: `QUANTERM_DB_PATH`, `DATABASE_URL`, `QUANTERM_BROKER_URL`, `QUANTERM_MODEL_DIR`,
`QUANTERM_STRATEGY_PATH`, `QUANTERM_STREAM_HOST/PORT`, `QUANTERM_STREAM_ORIGINS`, `FRED_API_KEY`,
`ALPHAVANTAGE_API_KEY`, `NEXT_PUBLIC_QUANTERM_WS_URL` (build-time), `QUANTERM_DISABLE_NATIVE`.

Python deps added to `.venv` and `pyproject.toml` extras: `worker` (celery[redis]), `research` (pandas, statsmodels, scipy),
`connectors` (pandas, openpyxl, ccxt), `ml` (scikit-learn <1.7, joblib). `pybind11` 3.0.2 is installed in `.venv` for 6e but
not yet declared anywhere. Python is 3.9 in `.venv` (Docker uses 3.12).

## Tests

```bash
.venv/bin/python -m pytest -q tests                  # backend
cd frontend && npm test && npm run typecheck          # unit + types
cd frontend && npm run build && npx playwright test   # e2e (starts Flask:5301 + Next:3300; free those ports first)
```

Notes: `npm run build` rewrites `frontend/next-env.d.ts` — revert it (`git checkout -- frontend/next-env.d.ts`).
If `tsc` complains about `LayoutRoutes`, delete the stale `frontend/.next/dev/types`. e2e uses
`/private/tmp/quanterm-browser-tests.sqlite3` and `/private/tmp/quanterm-browser-models`. NumPy 2.0 + Accelerate prints
harmless matmul RuntimeWarnings on macOS.

## Map of what was built

- **Frontend shell** `frontend/app/layout.tsx`, `components/shell/*` (command bar, rail, clocks, API/stream status, jobs tray),
  tokens in `frontend/styles/*.css`, stateless primitives in `components/ui/*`. Rail: Markets · Research · Forecast · Backtest ·
  Portfolio · Data · Strategies · Library · Settings. Commands: `AAPL <GO>`, `BT X`, `RS A B`, `HIST/LIVE/OPT X`, `FC`, `IMPORT`.
- **Jobs** `quanterm/tasks/` (kinds: research, paper, research_eval, research_stats, research_custom, ml_train, forecast),
  `quanterm/storage/jobs.py`, `services/api/jobs.py` (`JobQueue`, `ResearchJobs`, `CeleryJobs`, `make_jobs`).
- **Markets** `quanterm/core/{instruments,calendar}.py`, `configs/markets.yaml`, `quanterm/feeds/{markets,hub}.py`,
  `services/stream/server.py`, `services/api/markets.py`, frontend `components/markets/*`, `lib/market-socket.ts`.
- **Portfolio** `quanterm/portfolio/summary.py`, `/v1/portfolio/summary`, `/live-marks`; `app/portfolio/page.tsx`.
- **Research** `quanterm/research/{blocks,frame,diagnostics,stats,lab}.py`, strategy kinds `pipeline` / `model` / `custom`
  in `quanterm/strategies/builder.py`; frontend `components/research/*` (modes: Rules, Statistics, ML model, Custom code).
- **Connectors** `quanterm/feeds/connectors.py`, `services/api/connectors.py`, `components/connectors-page.tsx` (`/data/connectors`).
- **ML** `quanterm/ml/{labels,models,validation,train,registry}.py`, `quanterm/strategies/model.py`.
- **Forecasts** `quanterm/forecast/{projections,forecasts,scenarios,__init__}.py`, `components/forecast/*` (`/forecast`).
- **SDK** `quanterm/sdk/{__init__,loader,check,cli}.py`, `quanterm/strategies/custom.py`, `user_strategies/`.
- **Native kernels** `quanterm/native/__init__.py` (NumPy references; optional `_core` extension hook, not built yet).

## Phase 6e — where it stopped

Profiling (NumPy/Python, Apple Silicon, `QUANTERM_DISABLE_NATIVE=1`):

| Kernel | Size | Time |
|---|---|---|
| rolling rank (current pandas `apply`) | 5k bars, w=252 | 9.1 ms |
| rolling rank (NumPy sliding window, in `native`) | same | 1.2 ms |
| event-position loop | 20k bars | 1.2 ms |
| triple-barrier labels (Python loop) | 5k bars, h=20 | 13.2 ms |
| path max drawdowns | 10k × 252 | 13.3 ms |
| block-bootstrap indices | 10k × 252 | 27.5 ms |
| evaluate pipeline once | 5k bars | 11.5 ms |
| **backtest event-mode pipeline strategy** | **1,500 bars** | **4,408 ms** |
| backtest built-in MA | 1,500 bars | 108 ms |

Conclusion so far: the individual numeric kernels are already milliseconds — C++ would give small absolute gains.
The real hotspot is the **per-bar re-evaluation** in `PipelineStrategy` / `ModelStrategy` / `CustomStrategy`
(O(n²): pandas evaluates the whole history on every bar; event mode can't use the bounded tail).

Suggested next steps for 6e:
1. Swap the `rank` block to `native.rolling_rank` and `positions()` to `native.event_positions` (cheap wins, keep tests green).
2. Fix the O(n²) path algorithmically: because every block is causal (enforced by `test_every_block_is_causal`),
   evaluate the pipeline once per backtest on the bars available and read positions incrementally — e.g. evaluate
   on the full feed inside the engine with an explicit causality assertion, or cache by prefix. Measure before/after.
3. Then, only if profiling still justifies it: header-only C++17 kernels in `CppCore/compute/` (rolling rank,
   event positions, triple barrier, path drawdowns) + pybind11 module in `CppCore/bindings/` building
   `quanterm.native._core`; a build script (e.g. `python -m quanterm.native.build`), NumPy fallback kept, equality tests
   between both backends, benchmark table in `quanterm/native/README.md`. Keep RNG-based bootstrap in NumPy
   (C++ RNG can't match NumPy streams). `CppCore/CMakeLists.txt` is currently empty.

## Phase 7 (not started)

Backtest page config rail for any strategy kind, Signals tab (timeline, per-signal forward returns), short selling behind a
per-strategy flag (`Signal.target_weight` in [-1, 1], update `NextOpenBroker` and `PortfolioBook`), multi-instrument
backtests (unblocks cross-asset pipelines, models with external features, SDK strategies with a `universe`),
"Arm live" strategies with live signals from hub candles (intraday) and Celery beat (daily), `signals` table,
`GET /v1/signals`, WS `{type:"signal"}` events, home/status-bar signal feed.

## Known limitations / follow-ups

- Data › Tick stream still uses the old per-session `LiveSessions`, not the shared hub.
- Cross-instrument pipelines, models with external/cross features, and SDK strategies with a `universe` can be researched
  but not backtested until phase 7.
- FRED's keyless CSV endpoint hangs from some networks; set `FRED_API_KEY` for reliability.
- Celery path untested against real Redis / Docker Compose.
- Browser uploads are capped at 900 KB by the Next proxy (URL imports allow 25 MB).
- Bugs fixed along the way worth knowing: broker float rounding could oversell on exits (now capped); proxy dropped query
  strings; research end date used UTC; provider 2,800-day limit now handled by chunked fetches.
