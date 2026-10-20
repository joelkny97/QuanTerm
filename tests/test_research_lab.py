"""Research lab: block pipelines, causality, diagnostics, statistical tests, API jobs and strategy export."""
from time import monotonic, sleep

import numpy as np
import pandas as pd
import pytest

from quanterm.research import ResearchConfig, research_backtest
from quanterm.research.blocks import BLOCKS, evaluate, validate
from quanterm.research.diagnostics import diagnose
from quanterm.research.frame import frame_from_rows
from quanterm.research.stats import run_test
from quanterm.storage.research import ResearchStore
from services.api import create_app


def walk(seed: int, n: int = 400, drift: float = 0.0004, start: float = 100.0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    return start * np.exp(np.cumsum(drift + rng.normal(0, 0.01, n)))


def rows(symbol: str, closes: np.ndarray) -> list[dict]:
    days = pd.bdate_range('2024-01-01', periods=len(closes))
    return [{'symbol': symbol, 'timestamp': d.strftime('%Y-%m-%d'), 'open': float(c * 0.999), 'high': float(c * 1.01), 'low': float(c * 0.99), 'close': float(c), 'volume': 1000}
            for d, c in zip(days, closes)]


def panel() -> dict:
    a = walk(1)
    b = a * np.exp(np.random.default_rng(2).normal(0, 0.005, len(a)))  # cointegrated with a
    return {'AAA': frame_from_rows(rows('AAA', a)), 'BBB': frame_from_rows(rows('BBB', b)), 'CCC': frame_from_rows(rows('CCC', walk(3)))}


EVERY_OP = {'blocks': [
    {'id': 'r', 'op': 'returns', 'input': 'close', 'params': {'periods': 1}},
    {'id': 'lr', 'op': 'log_returns', 'input': 'close'},
    {'id': 'mom', 'op': 'momentum', 'input': 'close', 'params': {'window': 10}},
    {'id': 'fast', 'op': 'sma', 'input': 'close', 'params': {'window': 5}},
    {'id': 'slow', 'op': 'ema', 'input': 'close', 'params': {'span': 20}},
    {'id': 'sd', 'op': 'std', 'input': 'close', 'params': {'window': 10}},
    {'id': 'z', 'op': 'zscore', 'input': 'close', 'params': {'window': 20}},
    {'id': 'rsi', 'op': 'rsi', 'input': 'close', 'params': {'window': 14}},
    {'id': 'b', 'op': 'pctb', 'input': 'close', 'params': {'window': 20, 'k': 2}},
    {'id': 'vol', 'op': 'volatility', 'input': 'close', 'params': {'window': 20}},
    {'id': 'hi', 'op': 'rolling_max', 'input': 'high', 'params': {'window': 20}},
    {'id': 'lo', 'op': 'rolling_min', 'input': 'low', 'params': {'window': 20}},
    {'id': 'rk', 'op': 'rank', 'input': 'close', 'params': {'window': 30}},
    {'id': 'lg', 'op': 'lag', 'input': 'close', 'params': {'periods': 2}},
    {'id': 'df', 'op': 'diff', 'input': 'close'},
    {'id': 'ratio', 'op': 'ratio', 'input': 'close', 'params': {'symbol': 'BBB'}},
    {'id': 'spr', 'op': 'spread', 'input': 'close', 'params': {'symbol': 'BBB', 'window': 30}},
    {'id': 'cor', 'op': 'corr', 'input': 'close', 'params': {'symbol': 'CCC', 'window': 30}},
    {'id': 'bet', 'op': 'beta', 'input': 'close', 'params': {'symbol': 'CCC', 'window': 30}},
    {'id': 'ext', 'op': 'external', 'params': {'symbol': 'CCC', 'field': 'close'}},
    {'id': 'gap', 'op': 'sub', 'input': 'fast', 'params': {'other': 'slow'}},
    {'id': 'half', 'op': 'div', 'input': 'gap', 'params': {'value': 2}},
    {'id': 'sum', 'op': 'add', 'input': 'fast', 'params': {'other': 'slow'}},
    {'id': 'dbl', 'op': 'mul', 'input': 'gap', 'params': {'value': 2}},
    {'id': 'above', 'op': 'gt', 'input': 'fast', 'params': {'other': 'slow'}},
    {'id': 'cheap', 'op': 'lt', 'input': 'z', 'params': {'value': -1}},
    {'id': 'xup', 'op': 'cross_above', 'input': 'fast', 'params': {'other': 'slow'}},
    {'id': 'xdn', 'op': 'cross_below', 'input': 'fast', 'params': {'other': 'slow'}},
    {'id': 'mid', 'op': 'between', 'input': 'rsi', 'params': {'low': 30, 'high': 70}},
    {'id': 'both', 'op': 'all', 'params': {'inputs': ['above', 'mid']}},
    {'id': 'either', 'op': 'any', 'params': {'inputs': ['cheap', 'xup']}},
    {'id': 'calm', 'op': 'not', 'input': 'cheap'},
    {'id': 'pe', 'op': 'fundamental', 'params': {'metric': 'pe_ttm'}},
    {'id': 'ivol', 'op': 'options_metric', 'params': {'metric': 'atm_iv_30'}},
    {'id': 'buzz', 'op': 'news_metric', 'params': {'metric': 'buzz'}},
    {'id': 'since', 'op': 'days_since_event', 'params': {'event': 'earnings'}},
    {'id': 'fresh', 'op': 'event_window', 'params': {'event': 'earnings', 'sessions': 3}},
], 'signal': {'entry': 'xup', 'exit': 'xdn', 'mode': 'event'}, 'score': 'z'}


def test_catalog_covers_every_registered_block() -> None:
    assert {block['op'] for block in EVERY_OP['blocks']} == set(BLOCKS)


@pytest.mark.parametrize('pipeline, message', [
    ({'blocks': []}, '1–40 blocks'),
    ({'blocks': [{'id': 'x', 'op': 'nope'}]}, 'unknown operation'),
    ({'blocks': [{'id': 'close', 'op': 'sma'}]}, 'unique lowercase'),
    ({'blocks': [{'id': 'a', 'op': 'sma', 'input': 'b'}]}, 'earlier block'),
    ({'blocks': [{'id': 'a', 'op': 'sma', 'params': {'window': 0}}]}, 'between 1 and 1000'),
    ({'blocks': [{'id': 'a', 'op': 'gt', 'input': 'close', 'params': {'other': 'open', 'value': 1}}]}, 'either a series or a constant'),
    ({'blocks': [{'id': 'a', 'op': 'ratio', 'input': 'close', 'params': {'symbol': 'ZZZ'}}]}, 'add ZZZ'),
    ({'blocks': [{'id': 'a', 'op': 'sma'}], 'signal': {'entry': 'a'}}, 'condition block'),
    ({'blocks': [{'id': 'a', 'op': 'gt', 'params': {'other': 'open'}}], 'signal': {'entry': 'a', 'mode': 'event'}}, 'exit condition'),
    ({'blocks': [{'id': 'a', 'op': 'sma'}], 'code': 'import os'}, 'unknown pipeline fields'),
])
def test_invalid_pipelines_explain_the_problem(pipeline, message) -> None:
    with pytest.raises(ValueError, match=message):
        validate(pipeline, symbols={'AAA'})


def with_company(data: dict) -> dict:
    """Synthetic point-in-time company columns (as quanterm.research.company would build them)."""
    index = data['AAA'].index
    company = pd.DataFrame({'fa:pe_ttm': np.linspace(20, 30, len(index)), 'om:atm_iv_30': np.linspace(0.2, 0.3, len(index)), 'nw:buzz': np.linspace(0.5, 2.0, len(index)),
                            'ev:earnings': np.arange(len(index)) % 63}, index=index)
    return {**data, '__company__': company}


def test_every_block_is_causal() -> None:
    data = with_company(panel())
    pipeline = validate(EVERY_OP, symbols=set(data))
    full = evaluate(pipeline, data['AAA'], data)
    for cut in (60, 150, 399):
        partial = evaluate(pipeline, data['AAA'].iloc[:cut], data)
        pd.testing.assert_series_equal(partial.iloc[-1], full.iloc[cut - 1], check_names=False, rtol=1e-9)


def test_diagnostics_match_buy_and_hold_when_always_long() -> None:
    frame = panel()['AAA']
    always = pd.Series(1.0, index=frame.index)
    result = diagnose(frame['close'], always, frame['close'].pct_change())
    assert result['total_return'] == pytest.approx(result['benchmark_return'])
    assert result['signals'] == 1 and result['exposure'] == 1
    assert [h['horizon'] for h in result['horizons']] == [1, 5, 20]
    assert len(result['decay']) == 20 and len(result['curves']['equity']) == len(frame)


def test_statistical_tests_recover_known_structure() -> None:
    data = panel()
    rng = np.random.default_rng(7)
    ar = np.zeros(400)
    for t in range(1, 400):
        ar[t] = 0.8 * ar[t - 1] + rng.normal()
    reverting = {'MR': frame_from_rows(rows('MR', 100 + ar))}
    stationary = run_test('stationarity', reverting, {'transform': 'price'})['rows'][0]
    assert stationary['adf_p'] < 0.05 and stationary['half_life'] == pytest.approx(np.log(2) / 0.2, rel=0.5)
    pair = run_test('cointegration', {k: data[k] for k in ('AAA', 'BBB')}, {})['pairs'][0]
    assert pair['eg_p'] < 0.05 and pair['hedge_ratio'] == pytest.approx(1, abs=0.1)
    johansen = run_test('cointegration', data, {})['johansen']
    assert johansen['rank'] >= 1
    beta = run_test('regression', {k: data[k] for k in ('BBB', 'AAA')}, {})['coefficients'][1]
    assert beta['name'] == 'AAA' and beta['beta'] == pytest.approx(1, abs=0.15)
    acf = run_test('autocorrelation', {'AAA': data['AAA']}, {'nlags': 10})['rows'][0]
    assert len(acf['acf']) == 10
    clusters = run_test('clusters', data, {})
    assert set(clusters['symbols'][:2]) == {'AAA', 'BBB'} or set(clusters['symbols'][1:]) == {'AAA', 'BBB'}
    with pytest.raises(ValueError, match='at least two'):
        run_test('cointegration', {'AAA': data['AAA']}, {})


def test_pipeline_strategy_trades_like_the_builtin_moving_average() -> None:
    bars = rows('AAA', walk(11, 300))
    pipeline = {'kind': 'pipeline', 'blocks': [
        {'id': 'fast', 'op': 'sma', 'input': 'close', 'params': {'window': 10}},
        {'id': 'slow', 'op': 'sma', 'input': 'close', 'params': {'window': 30}},
        {'id': 'up', 'op': 'gt', 'input': 'fast', 'params': {'other': 'slow'}}], 'signal': {'entry': 'up', 'mode': 'state'}}
    custom = research_backtest(bars, ResearchConfig('AAA', strategy_definition=pipeline, commission_bps=5))
    builtin = research_backtest(bars, ResearchConfig('AAA', strategy='moving_average', fast=10, slow=30, commission_bps=5))
    assert custom['fills'] and custom['fills'] == builtin['fills']
    assert custom['metrics'] == builtin['metrics']


def wait(client, key):
    deadline = monotonic() + 15
    while monotonic() < deadline:
        job = client.get(f'/v1/research/jobs/{key}').json
        if job['status'] in ('succeeded', 'failed', 'cancelled'):
            return job
        sleep(.05)
    pytest.fail('research job did not finish')


def test_research_api_jobs_sessions_and_strategy_export(tmp_path) -> None:
    store = ResearchStore(tmp_path / 'lab.sqlite3')
    client = create_app(store=store).test_client()
    data = panel()
    ids = {symbol: store.save_dataset({'symbol': symbol, 'interval': '1d', 'rows': rows(symbol, frame['close'].to_numpy())}, source='test', kind='history') for symbol, frame in data.items()}
    instruments = [{'symbol': s, 'dataset_id': ids[s]} for s in ('AAA', 'BBB')]
    assert {b['op'] for b in client.get('/v1/research/blocks').json['blocks']} == set(BLOCKS)
    pipeline = {'blocks': [{'id': 'z', 'op': 'zscore', 'input': 'close', 'params': {'window': 20}}, {'id': 'cheap', 'op': 'lt', 'input': 'z', 'params': {'value': -1}},
                           {'id': 'spr', 'op': 'spread', 'input': 'close', 'params': {'symbol': 'BBB', 'window': 30}}], 'signal': {'entry': 'cheap'}, 'score': 'z'}
    assert client.post('/v1/research/evaluate', json={'instruments': instruments, 'pipeline': {'blocks': []}}).status_code == 400
    response = client.post('/v1/research/evaluate', json={'instruments': instruments, 'pipeline': pipeline})
    assert response.status_code == 202
    job = wait(client, response.json['id'])
    assert job['status'] == 'succeeded', job['error']
    first = job['result']['results'][0]
    assert first['symbol'] == 'AAA' and first['diagnostics']['ic'] is not None and job['result']['correlation']['symbols'] == ['AAA', 'BBB']
    assert {pane['id'] for pane in first['panes']} == {'z', 'spr'}
    stats = wait(client, client.post('/v1/research/stats', json={'instruments': instruments, 'test': 'cointegration'}).json['id'])
    assert stats['result']['pairs'][0]['eg_p'] < 0.05
    assert {job['kind'] for job in client.get('/v1/job-activity').json['jobs']} >= {'research_eval', 'research_stats'}

    session = client.post('/v1/research/sessions', json={'name': 'Mean reversion', 'mode': 'rules', 'state': {'instruments': instruments, 'pipeline': pipeline}}).json
    assert client.get('/v1/research/sessions').json['sessions'][0]['id'] == session['id']
    cross = client.post(f"/v1/research/sessions/{session['id']}/to-strategy", json={'name': 'Spread reversion'})
    assert cross.status_code == 201 and [b['id'] for b in cross.json['definition']['blocks']] == [b['id'] for b in pipeline['blocks']], 'cross-instrument pipelines are backtestable'
    single = {**pipeline, 'blocks': pipeline['blocks'][:2]}
    client.patch(f"/v1/research/sessions/{session['id']}", json={'state': {'instruments': instruments, 'pipeline': single}})
    strategy = client.post(f"/v1/research/sessions/{session['id']}/to-strategy", json={'name': 'Z-score dip'}).json
    assert strategy['mode'] == 'single' and strategy['definition']['kind'] == 'pipeline'
    report = client.post('/v1/backtests', json={'rows': rows('AAA', data['AAA']['close'].to_numpy()), 'config': {'symbol': 'AAA', 'strategy_id': strategy['id']}}).json
    assert report['manifest']['config']['strategy'] == 'pipeline' and report['fills']
    assert client.delete(f"/v1/research/sessions/{session['id']}").status_code == 200
    assert client.get(f"/v1/research/sessions/{session['id']}").status_code == 404


def test_fetched_history_is_saved_for_reuse(tmp_path) -> None:
    from quanterm.research.lab import run_evaluate, validate_evaluate
    store = ResearchStore(tmp_path / 'fetch.sqlite3')
    calls = []
    def fetch(symbol, start, end):
        calls.append(symbol)
        return {'symbol': symbol, 'interval': '1d', 'source': 'yahoo_daily', 'rows': rows(symbol, walk(5, 120))}
    request = validate_evaluate({'instruments': ['SPY'], 'start': '2024-01-01', 'end': '2024-12-31', 'pipeline': {'blocks': [{'id': 'm', 'op': 'momentum', 'input': 'close'}]}})
    result = run_evaluate(request, store=store, fetch=fetch)
    saved = result['results'][0]['source']['dataset_id']
    assert calls == ['SPY'] and store.dataset(saved)['symbol'] == 'SPY'
    assert result['results'][0]['diagnostics'] is None, 'no signal → no diagnostics'


def test_default_fetch_clamps_end_date_to_exchange_today(monkeypatch) -> None:
    from quanterm.research import lab
    seen = {}
    class Hub:
        def history(self, payload):
            seen.update(payload)
            return {'rows': []}
    monkeypatch.setattr('quanterm.feeds.workspace.ResearchDataHub', Hub)
    with pytest.raises(ValueError, match='no completed daily bars'):
        lab.default_fetch('SPY', '2020-01-01', '2999-01-01')
    assert seen['end'] < '2999-01-01' and seen['start'] == '2020-01-01'


def test_long_ranges_are_fetched_in_provider_sized_chunks(monkeypatch) -> None:
    from datetime import date
    from quanterm.research import lab
    calls = []
    class Hub:
        def history(self, payload):
            calls.append((payload['start'], payload['end']))
            assert (date.fromisoformat(payload['end']) - date.fromisoformat(payload['start'])).days <= 2800
            day = payload['start']
            bar = lambda stamp, price: {'symbol': 'SPY', 'timestamp': stamp, 'open': price, 'high': price, 'low': price, 'close': price, 'volume': 1}
            return {'source': 'yahoo_daily', 'rows': [bar(day, 1.0), bar(payload['end'], 2.0)]}
    monkeypatch.setattr('quanterm.feeds.workspace.ResearchDataHub', Hub)
    result = lab.default_fetch('SPY', '2000-01-01', '2020-01-01')
    assert len(calls) == 3 and calls[-1][0] == '2000-01-01'
    stamps = [row['timestamp'] for row in result['rows']]
    assert stamps == sorted(set(stamps)) and stamps[0] == '2000-01-01'
