from dataclasses import replace
from datetime import timedelta

import pytest

from quanterm.backtest import NextOpenBroker
from quanterm.core.market import Bar
from quanterm.portfolio import PortfolioBook
from quanterm.strategies import Signal


def test_broker_includes_fees_and_slippage_in_affordability(bar: Bar) -> None:
    book = PortfolioBook("TEST", 100)
    signal = Signal("TEST", bar.open_time - timedelta(days=1), 1, "fixture")
    fill = NextOpenBroker(100, 100).rebalance(book, bar, signal)
    assert fill.quantity == 9
    assert fill.price == pytest.approx(10.1)
    assert fill.fee == pytest.approx(0.909)
    assert book.cash == pytest.approx(8.191)
    assert book.mark(10, bar.open_time).equity == pytest.approx(98.191)


def test_caps_are_enforced_after_costs_and_rounding(bar: Bar) -> None:
    book = PortfolioBook("TEST", 100)
    signal = Signal("TEST", bar.open_time - timedelta(days=1), 1, "fixture")
    broker = NextOpenBroker(100, 100, max_weight=0.5)
    assert broker.rebalance(book, bar, signal).quantity == 4
    marked = book.mark(bar.open, bar.open_time)
    assert marked.quantity * marked.mark / marked.equity <= 0.5
    # A subsequent lower target may require selling an extra share for fees.
    sell = replace(signal, target_weight=0.2)
    broker.rebalance(book, bar, sell)
    marked = book.mark(bar.open, bar.open_time)
    assert marked.quantity * marked.mark / marked.equity <= 0.2


def test_broker_rejects_unavailable_signal(bar: Bar) -> None:
    with pytest.raises(ValueError, match="not available"):
        NextOpenBroker().rebalance(PortfolioBook("TEST"), bar, Signal("TEST", bar.close_time, 1, "fixture"))


def test_exits_never_oversell_due_to_float_rounding():
    from datetime import datetime, timedelta, timezone
    from quanterm.backtest.broker import NextOpenBroker
    from quanterm.core.market import Bar
    from quanterm.portfolio.book import PortfolioBook
    from quanterm.strategies.base import Signal
    from quanterm.backtest.broker import Fill
    opened = datetime(2024, 7, 29, 13, 30, tzinfo=timezone.utc)
    book = PortfolioBook('AAA', 10000)
    book.apply_fill(Fill('AAA', opened - timedelta(days=5), opened - timedelta(days=6), 99, 99, 100.12, 0))
    bar = Bar('AAA', opened, opened + timedelta(hours=6, minutes=30), opened + timedelta(hours=6, minutes=30), 107.17, 108, 106, 107, 1000)
    fill = NextOpenBroker(5, 0).rebalance(book, bar, Signal('AAA', opened - timedelta(hours=1), 0.0, 'exit'))
    assert fill.quantity == -99 and book.quantity == 0
