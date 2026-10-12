"""Market board snapshots: quote, change, intraday sparkline and session state per instrument."""
from __future__ import annotations

import math
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from threading import RLock
from typing import Any, Callable, Dict, Iterable, Optional

from quanterm.core.calendar import session_state
from quanterm.core.instruments import Instrument, exchanges, group_instruments, lookup

SPARK_POINTS = 48
CACHE_SECONDS = 30
MAX_SYMBOLS = 24


def _spark(rows: list[Dict[str, Any]], points: int = SPARK_POINTS) -> list[float]:
    closes = [float(row['close']) for row in rows if isinstance(row.get('close'), (int, float)) and math.isfinite(row['close'])]
    if len(closes) <= points:
        return closes
    step = len(closes) / points
    return [closes[int(i * step)] for i in range(points - 1)] + [closes[-1]]


class MarketBoard:
    """Cached, bounded fan-out of chart snapshots. One provider call per symbol per 30s."""

    def __init__(self, fetch: Optional[Callable[[str], Dict[str, Any]]] = None, clock: Callable[[], float] = time.monotonic, workers: int = 8) -> None:
        if fetch is None:
            from .api import DEFAULT_PROVIDER_REGISTRY
            from .sources import ApiDataSources
            config = ApiDataSources().resolve('yahoo_quotes', 'quotes')
            provider = DEFAULT_PROVIDER_REGISTRY.get(config['provider'])
            fetch = lambda symbol: provider.fetch_chart_snapshot(symbol, config)
        self._fetch, self._clock, self._workers = fetch, clock, workers
        self._cache: Dict[str, tuple[float, Dict[str, Any]]] = {}
        self._lock = RLock()

    def snapshot(self, symbol: str) -> Dict[str, Any]:
        with self._lock:
            cached = self._cache.get(symbol)
        if cached and self._clock() - cached[0] < CACHE_SECONDS:
            return cached[1]
        try:
            raw = self._fetch(symbol)
            if not math.isfinite(raw['price']) or raw['price'] <= 0:
                raise ValueError('invalid price')
            value = {key: raw.get(key) for key in ('price', 'previous_close', 'change', 'change_percent', 'timestamp', 'currency')}
            value.update(status='ok', rows=raw.get('rows', []), spark=_spark(raw.get('rows', [])))
            with self._lock:
                self._cache[symbol] = (self._clock(), value)
            return value
        except Exception:
            if cached:
                return {**cached[1], 'status': 'stale'}
            return {'status': 'error', 'error': 'Provider quote unavailable; retry later.', 'rows': [], 'spark': []}

    def rows(self, instruments: Iterable[Instrument], now: Optional[datetime] = None) -> list[Dict[str, Any]]:
        items = list(instruments)[:MAX_SYMBOLS]
        venues = exchanges()
        with ThreadPoolExecutor(max_workers=min(self._workers, max(len(items), 1))) as pool:
            snapshots = list(pool.map(lambda item: self.snapshot(item.symbol), items))
        out = []
        for item, snap in zip(items, snapshots):
            row = {**item.to_dict(), **{key: value for key, value in snap.items() if key != 'rows'}}
            row['session'] = session_state(venues[item.exchange], now)
            out.append(row)
        return out

    def group(self, name: str) -> Dict[str, Any]:
        return {'group': name, 'as_of': datetime.now(timezone.utc).isoformat(), 'rows': self.rows(group_instruments(name))}

    def symbols(self, symbols: list[str]) -> Dict[str, Any]:
        if not 1 <= len(symbols) <= MAX_SYMBOLS:
            raise ValueError(f'request 1–{MAX_SYMBOLS} symbols')
        unique = list(dict.fromkeys(lookup(symbol) for symbol in symbols))
        return {'group': 'custom', 'as_of': datetime.now(timezone.utc).isoformat(), 'rows': self.rows(unique)}

    def instrument(self, symbol: str) -> Dict[str, Any]:
        item = lookup(symbol)
        snap = self.snapshot(item.symbol)
        return {**item.to_dict(), **snap, 'session': session_state(exchanges()[item.exchange])}
