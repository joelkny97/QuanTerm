"""Delayed option chains from Cboe (keyless), normalized to one row per contract.

Cboe publishes delayed quotes for every listed contract of an underlying with bid/ask,
volume, open interest, implied volatility and greeks. Contract symbols follow the OCC
format ``ROOT YYMMDD C/P STRIKE×1000``. Indices use Cboe's underscore names (_SPX).
"""
from __future__ import annotations

import json
import re
import urllib.request
from datetime import date
from typing import Any, Callable, Dict, List, Optional

CHAIN_URL = 'https://cdn.cboe.com/api/global/delayed_quotes/options/{symbol}.json'
OCC = re.compile(r'^(?P<root>.+?)(?P<expiry>\d{6})(?P<right>[CP])(?P<strike>\d{8})$')
INDEX_NAMES = {'^SPX': '_SPX', '^GSPC': '_SPX', '^VIX': '_VIX', '^NDX': '_NDX', '^RUT': '_RUT', '^XSP': '_XSP', '^DJX': '_DJX'}


def cboe_symbol(symbol: str) -> str:
    symbol = symbol.strip().upper()
    return INDEX_NAMES.get(symbol, symbol.lstrip('^').replace('.', '/') if symbol.startswith('^') else symbol.replace('.', '/'))


def parse_contract(code: str) -> Optional[Dict[str, Any]]:
    match = OCC.match(code.replace(' ', ''))
    if not match:
        return None
    yy, mm, dd = (int(match['expiry'][i:i + 2]) for i in (0, 2, 4))
    expiry = date(2000 + yy, mm, dd)  # OCC years are 20YY (strptime's %y would map 69–99 to the 1900s)
    return {'expiration': expiry.isoformat(), 'option_type': 'call' if match['right'] == 'C' else 'put', 'strike': int(match['strike']) / 1000}


def _number(value: Any) -> Optional[float]:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result


def _row(symbol: str, parsed: Dict[str, Any], item: Dict[str, Any], underlying: Optional[float]) -> Dict[str, Any]:
    bid, ask = _number(item.get('bid')), _number(item.get('ask'))
    return {
        'contract': item['option'], 'underlying_symbol': symbol.upper(), **parsed,
        'bid': bid, 'ask': ask, 'mid': round((bid + ask) / 2, 4) if bid and ask else None, 'last': _number(item.get('last_trade_price')),
        'volume': _number(item.get('volume')), 'open_interest': _number(item.get('open_interest')),
        'iv': _number(item.get('iv')), 'delta': _number(item.get('delta')), 'gamma': _number(item.get('gamma')),
        'theta': _number(item.get('theta')), 'vega': _number(item.get('vega')), 'theo': _number(item.get('theo')),
        'in_the_money': None if underlying is None else (parsed['strike'] < underlying if parsed['option_type'] == 'call' else parsed['strike'] > underlying),
    }


def fetch_contracts(symbol: str, *, opener: Optional[Callable[..., Any]] = None) -> Dict[str, Any]:
    """Every listed contract of an underlying: {'rows', 'expirations', 'underlying', 'quote_time', 'iv30'}."""
    request = urllib.request.Request(CHAIN_URL.format(symbol=cboe_symbol(symbol)), headers={'User-Agent': 'Mozilla/5.0', 'Accept': 'application/json'})
    with (opener or urllib.request.urlopen)(request, timeout=20) as response:
        payload = json.load(response)
    data = payload.get('data') or {}
    underlying = _number(data.get('current_price'))
    rows = []
    for item in data.get('options') or []:
        parsed = parse_contract(str(item.get('option', '')))
        if parsed:
            rows.append(_row(symbol, parsed, item, underlying))
    if not rows:
        raise ValueError(f'Cboe has no listed options for {symbol.upper()}')
    rows.sort(key=lambda row: (row['expiration'], row['option_type'], row['strike']))
    return {'rows': rows, 'expirations': sorted({row['expiration'] for row in rows}), 'underlying': underlying,
            'quote_time': payload.get('timestamp'), 'iv30': _number(data.get('iv30'))}


def fetch_chain(symbol: str, *, expiration: Optional[str] = None, opener: Optional[Callable[..., Any]] = None) -> Dict[str, Any]:
    """{'rows', 'expirations', 'expiration', 'underlying', 'quote_time'} for one expiration (the nearest by default)."""
    found = fetch_contracts(symbol, opener=opener)
    expirations = found['expirations']
    today = date.today().isoformat()
    if expiration:
        date.fromisoformat(expiration)
        if expiration not in expirations:
            upcoming = [e for e in expirations if e >= today][:5]
            raise ValueError(f'no {symbol.upper()} contracts expire on {expiration}; next expirations: {", ".join(upcoming)}')
        chosen = expiration
    else:
        chosen = next((e for e in expirations if e >= today), expirations[-1])
    return {**found, 'rows': [row for row in found['rows'] if row['expiration'] == chosen], 'expiration': chosen}
