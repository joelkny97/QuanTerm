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

from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, Iterable, Mapping, Optional

from quanterm.feeds.freshness import check_history, history_refetch, lag_sessions

__all__ = ['LIVE_FAMILIES', 'check_history', 'default_refresher', 'history_refetch', 'is_live', 'lag_sessions', 'refresh_live']

Refetch = Callable[[str, str, str], Mapping[str, Any]]
Refresher = Callable[[str, str], Dict[str, Any]]  # (symbol, family) -> status

LIVE_FAMILIES = ('options', 'social')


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
