# QuanTerm terminal redesign — handoff

_Last updated: 2026-10-19 · branch `redesign/phase-1-shell` (not pushed, not merged)_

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
| Data engine: adjusted prices, history cache, fundamentals, corporate events | `59b2c23`, `3291a75` | done (see docs/market-data-engine.md, docs/company-data.md) |
| 6e Acceleration (batch evaluation; C++ not needed) | see git log | done (see quanterm/native/README.md) |
| 7a Short selling (opt-in, borrow cost, long/short pipelines and SDK) | see git log | done |
| 7b Cross-instrument context (point-in-time other instruments, FRED release dates) | see git log | done |
| 7c Live signals (armed strategies, signal store, stream loop + Celery beat, Signals page, home feed) | see git log | done |
| 7d Backtest Signals tab (per-decision forward returns) and config rail (built-in, saved, SDK module, ML model) | see git log | done |
| 7e Portfolio backtests (cross-sectional weights, rebalancing, attribution, SDK PortfolioStrategy) | see git log | done |
| 8a Research lab / ML panels aligned point in time across exchanges | see git log | done |
| 8b Company-data blocks (fundamental, sessions since event, event window) | see git log | done |
| 8c Portfolio strategies armed live (rebalance instructions on the Signals page) | see git log | done |
| 8d Options from Cboe delayed chains with greeks (Yahoo falls back to Cboe) | see git log | done |
| 9 Greeks & options metrics: BSM/IV, point-in-time options feed, block + SDK, portfolio greeks, strategy exposure | see git log | done (docs/options-and-greeks.md) |
| 10 News & social feeds (RSS, Reddit, StockTwits, Unusual Whales), parser, PIT metrics, News tab, Top news on home | see git log | done (docs/news-and-social.md) |
| 11 Relationship graph (Neo4j in Docker, embedded Kùzu locally) | see git log | done |
| 12 Universe: one id per entity (CIK/series/ticker + CUSIP/ISIN/LEI aliases), insiders, 13F managers, N-PORT funds, profiles, fundamentals; Universe page with zoomable graph | see git log | done (docs/universe.md) |
| 13 Typed universe model: Company/Fund/Person/Security/Document…, leadership (Forms 3/4/5 + DEF 14A + 8-K 5.02), supply chain (10-K XBRL customers, Exhibit 21, text rules), cited sources; Leadership and Supply chain (Sankey) tabs | see git log | done (docs/universe.md) |
| 14 Personal balance sheet: assets/liabilities (manual, market-priced holdings, paper books), net worth, ratios, daily history; Portfolio › Balance sheet | see git log | done (docs/balance-sheet.md) |
| 15 Ledger microservice: CSV/Excel/OFX statements, exports, P&L and positions → categorised transactions, cash flow and balance-sheet suggestions (rules only, no LLM); Import & transactions view | see git log | done (docs/ledger.md) |
| 16b Bulk data: one feed (prices, quotes, fundamentals, events, options, news) for many symbols or an index/sector/industry/SIC list, CSV or ZIP, from a Bulk download button (enabled once 2+ symbols are ticked) in the multi-select symbol field on every data page | see git log | done (docs/bulk-data.md) |
| 16c ML notebooks: Jupyter editor in the ML lab; local CPU server for EDA, Colab/Kaggle/JupyterHub/any Jupyter GPU runtime by URL + encrypted token; send training sets, import models with OOS diagnostics | see git log | done (docs/notebooks.md) |
| 16d Assistant: one guarded LangGraph flow (route → gather → plan → consult/analyze with allowlisted tools → synthesize → verify → finalize); deterministic calculations and metric answers; saved work by id (run:/session:/model:/result:/forecast:) | see git log | done (docs/assistant.md) |
| 17 Users: normalized users/roles/permissions/sessions, owner_id on all saved work (market data shared), admin/developer/researcher/analyst, sign-in/sign-up/reset, page gating, avatar menu, Users & roles page, admin console + clean-slate reset | see git log | done (docs/users.md) |
| 18 Data sources: one catalog + Settings → Data sources (encrypted keys, on/off, defaults per kind, connection test); new Polygon, Tiingo, Twelve Data, Finnhub, EODHD connectors; shared source picker on every data page; footer status and api_sources.yaml removed | see git log | done (docs/data-sources.md) |
| 19 Flask-Admin console at /admin (users, roles, sessions; same sign-in, admins only, CSRF), Flask-Login for the signed-in user, Argon2id passwords with rehash-on-login | see git log | done (docs/users.md) |
| 20 Library → Manage objects as tables: kind tabs with counts, search, select-all + bulk delete (also for paper-book instruments and pending orders), inline rename, expandable editors; `name` column on datasets/runs/order_books/paper_backtests so renames show in lists | see git log | done |
| 21 Assistant as orchestrated specialists: code orchestrator + parallel specialist subgraphs, numbered evidence ledger with [F#] citations checked in code, small/capable profiles, conversations with checkpointer memory and follow-ups, SSE streaming with ticker interrupts, self-hosted Langfuse tracing behind an admin-only gate, golden-set eval; cited figures shown as links to their data | see git log | done (docs/assistant-architecture.md, docs/assistant.md) |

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

Docker: `compose.yaml` has db, redis, neo4j, api, worker, worker-ml, beat, stream, frontend (model artifacts on a shared volume).
Not yet exercised end to end (no Docker/Redis on the dev machine; Celery was tested with the in-memory broker).

Environment variables: `QUANTERM_DB_PATH`, `DATABASE_URL`, `QUANTERM_BROKER_URL`, `QUANTERM_MODEL_DIR`,
`QUANTERM_STRATEGY_PATH`, `QUANTERM_STREAM_HOST/PORT`, `QUANTERM_STREAM_ORIGINS`, `FRED_API_KEY`,
`ALPHAVANTAGE_API_KEY`, `NEXT_PUBLIC_QUANTERM_WS_URL` (build-time), `QUANTERM_DISABLE_NATIVE`,
`QUANTERM_GRAPH_URL`/`QUANTERM_GRAPH_USER`/`QUANTERM_GRAPH_PASSWORD` (Neo4j), `QUANTERM_GRAPH_PATH` (Kùzu, when no URL).

Python deps added to `.venv` and `pyproject.toml` extras: `worker` (celery[redis]), `research` (pandas, statsmodels, scipy),
`connectors` (pandas, openpyxl, ccxt), `ml` (scikit-learn <1.7, joblib), `graph` (neo4j driver, kuzu). `pybind11` 3.0.2 is installed in `.venv` for 6e but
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

## Phase 6e — outcome

The O(n²) per-bar re-evaluation is gone. Backtests call `BaseStrategy.precompute` once over the feed,
guarded by `strategies/batch.py:causal_batch`. That guard re-runs the strategy on four history prefixes and
requires identical outputs; any lookahead falls back to exact bar-by-bar replay (`manifest.evaluation`).
The `rank` block and event positions use the `native` kernels, and report records are shallow.

A 1,500-bar pipeline backtest went from 2.66 s to 0.08 s with identical fills. The remaining time is
data preparation and serialization, so no C++ module was built. The full table and the conditions to
revisit are in `quanterm/native/README.md`.

## Phase 7 — outcome and what is left

Done: shorts (7a), cross-instrument context with point-in-time alignment and FRED release dates (7b),
live signals for armed strategies (7c), per-decision signal analysis and a config rail for every strategy
kind (7d), portfolio backtests (7e).

Open follow-ups:
- Intraday live signals from hub candles (strategies are daily-bar only today).
- Portfolio universes across exchange time zones, point-in-time index membership (survivorship), and
  delistings.
- Yahoo's crumb endpoint is rate-limited from some networks; options default to Cboe.

## Known limitations / follow-ups

- Data › Tick stream still uses the old per-session `LiveSessions`, not the shared hub.
- Cross-instrument pipelines, models with external/cross features, and SDK strategies with a `universe` can be researched
  but not backtested until phase 7.
- FRED's keyless CSV endpoint hangs from some networks; set `FRED_API_KEY` for reliability.
- Celery path untested against real Redis / Docker Compose.
- Browser uploads are capped at 900 KB by the Next proxy (URL imports allow 25 MB).
- Bugs fixed along the way worth knowing: broker float rounding could oversell on exits (now capped); proxy dropped query
  strings; research end date used UTC; provider 2,800-day limit now handled by chunked fetches.
