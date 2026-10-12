"""Price forecasts with prediction intervals and rolling-origin accuracy against a naive benchmark.

Models work on log prices (ARIMA, ETS) or engineered return features (quantile
gradient boosting). Accuracy comes from re-fitting at past origins and comparing
the h-step forecast with what happened, so it is out of sample.
"""
from __future__ import annotations

import math
import warnings
from typing import Any, Callable, Dict, Optional

import numpy as np
import pandas as pd

from quanterm.research.diagnostics import clean

MODELS = {
    'arima': {'label': 'ARIMA on log price', 'params': {'p': (1, 0, 5), 'd': (1, 0, 2), 'q': (1, 0, 5)}},
    'ets': {'label': 'Exponential smoothing (trend)', 'params': {'damped': (1, 0, 1)}},
    'gbm_quantile': {'label': 'Gradient boosting quantiles on return features', 'params': {'lags': (10, 2, 60)}},
    'drift': {'label': 'Random walk with drift (benchmark)', 'params': {}},
}
LEVELS = (0.8, 0.95)


def validate(spec: Any) -> Dict[str, Any]:
    if not isinstance(spec, dict) or spec.get('model') not in MODELS:
        raise ValueError(f'model must be one of {", ".join(MODELS)}')
    horizon, origins = spec.get('horizon', 20), spec.get('origins', 12)
    if type(horizon) is not int or not 1 <= horizon <= 252:
        raise ValueError('horizon must be 1–252 bars')
    if type(origins) is not int or not 0 <= origins <= 40:
        raise ValueError('origins must be 0–40 backtest points')
    supplied = spec.get('params') or {}
    schema = MODELS[spec['model']]['params']
    if not isinstance(supplied, dict) or set(supplied) - set(schema):
        raise ValueError('unknown forecast parameters')
    params = {}
    for name, (default, low, high) in schema.items():
        value = supplied.get(name, default)
        if type(value) is not int or not low <= value <= high:
            raise ValueError(f'{name} must be an integer from {low} to {high}')
        params[name] = value
    return {'model': spec['model'], 'horizon': horizon, 'origins': origins, 'params': params}


def _quantile_z(level: float) -> float:
    from scipy.stats import norm
    return float(norm.ppf(0.5 + level / 2))


def _fit_predict(log_price: pd.Series, spec: Dict[str, Any]) -> Dict[str, np.ndarray]:
    """Median and interval bounds of log price for steps 1..h."""
    h, params = spec['horizon'], spec['params']
    values = log_price.to_numpy()
    out: Dict[str, np.ndarray] = {}
    with warnings.catch_warnings():
        warnings.simplefilter('ignore')  # statsmodels convergence chatter on short or noisy samples
        if spec['model'] == 'drift':
            steps = np.arange(1, h + 1)
            diffs = np.diff(values)
            mu, sigma = diffs.mean(), diffs.std(ddof=1)
            out['median'] = values[-1] + mu * steps
            for level in LEVELS:
                z = _quantile_z(level)
                out[f'lo{int(level * 100)}'] = out['median'] - z * sigma * np.sqrt(steps)
                out[f'hi{int(level * 100)}'] = out['median'] + z * sigma * np.sqrt(steps)
        elif spec['model'] == 'arima':
            from statsmodels.tsa.arima.model import ARIMA
            fit = ARIMA(values, order=(params['p'], params['d'], params['q']), trend='t' if params['d'] == 1 else 'c').fit()
            forecast = fit.get_forecast(h)
            out['median'] = np.asarray(forecast.predicted_mean)
            for level in LEVELS:
                interval = np.asarray(forecast.conf_int(alpha=1 - level))
                out[f'lo{int(level * 100)}'], out[f'hi{int(level * 100)}'] = interval[:, 0], interval[:, 1]
        elif spec['model'] == 'ets':
            from statsmodels.tsa.exponential_smoothing.ets import ETSModel
            fit = ETSModel(pd.Series(values), error='add', trend='add', damped_trend=bool(params['damped'])).fit(disp=False)
            prediction = fit.get_prediction(start=len(values), end=len(values) + h - 1)
            frame = prediction.summary_frame(alpha=0.05)
            out['median'] = frame['mean'].to_numpy()
            sigma = (frame['pi_upper'] - frame['mean']).to_numpy() / _quantile_z(0.95)
            for level in LEVELS:
                z = _quantile_z(level)
                out[f'lo{int(level * 100)}'], out[f'hi{int(level * 100)}'] = out['median'] - z * sigma, out['median'] + z * sigma
        else:
            out = _gbm_quantiles(log_price, h, params['lags'])
    return out


