"""Compact price and fundamentals summaries for the assistant: what its tools return and what goes into its context.

Plain functions over QuanTerm's services (injectable for tests), returning small JSON-ready dicts: a model reads
"P/E 39.9, revenue +14% y/y" far better than a raw statement table, and the output must fit a tool-result budget.
"""
from __future__ import annotations

import math
from datetime import date, timedelta
from typing import Any, Dict, List, Optional, Sequence

import numpy as np
import pandas as pd

from quanterm.core.instruments import validate_symbol

TRADING_DAYS = 252
MAX_POINTS = 60
VALUATION = ('market_cap', 'pe_ttm', 'ps_ttm', 'pb', 'earnings_yield', 'fcf_yield', 'gross_margin', 'operating_margin', 'net_margin',
             'roe', 'debt_to_equity', 'revenue_growth_yoy', 'eps_growth_yoy', 'revenue_ttm', 'net_income_ttm', 'eps_diluted_ttm', 'cash', 'long_term_debt')
PERIODS = {'1m': 31, '3m': 92, '6m': 183, '1y': 366, '2y': 731, '5y': 1827, '10y': 3653}


def _num(value: Any, digits: int = 4) -> Optional[float]:
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return round(value, digits) if math.isfinite(value) else None


def short(value: Any) -> Any:
    """109417000000 → '109.42B'; small numbers are rounded; non-numbers pass through."""
    number = _num(value, 6)
    if number is None:
        return value
    for size, suffix in ((1e12, 'T'), (1e9, 'B'), (1e6, 'M')):
        if abs(number) >= size:
            return f'{number / size:.2f}{suffix}'
    return round(number, 4)


def _history(history: Any = None) -> Any:
    if history is None:
        from quanterm.feeds.history import HistoryService
        history = HistoryService()
    return history


def _fundamentals(fundamentals: Any = None) -> Any:
    if fundamentals is None:
        from quanterm.fundamentals import FundamentalsService
        fundamentals = FundamentalsService()
    return fundamentals


def _rows(history: Any, symbol: str, start: str, end: str) -> List[Dict[str, Any]]:
    rows = history.fetch(symbol, start, end)['rows']
    if not rows:
        raise ValueError(f'no price history for {symbol} between {start} and {end}')
    return rows


def _frame(rows: List[Dict[str, Any]]) -> pd.DataFrame:
    from quanterm.feeds.adjustments import session_of
    frame = pd.DataFrame(rows)
    frame.index = pd.DatetimeIndex([pd.Timestamp(session_of(row)) for row in rows])  # the exchange session, not the UTC timestamp's date
    close = frame['adjusted_close'] if 'adjusted_close' in frame and frame['adjusted_close'].notna().all() else frame['close']
    return pd.DataFrame({'close': close.astype(float).to_numpy(), 'raw_close': frame['close'].astype(float).to_numpy(),
                         'volume': pd.to_numeric(frame.get('volume'), errors='coerce').to_numpy() if 'volume' in frame else np.nan,
                         'high': frame['high'].astype(float).to_numpy(), 'low': frame['low'].astype(float).to_numpy()}, index=frame.index)


def _price(value: Any) -> Optional[float]:
    """Prices keep 4 decimals below 10 (FX like 1.1204), 2 above."""
    number = _num(value, 6)
    return None if number is None else round(number, 4 if abs(number) < 10 else 2)


def _return(close: pd.Series, days: int) -> Optional[float]:
    since = close.index[-1] - pd.Timedelta(days=days)
    earlier = close[close.index <= since]
    return _num(close.iloc[-1] / earlier.iloc[-1] - 1) if len(earlier) else None


