"""Strategy contracts and a completed-bar runner with an explicit clock."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime
from math import isfinite
from typing import Optional

from quanterm.core.market import Bar, MarketDataError, require_aware


@dataclass(frozen=True)
class Signal:
    symbol: str
    decision_time: datetime
    target_weight: float
    reason: str

    def __post_init__(self) -> None:
        require_aware(self.decision_time)
        if not isfinite(self.target_weight) or not 0 <= self.target_weight <= 1:
            raise ValueError("target_weight must be in [0, 1]")


class BaseStrategy(ABC):
    @abstractmethod
    def reset(self) -> None:
        raise NotImplementedError

    @abstractmethod
    def on_bar(self, bar: Bar) -> Optional[Signal]:
        raise NotImplementedError


class StrategyRunner:
    """Warm up from historical bars, then accept compatible completed live bars.

    Quotes/forming bars are deliberately outside this contract. The caller must
    supply a trusted clock and ensure live inputs are fresh before calling it.
    """

    def __init__(self, strategy: BaseStrategy, symbol: str) -> None:
        self.strategy = strategy
        self.symbol = symbol
        self.last_bar: Optional[Bar] = None
        strategy.reset()

    def on_bar(self, bar: Bar, *, now: datetime) -> Optional[Signal]:
        require_aware(now)
        if bar.symbol != self.symbol:
            raise MarketDataError("runner accepts only its configured symbol")
        if bar.available_time > now:
            raise MarketDataError("bar is not available at the decision clock")
        if self.last_bar and bar.open_time <= self.last_bar.available_time:
            raise MarketDataError("overlapping, duplicate, late or out-of-order bar")
        signal = self.strategy.on_bar(bar)
        if signal and (signal.symbol != self.symbol or signal.decision_time != bar.available_time):
            raise MarketDataError("strategy signal must reference this bar's symbol and availability")
        self.last_bar = bar
        return signal


class PairStrategy(ABC):
    """Two synchronized closing prices produce a two-leg target."""
    @abstractmethod
    def reset(self):
        raise NotImplementedError

    @abstractmethod
    def on_prices(self, a, b):
        raise NotImplementedError

    @abstractmethod
    def flatten(self):
        """Acknowledge a rejected entry or forced liquidation without losing history."""
        raise NotImplementedError
