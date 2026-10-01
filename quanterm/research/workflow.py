"""A reproducible first strategy workflow with plain JSON results."""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import datetime
from math import isfinite
from typing import Any, Dict, Iterable, Iterator, Mapping

import numpy as np

from quanterm.analytics import drawdown_series, rolling_volatility, simple_returns, sma
from quanterm.backtest import NextOpenBroker, run_backtest
from quanterm.core.market import Bar
from quanterm.feeds.research import BarFeed, DailyBarFeed
from quanterm.strategies import BuyAndHold, MovingAverageCross, build_strategy
from quanterm.strategies.catalog import definition_from_config


@dataclass(frozen=True)
class ResearchConfig:
    symbol: str
    strategy: str = "moving_average"
    fast: int = 20
    slow: int = 50
    lookback: int = 20
    bollinger_entry: float = 2.0
    bollinger_exit: float = 0.0
    rsi_entry: float = 30.0
    rsi_exit: float = 70.0
    initial_cash: float = 10000.0
    commission_bps: float = 0.0
    slippage_bps: float = 0.0
    max_weight: float = 1.0
    periods_per_year: int = 252
    risk_free_per_period: float = 0.0
    exchange_timezone: str = "America/New_York"
    strategy_definition: dict = None
    strategy_id: str = None

    def __post_init__(self) -> None:
        if not isinstance(self.symbol, str) or not self.symbol.strip():
            raise ValueError("symbol is required")
        object.__setattr__(self, "symbol", self.symbol.strip().upper())
        if self.strategy_id is not None and self.strategy_definition is None:
            raise ValueError('resolve the saved strategy ID to a definition before core execution')
        if self.strategy_definition is not None:
            from quanterm.strategies.builder import StrategyBuilder
            definition = StrategyBuilder.from_definition(self.strategy_definition).definition()
            object.__setattr__(self, "strategy_definition", definition)
            object.__setattr__(self, "strategy", definition["kind"])
        build_strategy(self)
        MovingAverageCross(self.fast, self.slow)
        NextOpenBroker(self.commission_bps, self.slippage_bps, self.max_weight)
        if not isfinite(self.initial_cash) or self.initial_cash <= 0:
            raise ValueError("initial_cash must be finite and positive")
        if type(self.periods_per_year) is not int or self.periods_per_year <= 0:
            raise ValueError("periods_per_year must be a positive integer")
        if not isfinite(self.risk_free_per_period) or self.risk_free_per_period <= -1:
            raise ValueError("risk_free_per_period must be finite and greater than -1")


def _json_value(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, dict):
        return {key: _json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, np.ndarray)):
        return [_json_value(item) for item in value]
    if isinstance(value, (float, np.floating)):
        return float(value) if isfinite(value) else None
    return value


def research_backtest(
    rows: Iterable[Mapping[str, Any]], config: ResearchConfig, *, source: str = "provided_rows",
) -> Dict[str, Any]:
    bars = tuple(DailyBarFeed(rows, symbol=config.symbol, exchange_timezone=config.exchange_timezone))

    class SnapshotFeed(BarFeed):
        def __iter__(self) -> Iterator[Bar]:
            return iter(bars)

    strategy = build_strategy(config)
    result = run_backtest(
        SnapshotFeed(), strategy, symbol=config.symbol, initial_cash=config.initial_cash,
        broker=NextOpenBroker(config.commission_bps, config.slippage_bps, config.max_weight),
        periods_per_year=config.periods_per_year, risk_free_per_period=config.risk_free_per_period,
    )
    benchmark = run_backtest(
        SnapshotFeed(), BuyAndHold(), symbol=config.symbol, initial_cash=config.initial_cash,
        broker=NextOpenBroker(config.commission_bps, config.slippage_bps, config.max_weight),
        periods_per_year=config.periods_per_year, risk_free_per_period=config.risk_free_per_period,
    )
    closes = np.fromiter((bar.close for bar in bars), dtype=np.float64)
    snapshot = _json_value([asdict(bar) for bar in bars])
    data_hash = hashlib.sha256(json.dumps(snapshot, sort_keys=True, allow_nan=False).encode()).hexdigest()
    report = {
        "manifest": {
            "schema_version": 1, "engine_version": "reference-v1", "config": asdict(config),
            "strategy_definition": definition_from_config(config),
            "source": source, "input_sha256": data_hash, "bar_count": len(bars),
            "numpy_version": np.__version__,
            "assumptions": [
                "raw prices; corporate actions are not accounted for",
                "session dates use configured timezone and 09:30–16:00 unless explicit times supplied",
                "exchange holidays, missing sessions and early closes are not inferred",
                "close decisions fill no earlier than the next supplied session open",
                "single symbol, integer shares, long-only, cash earns zero interest",
                "risk-free period return is for Sharpe only; periods/year assumes regular observations",
                "turnover is total filled notional divided by initial capital",
                "benchmark uses the same costs, weight cap and next-open convention",
                "Sharpe is undefined for fewer than two returns or near-zero variance",
                "historical population and adjustment provenance depend on the supplied source",
            ],
        },
        "inputs": snapshot,
        "features": {
            "returns": simple_returns(closes), "fast_sma": sma(closes, config.fast),
            "slow_sma": sma(closes, config.slow),
            "rolling_volatility": rolling_volatility(closes, max(2, config.slow), periods_per_year=config.periods_per_year),
        },
        "metrics": result.metrics, "benchmark_metrics": benchmark.metrics,
        "curves": {
            "timestamps": [point.timestamp for point in result.snapshots],
            "equity": [point.equity for point in result.snapshots],
            "benchmark_equity": [point.equity for point in benchmark.snapshots],
            "drawdown": drawdown_series([config.initial_cash, *(point.equity for point in result.snapshots)])[1:],
            "benchmark_drawdown": drawdown_series([config.initial_cash, *(point.equity for point in benchmark.snapshots)])[1:],
        },
        "snapshots": [asdict(row) for row in result.snapshots],
        "signals": [asdict(row) for row in result.signals],
        "fills": [asdict(row) for row in result.fills],
        "pending_signal": asdict(result.pending_signal) if result.pending_signal else None,
    }
    return _json_value(report)
