"""Batch (one-pass) backtest evaluation must equal bar-by-bar replay exactly."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from quanterm.research import ResearchConfig, research_backtest
from quanterm.strategies.batch import causal_batch
from quanterm.strategies.model import ModelStrategy
from quanterm.strategies.pipeline import PipelineStrategy


def rows(n: int = 600, seed: int = 8) -> list[dict]:
    rng = np.random.default_rng(seed)
    close = 100 * np.exp(np.cumsum(rng.normal(0.0003, 0.013, n)))
    days = pd.bdate_range('2020-01-01', periods=n)
    return [dict(symbol='SYN', timestamp=d.date().isoformat(), open=c * 0.999, high=c * 1.01, low=c * 0.99, close=c, volume=1000.0) for d, c in zip(days, close)]


STATE = {'kind': 'pipeline', 'blocks': [
    {'id': 'fast', 'op': 'ema', 'input': 'close', 'params': {'span': 15}}, {'id': 'slow', 'op': 'sma', 'input': 'close', 'params': {'window': 60}},
    {'id': 'r', 'op': 'rank', 'input': 'close', 'params': {'window': 40}}, {'id': 'up', 'op': 'gt', 'input': 'fast', 'params': {'other': 'slow'}}],
    'signal': {'entry': 'up', 'mode': 'state'}, 'score': 'r'}
EVENT = {'kind': 'pipeline', 'blocks': [
    {'id': 'z', 'op': 'zscore', 'input': 'close', 'params': {'window': 20}}, {'id': 'dip', 'op': 'lt', 'input': 'z', 'params': {'value': -1.2}},
    {'id': 'rich', 'op': 'gt', 'input': 'z', 'params': {'value': 0.4}}], 'signal': {'entry': 'dip', 'exit': 'rich', 'mode': 'event'}}


@pytest.mark.parametrize('definition', [STATE, EVENT], ids=['state', 'event'])
@pytest.mark.parametrize('adjustment', ['total_return', 'raw'])
def test_pipeline_batch_matches_bar_by_bar(definition, adjustment, monkeypatch) -> None:
    data = rows()
    data[300]['split_ratio'] = 2.0  # raw mode: strategy sees adjusted bars, the book splits shares
    for row in data[:300]:
        for key in ('open', 'high', 'low', 'close'):
            row[key] *= 2
    config = ResearchConfig('SYN', strategy_definition=definition, adjustment=adjustment, commission_bps=3)
    batch = research_backtest(data, config)
    monkeypatch.setattr(PipelineStrategy, 'precompute', lambda self, bars: None)
    reference = research_backtest(data, config)
    assert batch['manifest']['evaluation'] == 'batch' and reference['manifest']['evaluation'] == 'per_bar'
    assert batch['signals'] == reference['signals'] and batch['fills'] == reference['fills']
    assert batch['metrics'] == reference['metrics']


def test_causal_batch_rejects_outputs_that_change_with_future_bars() -> None:
    values = np.arange(100, dtype=float)
    assert causal_batch(lambda end: values[:end], 100) is not None
    peeking = lambda end: np.arange(end, dtype=float) + end  # every value depends on the history length
    assert causal_batch(peeking, 100) is None
    assert causal_batch(lambda end: np.zeros(end + 1), 100) is None, 'misaligned output is not trusted'


def test_model_batch_matches_bar_by_bar(tmp_path, monkeypatch) -> None:
    from quanterm.ml.train import train, validate_request
    from quanterm.storage.research import ResearchStore
    monkeypatch.setenv('QUANTERM_MODEL_DIR', str(tmp_path / 'models'))
    store = ResearchStore(tmp_path / 'ml.sqlite3')
    data = rows(500)
    dataset = store.save_dataset({'symbol': 'SYN', 'interval': '1d', 'rows': data}, source='test', kind='history')
    pipeline = {'blocks': [{'id': 'r1', 'op': 'returns', 'input': 'close', 'params': {'periods': 1}}, {'id': 'r5', 'op': 'returns', 'input': 'close', 'params': {'periods': 5}}]}
    model = train(validate_request({'instruments': [{'symbol': 'SYN', 'dataset_id': dataset}], 'features_pipeline': pipeline, 'features': ['r1', 'r5'], 'label': {'type': 'direction', 'horizon': 5},
                   'model': {'type': 'logistic'}, 'validation': {'scheme': 'walk_forward', 'splits': 3}, 'threshold': 0.5, 'name': 'batch test'}), store=store)
    config = ResearchConfig('SYN', strategy_definition={'kind': 'model', 'model_id': model['model_id'], 'threshold': 0.5})
    batch = research_backtest(data, config)
    monkeypatch.setattr(ModelStrategy, 'precompute', lambda self, bars: None)
    reference = research_backtest(data, config)
    assert batch['manifest']['evaluation'] == 'batch'
    assert batch['fills'] == reference['fills'] and [s['reason'] for s in batch['signals']] == [s['reason'] for s in reference['signals']]


def test_native_rank_and_event_kernels_match_the_pandas_reference() -> None:
    from quanterm.research import blocks
    rng = np.random.default_rng(2)
    series = pd.Series(rng.normal(size=500))
    series.iloc[[10, 200, 201]] = np.nan
    reference = series.rolling(30).apply(lambda values: (values <= values[-1]).mean(), raw=True)
    pd.testing.assert_series_equal(blocks._rank(series, 30), reference, check_names=False)
    entry, exit_ = rng.random(500) < 0.05, rng.random(500) < 0.1
    state, held = [], 0.0
    for enter, leave in zip(entry, exit_):
        held = 0.0 if held and leave else 1.0 if (not held and enter) else held
        state.append(held)
    from quanterm import native
    assert native.event_positions(entry, exit_).tolist() == state


def test_signal_analysis_signs_forward_returns_by_the_decision() -> None:
    from quanterm.analytics.signals import analyze
    closes = [100, 110, 121, 110, 100, 90, 99, 108.9]
    times = [str(i) for i in range(8)]
    result = analyze(closes, times, [1.0, None, 0.0, None, -1.0, None, 0.0, None], horizons=(1, 2))
    kinds = [event['kind'] for event in result['events']]
    assert kinds == ['enter long', 'exit long', 'enter short', 'cover short']
    entry, exit_, short, cover = result['events']
    assert entry['forward']['1'] == pytest.approx(0.10), 'long gains when price rises'
    assert exit_['forward']['1'] == pytest.approx(1 - 110 / 121), 'exiting before a fall scores positive'
    assert short['forward']['1'] == pytest.approx(0.10), 'short gains when price falls 10%'
    assert cover['forward']['2'] is None, 'no data beyond the end'
    rows = {row['kind']: row for row in result['summary']}
    assert rows['enter short']['baseline']['1'] == pytest.approx(-result['baseline']['1'])
    assert rows['enter long']['1']['hit_rate'] == 1.0 and rows['enter long']['count'] == 1


def test_reports_include_signal_analysis() -> None:
    report = research_backtest(rows(300), ResearchConfig('SYN', fast=10, slow=40))
    analysis = report['signal_analysis']
    assert analysis['events'] and {row['kind'] for row in analysis['summary']} <= {'enter long', 'exit long'}
    assert analysis['events'][0]['kind'] == 'enter long' and set(analysis['events'][0]['forward']) == {'1', '5', '10', '20'}


def test_backtest_reports_exposure_and_beta() -> None:
    data = rows(400)
    holder = research_backtest(data, ResearchConfig('SYN', strategy='buy_and_hold'))['exposure']
    assert holder['beta'] == pytest.approx(1.0, abs=0.05) and holder['time_long'] > 0.99 and holder['time_short'] == 0
    assert holder['dollar_delta'] > 0 and holder['beta_adjusted_delta'] == pytest.approx(holder['dollar_delta'] * holder['beta'])
    trend = research_backtest(data, ResearchConfig('SYN', fast=10, slow=40))['exposure']
    assert trend['beta'] < holder['beta'] and trend['average_net'] < holder['average_net']
