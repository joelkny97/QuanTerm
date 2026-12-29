"""Frontier optimizer: estimators, random portfolios, the solved frontier, the holdout and fresh data."""
from __future__ import annotations

from time import monotonic, sleep

import numpy as np
import pandas as pd
import pytest

from quanterm.portfolio import frontier as F

DRIFTS = {'AAA': 0.0006, 'BBB': 0.0003, 'CCC': 0.0001, 'DDD': 0.0004}
VOLS = {'AAA': 0.016, 'BBB': 0.012, 'CCC': 0.009, 'DDD': 0.02}


def bars(symbol: str, start: str = '2022-01-03', end: str = '2024-12-31', seed: int = 0) -> list[dict]:
    days = pd.bdate_range(start, end)
    rng = np.random.default_rng(seed + sum(map(ord, symbol)))
    close = 100 * np.cumprod(1 + rng.normal(DRIFTS.get(symbol, 0.0003), VOLS.get(symbol, 0.012), len(days)))
    return [dict(symbol=symbol, timestamp=d.date().isoformat(), open=c, high=c, low=c, close=float(c), volume=1000.0) for d, c in zip(days, close)]


def fake_fetch(symbol: str, start: str, end: str) -> dict:
    return {'rows': bars(symbol), 'source': 'fake', 'fetched_at': '2025-01-01T00:00:00Z'}


def request(**extra) -> dict:
    return F.validate({'instruments': list(DRIFTS), 'start': '2022-01-01', 'end': '2024-12-31', 'risk_free': 0.02, **extra})


def in_bounds(weights, low: float, high: float) -> bool:
    w = np.asarray(weights, dtype=float)
    return abs(w.sum() - 1) < 1e-5 and (w >= low - 1e-6).all() and (w <= high + 1e-6).all()  # weights are rounded to 6 places


# Estimators --------------------------------------------------------------------------------------
def test_ledoit_wolf_is_psd_and_matches_the_reference() -> None:
    rng = np.random.default_rng(1)
    x = rng.normal(0, 0.01, size=(300, 6)) + rng.normal(0, 0.01, size=(300, 1))
    cov, intensity = F.ledoit_wolf(x)
    assert 0 <= intensity <= 1 and np.linalg.eigvalsh(cov).min() > 0
    sklearn = pytest.importorskip('sklearn.covariance')
    reference, reference_intensity = sklearn.ledoit_wolf(x)
    assert np.allclose(cov, reference) and intensity == pytest.approx(reference_intensity)


def test_james_stein_pulls_means_toward_their_average() -> None:
    mean = np.array([0.001, 0.0, -0.001])
    shrunk, intensity = F.james_stein(mean, np.eye(3) * 1e-4, sessions=250)
    assert 0 < intensity <= 1 and shrunk.mean() == pytest.approx(mean.mean())
    assert np.abs(shrunk - mean.mean()).max() < np.abs(mean - mean.mean()).max()


def test_max_return_lp_fills_the_best_assets_first() -> None:
    w = F.max_return_weights(np.array([0.1, 0.3, 0.2]), 0.0, 0.5)
    assert w.tolist() == [0.0, 0.5, 0.5]
    w = F.max_return_weights(np.array([0.1, 0.3, 0.2]), -0.2, 0.8)
    assert np.allclose(w, [-0.2, 0.8, 0.4]) and in_bounds(w, -0.2, 0.8)


# Random portfolios -------------------------------------------------------------------------------
@pytest.mark.parametrize('low,high', [(0.0, 1.0), (0.0, 0.35), (-0.5, 0.6)])
def test_random_portfolios_respect_the_bounds_and_the_seed(low: float, high: float) -> None:
    cloud = F.random_weights(4, 2000, low, high, seed=3)
    assert all(in_bounds(row, low, high) for row in cloud)
    assert np.array_equal(cloud, F.random_weights(4, 2000, low, high, seed=3))
    assert not np.array_equal(cloud, F.random_weights(4, 2000, low, high, seed=4))
    assert cloud.std(axis=0).min() > 0.01  # a spread, not one corner


def test_projection_is_onto_the_bounded_simplex() -> None:
    projected = F.project(np.array([[0.9, 0.9, -0.5], [0.2, 0.2, 0.2]]), 0.0, 0.6)
    assert all(in_bounds(row, 0.0, 0.6) for row in projected)
    assert np.allclose(projected[1], [1 / 3] * 3)


# Frontier ----------------------------------------------------------------------------------------
@pytest.mark.parametrize('extra', [{}, {'max_weight': 0.4}, {'allow_short': True}, {'returns': 'historical', 'covariance': 'sample'}])
def test_frontier_dominates_random_portfolios(extra: dict) -> None:
    req = request(**extra)
    out = F.frontier(req, fetch=fake_fetch)
    low, high, ports = req['min_weight'], req['max_weight'], out['portfolios']
    for key in ('min_variance', 'max_sharpe', 'equal_weight', 'best_random'):
        assert in_bounds([ports[key]['weights'].get(s, 0) for s in out['universe']], low, high), key
    assert ports['max_sharpe']['sharpe'] >= ports['best_random']['sharpe'] - 1e-9
    assert ports['max_sharpe']['sharpe'] >= max(p['sharpe'] for p in out['frontier']) - 1e-6
    assert ports['max_sharpe']['sharpe'] >= out['random']['sharpe_range'][1] - 1e-9
    vols = [p['volatility'] for p in out['frontier']]
    assert ports['min_variance']['volatility'] == pytest.approx(min(vols))
    assert all(b >= a - 1e-6 for a, b in zip(vols, vols[1:]))  # risk rises with the target return
    assert min(out['random']['volatility']) >= ports['min_variance']['volatility'] - 1e-6
    assert len(out['random']['volatility']) == len(out['random']['sharpe']) == out['random']['plotted'] <= F.PLOTTED_RANDOM


