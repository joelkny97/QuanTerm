"""What each position change was worth: forward returns after every entry, exit and flip.

For a change decided at the close of bar t (and filled at the next open), the
forward return over h bars is close[t+h] / close[t] − 1, signed by the direction
of the new position (long +1, short −1). For an exit to flat it is signed by the
position that was closed, so a positive value means the exit avoided a loss. The
unconditional baseline over the same horizon gives the comparison.
"""
from __future__ import annotations

from typing import Any, Dict, List, Sequence

import numpy as np

HORIZONS = (1, 5, 10, 20)


def _sign(weight: float) -> int:
    return 0 if abs(weight) < 1e-12 else (1 if weight > 0 else -1)


def kind_of(previous: float, weight: float) -> str:
    before, after = _sign(previous), _sign(weight)
    if before == after:
        return 'resize'
    if before == 0:
        return 'enter long' if after > 0 else 'enter short'
    if after == 0:
        return 'exit long' if before > 0 else 'cover short'
    return 'flip to long' if after > 0 else 'flip to short'


def analyze(closes: Sequence[float], times: Sequence[str], targets: Sequence[float], *, horizons: Sequence[int] = HORIZONS) -> Dict[str, Any]:
    """``targets[i]`` is the target weight decided at bar i (carry the previous one forward when a bar has no signal)."""
    close = np.asarray(closes, dtype=float)
    n = len(close)
    events: List[Dict[str, Any]] = []
    previous = 0.0
    for index, weight in enumerate(targets):
        if weight is None or not np.isfinite(weight) or abs(weight - previous) < 1e-12:
            continue
        kind = kind_of(previous, weight)
        direction = _sign(weight) if _sign(weight) != 0 else -_sign(previous)
        forward = {}
        for h in horizons:
            forward[str(h)] = float(direction * (close[index + h] / close[index] - 1)) if index + h < n else None
        events.append({'time': times[index], 'from': previous, 'to': float(weight), 'kind': kind, 'price': float(close[index]), 'forward': forward})
        previous = float(weight)
    baseline = {str(h): float(np.mean(close[h:] / close[:-h] - 1)) if n > h else None for h in horizons}
    summary = []
    for kind in sorted({event['kind'] for event in events}):
        chosen = [event for event in events if event['kind'] == kind]
        direction = -1 if kind in ('enter short', 'flip to short', 'exit long') else 1
        row: Dict[str, Any] = {'kind': kind, 'count': len(chosen),
                               'baseline': {key: None if value is None else direction * value for key, value in baseline.items()}}
        for h in horizons:
            values = np.array([event['forward'][str(h)] for event in chosen if event['forward'][str(h)] is not None])
            row[str(h)] = {'mean': float(values.mean()) if values.size else None, 'hit_rate': float((values > 0).mean()) if values.size else None, 'n': int(values.size)}
        summary.append(row)
    return {'horizons': list(horizons), 'events': events, 'summary': summary, 'baseline': baseline}
