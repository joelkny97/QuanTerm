"""Supervised labels built from future prices. The label at bar t uses bars t+1 … t+horizon only."""
from __future__ import annotations

from typing import Any, Dict

import numpy as np
import pandas as pd

LABELS = {
    'direction': {'task': 'classification', 'label': 'Up move over the horizon', 'params': ['horizon', 'threshold']},
    'forward_return': {'task': 'regression', 'label': 'Forward return over the horizon', 'params': ['horizon']},
    'triple_barrier': {'task': 'classification', 'label': 'Profit target hit before stop (triple barrier)', 'params': ['horizon', 'profit', 'stop', 'vol_window']},
}


def validate(spec: Any) -> Dict[str, Any]:
    if not isinstance(spec, dict) or spec.get('type') not in LABELS:
        raise ValueError(f'label type must be one of {", ".join(LABELS)}')
    horizon = spec.get('horizon', 5)
    if type(horizon) is not int or not 1 <= horizon <= 120:
        raise ValueError('label horizon must be 1–120 bars')
    out = {'type': spec['type'], 'horizon': horizon}
    if spec['type'] == 'direction':
        threshold = spec.get('threshold', 0.0)
        if not isinstance(threshold, (int, float)) or not -0.5 < threshold < 0.5:
            raise ValueError('direction threshold must be a return between -0.5 and 0.5')
        out['threshold'] = float(threshold)
    if spec['type'] == 'triple_barrier':
        for name, default in (('profit', 2.0), ('stop', 1.0)):
            value = spec.get(name, default)
            if not isinstance(value, (int, float)) or not 0.1 <= value <= 10:
                raise ValueError(f'{name} must be 0.1–10 volatility multiples')
            out[name] = float(value)
        window = spec.get('vol_window', 20)
        if type(window) is not int or not 5 <= window <= 250:
            raise ValueError('vol_window must be 5–250 bars')
        out['vol_window'] = window
    return out


def task(spec: Dict[str, Any]) -> str:
    return LABELS[spec['type']]['task']


def build(close: pd.Series, spec: Dict[str, Any]) -> pd.Series:
    """Label per bar; NaN where the horizon extends past the data."""
    close = close.astype(float)
    h = spec['horizon']
    forward = close.shift(-h) / close - 1
    if spec['type'] == 'forward_return':
        return forward
    if spec['type'] == 'direction':
        return (forward > spec['threshold']).astype(float).where(forward.notna())
    # Triple barrier: +1 when the upper barrier is touched first within the horizon, else 0.
    vol = close.pct_change(fill_method=None).rolling(spec['vol_window']).std()
    values, out = close.to_numpy(), np.full(len(close), np.nan)
    sigma = vol.to_numpy()
    for t in range(len(values) - h):
        if not np.isfinite(sigma[t]) or sigma[t] <= 0:
            continue
        path = values[t + 1:t + h + 1] / values[t] - 1
        up = np.nonzero(path >= spec['profit'] * sigma[t])[0]
        down = np.nonzero(path <= -spec['stop'] * sigma[t])[0]
        out[t] = 1.0 if up.size and (not down.size or up[0] < down[0]) else 0.0
    return pd.Series(out, index=close.index)
