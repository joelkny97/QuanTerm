"""LangChain tools exposing QuanTerm's structured reads to the agent.

Each tool calls the existing Python services directly (no HTTP), validates its symbol, and
returns compact JSON. Failures become readable strings so the agent can recover rather than
crash the turn. SEC-backed tools need ``QUANTERM_SEC_USER_AGENT`` set on the server.
"""
from __future__ import annotations

import json
from datetime import date, timedelta
from typing import Any, List, Optional

from langchain_core.tools import tool

from quanterm.core.instruments import validate_symbol

from . import market

MAX_CHARS = 6000


def _dump(value: Any) -> str:
    text = json.dumps(value, default=str)
    return text if len(text) <= MAX_CHARS else text[:MAX_CHARS] + ' …[truncated: ask for fewer periods or metrics]'


def build_tools(store: Any) -> List[Any]:
    @tool
    def get_fundamentals(symbol: str, period: str = 'Q', periods: int = 4, metrics: Optional[List[str]] = None) -> str:
        """Reported financial statement line items (revenue, gross profit, operating and net income, EPS, cash flow, capex, cash, debt,
        equity, shares) for a stock ticker from SEC filings, newest period first. period: 'Q' quarterly or 'FY' annual; periods: 1-12;
        metrics: optional list of keys such as ['revenue', 'net_income', 'eps_diluted'] (omit for all)."""
        try:
            return _dump(market.fundamentals_table(symbol, period=period, periods=periods, metrics=metrics))
        except Exception as exc:
            return f'fundamentals unavailable for {symbol}: {exc}'

    @tool
    def get_valuation(symbol: str) -> str:
        """Current valuation and quality ratios for a stock ticker at the latest close: market cap, P/E, P/S, P/B, earnings and free-cash-flow
        yield, gross/operating/net margin, ROE, debt to equity, revenue and EPS growth year over year, trailing-twelve-month revenue and income."""
        try:
            return _dump(market.valuation(symbol))
        except Exception as exc:
            return f'valuation unavailable for {symbol}: {exc}'

    @tool
    def get_price_history(symbol: str, period: str = '1y', start: Optional[str] = None, end: Optional[str] = None) -> str:
        """Daily price history summary for a ticker (stocks, ETFs, indices like ^GSPC, FX like EURUSD=X, crypto like BTC-USD): last close,
        1-day/1-week/1-month/3-month/6-month/YTD/1-year returns, 52-week high and low, volatility, average volume, max drawdown and a
        downsampled series of adjusted closes. period: 1m, 3m, 6m, 1y, 2y, 5y or 10y; or give start/end as YYYY-MM-DD."""
        try:
            return _dump(market.price_summary(symbol, period=period, start=start, end=end))
        except Exception as exc:
            return f'price history unavailable for {symbol}: {exc}'

    @tool
    def get_quote(symbol: str) -> str:
        """Latest quote for a ticker (may be delayed ~15 minutes): price, change and session. Use get_price_history for trends."""
        try:
            return _dump(market.quote(symbol))
        except Exception as exc:
            return f'quote unavailable for {symbol}: {exc}'

    @tool
    def compare_stocks(symbols: List[str]) -> str:
        """Compare 2-6 tickers side by side: last close, 1-month/3-month/YTD/1-year returns, 1-year volatility and drawdown, market cap, P/E,
        P/S, net margin, revenue growth and debt to equity."""
        try:
            return _dump(market.compare(symbols))
        except Exception as exc:
            return f'comparison unavailable: {exc}'

    @tool
    def get_events(symbol: str) -> str:
        """Recent corporate events for a stock ticker over the last ~180 days: earnings, 8-K items, filings, dividends, splits."""
        from quanterm.events import EventsService
        try:
            symbol = validate_symbol(symbol)
            end = date.today()
            data = EventsService().events(symbol, (end - timedelta(days=180)).isoformat(), end.isoformat())
        except Exception as exc:
            return f'events unavailable for {symbol}: {exc}'
        events = [{'type': e.get('type'), 'label': e.get('label'), 'session': e.get('session'), 'form': e.get('form'), 'url': e.get('url')}
                  for e in (data.get('events') or [])[:15]]
        return _dump({'symbol': data.get('symbol'), 'name': data.get('name'), 'count': data.get('count'),
                      'events': events, 'upcoming': data.get('upcoming')})

    @tool
    def get_options_metrics(symbol: str) -> str:
        """Most recent captured options metrics (implied vol, put/call, skew, greeks) for a stock ticker. Read-only; does not fetch fresh data."""
        from quanterm.options.service import OptionsMetricsService
        try:
            symbol = validate_symbol(symbol)
            found = OptionsMetricsService(store).records(symbol, limit=1)
        except Exception as exc:
            return f'options metrics unavailable for {symbol}: {exc}'
        if not found:
            return f'no options metrics captured yet for {symbol}'
        return _dump(found[-1])

    @tool
    def get_news_summary(symbol: str) -> str:
        """Aggregated news and social sentiment for a stock ticker over the last 30 days: counts, sentiment, sources, co-mentioned tickers."""
        from quanterm.news.service import NewsService
        try:
            symbol = validate_symbol(symbol)
            service = NewsService(store)
            summary = service.summary(symbol, service.items(symbol, days=30))
        except Exception as exc:
            return f'news summary unavailable for {symbol}: {exc}'
        return _dump({'symbol': symbol, 'count': summary.get('count'), 'news': summary.get('news'), 'social': summary.get('social'),
                      'sentiment': summary.get('sentiment'), 'bullish_share': summary.get('bullish_share'),
                      'sources': dict(list((summary.get('sources') or {}).items())[:6]),
                      'co_mentions': dict(list((summary.get('co_mentions') or {}).items())[:8]),
                      'events': summary.get('events')})

    @tool
    def lookup_entity(query: str) -> str:
        """Look up a company, person, fund or identifier (ticker/CIK/CUSIP) in the entity graph: matches, core attributes and relationship-type counts."""
        from quanterm.graph.store import GraphStore
        from quanterm.universe.ids import parse_query
        graph = GraphStore()
        try:
            text = (query or '').strip()[:120]
            if not text:
                return 'provide a name or identifier to look up'
            keys = ([text] + parse_query(text)) if ':' in text else parse_query(text)
            resolved = graph.resolve(keys)
            uid = next((resolved[key] for key in keys if key in resolved), None)
            results = [{'id': r['id'], 'label': r['label'], 'type': r['type']} for r in graph.search(text, limit=8)] if len(text) >= 2 else []
            node, counts = None, {}
            if uid:
                node = graph.node(uid)
                for edge in graph.edges_of(uid):
                    counts[edge['type']] = counts.get(edge['type'], 0) + 1
            return _dump({'query': text, 'uid': uid, 'node': node, 'relationship_counts': counts, 'matches': results})
        except Exception as exc:
            return f'entity lookup failed: {exc}'
        finally:
            graph.close()

    return [get_quote, get_price_history, get_fundamentals, get_valuation, compare_stocks, get_events, get_options_metrics, get_news_summary, lookup_entity]
