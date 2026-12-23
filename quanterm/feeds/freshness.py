"""Freshness of pulled daily history: is a dataset recent enough, and fetch it again if not.

The shared history cache re-reads recent bars on every fetch, but when the provider is down it
answers from the cache and flags the dataset ``stale``; a provider can also simply not have
published the last sessions yet. ``check_history`` measures both; callers then fetch again with the
cache bypassed (``history_refetch``) and fail whatever is still behind unless told otherwise.
Used by AutoQuant's data pull and the frontier optimizer.
"""
from __future__ import annotations

from datetime import date
from typing import Any, Callable, Dict, Mapping, Optional

import pandas as pd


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


def last_bar(dataset: Mapping[str, Any]) -> Optional[date]:
    """Session date of a dataset's latest row (rows carry ``timestamp``, ``date`` or ``session_date``)."""
    stamps = [str(row.get('timestamp') or row.get('date') or row.get('session_date') or '')[:10] for row in dataset.get('rows') or []]
    stamps = [stamp for stamp in stamps if len(stamp) == 10]
    try:
        return date.fromisoformat(max(stamps)) if stamps else None
    except ValueError:
        return None


def fetch_fresh(fetch: Callable[[str, str, str], Mapping[str, Any]], refetch: Optional[Callable[[str, str, str], Mapping[str, Any]]],
                symbol: str, start: str, end: str, *, max_lag: int = 2, allow_stale: bool = False) -> Dict[str, Any]:
    """Fetch history; if it is stale or behind ``end`` (capped at today), fetch it again with the cache bypassed.
    Still behind afterwards raises, unless ``allow_stale``. The result carries a ``freshness`` record."""
    as_of = min(date.fromisoformat(end), date.today())
    dataset = fetch(symbol, start, end)
    fresh = check_history(dataset, last_bar(dataset), as_of, max_lag)
    refreshed = False
    if fresh['needs_refresh'] and refetch is not None:
        dataset, refreshed = refetch(symbol, start, end), True
        fresh = check_history(dataset, last_bar(dataset), as_of, max_lag)
    if fresh['needs_refresh'] and not allow_stale:
        raise ValueError(f"{symbol}: data is not fresh after a forced refresh: {'; '.join(fresh['reasons'])}")
    return {**dataset, 'freshness': {**fresh, 'refreshed': refreshed}}
