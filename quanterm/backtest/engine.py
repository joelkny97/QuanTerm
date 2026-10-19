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
from quanterm.strategies.base import ReplayStrategy

from .broker import BaseBroker, NextOpenBroker


@dataclass(frozen=True)
class BacktestResult:
    snapshots: Tuple[BookSnapshot, ...]
    signals: Tuple[Signal, ...]
    fills: Tuple[Fill, ...]
    metrics: Dict[str, Optional[float]]
    pending_signal: Optional[Signal]
    evaluation: str = "per_bar"  # or "batch": signals computed in one causality-checked pass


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
    execution = broker or NextOpenBroker()
    bars = list(feed)
    sessions = [bar.open_time.astimezone(zone).date() for bar in bars]
    if accounting is not None:
        missing = [session for session in sessions if session not in accounting.signal_scale]
        if missing:
            raise MarketDataError(f"no adjustment factor for session {missing[0]}")
        signal_bars = [_scaled(bar, accounting.signal_scale[session], accounting.volume_scale.get(session, 1.0)) for bar, session in zip(bars, sessions)]
    else:
        signal_bars = bars
    evaluation = "per_bar"
    if bars and all(bar.symbol == symbol for bar in bars):
        strategy.reset()
        precomputed = strategy.precompute(signal_bars)
        if precomputed is not None:
            strategy, evaluation = ReplayStrategy(precomputed, signal_bars), "batch"
    runner = StrategyRunner(strategy, symbol)
    snapshots, signals, fills = [], [], []
    pending: Optional[Signal] = None
    for bar, signal_bar, session in zip(bars, signal_bars, sessions):
        if bar.symbol != symbol or (runner.last_bar and bar.open_time <= runner.last_bar.available_time):
            raise MarketDataError("backtest requires ordered, timely single-symbol bars")
        if accounting is not None:
            action = accounting.actions.get(session)
            if action and action.split_ratio != 1.0:
                book.apply_split(action.split_ratio, bar.open)
            if action and action.dividend:
                book.apply_dividend(action.dividend)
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
    return BacktestResult(tuple(snapshots), tuple(signals), tuple(fills), metrics, pending, evaluation)


def _scaled(bar: Bar, price: float, volume: float) -> Bar:
    if price == 1.0 and volume == 1.0:
        return bar
    return replace(bar, open=bar.open * price, high=bar.high * price, low=bar.low * price, close=bar.close * price, volume=bar.volume * volume)