def _gbm_quantiles(log_price: pd.Series, h: int, lags: int) -> Dict[str, np.ndarray]:
    """Direct h-step model: features are recent returns; targets are cumulative log returns per step."""
    from sklearn.ensemble import HistGradientBoostingRegressor
    returns = log_price.diff()
    features = pd.concat({f'r{k}': returns.shift(k) for k in range(lags)} | {'vol': returns.rolling(20).std(), 'mom': log_price - log_price.shift(20)}, axis=1)
    latest = features.iloc[[-1]]
    quantiles = {'median': 0.5, 'lo80': 0.1, 'hi80': 0.9, 'lo95': 0.025, 'hi95': 0.975}
    steps = sorted({1, max(1, h // 4), max(1, h // 2), h})
    predicted = {name: [] for name in quantiles}
    for step in steps:
        target = log_price.shift(-step) - log_price
        data = pd.concat([features, target.rename('y')], axis=1).dropna()
        if len(data) < 100:
            raise ValueError('quantile boosting needs at least 100 complete rows; widen the range')
        for name, q in quantiles.items():
            model = HistGradientBoostingRegressor(loss='quantile', quantile=q, max_iter=150, learning_rate=0.05, max_depth=3, random_state=7)
            predicted[name].append(float(model.fit(data.drop(columns='y'), data['y']).predict(latest)[0]))
    grid = np.arange(1, h + 1)
    last = log_price.iloc[-1]
    out = {name: last + np.interp(grid, steps, values) for name, values in predicted.items()}
    # Quantile crossing can occur with independent fits; enforce ordering.
    out['lo95'] = np.minimum(out['lo95'], out['lo80']); out['hi95'] = np.maximum(out['hi95'], out['hi80'])
    out['lo80'] = np.minimum(out['lo80'], out['median']); out['hi80'] = np.maximum(out['hi80'], out['median'])
    return out


def forecast(close: pd.Series, spec: Dict[str, Any], progress: Callable[[float, str], None] = lambda *_: None) -> Dict[str, Any]:
    close = close.astype(float).dropna()
    close = close[close > 0]
    if len(close) < 120:
        raise ValueError('need at least 120 bars of history to forecast')
    log_price = np.log(close)
    h = spec['horizon']
    progress(0.55, 'fitting')
    predicted = _fit_predict(log_price, spec)
    step = pd.Timedelta(days=1) if len(close) < 2 else (close.index[-1] - close.index[-2]) if isinstance(close.index, pd.DatetimeIndex) else None
    future = pd.bdate_range(close.index[-1] + pd.Timedelta(days=1), periods=h) if isinstance(close.index, pd.DatetimeIndex) and step and step <= pd.Timedelta(days=4) else None
    path = {name: [clean(math.exp(v)) for v in values] for name, values in predicted.items()}

    # Rolling-origin accuracy: refit at past origins, compare h-step forecasts with outcomes and the drift benchmark.
    accuracy, rows = None, []
    origins = spec['origins']
    if origins:
        last_origin = len(close) - h - 1
        positions = sorted({int(p) for p in np.linspace(max(120, last_origin - 250), last_origin, origins)} if last_origin >= 120 else set())
        for index, origin in enumerate(positions):
            progress(0.6 + 0.35 * index / max(len(positions), 1), f'backtest origin {index + 1}/{len(positions)}')
            history = log_price.iloc[:origin + 1]
            try:
                model = _fit_predict(history, spec)
                naive = _fit_predict(history, {**spec, 'model': 'drift', 'params': {}})
            except Exception:
                continue
            actual = log_price.iloc[origin + h]
            rows.append({'origin': close.index[origin].strftime('%Y-%m-%d') if hasattr(close.index[origin], 'strftime') else str(origin),
                         'forecast': math.exp(model['median'][-1]), 'naive': math.exp(naive['median'][-1]), 'actual': math.exp(actual), 'start': math.exp(history.iloc[-1]),
                         'in80': bool(model['lo80'][-1] <= actual <= model['hi80'][-1]), 'in95': bool(model['lo95'][-1] <= actual <= model['hi95'][-1])})
        if rows:
            frame = pd.DataFrame(rows)
            error, naive_error = frame['forecast'] - frame['actual'], frame['naive'] - frame['actual']
            direction = np.sign(frame['forecast'] - frame['start']) == np.sign(frame['actual'] - frame['start'])
            accuracy = {'origins': len(frame), 'mae': clean(error.abs().mean()), 'rmse': clean(math.sqrt((error ** 2).mean())),
                        'mape': clean((error.abs() / frame['actual']).mean()), 'naive_mae': clean(naive_error.abs().mean()),
                        'relative_mae': clean(error.abs().mean() / naive_error.abs().mean()) if naive_error.abs().mean() > 0 else None,
                        'directional_accuracy': clean(direction.mean()), 'coverage80': clean(frame['in80'].mean()), 'coverage95': clean(frame['in95'].mean()),
                        'rows': [{k: clean(v) if isinstance(v, float) else v for k, v in row.items()} for row in rows]}
    tail = close.iloc[-min(len(close), max(3 * h, 120)):]
    return {'model': spec['model'], 'label': MODELS[spec['model']]['label'], 'horizon': h, 'params': spec['params'],
            'history': {'timestamps': [t.strftime('%Y-%m-%d') for t in tail.index], 'close': [clean(v) for v in tail.to_numpy()]},
            'forecast': {'timestamps': [t.strftime('%Y-%m-%d') for t in future] if future is not None else [f'+{i}' for i in range(1, h + 1)], **path},
            'last_close': clean(close.iloc[-1]), 'expected_return': clean(path['median'][-1] / close.iloc[-1] - 1),
            'accuracy': accuracy,
            'assumptions': ['Forecasts extrapolate the historical price process; they do not anticipate news, regime changes or events.',
                            'Accuracy is measured at past origins with refits on data available at each origin; relative MAE < 1 beats a random walk with drift.']}
