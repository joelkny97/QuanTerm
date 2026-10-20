"""Trade a registered ML model bar by bar inside the backtester."""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence

import numpy as np

import pandas as pd

from quanterm.core.market import Bar

from .base import BaseStrategy, Signal
from .batch import causal_batch, context_until, frame_of, require_context


class ModelStrategy(BaseStrategy):
    """Long when the model's score clears its threshold, flat otherwise.

    Features are computed from completed bars only, over the full history (as in
    training). Backtests score every bar in one pass after a causality check.
    Cross-instrument features read their other instruments from point-in-time context.
    """

    def __init__(self, model_id: str, threshold: Optional[float] = None) -> None:
        from quanterm.ml.registry import load_artifact
        from quanterm.research import blocks
        bundle = load_artifact(model_id)
        self.estimator, self.meta = bundle['estimator'], bundle['meta']
        self.context: Dict[str, pd.DataFrame] = {}
        self.threshold = self.meta['threshold'] if threshold is None else threshold
        self.reset()

    def reset(self) -> None:
        self.rows: list[Dict[str, float]] = []
        self.index: list[pd.Timestamp] = []

    def required_symbols(self) -> set:
        from quanterm.research import blocks
        return set(blocks.cross_symbols(self.meta['pipeline']))

    def required_company(self) -> dict:
        from quanterm.research import blocks
        return blocks.company_needs(self.meta['pipeline'])

    def set_context(self, frames: Dict[str, pd.DataFrame]) -> None:
        self.context = dict(frames)

    def on_bar(self, bar: Bar) -> Optional[Signal]:
        from quanterm.ml.train import _score, feature_frame
        self.rows.append({'open': bar.open, 'high': bar.high, 'low': bar.low, 'close': bar.close, 'volume': bar.volume})
        self.index.append(pd.Timestamp(bar.available_time))
        require_context(self.context, self.required_symbols())
        frame = pd.DataFrame(self.rows, index=self.index)
        latest = feature_frame(self.meta['pipeline'], self.meta['features'], frame, context_until(self.context, end=self.index[-1])).iloc[[-1]]
        if latest.isna().any(axis=None):
            return None
        score = float(_score(self.estimator, self.meta['task'], latest.to_numpy())[0])
        return Signal(bar.symbol, bar.available_time, 1.0 if self._long(score) else 0.0, f'model score {score:.3f}')

    def _long(self, score: float) -> bool:
        return score >= self.threshold if self.meta['task'] == 'classification' else score > self.threshold

    def _scores(self, frame: pd.DataFrame) -> np.ndarray:
        from quanterm.ml.train import _score, feature_frame
        features = feature_frame(self.meta['pipeline'], self.meta['features'], frame, context_until(self.context, rows=len(frame)))
        ready = ~features.isna().any(axis=1).to_numpy()
        scores = np.full(len(frame), np.nan)
        if ready.any():
            scores[ready] = _score(self.estimator, self.meta['task'], features.to_numpy()[ready])
        return scores

    def precompute(self, bars: Sequence[Bar]) -> Optional[List[Optional[Signal]]]:
        require_context(self.context, self.required_symbols())
        frame = frame_of(bars)
        scores = causal_batch(lambda end: self._scores(frame.iloc[:end]), len(bars))
        if scores is None:
            return None
        return [None if not np.isfinite(score) else Signal(bar.symbol, bar.available_time, 1.0 if self._long(score) else 0.0, f'model score {score:.3f}')
                for bar, score in zip(bars, scores)]
