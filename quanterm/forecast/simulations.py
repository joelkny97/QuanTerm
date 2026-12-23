"""Monte Carlo price paths: estimate drift and volatility from historical returns, then simulate.

Estimation works on daily log returns ``r_t = ln(S_t / S_{t-1})`` over a lookback window:

- volatility ``σ`` is their annualized standard deviation (``historical``) or a RiskMetrics EWMA
  (λ = 0.94) that weights recent days more (``ewma``);
- the expected (arithmetic) return ``μ = mean(r)·252 + σ²/2`` (``historical``), the same shrunk
  toward zero by how insignificant it is (``shrunk``: ``μ·max(0, 1 − 1/t²)``), the risk-free rate
  (``risk_neutral``) or zero. The drift's standard error is ``σ/√years``, so a few years of data
  say little about it; the result reports its t-statistic.

Models (daily steps):

- ``gbm`` geometric Brownian motion, ``S_{t+1} = S_t·exp((μ − σ²/2)Δt + σ√Δt·Z)``. Closed form
  is lognormal, so the result also reports the analytic quantiles as a check on the simulation;
- ``student_t`` GBM with unit-variance Student-t shocks (degrees of freedom fitted): fat tails;
- ``jump_diffusion`` Merton: diffusion plus Poisson jumps, with jump rate, mean and spread taken
  from returns beyond four robust standard deviations;
- ``garch`` GARCH(1,1) (maximum likelihood, variance targeting): volatility clusters and reverts
  to its long-run level from today's conditional level;
- ``bootstrap`` stationary block bootstrap of the demeaned historical returns (scaled to the chosen
  volatility): keeps the empirical shape and short-term dependence.

Every model's drift is set so the expected price grows at ``μ`` (``E[S_T] = S_0·e^{μT}``), so the
models differ in shape, not in their mean. Calibration re-estimates at past origins and records
where the realized price fell inside the simulated distribution: if 80% bands hold the price far
less than 80% of the time, the model understates risk.
"""
from __future__ import annotations

import math
from typing import Any, Callable, Dict, List, Optional

import numpy as np
import pandas as pd

from quanterm.research.diagnostics import clean

PERIODS = 252
MODELS = {
    'gbm': 'Geometric Brownian motion',
    'student_t': 'GBM with fat-tailed (Student-t) shocks',
    'jump_diffusion': 'Merton jump diffusion',
    'garch': 'GARCH(1,1) volatility clustering',
    'bootstrap': 'Block bootstrap of historical returns',
}
DRIFTS = {'historical': 'Historical', 'shrunk': 'Shrunk to zero', 'risk_neutral': 'Risk-free', 'zero': 'Zero'}
VOLATILITIES = {'historical': 'Historical', 'ewma': 'EWMA (λ 0.94)'}
PERCENTILES = (5, 10, 25, 50, 75, 90, 95)
TARGETS = (-0.3, -0.2, -0.1, 0.0, 0.1, 0.2, 0.3)
MAX_CELLS = 5_000_000
COMPARE_PATHS = 2000
CALIBRATION_PATHS = 1000
EWMA_LAMBDA = 0.94
JUMP_THRESHOLD = 4.0  # robust standard deviations


# Settings ----------------------------------------------------------------------------------------
def validate(spec: Any) -> Dict[str, Any]:
    if not isinstance(spec, dict):
        raise ValueError('expected simulation settings')
    choices = {'model': ('gbm', MODELS), 'drift': ('historical', DRIFTS), 'volatility': ('historical', VOLATILITIES)}
    out: Dict[str, Any] = {}
    for name, (default, options) in choices.items():
        value = spec.get(name, default)
        if value not in options:
            raise ValueError(f'{name} must be one of {", ".join(options)}')
        out[name] = value
    for name, default, low, high in (('horizon', 126, 1, 756), ('paths', 5000, 100, 20000), ('lookback', 756, 60, 5040),
                                     ('block', 10, 1, 60), ('origins', 10, 0, 30), ('seed', 7, 0, 2 ** 31 - 1)):
        value = spec.get(name, default)
        if type(value) is not int or not low <= value <= high:
            raise ValueError(f'{name} must be a whole number from {low} to {high}')
        out[name] = value
    if out['paths'] * out['horizon'] > MAX_CELLS:
        raise ValueError('reduce paths × horizon to at most 5 million simulated days')
    risk_free = spec.get('risk_free', 0.04)
    if isinstance(risk_free, bool) or not isinstance(risk_free, (int, float)) or not 0 <= risk_free <= 0.2:
        raise ValueError('risk_free must be between 0 and 0.2')
    compare = spec.get('compare', True)
    if not isinstance(compare, bool):
        raise ValueError('compare must be true or false')
    return {**out, 'risk_free': float(risk_free), 'compare': compare}


