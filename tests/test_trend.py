from typing import Any

from quanterm.feeds.research import DailyBarFeed
from quanterm.strategies import BuyAndHold, MovingAverageCross


def test_strategy_warmup_signals_and_reset(daily_rows: list[dict[str, Any]]) -> None:
    bars = tuple(DailyBarFeed(daily_rows, symbol="TEST"))
    strategy = MovingAverageCross(1, 2)
    first = [strategy.on_bar(bar) for bar in bars]
    assert [signal.target_weight if signal else None for signal in first] == [None, 1, 0, 0, 1, 1]
    strategy.reset()
    assert [strategy.on_bar(bar) for bar in bars] == first
    assert all(BuyAndHold().on_bar(bar).target_weight == 1 for bar in bars)
