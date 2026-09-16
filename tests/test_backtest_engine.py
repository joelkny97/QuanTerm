from typing import Any

import pytest

from quanterm.backtest import run_backtest
from quanterm.feeds.research import DailyBarFeed
from quanterm.strategies import BuyAndHold, MovingAverageCross


def test_buy_and_hold_manual_equity_and_next_open(daily_rows: list[dict[str, Any]]) -> None:
    result = run_backtest(DailyBarFeed(daily_rows, symbol="TEST"), BuyAndHold(), symbol="TEST", initial_cash=120)
    assert [point.equity for point in result.snapshots] == [120, 130, 90, 80, 100, 120]
    assert len(result.fills) == 1
    assert result.fills[0].price == 12
    assert result.fills[0].quantity == 10
    assert result.fills[0].timestamp > result.signals[0].decision_time
    assert result.metrics["max_drawdown"] == pytest.approx(50 / 130)
    assert result.pending_signal == result.signals[-1]


def test_ma_reconciles_trades_and_cash(daily_rows: list[dict[str, Any]]) -> None:
    result = run_backtest(DailyBarFeed(daily_rows, symbol="TEST"), MovingAverageCross(1, 2), symbol="TEST", initial_cash=120)
    assert [fill.quantity for fill in result.fills] == [8, -8, 9]
    assert [fill.price for fill in result.fills] == [14, 10, 9]
    assert result.snapshots[-1].cash == 7
    assert result.snapshots[-1].equity == 115
    assert result.metrics["total_return"] == pytest.approx(-5 / 120)


def test_future_data_does_not_change_prefix_and_repeated_runs_reset(daily_rows: list[dict[str, Any]]) -> None:
    strategy = MovingAverageCross(1, 2)
    full = run_backtest(DailyBarFeed(daily_rows, symbol="TEST"), strategy, symbol="TEST")
    prefix = run_backtest(DailyBarFeed(daily_rows[:4], symbol="TEST"), strategy, symbol="TEST")
    repeated = run_backtest(DailyBarFeed(daily_rows, symbol="TEST"), strategy, symbol="TEST")
    assert prefix.snapshots == full.snapshots[:4]
    assert full == repeated


def test_no_trade_and_empty_runs(daily_rows: list[dict[str, Any]]) -> None:
    result = run_backtest(DailyBarFeed(daily_rows, symbol="TEST"), MovingAverageCross(20, 50), symbol="TEST")
    assert not result.fills
    assert result.metrics["total_return"] == 0
    assert result.metrics["sharpe"] is None
    with pytest.raises(ValueError, match="no bars"):
        run_backtest(DailyBarFeed([], symbol="TEST"), BuyAndHold(), symbol="TEST")
