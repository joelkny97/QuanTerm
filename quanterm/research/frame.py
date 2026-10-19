"""Load research instruments into aligned pandas frames (one daily OHLCV frame per symbol)."""
from __future__ import annotations

from typing import Any, Callable, Dict, Optional

import pandas as pd

from quanterm.core.instruments import validate_symbol
from quanterm.feeds.adjustments import ADJUSTED_KEYS, adjust, has_actions, sort_rows

MAX_INSTRUMENTS = 8


def frame_from_rows(rows: list[Dict[str, Any]], adjustment: str = 'total_return') -> pd.DataFrame:
    """Daily OHLCV rows → frame indexed by session date (UTC midnight), sorted and de-duplicated.

    Prices are total-return adjusted by default (splits and dividends back-adjusted), the same
    basis backtests use, so research returns include dividends and never jump at a split.
    """
    if not rows:
        raise ValueError('dataset has no rows')
    if not all(row.get('adjustment') for row in rows) and (has_actions(rows) or any(key in row for row in rows[:1] for key in ADJUSTED_KEYS)):
        rows = adjust(sort_rows(rows), adjustment)
    frame = pd.DataFrame(rows)
    stamp = next((key for key in ('timestamp', 'date', 'session_date') if key in frame), None)
    if stamp is None:
        raise ValueError('rows need a timestamp or date')
    index = pd.to_datetime(frame[stamp].astype(str).str[:10], utc=True, errors='coerce')
    if 'available_time' in frame:
        # Data published after its observation date (e.g. FRED macro series) is placed on the day it became usable.
        available = pd.to_datetime(frame['available_time'].astype(str).str[:10], utc=True, errors='coerce')
        index = index.where(available.isna() | (available <= index), available)
    frame = frame.assign(_date=index).dropna(subset=['_date']).drop_duplicates('_date', keep='last').set_index('_date').sort_index()
    frame.index.name = 'date'
    for column in ('open', 'high', 'low', 'close', 'volume'):
        frame[column] = pd.to_numeric(frame[column], errors='coerce') if column in frame else float('nan')
    frame = frame[['open', 'high', 'low', 'close', 'volume']]
    if frame['close'].notna().sum() < 2:
        raise ValueError('need at least two closing prices')
    return frame


def parse_instruments(raw: Any) -> list[Dict[str, Any]]:
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_INSTRUMENTS:
        raise ValueError(f'choose 1–{MAX_INSTRUMENTS} instruments')
    out, seen = [], set()
    for item in raw:
        if isinstance(item, str):
            item = {'symbol': item}
        if not isinstance(item, dict) or set(item) - {'symbol', 'dataset_id'}:
            raise ValueError('instruments are symbols or {symbol, dataset_id} objects')
        symbol = validate_symbol(item.get('symbol'))
        if symbol in seen:
            raise ValueError(f'{symbol} is listed twice')
        seen.add(symbol)
        dataset = item.get('dataset_id')
        if dataset is not None and (not isinstance(dataset, str) or len(dataset) != 32):
            raise ValueError('dataset_id must be a saved dataset ID')
        out.append({'symbol': symbol, **({'dataset_id': dataset} if dataset else {})})
    return out


def load_panel(instruments: list[Dict[str, Any]], *, store: Any, fetch: Callable[[str, str, str], Dict[str, Any]], start: Optional[str], end: Optional[str],
               progress: Callable[[float, str], None] = lambda *_: None) -> tuple[Dict[str, pd.DataFrame], Dict[str, Dict[str, Any]]]:
    """Return ({symbol: frame}, {symbol: provenance}). Saved datasets are used as-is; others are fetched daily."""
    panel, sources = {}, {}
    for index, item in enumerate(instruments):
        progress(0.05 + 0.4 * index / len(instruments), f'loading {item["symbol"]}')
        if 'dataset_id' in item:
            dataset = store.dataset(item['dataset_id'])
            if dataset is None:
                raise ValueError(f'saved dataset for {item["symbol"]} was not found')
            if dataset.get('interval', '1d') != '1d':
                raise ValueError(f'{item["symbol"]}: research uses daily datasets')
            rows, sources[item['symbol']] = dataset['rows'], {'dataset_id': item['dataset_id'], 'source': dataset.get('source')}
        else:
            if not start or not end:
                raise ValueError('choose a start and end date to fetch history')
            dataset = fetch(item['symbol'], start, end)
            rows, sources[item['symbol']] = dataset['rows'], {'source': dataset.get('source', 'provider'), 'fetched_at': dataset.get('fetched_at'), 'dataset_id': dataset.get('id')}
        frame = frame_from_rows(rows)
        if start:
            frame = frame[frame.index >= pd.Timestamp(start, tz='UTC')]
        if end:
            frame = frame[frame.index <= pd.Timestamp(end, tz='UTC')]
        if len(frame) < 2:
            raise ValueError(f'{item["symbol"]}: fewer than two bars in the selected range')
        panel[item['symbol']] = frame
    return panel, sources


def closes(panel: Dict[str, pd.DataFrame]) -> pd.DataFrame:
    """Close prices aligned on dates every instrument traded."""
    return pd.concat({symbol: frame['close'] for symbol, frame in panel.items()}, axis=1, join='inner').dropna()
