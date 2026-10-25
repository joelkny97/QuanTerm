"""Long-range daily history: chunked provider fetches behind a persistent, self-healing cache.

Providers cap a single request (Yahoo: ~2,800 calendar days here, 2,000 bars), so
long ranges are stitched from chunks. Completed bars are cached per
(source, symbol) in SQLite. Repeat requests fetch only what is missing plus a
short recent window that providers may still revise.

Back-adjusted history changes when a new split or dividend appears: Yahoo
rescales every earlier close after a split, and every earlier adjusted close
after a dividend. When a refresh brings a corporate action the cache has not
seen, the whole cached range is refetched instead of mixing two bases.
"""
from __future__ import annotations

import json
import os
import sqlite3
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from threading import Lock
from typing import Any, Callable, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from quanterm.core.instruments import lookup

from .adjustments import AdjustmentError, dividend_of, prepare_rows, session_of, split_of, summarize
from .quality import assess, clean, repair_ranges

Progress = Callable[[float, str], None]
MAX_DAYS = 365 * 45
MAX_BARS = 15000
REFRESH_DAYS = 7
DEFAULT_CACHE = Path(__file__).resolve().parents[2] / 'artifacts/history_cache.sqlite3'


def chunk_days(asset_class: str) -> int:
    # Stay under the 2,000-bar per-request cap: 24/7 markets produce a bar every calendar day.
    return 1800 if asset_class == 'crypto' else 2700


class HistoryCache:
    """Completed daily rows keyed by (source, symbol, session), plus the date range known to be complete."""

    def __init__(self, path: os.PathLike | str) -> None:
        self.path = str(path)
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = Lock()
        with closing(self._connect()) as db, db:
            db.execute('CREATE TABLE IF NOT EXISTS bars (source TEXT, symbol TEXT, session TEXT, body TEXT, PRIMARY KEY (source, symbol, session))')
            db.execute('CREATE TABLE IF NOT EXISTS coverage (source TEXT, symbol TEXT, start TEXT, end TEXT, fetched_at TEXT, PRIMARY KEY (source, symbol))')

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path, timeout=10)

    def get(self, source: str, symbol: str) -> Tuple[Optional[Dict[str, str]], List[Dict[str, Any]]]:
        with closing(self._connect()) as db:
            cover = db.execute('SELECT start, end, fetched_at FROM coverage WHERE source=? AND symbol=?', (source, symbol)).fetchone()
            if cover is None:
                return None, []
            rows = [json.loads(body) for (body,) in db.execute('SELECT body FROM bars WHERE source=? AND symbol=? ORDER BY session', (source, symbol))]
        return {'start': cover[0], 'end': cover[1], 'fetched_at': cover[2]}, rows

    def put(self, source: str, symbol: str, rows: List[Dict[str, Any]], start: date, end: date, *, replace: bool = False) -> None:
        with self._lock, closing(self._connect()) as db, db:
            if replace:
                db.execute('DELETE FROM bars WHERE source=? AND symbol=?', (source, symbol))
            db.executemany('INSERT OR REPLACE INTO bars VALUES (?, ?, ?, ?)',
                           [(source, symbol, session_of(row).isoformat(), json.dumps(row, allow_nan=False)) for row in rows])
            db.execute('INSERT OR REPLACE INTO coverage VALUES (?, ?, ?, ?, ?)',
                       (source, symbol, start.isoformat(), end.isoformat(), datetime.now(timezone.utc).isoformat()))

    def clear(self, source: Optional[str] = None, symbol: Optional[str] = None) -> int:
        where, args = [], []
        for column, value in (('source', source), ('symbol', symbol)):
            if value:
                where.append(f'{column}=?')
                args.append(value)
        clause = f' WHERE {" AND ".join(where)}' if where else ''
        with self._lock, closing(self._connect()) as db, db:
            db.execute(f'DELETE FROM coverage{clause}', args)
            return db.execute(f'DELETE FROM bars{clause}', args).rowcount

    def entries(self) -> List[Dict[str, Any]]:
        with closing(self._connect()) as db:
            query = ('SELECT c.source, c.symbol, c.start, c.end, c.fetched_at, COUNT(b.session) FROM coverage c '
                     'LEFT JOIN bars b ON b.source=c.source AND b.symbol=c.symbol GROUP BY c.source, c.symbol ORDER BY c.symbol')
            return [dict(zip(('source', 'symbol', 'start', 'end', 'fetched_at', 'bars'), row)) for row in db.execute(query)]


