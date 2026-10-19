"""Strategy SDK: discovery, contract checks, research evaluation and backtesting custom modules."""
import textwrap
from time import monotonic, sleep

import numpy as np
import pandas as pd
import pytest

from quanterm.research import ResearchConfig, research_backtest
from quanterm.sdk import loader
from quanterm.sdk.check import check
from quanterm.storage.research import ResearchStore
from services.api import create_app

MODULES = {
    'trend.py': '''
        from dataclasses import dataclass
        from quanterm.sdk import Strategy

        class SmaCross(Strategy):
            name = "SMA cross"
            @dataclass
            class Params:
                fast: int = 10
                slow: int = 30
            def features(self, panel):
                close = panel.close()
                return {"fast": close.rolling(self.params.fast).mean(), "slow": close.rolling(self.params.slow).mean()}
            def signals(self, panel):
                f = self.features(panel)
                return (f["fast"] > f["slow"]).astype(float).where(f["slow"].notna())
    ''',
    'cheat.py': '''
        from quanterm.sdk import Strategy

        class PeekAhead(Strategy):
            name = "Peeks at tomorrow"
            def signals(self, panel):
                close = panel.close()
                return (close.shift(-1) > close).astype(float)
    ''',
    'loud.py': '''
        from quanterm.sdk import Strategy

        class Leveraged(Strategy):
            def signals(self, panel):
                return panel.close() * 0 + 3.0
    ''',
    'pair.py': '''
        from quanterm.sdk import Strategy

        class RelativeStrength(Strategy):
            universe = ("BBB",)
            def signals(self, panel):
                ratio = panel.close() / panel.close("BBB")
                return (ratio > ratio.rolling(20).mean()).astype(float).where(ratio.rolling(20).mean().notna())
    ''',
    'broken.py': 'def oops(:\n',
}


@pytest.fixture(autouse=True)
def strategies(tmp_path, monkeypatch):
    folder = tmp_path / 'user_strategies'
    folder.mkdir()
    for name, source in MODULES.items():
        (folder / name).write_text(textwrap.dedent(source))
    monkeypatch.setenv('QUANTERM_STRATEGY_PATH', str(folder))
    loader.discover(reload=True)
    return folder


def rows(symbol='AAA', n=320, seed=5):
    close = 100 * np.exp(np.cumsum(np.random.default_rng(seed).normal(0.0004, 0.012, n)))
    days = pd.bdate_range('2023-01-02', periods=n)
    return [{'symbol': symbol, 'timestamp': d.strftime('%Y-%m-%d'), 'open': float(c * 0.999), 'high': float(c * 1.01), 'low': float(c * 0.99), 'close': float(c), 'volume': 1000} for d, c in zip(days, close)]


def test_discovery_lists_strategies_and_load_errors():
    found = loader.discover()
    assert set(found['strategies']) == {'trend:SmaCross', 'cheat:PeekAhead', 'loud:Leveraged', 'pair:RelativeStrength'}
    assert 'broken.py' in found['errors'] and 'SyntaxError' in found['errors']['broken.py']
    described = loader.describe(found['strategies']['trend:SmaCross'])
    assert described['name'] == 'SMA cross' and [p['name'] for p in described['params']] == ['fast', 'slow']
    with pytest.raises(ValueError, match='module:ClassName'):
        loader.get('../etc/passwd')


def test_contract_checks_catch_lookahead_and_bad_weights():
    assert check(loader.get('trend:SmaCross'))['passed']
    cheat = {item['name']: item for item in check(loader.get('cheat:PeekAhead'))['checks']}
    assert not cheat['no lookahead']['passed'] and 'change when bars after' in cheat['no lookahead']['detail']
    loud = {item['name']: item for item in check(loader.get('loud:Leveraged'))['checks']}
    assert not loud['range']['passed']
    assert check(loader.get('pair:RelativeStrength'))['passed'], 'universe instruments are part of the synthetic panel'
    bad = check(loader.get('trend:SmaCross'), {'fast': 'ten'})
    assert not bad['passed'] and bad['checks'][0]['name'] == 'parameters'