def price_summary(symbol: str, *, start: Optional[str] = None, end: Optional[str] = None, period: str = '1y', history: Any = None) -> Dict[str, Any]:
    """Latest bar, trailing returns, volatility, drawdown, 52-week range and a downsampled close series over the window."""
    symbol = validate_symbol(symbol)
    history = _history(history)
    end = end or date.today().isoformat()
    if period not in PERIODS and not start:
        raise ValueError(f'period must be one of {", ".join(PERIODS)}')
    start = start or (date.fromisoformat(end) - timedelta(days=PERIODS[period])).isoformat()
    # Always load at least a year so 52-week and 1-year figures exist for short windows.
    load_from = min(start, (date.fromisoformat(end) - timedelta(days=372)).isoformat())
    frame = _frame(_rows(history, symbol, load_from, end))
    window = frame[frame.index >= pd.Timestamp(start)]
    if window.empty:
        raise ValueError(f'no {symbol} sessions between {start} and {end}')
    close, last = frame['close'], frame.iloc[-1]
    returns = close.pct_change().dropna()
    year = frame[frame.index > frame.index[-1] - pd.Timedelta(days=365)]
    ytd = close[close.index.year == close.index[-1].year]
    prior_year = close[close.index.year < close.index[-1].year]
    wclose = window['close']
    drawdown = (wclose / wclose.cummax() - 1).min()
    step = max(1, math.ceil(len(wclose) / MAX_POINTS))
    sampled = wclose.iloc[::-1][::step].iloc[::-1]  # keep the latest close
    return {
        'symbol': symbol, 'as_of': frame.index[-1].strftime('%Y-%m-%d'), 'last_close': _price(last['raw_close']), 'currency_note': 'prices may be delayed; daily bars',
        'change_1d': _num(close.iloc[-1] / close.iloc[-2] - 1) if len(close) > 1 else None,
        'returns': {'1w': _return(close, 7), '1m': _return(close, 30), '3m': _return(close, 91), '6m': _return(close, 182), '1y': _return(close, 365),
                    'ytd': _num(close.iloc[-1] / prior_year.iloc[-1] - 1) if len(prior_year) and len(ytd) else None},
        'high_52w': _price(year['high'].max()), 'low_52w': _price(year['low'].min()),
        'off_52w_high': _num(last['raw_close'] / year['high'].max() - 1) if len(year) else None,
        'volatility_20d': _num(returns.tail(20).std() * math.sqrt(TRADING_DAYS)) if len(returns) >= 20 else None,
        'volatility_1y': _num(returns.tail(TRADING_DAYS).std() * math.sqrt(TRADING_DAYS)) if len(returns) >= 60 else None,
        'avg_volume_20d': short(frame['volume'].tail(20).mean()) if frame['volume'].tail(20).fillna(0).sum() > 0 else None,  # FX has no volume
        'window': {'start': window.index[0].strftime('%Y-%m-%d'), 'end': window.index[-1].strftime('%Y-%m-%d'), 'sessions': int(len(window)),
                   'return': _num(wclose.iloc[-1] / wclose.iloc[0] - 1), 'max_drawdown': _num(drawdown),
                   'high': _price(window['high'].max()), 'low': _price(window['low'].min())},
        'closes': {'every_n_sessions': step, 'adjusted': True, 'points': [[day.strftime('%Y-%m-%d'), _price(value)] for day, value in sampled.items()]},
    }


def fundamentals_table(symbol: str, *, period: str = 'Q', periods: int = 4, metrics: Optional[Sequence[str]] = None, fundamentals: Any = None) -> Dict[str, Any]:
    """Reported line items for the latest periods, newest first; values QuanTerm derived (not read from a filing) are listed."""
    symbol = validate_symbol(symbol)
    fundamentals = _fundamentals(fundamentals)
    period = (period or 'Q').upper()
    periods = max(1, min(int(periods or 4), 12))
    table = fundamentals.statements(symbol, period=period, limit=periods)
    catalog = {item['key']: item for item in table.get('catalog') or []}
    wanted = list(metrics or [key for key in catalog if key in table['metrics']])
    unknown = [key for key in wanted if key not in catalog]
    if unknown:
        raise ValueError(f'unknown metrics {", ".join(unknown)}; choose from {", ".join(catalog)}')
    rows, derived = {}, []
    for key in wanted:
        values = table['metrics'].get(key) or []
        if not any(value is not None for value in values):
            continue
        label = catalog[key]['label'] + ('' if catalog[key]['unit'] in ('USD', table.get('currency')) else f" ({catalog[key]['unit']})")
        rows[label] = [short(value) for value in values]
        if any((table.get('derived') or {}).get(key) or []):
            derived.append(catalog[key]['label'])
    return {'symbol': table.get('symbol'), 'name': table.get('name'), 'source': table.get('source'), 'currency': table.get('currency'),
            'period': 'quarterly' if period == 'Q' else 'annual', 'periods': table['labels'], 'period_ends': table['ends'], 'filed': table['filed'],
            'metrics': rows, 'derived_not_reported': derived, 'notes': table.get('notes') or []}


