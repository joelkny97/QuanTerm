"""Numerical kernels with optional C++ acceleration.

Every kernel has a vectorized NumPy reference implementation. When the compiled
`quanterm.native._core` extension is importable (see native/README.md), the
faster version is used; both must produce identical results.
"""
from __future__ import annotations

import os

import numpy as np

try:  # pragma: no cover - depends on a local build
    if os.environ.get('QUANTERM_DISABLE_NATIVE'):
        raise ImportError('native kernels disabled')
    from . import _core  # type: ignore[attr-defined]
except ImportError:
    _core = None

BACKEND = 'cpp' if _core is not None else 'numpy'


def block_bootstrap_indices_numpy(n: int, paths: int, horizon: int, block: int, seed: int) -> np.ndarray:
    """Stationary bootstrap (Politis–Romano): restart a block with probability 1/block each step."""
    rng = np.random.default_rng(seed)
    restart = rng.random((paths, horizon)) < 1.0 / block
    restart[:, 0] = True
    starts = rng.integers(0, n, size=(paths, horizon))
    columns = np.broadcast_to(np.arange(horizon), (paths, horizon))
    last = np.maximum.accumulate(np.where(restart, columns, 0), axis=1)
    base = np.take_along_axis(starts, last, axis=1)
    return (base + (columns - last)) % n


def path_max_drawdowns_numpy(returns: np.ndarray) -> np.ndarray:
    equity = np.cumprod(1 + returns, axis=1)
    peak = np.maximum(np.maximum.accumulate(equity, axis=1), 1.0)
    return (1 - equity / peak).max(axis=1)


def event_positions_numpy(entry: np.ndarray, exit_: np.ndarray) -> np.ndarray:
    """Enter on entry, hold until exit (exit checked first when holding)."""
    out, held = np.empty(len(entry)), 0.0
    for i in range(len(entry)):
        if held and exit_[i]:
            held = 0.0
        elif not held and entry[i]:
            held = 1.0
        out[i] = held
    return out


def rolling_rank_numpy(values: np.ndarray, window: int) -> np.ndarray:
    """Share of the trailing window (including now) at or below the current value; NaN until warm."""
    out = np.full(len(values), np.nan)
    if len(values) < window:
        return out
    view = np.lib.stride_tricks.sliding_window_view(values, window)
    ranks = (view <= view[:, -1:]).mean(axis=1)
    ranks[np.isnan(view).any(axis=1)] = np.nan
    out[window - 1:] = ranks
    return out


def block_bootstrap_indices(n: int, paths: int, horizon: int, block: int, seed: int) -> np.ndarray:
    return block_bootstrap_indices_numpy(n, paths, horizon, block, seed)


def path_max_drawdowns(returns: np.ndarray) -> np.ndarray:
    if _core is not None:
        return np.asarray(_core.path_max_drawdowns(np.ascontiguousarray(returns, dtype=np.float64)))
    return path_max_drawdowns_numpy(returns)


def event_positions(entry: np.ndarray, exit_: np.ndarray) -> np.ndarray:
    if _core is not None:
        return np.asarray(_core.event_positions(np.ascontiguousarray(entry, dtype=np.bool_), np.ascontiguousarray(exit_, dtype=np.bool_)))
    return event_positions_numpy(entry, exit_)


def rolling_rank(values: np.ndarray, window: int) -> np.ndarray:
    if _core is not None:
        return np.asarray(_core.rolling_rank(np.ascontiguousarray(values, dtype=np.float64), int(window)))
    return rolling_rank_numpy(values, window)
