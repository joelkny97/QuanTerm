# QuanTerm

QuanTerm is a Python-first quantitative research and backtesting framework with
configurable data feeds, source materialization, and a planned C++ numerical core.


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
This first service runs bounded, synchronous requests (up to 2,000 bars);
background workers remain planned.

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
