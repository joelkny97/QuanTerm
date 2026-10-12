"""Statistical research tests (statsmodels). Each returns JSON-safe results plus plain-language notes.

Results describe the sample only; they are evidence for a hypothesis, not a guarantee
that a relationship persists out of sample.
"""
from __future__ import annotations

import math
import warnings
from typing import Any, Callable, Dict, Mapping

import numpy as np
import pandas as pd

from .diagnostics import clean
from .frame import closes

TRANSFORMS = {'price': lambda s: s, 'log_price': np.log, 'returns': lambda s: s.pct_change(fill_method=None)}


def _series(panel: Mapping[str, pd.DataFrame], symbol: str, transform: str = 'price') -> pd.Series:
    if transform not in TRANSFORMS:
        raise ValueError('transform must be price, log_price or returns')
    return TRANSFORMS[transform](panel[symbol]['close'].astype(float)).replace([np.inf, -np.inf], np.nan).dropna()


def _require(series: pd.Series, minimum: int, what: str) -> None:
    if len(series) < minimum:
        raise ValueError(f'{what} needs at least {minimum} observations; widen the date range')


def half_life(series: pd.Series) -> float | None:
    """Ornstein–Uhlenbeck half-life from Δx_t = a + b·x_{t-1}; None when not mean reverting."""
    import statsmodels.api as sm
    lagged, delta = series.shift(1).dropna(), series.diff().dropna()
    lagged, delta = lagged.align(delta, join='inner')
    beta = sm.OLS(delta.to_numpy(), sm.add_constant(lagged.to_numpy())).fit().params[1]
    return clean(-math.log(2) / beta) if beta < 0 else None


