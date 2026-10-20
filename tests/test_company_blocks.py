"""Fundamentals and events as research blocks: point-in-time loading, lab and backtest use."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from quanterm.research import ResearchConfig, research_backtest
from quanterm.research.blocks import company_needs, validate
from quanterm.research.company import company_frame, sessions_since


def rows(n: int = 120) -> list[dict]:
    close = 100 * np.exp(np.cumsum(np.random.default_rng(4).normal(0.0005, 0.01, n)))
    days = pd.bdate_range('2024-01-01', periods=n)
    return [dict(symbol='ACME', timestamp=d.date().isoformat(), open=c, high=c * 1.01, low=c * 0.99, close=c, volume=1000.0) for d, c in zip(days, close)]


class Fundamentals:
    """pe_ttm steps from 30 to 15 when a filing becomes usable on 2024-03-01."""
    def __init__(self) -> None:
        self.calls = 0

    def daily(self, symbol, index, price_rows=None, **_):
        self.calls += 1
        index = pd.DatetimeIndex(index)
        cheap = index >= pd.Timestamp('2024-03-01', tz='UTC')
        return pd.DataFrame({'pe_ttm': np.where(cheap, 15.0, 30.0), 'net_margin': 0.2}, index=index)


class Events:
    def events(self, symbol, start, end, types=None, include_prices=True):
        sessions = ['2024-02-01', '2024-05-02']
        return {'events': [{'type': 'earnings', 'session': session} for session in sessions if start <= session <= end]}


VALUE = {'kind': 'pipeline', 'blocks': [
    {'id': 'pe', 'op': 'fundamental', 'params': {'metric': 'pe_ttm'}},
    {'id': 'cheap', 'op': 'lt', 'input': 'pe', 'params': {'value': 20}},
    {'id': 'fresh', 'op': 'event_window', 'params': {'event': 'earnings', 'sessions': 5}},
    {'id': 'calm', 'op': 'not', 'input': 'fresh'},
    {'id': 'buy', 'op': 'all', 'params': {'inputs': ['cheap', 'calm']}}],
    'signal': {'entry': 'buy', 'mode': 'state'}}


def test_needs_and_validation() -> None:
    pipeline = validate({key: value for key, value in VALUE.items() if key != 'kind'})
    assert company_needs(pipeline) == {'metrics': {'pe_ttm'}, 'events': {'earnings'}, 'options': set(), 'news': set()}
    with pytest.raises(ValueError, match='metric must be one of'):
        validate({'blocks': [{'id': 'x', 'op': 'fundamental', 'params': {'metric': 'astrology'}}]})


def test_company_frame_is_point_in_time() -> None:
    index = pd.DatetimeIndex(pd.bdate_range('2024-01-29', '2024-03-05'), tz='UTC')
    frame = company_frame('ACME', index, {'metrics': {'pe_ttm'}, 'events': {'earnings'}}, price_rows=rows(), fundamentals=Fundamentals(), events=Events())
    assert frame.loc['2024-02-29', 'fa:pe_ttm'] == 30 and frame.loc['2024-03-01', 'fa:pe_ttm'] == 15
    assert np.isnan(frame.loc['2024-01-31', 'ev:earnings']) and frame.loc['2024-02-01', 'ev:earnings'] == 0 and frame.loc['2024-02-08', 'ev:earnings'] == 5
    assert sessions_since(pd.DatetimeIndex(['2024-02-05'], tz='UTC'), ['2024-02-01'])[0] == 2


def test_backtest_with_company_blocks_and_batch_parity(monkeypatch) -> None:
    from quanterm.strategies.pipeline import PipelineStrategy
    sources = {'fundamentals': Fundamentals(), 'events': Events()}
    config = ResearchConfig('ACME', strategy_definition=VALUE)
    report = research_backtest(rows(), config, company_sources=sources)
    entries = [s['decision_time'][:10] for s in report['signals'] if s['target_weight'] == 1.0]
    assert entries and min(entries) >= '2024-03-01', 'only cheap after the filing became usable'
    assert not any('2024-05-02' <= day <= '2024-05-09' for day in entries), 'stands aside within 5 sessions of earnings'
    assert report['manifest']['evaluation'] == 'batch' and any('company data' in note for note in report['manifest']['assumptions'])
    monkeypatch.setattr(PipelineStrategy, 'precompute', lambda self, bars: None)
    reference = research_backtest(rows(), config, company_sources=sources)
    assert reference['signals'] == report['signals']


def test_research_lab_loads_company_data(monkeypatch) -> None:
    from quanterm.research import company, lab
    monkeypatch.setattr(company, 'company_frame', lambda symbol, index, need, **_: company_frame(symbol, index, need, price_rows=rows(), fundamentals=Fundamentals(), events=Events()))
    data = rows()
    request = lab.validate_evaluate({'instruments': ['ACME'], 'pipeline': {key: value for key, value in VALUE.items() if key != 'kind'},
                                     'start': data[0]['timestamp'], 'end': data[-1]['timestamp']})
    result = lab.run_evaluate(request, store=None, fetch=lambda symbol, start, end: {'rows': data, 'source': 'test'})
    positions = result['results'][0]['position']
    assert max(value for value in positions if value is not None) == 1.0
    assert positions[0] == 0.0, 'expensive (30x) before the filing'
