"""Deterministic offline data for evaluating the assistant (``eval.py``) without network or a database of market data.

Prices end 2026-10-23: a steady rise, then a drop over the last eight sessions with one large down day, so "why did it
drop last week?" has something to explain. Every ticker gets the same shape scaled by a per-ticker factor; ``NOPE``
has no data. Fundamentals, events and news are small fixed tables in the shapes QuanTerm's services return.
"""
from __future__ import annotations

import zlib
from typing import Any, Dict, List

import numpy as np
import pandas as pd

TODAY = '2026-10-23'


def _scale(symbol: str) -> float:
    return 50 + zlib.crc32(symbol.encode()) % 400


class History:
    def __init__(self, sessions: int = 600) -> None:
        self.days = pd.bdate_range(end=TODAY, periods=sessions)
        moves = np.full(sessions, 1.0008)
        moves[-8:] = 0.995
        moves[-4] = 0.94          # one large down day
        self.shape = np.cumprod(moves)
        self.bench = np.cumprod(np.where(np.arange(sessions) >= sessions - 8, 0.998, 1.0004))

    def fetch(self, symbol: str, start: str, end: str) -> Dict[str, Any]:
        if symbol == 'NOPE':
            raise ValueError('provider has no data')
        closes = (self.bench * 400) if symbol == 'SPY' else self.shape * _scale(symbol)
        rows = [{'timestamp': f'{day:%Y-%m-%d}T13:30:00+00:00', 'open': c, 'high': c * 1.01, 'low': c * 0.99, 'close': c, 'adjusted_close': c, 'volume': 2_000_000}
                for day, c in zip(self.days, closes)]
        return {'rows': [row for row in rows if start <= row['timestamp'][:10] <= end]}


class Fundamentals:
    def statements(self, symbol: str, period: str = 'Q', limit: int = 4) -> Dict[str, Any]:
        base = _scale(symbol) * 1e8
        labels = ['Q3 2026', 'Q2 2026', 'Q1 2026', 'Q4 2025', 'Q3 2025', 'Q2 2025', 'Q1 2025', 'Q4 2024'] if period == 'Q' else ['FY2025', 'FY2024', 'FY2023', 'FY2022']
        growth = [1.0, 0.97, 0.95, 1.02, 0.93, 0.9, 0.88, 0.95]
        revenue = [round(base * g * (4 if period != 'Q' else 1)) for g in growth][:limit]
        net = [round(value * 0.21) for value in revenue]
        return {'symbol': symbol, 'name': f'{symbol} Inc.', 'source': 'fixture', 'currency': 'USD', 'notes': [], 'ends': labels[:limit], 'labels': labels[:limit],
                'filed': ['2026-07-31'] * limit, 'metrics': {'revenue': revenue, 'net_income': net, 'gross_profit': [round(v * 0.45) for v in revenue]},
                'derived': {}, 'catalog': [{'key': 'revenue', 'label': 'Revenue', 'unit': 'USD'}, {'key': 'net_income', 'label': 'Net income', 'unit': 'USD'},
                                           {'key': 'gross_profit', 'label': 'Gross profit', 'unit': 'USD'}]}

    def daily(self, symbol: str, index: Any, price_rows: Any = None) -> pd.DataFrame:
        scale = _scale(symbol)
        frame = pd.DataFrame({'market_cap': scale * 1e10, 'pe_ttm': round(10 + scale / 20, 2), 'ps_ttm': round(2 + scale / 100, 2), 'net_margin': 0.21,
                              'gross_margin': 0.45, 'revenue_growth_yoy': 0.052, 'debt_to_equity': 0.6}, index=index)
        frame.attrs.update(name=f'{symbol} Inc.', source='fixture', currency_mismatch=False)
        return frame


class Events:
    def events(self, symbol: str, start: str, end: str, include_prices: bool = False) -> Dict[str, Any]:
        found = [{'session': '2026-10-20', 'type': 'earnings', 'label': 'Q3 earnings', 'timing': 'amc'}, {'session': '2026-08-01', 'type': 'filing', 'label': '10-Q', 'form': '10-Q'}]
        return {'events': [item for item in found if start <= item['session'] <= end]}


class News:
    def fetch(self, symbol: str) -> None:
        return None

    def items(self, symbol: str, days: int = 30) -> List[Dict[str, Any]]:
        return [{'published_at': '2026-10-20T21:05:00Z', 'title': f'{symbol} guides next quarter below estimates', 'source': 'wire', 'sentiment': -0.6},
                {'published_at': '2026-10-14T12:00:00Z', 'title': f'{symbol} launches new product line', 'source': 'wire', 'sentiment': 0.4}]

    def summary(self, symbol: str, items: List[Dict[str, Any]]) -> Dict[str, Any]:
        return {'count': len(items), 'news': len(items), 'social': 0, 'sentiment': -0.1, 'bullish_share': 0.5}
