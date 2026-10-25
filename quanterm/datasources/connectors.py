"""HTTP connectors for the providers beyond Yahoo Finance and Alpha Vantage.

Each connector has the shape the data hub expects:

- ``fetch_ohlcv(symbol, start, end, timeframe, config, …)`` yields daily rows
  ``{symbol, timestamp, open, high, low, close, volume, available_time}``, plus ``adjusted_close``, ``dividend`` and
  ``split_ratio`` when the provider supplies them;
- ``fetch_quote(symbol, config, …)`` returns ``{symbol, price, timestamp, change_percent, currency}``.

Keys come from ``config['api_key']``, which the source registry fills from Settings → Data sources or the environment.
Request formats follow each provider's public documentation; "Test connection" in Settings checks them against a live key.
"""
from __future__ import annotations

import json
import time
import urllib.parse
import urllib.request
from datetime import date, datetime, timezone
from typing import Any, Callable, Dict, Iterable, Mapping, Optional, Union

from quanterm.feeds.api import DEFAULT_HTTP_HEADERS, ApiAuthorizationError, ApiRateLimitError, _open_with_retries

Opener = Optional[Callable[..., Any]]


class ProviderDataError(RuntimeError):
    """The provider answered, but not with data: an unknown symbol, a plan limit or a message in the body."""


def _day(value: Union[str, datetime, date]) -> str:
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return str(value)[:10]


def _iso_day(day: str) -> str:
    return datetime.fromisoformat(day[:10]).replace(tzinfo=timezone.utc).isoformat()


def _float(value: Any) -> Optional[float]:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number else None


def _key(config: Mapping[str, Any], provider: str) -> str:
    key = config.get('api_key')
    if not key:
        raise ValueError(f'add a {provider} API key in Settings → Data sources')
    return str(key)


class _Http:
    name = ''
    display_name = ''

    def _get(self, url: str, params: Mapping[str, Any], *, urlopen: Opener, timeout: float, max_retries: int, backoff_seconds: float,
             sleep: Callable[[float], None] = time.sleep, headers: Optional[Dict[str, str]] = None) -> bytes:
        query = urllib.parse.urlencode({key: value for key, value in params.items() if value is not None})
        request = urllib.request.Request(f'{url}?{query}' if query else url, headers={**DEFAULT_HTTP_HEADERS, **(headers or {})}, method='GET')
        with _open_with_retries(opener=urlopen or urllib.request.urlopen, request=request, timeout=timeout, provider=self.display_name,
                                max_retries=max_retries, backoff_seconds=backoff_seconds, sleep=sleep) as response:
            return response.read()

    def _json(self, *args: Any, **kwargs: Any) -> Any:
        body = self._get(*args, **kwargs)
        try:
            return json.loads(body)
        except ValueError as exc:
            raise ProviderDataError(f'{self.display_name} returned an unreadable response') from exc

    @staticmethod
    def _row(symbol: str, day: str, open_: Any, high: Any, low: Any, close: Any, volume: Any, **extra: Any) -> Dict[str, Any]:
        stamp = _iso_day(day)
        row = {'symbol': symbol.upper(), 'timestamp': stamp, 'open': _float(open_), 'high': _float(high), 'low': _float(low), 'close': _float(close),
               'volume': _float(volume) or 0, 'available_time': stamp}
        row.update({key: _float(value) for key, value in extra.items() if value is not None})
        return row


class PolygonProvider(_Http):
    name, display_name = 'polygon', 'Polygon.io'

    def fetch_ohlcv(self, symbol: str, start: Any, end: Any, timeframe: str, config: Mapping[str, Any], urlopen: Opener = None,
                    timeout: float = 20, max_retries: int = 2, backoff_seconds: float = 1.0) -> Iterable[Dict[str, Any]]:
        payload = self._json(f"{config['base_url']}/v2/aggs/ticker/{urllib.parse.quote(symbol.upper())}/range/1/day/{_day(start)}/{_day(end)}",
                             {'adjusted': 'false', 'sort': 'asc', 'limit': 50000, 'apiKey': _key(config, self.display_name)},
                             urlopen=urlopen, timeout=timeout, max_retries=max_retries, backoff_seconds=backoff_seconds)
        self._check(payload, symbol)
        for bar in payload.get('results') or []:
            day = datetime.fromtimestamp(bar['t'] / 1000, tz=timezone.utc).date().isoformat()
            yield self._row(symbol, day, bar.get('o'), bar.get('h'), bar.get('l'), bar.get('c'), bar.get('v'))

    def fetch_quote(self, symbol: str, config: Mapping[str, Any], urlopen: Opener = None, timeout: float = 8) -> Dict[str, Any]:
        payload = self._json(f"{config['base_url']}/v2/aggs/ticker/{urllib.parse.quote(symbol.upper())}/prev", {'adjusted': 'true', 'apiKey': _key(config, self.display_name)},
                             urlopen=urlopen, timeout=timeout, max_retries=0, backoff_seconds=1.0)
        self._check(payload, symbol)
        bars = payload.get('results') or []
        if not bars:
            raise ProviderDataError(f'Polygon.io has no previous session for {symbol}')
        bar = bars[0]
        return {'symbol': symbol.upper(), 'price': _float(bar.get('c')), 'timestamp': datetime.fromtimestamp(bar['t'] / 1000, tz=timezone.utc).isoformat(),
                'change_percent': (bar['c'] / bar['o'] - 1) * 100 if bar.get('o') else None, 'currency': 'USD', 'note': 'previous session close; change is open to close'}

    def _check(self, payload: Any, symbol: str) -> None:
        if not isinstance(payload, dict):
            raise ProviderDataError('Polygon.io returned an unexpected response')
        if payload.get('status') in ('ERROR', 'NOT_AUTHORIZED'):
            raise ProviderDataError(f"Polygon.io: {payload.get('error') or payload.get('message') or payload['status']}")


