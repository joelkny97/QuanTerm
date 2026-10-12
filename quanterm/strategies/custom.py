"""Run an SDK strategy bar by bar inside the backtester."""
from __future__ import annotations

from typing import Any, Dict, Optional

import pandas as pd

from quanterm.core.market import Bar

from .base import BaseStrategy, Signal


class CustomStrategy(BaseStrategy):
    """Calls the module's ``signals`` on completed bars only, so it cannot see future data.

    Single-instrument execution: strategies that declare a ``universe`` need
    multi-instrument execution. Each bar re-runs the module on the history so far.
    """

    def __init__(self, key: str, params: Optional[Dict[str, Any]] = None) -> None:
        from quanterm.sdk import loader
        self.key, self.params = key, dict(params or {})
        self.cls = loader.get(key)
        if self.cls.universe:
            raise ValueError('strategies with a universe need multi-instrument execution')
        self.cls.build_params(self.params)
        self.reset()

    def reset(self) -> None:
        self.rows: list[Dict[str, float]] = []
        self.index: list[pd.Timestamp] = []
        self.instance = self.cls(self.cls.build_params(self.params))

    def on_bar(self, bar: Bar) -> Optional[Signal]:
        from quanterm.sdk import Panel
        self.rows.append({'open': bar.open, 'high': bar.high, 'low': bar.low, 'close': bar.close, 'volume': bar.volume})
        self.index.append(pd.Timestamp(bar.available_time))
        panel = Panel({bar.symbol: pd.DataFrame(self.rows, index=pd.DatetimeIndex(self.index))}, bar.symbol)
        self.instance.fit(panel)
        weights = self.instance.signals(panel)
        if not isinstance(weights, pd.Series) or weights.empty:
            return None
        weight = weights.iloc[-1] if weights.index[-1] == panel.index[-1] else float('nan')
        if pd.isna(weight):
            return None
        return Signal(bar.symbol, bar.available_time, min(max(float(weight), 0.0), 1.0), f'custom {self.key}')
