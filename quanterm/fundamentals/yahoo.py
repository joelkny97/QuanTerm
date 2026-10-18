"""Yahoo fundamentals timeseries: a keyless fallback for companies outside SEC EDGAR.

Yahoo reports period-end dates but not filing dates, so availability is estimated
as period end plus a reporting lag (45 days for quarters, 75 for fiscal years) and
every row is marked ``filed_estimated``. History is short (about 5 quarters and
4 years), and values are as currently reported (restatements are not versioned).
"""
from __future__ import annotations

import json
import time
import urllib.request
from datetime import date, timedelta
from typing import Any, Callable, Dict, List, Optional

TIMESERIES_URL = 'https://query1.finance.yahoo.com/ws/fundamentals-timeseries/v1/finance/timeseries/{symbol}?type={types}&period1={start}&period2={end}'
LAG = {'Q': 45, 'FY': 75}
# Yahoo type suffix → (metric, sign). Balance items are reported at period end.
FIELDS = {
    'TotalRevenue': ('revenue', 1), 'GrossProfit': ('gross_profit', 1), 'OperatingIncome': ('operating_income', 1),
    'NetIncome': ('net_income', 1), 'ResearchAndDevelopment': ('research_development', 1), 'DilutedEPS': ('eps_diluted', 1),
    'BasicEPS': ('eps_basic', 1), 'OperatingCashFlow': ('operating_cash_flow', 1), 'CapitalExpenditure': ('capex', -1),
    'TotalAssets': ('total_assets', 1), 'CurrentAssets': ('current_assets', 1), 'TotalLiabilitiesNetMinorityInterest': ('total_liabilities', 1),
    'CurrentLiabilities': ('current_liabilities', 1), 'LongTermDebt': ('long_term_debt', 1), 'CashAndCashEquivalents': ('cash', 1),
    'StockholdersEquity': ('equity', 1), 'OrdinarySharesNumber': ('shares_outstanding', 1), 'DilutedAverageShares': ('diluted_shares', 1),
}
STOCKS = {'total_assets', 'current_assets', 'total_liabilities', 'current_liabilities', 'long_term_debt', 'cash', 'equity', 'shares_outstanding'}
UNITS = {'eps_diluted': 'USD/shares', 'eps_basic': 'USD/shares', 'shares_outstanding': 'shares', 'diluted_shares': 'shares'}


def fetch_timeseries(symbol: str, *, opener: Optional[Callable[..., Any]] = None, years: int = 12) -> List[Dict[str, Any]]:
    """Fact rows (see ``quanterm.fundamentals.facts``) from Yahoo's quarterly and annual timeseries."""
    types = ','.join(f'{prefix}{name}' for prefix in ('quarterly', 'annual') for name in FIELDS)
    end = int(time.time())
    url = TIMESERIES_URL.format(symbol=urllib.request.quote(symbol.upper()), types=types, start=end - years * 366 * 86400, end=end)
    request = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0', 'Accept': 'application/json'})
    with (opener or urllib.request.urlopen)(request, timeout=20) as response:
        payload = json.load(response)
    rows: List[Dict[str, Any]] = []
    for result in payload.get('timeseries', {}).get('result') or []:
        kind = (result.get('meta', {}).get('type') or [''])[0]
        prefix = 'quarterly' if kind.startswith('quarterly') else 'annual' if kind.startswith('annual') else None
        field = FIELDS.get(kind[len(prefix):]) if prefix else None
        if not field:
            continue
        metric, sign = field
        for point in result.get(kind) or []:
            value = (point or {}).get('reportedValue', {}).get('raw')
            if value is None:
                continue
            end_day = date.fromisoformat(point['asOfDate'])
            period = 'I' if metric in STOCKS else 'Q' if prefix == 'quarterly' else 'FY'
            start = None if period == 'I' else (end_day - timedelta(days=90 if period == 'Q' else 364)).isoformat()
            rows.append({'metric': metric, 'start': start, 'end': end_day.isoformat(), 'period': period, 'fy': end_day.year, 'fp': 'FY' if period == 'FY' else None,
                         'value': float(value) * sign, 'unit': UNITS.get(metric, point.get('currencyCode') or 'USD'), 'form': 'yahoo',
                         'filed': (end_day + timedelta(days=LAG['Q'] if prefix == 'quarterly' else LAG['FY'])).isoformat(),
                         'accession': None, 'concept': kind, 'derived': False, 'filed_estimated': True})
    # A balance appears in both quarterly and annual series; keep one per date.
    unique = {(row['metric'], row['start'], row['end']): row for row in sorted(rows, key=lambda row: row['filed'], reverse=True)}
    return sorted(unique.values(), key=lambda row: (row['metric'], row['end']))
