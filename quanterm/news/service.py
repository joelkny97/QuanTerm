"""News and social feed for a stock: fetch, parse, store, summarize, and read point in time.

Feeds only show recent items, so every fetch is stored: items (deduplicated by id) and
their ticker mentions accumulate into a history. Point-in-time reads use each item's
publication time (when it became public), so a session's metrics only count items
published before that session's close. Mentions also record which tickers appear
together, the raw material for the relationship graph.
"""
from __future__ import annotations

import math
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set

import numpy as np
import pandas as pd

from quanterm.storage.research import _pack, _unpack

from . import sources as feeds
from .parser import analyze_all, company_names

METRICS = {'mentions': 'Items mentioning the stock', 'news_count': 'News articles', 'social_count': 'Social posts',
           'sentiment': 'Average sentiment (−1 to 1)', 'bullish_share': 'Share of bullish items', 'buzz': 'Mentions vs. 20-session average'}
REFRESH_MINUTES = 10
MAX_TRACKED = 60
LARGE_CAPS = 300


class NewsService:
    def __init__(self, store: Any, *, fetchers: Optional[Dict[str, Callable[..., List[Dict[str, Any]]]]] = None,
                 market: Optional[Callable[[], Dict[str, Any]]] = None, names: Optional[Callable[[str], Dict[str, str]]] = None,
                 clock: Optional[Callable[[], datetime]] = None) -> None:
        self.store = store
        self.fetchers = fetchers if fetchers is not None else {key: spec['fetch'] for key, spec in feeds.SOURCES.items()
                                                                if not spec['requires'] or feeds.catalog_configured(key)}
        self.market = market or feeds.market_headlines
        self.names = names or _sec_names
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        with store.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS news_items (id TEXT PRIMARY KEY, provider TEXT NOT NULL, kind TEXT NOT NULL, published_at TEXT, captured_at TEXT NOT NULL, body BLOB NOT NULL)')
            db.execute('CREATE TABLE IF NOT EXISTS news_mentions (item_id TEXT NOT NULL, symbol TEXT NOT NULL, published_at TEXT, PRIMARY KEY (item_id, symbol))')
            db.execute('CREATE INDEX IF NOT EXISTS news_mentions_symbol ON news_mentions (symbol, published_at)')
            db.execute('CREATE TABLE IF NOT EXISTS news_fetches (symbol TEXT PRIMARY KEY, fetched_at TEXT NOT NULL, errors TEXT)')

    # Fetching ---------------------------------------------------------------------------------
    def _save(self, items: Iterable[Dict[str, Any]]) -> int:
        stored = 0
        captured = self.clock().isoformat()
        with self.store.connect() as db:
            for item in items:
                if db.execute('SELECT 1 FROM news_items WHERE id=?', (item['id'],)).fetchone():
                    db.execute('UPDATE news_items SET body=? WHERE id=?', (_pack({**item, 'captured_at': captured}), item['id']))
                else:
                    db.execute('INSERT INTO news_items VALUES (?,?,?,?,?,?)', (item['id'], item['provider'], item['kind'], item.get('published_at'), captured,
                                                                             _pack({**item, 'captured_at': captured})))
                    stored += 1
                for symbol in item.get('tickers') or []:
                    if not db.execute('SELECT 1 FROM news_mentions WHERE item_id=? AND symbol=?', (item['id'], symbol)).fetchone():
                        db.execute('INSERT INTO news_mentions VALUES (?,?,?)', (item['id'], symbol, item.get('published_at')))
        return stored

    def fetch(self, symbol: str, *, force: bool = False) -> Dict[str, Any]:
        """Fetch every source (at most once per REFRESH_MINUTES unless forced), parse and store; returns per-source status."""
        symbol = symbol.strip().upper()
        with self.store.connect() as db:
            row = db.execute('SELECT fetched_at, errors FROM news_fetches WHERE symbol=?', (symbol,)).fetchone()
        if row and not force and self.clock() - datetime.fromisoformat(row[0]) < timedelta(minutes=REFRESH_MINUTES):
            return {'symbol': symbol, 'fetched': False, 'fetched_at': row[0], 'errors': _unpack(row[1]) if row[1] else {}}
        names = {}
        try:
            names = self.names(symbol)
        except Exception:
            pass
        results, errors = [], {}

        def run(key: str):
            try:
                return key, self.fetchers[key](symbol)
            except Exception as exc:
                return key, exc
        with ThreadPoolExecutor(max_workers=6) as pool:
            for key, value in pool.map(run, list(self.fetchers)):
                if isinstance(value, Exception):
                    errors[key] = str(value)[:160]
                else:
                    results.extend(value)
        parsed = analyze_all(_dedupe(results), names=names)
        new = self._save(parsed)
        now = self.clock().isoformat()
        with self.store.connect() as db:
            db.execute('DELETE FROM news_fetches WHERE symbol=?', (symbol,))
            db.execute('INSERT INTO news_fetches VALUES (?,?,?)', (symbol, now, _pack(errors) if errors else None))
        return {'symbol': symbol, 'fetched': True, 'fetched_at': now, 'items': len(parsed), 'new': new, 'errors': errors}

    # Reading ----------------------------------------------------------------------------------
    def items(self, symbol: str, *, days: int = 30, kinds: Optional[Sequence[str]] = None, limit: int = 500) -> List[Dict[str, Any]]:
        since = (self.clock() - timedelta(days=days)).isoformat()
        with self.store.connect() as db:
            rows = db.execute('SELECT i.body FROM news_mentions m JOIN news_items i ON i.id = m.item_id WHERE m.symbol=? AND (m.published_at IS NULL OR m.published_at >= ?) '
                              'ORDER BY m.published_at DESC LIMIT ?', (symbol.upper(), since, limit)).fetchall()
        found = [_unpack(row[0]) for row in rows]
        return [item for item in found if not kinds or item['kind'] in kinds]

    def summary(self, symbol: str, items: List[Dict[str, Any]]) -> Dict[str, Any]:
        symbol = symbol.upper()
        def count(key: str) -> Dict[str, int]:
            out: Dict[str, int] = {}
            for item in items:
                for value in item.get(key) or []:
                    out[value] = out.get(value, 0) + 1
            return dict(sorted(out.items(), key=lambda pair: -pair[1]))
        scores = [item['sentiment'] for item in items]
        by_day: Dict[str, Dict[str, float]] = {}
        for item in items:
            day = (item.get('published_at') or '')[:10]
            if day:
                slot = by_day.setdefault(day, {'mentions': 0, 'sentiment': 0.0, 'bullish': 0, 'bearish': 0})
                slot['mentions'] += 1
                slot['sentiment'] += item['sentiment']
                slot['bullish'] += item['direction'] == 'bullish'
                slot['bearish'] += item['direction'] == 'bearish'
        daily = [{'date': day, 'mentions': int(v['mentions']), 'sentiment': round(v['sentiment'] / v['mentions'], 3), 'bullish': int(v['bullish']), 'bearish': int(v['bearish'])}
                 for day, v in sorted(by_day.items())]
        co = {key: value for key, value in count('tickers').items() if key != symbol}
        moves = [{'title': item['title'], 'url': item['url'], 'published_at': item.get('published_at'), **action}
                 for item in items for action in item.get('price_action') or []][:25]
        return {'count': len(items), 'news': sum(item['kind'] == 'news' for item in items), 'social': sum(item['kind'] == 'social' for item in items),
                'sentiment': round(float(np.mean(scores)), 3) if scores else None,
                'bullish_share': round(sum(item['direction'] == 'bullish' for item in items) / len(items), 3) if items else None,
                'bearish_share': round(sum(item['direction'] == 'bearish' for item in items) / len(items), 3) if items else None,
                'sources': count_values(items, 'source'), 'events': count('events'), 'industries': count('industries'),
                'co_mentions': dict(list(co.items())[:15]), 'price_action': moves, 'daily': daily}

    def daily(self, symbol: str, decisions: pd.DatetimeIndex, metrics: Optional[Iterable[str]] = None) -> pd.DataFrame:
        """Per-decision metrics from items published in the window since the previous decision (point in time)."""
        decisions = pd.DatetimeIndex(decisions)
        decisions = decisions.tz_localize('UTC') if decisions.tz is None else decisions
        wanted = list(metrics or METRICS)
        with self.store.connect() as db:
            rows = db.execute('SELECT i.body FROM news_mentions m JOIN news_items i ON i.id = m.item_id WHERE m.symbol=? AND m.published_at IS NOT NULL',
                              (symbol.upper(),)).fetchall()
        found = [_unpack(row[0]) for row in rows]
        frame = pd.DataFrame(np.nan, index=decisions, columns=wanted)
        if not found or not len(decisions):
            return frame
        stamps = pd.DatetimeIndex([pd.Timestamp(item['published_at']) for item in found]).tz_convert('UTC')
        order = np.argsort(stamps.asi8)
        stamps = stamps[order]
        found = [found[i] for i in order]
        ends = stamps.searchsorted(decisions, side='right')
        starts = np.concatenate([[stamps.searchsorted(decisions[0] - pd.Timedelta(days=1), side='right')], ends[:-1]])
        counts = []
        for i, (start, end) in enumerate(zip(starts, ends)):
            window = found[start:end]
            n = len(window)
            counts.append(n)
            values = {'mentions': n, 'news_count': sum(item['kind'] == 'news' for item in window), 'social_count': sum(item['kind'] == 'social' for item in window),
                      'sentiment': float(np.mean([item['sentiment'] for item in window])) if n else np.nan,
                      'bullish_share': sum(item['direction'] == 'bullish' for item in window) / n if n else np.nan}
            baseline = counts[max(0, i - 20):i]
            values['buzz'] = n / np.mean(baseline) if baseline and np.mean(baseline) > 0 else np.nan
            for column in wanted:
                frame.iat[i, wanted.index(column)] = values[column]
        return frame

    # Market-wide and scheduling --------------------------------------------------------------
    def top_market(self, *, limit: int = 30, known: Optional[Set[str]] = None) -> Dict[str, Any]:
        """Latest market headlines (cached for REFRESH_MINUTES), parsed, newest first, with the most-mentioned tickers."""
        from quanterm.feeds.doccache import document_cache_from_env
        cache = document_cache_from_env()
        payload = cache.get('news:market', REFRESH_MINUTES * 60) if cache else None
        if payload is None:
            payload = self.market()
            if cache:
                cache.put('news:market', payload)
        names = {}
        try:
            names = self.names('*')
        except Exception:
            pass
        items = analyze_all(_dedupe(payload['items']), known=known, names=names)
        items.sort(key=lambda item: item.get('published_at') or '', reverse=True)
        mentioned: Dict[str, int] = {}
        for item in items:
            for symbol in item['tickers']:
                mentioned[symbol] = mentioned.get(symbol, 0) + 1
        self._save([item for item in items if item['tickers']])
        return {'items': items[:limit], 'trending': dict(sorted(mentioned.items(), key=lambda pair: -pair[1])[:12]),
                'industries': count_lists(items, 'industries'), 'errors': payload.get('errors', {}), 'sources': sorted({item['source'] for item in items})}

    def tracked(self) -> List[str]:
        symbols: List[str] = []
        with self.store.connect() as db:
            symbols += [row[0] for row in db.execute('SELECT symbol FROM news_fetches ORDER BY fetched_at DESC')]
        try:
            symbols += [item['symbol'] for item in self.store.tickers()]
        except Exception:
            pass
        return list(dict.fromkeys(s.upper() for s in symbols if s and not s.endswith(('=X',))))[:MAX_TRACKED]

    def capture_due(self, every_minutes: int = 60) -> int:
        """Refresh tracked symbols at most hourly so history keeps accumulating; returns how many were fetched."""
        done = 0
        with self.store.connect() as db:
            last = {row[0]: row[1] for row in db.execute('SELECT symbol, fetched_at FROM news_fetches')}
        for symbol in self.tracked():
            if symbol in last and self.clock() - datetime.fromisoformat(last[symbol]) < timedelta(minutes=every_minutes):
                continue
            try:
                self.fetch(symbol, force=True)
                done += 1
            except Exception:
                continue
        return done


