"""Armed strategies: one signal per completed session, actions, pause, API and the stream loop."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any

import numpy as np
import pandas as pd
import pytest

from quanterm.live.signals import LiveSignals, action
from quanterm.storage import ResearchStore


class History:
    """Serves the first ``bars`` rows of a fixed price path, like a provider gaining one session a day."""

    def __init__(self, closes: list[float]) -> None:
        self.closes, self.bars, self.calls = closes, len(closes), 0

    def fetch(self, symbol: str, start: str, end: str, **_: Any) -> dict:
        self.calls += 1
        days = pd.bdate_range('2025-01-01', periods=len(self.closes))[:self.bars]
        return {'rows': [dict(symbol=symbol, timestamp=day.date().isoformat(), open=c, high=c * 1.01, low=c * 0.99, close=c, volume=1000.0)
                         for day, c in zip(days, self.closes)]}


TREND = {'kind': 'pipeline', 'blocks': [
    {'id': 'fast', 'op': 'sma', 'input': 'close', 'params': {'window': 3}}, {'id': 'slow', 'op': 'sma', 'input': 'close', 'params': {'window': 8}},
    {'id': 'up', 'op': 'gt', 'input': 'fast', 'params': {'other': 'slow'}}], 'signal': {'entry': 'up', 'mode': 'state'}}


@pytest.fixture
def live(tmp_path):
    closes = list(np.linspace(100, 130, 40)) + list(np.linspace(130, 100, 20))
    history = History(closes)
    history.bars = 40
    events: list = []
    service = LiveSignals(ResearchStore(str(tmp_path / 'live.sqlite3')), history=history, publish=events.append,
                          clock=lambda: datetime(2025, 6, 1, tzinfo=timezone.utc))
    return service, history, events


def test_arming_records_the_current_target_once_per_session(live) -> None:
    service, history, events = live
    armed = service.arm({'symbol': 'TEST', 'strategy_definition': TREND, 'name': 'Trend'})
    first = armed['latest']
    assert first['target_weight'] == 1.0 and first['action'] == 'enter long' and first['session'] == '2025-02-25'
    assert [event['type'] for event in events] == ['signal']
    assert service.run(armed['id']) is None, 'same session: nothing new'
    history.bars = 41
    held = service.run(armed['id'])
    assert held['action'] == 'hold' and not held['changed']
    history.bars = 60  # the downtrend has started
    exit_signal = service.run(armed['id'])
    assert exit_signal['target_weight'] == 0.0 and exit_signal['action'] == 'exit long' and exit_signal['previous_weight'] == 1.0
    assert [signal['session'] for signal in service.signals.signals(armed_id=armed['id'])][0] == exit_signal['session']


def test_paused_strategies_are_skipped_and_failures_recorded(live) -> None:
    service, history, _ = live
    armed = service.arm({'symbol': 'TEST', 'strategy_definition': TREND})
    service.set_status(armed['id'], 'paused')
    history.bars = 45
    assert service.run_due() == []
    service.set_status(armed['id'], 'active')
    assert len(service.run_due()) == 1
    history.fetch = lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError('provider down'))
    history.bars = 46
    assert service.run_due() == []
    assert 'provider down' in service.signals.get(armed['id'])['last_error']
    with pytest.raises(ValueError, match='status'):
        service.set_status(armed['id'], 'sleeping')


def test_actions_cover_long_short_transitions() -> None:
    assert action(None, 1.0) == 'enter long' and action(1.0, -0.5) == 'flip to short' and action(-1.0, 0.0) == 'cover short'
    assert action(0.5, 0.5) == 'hold' and action(None, None) == 'warming up' and action(0.5, 1.0) == 'resize long'


def test_signal_api(live, tmp_path) -> None:
    from services.api import create_app
    service, history, _ = live
    client = create_app(store=service.store, live=service).test_client()
    created = client.post('/v1/signals/armed', json={'symbol': 'TEST', 'strategy_definition': TREND, 'allow_short': False})
    assert created.status_code == 201
    key = created.json['id']
    assert client.get('/v1/signals/armed').json['armed'][0]['latest']['target_weight'] == 1.0
    assert client.patch(f'/v1/signals/armed/{key}', json={'status': 'paused'}).json['status'] == 'paused'
    history.bars = 60
    ran = client.post(f'/v1/signals/armed/{key}/run').json
    assert ran['created']['action'] == 'exit long'
    assert [signal['action'] for signal in client.get('/v1/signals?symbol=test').json['signals']] == ['exit long', 'enter long']
    assert client.post('/v1/signals/armed', json={'symbol': 'TEST'}).status_code == 400
    assert client.delete(f'/v1/signals/armed/{key}').status_code == 200 and client.get('/v1/signals').json['signals'] == []


def test_stream_loop_broadcasts_new_signals() -> None:
    from services.stream.server import signal_loop
    sent: list = []

    class Hub:
        async def broadcast(self, event):
            sent.append(event)

    calls = iter([[{'armed_id': 'a', 'symbol': 'TEST', 'action': 'enter long'}], []])

    async def scenario():
        task = asyncio.ensure_future(signal_loop(Hub(), 0.01, run_due=lambda: next(calls, [])))
        await asyncio.sleep(0.05)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    asyncio.run(scenario())
    assert sent == [{'type': 'signal', 'armed_id': 'a', 'symbol': 'TEST', 'action': 'enter long'}]


def test_portfolio_strategies_arm_and_emit_rebalance_instructions(tmp_path) -> None:
    from quanterm.live.signals import portfolio_action, weight_changes
    reports = iter([
        {'last_session': '2025-05-30T00:00:00+00:00', 'last_rebalance': {'timestamp': '2025-05-30T00:00:00+00:00', 'weights': {'AAA': 0.5, 'BBB': 0.5}}},
        {'last_session': '2025-06-02T00:00:00+00:00', 'last_rebalance': {'timestamp': '2025-05-30T00:00:00+00:00', 'weights': {'AAA': 0.5, 'BBB': 0.5}}},
        {'last_session': '2025-06-30T00:00:00+00:00', 'last_rebalance': {'timestamp': '2025-06-30T00:00:00+00:00', 'weights': {'AAA': 0.7, 'CCC': 0.3}}},
    ])
    seen = []
    service = LiveSignals(ResearchStore(str(tmp_path / 'p.sqlite3')), portfolio=lambda request: (seen.append(request), next(reports))[1],
                          clock=lambda: datetime(2025, 6, 30, tzinfo=timezone.utc))
    armed = service.arm({'portfolio': {'universe': ['AAA', 'BBB', 'CCC'], 'strategy': {'kind': 'momentum', 'params': {'top_n': 2}}, 'rebalance': 'monthly'}})
    assert armed['kind'] == 'portfolio' and armed['symbol'] == 'AAA+2' and armed['latest']['action'] == 'rebalance'
    assert [change['action'] for change in armed['latest']['changes']] == ['buy', 'buy']
    assert seen[0]['universe'] == ['AAA', 'BBB', 'CCC'] and seen[0]['end'] == '2025-06-30'
    held = service.run(armed['id'])
    assert held['action'] == 'hold' and not held['changes']
    rebalance = service.run(armed['id'])
    assert rebalance['action'] == 'rebalance'
    assert [(c['symbol'], c['action']) for c in rebalance['changes']] == [('AAA', 'increase'), ('BBB', 'sell'), ('CCC', 'buy')]
    assert portfolio_action(None, [], fresh=True) == 'warming up' and weight_changes({'A': 0.5}, {'A': 0.5}) == []
    with pytest.raises(ValueError, match='2–30 symbols'):
        service.arm({'portfolio': {'universe': ['AAA']}})
