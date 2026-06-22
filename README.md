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
alpha_vantage_history:
  type: api_history
  provider: alpha_vantage
  api_key_env: ALPHAVANTAGE_API_KEY
  interval: 1d
```

Custom providers can be registered on `ApiProviderRegistry` and passed into
`DataFeedConfigurator(api_provider_registry=registry)`.
