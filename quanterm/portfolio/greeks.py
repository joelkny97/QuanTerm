"""Dollar greeks of paper-book positions: stocks, ETFs, crypto and listed options.

All figures are in dollars for the whole position:
- ``dollar_delta``: delta × underlying price × size, the stock-equivalent exposure (a stock's market value)
- ``gamma_1pct``: change in dollar delta for a 1% move in the underlying (gamma × S² × 1% × size)
- ``vega``: value change per 1 implied-volatility point; ``theta``: value change per calendar day
Options are priced with Black–Scholes using the volatility implied by the position's own
mark and the underlying's latest quote, so no outside option data is needed.
"""
from __future__ import annotations

from datetime import date, datetime, time, timezone
from decimal import Decimal
from typing import Any, Callable, Dict, Iterable, List, Optional
from zoneinfo import ZoneInfo

from quanterm.options.greeks import bsm, implied_vol

EXPIRY_CLOSE = time(16, 0)
NEW_YORK = ZoneInfo('America/New_York')
ZERO = {'dollar_delta': 0.0, 'gamma_1pct': 0.0, 'vega': 0.0, 'theta': 0.0}


def _years_to(expiry: str, now: datetime) -> float:
    close = datetime.combine(date.fromisoformat(expiry), EXPIRY_CLOSE, NEW_YORK)
    return max((close - now).total_seconds(), 0.0) / (365 * 86400)


def position_greeks(item: Dict[str, Any], *, underlying_price: Optional[float], now: Optional[datetime] = None, rate: float = 0.04) -> Dict[str, Any]:
    """Greeks for one position; ``status`` explains when they could not be computed."""
    quantity, multiplier = float(Decimal(item['quantity'])), float(Decimal(item.get('multiplier') or '1'))
    size = quantity * multiplier
    mark = float(item['mark']) if item.get('mark') is not None else None
    if item['kind'] != 'option':
        if mark is None:
            return {**ZERO, 'underlying': item['symbol'], 'delta_units': size, 'status': 'no mark'}
        return {**ZERO, 'dollar_delta': size * mark, 'underlying': item['symbol'], 'delta_units': size, 'iv': None, 'status': 'ok'}
    underlying = item.get('underlying')
    spot = underlying_price
    base = {**ZERO, 'underlying': underlying, 'delta_units': 0.0, 'iv': None}
    if not spot or spot <= 0:
        return {**base, 'status': f'no quote for {underlying}'}
    strike, right = float(item['strike']), item['right']
    years = _years_to(item['expiry'], now or datetime.now(timezone.utc))
    if years <= 0:
        greeks = bsm(spot, strike, 0, 0, right=right)
        return {**base, 'dollar_delta': greeks['delta'] * spot * size, 'delta_units': greeks['delta'] * size, 'status': 'expired'}
    vol = implied_vol(mark, spot, strike, years, rate=rate, right=right) if mark else None
    if vol is None:
        return {**base, 'status': 'mark outside model bounds' if mark else 'no option mark'}
    greeks = bsm(spot, strike, years, vol, rate=rate, right=right)
    return {'underlying': underlying, 'iv': vol, 'delta_units': greeks['delta'] * size, 'dollar_delta': greeks['delta'] * spot * size,
            'gamma_1pct': greeks['gamma'] * spot * spot * 0.01 * size, 'vega': greeks['vega'] * size, 'theta': greeks['theta'] * size, 'status': 'ok'}


def summarize_greeks(positions: Iterable[Dict[str, Any]], latest: Callable[[str], Optional[Dict[str, Any]]], *, now: Optional[datetime] = None) -> Dict[str, Any]:
    """Attach greeks to each position and total them overall and by underlying."""
    totals = dict(ZERO)
    by_underlying: Dict[str, Dict[str, float]] = {}
    prices: Dict[str, Optional[float]] = {}
    out: List[Dict[str, Any]] = []
    held = list(positions)
    # Stocks held in any book also price the options written on them.
    for item in held:
        if item['kind'] != 'option' and item.get('mark') is not None:
            prices.setdefault(item['symbol'], float(item['mark']))
    for item in held:
        price = None
        if item['kind'] == 'option':
            symbol = item.get('underlying')
            if symbol not in prices:
                quote = latest(symbol) if symbol else None
                prices[symbol] = float(quote['price']) if quote and isinstance(quote.get('price'), (int, float)) and quote['price'] > 0 else None
            price = prices.get(symbol)
        greeks = position_greeks(item, underlying_price=price, now=now)
        out.append({**item, 'greeks': greeks})
        group = by_underlying.setdefault(greeks['underlying'] or item['symbol'], {**ZERO, 'delta_units': 0.0})
        for key in (*ZERO, 'delta_units'):
            group[key] += greeks[key]
            if key in totals:
                totals[key] += greeks[key]
    return {'positions': out, 'totals': totals,
            'by_underlying': [{'underlying': key, **value} for key, value in sorted(by_underlying.items(), key=lambda pair: -abs(pair[1]['dollar_delta']))]}
