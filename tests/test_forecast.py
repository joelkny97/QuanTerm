"""Projections, price forecasts and stress tests."""
from time import monotonic, sleep

import numpy as np
import pandas as pd
import pytest

from quanterm import forecast as tools
from quanterm.forecast import forecasts, projections, scenarios
from quanterm.native import block_bootstrap_indices_numpy, path_max_drawdowns_numpy
from quanterm.research import ResearchConfig
from quanterm.storage.research import ResearchStore
from services.api import create_app


def gbm(n=600, drift=0.0003, vol=0.01, seed=3, start='2015-01-01'):
    rng = np.random.default_rng(seed)
    close = 100 * np.exp(np.cumsum(drift + rng.normal(0, vol, n)))
    return pd.Series(close, index=pd.bdate_range(start, periods=n))


def rows(series, symbol='TEST'):
    return [{'symbol': symbol, 'timestamp': t.strftime('%Y-%m-%d'), 'open': float(v), 'high': float(v * 1.005), 'low': float(v * 0.995), 'close': float(v), 'volume': 1000} for t, v in series.items()]


def test_block_bootstrap_indices_form_wrapped_blocks_with_the_requested_mean_length():
    idx = block_bootstrap_indices_numpy(50, 200, 300, 10, seed=1)
    assert idx.shape == (200, 300) and idx.min() >= 0 and idx.max() < 50
    continuing = (idx[:, 1:] == (idx[:, :-1] + 1) % 50).mean()
    assert continuing == pytest.approx(0.9, abs=0.02), 'restart probability is 1/block'


def test_path_drawdowns_match_a_simple_loop():
    returns = np.random.default_rng(2).normal(0, 0.02, (30, 100))
    expected = []
    for path in returns:
        equity, peak, worst = 1.0, 1.0, 0.0
        for r in path:
            equity *= 1 + r; peak = max(peak, equity); worst = max(worst, 1 - equity / peak)
        expected.append(worst)
    np.testing.assert_allclose(path_max_drawdowns_numpy(returns), expected)


@pytest.mark.parametrize('method', projections.METHODS)
def test_projections_are_reproducible_and_ordered(method):
    returns = np.random.default_rng(4).normal(0.0005, 0.01, 500)
    spec = projections.validate({'method': method, 'horizon': 126, 'paths': 1000, 'seed': 11})
    first, second = projections.project(returns, spec), projections.project(returns, spec)
    assert first['final'] == second['final']
    fan = first['fan']
    assert all(fan['5'][-1] <= fan['50'][-1] <= fan['95'][-1] for _ in [0])
    assert first['final']['cvar95'] <= first['final']['var95'] <= first['final']['median']
    assert 0 <= first['drawdown']['p_exceed'] <= 1 and len(first['sample_paths']) == 20
    winners = projections.project(np.full(100, 0.01), projections.validate({'method': method, 'horizon': 20, 'paths': 200}))
    assert winners['final']['p_loss'] <= 0.05
    with pytest.raises(ValueError, match='5 million'):
        projections.validate({'horizon': 2520, 'paths': 20000})


def test_forecast_intervals_cover_outcomes_and_report_accuracy():
    close = gbm(n=700)
    result = forecasts.forecast(close, forecasts.validate({'model': 'drift', 'horizon': 10, 'origins': 20}))
    path = result['forecast']
    assert len(path['median']) == 10 and all(path['lo95'][i] <= path['lo80'][i] <= path['median'][i] <= path['hi80'][i] <= path['hi95'][i] for i in range(10))
    assert result['accuracy']['coverage95'] >= 0.8
    assert result['forecast']['timestamps'][0] > result['history']['timestamps'][-1]
    for model, params in (('arima', {'p': 1, 'd': 1, 'q': 0}), ('ets', {'damped': 1}), ('gbm_quantile', {'lags': 5})):
        value = forecasts.forecast(close, forecasts.validate({'model': model, 'horizon': 5, 'origins': 2, 'params': params}))
        assert value['expected_return'] is not None and value['accuracy']['origins'] >= 1, model
    with pytest.raises(ValueError, match='120 bars'):
        forecasts.forecast(close.iloc[:50], forecasts.validate({'model': 'drift'}))