def hurst(series: pd.Series, max_lag: int = 100) -> float | None:
    """Hurst exponent from the scaling of lagged differences (<0.5 mean reverting, >0.5 trending)."""
    values = series.to_numpy(dtype=float)
    lags = [lag for lag in range(2, min(max_lag, len(values) // 2)) if np.std(values[lag:] - values[:-lag]) > 0]
    if len(lags) < 5:
        return None
    tau = [np.std(values[lag:] - values[:-lag]) for lag in lags]
    return clean(np.polyfit(np.log(lags), np.log(tau), 1)[0])


def stationarity(panel, symbols, transform='log_price', **_) -> Dict[str, Any]:
    from statsmodels.tsa.stattools import adfuller, kpss
    rows = []
    for symbol in symbols:
        series = _series(panel, symbol, transform)
        _require(series, 30, 'Stationarity testing')
        adf = adfuller(series, autolag='AIC')
        with warnings.catch_warnings():
            warnings.simplefilter('ignore')  # KPSS warns when the statistic is outside its lookup table.
            kpss_stat, kpss_p, *_ = kpss(series, regression='c', nlags='auto')
        rows.append({'symbol': symbol, 'adf_stat': clean(adf[0]), 'adf_p': clean(adf[1]), 'kpss_stat': clean(kpss_stat), 'kpss_p': clean(kpss_p),
                     'hurst': hurst(series), 'half_life': half_life(series), 'observations': len(series),
                     'verdict': 'stationary' if adf[1] < 0.05 and kpss_p > 0.05 else 'non-stationary' if adf[1] >= 0.05 and kpss_p <= 0.05 else 'inconclusive'})
    return {'rows': rows, 'notes': ['ADF null: unit root (non-stationary). KPSS null: stationary. Agreement between both is stronger evidence.',
                                    'Hurst < 0.5 suggests mean reversion; > 0.5 suggests trending. Half-life is in bars.']}


def cointegration(panel, symbols, transform='log_price', **_) -> Dict[str, Any]:
    import statsmodels.api as sm
    from statsmodels.tsa.stattools import adfuller, coint
    if len(symbols) < 2:
        raise ValueError('cointegration needs at least two instruments')
    aligned = pd.concat({s: _series(panel, s, transform) for s in symbols}, axis=1, join='inner').dropna()
    _require(aligned, 60, 'Cointegration testing')
    pairs = []
    for i, y in enumerate(symbols):
        for x in symbols[i + 1:]:
            stat, p, _crit = coint(aligned[y], aligned[x])
            fit = sm.OLS(aligned[y].to_numpy(), sm.add_constant(aligned[x].to_numpy())).fit()
            spread = aligned[y] - (fit.params[0] + fit.params[1] * aligned[x])
            pairs.append({'y': y, 'x': x, 'eg_stat': clean(stat), 'eg_p': clean(p), 'hedge_ratio': clean(fit.params[1]), 'intercept': clean(fit.params[0]),
                          'spread_adf_p': clean(adfuller(spread, autolag='AIC')[1]), 'half_life': half_life(spread), 'spread_z': clean((spread.iloc[-1] - spread.mean()) / spread.std()),
                          'spread': {'timestamps': [t.strftime('%Y-%m-%d') for t in spread.index], 'values': [clean(v) for v in spread.to_numpy()]}})
    result: Dict[str, Any] = {'pairs': pairs, 'notes': ['Engle–Granger null: no cointegration. A low p-value supports a mean-reverting spread.',
                                                     'The hedge ratio is estimated on the full sample (in-sample); use the rolling spread block for tradable signals.']}
    if 3 <= len(symbols) <= 6:
        from statsmodels.tsa.vector_ar.vecm import coint_johansen
        johansen = coint_johansen(aligned[symbols].to_numpy(), det_order=0, k_ar_diff=1)
        result['johansen'] = {'trace': [clean(v) for v in johansen.lr1], 'critical_95': [clean(v) for v in johansen.cvt[:, 1]],
                              'rank': int(sum(johansen.lr1 > johansen.cvt[:, 1]))}
    return result


def autocorrelation(panel, symbols, transform='returns', nlags=20, **_) -> Dict[str, Any]:
    from statsmodels.stats.diagnostic import acorr_ljungbox
    from statsmodels.tsa.stattools import acf, pacf
    if type(nlags) is not int or not 1 <= nlags <= 60:
        raise ValueError('nlags must be an integer from 1 to 60')
    rows = []
    for symbol in symbols:
        series = _series(panel, symbol, transform)
        _require(series, nlags * 3, 'Autocorrelation')
        box = acorr_ljungbox(series, lags=[nlags], return_df=True)
        rows.append({'symbol': symbol, 'acf': [clean(v) for v in acf(series, nlags=nlags)[1:]], 'pacf': [clean(v) for v in pacf(series, nlags=nlags)[1:]],
                     'band': clean(1.96 / math.sqrt(len(series))), 'ljung_box_p': clean(box['lb_pvalue'].iloc[0])})
    return {'rows': rows, 'notes': ['Bars outside ±band are significant at ~5%. Ljung–Box null: no autocorrelation up to the lag.']}


def regression(panel, symbols, factors=None, periods_per_year=252, **_) -> Dict[str, Any]:
    import statsmodels.api as sm
    if len(symbols) < 2:
        raise ValueError('regression needs a target and at least one factor instrument')
    target, factors = symbols[0], list(factors or symbols[1:])
    if target in factors or not set(factors) <= set(symbols):
        raise ValueError('factors must be other selected instruments')
    returns = closes({s: panel[s] for s in [target, *factors]}).pct_change(fill_method=None).dropna()
    _require(returns, 30, 'Factor regression')
    fit = sm.OLS(returns[target], sm.add_constant(returns[factors])).fit()
    coefficients = [{'name': name, 'beta': clean(fit.params[name]), 't': clean(fit.tvalues[name]), 'p': clean(fit.pvalues[name])} for name in fit.params.index]
    return {'target': target, 'coefficients': coefficients, 'r_squared': clean(fit.rsquared), 'observations': int(fit.nobs),
            'alpha_annualized': clean(fit.params['const'] * periods_per_year), 'residual_vol_annualized': clean(np.std(fit.resid, ddof=1) * math.sqrt(periods_per_year)),
            'notes': ['Daily return regression with an intercept. Betas are full-sample estimates; t-statistics assume i.i.d. residuals.']}


def correlation_clusters(panel, symbols, **_) -> Dict[str, Any]:
    from scipy.cluster.hierarchy import leaves_list, linkage
    from scipy.spatial.distance import squareform
    if len(symbols) < 3:
        raise ValueError('clustering needs at least three instruments')
    returns = closes(panel).pct_change(fill_method=None).dropna()
    _require(returns, 30, 'Correlation clustering')
    corr = returns.corr().clip(-1, 1)
    distance = np.sqrt(np.clip(0.5 * (1 - corr.to_numpy()), 0, None))
    np.fill_diagonal(distance, 0)
    order = [corr.columns[i] for i in leaves_list(linkage(squareform(distance, checks=False), method='average'))]
    ordered = corr.loc[order, order]
    return {'symbols': order, 'matrix': [[clean(v) for v in row] for row in ordered.to_numpy()], 'observations': int(len(returns)),
            'notes': ['Instruments are ordered by hierarchical clustering on correlation distance √((1−ρ)/2).']}


TESTS: Dict[str, Callable[..., Dict[str, Any]]] = {
    'stationarity': stationarity, 'cointegration': cointegration, 'autocorrelation': autocorrelation,
    'regression': regression, 'clusters': correlation_clusters,
}


def run_test(name: str, panel: Mapping[str, pd.DataFrame], params: Dict[str, Any]) -> Dict[str, Any]:
    if name not in TESTS:
        raise ValueError(f'unknown test; choose one of {", ".join(TESTS)}')
    allowed = {'transform', 'nlags', 'factors', 'periods_per_year'}
    if set(params) - allowed:
        raise ValueError('unknown test parameters')
    return {'test': name, **TESTS[name](panel, list(panel), **params)}
