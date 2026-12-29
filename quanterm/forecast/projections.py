"""Monte Carlo projections of a strategy's future returns from its realized daily returns.

Methods: i.i.d. bootstrap, stationary-block bootstrap (keeps volatility clustering
and autocorrelation over the block length), a fitted Student-t and geometric Brownian
motion (lognormal growth with the sample's log drift and volatility). Projections
assume the future resembles the sample; they are not predictions.
"""
from __future__ import annotations

import math
from typing import Any, Dict, Optional

import numpy as np

from quanterm.research.diagnostics import clean

METHODS = ('bootstrap', 'block_bootstrap', 'student_t', 'gbm')
PERCENTILES = (5, 25, 50, 75, 95)
MAX_CELLS = 5_000_000  # paths × horizon


def validate(spec: Any) -> Dict[str, Any]:
    if not isinstance(spec, dict):
        raise ValueError('expected projection settings')
    method = spec.get('method', 'block_bootstrap')
    if method not in METHODS:
        raise ValueError(f'method must be one of {", ".join(METHODS)}')
    horizon, paths, block = spec.get('horizon', 252), spec.get('paths', 2000), spec.get('block', 10)
    for name, value, low, high in (('horizon', horizon, 5, 2520), ('paths', paths, 100, 20000), ('block', block, 1, 120)):
        if type(value) is not int or not low <= value <= high:
            raise ValueError(f'{name} must be an integer from {low} to {high}')
    if paths * horizon > MAX_CELLS:
        raise ValueError('reduce paths × horizon to at most 5 million simulated days')
    drawdown = spec.get('drawdown_threshold', 0.2)
    if not isinstance(drawdown, (int, float)) or not 0 < drawdown < 1:
        raise ValueError('drawdown_threshold must be between 0 and 1')
    seed = spec.get('seed', 7)
    if type(seed) is not int:
        raise ValueError('seed must be an integer')
    return {'method': method, 'horizon': horizon, 'paths': paths, 'block': block, 'drawdown_threshold': float(drawdown), 'seed': seed}


def simulate(returns: np.ndarray, spec: Dict[str, Any]) -> np.ndarray:
    """Simulated daily returns, shape (paths, horizon)."""
    rng = np.random.default_rng(spec['seed'])
    n, paths, horizon = len(returns), spec['paths'], spec['horizon']
    if spec['method'] == 'bootstrap':
        return returns[rng.integers(0, n, size=(paths, horizon))]
    if spec['method'] == 'gbm':
        logs = np.log1p(np.clip(returns, -0.99, None))
        return np.expm1(rng.normal(logs.mean(), logs.std(ddof=1), size=(paths, horizon)))
    if spec['method'] == 'student_t':
        from scipy import stats
        df, loc, scale = stats.t.fit(returns)
        df = max(df, 2.1)
        return np.clip(stats.t.rvs(df, loc=loc, scale=scale, size=(paths, horizon), random_state=rng), -0.99, None)
    # Stationary bootstrap: blocks with geometric lengths (mean = block), wrapping around the sample.
    from quanterm.native import block_bootstrap_indices
    return returns[block_bootstrap_indices(n, paths, horizon, spec['block'], spec['seed'])]


def max_drawdowns(paths: np.ndarray) -> np.ndarray:
    from quanterm.native import path_max_drawdowns
    return path_max_drawdowns(paths)


def project(returns: Any, spec: Dict[str, Any], *, start_equity: float = 1.0, periods_per_year: int = 252) -> Dict[str, Any]:
    sample = np.asarray(returns, dtype=float)
    sample = sample[np.isfinite(sample)]
    if sample.size < 30:
        raise ValueError('need at least 30 daily returns to project; run a longer backtest')
    simulated = simulate(sample, spec)
    equity = start_equity * np.cumprod(1 + simulated, axis=1)
    final = equity[:, -1] / start_equity - 1
    drawdowns = max_drawdowns(simulated)
    fan = {str(p): [clean(v) for v in np.percentile(equity, p, axis=0)] for p in PERCENTILES}
    var95, var99 = np.percentile(final, 5), np.percentile(final, 1)
    counts, edges = np.histogram(final, bins=40)
    dd_counts, dd_edges = np.histogram(drawdowns, bins=30)
    annual = sample.mean() * periods_per_year
    vol = sample.std(ddof=1) * math.sqrt(periods_per_year)
    return {
        'method': spec['method'], 'horizon': spec['horizon'], 'paths': spec['paths'], 'sample_days': int(sample.size),
        'sample': {'annual_return': clean(annual), 'annual_volatility': clean(vol), 'sharpe': clean(annual / vol) if vol > 0 else None,
                   'skew': clean(float(((sample - sample.mean()) ** 3).mean() / sample.std() ** 3)), 'worst_day': clean(sample.min()), 'best_day': clean(sample.max())},
        'fan': fan,
        'final': {'median': clean(np.median(final)), 'mean': clean(final.mean()), 'p_loss': clean((final < 0).mean()),
                  'var95': clean(var95), 'cvar95': clean(final[final <= var95].mean()), 'var99': clean(var99), 'cvar99': clean(final[final <= var99].mean()),
                  'histogram': {'counts': counts.tolist(), 'edges': [clean(e) for e in edges]}},
        'drawdown': {'median': clean(np.median(drawdowns)), 'p95': clean(np.percentile(drawdowns, 95)),
                     'p_exceed': clean((drawdowns >= spec['drawdown_threshold']).mean()), 'threshold': spec['drawdown_threshold'],
                     'histogram': {'counts': dd_counts.tolist(), 'edges': [clean(e) for e in dd_edges]}},
        'sample_paths': [[clean(v) for v in equity[i]] for i in range(min(20, spec['paths']))],
        'assumptions': ['Future daily returns are resampled from (or fitted to) the realized sample; regime changes, costs and capacity are not modeled.',
                        'Block bootstrap keeps short-term dependence up to the mean block length; i.i.d. bootstrap, Student-t and GBM do not, and GBM has thin (normal) tails.'],
    }


def returns_from_equity(equity: Any) -> np.ndarray:
    values = np.asarray([v for v in equity if v is not None], dtype=float)
    if values.size < 2:
        raise ValueError('the run has no equity curve to project')
    return values[1:] / values[:-1] - 1
