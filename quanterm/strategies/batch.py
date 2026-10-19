"""Batch evaluation for backtests, guarded by an explicit causality check.

A backtest knows every bar in advance, so a strategy whose output at bar t
depends only on bars <= t can be evaluated once over the whole feed instead of
once per bar (O(n) instead of O(n²)). That shortcut is only safe for causal
strategies, so it is verified rather than assumed: the strategy is re-run on
history prefixes ending at several cut points, and every value in each prefix
must equal the full run's value. Any difference means the output used later
bars, and the caller falls back to exact bar-by-bar replay.
"""
from __future__ import annotations

from typing import Callable, Dict, List, Optional, Sequence, Set

import numpy as np
import pandas as pd

from quanterm.core.market import Bar

CUTS = (0.25, 0.5, 0.75, 0.9)


def frame_of(bars: Sequence[Bar]) -> pd.DataFrame:
    """OHLCV frame indexed by availability time, as the per-bar strategies build it."""
    return pd.DataFrame({'open': [bar.open for bar in bars], 'high': [bar.high for bar in bars], 'low': [bar.low for bar in bars],
                         'close': [bar.close for bar in bars], 'volume': [bar.volume for bar in bars]},
                        index=pd.DatetimeIndex([pd.Timestamp(bar.available_time) for bar in bars]))


def causal_batch(evaluate: Callable[[int], np.ndarray], n: int, *, cuts: Sequence[float] = CUTS) -> Optional[np.ndarray]:
    """``evaluate(end)`` returns one value per bar for ``bars[:end]`` (NaN = no signal).

    Returns the full-length values when every prefix agrees with them, otherwise None.
    """
    full = np.asarray(evaluate(n), dtype=float)
    if full.shape != (n,):
        return None
    for fraction in cuts:
        end = int(n * fraction)
        if end < 2 or end >= n:
            continue
        prefix = np.asarray(evaluate(end), dtype=float)
        if prefix.shape != (end,) or not np.allclose(prefix, full[:end], rtol=1e-9, atol=1e-12, equal_nan=True):
            return None
    return full


def signals_from(bars: Sequence[Bar], weights: np.ndarray, reason: str, *, lowest: float = 0.0) -> List[Optional['Signal']]:
    """One signal per finite weight, clamped to [lowest, 1] (lowest is −1 for strategies that may short)."""
    from .base import Signal
    return [None if not np.isfinite(weight) else Signal(bar.symbol, bar.available_time, float(min(max(weight, lowest), 1.0)), reason)
            for bar, weight in zip(bars, weights)]


def context_until(context: Dict[str, pd.DataFrame], end: Optional[pd.Timestamp] = None, rows: Optional[int] = None) -> Dict[str, pd.DataFrame]:
    """Context frames cut to the first ``rows`` decisions, or to decisions at or before ``end``."""
    if rows is not None:
        return {symbol: frame.iloc[:rows] for symbol, frame in context.items()}
    return {symbol: frame.loc[:end] for symbol, frame in context.items()}


def require_context(context: Dict[str, pd.DataFrame], symbols: Set[str]) -> None:
    missing = sorted(symbols - set(context))
    if missing:
        raise ValueError(f'this strategy reads {", ".join(missing)}; supply or fetch their data before running it')
