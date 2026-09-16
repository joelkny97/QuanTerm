"""Normalized market events shared by replay and incremental research."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from math import isfinite


class MarketDataError(ValueError):
    """Market data cannot safely be used by the research runner."""


def require_aware(value: datetime) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise MarketDataError("market event times must be timezone-aware")


@dataclass(frozen=True)
class Bar:
    """One completed, raw-price bar; availability is never before its close."""

    symbol: str
    open_time: datetime
    close_time: datetime
    available_time: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float

    def __post_init__(self) -> None:
        if not self.symbol or self.symbol != self.symbol.strip().upper():
            raise MarketDataError("symbol must be nonempty, trimmed and uppercase")
        for time in (self.open_time, self.close_time, self.available_time):
            require_aware(time)
        if not self.open_time < self.close_time <= self.available_time:
            raise MarketDataError("require open_time < close_time <= available_time")
        values = (self.open, self.high, self.low, self.close)
        if not all(isfinite(value) and value > 0 for value in values):
            raise MarketDataError("OHLC must be finite and strictly positive")
        if not self.low <= min(self.open, self.close) <= max(self.open, self.close) <= self.high:
            raise MarketDataError("OHLC prices are outside the high/low range")
        if not isfinite(self.volume) or self.volume < 0:
            raise MarketDataError("volume must be finite and nonnegative")
