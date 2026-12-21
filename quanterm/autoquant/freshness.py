"""Data freshness: a run never silently uses data older than it needs.

Two kinds of data can be behind when a run starts:

- **Daily history.** The shared history cache re-reads recent bars on every fetch, but when the
  provider is down it answers from the cache and flags the dataset ``stale``; a provider can also
  simply not have published the last sessions yet. ``check_history`` measures both, and
  ``data_pull`` then fetches again with the cache bypassed (``history_refetch``). Whatever is still
  behind after that fails its symbol, unless the run sets ``allow_stale_data``.
- **Live captures.** Options metrics and news/social items are stored snapshots that features read
  point in time. For a run as of today, ``refresh_live`` captures the chain and fetches news for the
  families the run screens, so today's row is current. A run as of a past date never captures:
  today's snapshot would be look-ahead for it.

Fundamentals need nothing here: the SEC client caches filings for at most a day.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Dict, Iterable, Mapping, Optional

import pandas as pd

Refetch = Callable[[str, str, str], Mapping[str, Any]]
Refresher = Callable[[str, str], Dict[str, Any]]  # (symbol, family) -> status

LIVE_FAMILIES = ('options', 'social')


def lag_sessions(last: date, as_of: date) -> int:
    """Business sessions between the last bar and ``as_of`` (0 when the last bar is on ``as_of`` or the latest weekday before it)."""
    if last >= as_of:
        return 0
    return max(0, len(pd.bdate_range(last, as_of)) - 1)


def check_history(dataset: Mapping[str, Any], last: Optional[date], as_of: date, max_lag: int) -> Dict[str, Any]:
    """Freshness of one pulled dataset: provenance plus whether it must be fetched again."""
    lag = lag_sessions(last, as_of) if last else None
    stale = bool(dataset.get('stale'))
    reasons = []
    if stale:
        reasons.append('the provider was unavailable and the cache answered')
    if lag is not None and lag > max_lag:
        reasons.append(f'the last bar is {lag} sessions before as_of (limit {max_lag})')
    return {'source': dataset.get('source'), 'provider': dataset.get('provider'), 'fetched_at': dataset.get('fetched_at'),
            'cached': bool(dataset.get('cached')), 'stale': stale, 'last_bar': last.isoformat() if last else None,
            'lag_sessions': lag, 'needs_refresh': bool(reasons), 'reasons': reasons}


def history_refetch(symbol: str, start: str, end: str) -> Mapping[str, Any]:
    """The same history, fetched from the provider with the cache bypassed (the cache is rewritten with the result)."""
    from quanterm.feeds.history import HistoryService
    return HistoryService().fetch(symbol, start, end, refresh=True)


def is_live(as_of: str, *, now: Optional[datetime] = None, tolerance: timedelta = timedelta(days=1)) -> bool:
    """Whether a run is as of (about) now; only such runs may take new live snapshots."""
    moment = datetime.fromisoformat(as_of)
    moment = moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)
    return abs((now or datetime.now(timezone.utc)) - moment) <= tolerance


def default_refresher(store: Any) -> Refresher:
    """Capture an options chain (unless one is under 15 minutes old) or fetch news (throttled by the news service)."""
    def refresh(symbol: str, family: str) -> Dict[str, Any]:
        if family == 'options':
            from quanterm.options.service import OptionsMetricsService
            record = OptionsMetricsService(store).latest(symbol, max_age_minutes=15)
            return {'refreshed': True, 'captured_at': record.get('captured_at')}
        if family == 'social':
            from quanterm.news.service import NewsService
            found = NewsService(store).fetch(symbol)
            return {'refreshed': bool(found.get('fetched')), 'fetched_at': found.get('fetched_at'), 'new': found.get('new', 0),
                    'errors': sorted(found.get('errors') or {})}
        raise ValueError(f'no live refresh for {family}')
    return refresh


def refresh_live(symbols: Iterable[str], families: Iterable[str], refresher: Optional[Refresher]) -> Dict[str, Dict[str, Any]]:
    """Refresh each live family for each symbol; a failure is recorded, never raised (features then use what is stored)."""
    out: Dict[str, Dict[str, Any]] = {}
    if refresher is None:
        return out
    for family in [f for f in dict.fromkeys(families) if f in LIVE_FAMILIES]:
        for symbol in symbols:
            try:
                status = refresher(symbol, family)
            except Exception as exc:
                status = {'refreshed': False, 'error': str(exc)[:160] if isinstance(exc, (ValueError, RuntimeError)) else type(exc).__name__}
            out.setdefault(symbol, {})[family] = status
    return out
