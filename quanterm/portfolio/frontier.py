"""Mean-variance frontier optimizer: random portfolios, the efficient frontier and an honest holdout.

Given daily total-return closes for a universe, ``frontier`` estimates annualized expected returns
and covariance on the *estimation window* (the first ``1 - holdout_fraction`` of the common
sessions). Under a fully invested budget and per-asset bounds it then:

- draws **random portfolios** (the classic Monte Carlo cloud) and scores each one's expected
  return, volatility and Sharpe ratio;
- solves the **minimum-variance** portfolio, the **efficient frontier** (minimum variance for each
  target return up to the highest return the bounds allow) and the **maximum-Sharpe** (tangency)
  portfolio with SLSQP. The optimizer's Sharpe is never below the best random draw's;
- scores the minimum-variance, maximum-Sharpe, equal-weight and (optionally) the user's current
  portfolio on the **held-out** sessions the estimates never saw.

Estimation error is the main risk of mean-variance optimization, so the defaults are robust rather
than textbook: expected returns are James-Stein shrunk toward their cross-sectional mean and the
covariance is Ledoit-Wolf shrunk toward a scaled identity. In-sample frontiers always look better
than they trade; read the holdout columns.

Deterministic: fixed random seed, fixed SLSQP starts. Holdout weights are constant-mix (rebalanced
daily); the portfolio backtest gives a walk-forward test with schedules and costs.
"""
from __future__ import annotations

import math
from datetime import date, timedelta
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

Progress = Callable[[float, str], None]
Fetch = Callable[[str, str, str], Mapping[str, Any]]

PERIODS = 252
MAX_UNIVERSE = 30
MIN_SESSIONS = 126          # estimation window: about six months of common sessions at the least
MAX_LAG_SESSIONS = 2        # fetched history further behind than this is refetched
PLOTTED_RANDOM = 4000       # random portfolios returned for the chart (all are scored)
RETURN_ESTIMATORS = ('shrunk', 'historical')
COVARIANCE_ESTIMATORS = ('ledoit_wolf', 'sample')
_TOL = 1e-10


# Validation ------------------------------------------------------------------------------------
def _number(payload: Mapping[str, Any], key: str, default: float, low: float, high: float) -> float:
    value = payload.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not low <= value <= high:
        raise ValueError(f'{key} must be between {low:g} and {high:g}')
    return float(value)


def _integer(payload: Mapping[str, Any], key: str, default: int, low: int, high: int) -> int:
    value = payload.get(key, default)
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f'{key} must be a whole number from {low} to {high}')
    return value


def _instruments(raw: Any) -> List[Dict[str, str]]:
    from quanterm.core.instruments import validate_symbol
    if not isinstance(raw, list) or not 2 <= len(raw) <= MAX_UNIVERSE:
        raise ValueError(f'choose 2–{MAX_UNIVERSE} instruments')
    out, seen = [], set()
    for item in raw:
        item = {'symbol': item} if isinstance(item, str) else item
        if not isinstance(item, dict) or set(item) - {'symbol', 'dataset_id'}:
            raise ValueError('instruments are symbols or {symbol, dataset_id} objects')
        symbol = validate_symbol(item.get('symbol'))
        if symbol in seen:
            raise ValueError(f'{symbol} is listed twice')
        seen.add(symbol)
        dataset = item.get('dataset_id')
        if dataset is not None and (not isinstance(dataset, str) or len(dataset) != 32):
            raise ValueError('dataset_id must be a saved dataset ID')
        out.append({'symbol': symbol, **({'dataset_id': dataset} if dataset else {})})
    return out


