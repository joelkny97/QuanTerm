# QuanTerm

QuanTerm is a Python-first quantitative research and backtesting framework with
configurable data feeds, source materialization, and vectorized NumPy kernels for
batch evaluation (see `quanterm/native/README.md`; a C++ core for numerical solvers and quantized calculation kernels.


New here? Follow [From idea to tested strategy](docs/research-workflow.md) for the research → build → test loop.
How history is fetched, cached, quality-checked and adjusted for splits and dividends: [market data engine](docs/market-data-engine.md).
Point-in-time company fundamentals, valuation ratios, earnings and corporate events: [company data](docs/company-data.md).
Option chains, implied-volatility metrics and greeks for stocks, portfolios and strategies: [options and greeks](docs/options-and-greeks.md).
News and social feeds with sentiment, tickers and price-action parsing: [news and social](docs/news-and-social.md).
Portfolio frontier optimizer (random portfolios by Sharpe, efficient frontier, holdout) and Monte Carlo price paths (GBM, fat tails, jumps, GARCH, bootstrap) with calibration: [optimize the mix](docs/research-workflow.md#7c-optimize-the-mix-research--portfolio) and [stress it](docs/research-workflow.md#8-stress-it-forecast-fc).
An agent that answers markets and research questions by calling QuanTerm's own functions, with every metric computed in code: [assistant](docs/assistant.md).

Full environment setup, actual Yahoo data, multi-year backtests, and portfolio/order
book semantics are documented in [Setup and real-data backtesting](docs/setup-and-backtesting.md).

## Install

```bash
pip install -e ".[dev]"
```

For research without the test tools, use `pip install -e ".[research]"`.
The optional web interface uses `pip install -e ".[web]"`.

## First working research checkpoint

Run a moving-average backtest against the included synthetic data:

```bash
python -m quanterm.cli.backtest \
  --input examples/research_ohlcv.csv --symbol DEMO \
  --fast 2 --slow 3 --commission-bps 5 --slippage-bps 5 \
  --output /tmp/quanterm-backtest.json
```

After installation, `quanterm-backtest` runs the same command. Use `--config`
with an existing data-source YAML, `--source`, `--start` and `--end` to fetch
provider history instead of a local file. Provider calls depend on connectivity
and any required authentication.

```python
from quanterm.feeds import FileDataFeed
from quanterm.research import ResearchConfig, research_backtest
from quanterm.risk import binary_kelly

report = research_backtest(
    FileDataFeed("examples/research_ohlcv.csv"),
    ResearchConfig("DEMO", fast=2, slow=3, commission_bps=5),
)
print(report["metrics"])
print(binary_kelly(0.6, 1.0, fraction=0.5))
```

Start the separate, source-tree Flask service from the repository root:

```bash
python -m flask --app services.api run --host 127.0.0.1
```

Open `http://127.0.0.1:5000` for a basic backtest form. The service delegates to
the same Python workflow and adds `POST /v1/backtests` and `POST /v1/risk/kelly`.
The service supports bounded synchronous requests and process-local background
jobs (up to 2,000 bars per request); completed runs and books persist in SQLite.

The checkpoint supports raw daily bars, SMA/returns/volatility, buy-and-hold and
moving-average strategies, integer-share long-only books, next-session-open
fills, trading costs and a cost-matched benchmark. Reports include normalized
inputs, their hash, configuration, signals, fills and portfolio snapshots.
Corporate-action accounting, full exchange calendars, multi-asset books,
optimizer solvers and live session hosting remain planned. Known actions and
changing adjusted-price factors are rejected. Each report records the execution
assumptions. The incremental `StrategyRunner.on_bar(bar, now=...)` interface
accepts normalized completed bars and requires a trusted decision clock;
historical-to-live replay parity is covered by fixture tests. Additional local
research notes, when present, are in `docs/research/initial-backtest.md`.

## Example

```python
from quanterm.feeds import DataFeedConfigurator

configurator = DataFeedConfigurator()
manager = configurator.build_data_manager("configs/data_sources.yaml")
dataset = manager.get_ohlcv(
    symbols="ORCL",
    start="2023-01-01",
    end="2025-12-31",
    source="market_history",
)
```

## Provider-Driven Feeds

API feeds choose their data source through config:

```yaml
providers:
  yahoo_finance:
    base_url: https://query1.finance.yahoo.com
    auth:
      type: yahoo_session
      crumb_url: https://query2.finance.yahoo.com/v1/test/getcrumb
      seed_path: /quote/AAPL/
      ignore_seed_errors: true
    options_params:
      formatted: true
      straddle: false
      lang: en-US
      region: US
    interval: 1d

  alpha_vantage:
    base_url: https://www.alphavantage.co/query
    api_key_env: ALPHAVANTAGE_API_KEY
    interval: 1d
    outputsize: compact

sources:
  market_history:
    type: api_history
    provider: yahoo_finance

  yahoo_options:
    type: api_options
    provider: yahoo_finance
    symbols: AAPL
    expiration: 2026-06-22

  alpha_vantage_quotes:
    type: api_quote
    provider: alpha_vantage
    symbols: IBM
    quote_function: GLOBAL_QUOTE
    datatype: json
```

Custom providers can be registered on `ApiProviderRegistry` and passed into
`DataFeedConfigurator(api_provider_registry=registry)`.

## Next.js research workspace

The [research workspace](docs/api-workspace.md) exposes history downloads, live daily
monitoring, multiple quote feeds, options chains, tick capture, backtests, Highcharts
charts and saved books/reports. Start Flask on port 5001 and run `npm ci` followed
by `npm run dev` inside `frontend` to open port 3000.

Data sources (Yahoo Finance, Alpha Vantage, Polygon.io, Tiingo, Twelve Data, Finnhub, EODHD, Cboe, FRED,
SEC EDGAR, Unusual Whales) are configured in one place, **Settings → Data sources**: keys, which providers
are on and the default source per kind (see [docs/data-sources.md](docs/data-sources.md)). The API automatically
creates a compressed-payload SQLite store at `artifacts/quanterm.sqlite3` for
watchlists, quotes, datasets, reports, simulated execution books and portfolios.
Core quant functionality remains in the independent Python packages.

See [risk calculators and strategy books](docs/risk-and-strategies.md) for the new strategies, API calculators, and Stock chart behavior.

See [live ticks and multi-instrument books](docs/live-and-multi-instrument-books.md) for persistent stream sessions, observed-price candles, and paper portfolio accounting.

Pair strategies and paper order-book backtests: [usage, execution rules, CLI and API](docs/paper-backtesting.md).

Reusable user-defined strategies: [central registry, builder, persistence and service integration](docs/strategy-builder.md).

Docker/PostgreSQL setup and CRUD management: [setup instructions](docs/docker-and-crud.md).

## Agentic assistant

The **Assistant** answers questions about markets, companies and your saved research by running the numbers,
not by guessing them. Each message follows one fixed, code-controlled flow — the model never decides the next
step:

```
route → plan → specialist analysts (in parallel) → merge → analyze (drafts) → answer → verify → finalize
```

The reasoning is tool-driven. Specialist analysts call an allowlist of deterministic QuanTerm functions to pull
and compute the metrics an answer needs, and the results of those calls are the only inputs the model reasons over:

- `get_price_history` — last close, returns over 1w/1m/3m/6m/YTD/1y, 52-week range, volatility, drawdown
- `get_fundamentals` — reported SEC statement line items, newest period first
- `get_valuation` — market cap, P/E, P/S, P/B, yields, margins, ROE, debt/equity, growth
- `compare_stocks` — returns, volatility and key ratios for 2–6 tickers side by side
- `get_events` — earnings dates, filings, dividends and splits
- `get_news` — headlines and social posts with sentiment
- `get_options_metrics` — implied volatility, skew, put/call ratios, gamma
- `lookup_entity` — the entity-graph record: board, executive, ownership and supply-chain links
- `calculate` — the only path for arithmetic (`+ - * / ** %`, `cagr`, `pct_change`, `sqrt`, `log`, …)

Every calculation — a difference, a ratio, a growth rate, a CAGR — is evaluated by the `calculate` tool in code
through a safe evaluator; the language model writes the prose but never does the math itself. Tool calls are
checked against the allowlist, their arguments validated (tickers, dates, periods, metric names), and capped by a
per-message budget. Health and comparison tables are assembled in code from these tool results, and a final pass
verifies each figure in the answer against the value the tools returned before it is shown. The chat model runs
locally with Ollama (CPU or Apple silicon) or as Claude through the Anthropic API. Full design and the per-intent
routing table: [docs/assistant.md](docs/assistant.md) and [docs/assistant-architecture.md](docs/assistant-architecture.md).

## More capabilities

- Entity universe and relationship graph — companies, funds, people, securities and filings, with leadership and supply-chain views: [universe](docs/universe.md).
- Personal balance sheet — assets, liabilities, net worth and ratios with daily history: [balance sheet](docs/balance-sheet.md).
- Ledger import — statements, P&L and positions categorised into transactions, cash flow and balance-sheet suggestions: [ledger](docs/ledger.md).
- Bulk downloads — any feed for many symbols or an index/sector/industry/SIC list, as CSV or ZIP: [bulk data](docs/bulk-data.md).
- ML notebooks — a Jupyter editor in the ML lab, with a local CPU server or a remote GPU runtime by URL: [notebooks](docs/notebooks.md).
- AutoQuant — a background service that automates research → QC, statistical, feature and backtest gates → solver optimization → paper-signal candidates through a guarded LangGraph agent workflow (`/v1/autoquant`; shadow mode by default): [plan and status](docs/autoquant/README.md).

## License

Licensed under the [Apache License 2.0](LICENSE). Copyright 2026 Joel Kinny. See [NOTICE](NOTICE) for attribution and the research/educational-use disclaimer.