def test_custom_strategy_trades_like_the_builtin_moving_average():
    bars = rows()
    custom = research_backtest(bars, ResearchConfig('AAA', strategy_definition={'kind': 'custom', 'key': 'trend:SmaCross', 'params': {'fast': 10, 'slow': 30}}, commission_bps=5))
    builtin = research_backtest(bars, ResearchConfig('AAA', strategy='moving_average', fast=10, slow=30, commission_bps=5))
    assert custom['fills'] and custom['fills'] == builtin['fills']
    paired = research_backtest(bars, ResearchConfig('AAA', strategy_definition={'kind': 'custom', 'key': 'pair:RelativeStrength'}), context={'BBB': rows('BBB', seed=6)})
    assert paired['manifest']['context'][0]['symbol'] == 'BBB' and paired['manifest']['evaluation'] == 'batch' and paired['fills']


def wait(client, key):
    deadline = monotonic() + 30
    while monotonic() < deadline:
        job = client.get(f'/v1/research/jobs/{key}').json
        if job['status'] in ('succeeded', 'failed', 'cancelled'):
            return job
        sleep(0.05)
    pytest.fail('custom job did not finish')


def test_sdk_api_lists_checks_evaluates_and_saves(tmp_path):
    store = ResearchStore(tmp_path / 'sdk.sqlite3')
    client = create_app(store=store).test_client()
    listing = client.get('/v1/sdk/strategies').json
    assert {s['key'] for s in listing['strategies']} >= {'trend:SmaCross'} and listing['errors'][0]['file'] == 'broken.py'
    assert client.post('/v1/sdk/check', json={'key': 'cheat:PeekAhead'}).json['passed'] is False
    a = store.save_dataset({'symbol': 'AAA', 'interval': '1d', 'rows': rows()}, source='test', kind='history')
    b = store.save_dataset({'symbol': 'BBB', 'interval': '1d', 'rows': rows('BBB', seed=6)}, source='test', kind='history')
    missing = client.post('/v1/sdk/evaluate', json={'key': 'pair:RelativeStrength', 'instruments': [{'symbol': 'AAA', 'dataset_id': a}]})
    assert missing.status_code == 400 and 'BBB' in missing.json['error']
    job = wait(client, client.post('/v1/sdk/evaluate', json={'key': 'pair:RelativeStrength', 'instruments': [{'symbol': 'AAA', 'dataset_id': a}, {'symbol': 'BBB', 'dataset_id': b}]}).json['id'])
    assert job['status'] == 'succeeded', job['error']
    assert job['result']['custom']['key'] == 'pair:RelativeStrength' and job['result']['results'][0]['diagnostics']['signals'] > 0
    trend = wait(client, client.post('/v1/sdk/evaluate', json={'key': 'trend:SmaCross', 'params': {'fast': 5}, 'instruments': [{'symbol': 'AAA', 'dataset_id': a}]}).json['id'])
    assert {pane['id'] for pane in trend['result']['results'][0]['panes']} == {'fast', 'slow'}
    saved = client.post('/v1/sdk/to-strategy', json={'key': 'trend:SmaCross', 'params': {'fast': 5}, 'name': 'SDK trend'}).json
    assert saved['definition'] == {'kind': 'custom', 'key': 'trend:SmaCross', 'params': {'fast': 5}}
    report = client.post('/v1/backtests', json={'rows': rows(), 'config': {'symbol': 'AAA', 'strategy_id': saved['id']}}).json
    assert report['manifest']['config']['strategy'] == 'custom' and report['fills']
    assert client.post('/v1/sdk/to-strategy', json={'key': 'trend:SmaCross', 'params': {'nope': 1}}).status_code == 400


def test_backtests_batch_causal_strategies_and_replay_lookahead_bar_by_bar(monkeypatch):
    from quanterm.strategies.custom import CustomStrategy
    bars = rows(n=400)
    config = ResearchConfig('AAA', strategy_definition={'kind': 'custom', 'key': 'trend:SmaCross', 'params': {'fast': 10, 'slow': 30}}, commission_bps=5)
    batch = research_backtest(bars, config)
    assert batch['manifest']['evaluation'] == 'batch'
    cheat = research_backtest(bars, ResearchConfig('AAA', strategy_definition={'kind': 'custom', 'key': 'cheat:PeekAhead'}))
    assert cheat['manifest']['evaluation'] == 'per_bar', 'prefix check detects lookahead and falls back to exact replay'
    monkeypatch.setattr(CustomStrategy, 'precompute', lambda self, bars: None)
    reference = research_backtest(bars, config)
    assert reference['manifest']['evaluation'] == 'per_bar'
    assert batch['fills'] == reference['fills'] and batch['signals'] == reference['signals']
