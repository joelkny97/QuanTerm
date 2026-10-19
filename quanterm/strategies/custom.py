"""Run an SDK strategy bar by bar inside the backtester."""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence

import numpy as np

import pandas as pd

from quanterm.core.market import Bar

from .base import BaseStrategy, Signal
from .batch import causal_batch, context_until, frame_of, require_context, signals_from


class CustomStrategy(BaseStrategy):
    """Calls the module's ``signals`` on completed bars only, so it cannot see future data.

    Trades one instrument; instruments in the class's ``universe`` are read from
    point-in-time aligned context data. Live use re-runs the module on the history so far
    at each bar. Backtests run it once over the feed when the module has no
    ``fit`` (fitting on the full history would see the future) and its output
    passes the prefix causality check; otherwise they replay bar by bar.
    """

    def __init__(self, key: str, params: Optional[Dict[str, Any]] = None) -> None:
        from quanterm.sdk import loader
        self.key, self.params = key, dict(params or {})
        self.cls = loader.get(key)
        if getattr(self.cls, 'kind', 'single') == 'portfolio':
            raise ValueError(f'{key} is a portfolio strategy; run it in a portfolio backtest')
        self.context: Dict[str, pd.DataFrame] = {}
        self.cls.build_params(self.params)
        self.lowest = -1.0 if getattr(self.cls, 'allow_short', False) else 0.0
        self.reset()

    def reset(self) -> None:
        self.rows: list[Dict[str, float]] = []
        self.index: list[pd.Timestamp] = []
        self.instance = self.cls(self.cls.build_params(self.params))

    def required_symbols(self) -> set:
        return {symbol.upper() for symbol in self.cls.universe}

    def set_context(self, frames: Dict[str, pd.DataFrame]) -> None:
        self.context = dict(frames)

    def _panel(self, frame: pd.DataFrame, symbol: str, context: Dict[str, pd.DataFrame]):
        from quanterm.sdk import Panel
        return Panel({symbol: frame, **{key: value for key, value in context.items() if key != symbol}}, symbol)

    def on_bar(self, bar: Bar) -> Optional[Signal]:
        from quanterm.sdk import Panel
        self.rows.append({'open': bar.open, 'high': bar.high, 'low': bar.low, 'close': bar.close, 'volume': bar.volume})
        self.index.append(pd.Timestamp(bar.available_time))
        require_context(self.context, self.required_symbols())
        panel = self._panel(pd.DataFrame(self.rows, index=pd.DatetimeIndex(self.index)), bar.symbol, context_until(self.context, end=self.index[-1]))
        self.instance.fit(panel)
        weights = self.instance.signals(panel)
        if not isinstance(weights, pd.Series) or weights.empty:
            return None
        weight = weights.iloc[-1] if weights.index[-1] == panel.index[-1] else float('nan')
        if pd.isna(weight):
            return None
        return Signal(bar.symbol, bar.available_time, min(max(float(weight), self.lowest), 1.0), f'custom {self.key}')

    def precompute(self, bars: Sequence[Bar]) -> Optional[List[Optional[Signal]]]:
        from quanterm.sdk import Panel, Strategy
        if self.cls.fit is not Strategy.fit:
            return None
        require_context(self.context, self.required_symbols())
        frame = frame_of(bars)
        symbol = bars[0].symbol if bars else ''

        def weights(end: int) -> np.ndarray:
            prefix = frame.iloc[:end]
            result = self.cls(self.cls.build_params(self.params)).signals(self._panel(prefix, symbol, context_until(self.context, rows=end)))
            if not isinstance(result, pd.Series):
                return np.full(end, np.nan)
            return result.reindex(prefix.index).to_numpy(dtype=float)

        values = causal_batch(weights, len(bars))
        return None if values is None else signals_from(bars, values, f'custom {self.key}', lowest=self.lowest)
