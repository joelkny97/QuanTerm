"""Data sources: the provider catalog, settings (keys, enabled providers, defaults), the new connectors and the API."""
from __future__ import annotations

import io
import json
import sqlite3
from typing import Any
from urllib.error import HTTPError

import pytest

from quanterm.datasources import catalog, settings
from quanterm.datasources.connectors import (EodhdProvider, FinnhubProvider, PolygonProvider, ProviderDataError, TiingoProvider,
                                             TwelveDataProvider)
from quanterm.feeds.api import ApiAuthorizationError
from quanterm.feeds.sources import ApiDataSources
from quanterm.storage import ResearchStore
from services.api import create_app


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv('QUANTERM_SECRET_KEY', 'test-secret')
    for env in ('ALPHAVANTAGE_API_KEY', 'POLYGON_API_KEY', 'TIINGO_API_KEY', 'FRED_API_KEY', 'QUANTERM_SEC_USER_AGENT'):
        monkeypatch.delenv(env, raising=False)
    settings.invalidate()
    yield
    settings.invalidate()


class Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


def opener(payload: Any, seen: list = None):
    def open_(request, timeout=20):
        if seen is not None:
            seen.append(request)
        if isinstance(payload, Exception):
            raise payload
        return Response(payload if isinstance(payload, bytes) else json.dumps(payload).encode())
    return open_


def test_catalog_is_consistent():
    for source in catalog.SOURCES.values():
        assert source.provider in catalog.PROVIDERS and source.kind in catalog.KINDS and source.intervals
        assert source.kind in catalog.PROVIDERS[source.provider].capabilities
    for kind, source in catalog.FALLBACK_DEFAULTS.items():
        assert catalog.SOURCES[source].kind == kind and catalog.PROVIDERS[catalog.SOURCES[source].provider].credential is None, 'fallbacks need no key'
    envs = [p.credential.env for p in catalog.PROVIDERS.values() if p.credential]
    assert len(envs) == len(set(envs))
    assert {'polygon', 'tiingo', 'twelve_data', 'finnhub', 'eodhd'} <= set(catalog.PROVIDERS)


def test_saved_keys_win_over_the_environment_and_are_encrypted(tmp_path, monkeypatch):
    path = tmp_path / 'sources.sqlite3'
    monkeypatch.setenv('QUANTERM_DB_PATH', str(path))
    store = ResearchStore(str(path))
    saved = settings.DataSourceSettings(store)
    registry = ApiDataSources()
    assert not next(row for row in registry.public() if row['id'] == 'polygon_daily')['configured']
    with pytest.raises(ValueError, match='Settings → Data sources'):
        registry.resolve('polygon_daily', 'history')
    monkeypatch.setenv('POLYGON_API_KEY', 'from-env-1234')
    settings.invalidate()
    assert registry.resolve('polygon_daily', 'history')['api_key'] == 'from-env-1234' and settings.credential_origin('polygon') == 'environment'
    saved.update('polygon', credential='from-settings-5678')
    assert registry.resolve('polygon_daily', 'history')['api_key'] == 'from-settings-5678' and settings.credential_origin('polygon') == 'settings'
    with sqlite3.connect(path) as db:
        stored = db.execute("SELECT secret FROM data_source_settings WHERE provider='polygon'").fetchone()[0]
    assert 'from-settings' not in stored, 'keys are encrypted at rest'
    saved.update('polygon', clear=True)
    assert registry.resolve('polygon_daily', 'history')['api_key'] == 'from-env-1234'
    saved.update('yahoo_finance', enabled=False)
    with pytest.raises(ValueError, match='turned off'):
        registry.resolve('yahoo_daily', 'history')
    with pytest.raises(ValueError, match='needs no credential'):
        saved.update('cboe', credential='x')
    with pytest.raises(ValueError):
        saved.update('polygon', credential='two\nlines')
    with pytest.raises(KeyError):
        saved.update('nope', enabled=True)


