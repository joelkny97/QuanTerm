"""Monte Carlo price simulation: estimation, the models, calibration, fresh data and the API."""
from __future__ import annotations

import math
from datetime import date, timedelta
from time import monotonic, sleep

import numpy as np
import pandas as pd
import pytest

from quanterm.feeds.freshness import fetch_fresh, last_bar
from quanterm.forecast import simulations as S

MU, SIGMA = 0.08, 0.2


def gbm_close(n: int = 252 * 6, mu: float = MU, sigma: float = SIGMA, seed: int = 3, start: str = '2017-01-02') -> pd.Series:
    rng = np.random.default_rng(seed)
    r = rng.normal((mu - sigma ** 2 / 2) / 252, sigma / math.sqrt(252), n)
    return pd.Series(100 * np.exp(np.cumsum(r)), index=pd.bdate_range(start, periods=n))


def spec(**extra) -> dict:
    return S.validate({'horizon': 63, 'paths': 4000, 'origins': 6, 'compare': False, **extra})


# Estimation --------------------------------------------------------------------------------------
def test_estimates_recover_volatility_and_report_drift_uncertainty() -> None:
    returns = np.diff(np.log(gbm_close(n=252 * 10).to_numpy()))
    est = S.estimate(returns, spec(lookback=2520))
    assert est['sigma'] == pytest.approx(SIGMA, rel=0.05)
    assert est['drift_se'] == pytest.approx(est['historical_sigma'] / math.sqrt(len(returns) / 252))
    assert est['drift_t'] == pytest.approx(est['historical_log_drift'] / est['drift_se'])
    assert est['mu'] == pytest.approx(est['historical_log_drift'] + est['historical_sigma'] ** 2 / 2)
    assert abs(S.estimate(returns, spec(drift='shrunk'))['mu']) <= abs(est['mu'])
    assert S.estimate(returns, spec(drift='risk_neutral', risk_free=0.03))['mu'] == 0.03
    assert S.estimate(returns, spec(drift='zero'))['mu'] == 0.0


def test_ewma_volatility_follows_a_recent_spike() -> None:
    rng = np.random.default_rng(1)
    calm_then_wild = np.concatenate([rng.normal(0, 0.005, 500), rng.normal(0, 0.03, 40)])
    est = S.estimate(calm_then_wild, spec(volatility='ewma'))
    assert est['ewma_sigma'] > 2 * est['historical_sigma'] and est['sigma'] == est['ewma_sigma']


def test_model_fits_find_fat_tails_jumps_and_clustering() -> None:
    rng = np.random.default_rng(2)
    assert S.fit_student_t(rng.standard_t(3, 3000) * 0.01) < 6
    assert S.fit_student_t(rng.normal(0, 0.01, 3000)) > 20
    jumpy = rng.normal(0, 0.01, 2000)
    jumpy[::100] += -0.12
    fit = S.fit_jumps(jumpy)
    assert fit['jumps'] >= 18 and fit['intensity'] == pytest.approx(20 / 2000 * 252, rel=0.2) and fit['jump_mean'] < -0.08
    assert S.fit_jumps(rng.normal(0, 0.01, 2000))['intensity'] == 0
    # GARCH(1,1) with α 0.1, β 0.85
    n, omega, alpha, beta = 4000, 2e-6, 0.1, 0.85
    variance, out = omega / (1 - alpha - beta), np.empty(n)
    for t in range(n):
        out[t] = math.sqrt(variance) * rng.standard_normal()
        variance = omega + alpha * out[t] ** 2 + beta * variance
    garch = S.fit_garch(out)
    assert garch['alpha'] == pytest.approx(alpha, abs=0.04) and garch['beta'] == pytest.approx(beta, abs=0.06) and garch['persistence'] < 1


# Simulation --------------------------------------------------------------------------------------
@pytest.mark.parametrize('model', list(S.MODELS))
def test_every_model_grows_the_expected_price_at_mu_and_is_reproducible(model: str) -> None:
    close = gbm_close()
    out = S.run(close, spec(model=model, drift='risk_neutral', risk_free=0.05))
    target = math.exp(0.05 * 63 / 252) - 1
    assert out['terminal']['mean'] == pytest.approx(target, abs=0.01)
    fan = out['fan']
    assert len(fan['50']) == len(fan['timestamps']) == 63 and fan['timestamps'][0] > out['as_of']
    assert all(fan['5'][i] <= fan['50'][i] <= fan['95'][i] for i in range(63))
    assert out['terminal']['cvar95'] <= out['terminal']['var95'] <= out['terminal']['median']
    assert len(out['sample_paths']) == 25 and 0 <= out['drawdown']['median'] <= out['drawdown']['p95'] <= 1
    probabilities = {row['move']: row['probability'] for row in out['terminal']['targets']}
    assert probabilities[0.3] <= probabilities[0.1] <= probabilities[0.0] and probabilities[-0.3] <= probabilities[-0.1]
    assert S.run(close, spec(model=model, drift='risk_neutral', risk_free=0.05))['terminal'] == out['terminal']


def test_gbm_simulation_matches_the_lognormal_closed_form() -> None:
    out = S.run(gbm_close(), spec(paths=20000, horizon=126, origins=0))
    analytic = out['analytic']
    assert abs(analytic['median_error']) < 0.01
    for p in ('5', '95'):
        assert out['terminal']['price_percentiles'][p] == pytest.approx(analytic['percentiles'][p], rel=0.015)
    assert out['terminal']['p_up'] == pytest.approx(analytic['p_up'], abs=0.015)
    assert out['terminal']['expected_price'] == pytest.approx(analytic['mean'], rel=0.01)


