"""Data connectors: files and URLs, FRED macro series and crypto exchange candles.

Every connector returns a dataset document compatible with ResearchStore.save_dataset:
daily or intraday rows with `timestamp` plus OHLCV, or a single-value `series`
mapped to `close` (open/high/low equal close) so it can be used in research.
"""
from __future__ import annotations

import io
import ipaddress
import os
import socket
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, Optional
from urllib.parse import urlsplit

import numpy as np
import pandas as pd

from quanterm.core.instruments import validate_symbol

MAX_ROWS = 20_000
MAX_BYTES = 25 * 1024 * 1024
FORMATS = ('csv', 'json', 'jsonl', 'parquet', 'xlsx')
TIMESTAMP_COLUMNS = ('timestamp', 'date', 'datetime', 'time', 'observation_date', 'period', 'day')
CLOSE_COLUMNS = ('close', 'adj close', 'adj_close', 'adjusted_close', 'price', 'value', 'last')
POPULAR_FRED = [
    ('DGS10', '10-year Treasury yield'), ('DGS2', '2-year Treasury yield'), ('T10Y2Y', '10y–2y Treasury spread'),
    ('FEDFUNDS', 'Effective federal funds rate'), ('CPIAUCSL', 'CPI, all urban consumers'), ('UNRATE', 'Unemployment rate'),
    ('VIXCLS', 'CBOE VIX'), ('BAMLH0A0HYM2', 'High-yield OAS'), ('DTWEXBGS', 'Trade-weighted US dollar'), ('DCOILWTICO', 'WTI crude spot'),
]


class ConnectorError(ValueError):
    """User-facing connector failure (bad input, unreachable source, unsupported format)."""


def _credential(name: str) -> Optional[str]:
    from quanterm.datasources.settings import credential
    return credential(name)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


# Parsing --------------------------------------------------------------------------------

def read_table(content: bytes, fmt: str) -> pd.DataFrame:
    if len(content) > MAX_BYTES:
        raise ConnectorError('file exceeds 25 MB')
    fmt = fmt.lower().lstrip('.')
    fmt = {'pq': 'parquet', 'ndjson': 'jsonl', 'xls': 'xlsx', 'txt': 'csv'}.get(fmt, fmt)
    try:
        if fmt == 'csv':
            return pd.read_csv(io.BytesIO(content))
        if fmt == 'json':
            return pd.read_json(io.BytesIO(content))
        if fmt == 'jsonl':
            return pd.read_json(io.BytesIO(content), lines=True)
        if fmt == 'parquet':
            return pd.read_parquet(io.BytesIO(content))
        if fmt == 'xlsx':
            return pd.read_excel(io.BytesIO(content))
    except ImportError as exc:
        raise ConnectorError(f'{fmt} support needs an optional package: {exc.name}') from exc
    except (ValueError, UnicodeDecodeError) as exc:
        raise ConnectorError(f'unable to parse {fmt}: {exc}') from exc
    raise ConnectorError(f'choose one of {", ".join(FORMATS)}')


def _find(columns: list[str], candidates: tuple, chosen: Optional[str]) -> Optional[str]:
    lookup = {column.lower().strip(): column for column in columns}
    if chosen:
        if chosen not in columns and chosen.lower() not in lookup:
            raise ConnectorError(f'column {chosen!r} not found; available: {", ".join(columns[:20])}')
        return chosen if chosen in columns else lookup[chosen.lower()]
    return next((lookup[name] for name in candidates if name in lookup), None)


