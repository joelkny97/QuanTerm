"""Every exchange-listed SEC registrant and every fund share class with a ticker."""
from __future__ import annotations

from typing import Any, Dict, List

from quanterm.fundamentals.sec import DAY, SecClient

EXCHANGE_URL = 'https://www.sec.gov/files/company_tickers_exchange.json'
FUNDS_URL = 'https://www.sec.gov/files/company_tickers_mf.json'


def listed_companies(sec: SecClient) -> List[Dict[str, Any]]:
    """Every exchange-listed SEC registrant: {'cik', 'name', 'ticker', 'exchange'}."""
    table = sec.get(EXCHANGE_URL, 7 * DAY)
    return [dict(zip(table['fields'], row)) for row in table['data'] if row[2]]


def fund_classes(sec: SecClient) -> List[Dict[str, Any]]:
    """Every fund share class with a ticker: {'cik' (trust), 'series', 'class', 'ticker'}."""
    table = sec.get(FUNDS_URL, 7 * DAY)
    return [{'cik': row[0], 'series': row[1], 'class': row[2], 'ticker': row[3]} for row in table['data'] if row[3]]