def test_calibration_holds_on_data_the_model_describes_and_compares_models() -> None:
    out = S.run(gbm_close(n=252 * 8), spec(origins=12, compare=True))
    calibration = out['calibration']
    assert calibration['origins'] >= 10 and calibration['coverage95'] >= 0.75
    assert all(0 <= row['pit'] <= 1 for row in calibration['rows'])
    assert [row['model'] for row in out['comparison']] == list(S.MODELS)
    assert all(row['coverage80'] is not None for row in out['comparison'])


def test_insignificant_drift_and_fat_tails_are_flagged() -> None:
    rng = np.random.default_rng(5)
    close = pd.Series(100 * np.exp(np.cumsum(rng.standard_t(3, 800) * 0.01)), index=pd.bdate_range('2020-01-01', periods=800))
    notes = ' '.join(S.run(close, spec(origins=0))['notes'])
    assert 'not statistically distinguishable' in notes and 'fat-tailed' in notes


@pytest.mark.parametrize('payload,message', [({'model': 'oracle'}, 'model must be'), ({'horizon': 756, 'paths': 20000}, '5 million'),
                                             ({'drift': 'momentum'}, 'drift must be'), ({'lookback': 10}, 'lookback'), ({'risk_free': 0.5}, 'risk_free')])
def test_settings_are_validated(payload: dict, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        S.validate(payload)


def test_too_little_history_is_rejected() -> None:
    with pytest.raises(ValueError, match='120 bars'):
        S.run(gbm_close(n=100), spec())


# Fresh data --------------------------------------------------------------------------------------
def _dataset(last: date, stale: bool = False) -> dict:
    days = pd.bdate_range(end=last, periods=5)
    return {'rows': [{'timestamp': d.strftime('%Y-%m-%d'), 'close': 1.0} for d in days], 'stale': stale, 'source': 'test'}


def test_fetch_fresh_refetches_lagging_history_and_rejects_what_is_still_behind() -> None:
    today = date.today()
    old, current = _dataset(today - timedelta(days=30)), _dataset(today)
    assert last_bar(current) <= today
    calls = []
    fresh = fetch_fresh(lambda *a: old, lambda *a: calls.append(a) or current, 'TEST', '2020-01-01', today.isoformat())
    assert calls and fresh['freshness']['refreshed'] and not fresh['freshness']['needs_refresh']
    with pytest.raises(ValueError, match='not fresh after a forced refresh'):
        fetch_fresh(lambda *a: old, lambda *a: old, 'TEST', '2020-01-01', today.isoformat())
    kept = fetch_fresh(lambda *a: old, lambda *a: old, 'TEST', '2020-01-01', today.isoformat(), allow_stale=True)
    assert kept['freshness']['needs_refresh']
    # A past end date only needs data up to that date.
    past = fetch_fresh(lambda *a: old, None, 'TEST', '2020-01-01', (today - timedelta(days=30)).isoformat())
    assert not past['freshness']['refreshed'] and not past['freshness']['needs_refresh']
    with pytest.raises(ValueError, match='not fresh'):
        fetch_fresh(lambda *a: _dataset(today, stale=True), None, 'TEST', '2020-01-01', today.isoformat())


# Strategy projection gains GBM -------------------------------------------------------------------
def test_projection_gbm_method_uses_the_lognormal_fit() -> None:
    from quanterm.forecast import projections
    returns = np.random.default_rng(4).normal(0.0005, 0.01, 750)
    out = projections.project(returns, projections.validate({'method': 'gbm', 'horizon': 252, 'paths': 4000}))
    log = np.log1p(returns)
    assert out['final']['median'] == pytest.approx(math.expm1(log.mean() * 252), abs=0.02)


# API ---------------------------------------------------------------------------------------------
def test_simulation_runs_as_a_forecast_job(tmp_path) -> None:
    from quanterm.storage.research import ResearchStore
    from services.api import create_app
    store = ResearchStore(tmp_path / 's.sqlite3')
    client = create_app(store=store).test_client()
    catalog = client.get('/v1/forecasts/catalog').json
    assert 'simulation' in catalog['types'] and [m['key'] for m in catalog['simulation']['models']][0] == 'gbm'
    assert 'gbm' in catalog['projection_methods']
    rows = [{'symbol': 'TEST', 'timestamp': t.strftime('%Y-%m-%d'), 'open': float(v), 'high': float(v), 'low': float(v), 'close': float(v), 'volume': 1000}
            for t, v in gbm_close(n=700).items()]
    dataset = store.save_dataset({'symbol': 'TEST', 'interval': '1d', 'rows': rows}, source='test', kind='history')
    submitted = client.post('/v1/forecasts', json={'type': 'simulation', 'instrument': {'symbol': 'TEST', 'dataset_id': dataset},
                                                   'settings': {'model': 'garch', 'horizon': 40, 'paths': 800, 'origins': 3, 'compare': True}})
    assert submitted.status_code == 202, submitted.json
    deadline = monotonic() + 60
    while monotonic() < deadline:
        job = client.get(f"/v1/research/jobs/{submitted.json['id']}").json
        if job['status'] in ('succeeded', 'failed', 'cancelled'):
            break
        sleep(0.05)
    assert job['status'] == 'succeeded', job.get('error')
    result = job['result']
    assert result['type'] == 'simulation' and result['subject'] == 'TEST' and result['model'] == 'garch'
    assert result['estimates']['model_params']['persistence'] < 1 and len(result['comparison']) == len(S.MODELS)
    listing = client.get('/v1/forecasts').json['forecasts']
    assert listing[0]['type'] == 'simulation' and listing[0]['headline']['model'] == 'garch'
    assert client.post('/v1/forecasts', json={'type': 'simulation', 'instrument': {'symbol': 'TEST'}, 'settings': {'model': 'nope'}}).status_code == 400
