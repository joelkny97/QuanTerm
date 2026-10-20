"""Exposure ("greeks") of a stock strategy over time.

For stock positions delta is the position itself, so a strategy's risk profile is its
net exposure (signed position value / equity), gross exposure, its dollar delta today,
and its beta to the market or the traded instrument (beta-adjusted delta = beta × dollar delta).
"""
from __future__ import annotations

from typing import Any, Dict, Optional, Sequence

import numpy as np


def exposure(net: Sequence[float], gross: Sequence[float], equity: Sequence[float], strategy_returns: Sequence[float],
             reference_returns: Sequence[float], *, dollar_delta: float, reference: str) -> Dict[str, Any]:
    net_arr, gross_arr = np.asarray(net, dtype=float), np.asarray(gross, dtype=float)
    ours, theirs = np.asarray(strategy_returns, dtype=float), np.asarray(reference_returns, dtype=float)
    valid = np.isfinite(ours) & np.isfinite(theirs)
    beta: Optional[float] = None
    if valid.sum() > 20 and np.var(theirs[valid]) > 0:
        beta = float(np.cov(ours[valid], theirs[valid])[0, 1] / np.var(theirs[valid], ddof=1))
    def stat(values: np.ndarray, fn) -> Optional[float]:
        values = values[np.isfinite(values)]
        return float(fn(values)) if values.size else None
    return {
        'reference': reference,
        'average_net': stat(net_arr, np.mean), 'average_gross': stat(gross_arr, np.mean),
        'max_gross': stat(gross_arr, np.max), 'current_net': float(net_arr[-1]) if net_arr.size and np.isfinite(net_arr[-1]) else None,
        'time_long': stat(net_arr, lambda v: (v > 1e-9).mean()), 'time_short': stat(net_arr, lambda v: (v < -1e-9).mean()),
        'dollar_delta': float(dollar_delta), 'beta': beta, 'beta_adjusted_delta': float(dollar_delta * beta) if beta is not None else None,
        'net_series': [round(float(v), 6) if np.isfinite(v) else None for v in net_arr],
    }


def returns_of(values: Sequence[Optional[float]]) -> np.ndarray:
    series = np.array([np.nan if v is None else float(v) for v in values], dtype=float)
    out = np.full(series.size, np.nan)
    if series.size > 1:
        out[1:] = series[1:] / series[:-1] - 1
    return out
