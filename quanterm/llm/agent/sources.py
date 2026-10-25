"""Data the specialists gather, in code: price moves against the benchmark, events, news, options and the entity graph."""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Dict, List

import numpy as np
import pandas as pd

from .. import market

BENCHMARK = 'SPY'


def price_moves(symbol: str, start: str, end: str, *, history: Any = None, benchmark: str = BENCHMARK) -> Dict[str, Any]:
    """The window's return against the benchmark, a one-year beta, and the largest daily moves with their market-adjusted part."""
    history = market._history(history)
    load_from = (date.fromisoformat(start) - timedelta(days=380)).isoformat()
    stock = market._frame(market._rows(history, symbol, load_from, end))['close']
    bench = market._frame(market._rows(history, benchmark, load_from, end))['close']
    returns = pd.concat([stock.pct_change(), bench.pct_change()], axis=1, keys=['stock', 'bench']).dropna()
    window = returns[(returns.index >= pd.Timestamp(start)) & (returns.index <= pd.Timestamp(end))]
    if window.empty:
        raise ValueError(f'no {symbol} sessions between {start} and {end}')
    history_part = returns[returns.index < window.index[0]].tail(252)
    beta = float(np.cov(history_part['stock'], history_part['bench'])[0, 1] / np.var(history_part['bench'], ddof=1)) if len(history_part) > 60 else 1.0
    sigma = float(history_part['stock'].std()) if len(history_part) > 20 else float(window['stock'].std() or 0)
    total = float((1 + window['stock']).prod() - 1)
    market_total = float((1 + window['bench']).prod() - 1)
    days = []
    for day, row in window.reindex(window['stock'].abs().sort_values(ascending=False).index).head(5).iterrows():
        days.append({'date': day.strftime('%Y-%m-%d'), 'return': market._num(row['stock']), f'{benchmark.lower()}_return': market._num(row['bench']),
                     'market_explained': market._num(beta * row['bench']), 'stock_specific': market._num(row['stock'] - beta * row['bench']),
                     'size_in_daily_sd': market._num(row['stock'] / sigma, 2) if sigma > 1e-6 else None})
    return {'symbol': symbol, 'window': {'start': window.index[0].strftime('%Y-%m-%d'), 'end': window.index[-1].strftime('%Y-%m-%d'), 'sessions': int(len(window))},
            'return': market._num(total), f'{benchmark.lower()}_return': market._num(market_total), 'beta_1y': market._num(beta, 2),
            'market_explained_return': market._num(beta * market_total), 'stock_specific_return': market._num(total - beta * market_total),
            'daily_sd_1y': market._num(sigma), 'largest_moves': days,
            'method': f'market part = 1-year beta × {benchmark} return; stock-specific part = the rest (an approximation, not attribution)'}


def _events(symbol: str, start: str, end: str, events: Any = None) -> List[Dict[str, Any]]:
    if events is None:
        from quanterm.events import EventsService
        events = EventsService()
    found = events.events(symbol, start, end, include_prices=False).get('events') or []
    return [{key: item.get(key) for key in ('session', 'type', 'label', 'timing', 'form', 'eps_reported') if item.get(key) is not None} for item in found[:20]]


def _news_service(store: Any, news: Any, symbol: str) -> Any:
    if news is None:
        from quanterm.news.service import NewsService
        news = NewsService(store)
    try:
        news.fetch(symbol)
    except Exception:
        pass  # stored items are still useful
    return news


def _news(store: Any, symbol: str, start: str, end: str, dates: List[str], news: Any = None) -> List[Dict[str, Any]]:
    news = _news_service(store, news, symbol)
    days = max(1, (date.today() - date.fromisoformat(start)).days + 2)
    items = news.items(symbol, days=min(days, 400))
    wanted = {date.fromisoformat(day) for day in dates}
    near = lambda day: any(abs((day - other).days) <= 1 for other in wanted)
    out = []
    for item in items:
        published = (item.get('published_at') or '')[:10]
        if not published or not (start <= published <= end):
            continue
        out.append({'date': published, 'title': item.get('title'), 'source': item.get('source'), 'sentiment': item.get('sentiment'),
                    'near_large_move': near(date.fromisoformat(published)) if wanted else False})
    out.sort(key=lambda item: (not item['near_large_move'], item['date']))
    return out[:15]


def _news_summary(store: Any, symbol: str, news: Any = None) -> Dict[str, Any]:
    news = _news_service(store, news, symbol)
    items = news.items(symbol, days=30)
    summary = news.summary(symbol, items) if hasattr(news, 'summary') else {}
    return {'symbol': symbol, 'days': 30, 'count': summary.get('count', len(items)), 'news': summary.get('news'), 'social': summary.get('social'),
            'sentiment': summary.get('sentiment'), 'bullish_share': summary.get('bullish_share'),
            'headlines': [{'date': (item.get('published_at') or '')[:10], 'title': item.get('title'), 'source': item.get('source'), 'sentiment': item.get('sentiment')}
                          for item in items[:10]]}


def _options(store: Any, symbol: str) -> Dict[str, Any]:
    from quanterm.options.service import OptionsMetricsService
    found = OptionsMetricsService(store).records(symbol, limit=1)
    if not found:
        raise ValueError(f'no options metrics captured yet for {symbol}')
    return {key: value for key, value in found[-1].items() if not isinstance(value, (dict, list))}


def _entity(symbol: str) -> Dict[str, Any]:
    from quanterm.graph.store import GraphStore
    from quanterm.universe.ids import parse_query
    graph = GraphStore()
    try:
        keys = parse_query(symbol)
        resolved = graph.resolve(keys)
        uid = next((resolved[key] for key in keys if key in resolved), None)
        if not uid:
            raise ValueError(f'{symbol} is not in the entity graph yet; build it in Universe')
        counts: Dict[str, int] = {}
        for edge in graph.edges_of(uid):
            counts[edge['type']] = counts.get(edge['type'], 0) + 1
        return {'uid': uid, 'node': graph.node(uid), 'relationship_counts': counts}
    finally:
        graph.close()


def _ranking(comparison: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """Highest and lowest symbol per metric, computed here so the model never compares numbers itself."""
    out: Dict[str, Any] = {}
    metrics = {key for row in comparison.values() for key, value in row.items() if isinstance(value, (int, float)) and not isinstance(value, bool)}
    for key in sorted(metrics):
        values = {symbol: row[key] for symbol, row in comparison.items() if isinstance(row.get(key), (int, float)) and not isinstance(row.get(key), bool)}
        if len(values) >= 2:
            out[key] = {'highest': max(values, key=values.get), 'lowest': min(values, key=values.get)}
    return out
