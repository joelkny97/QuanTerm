"""Run a research-lab pipeline bar by bar inside the backtester."""
from __future__ import annotations

from typing import Any, Dict, Optional

import pandas as pd

from quanterm.core.market import Bar

from .base import BaseStrategy, Signal


class PipelineStrategy(BaseStrategy):
    """Re-evaluates the pipeline on completed bars only, so it cannot see future data.

    `state` signals depend only on recent bars, so evaluation uses a bounded tail
    (enough for every window to warm up). `event` signals carry state forward and
    are evaluated on the full history.
    """

    def __init__(self, pipeline: Dict[str, Any]) -> None:
        from quanterm.research import blocks
        self.pipeline = blocks.validate(pipeline)
        if blocks.cross_symbols(self.pipeline):
            raise ValueError('cross-instrument pipelines need multi-instrument execution')
        if not self.pipeline.get('signal'):
            raise ValueError('pipeline strategies need a signal')
        self.tail = None if self.pipeline['signal']['mode'] == 'event' else max(300, 4 * blocks.max_window(self.pipeline))
        self.reset()

    def reset(self) -> None:
        self.rows: list[Dict[str, float]] = []
        self.index: list[pd.Timestamp] = []

    def on_bar(self, bar: Bar) -> Optional[Signal]:
        from quanterm.research import blocks
        self.rows.append({'open': bar.open, 'high': bar.high, 'low': bar.low, 'close': bar.close, 'volume': bar.volume})
        self.index.append(pd.Timestamp(bar.available_time))
        rows, index = (self.rows, self.index) if self.tail is None else (self.rows[-self.tail:], self.index[-self.tail:])
        position = blocks.evaluate(self.pipeline, pd.DataFrame(rows, index=index))['position'].iloc[-1]
        if pd.isna(position):
            return None
        return Signal(bar.symbol, bar.available_time, float(position), 'pipeline')
