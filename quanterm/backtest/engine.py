"""Small event engine: corporate actions at the open, previous decision, next open fill, close mark, new signal."""
from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Dict, Optional, Tuple
from zoneinfo import ZoneInfo

import numpy as np

from quanterm.analytics import performance_metrics
from quanterm.core.market import Bar, MarketDataError
from quanterm.feeds.adjustments import AccountingPlan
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
    risk_free_per_period: float = 0.0, accounting: Optional[AccountingPlan] = None,
    exchange_timezone: str = "America/New_York",
) -> BacktestResult:
    """Replay bars through a strategy and broker.

    With ``accounting`` the feed holds raw (as-traded) bars: splits rescale the
    position and dividends are credited as cash at the ex-date open, before any
    fill; the strategy sees total-return-adjusted bars so its indicators do not
    jump at actions.
    """
    zone = ZoneInfo(exchange_timezone)
    book = PortfolioBook(symbol, initial_cash)
    runner = StrategyRunner(strategy, symbol)
    execution = broker or NextOpenBroker()
    snapshots, signals, fills = [], [], []
    pending: Optional[Signal] = None
    for bar in feed:
        if bar.symbol != symbol or (runner.last_bar and bar.open_time <= runner.last_bar.available_time):
            raise MarketDataError("backtest requires ordered, timely single-symbol bars")
        signal_bar = bar
        if accounting is not None:
            session = bar.open_time.astimezone(zone).date()
            if session not in accounting.signal_scale:
                raise MarketDataError(f"no adjustment factor for session {session}")
            action = accounting.actions.get(session)
            if action and action.split_ratio != 1.0:
                book.apply_split(action.split_ratio, bar.open)
            if action and action.dividend:
                book.apply_dividend(action.dividend)
            signal_bar = _scaled(bar, accounting.signal_scale[session], accounting.volume_scale.get(session, 1.0))
        if pending:
            fill = execution.rebalance(book, bar, pending)
            if fill:
                fills.append(fill)
        snapshots.append(book.mark(bar.close, bar.close_time))
        pending = runner.on_bar(signal_bar, now=bar.available_time)
        if pending:
            signals.append(pending)
    if not snapshots:
        raise MarketDataError("no bars matched the requested symbol")
    equity = np.fromiter((initial_cash, *(point.equity for point in snapshots)), dtype=np.float64)
    metrics = performance_metrics(equity, periods_per_year=periods_per_year, risk_free_per_period=risk_free_per_period)
    metrics["fees_paid"] = book.fees_paid
    metrics["dividends_received"] = book.dividends
    metrics["turnover"] = sum(abs(fill.quantity) * fill.price for fill in fills) / initial_cash
    return BacktestResult(tuple(snapshots), tuple(signals), tuple(fills), metrics, pending)


def _scaled(bar: Bar, price: float, volume: float) -> Bar:
    if price == 1.0 and volume == 1.0:
        return bar
    return replace(bar, open=bar.open * price, high=bar.high * price, low=bar.low * price, close=bar.close * price, volume=bar.volume * volume)
