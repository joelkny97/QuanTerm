# QuanTerm

QuanTerm is a Python-first quantitative research and backtesting framework with
configurable data feeds, source materialization, and a planned C++ numerical core.

## Install

```bash
pip install -e ".[dev]"
```

## Example

```python
from quanterm.feeds import data_manager_from_config

manager = data_manager_from_config("configs/data_sources.yaml")
dataset = manager.get_ohlcv(
    symbols="ORCL",
    start="2023-01-01",
    end="2025-12-31",
    source="market_history",
)
```
