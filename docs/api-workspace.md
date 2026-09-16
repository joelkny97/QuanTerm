# Research workspace: feeds, saved data and books

The frontend now exposes the existing CLI workflows through Python APIs. It uses
Highcharts for price and performance charts. Calculations, feeds and persistence
remain independent Python modules; the browser does not execute trading strategies.

## Setup

From the repository root:

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev,web,data]'
```

Use an existing virtual environment if one is already present. Python 3.9+ and
Node.js 22.6+ are required. SQLite ships with Python; no separate DB server is needed.

The API reads `configs/api_sources.yaml`. It includes Yahoo history, chart quotes,
options and websocket sources, plus Alpha Vantage history and quotes. No provider
key is checked into this config. To enable Alpha Vantage, export your own key in
the Flask terminal:

```sh
export ALPHAVANTAGE_API_KEY='your-key'
```

A configured key does not guarantee access to full/adjusted history or real-time
quotes; provider entitlements and limits still apply. Yahoo options use the
configured session adapter and can be unavailable if Yahoo rejects the session.
The Sources page shows credential readiness without exposing keys.

Optional API settings:

```sh
export QUANTERM_SOURCES_CONFIG=configs/api_sources.yaml
export QUANTERM_DB_PATH=artifacts/quanterm.sqlite3
```

`services/api/.env.example` documents these settings. Export values into the
Flask process; do not put API keys in frontend environment variables. Restart
Flask after editing the source file. Defaults work without exporting either path.
The API config intentionally does not load the older private `data_sources.yaml`.

Start the API:

```sh
python -m flask --app services.api run --host 127.0.0.1 --port 5001 --no-reload
```

In another terminal:

```sh
cd frontend
npm ci
cp .env.example .env.local
npm run dev
```

Open http://127.0.0.1:3000. The Next server proxies allowlisted endpoints to
`QUANTERM_API_URL`, defaulting to http://127.0.0.1:5001.

## Screens and CLI equivalents

| Screen | Available functionality | CLI equivalent |
| --- | --- | --- |
| Strategy lab `/` | CSV/JSON input, strategies, all ResearchConfig parameters, backtests, Highcharts equity/drawdown, fills | `quanterm-backtest` |
| Historical data `/data/historical` | Provider, symbol, inclusive dates, interval, Alpha function/output size, previews and downloads | Yahoo/Alpha history download commands |
| Live data `/data/live` | Yahoo daily candle monitoring, one-year history, completed-bar handoff | Historical feed refreshed for current research |
| Options `/data/options` | Symbol/expiration, option-chain table, saved exports | Yahoo options download command |
| Tick stream `/data/stream` | Multiple symbols, message count, bounded actual websocket capture | `quanterm-yahoo-stream` |
| Books & reports `/library` | CSV/JSON/JSONL/Parquet/SQLite imports, saved datasets, report charts, named portfolio snapshots, execution books, table exports | JSON backtest reports and materialized data |
| Sources `/sources` | Public source configuration/readiness and server setup guidance | Provider/source YAML configuration |

The dedicated risk-calculator page was removed. Python risk functions and the
existing Kelly API remain available independently of the frontend.

The history screen supports daily, weekly, monthly and selected intraday intervals
for provider download/export. The research engine still backtests **daily stock
bars only**. Unsupported intervals, options and ticks cannot be passed from the
library into the daily backtester. Match Alpha history function to the selected
interval. Provider history depth, coverage and paid access vary; compact responses
may cover only part of a requested interval. Inspect the returned first/last dates.

## Home-page market monitor

The initial saved watchlist contains AMZN, AAPL, MSFT and SPY with Yahoo quotes.
Use Manage saved tickers to add/remove symbol/source pairs, including configured
Alpha Vantage quotes. Up to twelve pairs can be saved. Prices refresh each minute;
Yahoo results are cached for 30 seconds and Alpha Vantage for five minutes.

Each price retains the provider timestamp. Last-session and delayed quotes are
not presented as new trades. If a fetch fails, an existing stored quote is explicitly
marked stale; otherwise an error is shown. Valid quote observations are saved by
symbol/source/provider timestamp. Nothing sends live brokerage orders.

## Historical and live backtesting

1. Open Historical data, choose Yahoo, AMZN, `2023-01-01` through `2025-12-31`,
   interval `1d`, and Fetch historical data. The web end date is inclusive.
2. Inspect the 752 returned daily bars and closing-price chart. The dataset is
   automatically saved.
3. Use in backtest transfers it to Strategy lab. Set SMA 20/50, capital 100000,
   commission/slippage 5 bps each and max allocation 80% to reproduce the example.
4. Run backtest. Completed reports, portfolio snapshots and execution books are
   saved transactionally. Open them later in Books & reports.

Live data refreshes one year of daily history every 30 seconds and displays the
latest daily candle separately. It uses the engine's assumed US 16:00 close plus
a 15-minute buffer to exclude unfinished daily bars. This is not a full exchange
calendar or a provider finality guarantee. Save snapshot retains a monitored dataset;
Use in backtest transfers completed bars only. Automatic polling does not archive
an identical full-history dataset every 30 seconds.

The tick-stream screen captures up to 100 decoded messages across at most twelve
symbols, stopping after ten seconds even if no messages arrive. Empty captures
are reported explicitly. This is a bounded subscription, not an always-running
market-data daemon. Tick aggregation, market-depth reconstruction and intraday
execution models are outside the daily backtester.

## Persistence and downloads

The API creates `artifacts/quanterm.sqlite3` automatically. It stores:

- Saved ticker/source pairs and timestamped quote observations.
- Historical, options and tick datasets with source metadata.
- Completed reports, replay inputs, metrics and configurations.
- Single-symbol portfolio books and named copies of their snapshots.
- Simulated execution books containing fills, signals and the final pending signal.

Large JSON payloads are compressed with zlib; metadata stays queryable in SQLite.
Parquet downloads use Zstandard compression. Dataset and report-table downloads
support CSV, JSON, JSONL, Parquet and SQLite. A SQLite export contains a `data` table.
Use the full-report JSON download to retain the complete experiment and assumptions.

All stored records survive API restarts. In-flight jobs and failed-job status remain
process-local; interrupted jobs must be resubmitted. The API accepts eight active
backtests across two threads and retains up to twenty job objects in memory. Lists
show the latest 200 stored datasets/reports/books; records are not deleted by this
listing limit. The local API has no authentication and is intended for loopback use.

The `order_books` table contains **simulated execution records**, not exchange
bid/ask depth or a complete submitted/accepted/cancelled order lifecycle. A constrained
fill does not leave a resting remainder. Portfolio books are independent single-symbol
simulations; naming them does not create an aggregate multi-asset optimizer.

For a portable DB backup, stop the API before copying the SQLite database and any
remaining WAL files, or use SQLite's backup API while it is running. Generated DBs,
market artifacts and development plans remain Git-ignored.

## API reference

| Method | Endpoint | Purpose |
| --- | --- | --- |
| GET | `/v1/sources` | Public source readiness |
| GET / POST | `/v1/watchlist` | List/add ticker-source pairs; POST `action: remove` removes one |
| POST | `/v1/data/quotes` | Saved watchlist quotes, or explicit `tickers` array |
| POST | `/v1/data/history` | `source`, `symbol`, `start`, `end`, `interval`, optional Alpha `function`, `outputsize` |
| POST | `/v1/data/live` | `symbol`, optional Yahoo history source |
| POST | `/v1/data/options` | `symbol`, optional `expiration`, `source` |
| POST | `/v1/data/stream` | Comma-separated `symbols`, `count`, optional source |
| POST | `/v1/data/import` | Multipart file, fallback symbol, optional SQLite table |
| GET / POST | `/v1/datasets` | List/save datasets |
| GET | `/v1/datasets/<id>` | Retrieve saved dataset |
| GET | `/v1/datasets/<id>/export/<format>` | Download rows |
| POST | `/v1/backtests/jobs` | Submit `rows` and `config` |
| GET | `/v1/jobs`, `/v1/jobs/<id>` | Recent/persisted run status |
| GET | `/v1/runs/<id>` | Full report |
| GET | `/v1/reports` | Saved report summaries |
| GET | `/v1/runs/<id>/tables/<table>/<format>` | Export inputs/signals/fills/snapshots |
| GET | `/v1/books`, `/v1/books/<kind>/<id>` | Portfolio/execution books; kind is portfolios or orderbooks |
| POST | `/v1/portfolios` | Named snapshot: `run_id`, `name` |

Fetched daily history and web backtests are bounded to 2,000 bars; input payloads
are bounded to 1 MB. Browser imports are bounded to 900 KB. The CLI remains
available for larger offline experiments. Paths, keys and arbitrary provider URLs
cannot be supplied through the browser request; they come from server configuration.

## Verification

```sh
python -m pytest -q
cd frontend
npm test
npm run typecheck
npm run build
npx playwright install chromium
npm run test:e2e
```

Browser tests use separate API/frontend ports 5301/3300 and a separate temporary
database. Provider responses in deterministic UI tests are fixtures; real Yahoo
history, quotes and live-daily endpoints were also checked separately. A live
websocket capture connected but received no ticks in its ten-second window.