def _current_weights(raw: Any, symbols: Sequence[str]) -> Optional[Dict[str, float]]:
    if raw is None:
        return None
    if not isinstance(raw, dict) or not raw:
        raise ValueError('current_weights must map symbols to weights')
    unknown = set(raw) - set(symbols)
    if unknown:
        raise ValueError(f'current_weights has symbols outside the universe: {", ".join(sorted(unknown))}')
    values = {}
    for symbol, weight in raw.items():
        if isinstance(weight, bool) or not isinstance(weight, (int, float)) or not math.isfinite(weight) or abs(weight) > 5:
            raise ValueError(f'current weight for {symbol} must be a number between -5 and 5')
        values[symbol] = float(weight)
    total = sum(values.values())
    if abs(total) < 1e-6:
        raise ValueError('current_weights must not sum to zero')
    return {symbol: values.get(symbol, 0.0) / total for symbol in symbols}


def validate(payload: Any) -> Dict[str, Any]:
    from quanterm.core.instruments import lookup
    if not isinstance(payload, dict):
        raise ValueError('expected a JSON object')
    known = {'instruments', 'start', 'end', 'returns', 'covariance', 'allow_short', 'min_weight', 'max_weight', 'risk_free',
             'points', 'holdout_fraction', 'simulations', 'seed', 'current_weights', 'allow_stale_data'}
    unknown = set(payload) - known
    if unknown:
        raise ValueError(f'unknown fields: {", ".join(sorted(unknown))}')
    instruments = _instruments(payload.get('instruments'))
    symbols = [item['symbol'] for item in instruments]
    zones = {lookup(symbol).timezone for symbol in symbols}
    if len(zones) > 1:
        raise ValueError(f'mixing exchange time zones ({", ".join(sorted(zones))}) is not supported; use one market per frontier')
    try:
        end = date.fromisoformat(payload.get('end') or date.today().isoformat())
        start = date.fromisoformat(payload.get('start') or (end - timedelta(days=3 * 365)).isoformat())
    except (TypeError, ValueError) as exc:
        raise ValueError('start and end must be YYYY-MM-DD dates') from exc
    if start >= end:
        raise ValueError('start must be before end')
    returns = payload.get('returns', 'shrunk')
    if returns not in RETURN_ESTIMATORS:
        raise ValueError(f'returns must be one of {", ".join(RETURN_ESTIMATORS)}')
    covariance = payload.get('covariance', 'ledoit_wolf')
    if covariance not in COVARIANCE_ESTIMATORS:
        raise ValueError(f'covariance must be one of {", ".join(COVARIANCE_ESTIMATORS)}')
    for flag in ('allow_short', 'allow_stale_data'):
        if not isinstance(payload.get(flag, False), bool):
            raise ValueError(f'{flag} must be true or false')
    allow_short = payload.get('allow_short', False)
    max_weight = _number(payload, 'max_weight', 1.0, 0.01, 1.0)
    min_weight = _number(payload, 'min_weight', -max_weight if allow_short else 0.0, -1.0 if allow_short else 0.0, max_weight)
    n = len(symbols)
    if n * max_weight < 1 - 1e-9:
        raise ValueError(f'{n} assets at most {max_weight:.0%} each cannot be fully invested; raise max_weight to at least {math.ceil(100 / n)}%')
    if n * min_weight > 1 + 1e-9:
        raise ValueError(f'{n} assets at least {min_weight:.0%} each exceed 100%; lower min_weight')
    return {'instruments': instruments, 'start': start.isoformat(), 'end': end.isoformat(), 'returns': returns, 'covariance': covariance,
            'allow_short': allow_short, 'min_weight': min_weight, 'max_weight': max_weight,
            'risk_free': _number(payload, 'risk_free', 0.0, 0.0, 0.2), 'points': _integer(payload, 'points', 30, 5, 80),
            'holdout_fraction': _number(payload, 'holdout_fraction', 0.25, 0.0, 0.5),
            'simulations': _integer(payload, 'simulations', 5000, 100, 20000), 'seed': _integer(payload, 'seed', 7, 0, 2 ** 31 - 1),
            'current_weights': _current_weights(payload.get('current_weights'), symbols), 'allow_stale_data': payload.get('allow_stale_data', False)}


