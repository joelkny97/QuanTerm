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
    positions_after: Tuple[int, ...] = ()  # book quantity right after each fill (labels sells as shorts, buys as covers)


def run_backtest(
    feed: BarFeed, strategy: BaseStrategy, *, symbol: str, initial_cash: float = 10000.0,
    broker: Optional[BaseBroker] = None, periods_per_year: int = 252,
    risk_free_per_period: float = 0.0, accounting: Optional[AccountingPlan] = None,
    exchange_timezone: str = "America/New_York", allow_short: bool = False, borrow_rate_per_period: float = 0.0,
) -> BacktestResult:
    """Replay bars through a strategy and broker.

    With ``accounting`` the feed holds raw (as-traded) bars: splits rescale the
    position and dividends are credited as cash at the ex-date open, before any
    fill; the strategy sees total-return-adjusted bars so its indicators do not
    jump at actions.
    """
    zone = ZoneInfo(exchange_timezone)
    book = PortfolioBook(symbol, initial_cash, allow_short=allow_short)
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
    snapshots, signals, fills, positions = [], [], [], []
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
            result = execution.rebalance(book, bar, pending)
            executed = result if isinstance(result, list) else [result] if result else []
            # The book applies each fill as it is created, so walk back from the final quantity.
            quantity = book.quantity
            after = []
            for fill in reversed(executed):
                after.append(quantity)
                quantity -= fill.quantity
            fills.extend(executed)
            positions.extend(reversed(after))
        book.accrue_borrow(borrow_rate_per_period, bar.close)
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
    metrics["borrow_paid"] = book.borrow_paid
    metrics["short_exposure"] = sum(1 for point in snapshots if point.quantity < 0) / len(snapshots)
    metrics["ignored_shorts"] = getattr(execution, "ignored_shorts", 0)
    metrics["turnover"] = sum(abs(fill.quantity) * fill.price for fill in fills) / initial_cash
    return BacktestResult(tuple(snapshots), tuple(signals), tuple(fills), metrics, pending, evaluation, tuple(positions))


def _scaled(bar: Bar, price: float, volume: float) -> Bar:
    if price == 1.0 and volume == 1.0:
        return bar
    return replace(bar, open=bar.open * price, high=bar.high * price, low=bar.low * price, close=bar.close * price, volume=bar.volume * volume)