# Estimation --------------------------------------------------------------------------------------
def ewma_volatility(returns: np.ndarray, lam: float = EWMA_LAMBDA) -> float:
    """Daily RiskMetrics volatility at the end of the sample."""
    from scipy.signal import lfilter
    seed = float(np.var(returns[:20])) if len(returns) >= 20 else float(np.var(returns))
    # v_t = λ v_{t-1} + (1-λ) r_t² from v_{-1} = seed
    variance = lfilter([1 - lam], [1, -lam], returns ** 2, zi=[lam * seed])[0]
    return math.sqrt(max(float(variance[-1]), 1e-18))


def estimate(returns: np.ndarray, spec: Dict[str, Any]) -> Dict[str, Any]:
    """Annualized drift and volatility from daily log returns, per the drift and volatility choices."""
    r = np.asarray(returns, dtype=float)
    n = len(r)
    sigma_hist = float(r.std(ddof=1)) * math.sqrt(PERIODS)
    sigma_ewma = ewma_volatility(r) * math.sqrt(PERIODS)
    log_drift = float(r.mean()) * PERIODS
    years = n / PERIODS
    drift_se = sigma_hist / math.sqrt(years)
    t_stat = log_drift / drift_se if drift_se > 0 else 0.0
    mu_hist = log_drift + sigma_hist ** 2 / 2
    mu = {'historical': mu_hist, 'shrunk': mu_hist * max(0.0, 1 - 1 / t_stat ** 2) if t_stat else 0.0,
          'risk_neutral': spec['risk_free'], 'zero': 0.0}[spec['drift']]
    sigma = sigma_hist if spec['volatility'] == 'historical' else sigma_ewma
    z = (r - r.mean()) / (r.std(ddof=1) or 1)
    return {'sessions': n, 'years': years, 'mu': mu, 'sigma': sigma, 'log_drift': mu - sigma ** 2 / 2,
            'historical_mu': mu_hist, 'historical_log_drift': log_drift, 'historical_sigma': sigma_hist, 'ewma_sigma': sigma_ewma,
            'drift_se': drift_se, 'drift_t': t_stat, 'skew': float((z ** 3).mean()), 'excess_kurtosis': float((z ** 4).mean() - 3)}


def fit_student_t(returns: np.ndarray) -> float:
    from scipy import stats
    z = (returns - returns.mean()) / (returns.std(ddof=1) or 1)
    df, _, _ = stats.t.fit(z, floc=0)
    return float(min(max(df, 2.5), 100.0))


def fit_jumps(returns: np.ndarray) -> Dict[str, float]:
    """Returns beyond ``JUMP_THRESHOLD`` robust standard deviations are jumps; the rest is diffusion."""
    median = float(np.median(returns))
    mad = 1.4826 * float(np.median(np.abs(returns - median))) or float(returns.std(ddof=1))
    jumps = np.abs(returns - median) > JUMP_THRESHOLD * mad
    count = int(jumps.sum())
    diffusion = float(returns[~jumps].std(ddof=1)) if (~jumps).sum() > 2 else float(returns.std(ddof=1))
    if count < 3:
        return {'intensity': 0.0, 'jump_mean': 0.0, 'jump_std': 0.0, 'diffusion_sigma': diffusion * math.sqrt(PERIODS), 'jumps': count}
    return {'intensity': count / len(returns) * PERIODS, 'jump_mean': float(returns[jumps].mean()), 'jump_std': float(returns[jumps].std(ddof=1)),
            'diffusion_sigma': diffusion * math.sqrt(PERIODS), 'jumps': count}


def _garch_variance(r: np.ndarray, omega: float, alpha: float, beta: float, start: float) -> np.ndarray:
    """Conditional variances σ²_t for t = 0..n (the last one is the forecast for the next day)."""
    from scipy.signal import lfilter
    x = omega + alpha * r ** 2
    tail = lfilter([1.0], [1.0, -beta], x, zi=[beta * start])[0]  # y_t = x_t + β y_{t-1}, y_{-1} = start
    return np.concatenate([[start], tail])


