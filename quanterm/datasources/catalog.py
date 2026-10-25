"""Every market-data provider QuanTerm can use, what it supplies, and the selectable sources built on it.

A *provider* is a data vendor (Yahoo Finance, Alpha Vantage, Polygon.io, …) with an optional credential. A *source* is one
capability of a provider that pages can pick: daily history, quotes, option chains or a tick stream. Source ids are stable
(``yahoo_daily``, ``alpha_history``, …) because saved datasets, caches and settings refer to them.

Providers without a selectable source (FRED, SEC EDGAR, Unusual Whales, crypto exchanges) still live here so their
credentials are configured in the same place.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

DAILY = ('1d',)
YAHOO_INTERVALS = ('1d', '1wk', '1mo', '1m', '5m', '15m', '30m', '60m')
ALPHA_INTERVALS = ('1d', '1wk', '1mo', '1m', '5m', '15m', '30m', '60m')
KINDS = ('history', 'quotes', 'options', 'stream')


@dataclass(frozen=True)
class Credential:
    env: str                      # environment variable that also supplies it (kept for servers configured by env)
    label: str                    # what the settings form asks for
    required: bool = True         # False: the provider works without it, with less (e.g. FRED's keyless CSV)
    secret: bool = True           # False for non-secret settings such as SEC's contact string


@dataclass(frozen=True)
class Provider:
    key: str
    label: str
    capabilities: Tuple[str, ...]           # history, quotes, options, stream, macro, fundamentals, news, crypto
    summary: str
    credential: Optional[Credential] = None
    website: str = ''
    signup: str = ''
    limits: str = ''
    config: Dict[str, Any] = field(default_factory=dict)  # endpoint settings passed to the connector


@dataclass(frozen=True)
class Source:
    id: str
    provider: str
    kind: str
    label: str
    intervals: Tuple[str, ...] = DAILY
    adjusted: bool = False                  # supplies split/dividend adjustment (adjusted_close) for backtests
    config: Dict[str, Any] = field(default_factory=dict)


PROVIDERS: Dict[str, Provider] = {p.key: p for p in [
    Provider('yahoo_finance', 'Yahoo Finance', ('history', 'quotes', 'options', 'stream'),
             'Global stocks, ETFs, indices, FX, futures and crypto: adjusted daily and intraday history, quotes, options and a live tick stream.',
             website='https://finance.yahoo.com', limits='Public endpoints without an SLA; may rate limit or change without notice.',
             config={'base_url': 'https://query1.finance.yahoo.com', 'events': 'history|div|split', 'include_adjusted_close': True}),
    Provider('alpha_vantage', 'Alpha Vantage', ('history', 'quotes', 'fundamentals'),
             'US stocks and ETFs: adjusted daily, weekly, monthly and intraday history, quotes, plus EPS estimates for earnings events.',
             Credential('ALPHAVANTAGE_API_KEY', 'API key'), website='https://www.alphavantage.co', signup='https://www.alphavantage.co/support/#api-key',
             limits='Free: 25 requests a day; full adjusted history needs a premium plan.',
             config={'base_url': 'https://www.alphavantage.co/query', 'history_function': 'TIME_SERIES_DAILY_ADJUSTED', 'outputsize': 'compact'}),
    Provider('polygon', 'Polygon.io', ('history', 'quotes'),
             'US stocks and ETFs: daily bars from the consolidated tape and previous-session quotes.',
             Credential('POLYGON_API_KEY', 'API key'), website='https://polygon.io', signup='https://polygon.io/dashboard/signup',
             limits='Free: 5 requests a minute, end-of-day data, two years of history.', config={'base_url': 'https://api.polygon.io'}),
    Provider('tiingo', 'Tiingo', ('history', 'quotes'),
             'US stocks and ETFs: 30+ years of split- and dividend-adjusted daily history and IEX real-time quotes.',
             Credential('TIINGO_API_KEY', 'API token'), website='https://www.tiingo.com', signup='https://www.tiingo.com/account/api/token',
             limits='Free: 50 symbols an hour, 1,000 requests a day.', config={'base_url': 'https://api.tiingo.com'}),
    Provider('twelve_data', 'Twelve Data', ('history', 'quotes'),
             'Global stocks, ETFs, FX and crypto: daily history and quotes.',
             Credential('TWELVE_DATA_API_KEY', 'API key'), website='https://twelvedata.com', signup='https://twelvedata.com/register',
             limits='Free: 8 requests a minute, 800 a day.', config={'base_url': 'https://api.twelvedata.com'}),
    Provider('finnhub', 'Finnhub', ('quotes',), 'Real-time US stock quotes.',
             Credential('FINNHUB_API_KEY', 'API key'), website='https://finnhub.io', signup='https://finnhub.io/register',
             limits='Free: 60 requests a minute; historical candles need a paid plan.', config={'base_url': 'https://finnhub.io/api/v1'}),
    Provider('eodhd', 'EOD Historical Data', ('history', 'quotes'),
             'Global end-of-day history with adjusted closes, and delayed quotes.',
             Credential('EODHD_API_KEY', 'API token'), website='https://eodhd.com', signup='https://eodhd.com/register',
             limits='Free: 20 requests a day, one year of history.', config={'base_url': 'https://eodhd.com/api'}),
    Provider('cboe', 'Cboe', ('options',), 'Delayed (about 15 minutes) US option chains with greeks and implied volatility; no key needed.',
             website='https://www.cboe.com/delayed_quotes/', limits='Delayed data; public endpoint.'),
    Provider('fred', 'FRED (St. Louis Fed)', ('macro',), 'Economic series for the Connectors page and research blocks; a key adds exact release dates.',
             Credential('FRED_API_KEY', 'API key', required=False), website='https://fred.stlouisfed.org', signup='https://fred.stlouisfed.org/docs/api/api_key.html',
             limits='Free. Without a key, the public CSV is used and release dates are estimated.'),
    Provider('sec_edgar', 'SEC EDGAR', ('fundamentals',), 'US company filings: fundamentals, events, insiders, holdings and the universe graph.',
             Credential('QUANTERM_SEC_USER_AGENT', 'Contact (name and email)', secret=False), website='https://www.sec.gov/edgar',
             limits='Free; the SEC requires a contact in every request and allows 10 requests a second.'),
    Provider('unusual_whales', 'Unusual Whales', ('news',), 'Market news headlines and option-flow alerts for the News & social feed.',
             Credential('UW_API_TOKEN', 'API token'), website='https://unusualwhales.com', signup='https://api.unusualwhales.com/docs', limits='Paid API.'),
    Provider('crypto_exchanges', 'Crypto exchanges (ccxt)', ('crypto',), 'Public candles from Binance, Coinbase, Kraken and others for the Connectors page.',
             website='https://github.com/ccxt/ccxt', limits='Public market data; each exchange applies its own rate limits.'),
]}

SOURCES: Dict[str, Source] = {s.id: s for s in [
    Source('yahoo_daily', 'yahoo_finance', 'history', 'Yahoo historical prices', YAHOO_INTERVALS, adjusted=True),
    Source('alpha_history', 'alpha_vantage', 'history', 'Alpha Vantage historical prices', ALPHA_INTERVALS, adjusted=True),
    Source('polygon_daily', 'polygon', 'history', 'Polygon.io daily bars'),
    Source('tiingo_daily', 'tiingo', 'history', 'Tiingo adjusted daily prices', adjusted=True),
    Source('twelve_daily', 'twelve_data', 'history', 'Twelve Data daily prices'),
    Source('eodhd_daily', 'eodhd', 'history', 'EODHD end-of-day prices', adjusted=True),
    Source('yahoo_quotes', 'yahoo_finance', 'quotes', 'Yahoo market quotes'),
    Source('alpha_quotes', 'alpha_vantage', 'quotes', 'Alpha Vantage quotes'),
    Source('polygon_quotes', 'polygon', 'quotes', 'Polygon.io previous-session quotes'),
    Source('tiingo_quotes', 'tiingo', 'quotes', 'Tiingo IEX quotes'),
    Source('twelve_quotes', 'twelve_data', 'quotes', 'Twelve Data quotes'),
    Source('finnhub_quotes', 'finnhub', 'quotes', 'Finnhub real-time quotes'),
    Source('eodhd_quotes', 'eodhd', 'quotes', 'EODHD delayed quotes'),
    Source('cboe_options', 'cboe', 'options', 'Cboe delayed option chains'),
    Source('yahoo_options', 'yahoo_finance', 'options', 'Yahoo options chains', config={'auth': {
        'type': 'yahoo_session', 'crumb_url': 'https://query2.finance.yahoo.com/v1/test/getcrumb', 'seed_path': '/quote/AAPL/', 'ignore_seed_errors': True}}),
    Source('yahoo_stream', 'yahoo_finance', 'stream', 'Yahoo live tick stream', config={'url': 'wss://streamer.finance.yahoo.com/?version=2'}),
]}

# Used when nobody has chosen a default for a kind (keyless, so they always work).
FALLBACK_DEFAULTS: Dict[str, str] = {'history': 'yahoo_daily', 'quotes': 'yahoo_quotes', 'options': 'cboe_options', 'stream': 'yahoo_stream'}


def sources_for(kind: str) -> List[Source]:
    return [source for source in SOURCES.values() if source.kind == kind]


def credential_env(provider: str) -> Optional[str]:
    spec = PROVIDERS[provider].credential
    return spec.env if spec else None