# Estimation ------------------------------------------------------------------------------------
def ledoit_wolf(returns: np.ndarray) -> Tuple[np.ndarray, float]:
    """Ledoit & Wolf (2004) shrinkage of the sample covariance toward a scaled identity. Returns (covariance, intensity)."""
    x = returns - returns.mean(axis=0)
    t, n = x.shape
    sample = x.T @ x / t
    target = np.trace(sample) / n * np.eye(n)
    d2 = float(np.sum((sample - target) ** 2))
    b2 = float(np.sum((x ** 2).T @ (x ** 2)) / t - np.sum(sample ** 2)) / t  # mean ‖x_t x_tᵀ − S‖² / t, without the T×N×N tensor
    intensity = 0.0 if d2 <= 0 else min(1.0, max(0.0, b2 / d2))
    return intensity * target + (1 - intensity) * sample, intensity


def james_stein(mean: np.ndarray, covariance: np.ndarray, sessions: int) -> Tuple[np.ndarray, float]:
    """Shrink sample means toward their cross-sectional average (Jorion-style). Returns (means, intensity)."""
    n = len(mean)
    gap = mean - mean.mean()
    try:
        distance = float(gap @ np.linalg.solve(covariance, gap))
    except np.linalg.LinAlgError:
        distance = 0.0
    intensity = 1.0 if distance <= 0 else min(1.0, max(0.0, (n - 2) / (sessions * distance)))
    return mean.mean() + (1 - intensity) * gap, intensity


def estimate(returns: pd.DataFrame, *, method_returns: str, method_covariance: str) -> Dict[str, Any]:
    """Annualized expected returns and covariance from daily simple returns."""
    values = returns.to_numpy(dtype=float)
    if method_covariance == 'ledoit_wolf':
        daily_cov, cov_shrink = ledoit_wolf(values)
    else:
        daily_cov, cov_shrink = np.cov(values, rowvar=False, ddof=1), 0.0
    daily_mean, mean_shrink = values.mean(axis=0), 0.0
    if method_returns == 'shrunk':
        daily_mean, mean_shrink = james_stein(daily_mean, daily_cov, len(values))
    return {'mean': daily_mean * PERIODS, 'covariance': daily_cov * PERIODS, 'mean_shrinkage': mean_shrink, 'covariance_shrinkage': cov_shrink}


# Random portfolios -----------------------------------------------------------------------------
def project(weights: np.ndarray, low: float, high: float, iterations: int = 60) -> np.ndarray:
    """Euclidean projection of each row onto {Σw = 1, low ≤ w ≤ high}: w = clip(v − τ, low, high), τ found by bisection."""
    v = np.atleast_2d(np.asarray(weights, dtype=float))
    lo_tau = (v - high).min(axis=1) - 1.0  # every weight at its cap: sum ≥ 1
    hi_tau = (v - low).max(axis=1) + 1.0   # every weight at its floor: sum ≤ 1
    for _ in range(iterations):
        tau = (lo_tau + hi_tau) / 2
        total = np.clip(v - tau[:, None], low, high).sum(axis=1)
        lo_tau, hi_tau = np.where(total > 1, tau, lo_tau), np.where(total > 1, hi_tau, tau)
    return np.clip(v - ((lo_tau + hi_tau) / 2)[:, None], low, high)


def random_weights(n_assets: int, count: int, low: float, high: float, seed: int) -> np.ndarray:
    """Random fully invested portfolios inside the bounds: Dirichlet(1) when long-only, uniform draws with shorts."""
    rng = np.random.default_rng(seed)
    raw = rng.dirichlet(np.ones(n_assets), size=count) if low >= 0 else rng.uniform(low, high, size=(count, n_assets))
    inside = (raw >= low - 1e-12).all(axis=1) & (raw <= high + 1e-12).all(axis=1) & (np.abs(raw.sum(axis=1) - 1) < 1e-9)
    return np.where(inside[:, None], raw, project(raw, low, high))


