"""Run a research-lab pipeline bar by bar inside the backtester."""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence

import pandas as pd

from quanterm.core.market import Bar

from .base import BaseStrategy, Signal
from .batch import causal_batch, frame_of, signals_from


class PipelineStrategy(BaseStrategy):
    """Evaluates the pipeline on completed bars only, so it cannot see future data.

    Live use re-evaluates the full history on each bar. Backtests evaluate the
    whole feed once (``precompute``) after checking that prefixes agree, which
    gives the same signals as the research lab.
    """

    def __init__(self, pipeline: Dict[str, Any]) -> None:
        from quanterm.research import blocks
        self.pipeline = blocks.validate(pipeline)
        if blocks.cross_symbols(self.pipeline):
            raise ValueError('cross-instrument pipelines need multi-instrument execution')
        if not self.pipeline.get('signal'):
            raise ValueError('pipeline strategies need a signal')
        self.reset()

    def reset(self) -> None:
        self.rows: list[Dict[str, float]] = []
        self.index: list[pd.Timestamp] = []

    def on_bar(self, bar: Bar) -> Optional[Signal]:
        from quanterm.research import blocks
        self.rows.append({'open': bar.open, 'high': bar.high, 'low': bar.low, 'close': bar.close, 'volume': bar.volume})
        self.index.append(pd.Timestamp(bar.available_time))
        position = blocks.evaluate(self.pipeline, pd.DataFrame(self.rows, index=self.index))['position'].iloc[-1]
        if pd.isna(position):
            return None
        return Signal(bar.symbol, bar.available_time, float(position), 'pipeline')

    def precompute(self, bars: Sequence[Bar]) -> Optional[List[Optional[Signal]]]:
        from quanterm.research import blocks
        frame = frame_of(bars)
        positions = causal_batch(lambda end: blocks.evaluate(self.pipeline, frame.iloc[:end])['position'].to_numpy(dtype=float), len(bars))
        return None if positions is None else signals_from(bars, positions, 'pipeline', lowest=-1.0)
