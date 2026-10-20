"""Multi-instrument context: cross-exchange availability, batch parity and point-in-time macro data."""
from __future__ import annotations

import io
import json

import numpy as np
import pandas as pd
import pytest

from quanterm.research import ResearchConfig, research_backtest
from quanterm.research.context import align, available_frame
from quanterm.strategies.pipeline import PipelineStrategy


def series(symbol: str, n: int = 260, seed: int = 1, drift: float = 0.0004, daily: bool = False) -> list[dict]:
    rng = np.random.default_rng(seed)
    close = 100 * np.exp(np.cumsum(rng.normal(drift, 0.012, n)))
    days = pd.date_range('2024-01-01', periods=n) if daily else pd.bdate_range('2024-01-01', periods=n)
    return [dict(symbol=symbol, timestamp=d.date().isoformat(), open=c, high=c * 1.01, low=c * 0.99, close=c, volume=1000.0) for d, c in zip(days, close)]


def decisions(days: list[str]) -> pd.DatetimeIndex:
    """US equity decision times: the 16:00 New York close."""
    return pd.DatetimeIndex([pd.Timestamp(f'{day} 16:00', tz='America/New_York').tz_convert('UTC') for day in days])


def test_each_venue_is_visible_only_after_its_close() -> None:
    days = ['2024-03-05', '2024-03-06']
    marker = lambda symbol: [dict(symbol=symbol, timestamp=day, open=i + 1.0, high=i + 1.0, low=i + 1.0, close=i + 1.0, volume=1.0) for i, day in enumerate(days)]
    frames = {symbol: available_frame(marker(symbol), symbol) for symbol in ('7203.T', 'BTC-USD', 'EURUSD=X', 'SPY')}
    seen = {symbol: frame['close'].tolist() for symbol, frame in align(frames, decisions(days)).items()}
    assert seen['7203.T'] == [1.0, 2.0], 'Tokyo closes before New York: same-day bar is visible'
    assert seen['SPY'] == [1.0, 2.0], 'same venue, same close'
    assert seen['BTC-USD'][0] != seen['BTC-USD'][0] and seen['BTC-USD'][1] == 1.0, "crypto's daily bar closes at midnight UTC: visible the next day"
    assert np.isnan(seen['EURUSD=X'][0]) and seen['EURUSD=X'][1] == 1.0, 'FX daily bars close at 17:00 New York, after the equity close'


RATIO = {'kind': 'pipeline', 'blocks': [
    {'id': 'rel', 'op': 'ratio', 'input': 'close', 'params': {'symbol': 'SPY', 'field': 'close'}},
    {'id': 'avg', 'op': 'sma', 'input': 'rel', 'params': {'window': 20}},
    {'id': 'strong', 'op': 'gt', 'input': 'rel', 'params': {'other': 'avg'}}], 'signal': {'entry': 'strong', 'mode': 'state'}}


def test_cross_instrument_pipeline_backtests_and_batch_matches_bar_by_bar(monkeypatch) -> None:
    primary, market = series('AAA', seed=2), series('SPY', seed=3)
    config = ResearchConfig('AAA', strategy_definition=RATIO)
    batch = research_backtest(primary, config, context={'SPY': market})
    assert batch['manifest']['context'][0]['symbol'] == 'SPY' and batch['fills']
    assert any('visible only once its session has closed' in note for note in batch['manifest']['assumptions'])
    monkeypatch.setattr(PipelineStrategy, 'precompute', lambda self, bars: None)
    reference = research_backtest(primary, config, context={'SPY': market})
    assert reference['manifest']['evaluation'] == 'per_bar' and batch['signals'] == reference['signals']


def test_future_context_data_never_changes_earlier_signals() -> None:
    primary, market = series('AAA', seed=2), series('SPY', seed=3)
    base = research_backtest(primary, ResearchConfig('AAA', strategy_definition=RATIO), context={'SPY': market})
    shocked = [dict(row, close=row['close'] * 3, open=row['open'] * 3, high=row['high'] * 3, low=row['low'] * 3) if i >= 150 else row for i, row in enumerate(market)]
    altered = research_backtest(primary, ResearchConfig('AAA', strategy_definition=RATIO), context={'SPY': shocked})
    cut = primary[150]['timestamp']
    before = lambda report: [s for s in report['signals'] if s['decision_time'][:10] < cut]
    assert before(base) == before(altered)