def test_crisis_replay_reports_unavailable_windows():
    history = gbm(n=4000, start='2008-01-01')
    def fetch(symbol, start, end):
        return {'rows': rows(history[(history.index >= start) & (history.index <= end)], symbol)}
    spec = scenarios.validate_replay({'symbol': 'TEST', 'episodes': ['dotcom', 'covid', 'rates_2022'], 'config': {'strategy': 'moving_average', 'fast': 10, 'slow': 30}})
    result = scenarios.replay(spec, config_builder=lambda config, symbol: ResearchConfig(symbol=symbol, **config), fetch=fetch)
    by_key = {e['episode']: e for e in result['episodes']}
    assert by_key['dotcom']['available'] is False
    assert by_key['covid']['available'] and by_key['covid']['curve']['timestamps'][0] >= '2020-02-19'
    assert by_key['rates_2022']['benchmark_drawdown'] >= 0


def test_portfolio_shocks_by_asset_class_and_beta():
    summary = {'totals': {'equity': '10000'}, 'positions': [
        {'book': 'A', 'symbol': 'SPY', 'kind': 'etf', 'market_value': '4000'}, {'book': 'A', 'symbol': 'BTC-USD', 'kind': 'crypto', 'market_value': '1000'}]}
    shocked = scenarios.portfolio_shock(summary, scenarios.validate_shock({'mode': 'asset_class', 'shocks': {'etf': -0.2, 'crypto': -0.5}}))
    assert shocked['total_pnl'] == pytest.approx(-1300) and shocked['equity_after'] == pytest.approx(8700)
    beta = scenarios.portfolio_shock(summary, scenarios.validate_shock({'mode': 'beta', 'benchmark_shock': -0.1}), betas={'SPY': 1.0})
    assert beta['total_pnl'] == pytest.approx(-400) and beta['rows'][1]['pnl'] is None
    with pytest.raises(ValueError):
        scenarios.validate_shock({'mode': 'asset_class', 'shocks': {'bonds': -0.1}})


def wait(client, key):
    deadline = monotonic() + 60
    while monotonic() < deadline:
        job = client.get(f'/v1/research/jobs/{key}').json
        if job['status'] in ('succeeded', 'failed', 'cancelled'):
            return job
        sleep(0.05)
    pytest.fail('forecast job did not finish')


def test_forecast_api_projects_a_saved_backtest_and_forecasts_a_dataset(tmp_path):
    store = ResearchStore(tmp_path / 'f.sqlite3')
    client = create_app(store=store).test_client()
    history = rows(gbm(n=400))
    client.post('/v1/backtests', json={'rows': history, 'config': {'symbol': 'TEST', 'strategy': 'buy_and_hold'}})
    report_id = client.get('/v1/reports').json['reports'][0]['id']
    assert client.post('/v1/forecasts', json={'type': 'projection', 'source': {'kind': 'report', 'id': 'x' * 32}}).status_code == 202
    job = wait(client, client.post('/v1/forecasts', json={'type': 'projection', 'source': {'kind': 'report', 'id': report_id}, 'settings': {'paths': 500, 'horizon': 60}}).json['id'])
    assert job['status'] == 'succeeded', job['error']
    assert job['result']['subject'] == 'TEST · buy_and_hold' and len(job['result']['fan']['50']) == 60
    dataset = store.save_dataset({'symbol': 'TEST', 'interval': '1d', 'rows': history}, source='test', kind='history')
    predicted = wait(client, client.post('/v1/forecasts', json={'type': 'forecast', 'instrument': {'symbol': 'TEST', 'dataset_id': dataset}, 'settings': {'model': 'drift', 'horizon': 10, 'origins': 3}}).json['id'])
    assert predicted['status'] == 'succeeded', predicted['error']
    listing = client.get('/v1/forecasts').json['forecasts']
    assert {row['type'] for row in listing} == {'projection', 'forecast'} and listing[0]['headline']['horizon'] == 10
    assert client.get(f"/v1/forecasts/{listing[0]['id']}").json['model'] == 'drift'
    assert client.post('/v1/forecasts', json={'type': 'replay', 'symbol': 'TEST', 'config': {'strategy_id': 'f' * 32}}).status_code == 400
    assert client.get('/v1/forecasts/catalog').json['episodes'][0]['key'] == 'dotcom'