def test_defaults(tmp_path, monkeypatch):
    monkeypatch.setenv('QUANTERM_DB_PATH', str(tmp_path / 'defaults.sqlite3'))
    saved = settings.DataSourceSettings(ResearchStore(str(tmp_path / 'defaults.sqlite3')))
    assert settings.default_source('history') == 'yahoo_daily' and settings.default_source('options') == 'cboe_options'
    saved.set_default('history', 'tiingo_daily')
    assert settings.default_source('history') == 'tiingo_daily'
    with pytest.raises(ValueError):
        saved.set_default('history', 'yahoo_quotes')
    with pytest.raises(ValueError):
        saved.set_default('weather', 'yahoo_daily')
    assert next(row for row in ApiDataSources().public() if row['id'] == 'tiingo_daily')['default'] is True


CONFIG = {'base_url': 'https://example.test', 'api_key': 'k-1'}


def test_polygon():
    seen = []
    bars = {'status': 'OK', 'results': [{'t': 1760572800000, 'o': 10, 'h': 11, 'l': 9, 'c': 10.5, 'v': 1000}]}
    rows = list(PolygonProvider().fetch_ohlcv('aapl', '2025-10-15', '2025-10-17', '1d', CONFIG, urlopen=opener(bars, seen)))
    assert rows == [{'symbol': 'AAPL', 'timestamp': '2025-10-16T00:00:00+00:00', 'open': 10.0, 'high': 11.0, 'low': 9.0, 'close': 10.5, 'volume': 1000.0,
                     'available_time': '2025-10-16T00:00:00+00:00'}]
    assert '/v2/aggs/ticker/AAPL/range/1/day/2025-10-15/2025-10-17' in seen[0].full_url and 'apiKey=k-1' in seen[0].full_url
    quote = PolygonProvider().fetch_quote('AAPL', CONFIG, urlopen=opener({'status': 'OK', 'results': [{'t': 1760572800000, 'o': 10, 'c': 11}]}))
    assert quote['price'] == 11 and round(quote['change_percent'], 3) == 10.0
    with pytest.raises(ProviderDataError, match='NOT_AUTHORIZED|not entitled'):
        list(PolygonProvider().fetch_ohlcv('AAPL', '2025-10-15', '2025-10-17', '1d', CONFIG, urlopen=opener({'status': 'NOT_AUTHORIZED', 'message': 'not entitled'})))
    with pytest.raises(ValueError, match='Settings'):
        list(PolygonProvider().fetch_ohlcv('AAPL', '2025-10-15', '2025-10-17', '1d', {'base_url': 'x'}))


def test_tiingo_keeps_adjustments_and_sends_the_token_as_a_header():
    seen = []
    bars = [{'date': '2025-10-16T00:00:00.000Z', 'open': 10, 'high': 11, 'low': 9, 'close': 10.5, 'volume': 5, 'adjClose': 10.2, 'divCash': 0.25, 'splitFactor': 1}]
    row = next(iter(TiingoProvider().fetch_ohlcv('AAPL', '2025-10-15', '2025-10-17', '1d', CONFIG, urlopen=opener(bars, seen))))
    assert row['adjusted_close'] == 10.2 and row['dividend'] == 0.25 and row['split_ratio'] == 1 and row['timestamp'].startswith('2025-10-16')
    assert seen[0].headers['Authorization'] == 'Token k-1' and 'k-1' not in seen[0].full_url
    quote = TiingoProvider().fetch_quote('AAPL', CONFIG, urlopen=opener([{'last': 110, 'prevClose': 100, 'timestamp': '2025-10-17T20:00:00Z'}]))
    assert quote['price'] == 110 and quote['change_percent'] == pytest.approx(10.0)
    with pytest.raises(ProviderDataError):
        list(TiingoProvider().fetch_ohlcv('AAPL', '2025-10-15', '2025-10-17', '1d', CONFIG, urlopen=opener({'detail': 'Invalid token.'})))


