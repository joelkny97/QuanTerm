from datetime import timedelta
from typing import Any

import pytest

from quanterm.core.market import Bar, MarketDataError
from quanterm.feeds.research import DailyBarFeed
from quanterm.strategies import MovingAverageCross, StrategyRunner


def test_runner_rejects_future_and_duplicate_bars(bar: Bar) -> None:
    runner = StrategyRunner(MovingAverageCross(1, 2), "TEST")
    with pytest.raises(MarketDataError, match="not available"):
        runner.on_bar(bar, now=bar.available_time - timedelta(seconds=1))
    assert runner.on_bar(bar, now=bar.available_time) is None
    with pytest.raises(MarketDataError):
        runner.on_bar(bar, now=bar.available_time)


def test_history_warmup_then_incremental_bars_match_replay(daily_rows: list[dict[str, Any]]) -> None:
    bars = tuple(DailyBarFeed(daily_rows, symbol="TEST"))
    batch, incremental = [StrategyRunner(MovingAverageCross(1, 2), "TEST") for _ in range(2)]
    expected = [batch.on_bar(bar, now=bar.available_time) for bar in bars]
    warmup = [incremental.on_bar(bar, now=bar.available_time) for bar in bars[:3]]
    streamed = [incremental.on_bar(bar, now=bar.available_time) for bar in bars[3:]]
    assert warmup + streamed == expected
