"""Small event engine: previous decision, next open fill, close mark, new signal."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Optional, Tuple

import numpy as np

from quanterm.analytics import performance_metrics
from quanterm.core.market import MarketDataError
from quanterm.feeds.research import BarFeed
from quanterm.portfolio import BookSnapshot, Fill, PortfolioBook
from quanterm.strategies import BaseStrategy, Signal, StrategyRunner

from .broker import BaseBroker, NextOpenBroker


@dataclass(frozen=True)
class BacktestResult:
    snapshots: Tuple[BookSnapshot, ...]
    signals: Tuple[Signal, ...]
    fills: Tuple[Fill, ...]
    metrics: Dict[str, Optional[float]]
    pending_signal: Optional[Signal]


def run_backtest(
    feed: BarFeed, strategy: BaseStrategy, *, symbol: str, initial_cash: float = 10000.0,
    broker: Optional[BaseBroker] = None, periods_per_year: int = 252,
    risk_free_per_period: float = 0.0,
) -> BacktestResult:
    book = PortfolioBook(symbol, initial_cash)
    runner = StrategyRunner(strategy, symbol)
    execution = broker or NextOpenBroker()
    snapshots, signals, fills = [], [], []
    pending: Optional[Signal] = None
    for bar in feed:
        if bar.symbol != symbol or (runner.last_bar and bar.open_time <= runner.last_bar.available_time):
            raise MarketDataError("backtest requires ordered, timely single-symbol bars")
        if pending:
            fill = execution.rebalance(book, bar, pending)
            if fill:
                fills.append(fill)
        snapshots.append(book.mark(bar.close, bar.close_time))
        pending = runner.on_bar(bar, now=bar.available_time)
        if pending:
            signals.append(pending)
    if not snapshots:
        raise MarketDataError("no bars matched the requested symbol")
    equity = np.fromiter((initial_cash, *(point.equity for point in snapshots)), dtype=np.float64)
    metrics = performance_metrics(equity, periods_per_year=periods_per_year, risk_free_per_period=risk_free_per_period)
    metrics["fees_paid"] = book.fees_paid
    metrics["turnover"] = sum(abs(fill.quantity) * fill.price for fill in fills) / initial_cash
    return BacktestResult(tuple(snapshots), tuple(signals), tuple(fills), metrics, pending)