def _dedupe(items: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """One item per id and per normalized title (syndicated stories appear in several feeds)."""
    seen_ids, seen_titles, out = set(), set(), []
    for item in items:
        key = re.sub(r'[^a-z0-9]', '', (item.get('title') or '').lower())[:90]
        if item['id'] in seen_ids or (key and item['kind'] == 'news' and key in seen_titles):
            continue
        seen_ids.add(item['id'])
        seen_titles.add(key)
        out.append(item)
    return out


def count_values(items: Iterable[Dict[str, Any]], key: str) -> Dict[str, int]:
    out: Dict[str, int] = {}
    for item in items:
        out[item[key]] = out.get(item[key], 0) + 1
    return dict(sorted(out.items(), key=lambda pair: -pair[1]))


def count_lists(items: Iterable[Dict[str, Any]], key: str) -> Dict[str, int]:
    out: Dict[str, int] = {}
    for item in items:
        for value in item.get(key) or []:
            out[value] = out.get(value, 0) + 1
    return dict(sorted(out.items(), key=lambda pair: -pair[1]))


def _sec_names(symbol: str) -> Dict[str, str]:
    """Company names to map in text: the requested symbol's plus the watchlist's (from the cached SEC ticker list)."""
    from quanterm.fundamentals.sec import SecClient
    table = SecClient().tickers()
    # SEC's list is ordered roughly by market cap: the largest companies are the ones headlines name.
    wanted = set(list(table)[:LARGE_CAPS]) | ({symbol.upper()} if symbol != '*' else set())
    try:
        from quanterm.tasks.worker import worker_store
        wanted |= {item['symbol'].upper() for item in worker_store().tickers()}
    except Exception:
        pass
    return company_names({s: table[s]['name'] for s in wanted if s in table})
