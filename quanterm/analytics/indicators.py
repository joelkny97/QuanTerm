"""Small, explicit NumPy indicators with NaN warm-up outputs."""
from __future__ import annotations

import math
from typing import Sequence

import numpy as np


def _window(window: int) -> None:
    if type(window) is not int or window < 1:
        raise ValueError("window must be a positive integer")


def _array(values: Sequence[float], *, positive: bool = False) -> np.ndarray:
    result = np.ascontiguousarray(values, dtype=np.float64)
    if result.ndim != 1 or not np.all(np.isfinite(result)):
        raise ValueError("values must be a finite one-dimensional sequence")
    if positive and np.any(result <= 0):
        raise ValueError("prices must be strictly positive")
    return result


class RollingMean:
    """Fixed-size contiguous ring buffer; no future observations are used."""

    def __init__(self, window: int) -> None:
        _window(window)
        self.window = window
        self._values = np.empty(window, dtype=np.float64)
        self._count = 0

    def update(self, value: float) -> float:
        if not math.isfinite(value):
            raise ValueError("value must be finite")
        self._values[self._count % self.window] = value
        self._count += 1
        return float(self._values.mean()) if self._count >= self.window else math.nan


def simple_returns(prices: Sequence[float]) -> np.ndarray:
    values = _array(prices, positive=True)
    result = np.full(values.size, np.nan)
    result[1:] = values[1:] / values[:-1] - 1
    return result


def sma(values: Sequence[float], window: int) -> np.ndarray:
    average = RollingMean(window)
    return np.fromiter((average.update(float(x)) for x in _array(values)), dtype=np.float64)


def rolling_volatility(prices: Sequence[float], window: int, *, periods_per_year: int = 252) -> np.ndarray:
    _window(window)
    _window(periods_per_year)
    if window < 2:
        raise ValueError("sample volatility requires at least two returns")
    returns = simple_returns(prices)
    result = np.full(returns.size, np.nan)
    if returns.size > window:
        # Windows end at index >= window, so they never include the undefined first return.
        view = np.lib.stride_tricks.sliding_window_view(returns[1:], window)
        result[window:] = view.std(axis=1, ddof=1) * math.sqrt(periods_per_year)
    return result