def test_holdout_comes_after_estimation_and_scores_every_portfolio() -> None:
    out = F.frontier(request(current_weights={'AAA': 2, 'BBB': 2}), fetch=fake_fetch)
    window = out['window']
    assert window['estimation'][1] < window['holdout'][0] and window['holdout_sessions'] > 100
    assert out['portfolios']['current']['weights'] == {'AAA': 0.5, 'BBB': 0.5}
    for item in out['portfolios'].values():
        assert set(item['holdout']) == {'total_return', 'annual_return', 'volatility', 'sharpe', 'max_drawdown'}
        assert sum(item["risk_share"].values()) == pytest.approx(1, abs=1e-5)
    no_holdout = F.frontier(request(holdout_fraction=0), fetch=fake_fetch)
    assert no_holdout['window']['holdout'] is None and any('in-sample' in note for note in no_holdout['notes'])


def test_results_are_reproducible() -> None:
    first, second = F.frontier(request(), fetch=fake_fetch), F.frontier(request(), fetch=fake_fetch)
    assert first['random'] == second['random'] and first['portfolios'] == second['portfolios']


# Validation --------------------------------------------------------------------------------------
@pytest.mark.parametrize('payload,message', [
    ({'instruments': ['AAA']}, 'choose 2'),
    ({'instruments': ['AAA', 'AAA']}, 'listed twice'),
    ({'instruments': ['AAA', 'BBB'], 'max_weight': 0.3}, 'cannot be fully invested'),
    ({'instruments': ['AAA', 'BBB'], 'returns': 'oracle'}, 'returns must be'),
    ({'instruments': ['AAA', 'BBB'], 'start': '2024-01-01', 'end': '2023-01-01'}, 'start must be before end'),
    ({'instruments': ['AAA', 'BBB'], 'current_weights': {'ZZZ': 1}}, 'outside the universe'),
    ({'instruments': ['AAA', 'BBB'], 'simulations': 50}, 'simulations'),
    ({'instruments': ['AAA', 'BBB'], 'min_weight': -0.2}, 'min_weight'),
    ({'instruments': ['AAA', 'BBB'], 'surprise': 1}, 'unknown fields'),
])
def test_validation_rejects_bad_requests(payload: dict, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        F.validate(payload)


def test_too_little_history_is_rejected() -> None:
    short = lambda symbol, start, end: {'rows': bars(symbol, start='2024-09-02'), 'source': 'fake'}  # noqa: E731
    with pytest.raises(ValueError, match='common sessions'):
        F.frontier(request(), fetch=short)


# Fresh data --------------------------------------------------------------------------------------
def test_stale_history_is_refetched_then_rejected_unless_allowed() -> None:
    stale = lambda symbol, start, end: {'rows': bars(symbol), 'source': 'cache', 'stale': True}  # noqa: E731
    calls = []

    def refetch(symbol, start, end):
        calls.append(symbol)
        return {'rows': bars(symbol), 'source': 'provider'}
    out = F.frontier(request(), fetch=stale, refetch=refetch)
    assert calls == list(DRIFTS) and all(item['refreshed'] and not item['stale'] for item in out['provenance'])
    with pytest.raises(ValueError, match='not fresh after a forced refresh'):
        F.frontier(request(), fetch=stale, refetch=stale)
    allowed = F.frontier(request(allow_stale_data=True), fetch=stale, refetch=stale)
    assert all(item['stale'] for item in allowed['provenance']) and any('not fresh' in note for note in allowed['notes'])


# API ---------------------------------------------------------------------------------------------
def test_frontier_api_runs_a_job_from_saved_datasets(tmp_path) -> None:
    from quanterm.storage import ResearchStore
    from services.api import create_app
    store = ResearchStore(str(tmp_path / 'api.sqlite3'))
    ids = {symbol: store.save_dataset({'symbol': symbol, 'interval': '1d', 'rows': bars(symbol)}, source='test', kind='history') for symbol in DRIFTS}
    client = create_app(store=store).test_client()
    catalog = client.get('/v1/research/frontier/catalog').json
    assert catalog['max_universe'] == F.MAX_UNIVERSE and 'ledoit_wolf' in catalog['covariance']
    job = client.post('/v1/research/frontier', json={'instruments': [{'symbol': s, 'dataset_id': i} for s, i in ids.items()],
                                                     'start': '2022-01-01', 'end': '2024-12-31', 'simulations': 500})
    assert job.status_code == 202, job.json
    deadline = monotonic() + 30
    while monotonic() < deadline:
        state = client.get(f"/v1/research/jobs/{job.json['id']}").json
        if state['status'] in ('succeeded', 'failed'):
            break
        sleep(0.05)
    assert state['status'] == 'succeeded', state.get('error')
    result = state['result']
    assert result['kind'] == 'frontier' and result['random']['count'] == 500
    assert all(item['source'] == 'saved dataset' for item in result['provenance'])
    assert client.post('/v1/research/frontier', json={'instruments': ['AAA']}).status_code == 400
