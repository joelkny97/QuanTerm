"""Point-in-time options metrics: capture chain snapshots each session and read them as of any date.

Free option data is a current snapshot only, so history is built by capturing: each
capture stores the metrics with the time it was taken. Research and backtests see a
capture only once it was taken before the decision (the session close), exactly like
fundamentals are only visible after their filing date. One capture is kept per symbol
and session (the latest), which can only make data available later, never earlier.
"""
from __future__ import annotations

import math
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Callable, Dict, Iterable, List, Optional
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from quanterm.storage.research import _now, _pack, _unpack

from .metrics import METRICS, chain_metrics

NEW_YORK = ZoneInfo('America/New_York')
EXTRA = {'realized_vol_20': 'Realized volatility, 20 sessions', 'iv_rv_spread': 'ATM IV 30 minus realized volatility 20', 'underlying': 'Underlying price'}
ALL_METRICS = {**METRICS, **EXTRA}
MAX_TRACKED = 100


class OptionsMetricsService:
    def __init__(self, store: Any, *, fetch_contracts: Optional[Callable[[str], Dict[str, Any]]] = None, history: Any = None,
                 clock: Optional[Callable[[], datetime]] = None) -> None:
        self.store = store
        if fetch_contracts is None:
            from quanterm.feeds.options import fetch_contracts
        self.fetch_contracts = fetch_contracts
        self._history = history
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        with store.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS options_metrics (symbol TEXT NOT NULL, session TEXT NOT NULL, captured_at TEXT NOT NULL, body BLOB NOT NULL, PRIMARY KEY (symbol, session))')

    @property
    def history(self) -> Any:
        if self._history is None:
            from quanterm.feeds.history import HistoryService
            self._history = HistoryService()
        return self._history

    def _session(self, moment: datetime) -> str:
        """The trading session a capture belongs to (New York date; weekends roll back to Friday)."""
        day = moment.astimezone(NEW_YORK).date()
        while day.weekday() >= 5:
            day -= timedelta(days=1)
        return day.isoformat()

    def _realized(self, symbol: str, today: date) -> Optional[float]:
        try:
            rows = self.history.fetch(symbol, (today - timedelta(days=60)).isoformat(), today.isoformat())['rows']
        except Exception:
            return None
        closes = np.array([float(row['close']) for row in rows[-21:]], dtype=float)
        if closes.size < 21:
            return None
        returns = np.diff(np.log(closes))
        return float(returns.std(ddof=1) * math.sqrt(252))

    def capture(self, symbol: str) -> Dict[str, Any]:
        """Snapshot the chain now, compute metrics, store them for this session and return the record."""
        symbol = symbol.strip().upper()
        moment = self.clock()
        found = self.fetch_contracts(symbol)
        spot = found.get('underlying')
        if not spot:
            raise ValueError(f'no underlying price for {symbol}')
        metrics = chain_metrics(found['rows'], spot, today=moment.astimezone(NEW_YORK).date())
        realized = self._realized(symbol, moment.date())
        record = {'symbol': symbol, 'session': self._session(moment), 'captured_at': moment.isoformat(), 'quote_time': found.get('quote_time'),
                  'underlying': spot, 'provider_iv30': (found.get('iv30') or 0) / 100 or None, **metrics, 'realized_vol_20': realized,
                  'iv_rv_spread': metrics['atm_iv_30'] - realized if metrics.get('atm_iv_30') is not None and realized is not None else None}
        with self.store.connect() as db:
            db.execute('DELETE FROM options_metrics WHERE symbol=? AND session=?', (symbol, record['session']))
            db.execute('INSERT INTO options_metrics VALUES (?,?,?,?)', (symbol, record['session'], record['captured_at'], _pack(record)))
        return record

    def records(self, symbol: str, limit: int = 2000) -> List[Dict[str, Any]]:
        with self.store.connect() as db:
            rows = db.execute('SELECT body FROM options_metrics WHERE symbol=? ORDER BY session DESC LIMIT ?', (symbol.upper(), limit)).fetchall()
        return [_unpack(row[0]) for row in rows][::-1]

    def latest(self, symbol: str, max_age_minutes: float = 15) -> Dict[str, Any]:
        """The newest capture, refreshed when older than ``max_age_minutes``."""
        found = self.records(symbol, limit=1)
        if found and (self.clock() - datetime.fromisoformat(found[-1]['captured_at'])).total_seconds() < max_age_minutes * 60:
            return found[-1]
        return self.capture(symbol)

    def tracked(self) -> List[str]:
        """Symbols captured before, on the watchlist, or read by armed strategies (capped)."""
        symbols: List[str] = []
        with self.store.connect() as db:
            symbols += [row[0] for row in db.execute('SELECT DISTINCT symbol FROM options_metrics')]
        try:
            symbols += [item['symbol'] for item in self.store.tickers()]
        except Exception:
            pass
        try:
            from quanterm.live.signals import SignalStore
            for record in SignalStore(self.store).list('active', all_owners=True):
                symbols += record.get('portfolio', {}).get('universe', []) if record.get('kind') == 'portfolio' else [record['symbol']]
        except Exception:
            pass
        return list(dict.fromkeys(symbol.upper() for symbol in symbols if symbol and not symbol.endswith(('=X', '-USD'))))[:MAX_TRACKED]

    def capture_due(self, symbols: Optional[Iterable[str]] = None) -> List[Dict[str, Any]]:
        """After the New York close, capture each tracked symbol once for the session; failures are skipped."""
        moment = self.clock().astimezone(NEW_YORK)
        if moment.weekday() >= 5 or moment.time() < time(16, 15):
            return []
        session = self._session(moment)
        done = []
        for symbol in symbols if symbols is not None else self.tracked():
            existing = [row for row in self.records(symbol, limit=1) if row['session'] == session]
            if existing and datetime.fromisoformat(existing[0]['captured_at']).astimezone(NEW_YORK).time() >= time(16, 0):
                continue  # already have this session's post-close snapshot
            try:
                done.append(self.capture(symbol))
            except Exception:
                continue
        return done

    def daily(self, symbol: str, decisions: pd.DatetimeIndex, metrics: Optional[Iterable[str]] = None) -> pd.DataFrame:
        """Metrics as known at each decision time (UTC): the latest capture taken at or before it."""
        decisions = pd.DatetimeIndex(decisions)
        decisions = decisions.tz_localize('UTC') if decisions.tz is None else decisions
        wanted = list(metrics or ALL_METRICS)
        records = self.records(symbol)
        frame = pd.DataFrame(np.nan, index=decisions, columns=wanted)
        if not records:
            return frame
        stamps = pd.DatetimeIndex([pd.Timestamp(record['captured_at']) for record in records]).tz_convert('UTC')
        order = np.argsort(stamps.asi8)
        stamps, records = stamps[order], [records[i] for i in order]
        position = stamps.searchsorted(decisions, side='right') - 1
        for column in wanted:
            values = np.array([np.nan if record.get(column) is None else float(record[column]) for record in records], dtype=float)
            frame[column] = np.where(position >= 0, values[np.clip(position, 0, None)], np.nan)
        return frame