def test_missing_context_is_fetched_or_explained() -> None:
    primary, market = series('AAA', seed=2), series('SPY', seed=3)
    calls = []
    def fetch(symbol, start, end):
        calls.append((symbol, start, end))
        return {'rows': market, 'source': 'fake'}
    report = research_backtest(primary, ResearchConfig('AAA', strategy_definition=RATIO), fetch=fetch)
    assert calls == [('SPY', primary[0]['timestamp'], primary[-1]['timestamp'])] and report['manifest']['context'][0]['source'] == 'fake'
    with pytest.raises(ValueError, match='has no rows'):
        research_backtest(primary, ResearchConfig('AAA', strategy_definition=RATIO), context={'SPY': []})


def test_fred_values_are_first_releases_usable_after_publication(monkeypatch) -> None:
    from quanterm.feeds.connectors import from_fred, release_lag
    from quanterm.research.frame import frame_from_rows
    payload = {'observations': [{'date': '2024-01-01', 'value': '3.1', 'realtime_start': '2024-02-13'},
                                {'date': '2024-02-01', 'value': '3.2', 'realtime_start': '2024-03-12'}]}
    monkeypatch.setenv('FRED_API_KEY', 'test')
    seen = {}
    class Response(io.BytesIO):
        def __enter__(self): return self
        def __exit__(self, *_): return False
    def opener(request, timeout):
        seen['url'] = request.full_url
        return Response(json.dumps(payload).encode())
    data = from_fred('CPIAUCSL', opener=opener)
    assert 'output_type=4' in seen['url']
    assert [row['available_time'][:10] for row in data['rows']] == ['2024-02-14', '2024-03-13']
    frame = frame_from_rows(data['rows'])
    assert [day.date().isoformat() for day in frame.index] == ['2024-02-14', '2024-03-13'], 'research sees CPI when it was published'
    assert release_lag(['2024-01-01', '2024-02-01', '2024-03-01', '2024-04-01']) == 60
    assert release_lag(['2024-01-02', '2024-01-03', '2024-01-04', '2024-01-05']) == 1


def test_research_lab_sees_other_markets_only_after_they_close() -> None:
    from quanterm.research.context import point_in_time_panel
    from quanterm.research.frame import frame_from_rows
    days = ['2024-03-04', '2024-03-05', '2024-03-06']
    bars = lambda symbol: frame_from_rows([dict(symbol=symbol, timestamp=day, open=i + 1.0, high=i + 1.0, low=i + 1.0, close=i + 1.0, volume=1.0) for i, day in enumerate(days)])
    panel = {'7203.T': bars('7203.T'), 'SPY': bars('SPY')}
    from_tokyo = point_in_time_panel(panel, '7203.T')
    assert np.isnan(from_tokyo['SPY']['close'].iloc[0]) and from_tokyo['SPY']['close'].tolist()[1:] == [1.0, 2.0], 'New York closes after Tokyo: one session later'
    from_new_york = point_in_time_panel(panel, 'SPY')
    assert from_new_york['7203.T']['close'].tolist() == [1.0, 2.0, 3.0], 'Tokyo closed earlier the same day'


def test_research_lab_and_backtest_agree_on_cross_instrument_signals() -> None:
    from quanterm.research import lab
    primary, market = series('AAA', seed=2), series('SPY', seed=3)
    data = {'AAA': primary, 'SPY': market}
    request = lab.validate_evaluate({'instruments': ['AAA', 'SPY'], 'pipeline': {key: value for key, value in RATIO.items() if key != 'kind'},
                                     'start': primary[0]['timestamp'], 'end': primary[-1]['timestamp']})
    research = lab.run_evaluate(request, store=None, fetch=lambda symbol, start, end: {'rows': data[symbol], 'source': 'test'})
    lab_positions = [value for value in research['results'][0]['position']]
    report = research_backtest(primary, ResearchConfig('AAA', strategy_definition=RATIO), context={'SPY': market})
    by_day = {signal['decision_time'][:10]: signal['target_weight'] for signal in report['signals']}
    compared = [(lab_positions[i], by_day[row['timestamp']]) for i, row in enumerate(primary) if row['timestamp'] in by_day and lab_positions[i] is not None]
    assert compared and all(a == b for a, b in compared)