def cache_from_env() -> Optional[HistoryCache]:
    """``QUANTERM_HISTORY_CACHE``: a SQLite path, or ``off`` to disable caching."""
    location = os.environ.get('QUANTERM_HISTORY_CACHE', str(DEFAULT_CACHE))
    return None if location.lower() in ('off', 'none', '0', '') else HistoryCache(location)


def _actions(rows: List[Dict[str, Any]]) -> Dict[str, Tuple[float, float]]:
    return {session_of(row).isoformat(): (round(dividend_of(row), 8), split_of(row)) for row in rows if dividend_of(row) or split_of(row) != 1.0}


class HistoryService:
    """Daily history for any configured history source, of any length the provider holds."""

    def __init__(self, hub: Any = None, cache: Any = 'env', *, clock: Optional[Callable[[], datetime]] = None, refresh_days: int = REFRESH_DAYS) -> None:
        if hub is None:
            from .workspace import ResearchDataHub
            hub = ResearchDataHub()
        self.hub = hub
        self.cache = cache_from_env() if cache == 'env' else cache
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.refresh_days = refresh_days

    def fetch(self, symbol: str, start: str, end: str, *, source: Optional[str] = None, refresh: bool = False,
              progress: Progress = lambda *_: None) -> Dict[str, Any]:
        if not source:
            from quanterm.datasources.settings import default_source
            source = default_source('history')  # the default chosen in Settings → Data sources (Yahoo until changed)
        instrument = lookup(symbol)
        symbol = instrument.symbol
        today = self.clock().astimezone(ZoneInfo(instrument.timezone)).date()
        try:
            first, last = date.fromisoformat(start), min(date.fromisoformat(end), today)
        except (TypeError, ValueError) as exc:
            raise ValueError('start and end must be YYYY-MM-DD dates') from exc
        if first > last:
            raise ValueError('start must be on or before end (and not in the future)')
        if (last - first).days > MAX_DAYS:
            raise ValueError(f'request at most {MAX_DAYS // 365} years of daily history at a time')

        cover, cached = self.cache.get(source, symbol) if self.cache is not None and not refresh else (None, [])
        meta: Dict[str, Any] = {}
        if cover is None:
            fetched, listed = self._ranges(symbol, source, [(first, last)], instrument.asset_class, progress, meta)
            merged, replace, span = fetched, True, (first, last)
        else:
            known = (date.fromisoformat(cover['start']), date.fromisoformat(cover['end']))
            ranges = []
            if first < known[0]:
                ranges.append((first, known[0] - timedelta(days=1)))
            # Re-read the recent window: providers revise the last bars and add actions.
            tail = max(known[0], known[1] - timedelta(days=self.refresh_days))
            if last >= tail:
                ranges.append((tail, last))
            try:
                fetched, listed = self._ranges(symbol, source, ranges, instrument.asset_class, progress, meta)
            except Exception:
                # Provider unavailable: serve what the cache already holds for this range, flagged as stale.
                held = [row for row in cached if first <= session_of(row) <= last]
                if not held:
                    raise
                meta['stale'] = True
                return self._dataset(symbol, source, first, last, held, cached=True, meta=meta)
            span = (min(first, known[0]), max(last, known[1]))
            before = _actions(cached)
            if any(before.get(session) != action for session, action in _actions(fetched).items()):
                # A new split/dividend rescales back-adjusted history: refetch everything we hold.
                progress(0.5, 'new corporate action; refreshing cached history')
                fetched, listed = self._ranges(symbol, source, [span], instrument.asset_class, progress, meta)
                merged, replace = fetched, True
            else:
                by_session = {session_of(row): row for row in cached}
                by_session.update((session_of(row), row) for row in fetched)
                merged, replace = list(by_session.values()), False
        merged.sort(key=session_of)
        if self.cache is not None and merged:
            # History that ran out before the requested start is complete from the first bar held.
            self.cache.put(source, symbol, merged, session_of(merged[0]) if listed else span[0], span[1], replace=replace)
        selected = [row for row in merged if first <= session_of(row) <= last]
        if not selected:
            raise ValueError(f'no completed daily bars for {symbol} between {first} and {last}')
        if len(selected) > MAX_BARS:
            raise ValueError(f'{len(selected)} bars exceeds {MAX_BARS}; choose a shorter range')
        return self._dataset(symbol, source, first, last, selected, cached=bool(cached) and not replace, meta=meta)

    def _ranges(self, symbol: str, source: str, ranges: List[Tuple[date, date]], asset_class: str, progress: Progress,
                meta: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], Optional[date]]:
        """Fetch each range newest-first in provider-sized chunks. Returns rows and the listing date if history ran out."""
        rows: List[Dict[str, Any]] = []
        listed: Optional[date] = None
        size = chunk_days(asset_class)
        for low, high in ranges:
            cursor, got = high, False
            while cursor >= low:
                chunk_start = max(low, cursor - timedelta(days=size))
                progress(0.1 + 0.3 * min(1.0, (high - cursor).days / max(1, (high - low).days)), f'fetching {symbol} {chunk_start} → {cursor}')
                try:
                    result = self.hub.history({'symbol': symbol, 'start': chunk_start.isoformat(), 'end': cursor.isoformat(), 'interval': '1d', 'source': source})
                except Exception:
                    if not got and not rows:
                        raise
                    # Earlier history is unavailable (e.g. before listing); keep what we have.
                    listed = cursor + timedelta(days=1)
                    break
                got = True
                for key in ('provider', 'assumptions'):
                    meta.setdefault(key, result.get(key))
                meta['excluded_incomplete'] = meta.get('excluded_incomplete', 0) + int(result.get('excluded_incomplete') or 0)
                rows.extend(result.get('rows') or [])
                cursor = chunk_start - timedelta(days=1)
        return rows, listed

    def _dataset(self, symbol: str, source: str, first: date, last: date, rows: List[Dict[str, Any]], *, cached: bool, meta: Dict[str, Any]) -> Dict[str, Any]:
        return describe({
            'symbol': symbol, 'source': source, 'provider': meta.get('provider') or source, 'interval': '1d',
            'start': first.isoformat(), 'end': last.isoformat(), 'fetched_at': self.clock().isoformat(),
            'rows': rows, 'bar_count': len(rows), 'cached': cached, 'stale': bool(meta.get('stale')),
            'excluded_incomplete': meta.get('excluded_incomplete', 0),
            'assumptions': [*(meta.get('assumptions') or []),
                            *(['provider unavailable; served from the local history cache, which may be behind'] if meta.get('stale') else [])],
        })