def normalize(frame: pd.DataFrame, *, symbol: str, mapping: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """Map arbitrary tabular data to timestamped OHLCV rows. Returns rows, kind and the mapping used."""
    mapping = dict(mapping or {})
    if set(mapping) - {'timestamp', 'open', 'high', 'low', 'close', 'volume'}:
        raise ConnectorError('mapping keys are timestamp, open, high, low, close and volume')
    if frame.empty:
        raise ConnectorError('the source returned no rows')
    columns = [str(column) for column in frame.columns]
    frame.columns = columns
    stamp = _find(columns, TIMESTAMP_COLUMNS, mapping.get('timestamp'))
    if stamp is None:
        raise ConnectorError('could not find a date/timestamp column; choose one in the column mapping')
    numeric = [column for column in columns if column != stamp and pd.api.types.is_numeric_dtype(frame[column])]
    close = _find(columns, CLOSE_COLUMNS, mapping.get('close')) or (numeric[0] if len(numeric) == 1 else None)
    if close is None:
        raise ConnectorError(f'could not pick a value column; choose close from: {", ".join(numeric[:20]) or "no numeric columns"}')
    fields = {name: _find(columns, (name,), mapping.get(name)) for name in ('open', 'high', 'low', 'volume')}
    times = pd.to_datetime(frame[stamp], utc=True, errors='coerce')
    values = pd.to_numeric(frame[close], errors='coerce')
    table = pd.DataFrame({'timestamp': times, 'close': values})
    for name, column in fields.items():
        table[name] = pd.to_numeric(frame[column], errors='coerce') if column else (None if name == 'volume' else values)
    table = table.dropna(subset=['timestamp', 'close']).drop_duplicates('timestamp', keep='last').sort_values('timestamp')
    if table.empty:
        raise ConnectorError('no rows had both a valid date and a numeric value')
    if len(table) > MAX_ROWS:
        table = table.iloc[-MAX_ROWS:]
    daily = bool((table['timestamp'].dt.normalize() == table['timestamp']).all())
    kind = 'ohlcv' if all(fields[name] for name in ('open', 'high', 'low')) else 'series'
    rows = []
    for record in table.itertuples(index=False):
        row = {'symbol': symbol, 'timestamp': record.timestamp.strftime('%Y-%m-%d') if daily else record.timestamp.isoformat(),
               'open': float(record.open), 'high': float(record.high), 'low': float(record.low), 'close': float(record.close),
               'volume': None if record.volume is None or pd.isna(record.volume) else float(record.volume)}
        row['high'], row['low'] = max(row['high'], row['open'], row['close']), min(row['low'], row['open'], row['close'])
        rows.append(row)
    return {'rows': rows, 'kind': kind, 'interval': '1d' if daily else 'intraday',
            'mapping': {'timestamp': stamp, 'close': close, **{k: v for k, v in fields.items() if v}}, 'columns': columns}


def dataset(symbol: str, provider: str, source: str, parsed: Dict[str, Any], provenance: Dict[str, Any]) -> Dict[str, Any]:
    rows = parsed['rows']
    backtest_ready = parsed['kind'] == 'ohlcv' and parsed['interval'] == '1d' and len(rows) <= 2000
    issue = None if backtest_ready else ('Single-value series: usable in research and as features, not as a tradable OHLCV backtest input.' if parsed['kind'] == 'series'
                                        else 'More than 2,000 bars: trim the range for the backtest lab; research uses the full history.' if len(rows) > 2000
                                        else 'Intraday rows: research and backtests use daily bars.')
    return {'symbol': symbol, 'provider': provider, 'source': source, 'interval': parsed['interval'], 'rows': rows, 'bar_count': len(rows),
            'start': rows[0]['timestamp'][:10], 'end': rows[-1]['timestamp'][:10], 'fetched_at': _now(), 'kind': parsed['kind'],
            'backtest_ready': backtest_ready, 'validation_error': issue, 'mapping': parsed['mapping'], 'columns': parsed['columns'], 'provenance': provenance,
            'excluded_incomplete': 0, 'latest': {'row': rows[-1], 'complete': True}, 'assumptions': [f'Imported from {provider}; values are provider data as received.']}


# URLs -----------------------------------------------------------------------------------

def _public_host(host: str) -> None:
    try:
        addresses = {info[4][0] for info in socket.getaddrinfo(host, None)}
    except socket.gaierror as exc:
        raise ConnectorError(f'cannot resolve {host}') from exc
    for address in addresses:
        ip = ipaddress.ip_address(address.split('%')[0])
        if not ip.is_global:
            raise ConnectorError('URLs must point to public internet hosts')


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401 - urllib hook
        raise ConnectorError('redirects are not followed; use the final URL')


def fetch_url(url: str, *, timeout: float = 20, opener: Any = None) -> tuple[bytes, str]:
    """Download a public http(s) file with size, redirect and private-address guards. Returns (bytes, format)."""
    if not isinstance(url, str) or len(url) > 2000:
        raise ConnectorError('provide an http(s) URL')
    parts = urlsplit(url)
    if parts.scheme not in ('http', 'https') or not parts.hostname or parts.username or parts.password:
        raise ConnectorError('provide an http(s) URL without credentials')
    _public_host(parts.hostname)
    request = urllib.request.Request(url, headers={'User-Agent': 'QuanTerm/1.0 data connector'})
    open_url = opener or urllib.request.build_opener(_NoRedirect).open
    try:
        with open_url(request, timeout=timeout) as response:
            content = response.read(MAX_BYTES + 1)
            content_type = (response.headers.get('Content-Type') or '').lower()
    except ConnectorError:
        raise
    except Exception as exc:
        raise ConnectorError(f'download failed: {exc}') from exc
    if len(content) > MAX_BYTES:
        raise ConnectorError('file exceeds 25 MB')
    suffix = parts.path.rsplit('.', 1)[-1].lower() if '.' in parts.path.rsplit('/', 1)[-1] else ''
    fmt = suffix if suffix in ('csv', 'json', 'jsonl', 'ndjson', 'parquet', 'pq', 'xlsx', 'xls', 'txt') else \
        'json' if 'json' in content_type else 'parquet' if 'parquet' in content_type else 'xlsx' if 'spreadsheet' in content_type else 'csv'
    return content, fmt


def from_url(url: str, *, symbol: str, fmt: Optional[str] = None, mapping: Optional[Dict[str, str]] = None, opener: Any = None) -> Dict[str, Any]:
    symbol = validate_symbol(symbol)
    content, detected = fetch_url(url, opener=opener)
    parsed = normalize(read_table(content, fmt or detected), symbol=symbol, mapping=mapping)
    return dataset(symbol, urlsplit(url).hostname or 'url', 'url', parsed, {'url': url, 'format': fmt or detected})


def from_file(content: bytes, filename: str, *, symbol: str, mapping: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    symbol = validate_symbol(symbol)
    fmt = filename.rsplit('.', 1)[-1] if '.' in filename else 'csv'
    parsed = normalize(read_table(content, fmt), symbol=symbol, mapping=mapping)
    return dataset(symbol, 'file upload', 'upload', parsed, {'filename': filename[:200]})


# FRED -----------------------------------------------------------------------------------

def from_fred(series_id: str, start: Optional[str] = None, end: Optional[str] = None, *, opener: Any = None) -> Dict[str, Any]:
    """FRED series via the public graph CSV (no key) or the API when FRED_API_KEY is set."""
    symbol = validate_symbol(series_id)
    for value in (start, end):
        if value:
            date.fromisoformat(value)
    from quanterm.datasources.settings import credential
    key = credential('FRED_API_KEY')
    if key:
        # output_type=4: each observation's initial release with its publication date (realtime_start),
        # so values and availability are point-in-time (no later revisions, no early visibility).
        query = (f'series_id={symbol}&api_key={key}&file_type=json&realtime_start=1776-07-04&realtime_end=9999-12-31&output_type=4'
                 + (f'&observation_start={start}' if start else '') + (f'&observation_end={end}' if end else ''))
        url = f'https://api.stlouisfed.org/fred/series/observations?{query}'
    else:
        url = f'https://fred.stlouisfed.org/graph/fredgraph.csv?id={symbol}' + (f'&cosd={start}' if start else '') + (f'&coed={end}' if end else '')
    open_url = opener or urllib.request.urlopen
    try:
        with open_url(urllib.request.Request(url, headers={'User-Agent': 'QuanTerm/1.0'}), timeout=20 if key else 12) as response:
            content = response.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as exc:
        raise ConnectorError(f'FRED rejected {symbol} (HTTP {exc.code}); check the series ID' + ('' if key else ' or add a FRED key in Settings → Data sources')) from exc
    except Exception as exc:
        hint = 'check network access to api.stlouisfed.org' if key else \
            "FRED's keyless CSV endpoint did not respond (it often blocks automated clients); add a free FRED API key in Settings → Data sources"
        raise ConnectorError(f'FRED request for {symbol} failed: {hint}') from exc
    if key:
        import json
        observations = json.loads(content).get('observations', [])
        frame = pd.DataFrame([{'date': item['date'], 'value': item['value'], 'released': item.get('realtime_start')} for item in observations])
    else:
        frame = pd.read_csv(io.BytesIO(content))
    if frame.empty or len(frame.columns) < 2:
        raise ConnectorError(f'FRED returned no observations for {symbol}')
    released = frame['released'] if 'released' in frame else None
    frame.columns = ['date', 'value'] + list(frame.columns[2:])
    frame['value'] = pd.to_numeric(frame['value'].replace('.', None), errors='coerce')  # FRED marks gaps with "."
    if start:
        frame = frame[frame['date'] >= start]
    if end:
        frame = frame[frame['date'] <= end]
    parsed = normalize(frame[['date', 'value']], symbol=symbol, mapping={'timestamp': 'date', 'close': 'value'})
    estimated = released is None or released.isna().all()
    releases = dict(zip(frame['date'].astype(str).str[:10], released)) if not estimated else {}
    lag = None if not estimated else release_lag([row['timestamp'][:10] for row in parsed['rows']])
    for row in parsed['rows']:
        day = row['timestamp'][:10]
        published = releases.get(day) if releases else (date.fromisoformat(day) + timedelta(days=lag)).isoformat()
        # Usable from the day after publication (release times of day are not in the data).
        row['available_time'] = f'{(date.fromisoformat(published) + timedelta(days=1)).isoformat()}T00:00:00+00:00' if published else row['timestamp']
        row['available_estimated'] = estimated
    title = dict(POPULAR_FRED).get(symbol, symbol)
    result = dataset(symbol, 'FRED', 'fred', parsed, {'series_id': symbol, 'title': title, 'api': bool(key)})
    result['assumptions'] = [f'FRED series {symbol} ({title}); gaps removed.',
                             'Values are initial releases, usable the day after their FRED publication date (point in time).' if not estimated else
                             f'Without FRED_API_KEY there are no release dates: each value is assumed public {lag} days after its observation date '
                             '(conservative estimate by frequency) and later revisions are included. Add a FRED API key in Settings → Data sources for exact first releases.']
    return result


def release_lag(days: list) -> int:
    """Conservative publication lag in days by series frequency (observation dates mark the start of the period)."""
    if len(days) < 3:
        return 60
    gaps = np.diff(sorted(pd.to_datetime(days).values.astype('datetime64[D]').astype(int)))
    spacing = float(np.median(gaps))
    if spacing <= 3:
        return 1      # daily: rates, spreads
    if spacing <= 10:
        return 7      # weekly: claims, balance sheet
    if spacing <= 40:
        return 60     # monthly: CPI, payrolls, PCE (released 1–5 weeks after month end)
    if spacing <= 120:
        return 120    # quarterly: GDP advance ~30 days after quarter end
    return 400        # annual


# Crypto ---------------------------------------------------------------------------------

CRYPTO_EXCHANGES = ('binance', 'coinbase', 'kraken', 'bitstamp', 'okx', 'bybit')
TIMEFRAMES = {'1h': 3600, '4h': 14400, '1d': 86400, '1w': 604800}


def from_crypto(exchange: str, pair: str, timeframe: str = '1d', start: Optional[str] = None, end: Optional[str] = None, *, client: Any = None) -> Dict[str, Any]:
    """Public OHLCV candles via CCXT, paged up to MAX_ROWS."""
    if exchange not in CRYPTO_EXCHANGES:
        raise ConnectorError(f'choose an exchange: {", ".join(CRYPTO_EXCHANGES)}')
    if timeframe not in TIMEFRAMES:
        raise ConnectorError(f'choose a timeframe: {", ".join(TIMEFRAMES)}')
    if not isinstance(pair, str) or '/' not in pair or len(pair) > 20:
        raise ConnectorError('pair must look like BTC/USDT')
    base, quote = (part.strip().upper() for part in pair.split('/', 1))
    symbol = validate_symbol(f'{base}-{quote}')
    if client is None:
        try:
            import ccxt
        except ImportError as exc:
            raise ConnectorError('crypto connectors need the optional ccxt package') from exc
        client = getattr(ccxt, exchange)({'enableRateLimit': True, 'timeout': 15000})
    since = int(datetime.fromisoformat(start).replace(tzinfo=timezone.utc).timestamp() * 1000) if start else None
    until = int(datetime.fromisoformat(end).replace(tzinfo=timezone.utc).timestamp() * 1000) + 86_400_000 if end else None
    candles: list = []
    try:
        for _ in range(25):
            batch = client.fetch_ohlcv(f'{base}/{quote}', timeframe=timeframe, since=since, limit=1000)
            if not batch:
                break
            candles.extend(row for row in batch if until is None or row[0] < until)
            if len(batch) < 2 or (until and batch[-1][0] >= until) or len(candles) >= MAX_ROWS or since is None:
                break
            since = batch[-1][0] + TIMEFRAMES[timeframe] * 1000
    except Exception as exc:
        raise ConnectorError(f'{exchange} request failed: {str(exc)[:200]}') from exc
    if not candles:
        raise ConnectorError(f'{exchange} returned no candles for {base}/{quote}')
    frame = pd.DataFrame(candles, columns=['timestamp', 'open', 'high', 'low', 'close', 'volume'])
    frame['timestamp'] = pd.to_datetime(frame['timestamp'], unit='ms', utc=True)
    parsed = normalize(frame, symbol=symbol)
    result = dataset(symbol, exchange, 'crypto', parsed, {'exchange': exchange, 'pair': f'{base}/{quote}', 'timeframe': timeframe})
    result['interval'] = '1d' if timeframe == '1d' else timeframe
    result['backtest_ready'] = timeframe == '1d' and len(parsed['rows']) <= 2000
    if result['backtest_ready']:
        result['validation_error'] = None
    result['assumptions'] = [f'{exchange} public {timeframe} candles for {base}/{quote} in UTC; the latest candle may still be forming.']
    return result


def catalog() -> Dict[str, Any]:
    try:
        import ccxt  # noqa: F401
        crypto = True
    except ImportError:
        crypto = False
    try:
        import openpyxl  # noqa: F401
        excel = True
    except ImportError:
        excel = False
    return {'formats': [fmt for fmt in FORMATS if fmt != 'xlsx' or excel], 'max_rows': MAX_ROWS, 'max_bytes': MAX_BYTES,
            'fred': {'available': True, 'api_key': bool(_credential('FRED_API_KEY')), 'popular': [{'id': i, 'title': t} for i, t in POPULAR_FRED]},
            'crypto': {'available': crypto, 'exchanges': list(CRYPTO_EXCHANGES), 'timeframes': list(TIMEFRAMES)}}
