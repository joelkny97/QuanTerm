"""Research feed operations shared by web-facing adapters."""
from __future__ import annotations

import asyncio
import math
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from threading import RLock
from typing import Any, Dict, Optional

from quanterm.core.instruments import validate_symbol

from quanterm.datasources import catalog
from quanterm.datasources.connectors import CONNECTORS
from quanterm.datasources.settings import default_source

from .api import DEFAULT_PROVIDER_REGISTRY
from .market_data import MarketDataProviderError, YahooResearchData
from .sources import ApiDataSources
from .sockets import WebSocketApiDataFeed, YahooPricingDecoder


def ticker(value: Any) -> str:
    """Provider symbol: equities plus indices (^GSPC), FX (EURUSD=X), futures (ES=F) and crypto (BTC-USD)."""
    return validate_symbol(value)


class ResearchDataHub:
    def __init__(self, sources: Optional[ApiDataSources] = None) -> None:
        self.sources = sources or ApiDataSources()
        self._quotes: Dict[tuple[str, str], tuple[float, Dict[str, Any]]] = {}
        self._lock = RLock()

    def history(self, payload: Dict[str, Any], *, live: bool = False) -> Dict[str, Any]:
        name = payload.get('source') or default_source('history')
        config = self.sources.resolve(name, 'history')
        source = catalog.SOURCES[name]
        interval = payload.get('interval', '1d')
        if interval not in source.intervals:
            raise ValueError(f"{source.label} supports {', '.join(source.intervals)} bars; pick another source for {interval}")
        if live and config['provider'] != 'yahoo_finance':
            raise ValueError('live daily monitoring refreshes every 30 seconds and uses Yahoo; fetch other providers manually')
        if payload.get('outputsize') not in (None, 'compact', 'full'):
            raise ValueError('outputsize must be compact or full')
        if payload.get('outputsize'):
            config['outputsize'] = payload['outputsize']
        if config['provider'] == 'alpha_vantage':
            interval = payload.get('interval', '1d')
            if interval != '1d':
                config.pop('history_function', None)
            function = payload.get('function')
            if function:
                if function not in ('TIME_SERIES_DAILY', 'TIME_SERIES_DAILY_ADJUSTED', 'TIME_SERIES_INTRADAY', 'TIME_SERIES_WEEKLY', 'TIME_SERIES_MONTHLY'):
                    raise ValueError('unsupported Alpha Vantage function')
                expected = {'TIME_SERIES_DAILY': ('1d',), 'TIME_SERIES_DAILY_ADJUSTED': ('1d',), 'TIME_SERIES_WEEKLY': ('1wk',), 'TIME_SERIES_MONTHLY': ('1mo',), 'TIME_SERIES_INTRADAY': ('1m', '5m', '15m', '30m', '60m', '1h')}
                if interval not in expected[function]:
                    raise ValueError('history function does not match the selected interval')
                config['history_function'] = function
        provider = DEFAULT_PROVIDER_REGISTRY.get(config['provider'])
        result = YahooResearchData(provider, provider_config=config, source_name=provider.display_name).fetch(payload, live=live)
        result['source'] = name
        if config['provider'] != 'yahoo_finance' and result['interval'] == '1d' and any('adjusted_close' not in row for row in result['rows']):
            hint = 'fetch TIME_SERIES_DAILY_ADJUSTED' if config['provider'] == 'alpha_vantage' else 'use an adjusted source (Yahoo, Alpha Vantage, Tiingo or EODHD)'
            result.update(backtest_ready=False, validation_error=f'{provider.display_name} bars here carry no split or dividend adjustments; {hint} for backtesting.')
        return result

    def options(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Option chain for one expiration. Cboe (delayed, keyless) is the default; Yahoo falls back to Cboe when it fails."""
        name = payload.get('source') or default_source('options')
        config = self.sources.resolve(name, 'options')
        symbol = ticker(payload.get('symbol'))
        expiration = payload.get('expiration') or None
        if expiration:
            date.fromisoformat(expiration)
        notes = []
        if config['provider'] == 'yahoo_finance':
            try:
                if expiration:
                    config['expiration'] = expiration
                rows = list(DEFAULT_PROVIDER_REGISTRY.get(config['provider']).fetch_options([symbol], config, timeout=8, max_retries=0))
                if not rows:
                    raise ValueError('empty chain')
                return {'symbol': symbol, 'source': name, 'provider': 'Yahoo Finance', 'rows': rows, 'bar_count': len(rows), 'kind': 'options', 'backtest_ready': False,
                        'fetched_at': datetime.now(timezone.utc).isoformat()}
            except Exception:
                notes.append('Yahoo options were unavailable (session or rate limit); showing Cboe delayed quotes instead.')
        from .options import fetch_chain
        try:
            chain = fetch_chain(symbol, expiration=expiration)
        except ValueError:
            raise
        except Exception as exc:
            raise MarketDataProviderError('Options fetch failed; Cboe delayed quotes are unreachable right now.') from exc
        notes.append(f"Cboe delayed quotes as of {chain['quote_time']} (about 15 minutes behind); greeks and implied volatility from Cboe.")
        return {'symbol': symbol, 'source': 'cboe_options', 'provider': 'Cboe', 'rows': chain['rows'], 'bar_count': len(chain['rows']), 'kind': 'options',
                'backtest_ready': False, 'fetched_at': datetime.now(timezone.utc).isoformat(), 'expiration': chain['expiration'],
                'expirations': chain['expirations'], 'underlying': chain['underlying'], 'iv30': chain['iv30'], 'note': ' '.join(notes)}

    def quote(self, item: Dict[str, Any]) -> Dict[str, Any]:
        symbol, name = ticker(item.get('symbol')), item.get('source') or default_source('quotes')
        config = self.sources.resolve(name, 'quotes')
        key = (name, symbol)
        ttl = {'yahoo_finance': 30, 'alpha_vantage': 300}.get(config['provider'], 60)  # keyed providers have small free quotas
        with self._lock:
            cached = self._quotes.get(key)
        if cached and time.monotonic() - cached[0] < ttl:
            return {**cached[1], 'cached': True}
        try:
            provider = DEFAULT_PROVIDER_REGISTRY.get(config['provider'])
            if config['provider'] == 'yahoo_finance':
                quote = provider.fetch_chart_quote(symbol, config)
            elif hasattr(provider, 'fetch_quote'):
                quote = provider.fetch_quote(symbol, config)
            else:
                raw = next(iter(provider.fetch_quotes([symbol], config, timeout=8, max_retries=0)))
                quote = {'symbol': symbol, 'price': float(raw['price']), 'timestamp': raw.get('latest trading day'), 'change_percent': float(str(raw['change percent']).rstrip('%')), 'currency': 'USD'}
            if not math.isfinite(quote['price']) or quote['price'] <= 0:
                raise ValueError('invalid quote price')
            result = {**quote, 'source': name, 'status': 'ok', 'cached': False, 'fetched_at': datetime.now(timezone.utc).isoformat(), 'note': 'Provider timestamp shown; may be delayed or last-session data.'}
            with self._lock:
                self._quotes[key] = (time.monotonic(), result)
            return result
        except Exception:
            return {**(cached[1] if cached else {}), 'symbol': symbol, 'source': name, 'status': 'stale' if cached else 'error', 'error': 'Provider quote unavailable; retry later.'}

    def quotes(self, items: list[Dict[str, Any]]) -> list[Dict[str, Any]]:
        if not isinstance(items, list) or not 1 <= len(items) <= 12:
            raise ValueError('provide 1–12 ticker/source pairs')
        def fetch(item: Dict[str, Any]) -> Dict[str, Any]:
            try:
                return self.quote(item)
            except (ValueError, TypeError) as exc:
                return {'symbol': item.get('symbol', ''), 'source': item.get('source', ''), 'status': 'error', 'error': str(exc)}
        if not all(isinstance(item, dict) for item in items):
            raise ValueError('ticker entries must be objects')
        with ThreadPoolExecutor(max_workers=4) as pool:
            return list(pool.map(fetch, items))

    def stream(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        name = payload.get('source', 'yahoo_stream')
        config = self.sources.resolve(name, 'stream')
        values = payload.get('symbols', '')
        if not isinstance(values, str):
            raise ValueError('symbols must be comma separated')
        symbols = [ticker(value.strip()) for value in values.split(',')]
        if not 1 <= len(symbols) <= 12:
            raise ValueError('capture 1–12 symbols')
        count = payload.get('count', 10)
        if type(count) is not int or not 1 <= count <= 100:
            raise ValueError('count must be between 1 and 100')
        rows: list[Dict[str, Any]] = []
        async def collect() -> None:
            feed = WebSocketApiDataFeed(symbols, config['url'], decoder=YahooPricingDecoder())
            try:
                async for message in feed:
                    if message.get('symbol') in symbols and isinstance(message.get('price'), (float, int)) and math.isfinite(message['price']):
                        message.pop('protobuf', None)
                        rows.append(message)
                        if len(rows) >= count:
                            break
            finally:
                feed.close()
        async def bounded() -> None:
            try:
                await asyncio.wait_for(collect(), timeout=10)
            except asyncio.TimeoutError:
                pass
        try:
            asyncio.run(bounded())
        except Exception as exc:
            raise MarketDataProviderError('Live stream unavailable; check connectivity and provider access.') from exc
        return {'symbol': ','.join(symbols), 'source': name, 'provider': 'Yahoo Finance', 'kind': 'ticks', 'rows': rows, 'bar_count': len(rows), 'backtest_ready': False, 'fetched_at': datetime.now(timezone.utc).isoformat(), 'note': 'Up to 10 seconds of received ticks. No messages can mean a closed market. Ticks require aggregation before daily backtesting.'}
