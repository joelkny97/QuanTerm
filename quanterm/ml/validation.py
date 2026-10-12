"""Time-series cross-validation without label leakage.

A label at bar t depends on bars up to t+horizon. Training rows whose label
window overlaps a test fold are purged, and an embargo after each test fold
drops rows that could still share information with it.
"""
from __future__ import annotations

from typing import Any, Dict, Iterator, Tuple

import numpy as np

SCHEMES = ('walk_forward', 'purged_kfold')


def validate(spec: Any, horizon: int) -> Dict[str, Any]:
    spec = spec or {}
    if not isinstance(spec, dict) or spec.get('scheme', 'walk_forward') not in SCHEMES:
        raise ValueError(f'validation scheme must be one of {", ".join(SCHEMES)}')
    splits = spec.get('splits', 5)
    if type(splits) is not int or not 2 <= splits <= 20:
        raise ValueError('use 2–20 validation splits')
    embargo = spec.get('embargo', horizon)
    if type(embargo) is not int or not 0 <= embargo <= 250:
        raise ValueError('embargo must be 0–250 bars')
    return {'scheme': spec.get('scheme', 'walk_forward'), 'splits': splits, 'embargo': max(embargo, horizon)}


def splits(n: int, spec: Dict[str, Any], horizon: int, min_train: int = 60) -> Iterator[Tuple[np.ndarray, np.ndarray]]:
    """Yield (train, test) index arrays over n time-ordered samples."""
    k, embargo = spec['splits'], spec['embargo']
    if spec['scheme'] == 'walk_forward':
        # Expanding window: test folds are the last k chunks; training ends `horizon` bars before each test fold.
        size = (n - min_train) // k
        if size < 5:
            raise ValueError('not enough labeled rows for this many walk-forward splits; widen the date range')
        for fold in range(k):
            start = min_train + fold * size
            stop = n if fold == k - 1 else start + size
            train = np.arange(0, max(start - horizon, 0))
            if len(train) >= 20:
                yield train, np.arange(start, stop)
        return
    edges = np.linspace(0, n, k + 1, dtype=int)
    for fold in range(k):
        start, stop = edges[fold], edges[fold + 1]
        index = np.arange(n)
        # Purge labels that look into the test window, and embargo after it.
        keep = (index + horizon < start) | (index >= stop + embargo)
        train = index[keep]
        if len(train) >= 20 and stop > start:
            yield train, np.arange(start, stop)