def test_twelve_data_maps_fx_and_crypto_symbols():
    seen = []
    payload = {'status': 'ok', 'values': [{'datetime': '2025-10-16', 'open': '1.1', 'high': '1.2', 'low': '1.0', 'close': '1.15', 'volume': '0'}]}
    row = next(iter(TwelveDataProvider().fetch_ohlcv('EURUSD=X', '2025-10-15', '2025-10-17', '1d', CONFIG, urlopen=opener(payload, seen))))
    assert row['close'] == 1.15 and 'symbol=EUR%2FUSD' in seen[0].full_url
    assert TwelveDataProvider._symbol('BTC-USD') == 'BTC/USD' and TwelveDataProvider._symbol('aapl') == 'AAPL'
    with pytest.raises(ProviderDataError, match='invalid'):
        TwelveDataProvider().fetch_quote('AAPL', CONFIG, urlopen=opener({'status': 'error', 'code': 401, 'message': '**apikey** parameter is invalid'}))


def test_finnhub_and_eodhd_quotes_and_history():
    quote = FinnhubProvider().fetch_quote('AAPL', CONFIG, urlopen=opener({'c': 250.5, 'dp': -1.2, 't': 1760731200, 'pc': 253.5}))
    assert quote['price'] == 250.5 and quote['change_percent'] == -1.2
    with pytest.raises(ProviderDataError, match='no quote'):
        FinnhubProvider().fetch_quote('ZZZZ', CONFIG, urlopen=opener({'c': 0, 'd': None, 't': 0}))
    seen = []
    rows = list(EodhdProvider().fetch_ohlcv('BRK.B', '2025-10-15', '2025-10-17', '1d', CONFIG,
                                             urlopen=opener([{'date': '2025-10-16', 'open': 1, 'high': 2, 'low': 1, 'close': 2, 'adjusted_close': 1.9, 'volume': 3}], seen)))
    assert rows[0]['adjusted_close'] == 1.9 and '/eod/BRK-B.US' in seen[0].full_url
    assert EodhdProvider._symbol('VOD.LSE') == 'VOD.LSE'
    quote = EodhdProvider().fetch_quote('AAPL', CONFIG, urlopen=opener({'close': 250, 'change_p': 0.5, 'timestamp': 1760731200}))
    assert quote['price'] == 250 and quote['timestamp'].startswith('2025-10-17')


def test_rejected_keys_raise_authorization_errors():
    with pytest.raises(ApiAuthorizationError):
        FinnhubProvider().fetch_quote('AAPL', CONFIG, urlopen=opener(HTTPError('https://x', 401, 'Unauthorized', {}, None)))


def test_the_hub_uses_the_default_source_and_flags_unadjusted_bars(tmp_path, monkeypatch):
    from quanterm.feeds.api import DEFAULT_PROVIDER_REGISTRY
    from quanterm.feeds.workspace import ResearchDataHub
    monkeypatch.setenv('QUANTERM_DB_PATH', str(tmp_path / 'hub.sqlite3'))
    monkeypatch.setenv('POLYGON_API_KEY', 'k')
    settings.DataSourceSettings(ResearchStore(str(tmp_path / 'hub.sqlite3'))).set_default('history', 'polygon_daily')
    polygon = DEFAULT_PROVIDER_REGISTRY.get('polygon')
    monkeypatch.setattr(type(polygon), 'fetch_ohlcv', lambda self, symbol, start, end, timeframe, config, **_: iter([
        {'symbol': symbol, 'timestamp': f'2026-01-0{day}T00:00:00+00:00', 'open': 10, 'high': 11, 'low': 9, 'close': 10 + day, 'volume': 1,
         'available_time': f'2026-01-0{day}T00:00:00+00:00'} for day in (5, 6, 7)]))
    result = ResearchDataHub().history({'symbol': 'AAPL', 'start': '2026-01-01', 'end': '2026-01-08'})
    assert result['source'] == 'polygon_daily' and result['bar_count'] >= 2
    assert result['backtest_ready'] is False and 'adjust' in result['validation_error']
    with pytest.raises(ValueError, match='supports 1d'):
        ResearchDataHub().history({'symbol': 'AAPL', 'start': '2026-01-01', 'end': '2026-01-08', 'interval': '5m'})
    finnhub = DEFAULT_PROVIDER_REGISTRY.get('finnhub')
    monkeypatch.setenv('FINNHUB_API_KEY', 'k')
    monkeypatch.setattr(type(finnhub), 'fetch_quote', lambda self, symbol, config, **_: {'symbol': symbol, 'price': 5.0, 'timestamp': 'now', 'change_percent': 1.0})
    assert ResearchDataHub().quote({'symbol': 'AAPL', 'source': 'finnhub_quotes'})['price'] == 5.0


