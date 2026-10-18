"""Event study: average (abnormal) returns around a set of event sessions.

Offset 0 is the reaction session (the first close that could reflect the event).
Cumulative abnormal returns (CAR) are anchored at offset −1, so CAR(−1) = 0 and
CAR(k) for k ≥ 0 is the move from the close before the event through offset k.
"""
from __future__ import annotations

import math
from typing import Any, Dict, Iterable, Optional, Tuple

import numpy as np
import pandas as pd


def event_study(close: pd.Series, sessions: Iterable[str], *, benchmark: Optional[pd.Series] = None,
                window: Tuple[int, int] = (-5, 20)) -> Dict[str, Any]:
    """``close``: total-return closes indexed by session (UTC dates). ``benchmark``: same for a market index."""
    before, after = window
    if not (-60 <= before <= -1 and 1 <= after <= 120):
        raise ValueError('window must start between −60 and −1 and end between 1 and 120 sessions')
    close = close.dropna().astype(float).sort_index()
    returns = close.pct_change()
    if benchmark is not None:
        market = benchmark.dropna().astype(float).sort_index().reindex(close.index).ffill().pct_change()
        returns = returns - market
    values, index = returns.to_numpy(), close.index
    offsets = list(range(before, after + 1))
    paths, used, skipped = [], [], []
    for session in sorted(set(sessions)):
        position = int(index.searchsorted(pd.Timestamp(session, tz=index.tz)))
        if position + before < 1 or position + after >= len(index):
            skipped.append(session)
            continue
        window_returns = np.nan_to_num(values[position + before: position + after + 1])
        cumulative = np.cumsum(window_returns)
        anchor = cumulative[-before - 1] if -before - 1 >= 0 else 0.0
        paths.append(cumulative - anchor)
        used.append({'session': session, 'reaction_session': index[position].date().isoformat(),
                     'day0': float(window_returns[-before]), 'car_end': float(cumulative[-1] - anchor)})
    if not paths:
        return {'offsets': offsets, 'count': 0, 'skipped': skipped, 'abnormal': benchmark is not None, 'events': []}
    matrix = np.vstack(paths)
    n = matrix.shape[0]
    mean, std = matrix.mean(axis=0), matrix.std(axis=0, ddof=1) if n > 1 else np.zeros(matrix.shape[1])
    day0 = matrix[:, -before]
    day0_t = float(day0.mean() / (day0.std(ddof=1) / math.sqrt(n))) if n > 2 and day0.std(ddof=1) > 0 else None
    return {
        'offsets': offsets, 'count': n, 'abnormal': benchmark is not None,
        'mean_car': [round(float(x), 6) for x in mean],
        'median_car': [round(float(x), 6) for x in np.median(matrix, axis=0)],
        'ci95': [[round(float(m - 1.96 * s / math.sqrt(n)), 6), round(float(m + 1.96 * s / math.sqrt(n)), 6)] for m, s in zip(mean, std)],
        'day0_mean': float(day0.mean()), 'day0_abs_mean': float(np.abs(day0).mean()), 'day0_t': day0_t,
        'post_drift': float(mean[-1] - mean[-before]), 'positive_share': float((matrix[:, -1] > 0).mean()),
        'events': used, 'skipped': skipped,
    }