class TiingoProvider(_Http):
    name, display_name = 'tiingo', 'Tiingo'

    def _auth(self, config: Mapping[str, Any]) -> Dict[str, str]:
        return {'Authorization': f'Token {_key(config, self.display_name)}', 'Content-Type': 'application/json'}

    def fetch_ohlcv(self, symbol: str, start: Any, end: Any, timeframe: str, config: Mapping[str, Any], urlopen: Opener = None,
                    timeout: float = 20, max_retries: int = 2, backoff_seconds: float = 1.0) -> Iterable[Dict[str, Any]]:
        payload = self._json(f"{config['base_url']}/tiingo/daily/{urllib.parse.quote(symbol.lower())}/prices", {'startDate': _day(start), 'endDate': _day(end)},
                             urlopen=urlopen, timeout=timeout, max_retries=max_retries, backoff_seconds=backoff_seconds, headers=self._auth(config))
        if isinstance(payload, dict):
            raise ProviderDataError(f"Tiingo: {payload.get('detail') or payload}")
        for bar in payload:
            yield self._row(symbol, bar['date'], bar.get('open'), bar.get('high'), bar.get('low'), bar.get('close'), bar.get('volume'),
                            adjusted_close=bar.get('adjClose'), dividend=bar.get('divCash'), split_ratio=bar.get('splitFactor'))

    def fetch_quote(self, symbol: str, config: Mapping[str, Any], urlopen: Opener = None, timeout: float = 8) -> Dict[str, Any]:
        payload = self._json(f"{config['base_url']}/iex/{urllib.parse.quote(symbol.lower())}", {}, urlopen=urlopen, timeout=timeout, max_retries=0,
                             backoff_seconds=1.0, headers=self._auth(config))
        if not isinstance(payload, list) or not payload:
            raise ProviderDataError(f'Tiingo has no IEX quote for {symbol}')
        quote = payload[0]
        price = _float(quote.get('last')) or _float(quote.get('tngoLast'))
        previous = _float(quote.get('prevClose'))
        return {'symbol': symbol.upper(), 'price': price, 'timestamp': quote.get('timestamp'),
                'change_percent': (price / previous - 1) * 100 if price and previous else None, 'currency': 'USD'}


class TwelveDataProvider(_Http):
    name, display_name = 'twelve_data', 'Twelve Data'

    @staticmethod
    def _symbol(symbol: str) -> str:
        """EURUSD=X → EUR/USD, BTC-USD → BTC/USD; stocks unchanged."""
        if symbol.endswith('=X') and len(symbol) == 8:
            return f'{symbol[:3]}/{symbol[3:6]}'
        if '-' in symbol and symbol.split('-')[1] in ('USD', 'USDT', 'EUR'):
            return symbol.replace('-', '/')
        return symbol.upper()

    def _check(self, payload: Any) -> None:
        if isinstance(payload, dict) and payload.get('status') == 'error':
            raise ProviderDataError(f"Twelve Data: {payload.get('message', 'error')}")

    def fetch_ohlcv(self, symbol: str, start: Any, end: Any, timeframe: str, config: Mapping[str, Any], urlopen: Opener = None,
                    timeout: float = 20, max_retries: int = 2, backoff_seconds: float = 1.0) -> Iterable[Dict[str, Any]]:
        payload = self._json(f"{config['base_url']}/time_series", {'symbol': self._symbol(symbol), 'interval': '1day', 'start_date': _day(start), 'end_date': _day(end),
                                                                  'order': 'ASC', 'outputsize': 5000, 'apikey': _key(config, self.display_name)},
                             urlopen=urlopen, timeout=timeout, max_retries=max_retries, backoff_seconds=backoff_seconds)
        self._check(payload)
        for bar in payload.get('values') or []:
            yield self._row(symbol, bar['datetime'], bar.get('open'), bar.get('high'), bar.get('low'), bar.get('close'), bar.get('volume'))

    def fetch_quote(self, symbol: str, config: Mapping[str, Any], urlopen: Opener = None, timeout: float = 8) -> Dict[str, Any]:
        payload = self._json(f"{config['base_url']}/quote", {'symbol': self._symbol(symbol), 'apikey': _key(config, self.display_name)},
                             urlopen=urlopen, timeout=timeout, max_retries=0, backoff_seconds=1.0)
        self._check(payload)
        return {'symbol': symbol.upper(), 'price': _float(payload.get('close')), 'timestamp': payload.get('datetime'),
                'change_percent': _float(payload.get('percent_change')), 'currency': payload.get('currency') or 'USD'}