def fit_garch(returns: np.ndarray) -> Dict[str, float]:
    """GARCH(1,1) by Gaussian maximum likelihood with variance targeting (ω = v·(1 − α − β))."""
    from scipy.optimize import minimize
    r = returns - returns.mean()
    v = float(r.var())

    def nll(params: np.ndarray) -> float:
        alpha, beta = params
        if alpha < 0 or beta < 0 or alpha + beta >= 0.999:
            return 1e10
        s2 = np.clip(_garch_variance(r, v * (1 - alpha - beta), alpha, beta, v)[:-1], 1e-18, None)
        return float(0.5 * np.sum(np.log(s2) + r ** 2 / s2))
    best = None
    for start in ((0.05, 0.9), (0.1, 0.8), (0.03, 0.95)):
        result = minimize(nll, np.array(start), method='SLSQP', bounds=[(0.0, 0.5), (0.0, 0.998)],
                          constraints=[{'type': 'ineq', 'fun': lambda p: 0.998 - p[0] - p[1]}], options={'maxiter': 200})
        if best is None or result.fun < best.fun:
            best = result
    alpha, beta = (float(x) for x in best.x)
    omega = v * (1 - alpha - beta)
    current = float(_garch_variance(r, omega, alpha, beta, v)[-1])
    persistence = alpha + beta
    return {'omega': omega, 'alpha': alpha, 'beta': beta, 'persistence': persistence, 'current_sigma': math.sqrt(current * PERIODS),
            'long_run_sigma': math.sqrt(v * PERIODS), 'half_life': math.log(0.5) / math.log(persistence) if 0 < persistence < 1 else None,
            'current_variance': current}


# Simulation --------------------------------------------------------------------------------------
def shocks(model: str, returns: np.ndarray, est: Dict[str, Any], *, paths: int, horizon: int, block: int, seed: int) -> tuple[np.ndarray, Dict[str, Any]]:
    """Daily log-return shocks without drift, shape (paths, horizon), and the fitted model parameters."""
    rng = np.random.default_rng(seed)
    sigma_d = est['sigma'] / math.sqrt(PERIODS)
    if model == 'gbm':
        return sigma_d * rng.standard_normal((paths, horizon)), {}
    if model == 'student_t':
        df = fit_student_t(returns)
        return sigma_d * rng.standard_t(df, (paths, horizon)) * math.sqrt((df - 2) / df), {'degrees_of_freedom': df}
    if model == 'jump_diffusion':
        fit = fit_jumps(returns)
        diffusion = fit['diffusion_sigma'] / math.sqrt(PERIODS) * rng.standard_normal((paths, horizon))
        counts = rng.poisson(fit['intensity'] / PERIODS, (paths, horizon))
        jumps = counts * fit['jump_mean'] + np.sqrt(counts) * fit['jump_std'] * rng.standard_normal((paths, horizon))
        return diffusion + jumps, fit
    if model == 'garch':
        fit = fit_garch(returns)
        out = np.empty((paths, horizon))
        variance = np.full(paths, fit['current_variance'])
        for step in range(horizon):
            eps = np.sqrt(variance) * rng.standard_normal(paths)
            out[:, step] = eps
            variance = fit['omega'] + fit['alpha'] * eps ** 2 + fit['beta'] * variance
        return out, {key: value for key, value in fit.items() if key != 'current_variance'}
    from quanterm.native import block_bootstrap_indices
    residuals = (returns - returns.mean()) * (sigma_d / (returns.std(ddof=1) or 1))
    return residuals[block_bootstrap_indices(len(residuals), paths, horizon, block, seed)], {'block': block}


def simulate(model: str, returns: np.ndarray, est: Dict[str, Any], *, paths: int, horizon: int, block: int, seed: int) -> tuple[np.ndarray, Dict[str, Any], float]:
    """Log price relative to today, shape (paths, horizon), the model parameters and the daily drift used.
    The drift makes E[S_t] grow at μ: analytic for GBM, a martingale correction on the shocks otherwise."""
    x, params = shocks(model, returns, est, paths=paths, horizon=horizon, block=block, seed=seed)
    if model == 'gbm':
        drift = est['mu'] / PERIODS - (est['sigma'] ** 2 / PERIODS) / 2
    else:
        drift = est['mu'] / PERIODS - math.log(float(np.mean(np.exp(np.clip(x, -5, 5)))))
    return np.cumsum(x + drift, axis=1), params, drift


def terminal_summary(log_relative: np.ndarray) -> Dict[str, Any]:
    final = np.expm1(log_relative[:, -1])
    var95 = float(np.percentile(final, 5))
    return {'median': clean(float(np.median(final))), 'mean': clean(float(final.mean())), 'p_up': clean(float((final > 0).mean())),
            'var95': clean(var95), 'cvar95': clean(float(final[final <= var95].mean())),
            'percentiles': {str(p): clean(float(np.percentile(final, p))) for p in PERCENTILES}}


