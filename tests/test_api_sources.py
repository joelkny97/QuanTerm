import json
from typing import Any

import pytest

from quanterm.feeds.api import _parse_alpha_vantage_daily
from quanterm.feeds.sources import ApiDataSources
from quanterm.feeds.workspace import ResearchDataHub
from services.api import create_app


def test_source_credentials_are_server_only(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv('ALPHAVANTAGE_API_KEY', raising=False)
    registry = ApiDataSources()
    assert not next(row for row in registry.public() if row['id'] == 'alpha_history')['configured']
    monkeypatch.setenv('ALPHAVANTAGE_API_KEY', 'private-test-key')
    result = create_app().test_client().get('/v1/sources').json
    assert next(row for row in result['sources'] if row['id'] == 'alpha_history')['configured']
    assert 'private-test-key' not in json.dumps(result)
    with pytest.raises(ValueError):
        registry.resolve('http://untrusted', 'history')


def test_alpha_adjustment_metadata_is_preserved() -> None:
    payload = {'Time Series (Daily)': {'2026-01-05': {'1. open': '10', '2. high': '11', '3. low': '9', '4. close': '10', '5. adjusted close': '9', '6. volume': '100', '7. dividend amount': '.5', '8. split coefficient': '2'}}}
    row = next(iter(_parse_alpha_vantage_daily('TEST', payload)))
    assert row['adjusted_close'] == 9 and row['dividend'] == .5 and row['split_ratio'] == 2


def test_quotes_cache_and_visible_provider_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    from quanterm.feeds.api import YahooFinanceProvider
    calls = []
    def quote(self: Any, symbol: str, config: Any) -> dict[str, Any]:
        calls.append(symbol)
        if symbol == 'FAIL':
            raise OSError('network failure')
        return {'symbol': symbol, 'price': 123.0, 'timestamp': '2026-01-05T21:00:00Z'}
    monkeypatch.setattr(YahooFinanceProvider, 'fetch_chart_quote', quote)
    hub = ResearchDataHub()
    items = [{'symbol': 'AMZN', 'source': 'yahoo_quotes'}, {'symbol': 'FAIL', 'source': 'yahoo_quotes'}]
    assert hub.quotes(items)[1]['status'] == 'error'
    assert hub.quotes(items)[0]['cached']
    assert calls.count('AMZN') == 1


def test_option_requests_are_stored(monkeypatch: pytest.MonkeyPatch) -> None:
    from quanterm.feeds.api import YahooFinanceProvider
    monkeypatch.setattr(YahooFinanceProvider, 'fetch_options', lambda *args, **kwargs: iter([{'symbol': 'AMZN', 'strike': 100, 'bid': 1, 'ask': 2}]))
    client = create_app().test_client()
    response = client.post('/v1/data/options', json={'symbol': 'AMZN'})
    assert response.status_code == 200
    assert client.get('/v1/datasets/' + response.json['id']).json['kind'] == 'options'


def test_stream_capture_filters_and_persists_real_tick_shape(monkeypatch: pytest.MonkeyPatch) -> None:
    class Feed:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass
        async def __aiter__(self):
            yield {'type': 'heartbeat'}
            yield {'symbol': 'AMZN', 'price': 123.5, 'timestamp': '2026-01-05T20:00:00Z', 'protobuf': {'raw': 'ignored'}}
        def close(self) -> None:
            pass
    monkeypatch.setattr('quanterm.feeds.workspace.WebSocketApiDataFeed', Feed)
    client = create_app().test_client()
    response = client.post('/v1/data/stream', json={'symbols': 'AMZN', 'count': 1})
    assert response.status_code == 200
    assert response.json['rows'] == [{'symbol': 'AMZN', 'price': 123.5, 'timestamp': '2026-01-05T20:00:00Z'}]
    assert client.get('/v1/datasets/' + response.json['id']).json['kind'] == 'ticks'


def test_history_interval_and_alpha_function_must_match(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv('ALPHAVANTAGE_API_KEY', 'test')
    with pytest.raises(ValueError, match='does not match'):
        ResearchDataHub().history({'source': 'alpha_history', 'symbol': 'AMZN', 'interval': '1m', 'function': 'TIME_SERIES_DAILY'})
