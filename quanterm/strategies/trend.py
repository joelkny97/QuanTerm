"""Baseline strategies; trade execution is performed by a separate broker."""
from __future__ import annotations

import math
from typing import Optional

from quanterm.analytics.indicators import RollingMean
from quanterm.core.market import Bar

from .base import BaseStrategy, Signal


class BuyAndHold(BaseStrategy):
    def reset(self) -> None:
        pass

    def on_bar(self, bar: Bar) -> Signal:
        return Signal(bar.symbol, bar.available_time, 1.0, "buy_and_hold")


class MovingAverageCross(BaseStrategy):
    def __init__(self, fast: int = 20, slow: int = 50) -> None:
        if type(fast) is not int or type(slow) is not int or not 0 < fast < slow:
            raise ValueError("require integer windows 0 < fast < slow")
        self.fast = fast
        self.slow = slow
        self.reset()

    def reset(self) -> None:
        self._fast = RollingMean(self.fast)
        self._slow = RollingMean(self.slow)

    def on_bar(self, bar: Bar) -> Optional[Signal]:
        fast = self._fast.update(bar.close)
        slow = self._slow.update(bar.close)
        if math.isnan(slow):
            return None
        return Signal(bar.symbol, bar.available_time, float(fast > slow), "fast_above_slow" if fast > slow else "fast_at_or_below_slow")
