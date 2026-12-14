"""Market-data sources: one catalog of providers and sources, one place to configure them (Settings → Data sources).

- ``catalog``: providers (Yahoo Finance, Alpha Vantage, Polygon.io, Tiingo, Twelve Data, Finnhub, EODHD, Cboe,
  FRED, SEC EDGAR, Unusual Whales, crypto exchanges) and the selectable sources built on them.
- ``settings``: enabled providers, encrypted API keys and default sources, stored in the research database;
  ``credential(env)`` and ``default_source(kind)`` are what the rest of the code asks.
- ``connectors``: HTTP clients for the providers added beyond Yahoo and Alpha Vantage.
"""
from .catalog import PROVIDERS, SOURCES, sources_for
from .settings import credential, default_source, provider_enabled

__all__ = ['PROVIDERS', 'SOURCES', 'sources_for', 'credential', 'default_source', 'provider_enabled']
