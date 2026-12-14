"""Assistant price and fundamentals summaries over fake services (offline)."""
from __future__ import annotations

import json
import math

import numpy as np
import pandas as pd
import pytest

from quanterm.llm import market


class FakeHistory:
    """Daily bars ending 2026-10-23: a steady 0.1% daily rise, so returns are predictable."""
    def __init__(self, start_price=100.0, volume=1_000_000, sessions=600):
        days = pd.bdate_range(end='2026-10-23', periods=sessions)
        closes = start_price * np.cumprod(np.full(sessions, 1.001))
        self.rows = [{'timestamp': f'{day:%Y-%m-%d}T13:30:00+00:00', 'open': c, 'high': c * 1.01, 'low': c * 0.99, 'close': c, 'adjusted_close': c, 'volume': volume}
                     for day, c in zip(days, closes)]

    def fetch(self, symbol, start, end):
        if symbol == 'NOPE':
            raise ValueError('provider has no data')
        return {'rows': [row for row in self.rows if start <= row['timestamp'][:10] <= end]}


class FakeFundamentals:
    def statements(self, symbol, period='Q', limit=4):
        labels = ['Q3 2026', 'Q2 2026', 'Q1 2026', 'Q4 2025'][:limit]
        return {'symbol': symbol, 'name': 'Example Inc.', 'source': 'sec', 'currency': 'USD', 'notes': [], 'ends': ['2026-06-27', '2026-03-28', '2025-12-27', '2025-09-27'][:limit],
                'labels': labels, 'filed': ['2026-07-31'] * limit,
                'metrics': {'revenue': [109_417_000_000.0, 111e9, 143e9, 102e9][:limit], 'eps_diluted': [1.57, 1.5, 2.1, 1.2][:limit], 'capex': [None] * limit},
                'derived': {'revenue': [False, False, False, True][:limit], 'eps_diluted': [False] * limit},
                'catalog': [{'key': 'revenue', 'label': 'Revenue', 'unit': 'USD'}, {'key': 'eps_diluted', 'label': 'EPS (diluted)', 'unit': 'USD/shares'},
                            {'key': 'capex', 'label': 'Capital expenditure', 'unit': 'USD'}]}

    def daily(self, symbol, index, price_rows=None):
        frame = pd.DataFrame({'market_cap': 5.07e12, 'pe_ttm': 39.9231, 'net_margin': 0.2762, 'revenue_growth_yoy': 0.1424, 'debt_to_equity': float('nan')}, index=index)
        frame.attrs.update(name='Example Inc.', source='sec', currency_mismatch=False)
        return frame


def test_price_summary_returns_ranges_and_a_bounded_series():
    summary = market.price_summary('aapl', period='2y', history=FakeHistory())
    assert summary['symbol'] == 'AAPL' and summary['as_of'] == '2026-10-23'
    assert summary['change_1d'] == pytest.approx(0.001, abs=1e-4)
    assert summary['returns']['1m'] == pytest.approx(1.001 ** 21 - 1, abs=0.003)
    assert summary['window']['max_drawdown'] == 0 and summary['volatility_20d'] == pytest.approx(0, abs=1e-6)
    points = summary['closes']['points']
    assert len(points) <= market.MAX_POINTS and points[-1] == ['2026-10-23', summary['last_close']], 'the latest close is always in the series'
    assert summary['avg_volume_20d'] == '1.00M'
    with pytest.raises(ValueError, match='period'):
        market.price_summary('AAPL', period='7y', history=FakeHistory())


def test_fx_prices_keep_precision_and_have_no_volume():
    summary = market.price_summary('EURUSD=X', period='1m', history=FakeHistory(start_price=1.05, volume=0))
    assert summary['last_close'] != round(summary['last_close'], 2) and summary['avg_volume_20d'] is None


def test_fundamentals_table_is_readable_and_reports_derived_values():
    table = market.fundamentals_table('AAPL', periods=2, fundamentals=FakeFundamentals())
    assert table['periods'] == ['Q3 2026', 'Q2 2026']
    assert table['metrics'] == {'Revenue': ['109.42B', '111.00B'], 'EPS (diluted) (USD/shares)': [1.57, 1.5]}, 'empty metrics are left out'
    assert market.fundamentals_table('AAPL', periods=4, fundamentals=FakeFundamentals())['derived_not_reported'] == ['Revenue']
    with pytest.raises(ValueError, match='choose from revenue'):
        market.fundamentals_table('AAPL', metrics=['ebitda'], fundamentals=FakeFundamentals())


def test_valuation_and_compare():
    found = market.valuation('AAPL', history=FakeHistory(), fundamentals=FakeFundamentals())
    assert found['ratios'] == {'market_cap': '5.07T', 'pe_ttm': 39.9231, 'net_margin': 0.2762, 'revenue_growth_yoy': 0.1424}, 'NaN ratios are dropped'
    compared = market.compare(['AAPL', 'NOPE'], history=FakeHistory(), fundamentals=FakeFundamentals())
    assert compared['comparison']['AAPL']['pe_ttm'] == 39.9231 and 'prices_error' in compared['comparison']['NOPE']
    with pytest.raises(ValueError):
        market.compare(['AAPL'], history=FakeHistory(), fundamentals=FakeFundamentals())

