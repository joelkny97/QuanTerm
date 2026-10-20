"""Point-in-time data for the other instruments a single-instrument strategy reads.

A strategy trading AAPL may read SPY, ^VIX, EURUSD=X or BTC-USD. At each AAPL
decision time it may only see bars of those instruments that had already
closed: a Tokyo close is visible to a New York decision the same day, but a BTC
daily bar (closing at midnight UTC) or a London session's bar for the next day
is not. Each context row gets an availability time (its session date at the
venue's regular close, or the provider's ``available_time`` if later), and
frames are aligned onto the primary's decision times with an as-of join.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, time, timezone
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from quanterm.core.calendar import session_close
from quanterm.core.instruments import exchanges, lookup
from quanterm.feeds.adjustments import has_actions, prepare_rows, session_of

COLUMNS = ('open', 'high', 'low', 'close', 'volume')


def _availability_rule(symbol: str) -> tuple[ZoneInfo, time]:
    instrument = lookup(symbol)
    venue = exchanges()[instrument.exchange]
    return ZoneInfo(venue['timezone']), session_close(venue)


def available_frame(rows: Iterable[Mapping[str, Any]], symbol: str) -> pd.DataFrame:
    """Total-return OHLCV (plus any other numeric fields) indexed by when each row became available (UTC)."""
    rows = list(rows)
    mine = [row for row in rows if str(row.get('symbol', symbol)).strip().upper() == symbol.upper()]
    if not mine:
        raise ValueError(f'context data for {symbol} has no rows')
    prepared = prepare_rows(mine, symbol, 'total_return') if any('close' in row for row in mine[:1]) else mine
    zone, close = _availability_rule(symbol)
    stamps, records = [], []
    for row in prepared:
        session = session_of(row)
        moment = datetime.combine(session, close, zone).astimezone(timezone.utc)
        if row.get('available_time'):
            provided = pd.Timestamp(str(row['available_time']))
            provided = provided.tz_localize('UTC') if provided.tzinfo is None else provided.tz_convert('UTC')
            moment = max(moment, provided.to_pydatetime())
        stamps.append(pd.Timestamp(moment))
        records.append({key: value for key, value in row.items() if key in COLUMNS or key == 'value' or (isinstance(value, (int, float)) and not isinstance(value, bool))})
    frame = pd.DataFrame(records, index=pd.DatetimeIndex(stamps)).apply(pd.to_numeric, errors='coerce')
    return frame[~frame.index.duplicated(keep='last')].sort_index()


def align(frames: Mapping[str, pd.DataFrame], decisions: pd.DatetimeIndex) -> Dict[str, pd.DataFrame]:
    """Each frame's latest row available at or before every decision time (NaN before its first row)."""
    out = {}
    for symbol, frame in frames.items():
        positions = frame.index.searchsorted(decisions, side='right') - 1
        values = frame.to_numpy(dtype=float)
        aligned = np.full((len(decisions), values.shape[1]), np.nan)
        known = positions >= 0
        aligned[known] = values[positions[known]]
        out[symbol] = pd.DataFrame(aligned, index=decisions, columns=frame.columns)
    return out


def digest(rows: Sequence[Mapping[str, Any]]) -> str:
    return hashlib.sha256(json.dumps([dict(row) for row in rows], sort_keys=True, default=str).encode()).hexdigest()


def load(symbols: Iterable[str], decisions: pd.DatetimeIndex, *, supplied: Optional[Mapping[str, Sequence[Mapping[str, Any]]]] = None,
         fetch: Optional[Callable[[str, str, str], Mapping[str, Any]]] = None) -> tuple[Dict[str, pd.DataFrame], List[Dict[str, Any]]]:
    """Aligned frames for ``symbols`` plus provenance. Supplied rows win; anything else is fetched for the primary's range."""
    supplied = {key.upper(): value for key, value in (supplied or {}).items()}
    frames, provenance = {}, []
    start, end = decisions.min().date().isoformat(), decisions.max().date().isoformat()
    for symbol in sorted({symbol.upper() for symbol in symbols}):
        if symbol in supplied:
            rows, source = list(supplied[symbol]), 'supplied'
        else:
            if fetch is None:
                from quanterm.feeds.history import HistoryService
                fetch = lambda sym, first, last: HistoryService().fetch(sym, first, last)
            dataset = fetch(symbol, start, end)
            rows, source = list(dataset['rows']), dataset.get('source', 'provider')
        frames[symbol] = available_frame(rows, symbol)
        provenance.append({'symbol': symbol, 'source': source, 'bars': len(rows), 'sha256': digest(rows), 'adjusted': has_actions(rows)})
    return align(frames, decisions), provenance


def session_times(dates: pd.DatetimeIndex, symbol: str) -> pd.DatetimeIndex:
    """When each session-dated row of ``symbol`` became available: the session date at its venue's close (UTC)."""
    zone, close = _availability_rule(symbol)
    return pd.DatetimeIndex([pd.Timestamp(datetime.combine(day.date(), close, zone)).tz_convert('UTC') for day in dates])


def point_in_time_panel(panel: Mapping[str, pd.DataFrame], primary: str) -> Dict[str, pd.DataFrame]:
    """Research frames as seen from ``primary``'s decisions: every other instrument shows only rows that had
    closed by the primary's session close, re-indexed onto the primary's session dates."""
    base = panel[primary]
    decisions = session_times(base.index, primary)
    out: Dict[str, pd.DataFrame] = {}
    for symbol, frame in panel.items():
        if symbol == primary:
            out[symbol] = frame
            continue
        timed = frame.copy()
        timed.index = session_times(frame.index, symbol)
        timed = timed[~timed.index.duplicated(keep='last')].sort_index()
        aligned = align({symbol: timed}, decisions)[symbol]
        aligned.index = base.index
        out[symbol] = aligned
    return out