def test_the_api_lists_sources_without_secrets_and_only_admins_change_them(tmp_path, monkeypatch):
    monkeypatch.setenv('QUANTERM_DB_PATH', str(tmp_path / 'api.sqlite3'))
    app = create_app(store=ResearchStore(str(tmp_path / 'api.sqlite3')))
    client = app.test_client()
    found = client.get('/v1/data-sources').get_json()
    assert found['can_manage'] is True and found['defaults']['history'] == 'yahoo_daily'
    tiingo = next(p for p in found['providers'] if p['key'] == 'tiingo')
    assert tiingo['status'] == 'needs_key' and tiingo['credential']['label'] == 'API token' and 'tiingo_daily' in tiingo['sources']
    changed = client.patch('/v1/data-sources/tiingo', json={'credential': 'super-secret-token-9876'}).get_json()
    assert changed['provider']['status'] == 'ready' and changed['provider']['credential']['hint'] == '…9876'
    assert 'super-secret-token' not in json.dumps(client.get('/v1/data-sources').get_json()) and 'super-secret-token' not in json.dumps(client.get('/v1/sources').get_json())
    sec = client.patch('/v1/data-sources/sec_edgar', json={'credential': 'Ada Lovelace ada@example.com'}).get_json()['provider']
    assert sec['credential']['hint'] == 'Ada Lovelace ada@example.com', 'non-secret settings are shown in full'
    assert client.put('/v1/data-sources/defaults', json={'history': 'polygon_daily'}).status_code == 400, 'cannot default to a source without a key'
    assert client.put('/v1/data-sources/defaults', json={'history': 'tiingo_daily'}).get_json()['defaults']['history'] == 'tiingo_daily'
    monkeypatch.setattr('services.api.sources._probe', lambda key, registry: 'AAPL: 7 daily bars')
    tested = client.post('/v1/data-sources/tiingo/test').get_json()
    assert (tested['ok'], tested['detail'], tested['label']) == (True, 'AAPL: 7 daily bars', 'Tiingo')
    monkeypatch.setattr('services.api.sources._probe', lambda key, registry: (_ for _ in ()).throw(RuntimeError('HTTP 401')))
    failed = client.post('/v1/data-sources/tiingo/test').get_json()
    assert failed['ok'] is False and failed['detail'] == 'RuntimeError: HTTP 401'
    assert client.patch('/v1/data-sources/nope', json={}).status_code == 404

    monkeypatch.setenv('QUANTERM_AUTH', 'on')
    secured = create_app(store=ResearchStore(str(tmp_path / 'api.sqlite3')))
    secured.extensions['users'].create({'username': 'root', 'password': 'password-123', 'role': 'admin'})
    secured.extensions['users'].create({'username': 'rita', 'password': 'password-123', 'role': 'researcher'})
    login = lambda name: secured.test_client().post('/v1/auth/login', json={'username': name, 'password': 'password-123'}).get_json()['token']
    rita = secured.test_client()
    rita.environ_base['HTTP_AUTHORIZATION'] = f"Bearer {login('rita')}"
    assert rita.get('/v1/data-sources').get_json()['can_manage'] is False
    assert rita.patch('/v1/data-sources/tiingo', json={'enabled': False}).status_code == 403
