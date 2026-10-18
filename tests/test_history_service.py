"""Chunked long-range history, the persistent cache and the data API around it."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from quanterm.feeds.history import HistoryCache, HistoryService
from quanterm.feeds.market_data import MarketDataProviderError

NOW = datetime(2026, 1, 30, 23, 0, tzinfo=timezone.utc)


class Hub:
    """Fake provider: one bar per weekday (every day for crypto), with optional actions."""

    def __init__(self, actions: dict[str, dict] | None = None, listed: str = '1990-01-01') -> None:
        self.calls: list[tuple[str, str]] = []
        self.actions, self.listed, self.down = actions or {}, date.fromisoformat(listed), False

    def history(self, payload: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((payload['start'], payload['end']))
        if self.down:
            raise MarketDataProviderError('provider unavailable')
        start, end = date.fromisoformat(payload['start']), date.fromisoformat(payload['end'])
        assert (end - start).days <= 2800
        if end < self.listed:
            raise MarketDataProviderError('no daily bars returned for this symbol and range')
        rows, day = [], max(start, self.listed)
        while day <= end:
            if day.weekday() < 5 or payload['symbol'].endswith('-USD'):
                price = 100 + (day - date(2000, 1, 1)).days * 0.01
                row = dict(symbol=payload['symbol'], timestamp=f'{day}T14:30:00+00:00', open=price, high=price + 1, low=price - 1, close=price, volume=10)
                row.update(self.actions.get(day.isoformat(), {}))
                rows.append(row)
            day += timedelta(days=1)
        return {'symbol': payload['symbol'], 'provider': 'Fake', 'rows': rows, 'excluded_incomplete': 0, 'assumptions': ['fake data']}


def service(hub: Hub, tmp_path: Path, **kwargs: Any) -> HistoryService:
    return HistoryService(hub, HistoryCache(tmp_path / 'cache.sqlite3'), clock=lambda: NOW, **kwargs)


def test_long_ranges_are_chunked_and_crypto_chunks_stay_under_the_bar_cap(tmp_path: Path) -> None:
    hub = Hub()
    data = service(hub, tmp_path).fetch('SPY', '2000-01-01', '2025-12-31')
    assert len(hub.calls) == 4 and data['bar_count'] > 6700 and data['backtest_ready']
    crypto = Hub()
    service(crypto, tmp_path).fetch('BTC-USD', '2020-01-01', '2025-12-31')
    assert all((date.fromisoformat(end) - date.fromisoformat(start)).days <= 1800 for start, end in crypto.calls)


def test_second_request_reads_the_cache_and_refreshes_only_the_recent_window(tmp_path: Path) -> None:
    hub = Hub()
    history = service(hub, tmp_path)
    first = history.fetch('SPY', '2020-01-01', '2026-01-30')
    hub.calls.clear()
    again = history.fetch('SPY', '2021-01-01', '2026-01-30')
    assert hub.calls == [('2026-01-23', '2026-01-30')]
    assert again['cached'] and again['rows'][0]['timestamp'].startswith('2021-01-01')
    assert again['rows'][-1] == first['rows'][-1]
    hub.calls.clear()
    history.fetch('SPY', '2015-01-01', '2026-01-30')
    assert hub.calls[0] == ('2015-01-01', '2019-12-31') and hub.calls[-1] == ('2026-01-23', '2026-01-30'), 'head and tail only'


def test_a_new_corporate_action_refetches_the_whole_cached_range(tmp_path: Path) -> None:
    hub = Hub()
    history = service(hub, tmp_path)
    history.fetch('AAPL', '2024-01-01', '2026-01-30')
    hub.actions = {'2026-01-27': {'split_ratio': 4.0}}
    hub.calls.clear()
    data = history.fetch('AAPL', '2025-06-01', '2026-01-30')
    assert hub.calls[0] == ('2026-01-23', '2026-01-30') and hub.calls[-1][0] == '2024-01-01', 'tail, then everything held'
    assert data['corporate_actions']['splits'] == 1 and not data['cached']


def test_history_before_listing_is_trimmed_and_remembered(tmp_path: Path) -> None:
    hub = Hub(listed='2019-03-01')
    history = service(hub, tmp_path)
    data = history.fetch('NEWCO', '2000-01-01', '2026-01-30')
    assert data['rows'][0]['timestamp'].startswith('2019-03-01')
    assert history.cache.entries()[0]['start'] == '2019-03-01'


def test_provider_outage_serves_the_cache_flagged_stale(tmp_path: Path) -> None:
    hub = Hub()
    history = service(hub, tmp_path)
    history.fetch('SPY', '2025-01-01', '2026-01-30')
    hub.down = True
    data = history.fetch('SPY', '2025-06-01', '2026-01-30')
    assert data['stale'] and data['cached'] and any('cache' in note for note in data['assumptions'])
    with pytest.raises(MarketDataProviderError):
        history.fetch('QQQ', '2025-06-01', '2026-01-30')


def test_refresh_bypasses_and_rewrites_the_cache(tmp_path: Path) -> None:
    hub = Hub()
    history = service(hub, tmp_path)
    history.fetch('SPY', '2025-01-01', '2026-01-30')
    hub.calls.clear()
    history.fetch('SPY', '2025-01-01', '2026-01-30', refresh=True)
    assert hub.calls == [('2025-01-01', '2026-01-30')]
    assert history.cache.clear(symbol='SPY') > 0 and history.cache.entries() == []


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from services.api import create_app
    from quanterm.storage import ResearchStore
    monkeypatch.setenv('QUANTERM_HISTORY_CACHE', str(tmp_path / 'api-cache.sqlite3'))
    hub = Hub(actions={'2025-06-02': {'split_ratio': 2.0}, '2025-09-02': {'dividend': 0.5}})
    hub.sources = type('Sources', (), {'resolve': staticmethod(lambda name, kind: {'provider': 'yahoo_finance'})})()
    monkeypatch.setattr('quanterm.feeds.history.datetime', type('Clock', (datetime,), {'now': classmethod(lambda cls, tz=None: NOW)}))
    app = create_app(store=ResearchStore(str(tmp_path / 'api.sqlite3')), hub=hub)
    return app.test_client()


def test_history_endpoint_returns_quality_actions_and_a_backtestable_dataset(client) -> None:
    data = client.post('/v1/data/history', json={'symbol': 'AAPL', 'start': '2015-01-01', 'end': '2026-01-30'}).get_json()
    assert data['bar_count'] > 2000 and data['backtest_ready'] and data['id']
    assert data['corporate_actions']['splits'] == 1 and data['corporate_actions']['dividends'] == 1
    assert data['quality']['passed']
    result = client.post('/v1/backtests', json={'dataset_id': data['id'], 'config': {'symbol': 'AAPL', 'strategy': 'buy_and_hold', 'adjustment': 'raw'}}).get_json()
    assert result['manifest']['bar_count'] == data['bar_count'] and result['metrics']['dividends_received'] > 0
    exported = client.get(f'/v1/datasets/{data["id"]}/export/json?adjustment=total_return').get_json()
    assert exported[0]['adjustment'] == 'total_return' and exported[0]['close'] < data['rows'][0]['close']
    assert client.get('/v1/data/cache').get_json()['entries'][0]['symbol'] == 'AAPL'
    assert client.delete('/v1/data/cache?symbol=aapl').get_json()['removed'] > 0


def test_actions_endpoint_and_inline_backtest_limit(client) -> None:
    actions = client.post('/v1/data/actions', json={'symbol': 'AAPL', 'start': '2025-01-01', 'end': '2026-01-30'}).get_json()
    assert [item['session'] for item in actions['corporate_actions']['actions']] == ['2025-06-02', '2025-09-02']
    response = client.post('/v1/backtests', json={'rows': [{}] * 2001, 'config': {'symbol': 'AAPL'}})
    assert response.status_code == 400 and '2,000' in response.get_json()['error']
    assert client.post('/v1/backtests', json={'dataset_id': 'f' * 32, 'config': {'symbol': 'AAPL'}}).status_code == 400