# Calibration -------------------------------------------------------------------------------------
def calibrate(log_price: np.ndarray, dates: List[str], spec: Dict[str, Any], model: str, progress: Callable[[float, str], None] = lambda *_: None,
              span: tuple[float, float] = (0, 1)) -> Optional[Dict[str, Any]]:
    """Re-estimate at past origins (data up to the origin only), simulate the horizon and see where the realized price fell."""
    h, origins = spec['horizon'], spec['origins']
    first = max(120, min(spec['lookback'], len(log_price) // 2))
    last = len(log_price) - 1 - h
    if not origins or last <= first:
        return None
    rows = []
    positions = sorted({int(p) for p in np.linspace(first, last, origins)})
    for index, origin in enumerate(positions):
        progress(span[0] + (span[1] - span[0]) * index / len(positions), f'{MODELS[model]}: origin {index + 1}/{len(positions)}')
        window = np.diff(log_price[max(0, origin - spec['lookback']):origin + 1])
        est = estimate(window, spec)
        try:
            paths, _, _ = simulate(model, window, est, paths=CALIBRATION_PATHS, horizon=h, block=spec['block'], seed=spec['seed'] + origin)
        except (ValueError, FloatingPointError, np.linalg.LinAlgError):
            continue
        final = paths[:, -1]
        actual = float(log_price[origin + h] - log_price[origin])
        lo80, hi80, lo95, hi95, median = np.percentile(final, [10, 90, 2.5, 97.5, 50])
        rows.append({'origin': dates[origin], 'start': clean(math.exp(log_price[origin])), 'actual': clean(math.exp(log_price[origin + h])),
                     'median': clean(math.exp(log_price[origin] + median)), 'pit': clean(float((final <= actual).mean())),
                     'in80': bool(lo80 <= actual <= hi80), 'in95': bool(lo95 <= actual <= hi95)})
    if not rows:
        return None
    pit = np.array([row['pit'] for row in rows], dtype=float)
    return {'origins': len(rows), 'coverage80': clean(float(np.mean([row['in80'] for row in rows]))),
            'coverage95': clean(float(np.mean([row['in95'] for row in rows]))), 'pit_mean': clean(float(pit.mean())),
            'tails': clean(float(((pit < 0.05) | (pit > 0.95)).mean())), 'rows': rows}


# Entry point -------------------------------------------------------------------------------------
def run(close: pd.Series, spec: Dict[str, Any], progress: Callable[[float, str], None] = lambda *_: None) -> Dict[str, Any]:
    close = close.astype(float).dropna()
    close = close[close > 0]
    if len(close) < 120:
        raise ValueError('need at least 120 bars of history to estimate drift and volatility')
    log_price = np.log(close.to_numpy())
    dates = [stamp.strftime('%Y-%m-%d') if hasattr(stamp, 'strftime') else str(stamp) for stamp in close.index]
    returns = np.diff(log_price)[-spec['lookback']:]
    s0, h = float(close.iloc[-1]), spec['horizon']

    progress(0.45, 'estimating drift and volatility')
    est = estimate(returns, spec)
    progress(0.5, f"simulating {spec['paths']:,} paths")
    paths, params, drift = simulate(spec['model'], returns, est, paths=spec['paths'], horizon=h, block=spec['block'], seed=spec['seed'])
    prices = s0 * np.exp(paths)
    fan = {str(p): [clean(v) for v in np.percentile(prices, p, axis=0)] for p in PERCENTILES}
    simple = np.expm1(np.diff(np.concatenate([np.zeros((len(paths), 1)), paths], axis=1), axis=1))
    from quanterm.native import path_max_drawdowns
    drawdowns = path_max_drawdowns(simple)
    terminal = terminal_summary(paths)
    final = np.expm1(paths[:, -1])
    counts, edges = np.histogram(final, bins=40)

    analytic = None
    if spec['model'] == 'gbm':
        from scipy.stats import norm
        nu, sd = est['log_drift'] * h / PERIODS, est['sigma'] * math.sqrt(h / PERIODS)
        analytic = {'percentiles': {str(p): clean(s0 * math.exp(nu + norm.ppf(p / 100) * sd)) for p in PERCENTILES},
                    'mean': clean(s0 * math.exp(est['mu'] * h / PERIODS)),
                    'p_up': clean(float(norm.sf(-nu / sd))) if sd > 0 else None}
        analytic['median_error'] = clean(float(np.median(prices[:, -1])) / analytic['percentiles']['50'] - 1)

    comparison: List[Dict[str, Any]] = []
    calibration = None
    models = list(MODELS) if spec['compare'] else [spec['model']]
    for index, model in enumerate(models):
        span = (0.6 + 0.35 * index / len(models), 0.6 + 0.35 * (index + 1) / len(models))
        progress(span[0], f'{MODELS[model]}')
        if model == spec['model']:
            summary, model_calibration = terminal, calibrate(log_price, dates, spec, model, progress, span)
            calibration = model_calibration
        else:
            other, _, _ = simulate(model, returns, est, paths=min(spec['paths'], COMPARE_PATHS), horizon=h, block=spec['block'], seed=spec['seed'])
            summary, model_calibration = terminal_summary(other), calibrate(log_price, dates, spec, model, progress, span)
        comparison.append({'model': model, 'label': MODELS[model], **summary,
                           'coverage80': model_calibration['coverage80'] if model_calibration else None,
                           'coverage95': model_calibration['coverage95'] if model_calibration else None})

    future = pd.bdate_range(close.index[-1] + pd.Timedelta(days=1), periods=h) if isinstance(close.index, pd.DatetimeIndex) else None
    tail = close.iloc[-min(len(close), max(2 * h, 126)):]
    notes = []
    if abs(est['drift_t']) < 2 and spec['drift'] == 'historical':
        notes.append(f"the historical drift is not statistically distinguishable from zero (t = {est['drift_t']:.2f}); "
                     'the shrunk or zero drift is the more honest choice')
    if est['excess_kurtosis'] > 3 and spec['model'] == 'gbm':
        notes.append(f"daily returns are fat-tailed (excess kurtosis {est['excess_kurtosis']:.1f}); GBM understates extreme moves, "
                     'compare the Student-t, jump or GARCH models')
    if calibration and calibration['coverage80'] is not None and calibration['coverage80'] < 0.65:
        notes.append(f"at past origins the 80% band held the price only {calibration['coverage80']:.0%} of the time: the model understates risk")
    return {
        'model': spec['model'], 'label': MODELS[spec['model']], 'horizon': h, 'paths': spec['paths'], 'settings': spec,
        'last_close': clean(s0), 'as_of': dates[-1],
        'estimates': {**{key: clean(value) if isinstance(value, float) else value for key, value in est.items()},
                      'drift_label': DRIFTS[spec['drift']], 'volatility_label': VOLATILITIES[spec['volatility']],
                      'daily_drift_used': clean(drift), 'model_params': {k: clean(v) if isinstance(v, float) else v for k, v in params.items()}},
        'history': {'timestamps': [t.strftime('%Y-%m-%d') for t in tail.index] if isinstance(tail.index, pd.DatetimeIndex) else [str(t) for t in tail.index],
                    'close': [clean(v) for v in tail.to_numpy()]},
        'fan': {'timestamps': [t.strftime('%Y-%m-%d') for t in future] if future is not None else [f'+{i}' for i in range(1, h + 1)], **fan,
                'mean': [clean(v) for v in prices.mean(axis=0)]},
        'sample_paths': [[clean(v) for v in prices[i]] for i in range(min(25, len(prices)))],
        'terminal': {**terminal, 'price_percentiles': {str(p): clean(float(np.percentile(prices[:, -1], p))) for p in PERCENTILES},
                     'expected_price': clean(float(prices[:, -1].mean())),
                     'targets': [{'move': k, 'price': clean(s0 * (1 + k)), 'probability': clean(float((final >= k).mean()) if k >= 0 else float((final <= k).mean()))} for k in TARGETS],
                     'histogram': {'counts': counts.tolist(), 'edges': [clean(e) for e in edges]}},
        'drawdown': {'median': clean(float(np.median(drawdowns))), 'p95': clean(float(np.percentile(drawdowns, 95)))},
        'analytic': analytic,
        'comparison': comparison,
        'calibration': calibration,
        'notes': notes,
        'assumptions': ['Drift and volatility are estimated from the lookback window and held fixed (GARCH lets volatility move); '
                        'news, earnings and regime changes are not modeled.',
                        'Every model is calibrated to the same expected return, so they differ in risk shape, not in their mean.',
                        'Calibration re-estimates at past origins with only the data available then; coverage far below the band level means the bands are too narrow.'],
    }
