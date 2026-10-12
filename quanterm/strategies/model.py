"""Trade a registered ML model bar by bar inside the backtester."""
from __future__ import annotations

from typing import Any, Dict, Optional

import pandas as pd

from quanterm.core.market import Bar

from .base import BaseStrategy, Signal


class ModelStrategy(BaseStrategy):
    """Long when the model's score clears its threshold, flat otherwise.

    Features are recomputed from completed bars only; the tail covers every
    feature window. Models with cross-instrument features need multi-instrument execution.
    """

    def __init__(self, model_id: str, threshold: Optional[float] = None) -> None:
        from quanterm.ml.registry import load_artifact
        from quanterm.research import blocks
        bundle = load_artifact(model_id)
        self.estimator, self.meta = bundle['estimator'], bundle['meta']
        if blocks.cross_symbols(self.meta['pipeline']):
            raise ValueError('models with cross-instrument or external features need multi-instrument execution')
        self.threshold = self.meta['threshold'] if threshold is None else threshold
        self.tail = max(300, 4 * blocks.max_window(self.meta['pipeline']))
        self.reset()

    def reset(self) -> None:
        self.rows: list[Dict[str, float]] = []
        self.index: list[pd.Timestamp] = []

    def on_bar(self, bar: Bar) -> Optional[Signal]:
        from quanterm.ml.train import _score, feature_frame
        self.rows.append({'open': bar.open, 'high': bar.high, 'low': bar.low, 'close': bar.close, 'volume': bar.volume})
        self.index.append(pd.Timestamp(bar.available_time))
        frame = pd.DataFrame(self.rows[-self.tail:], index=self.index[-self.tail:])
        latest = feature_frame(self.meta['pipeline'], self.meta['features'], frame, {}).iloc[[-1]]
        if latest.isna().any(axis=None):
            return None
        score = float(_score(self.estimator, self.meta['task'], latest.to_numpy())[0])
        long = score >= self.threshold if self.meta['task'] == 'classification' else score > self.threshold
        return Signal(bar.symbol, bar.available_time, 1.0 if long else 0.0, f'model score {score:.3f}')