class FinnhubProvider(_Http):
    name, display_name = 'finnhub', 'Finnhub'

    def fetch_quote(self, symbol: str, config: Mapping[str, Any], urlopen: Opener = None, timeout: float = 8) -> Dict[str, Any]:
        payload = self._json(f"{config['base_url']}/quote", {'symbol': symbol.upper(), 'token': _key(config, self.display_name)},
                             urlopen=urlopen, timeout=timeout, max_retries=0, backoff_seconds=1.0)
        if not isinstance(payload, dict) or payload.get('error'):
            raise ProviderDataError(f"Finnhub: {payload.get('error') if isinstance(payload, dict) else 'unexpected response'}")
        if not payload.get('c') or not payload.get('t'):
            raise ProviderDataError(f'Finnhub has no quote for {symbol} (unknown symbol or not covered by the plan)')
        return {'symbol': symbol.upper(), 'price': _float(payload['c']), 'timestamp': datetime.fromtimestamp(payload['t'], tz=timezone.utc).isoformat(),
                'change_percent': _float(payload.get('dp')), 'currency': 'USD'}


class EodhdProvider(_Http):
    name, display_name = 'eodhd', 'EOD Historical Data'

    @staticmethod
    def _symbol(symbol: str) -> str:
        """AAPL → AAPL.US, BRK.B → BRK-B.US; symbols that already name an exchange (VOD.LSE) are kept."""
        text = symbol.upper()
        if '.' in text and len(text.rsplit('.', 1)[1]) >= 2:
            return text
        return text.replace('.', '-') + '.US'

    def fetch_ohlcv(self, symbol: str, start: Any, end: Any, timeframe: str, config: Mapping[str, Any], urlopen: Opener = None,
                    timeout: float = 20, max_retries: int = 2, backoff_seconds: float = 1.0) -> Iterable[Dict[str, Any]]:
        payload = self._json(f"{config['base_url']}/eod/{urllib.parse.quote(self._symbol(symbol))}",
                             {'from': _day(start), 'to': _day(end), 'period': 'd', 'fmt': 'json', 'api_token': _key(config, self.display_name)},
                             urlopen=urlopen, timeout=timeout, max_retries=max_retries, backoff_seconds=backoff_seconds)
        if not isinstance(payload, list):
            raise ProviderDataError(f"EODHD: {payload.get('message') if isinstance(payload, dict) else 'unexpected response'}")
        for bar in payload:
            yield self._row(symbol, bar['date'], bar.get('open'), bar.get('high'), bar.get('low'), bar.get('close'), bar.get('volume'),
                            adjusted_close=bar.get('adjusted_close'))

    def fetch_quote(self, symbol: str, config: Mapping[str, Any], urlopen: Opener = None, timeout: float = 8) -> Dict[str, Any]:
        payload = self._json(f"{config['base_url']}/real-time/{urllib.parse.quote(self._symbol(symbol))}", {'fmt': 'json', 'api_token': _key(config, self.display_name)},
                             urlopen=urlopen, timeout=timeout, max_retries=0, backoff_seconds=1.0)
        if not isinstance(payload, dict) or _float(payload.get('close')) in (None, 0.0):
            raise ProviderDataError(f'EODHD has no quote for {symbol}')
        stamp = payload.get('timestamp')
        return {'symbol': symbol.upper(), 'price': _float(payload['close']),
                'timestamp': datetime.fromtimestamp(stamp, tz=timezone.utc).isoformat() if isinstance(stamp, (int, float)) else stamp,
                'change_percent': _float(payload.get('change_p')), 'currency': 'USD'}


CONNECTORS = [PolygonProvider(), TiingoProvider(), TwelveDataProvider(), FinnhubProvider(), EodhdProvider()]


def register(registry: Any = None) -> None:
    """Adds these connectors to the provider registry the data hub uses (alongside Yahoo Finance and Alpha Vantage)."""
    from quanterm.feeds.api import DEFAULT_PROVIDER_REGISTRY
    for connector in CONNECTORS:
        (registry or DEFAULT_PROVIDER_REGISTRY).register(connector)


register()
__all__ = ['CONNECTORS', 'ProviderDataError', 'ApiAuthorizationError', 'ApiRateLimitError']
