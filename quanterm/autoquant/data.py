"""Stage ``data_pull``: point-in-time daily history for the run's universe.

Reuses the shared history cache (``quanterm.research.lab.default_fetch`` → ``HistoryService``)
and the research frame loader (``frame_from_rows``: total-return adjusted, sorted, de-duplicated),
so AutoQuant sees exactly the data the research lab and backtests see. Bars after ``as_of`` are
dropped. Each symbol's frame is stored as an artifact; nothing is kept in the record but handles.

Freshness (``freshness.check_history``): a dataset the cache served because the provider failed, or
one whose last bar lags ``as_of`` by more than ``data_max_lag_sessions``, is fetched again with the
cache bypassed. If it is still behind, the symbol fails unless the run sets ``allow_stale_data``.
Every symbol's provenance (source, fetched_at, cached, stale, lag, refreshed) is in the stage output.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from typing import Any, Callable, Dict, List, Mapping, Optional

import pandas as pd

from .stages import FAILED, PASSED, StageContext, StageOutcome

Fetch = Callable[[str, str, str], Mapping[str, Any]]


def default_fetch(symbol: str, start: str, end: str) -> Mapping[str, Any]:
    from quanterm.research.lab import default_fetch as fetch
    return fetch(symbol, start, end)


def slugs(symbols: List[str]) -> Dict[str, str]:
    """Artifact-safe, unique names for symbols (``^GSPC`` → ``gspc``, ``EURUSD=X`` → ``eurusd-x``)."""
    out: Dict[str, str] = {}
    for symbol in symbols:
        base = re.sub(r'[^a-z0-9_.-]', '-', symbol.lower()).strip('-._') or 'symbol'
        name, n = base[:40], 2
        while name in out.values():
            name, n = f'{base[:36]}-{n}', n + 1
        out[symbol] = name
    return out


def as_of_date(as_of: str) -> date:
    return datetime.fromisoformat(as_of).date()


def split_point(frame: pd.DataFrame, fraction: float) -> pd.Timestamp:
    """First out-of-sample session. Everything strictly before it is in-sample, and every stage
    that learns from data (statistics, feature screening, the solver) sees only that part."""
    return frame.index[min(len(frame) - 1, max(1, int(len(frame) * fraction)))]


def frame_to_rows(symbol: str, frame: pd.DataFrame) -> List[Dict[str, Any]]:
    """Back to the row format ``research_backtest`` takes; prices are already adjusted, so mark them."""
    rows = []
    for stamp, values in frame.iterrows():
        row = {'symbol': symbol, 'timestamp': stamp.date().isoformat(), 'adjustment': 'total_return'}
        row.update({key: float(values[key]) for key in ('open', 'high', 'low', 'close', 'volume') if key in values and pd.notna(values[key])})
        rows.append(row)
    return rows


def _load(fetch: Fetch, symbol: str, start: str, end: str):
    from quanterm.research.frame import frame_from_rows
    dataset = fetch(symbol, start, end)
    rows = [row for row in dataset.get('rows') or [] if str(row.get('timestamp') or row.get('date') or '')[:10] <= end]
    stamps = [str(row.get('timestamp') or row.get('date'))[:10] for row in rows]
    frame = frame_from_rows(rows)
    return dataset, frame, len(stamps) - len(set(stamps))


def data_pull(fetch: Fetch, refetch: Optional[Fetch] = None) -> Callable[[StageContext], StageOutcome]:
    """``refetch`` fetches with the cache bypassed; without it, stale data cannot be refreshed and fails (unless allowed)."""
    def run(context: StageContext) -> StageOutcome:
        from .freshness import check_history
        if not context.universe:
            return StageOutcome(FAILED, 'the universe is empty; give the run at least one symbol')
        end = as_of_date(context.as_of)
        start = end - timedelta(days=int(context.config.get('history_days', 1095)))
        max_lag = int(context.config.get('data_max_lag_sessions', 2))
        allow_stale = bool(context.config.get('allow_stale_data', False))
        names = slugs(context.universe)
        pulled: Dict[str, Dict[str, Any]] = {}
        failed: Dict[str, str] = {}
        artifacts = []
        refreshed = 0
        for symbol in context.universe:
            try:
                dataset, frame, duplicates = _load(fetch, symbol, start.isoformat(), end.isoformat())
                fresh = check_history(dataset, frame.index.max().date() if len(frame) else None, end, max_lag)
                if fresh['needs_refresh'] and refetch is not None:
                    try:
                        dataset, frame, duplicates = _load(refetch, symbol, start.isoformat(), end.isoformat())
                        retried = check_history(dataset, frame.index.max().date() if len(frame) else None, end, max_lag)
                        fresh = {**retried, 'refreshed': True, 'reasons_before': fresh['reasons']}
                        refreshed += 1
                    except Exception as exc:  # the forced refresh failed: judge what the first fetch returned
                        fresh = {**fresh, 'refreshed': False, 'refresh_error': str(exc)[:160] if isinstance(exc, (ValueError, KeyError)) else type(exc).__name__}
                if fresh['needs_refresh'] and not allow_stale:
                    failed[symbol] = 'data is not fresh after a forced refresh: ' + '; '.join(fresh['reasons']) if refetch is not None \
                        else 'data is not fresh and this run cannot refetch it: ' + '; '.join(fresh['reasons'])
                    continue
            except Exception as exc:  # one bad symbol must not sink the universe
                failed[symbol] = str(exc)[:200] if isinstance(exc, (ValueError, KeyError)) else f'data unavailable ({type(exc).__name__})'
                continue
            handle = context.artifacts.put(frame, f'raw-{names[symbol]}')
            artifacts.append(handle.id)
            pulled[symbol] = {'artifact': handle.id, 'slug': names[symbol], 'rows': len(frame), 'duplicates': duplicates,
                              'first': frame.index.min().date().isoformat() if len(frame) else None,
                              'last': frame.index.max().date().isoformat() if len(frame) else None, 'freshness': fresh}
        output = {'symbols': pulled, 'failed': failed, 'start': start.isoformat(), 'end': end.isoformat(), 'refreshed': refreshed}
        if not pulled:
            return StageOutcome(FAILED, f'no usable data for any of {len(context.universe)} symbol(s)' + (f': {next(iter(failed.values()))}' if failed else ''), output=output)
        notes = [f'{refreshed} refetched with the cache bypassed' if refreshed else '', f'{len(failed)} failed' if failed else '',
                 f"{sum(1 for item in pulled.values() if item['freshness']['needs_refresh'])} kept stale (allowed)" if allow_stale and any(item['freshness']['needs_refresh'] for item in pulled.values()) else '']
        note = ''.join(f'; {text}' for text in notes if text)
        return StageOutcome(PASSED, f'pulled {len(pulled)} symbol(s) from {start} to {end}{note}', output=output, artifacts=tuple(artifacts))
    return run
