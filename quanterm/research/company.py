"""Company data for research blocks: point-in-time fundamentals and sessions since events, on any index.

``company_frame`` returns one row per entry of ``index`` (research session dates or
backtest decision times) with columns ``fa:<metric>`` and ``ev:<event>``:

- ``fa:<metric>`` comes from ``FundamentalsService.daily``: a filing counts from the day
  after it was filed, and per-share figures are split-corrected against as-traded prices.
- ``om:<metric>`` is the latest options-metrics capture taken before the row's session close.
- ``nw:<metric>`` counts news and social items published since the previous session close.
- ``ev:<event>`` is the number of weekday sessions since the latest event of that kind whose
  reaction session is on or before the row's date (0 on the reaction session itself).
"""
from __future__ import annotations

from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional

import numpy as np
import pandas as pd

from .blocks import COMPANY_KEY, company_needs

__all__ = ['COMPANY_KEY', 'company_frame', 'company_needs', 'sessions_since']


def sessions_since(index: pd.DatetimeIndex, sessions: Iterable[str]) -> np.ndarray:
    """Weekday sessions from the latest event session on or before each row's date (0 on the event's own session).

    Holidays are not modeled, matching how event reaction sessions are assigned.
    """
    days = np.array([stamp.date() for stamp in index], dtype='datetime64[D]')
    events = np.array(sorted({session for session in sessions}), dtype='datetime64[D]')
    out = np.full(len(days), np.nan)
    if not events.size or not days.size:
        return out
    position = np.searchsorted(events, days, side='right') - 1
    known = position >= 0
    out[known] = np.busday_count(events[position[known]], days[known])
    return out


def company_frame(symbol: str, index: pd.DatetimeIndex, need: Mapping[str, set], *, price_rows: Optional[List[Dict[str, Any]]] = None,
                  fetch: Optional[Callable[[str, str, str], Mapping[str, Any]]] = None, fundamentals: Any = None, events: Any = None,
                  options: Any = None, news: Any = None) -> pd.DataFrame:
    index = pd.DatetimeIndex(index)
    index = index.tz_localize('UTC') if index.tz is None else index
    frame = pd.DataFrame(index=index)
    first, last = index.min().date().isoformat(), index.max().date().isoformat()
    if need.get('metrics'):
        if fundamentals is None:
            from quanterm.fundamentals import FundamentalsService
            fundamentals = FundamentalsService()
        if price_rows is None:
            if fetch is None:
                from quanterm.feeds.history import HistoryService
                fetch = lambda sym, start, end: HistoryService().fetch(sym, start, end)
            price_rows = list(fetch(symbol, first, last)['rows'])
        daily = fundamentals.daily(symbol, index, price_rows=price_rows)
        for metric in need['metrics']:
            if metric not in daily:
                raise ValueError(f'{metric} is not available for {symbol} (ratios need financials in the listing currency)')
            frame[f'fa:{metric}'] = daily[metric].to_numpy(dtype=float)
    if need.get('events'):
        if events is None:
            from quanterm.events import EventsService
            events = EventsService(fundamentals=fundamentals)
        # Look back far enough that the first rows already know their latest event.
        lookback = (index.min() - pd.Timedelta(days=400)).date().isoformat()
        found = events.events(symbol, lookback, last, types=sorted(need['events']), include_prices=bool(need['events'] & {'dividend', 'split'}))['events']
        for kind in need['events']:
            frame[f'ev:{kind}'] = sessions_since(index, [item['session'] for item in found if item['type'] == kind])
    if need.get('options'):
        if options is None:
            from quanterm.options.service import OptionsMetricsService
            from quanterm.tasks.worker import worker_store
            options = OptionsMetricsService(worker_store())
        from .context import session_times
        # A capture counts once it was taken before this row's session close.
        known = options.daily(symbol, session_times(pd.DatetimeIndex([stamp.tz_convert(None).normalize() for stamp in index]), symbol), sorted(need['options']))
        for metric in need['options']:
            frame[f'om:{metric}'] = known[metric].to_numpy(dtype=float)
    if need.get('news'):
        if news is None:
            from quanterm.news.service import NewsService
            from quanterm.tasks.worker import worker_store
            news = NewsService(worker_store())
        from .context import session_times
        known = news.daily(symbol, session_times(pd.DatetimeIndex([stamp.tz_convert(None).normalize() for stamp in index]), symbol), sorted(need['news']))
        for metric in need['news']:
            frame[f'nw:{metric}'] = known[metric].to_numpy(dtype=float)
    return frame


def attach(panel: Dict[str, pd.DataFrame], symbol: str, pipeline: Mapping[str, Any], **sources: Any) -> Dict[str, pd.DataFrame]:
    """Add the company frame for ``symbol`` to a panel when the pipeline uses company blocks."""
    need = company_needs(pipeline)
    if any(need.values()):
        panel = {**panel, COMPANY_KEY: company_frame(symbol, panel[symbol].index, need, **sources)}
    return panel
