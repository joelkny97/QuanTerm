"""Instrument identifiers and metadata for the curated market universe.

Provider symbols follow Yahoo conventions: `^GSPC` (index), `EURUSD=X` (FX),
`ES=F` (futures), `BTC-USD` (crypto), `7203.T` / `000001.SS` (listed abroad).
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, Optional

import yaml

_SYMBOL = re.compile(r'\^?[A-Z0-9][A-Z0-9.\-]{0,19}(=[XF])?')
UNIVERSE_PATH = Path(__file__).resolve().parents[2] / 'configs' / 'markets.yaml'


def validate_symbol(value: Any) -> str:
    """Normalize a provider symbol. Only letters, digits and `. - ^ =` are accepted."""
    if not isinstance(value, str):
        raise ValueError('provide a valid market symbol')
    symbol = value.strip().upper()
    if not _SYMBOL.fullmatch(symbol):
        raise ValueError('provide a valid market symbol (for example AAPL, ^GSPC, EURUSD=X, ES=F, BTC-USD)')
    return symbol


@dataclass(frozen=True)
class Instrument:
    symbol: str
    name: str
    asset_class: str
    exchange: str
    currency: str
    region: str
    timezone: str

    def to_dict(self) -> Dict[str, str]:
        return asdict(self)


@lru_cache(maxsize=4)
def _load(path: str) -> Dict[str, Any]:
    with open(path, encoding='utf-8') as handle:
        return yaml.safe_load(handle)


def universe(path: Optional[Path] = None) -> Dict[str, Any]:
    return _load(str(path or UNIVERSE_PATH))


def exchanges(path: Optional[Path] = None) -> Dict[str, Dict[str, Any]]:
    return universe(path)['exchanges']


def group_instruments(group: str, path: Optional[Path] = None) -> list[Instrument]:
    data = universe(path)
    if group not in data['groups']:
        raise ValueError(f"unknown market group; choose one of {', '.join(data['groups'])}")
    venues = data['exchanges']
    return [_instrument(item, venues) for item in data['groups'][group]['instruments']]


def _instrument(item: Dict[str, Any], venues: Dict[str, Dict[str, Any]]) -> Instrument:
    venue = venues[item['exchange']]
    return Instrument(symbol=item['symbol'], name=item['name'], asset_class=item['asset_class'], exchange=item['exchange'],
                      currency=item.get('currency', venue.get('currency', 'USD')), region=item.get('region', venue['region']), timezone=venue['timezone'])


# Listing suffixes for symbols outside the curated universe.
_SUFFIX_VENUES = {'.L': 'LSE', '.DE': 'XETRA', '.PA': 'EPA', '.MI': 'MIL', '.MC': 'BME', '.SW': 'SIX', '.T': 'TSE', '.HK': 'HKEX',
                  '.SS': 'SSE', '.SZ': 'SSE', '.KS': 'KRX', '.AX': 'ASX', '.NS': 'NSE', '.BO': 'NSE', '.TW': 'TWSE', '.TO': 'TSX', '.SA': 'B3', '.MX': 'BMV'}


def lookup(symbol: str, path: Optional[Path] = None) -> Instrument:
    """Metadata for a curated symbol, or a best-effort guess from its form."""
    symbol = validate_symbol(symbol)
    data = universe(path)
    venues = data['exchanges']
    for group in data['groups'].values():
        for item in group['instruments']:
            if item['symbol'] == symbol:
                return _instrument(item, venues)
    if symbol.endswith('=X'):
        venue, asset_class = 'FX', 'fx'
    elif symbol.endswith('=F'):
        venue, asset_class = 'CME', 'future'
    elif re.fullmatch(r'[A-Z0-9]+-(USD|USDT|EUR)', symbol):
        venue, asset_class = 'CRYPTO', 'crypto'
    else:
        venue = next((code for suffix, code in _SUFFIX_VENUES.items() if symbol.endswith(suffix)), 'NYSE')
        asset_class = 'index' if symbol.startswith('^') else 'equity'
    info = venues[venue]
    return Instrument(symbol=symbol, name=symbol, asset_class=asset_class, exchange=venue, currency=info.get('currency', 'USD'), region=info['region'], timezone=info['timezone'])
