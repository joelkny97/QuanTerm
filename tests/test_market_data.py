from datetime import datetime, timezone
from typing import Any

import pytest

from quanterm.feeds.market_data import MarketDataProviderError, YahooResearchData
from services.api import create_app


def row(day: str, **extra: Any) -> dict[str, Any]:
    return dict(symbol='AMZN', timestamp=day + 'T14:30:00+00:00', open=100, high=102, low=99, close=101, volume=1000, **extra)


class Provider:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows, self.calls = rows, []

    def fetch_ohlcv(self, **kwargs: Any) -> list[dict[str, Any]]:
        self.calls.append(kwargs)
        return self.rows


def service(rows: list[dict[str, Any]], now: str = '2026-01-06T18:00:00+00:00') -> YahooResearchData:
    return YahooResearchData(Provider(rows), lambda: datetime.fromisoformat(now))


def test_live_excludes_forming_bar_and_preserves_latest() -> None:
    data = service([row('2026-01-05'), row('2026-01-06')]).fetch({'symbol': 'amzn'}, live=True)
    assert data['symbol'] == 'AMZN'
    assert len(data['rows']) == 1
    assert data['latest']['complete'] is False
    assert data['excluded_incomplete'] == 1
    assert data['backtest_ready']


@pytest.mark.parametrize('now, count', [('2026-01-06T21:14:59+00:00', 1), ('2026-01-06T21:15:00+00:00', 2)])
def test_close_buffer(now: str, count: int) -> None:
    assert service([row('2026-01-05'), row('2026-01-06')], now).fetch({'symbol': 'AMZN'}, live=True)['bar_count'] == count


def test_history_end_is_inclusive_and_request_is_bounded() -> None:
    data_service = service([row('2026-01-05'), row('2026-01-06')])
    result = data_service.fetch({'symbol': 'AMZN', 'start': '2026-01-05', 'end': '2026-01-05'})
    assert result['bar_count'] == 1
    assert data_service.provider.calls[0]['end'] == datetime(2026, 1, 6, tzinfo=timezone.utc)


@pytest.mark.parametrize('payload', [None, {}, {'symbol': '../x'}, {'symbol': 'AMZN', 'start': '2026-01-07', 'end': '2026-01-06'}, {'symbol': 'AMZN', 'start': '2000-01-01', 'end': '2026-01-01'}, {'symbol': 'AMZN', 'start': '2026-01-01', 'end': '2027-01-01'}])
def test_invalid_request_never_calls_provider(payload: Any) -> None:
    data_service = service([])
    with pytest.raises(ValueError):
        data_service.fetch(payload)
    assert data_service.provider.calls == []


def test_corporate_actions_are_retained_and_backtestable_after_adjustment() -> None:
    data = service([row('2026-01-02'), row('2026-01-05', dividend=.5)]).fetch({'symbol': 'AMZN'}, live=True)
    assert data['rows'][-1]['dividend'] == .5
    assert data['backtest_ready'], data['validation_error']


def test_impossible_dividend_blocks_backtest() -> None:
    data = service([row('2026-01-02'), row('2026-01-05', dividend=500)]).fetch({'symbol': 'AMZN'}, live=True)
    assert not data['backtest_ready']
    assert 'dividend' in data['validation_error']


def test_no_completed_bars_and_empty_provider() -> None:
    data = service([row('2026-01-06')]).fetch({'symbol': 'AMZN'}, live=True)
    assert not data['backtest_ready']
    assert data['bar_count'] == 0
    with pytest.raises(MarketDataProviderError, match='no daily bars'):
        service([]).fetch({'symbol': 'AMZN'}, live=True)


def test_data_api_returns_json_and_provider_errors() -> None:
    client = create_app(market_data=service([row('2026-01-05')])).test_client()
    response = client.post('/v1/data/live', json={'symbol': 'AMZN'})
    assert response.status_code == 200
    assert response.headers['Cache-Control'] == 'no-store'
    assert response.json['backtest_ready']
    assert client.post('/v1/data/history', json={}).status_code == 400
    failed = create_app(market_data=service([])).test_client().post('/v1/data/live', json={'symbol': 'AMZN'})
    assert failed.status_code == 502


def test_network_failure_is_not_replaced_by_sample_data() -> None:
    class FailedProvider:
        def fetch_ohlcv(self, **kwargs: Any) -> list[dict[str, Any]]:
            raise OSError('private connection details')
    with pytest.raises(MarketDataProviderError, match='Yahoo Finance data request failed'):
        YahooResearchData(FailedProvider()).fetch({'symbol': 'AMZN'}, live=True)