def describe(dataset: Dict[str, Any], *, provider_hint: Optional[str] = None) -> Dict[str, Any]:
    """Clean a daily dataset and attach quality, corporate actions and backtest readiness."""
    rows, dropped = clean(dataset.get('rows') or [])
    rows, repaired = repair_ranges(rows)
    hint = provider_hint or dataset.get('source')
    quality = assess(rows, provider=hint, asset_class=_asset_class(dataset.get('symbol', '')))
    if dropped:
        quality['issues'].insert(0, {'code': 'dropped', 'severity': 'warning', 'message': 'rows without usable OHLC prices were removed',
                                     'count': len(dropped), 'sessions': dropped[:5]})
    if repaired:
        quality['issues'].insert(0, {'code': 'range_repaired', 'severity': 'warning', 'message': 'high/low widened by ≤0.5% to contain open and close',
                                     'count': len(repaired), 'sessions': repaired[:5]})
    try:
        actions = summarize(rows, provider=hint)
    except AdjustmentError as exc:
        actions = {'actions': [], 'error': str(exc)}
    error = None
    if dataset.get('interval', '1d') != '1d':
        error = 'Saved for inspection/export. The backtester supports daily bars only.'
    elif not rows:
        error = 'No completed daily bars yet. Extend the range or wait for the session to close.'
    else:
        try:
            from .research import DailyBarFeed
            list(DailyBarFeed(prepare_rows(rows, dataset['symbol'], 'total_return', provider=hint), symbol=dataset['symbol']))
        except ValueError as exc:
            error = str(exc)
    notes = [note for note in dataset.get('assumptions') or [] if 'corporate-action accounting is not supported' not in note]
    notes.append('splits and dividends are retained as provided; backtests choose total-return, split-adjusted or as-traded prices')
    return {**dataset, 'rows': rows, 'bar_count': len(rows), 'dropped_sessions': dropped, 'repaired_sessions': repaired, 'quality': quality,
            'corporate_actions': actions, 'backtest_ready': error is None, 'validation_error': error, 'assumptions': notes}


def _asset_class(symbol: str) -> str:
    try:
        return lookup(symbol).asset_class
    except ValueError:
        return 'equity'
