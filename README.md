# QuanTerm

QuanTerm is a Python-first quantitative research and backtesting framework with
configurable data feeds, source materialization, and a planned C++ numerical core.

## Install

```bash
pip install -e ".[dev]"
```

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
