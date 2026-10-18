"""Company fundamentals feed: reported financials, point-in-time daily series and valuation ratios.

Sources, in order: SEC EDGAR XBRL (US filers; exact filing dates, restatements
versioned) and Yahoo's fundamentals timeseries (global fallback; filing dates
estimated). See ``facts.point_in_time`` for the no-lookahead rule.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Sequence

import numpy as np
import pandas as pd

from quanterm.feeds.doccache import document_cache_from_env

from .facts import METRICS, PER_SHARE, Metric, latest_versions, normalize_sec, point_in_time, statement_table
from .sec import SecClient, SecConfigError, SecUnavailable

__all__ = ['METRICS', 'Metric', 'FundamentalsService', 'RATIOS', 'SecConfigError', 'SecUnavailable', 'point_in_time']

SOURCES = ('auto', 'sec', 'yahoo')
DEFAULT_DAILY = ('revenue', 'net_income', 'eps_diluted', 'operating_cash_flow', 'capex', 'gross_profit', 'operating_income',
                 'equity', 'total_liabilities', 'shares_outstanding', 'cash', 'long_term_debt')
RATIOS = {
    'market_cap': 'Market capitalization (price × shares outstanding)',
    'pe_ttm': 'Price / trailing-twelve-month diluted EPS (positive earnings only)',
    'ps_ttm': 'Market cap / TTM revenue',
    'pb': 'Market cap / shareholders’ equity',
    'earnings_yield': 'TTM diluted EPS / price',
    'fcf_yield': '(TTM operating cash flow − TTM capex) / market cap',
    'gross_margin': 'TTM gross profit / TTM revenue',
    'operating_margin': 'TTM operating income / TTM revenue',
    'net_margin': 'TTM net income / TTM revenue',
    'roe': 'TTM net income / equity',
    'debt_to_equity': 'Total liabilities / equity',
    'revenue_growth_yoy': 'TTM revenue vs. the TTM revenue known one year earlier',
    'eps_growth_yoy': 'TTM EPS vs. the TTM EPS known one year earlier',
}


class FundamentalsService:
    def __init__(self, sec: Optional[SecClient] = None, *, yahoo: Any = None, cache: Any = 'env') -> None:
        self.cache = document_cache_from_env() if cache == 'env' else cache
        self.sec = sec or SecClient(cache=self.cache)
        if yahoo is None:
            from .yahoo import fetch_timeseries
            yahoo = fetch_timeseries
        self.yahoo = yahoo

    def facts(self, symbol: str, source: str = 'auto') -> Dict[str, Any]:
        """All fact rows for a company: {'symbol', 'name', 'source', 'cik', 'rows', 'notes'}."""
        if source not in SOURCES:
            raise ValueError(f'source must be one of {", ".join(SOURCES)}')
        symbol = symbol.strip().upper()
        fallback = None
        if source in ('auto', 'sec'):
            try:
                company = self.sec.company(symbol)
                rows = normalize_sec(self.sec.company_facts(company['cik']))
                if source == 'sec' or any(row['metric'] in ('revenue', 'net_income') for row in rows):
                    return {'symbol': symbol, 'name': company['name'], 'source': 'sec', 'cik': company['cik'], 'rows': rows,
                            'notes': ['SEC EDGAR XBRL filings; values are usable from the day after they were filed',
                                      'Q4 flows are derived as fiscal year minus the nine-month year-to-date (marked derived)']}
            except (ValueError, LookupError, SecUnavailable) as exc:
                if source == 'sec':
                    raise
                fallback = str(exc)
        key = f'yahoo-fundamentals:{symbol}'
        rows = self.cache.get(key, 86400) if self.cache is not None else None
        if rows is None:
            try:
                rows = self.yahoo(symbol)
            except Exception as exc:
                raise SecUnavailable(f'no fundamentals source could serve {symbol}') from exc
            if self.cache is not None:
                self.cache.put(key, rows)
        if not rows:
            raise ValueError(f'no fundamentals found for {symbol}')
        return {'symbol': symbol, 'name': symbol, 'source': 'yahoo', 'cik': None, 'rows': rows,
                'notes': [*([f'SEC EDGAR not used: {fallback}'] if fallback else []),
                          'Yahoo fundamentals timeseries: about 5 quarters and 4 fiscal years of history',
                          'filing dates are estimated as period end + 45 days (quarters) / 75 days (years)',
                          'values are as currently reported; restatements are not versioned']}

    def statements(self, symbol: str, *, period: str = 'Q', limit: int = 12, source: str = 'auto') -> Dict[str, Any]:
        if period not in ('Q', 'FY'):
            raise ValueError('period must be Q (quarterly) or FY (annual)')
        data = self.facts(symbol, source)
        table = statement_table(data['rows'], period=period, limit=max(1, min(int(limit), 40)))
        currency = next((row['unit'] for row in data['rows'] if row['metric'] == 'revenue'), next((row['unit'] for row in data['rows'] if '/' not in row['unit'] and row['unit'] != 'shares'), 'USD'))
        return {**{key: data[key] for key in ('symbol', 'name', 'source', 'cik', 'notes')}, 'currency': currency, **table,
                'catalog': [{'key': m.key, 'label': m.label, 'unit': m.unit, 'kind': m.kind, 'statement': m.statement} for m in METRICS.values()]}

    def daily(self, symbol: str, index: pd.DatetimeIndex, *, metrics: Sequence[str] = DEFAULT_DAILY, price_rows: Optional[List[Dict[str, Any]]] = None,
              source: str = 'auto', lag_days: int = 1) -> pd.DataFrame:
        """Point-in-time fundamentals on each session of ``index``, plus valuation ratios when prices are given.

        Columns: ``<metric>`` (latest balance) for stocks and ``<metric>_ttm`` for flows. Ratios use
        as-traded prices; per-share figures and share counts are rescaled for later splits, so
        ratios never jump at a split.
        """
        unknown = [metric for metric in metrics if metric not in METRICS]
        if unknown:
            raise ValueError(f'unknown fundamentals: {", ".join(unknown)}')
        data = self.facts(symbol, source)
        rows = data['rows']
        index = pd.DatetimeIndex(index)
        if index.tz is None:
            index = index.tz_localize('UTC')
        splits, raw_close = [], None
        if price_rows:
            from quanterm.feeds.adjustments import adjust, extract_actions, session_of
            raw = adjust(price_rows, 'raw')
            splits = [(action.session, action.split_ratio) for action in extract_actions(raw) if action.split_ratio != 1.0]
            raw_close = pd.Series([row['close'] for row in raw], index=pd.DatetimeIndex([pd.Timestamp(session_of(row), tz='UTC') for row in raw]))
            raw_close = raw_close.reindex(raw_close.index.union(index)).ffill().reindex(index)
        frame = pd.DataFrame(index=index)
        for metric in metrics:
            column = metric if METRICS[metric].kind == 'stock' else f'{metric}_ttm'
            frame[column] = point_in_time(rows, metric, index, lag_days=lag_days, splits=splits)
        if raw_close is not None:
            currency = next((row['unit'] for row in rows if row['metric'] == 'revenue'), 'USD')
            if _instrument_currency(symbol) == currency:
                _ratios(frame, raw_close, rows, index, lag_days, splits)
            frame.attrs['currency_mismatch'] = _instrument_currency(symbol) != currency
        frame.attrs.update(source=data['source'], name=data['name'])
        return frame


def _instrument_currency(symbol: str) -> str:
    try:
        from quanterm.core.instruments import lookup
        return lookup(symbol).currency
    except ValueError:
        return 'USD'


def _ratios(frame: pd.DataFrame, close: pd.Series, rows: List[Dict[str, Any]], index: pd.DatetimeIndex, lag_days: int, splits: Sequence) -> None:
    def col(name: str) -> pd.Series:
        if name in frame:
            return frame[name]
        metric = name[:-4] if name.endswith('_ttm') else name
        return point_in_time(rows, metric, index, lag_days=lag_days, splits=splits)
    def positive(series: pd.Series) -> pd.Series:
        return series.where(series > 0)
    shares, eps, revenue = col('shares_outstanding'), col('eps_diluted_ttm'), col('revenue_ttm')
    frame['close_as_traded'] = close
    frame['market_cap'] = close * shares
    frame['pe_ttm'] = close / positive(eps)
    frame['ps_ttm'] = frame['market_cap'] / positive(revenue)
    frame['pb'] = frame['market_cap'] / positive(col('equity'))
    frame['earnings_yield'] = eps / close
    frame['fcf_yield'] = (col('operating_cash_flow_ttm') - col('capex_ttm')) / frame['market_cap']
    for name, numerator in (('gross_margin', 'gross_profit_ttm'), ('operating_margin', 'operating_income_ttm'), ('net_margin', 'net_income_ttm')):
        frame[name] = col(numerator) / positive(revenue)
    frame['roe'] = col('net_income_ttm') / positive(col('equity'))
    frame['debt_to_equity'] = col('total_liabilities') / positive(col('equity'))
    for name, base in (('revenue_growth_yoy', revenue), ('eps_growth_yoy', eps)):
        year_ago = base.copy()
        year_ago.index = year_ago.index + pd.Timedelta(days=365)
        prior = year_ago.reindex(year_ago.index.union(index)).ffill().reindex(index)
        frame[name] = base / positive(prior) - 1
    frame.replace([np.inf, -np.inf], np.nan, inplace=True)
