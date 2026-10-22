"""LangChain tools exposing QuanTerm's structured reads to the agent.

Each tool calls the existing Python services directly (no HTTP), validates its symbol, and
returns compact JSON. Failures become readable strings so the agent can recover rather than
crash the turn. SEC-backed tools need ``QUANTERM_SEC_USER_AGENT`` set on the server.
"""
from __future__ import annotations

import json
from datetime import date, timedelta
from typing import Any, List

from langchain_core.tools import tool

from quanterm.core.instruments import validate_symbol

MAX_CHARS = 4000


def _dump(value: Any) -> str:
    return json.dumps(value, default=str)[:MAX_CHARS]


def build_tools(store: Any) -> List[Any]:
    @tool
    def get_fundamentals(symbol: str) -> str:
        """Latest reported financials (revenue, net income, EPS, margins, balance sheet) for a stock ticker, from SEC filings."""
        from quanterm.fundamentals import FundamentalsService
        try:
            symbol = validate_symbol(symbol)
            data = FundamentalsService().statements(symbol, period='Q', limit=4)
        except Exception as exc:
            return f'fundamentals unavailable for {symbol}: {exc}'
        ends = data.get('ends') or []
        latest = {}
        for metric in data.get('catalog', []):
            series = data.get(metric['key'])
            if series and series[0] is not None:
                latest[metric['label']] = series[0]
        return _dump({'symbol': data.get('symbol'), 'name': data.get('name'), 'source': data.get('source'),
                      'currency': data.get('currency'), 'period_end': ends[0] if ends else None, 'metrics': latest})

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

    return [get_fundamentals, get_events, get_options_metrics, get_news_summary, lookup_entity]