def valuation(symbol: str, *, history: Any = None, fundamentals: Any = None) -> Dict[str, Any]:
    """Point-in-time valuation and quality ratios at the latest close (fundamentals as they were known, as-traded price)."""
    symbol = validate_symbol(symbol)
    history, fundamentals = _history(history), _fundamentals(fundamentals)
    end = date.today()
    # A year of sessions: year-over-year growth compares against the same point a year earlier.
    rows = _rows(history, symbol, (end - timedelta(days=400)).isoformat(), end.isoformat())
    from quanterm.feeds.adjustments import session_of
    index = pd.DatetimeIndex([pd.Timestamp(session_of(row)) for row in rows])
    frame = fundamentals.daily(symbol, index, price_rows=rows)
    latest = frame.iloc[-1]
    ratios = {key: (short(latest[key]) if key in ('market_cap', 'revenue_ttm', 'net_income_ttm', 'cash', 'long_term_debt') else _num(latest[key]))
              for key in VALUATION if key in frame.columns and _num(latest[key]) is not None}
    return {'symbol': symbol, 'name': frame.attrs.get('name'), 'as_of': index[-1].strftime('%Y-%m-%d'), 'price': _price(rows[-1]['close']),
            'source': frame.attrs.get('source'), 'currency_mismatch': bool(frame.attrs.get('currency_mismatch')), 'ratios': ratios,
            'definitions': 'ttm = trailing twelve months; yields and margins are fractions (0.25 = 25%); growth is year over year'}


def quote(symbol: str, *, hub: Any = None) -> Dict[str, Any]:
    symbol = validate_symbol(symbol)
    if hub is None:
        from quanterm.feeds.workspace import ResearchDataHub
        hub = ResearchDataHub()
    found = hub.quote({'symbol': symbol, 'source': 'yahoo_quotes'})
    return {key: value for key, value in found.items() if not isinstance(value, (dict, list))}


def compare(symbols: Sequence[str], *, history: Any = None, fundamentals: Any = None) -> Dict[str, Any]:
    """Returns, volatility and key ratios for 2–6 tickers side by side; a failure on one ticker is reported, not fatal."""
    clean = list(dict.fromkeys(validate_symbol(symbol) for symbol in symbols or []))
    if not 2 <= len(clean) <= 6:
        raise ValueError('compare 2–6 tickers')
    history, fundamentals = _history(history), _fundamentals(fundamentals)
    out: Dict[str, Any] = {}
    for symbol in clean:
        row: Dict[str, Any] = {}
        try:
            prices = price_summary(symbol, period='1y', history=history)
            row.update(last_close=prices['last_close'], as_of=prices['as_of'], **{f'return_{k}': v for k, v in prices['returns'].items() if k in ('1m', '3m', 'ytd', '1y')},
                       volatility_1y=prices['volatility_1y'], max_drawdown_1y=prices['window']['max_drawdown'])
        except Exception as exc:
            row['prices_error'] = str(exc)[:160]
        try:
            ratios = valuation(symbol, history=history, fundamentals=fundamentals)['ratios']
            row.update({key: ratios.get(key) for key in ('market_cap', 'pe_ttm', 'ps_ttm', 'net_margin', 'revenue_growth_yoy', 'debt_to_equity')})
        except Exception as exc:
            row['fundamentals_error'] = str(exc)[:160]
        out[symbol] = row
    return {'symbols': clean, 'comparison': out}


def snapshot(symbol: str, *, history: Any = None, fundamentals: Any = None) -> str:
    """A few lines on a ticker for the assistant's context; empty when nothing could be loaded."""
    signed = lambda value: '—' if value is None else f'{value * 100:+.1f}%'
    plain = lambda value: f'{value * 100:.1f}%'
    lines = []
    try:
        prices = price_summary(symbol, period='1y', history=history)
        r = prices['returns']
        volatility = f"; 1y volatility {plain(prices['volatility_1y'])}" if prices['volatility_1y'] is not None else ''
        lines.append(f"{prices['symbol']} last close {prices['last_close']} on {prices['as_of']} (1d {signed(prices['change_1d'])}, 1m {signed(r['1m'])}, "
                     f"YTD {signed(r['ytd'])}, 1y {signed(r['1y'])}); 52-week range {prices['low_52w']}–{prices['high_52w']}{volatility}.")
    except Exception:
        pass
    try:
        ratios = valuation(symbol, history=history, fundamentals=fundamentals)['ratios']
        formats = (('market_cap', 'market cap', str), ('pe_ttm', 'P/E', lambda v: f'{v:.1f}'), ('ps_ttm', 'P/S', lambda v: f'{v:.1f}'),
                   ('net_margin', 'net margin', plain), ('revenue_growth_yoy', 'revenue growth y/y', signed), ('eps_growth_yoy', 'EPS growth y/y', signed),
                   ('debt_to_equity', 'debt/equity', lambda v: f'{v:.2f}'))
        parts = [f'{label} {fmt(ratios[key])}' for key, label, fmt in formats if ratios.get(key) is not None]
        if parts:
            lines.append('Valuation (trailing twelve months): ' + ', '.join(parts) + '.')
    except Exception:
        pass
    return ' '.join(lines)
