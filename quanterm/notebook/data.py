"""QuanTerm data as pandas frames, for notebooks on the local runtime (where the quanterm package is importable).

    from quanterm.notebook.data import history, fundamentals, models
    prices = history('AAPL', '2021-01-01')
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Optional

import pandas as pd


def history(symbol: str, start: Optional[str] = None, end: Optional[str] = None) -> pd.DataFrame:
    """Daily OHLCV (cached locally like the Data → Historical page), indexed by session date."""
    from quanterm.feeds.history import HistoryService
    end = end or date.today().isoformat()
    start = start or (date.fromisoformat(end) - timedelta(days=5 * 365)).isoformat()
    rows = HistoryService().fetch(symbol, start, end)['rows']
    frame = pd.DataFrame(rows)
    frame.index = pd.to_datetime(frame.pop('timestamp')).dt.tz_localize(None).dt.normalize()
    frame.index.name = 'date'
    return frame.drop(columns=[column for column in ('symbol',) if column in frame])


def fundamentals(symbol: str, period: str = 'Q', limit: int = 12) -> pd.DataFrame:
    """Statement line items (rows) by period end (columns), from SEC XBRL filings."""
    from quanterm.fundamentals import FundamentalsService
    table = FundamentalsService().statements(symbol, period=period, limit=limit)
    return pd.DataFrame(table['metrics'], index=table['ends']).T


def models() -> pd.DataFrame:
    """Models in QuanTerm's registry."""
    import os
    from pathlib import Path
    from quanterm.ml.registry import ModelStore
    from quanterm.storage.research import ResearchStore
    default = Path(__file__).resolve().parents[2] / 'artifacts' / 'quanterm.sqlite3'  # same as the API
    store = ResearchStore(os.environ.get('DATABASE_URL') or os.environ.get('QUANTERM_DB_PATH', str(default)))
    return pd.DataFrame(ModelStore(store).list())
