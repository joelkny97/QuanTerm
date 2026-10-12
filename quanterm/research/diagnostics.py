"""Signal diagnostics shared by every research mode (rules, ML, custom).

Positions decided on bar t's close earn bar t+1's return. This is a fast
close-to-close research view, not the execution-accurate backtester, which fills
at the next open with costs.
"""
from __future__ import annotations

import math
from typing import Any, Dict, Optional, Sequence

import numpy as np
import pandas as pd

HORIZONS = (1, 5, 20)
DECAY = tuple(range(1, 21))


def clean(value: Any) -> Any:
    """JSON-safe numbers: NaN/inf → None, numpy scalars → Python."""
    if isinstance(value, (float, np.floating)):
        return None if not math.isfinite(float(value)) else float(value)
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.bool_,)):
        return bool(value)
    return value


def _series(values: pd.Series, digits: int = 6) -> list:
    return [None if pd.isna(v) else round(float(v), digits) for v in values.to_numpy(dtype=float)]


def diagnose(close: pd.Series, position: pd.Series, score: Optional[pd.Series] = None, *, periods_per_year: int = 252,
             horizons: Sequence[int] = HORIZONS) -> Dict[str, Any]:
    close = close.astype(float)
    held = position.fillna(0.0).astype(float)
    returns = close.pct_change(fill_method=None)
    strategy = (held.shift(1) * returns).fillna(0.0)
    entries = (held.diff().fillna(held) > 0)
    forward = {h: close.shift(-h) / close - 1 for h in sorted(set(horizons) | set(DECAY))}

    def stats(h: int) -> Dict[str, Any]:
        after = forward[h][entries].dropna()
        everything = forward[h].dropna()
        return {'horizon': h, 'signals': int(after.size), 'hit_rate': clean(float((after > 0).mean())) if after.size else None,
                'mean_return': clean(after.mean()) if after.size else None, 'baseline_return': clean(everything.mean()) if everything.size else None}

    equity = (1 + strategy).cumprod()
    benchmark = (1 + returns.fillna(0.0)).cumprod()
    drawdown = 1 - equity / equity.cummax()
    volatility = strategy.std(ddof=1)
    result: Dict[str, Any] = {
        'bars': int(close.notna().sum()),
        'signals': int(entries.sum()),
        'exposure': clean(held.mean()),
        'turnover': clean(held.diff().abs().mean()),
        'total_return': clean(equity.iloc[-1] - 1),
        'benchmark_return': clean(benchmark.iloc[-1] - 1),
        'sharpe': clean(strategy.mean() / volatility * math.sqrt(periods_per_year)) if volatility and volatility > 0 else None,
        'max_drawdown': clean(drawdown.max()),
        'horizons': [stats(h) for h in horizons],
        'decay': [clean(forward[h][entries].mean()) if entries.any() else None for h in DECAY],
        'ic': None, 'rank_ic': None,
        'curves': {'equity': _series(equity), 'benchmark': _series(benchmark), 'drawdown': _series(drawdown)},
    }
    if score is not None:
        frame = pd.concat({'score': score.astype(float), 'forward': forward[1]}, axis=1).dropna()
        if len(frame) > 10 and frame['score'].std() > 0 and frame['forward'].std() > 0:
            result['ic'] = clean(frame['score'].corr(frame['forward']))
            result['rank_ic'] = clean(frame['score'].rank().corr(frame['forward'].rank()))
    histogram = forward[horizons[0]][entries].dropna() if entries.any() else pd.Series(dtype=float)
    if histogram.size:
        counts, edges = np.histogram(histogram, bins=min(20, max(5, histogram.size // 3)))
        result['histogram'] = {'counts': counts.tolist(), 'edges': [round(float(e), 6) for e in edges]}
    return result


def correlation(closes: pd.DataFrame) -> Dict[str, Any]:
    returns = closes.pct_change(fill_method=None).dropna()
    matrix = returns.corr() if len(returns) > 2 else pd.DataFrame(np.nan, index=closes.columns, columns=closes.columns)
    return {'symbols': list(matrix.columns), 'matrix': [[clean(v) for v in row] for row in matrix.to_numpy()], 'observations': int(len(returns))}
