"""Strategy contracts and a completed-bar runner with an explicit clock."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime
from math import isfinite
from typing import Dict, List, Optional, Sequence, Set

import pandas as pd

from quanterm.core.market import Bar, MarketDataError, require_aware


@dataclass(frozen=True)
class Signal:
    symbol: str
    decision_time: datetime
    target_weight: float
    reason: str

    def __post_init__(self) -> None:
        require_aware(self.decision_time)
        if not isfinite(self.target_weight) or not -1 <= self.target_weight <= 1:
            raise ValueError("target_weight must be in [-1, 1] (negative = short)")


class BaseStrategy(ABC):
    @abstractmethod
    def reset(self) -> None:
        raise NotImplementedError

    @abstractmethod
    def on_bar(self, bar: Bar) -> Optional[Signal]:
        raise NotImplementedError

    def required_symbols(self) -> Set[str]:
        """Other instruments this strategy reads (beyond the one it trades)."""
        return set()

    def required_company(self) -> Dict[str, Set[str]]:
        """Company data this strategy's blocks read: {'metrics': {...}, 'events': {...}}."""
        return {'metrics': set(), 'events': set(), 'options': set(), 'news': set()}

    def set_context(self, frames: Dict[str, pd.DataFrame]) -> None:
        """Receive other instruments' data aligned to this strategy's decision times (see research.context)."""

    def precompute(self, bars: Sequence[Bar]) -> Optional[List[Optional[Signal]]]:
        """Optional backtest shortcut: every bar's signal in one pass, or None to replay bar by bar.

        Implementations must return exactly what ``on_bar`` would return for each bar
        (see ``quanterm.strategies.batch.causal_batch`` for the causality check).
        """
        return None


class ReplayStrategy(BaseStrategy):
    """Feeds precomputed signals through the normal runner, so ordering and clock checks still apply."""

    def __init__(self, signals: Sequence[Optional[Signal]], bars: Sequence[Bar]) -> None:
        self.signals = list(signals)
        self.expected = [bar.available_time for bar in bars]
        self.reset()

    def reset(self) -> None:
        self.position = 0

    def on_bar(self, bar: Bar) -> Optional[Signal]:
        if self.position >= len(self.signals) or bar.available_time != self.expected[self.position]:
            raise MarketDataError("precomputed signals do not match the replayed bars")
        signal = self.signals[self.position]
        self.position += 1
        return signal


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
