# Central strategy module

`quanterm.strategies` owns strategy contracts, implementations, the registry, and construction. `StrategyBuilder` creates a fresh stateful strategy for each run. Brokers and paper books own execution and accounting; strategies only produce targets. The legacy `build_strategy(config)` entry point delegates to this builder.

Seven built-ins are registered: buy-and-hold, moving average, Donchian, Bollinger, RSI, log-ratio pairs and OLS pairs. Single-instrument implementations follow `BaseStrategy.reset/on_bar`; pairs follow `PairStrategy.reset/on_prices`. Distinct contracts prevent a pair from accidentally entering the single-stock engine.

## User-defined strategies

Open **Strategy guide → Strategy builder**. Choose a template, edit its JSON parameters, name it and save. Choose the saved strategy in **Strategy lab** or **Portfolio book → Paper trading backtest**. Pair definitions require two stock/ETF legs and matching daily datasets. Single-instrument definitions require one stock/ETF leg in paper research. Execution costs and capital remain run settings rather than strategy parameters.

Definitions support parameterized built-ins and nested `all`/`any` combinations of single-instrument strategies. Combinations wait for every child to warm up and take the minimum (`all`) or maximum (`any`) target at each completed bar. Every child advances on every bar, including while others warm up. Maximum depth is four, with 32 nodes and two to eight children per combination. User definitions do not execute Python code. Arbitrary new algorithms require implementing a strategy class and adding it to the central registry.

```python
from quanterm.strategies import StrategyBuilder, StrategyRunner
from quanterm.research import ResearchConfig, research_backtest

trend = StrategyBuilder('moving_average').with_parameters(fast=10, slow=30).definition()
definition = StrategyBuilder().combine('all', trend, {'kind': 'donchian'}).definition()
report = research_backtest(rows, ResearchConfig(symbol='SPY', strategy_definition=definition))

# A separate instance for an incremental paper signal service:
runner = StrategyRunner(StrategyBuilder.from_definition(definition).build(mode='single'), 'SPY')
# Warm up historical bars, then supply completed, available live bars:
# signal = runner.on_bar(bar, now=trusted_clock)
```

The portfolio paper service uses the same core strategy construction and next-open execution for single-instrument definitions. Pair execution uses the same central builder but its existing two-leg execution engine. Saved strategies do not themselves enable live broker routing or automatically place orders.

## Persistence and API

`StrategyStore` stores validated, normalized JSON definitions in compressed SQLite or PostgreSQL records. Creation assigns a new ID. Manage objects can update or delete that record; updates increment its revision and never change earlier run snapshots. Definitions include explicit defaults. APIs resolve IDs before dispatch, and jobs copy the configuration to isolate concurrent runs. Reports retain both the saved ID and the complete definition, so they can be replayed without querying the strategy database.

- `GET /v1/strategies`: built-in catalog with defaults/modes, plus the latest 200 saved definitions. The legacy `strategies` list remains single-instrument for existing callers.
- `POST /v1/strategies`: `{ "name": "My trend", "definition": { "kind": "moving_average", "parameters": { "fast": 10, "slow": 30 } } }`.
- `GET /v1/strategies/<id>`: complete saved record.
- Research and paper backtest API configurations accept `strategy_id` **or** an inline `strategy_definition`. A saved/inline definition supplies strategy parameters; legacy indicator settings do not override it. Core Python callers resolve IDs through `StrategyStore` or pass definitions directly.

Research CLI: add `--strategy-definition strategy.json` to `python -m quanterm.cli.backtest`. Paper CLI: include `strategy_definition` in the JSON passed to `--config` in `python -m quanterm.cli.paper_backtest`. Files contain portable definitions; no database dependency is required by the core builder.