def score(weights: np.ndarray, mean: np.ndarray, cov: np.ndarray, rf: float) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(expected return, volatility, Sharpe) for each row of ``weights``."""
    ret = weights @ mean
    vol = np.sqrt(np.clip(np.einsum('ij,jk,ik->i', weights, cov, weights), 0, None))
    with np.errstate(divide='ignore', invalid='ignore'):
        sharpe = np.where(vol > 0, (ret - rf) / vol, np.nan)
    return ret, vol, sharpe


# Optimization ----------------------------------------------------------------------------------
def _clean(weights: np.ndarray, low: float, high: float) -> np.ndarray:
    w = np.clip(weights, low, high)
    w[np.abs(w) < 1e-7] = 0.0
    return w / w.sum() if abs(w.sum()) > _TOL else w


def max_return_weights(mean: np.ndarray, low: float, high: float) -> np.ndarray:
    """The highest-return fully invested portfolio under box bounds (an LP, solved greedily)."""
    w = np.full(len(mean), low)
    budget = 1.0 - w.sum()
    for index in np.argsort(-mean):
        add = min(high - low, budget)
        w[index] += add
        budget -= add
        if budget <= _TOL:
            break
    return w


def _solve(objective: Callable[[np.ndarray], float], start: np.ndarray, low: float, high: float, extra: Sequence[Dict[str, Any]] = ()) -> Optional[np.ndarray]:
    from scipy.optimize import minimize
    n = len(start)
    constraints = [{'type': 'eq', 'fun': lambda w: w.sum() - 1}, *extra]
    result = minimize(objective, start, method='SLSQP', bounds=[(low, high)] * n, constraints=constraints, options={'maxiter': 500, 'ftol': 1e-12})
    w = np.asarray(result.x, dtype=float)
    feasible = np.isfinite(w).all() and abs(w.sum() - 1) < 1e-6 and (w >= low - 1e-6).all() and (w <= high + 1e-6).all()
    if not feasible or any(abs(c['fun'](w)) > 1e-5 for c in extra):
        return None
    return w


def min_variance(cov: np.ndarray, low: float, high: float) -> np.ndarray:
    start = project(np.full(len(cov), 1 / len(cov)), low, high)[0]
    w = _solve(lambda w: float(w @ cov @ w), start, low, high)
    if w is None:
        raise ValueError('the minimum-variance problem has no solution under these bounds')
    return _clean(w, low, high)


def target_variance(mean: np.ndarray, cov: np.ndarray, target: float, low: float, high: float, start: np.ndarray) -> Optional[np.ndarray]:
    w = _solve(lambda w: float(w @ cov @ w), start, low, high, [{'type': 'eq', 'fun': lambda w: float(w @ mean) - target}])
    return None if w is None else _clean(w, low, high)


def max_sharpe(mean: np.ndarray, cov: np.ndarray, rf: float, low: float, high: float, starts: Sequence[np.ndarray]) -> np.ndarray:
    def negative(w: np.ndarray) -> float:
        return -(float(w @ mean) - rf) / math.sqrt(max(float(w @ cov @ w), 1e-18))
    best, best_value = None, math.inf
    for start in starts:
        candidate = np.asarray(start, dtype=float)
        w = _solve(negative, project(candidate, low, high)[0], low, high)
        for option in ([_clean(w, low, high)] if w is not None else []) + [candidate]:  # the start itself counts, so the result never loses to a seed
            if abs(option.sum() - 1) < 1e-6 and (option >= low - 1e-6).all() and (option <= high + 1e-6).all() and negative(option) < best_value:
                best, best_value = option, negative(option)
    if best is None:
        raise ValueError('the maximum-Sharpe problem has no solution under these bounds')
    return best


def stats(weights: np.ndarray, mean: np.ndarray, cov: np.ndarray, rf: float) -> Dict[str, Optional[float]]:
    ret = float(weights @ mean)
    vol = math.sqrt(max(float(weights @ cov @ weights), 0.0))
    return {'expected_return': ret, 'volatility': vol, 'sharpe': (ret - rf) / vol if vol > 0 else None}


def solve_frontier(mean: np.ndarray, cov: np.ndarray, *, low: float, high: float, rf: float, points: int,
                   seeds: Sequence[np.ndarray] = ()) -> Dict[str, Any]:
    """Minimum variance, the frontier from it to the highest attainable return, and the maximum-Sharpe portfolio."""
    gmv = min_variance(cov, low, high)
    lo_ret, hi_ret = float(gmv @ mean), float(max_return_weights(mean, low, high) @ mean)
    frontier: List[np.ndarray] = [gmv]
    if hi_ret - lo_ret > 1e-9:
        start = gmv
        for target in np.linspace(lo_ret, hi_ret, points)[1:]:
            w = target_variance(mean, cov, float(target), low, high, start)
            if w is not None:
                frontier.append(w)
                start = w
    sharpes = [stats(w, mean, cov, rf)['sharpe'] or -math.inf for w in frontier]
    starts = [gmv, project(np.full(len(mean), 1 / len(mean)), low, high)[0], frontier[int(np.argmax(sharpes))], *seeds]
    return {'min_variance': gmv, 'max_sharpe': max_sharpe(mean, cov, rf, low, high, starts), 'frontier': frontier}


# Holdout ---------------------------------------------------------------------------------------
def realized(weights: np.ndarray, returns: pd.DataFrame, rf: float) -> Optional[Dict[str, Optional[float]]]:
    """Constant-mix performance of fixed weights over a window of daily returns (annualized)."""
    if len(returns) < 20:
        return None
    daily = returns.to_numpy(dtype=float) @ weights
    growth = np.concatenate([[1.0], np.cumprod(1 + daily)])
    years = len(daily) / PERIODS
    cagr = float(growth[-1] ** (1 / years) - 1) if growth[-1] > 0 else -1.0
    vol = float(daily.std(ddof=1) * math.sqrt(PERIODS))
    drawdown = float((growth / np.maximum.accumulate(growth) - 1).min())
    return {'total_return': float(growth[-1] - 1), 'annual_return': cagr, 'volatility': vol,
            'sharpe': (cagr - rf) / vol if vol > 0 else None, 'max_drawdown': drawdown}


# Data ------------------------------------------------------------------------------------------
def _load(request: Mapping[str, Any], *, store: Any, fetch: Optional[Fetch], refetch: Optional[Fetch], progress: Progress) -> Tuple[pd.DataFrame, List[Dict[str, Any]]]:
    """Total-return closes on common sessions. Saved datasets are used as they are; fetched history that is
    stale or behind is fetched again with the cache bypassed, and rejected if still behind (unless allowed)."""
    from quanterm.feeds.adjustments import prepare_rows
    from quanterm.feeds.freshness import check_history, history_refetch
    from quanterm.research.frame import frame_from_rows
    if fetch is None:
        from quanterm.research.lab import _saving, default_fetch
        fetch = _saving(default_fetch, store)
        refetch = refetch or _saving(history_refetch, store)
    first, last = pd.Timestamp(request['start'], tz='UTC'), pd.Timestamp(request['end'], tz='UTC')
    as_of = min(date.fromisoformat(request['end']), date.today())

    def frame_of(rows: Any, symbol: str) -> pd.DataFrame:
        prepared = prepare_rows(rows or [], symbol, 'total_return')
        if not prepared:
            raise ValueError(f'no bars for {symbol} between {request["start"]} and {request["end"]}')
        frame = frame_from_rows(prepared, 'total_return')
        frame = frame[(frame.index >= first) & (frame.index <= last)]
        if len(frame) < 2:
            raise ValueError(f'{symbol}: fewer than two bars between {request["start"]} and {request["end"]}')
        return frame

    columns, provenance, problems = {}, [], []
    for index, item in enumerate(request['instruments']):
        symbol = item['symbol']
        progress(0.05 + 0.4 * index / len(request['instruments']), f'loading {symbol}')
        if 'dataset_id' in item:
            dataset = store.dataset(item['dataset_id']) if store is not None else None
            if dataset is None:
                raise ValueError(f'saved dataset for {symbol} was not found')
            frame = frame_of(dataset['rows'], symbol)
            entry = {'source': 'saved dataset', 'dataset_id': item['dataset_id'], 'stale': False, 'refreshed': False, 'lag_sessions': None}
        else:
            dataset = fetch(symbol, request['start'], request['end'])
            frame = frame_of(dataset.get('rows'), symbol)
            fresh = check_history(dataset, frame.index.max().date(), as_of, MAX_LAG_SESSIONS)
            refreshed = False
            if fresh['needs_refresh'] and refetch is not None:
                dataset, refreshed = refetch(symbol, request['start'], request['end']), True
                frame = frame_of(dataset.get('rows'), symbol)
                fresh = check_history(dataset, frame.index.max().date(), as_of, MAX_LAG_SESSIONS)
            if fresh['needs_refresh']:
                problems.append(f"{symbol}: {'; '.join(fresh['reasons'])}")
            entry = {'source': dataset.get('source', 'provider'), 'dataset_id': dataset.get('id'), 'fetched_at': dataset.get('fetched_at'),
                     'stale': fresh['needs_refresh'], 'refreshed': refreshed, 'lag_sessions': fresh['lag_sessions']}
        columns[symbol] = frame['close']
        provenance.append({'symbol': symbol, 'bars': len(frame), 'first': frame.index.min().date().isoformat(),
                           'last': frame.index.max().date().isoformat(), **entry})
    if problems and not request.get('allow_stale_data'):
        raise ValueError('data is not fresh after a forced refresh: ' + ' | '.join(problems) + ' (set allow_stale_data to use it anyway)')
    return pd.concat(columns, axis=1, join='inner').dropna(), provenance


# Entry point -----------------------------------------------------------------------------------
def _round(value: Optional[float], digits: int = 6) -> Optional[float]:
    return None if value is None or not math.isfinite(value) else round(float(value), digits)


def frontier(request: Mapping[str, Any], *, store: Any = None, fetch: Optional[Fetch] = None, refetch: Optional[Fetch] = None,
             progress: Progress = lambda *_: None) -> Dict[str, Any]:
    closes, provenance = _load(request, store=store, fetch=fetch, refetch=refetch, progress=progress)
    returns = closes.pct_change(fill_method=None).dropna()
    holdout = int(len(returns) * request['holdout_fraction'])
    train, test = (returns.iloc[:-holdout], returns.iloc[-holdout:]) if holdout >= 20 else (returns, returns.iloc[0:0])
    if len(train) < MIN_SESSIONS:
        raise ValueError(f'only {len(train)} common sessions to estimate from (need {MIN_SESSIONS}); widen the dates or lower the holdout')
    symbols = list(closes.columns)
    progress(0.5, 'estimating returns and covariance')
    est = estimate(train, method_returns=request['returns'], method_covariance=request['covariance'])
    mean, cov, rf = est['mean'], est['covariance'], request['risk_free']
    low, high = request['min_weight'], request['max_weight']

    progress(0.6, f"scoring {request['simulations']:,} random portfolios")
    cloud = random_weights(len(symbols), request['simulations'], low, high, request['seed'])
    c_ret, c_vol, c_sharpe = score(cloud, mean, cov, rf)
    best_random = int(np.nanargmax(c_sharpe))

    progress(0.7, 'solving the frontier')
    solved = solve_frontier(mean, cov, low=low, high=high, rf=rf, points=request['points'], seeds=[cloud[best_random]])

    def portfolio(weights: np.ndarray, label: str) -> Dict[str, Any]:
        from quanterm.risk import portfolio_risk
        risk = portfolio_risk(weights, cov)
        vol = risk['volatility']
        held = [(s, w, c) for s, w, c in zip(symbols, weights, risk['component_volatility']) if abs(w) > 1e-6]
        return {'label': label, **{k: _round(v) for k, v in stats(weights, mean, cov, rf).items()},
                'weights': {s: round(float(w), 6) for s, w, _ in held},
                'risk_share': {s: round(float(c) / vol, 6) for s, _, c in held} if vol > 0 else {},
                'holdout': realized(weights, test, rf) if len(test) else None}

    progress(0.9, 'scoring the holdout')
    portfolios = {'min_variance': portfolio(solved['min_variance'], 'Minimum variance'),
                  'max_sharpe': portfolio(solved['max_sharpe'], 'Maximum Sharpe'),
                  'equal_weight': portfolio(np.full(len(symbols), 1 / len(symbols)), 'Equal weight'),
                  'best_random': portfolio(cloud[best_random], 'Best random draw')}
    if request.get('current_weights'):
        portfolios['current'] = portfolio(np.array([request['current_weights'][s] for s in symbols]), 'Your portfolio')

    plotted = np.arange(len(cloud))
    if len(cloud) > PLOTTED_RANDOM:
        plotted = np.sort(np.random.default_rng(request['seed'] + 1).choice(len(cloud), PLOTTED_RANDOM, replace=False))
    vols = np.sqrt(np.clip(np.diag(cov), 0, None))
    with np.errstate(divide='ignore', invalid='ignore'):
        correlation = np.nan_to_num(cov / np.outer(vols, vols))
    notes = []
    if (portfolios['max_sharpe']['expected_return'] or 0) <= rf:
        notes.append('no portfolio is expected to beat the risk-free rate; the maximum-Sharpe portfolio is the least bad one')
    if est['mean_shrinkage'] > 0.8:
        notes.append(f"expected returns were shrunk {est['mean_shrinkage']:.0%} toward their average: the sample cannot tell these "
                     "assets' returns apart, so the frontier is driven mostly by risk")
    if not len(test):
        notes.append('no holdout: every number is in-sample')
    elif portfolios['max_sharpe']['holdout'] and portfolios['equal_weight']['holdout'] and \
            (portfolios['max_sharpe']['holdout']['sharpe'] or -9) < (portfolios['equal_weight']['holdout']['sharpe'] or -9):
        notes.append('on the holdout, equal weight beat the maximum-Sharpe portfolio: the estimated returns did not persist')
    stale = [p['symbol'] for p in provenance if p.get('stale')]
    if stale:
        notes.append(f"used data that is not fresh for {', '.join(stale)} (allow_stale_data)")
    return {
        'kind': 'frontier',
        'universe': symbols,
        'window': {'estimation': [train.index[0].date().isoformat(), train.index[-1].date().isoformat()], 'sessions': len(train),
                   'holdout': [test.index[0].date().isoformat(), test.index[-1].date().isoformat()] if len(test) else None,
                   'holdout_sessions': len(test)},
        'settings': {key: request[key] for key in ('returns', 'covariance', 'allow_short', 'min_weight', 'max_weight', 'risk_free',
                                                   'points', 'holdout_fraction', 'simulations', 'seed')},
        'estimates': {'mean_shrinkage': _round(est['mean_shrinkage'], 4), 'covariance_shrinkage': _round(est['covariance_shrinkage'], 4),
                      'correlation': [[round(float(value), 4) for value in row] for row in correlation]},
        'assets': [{'symbol': s, 'expected_return': _round(m), 'volatility': _round(v), 'sharpe': _round((m - rf) / v) if v > 0 else None}
                   for s, m, v in zip(symbols, mean, vols)],
        'random': {'count': len(cloud), 'plotted': len(plotted), 'seed': request['seed'],
                   'volatility': [round(float(v), 5) for v in c_vol[plotted]], 'expected_return': [round(float(v), 5) for v in c_ret[plotted]],
                   'sharpe': [_round(v, 4) for v in c_sharpe[plotted]],
                   'sharpe_range': [_round(float(np.nanmin(c_sharpe)), 4), _round(float(np.nanmax(c_sharpe)), 4)]},
        'frontier': [{k: _round(v) for k, v in stats(w, mean, cov, rf).items()} for w in solved['frontier']],
        'portfolios': portfolios,
        'capital_market_line': {'risk_free': rf, 'slope': portfolios['max_sharpe']['sharpe']},
        'provenance': provenance,
        'notes': notes,
    }
