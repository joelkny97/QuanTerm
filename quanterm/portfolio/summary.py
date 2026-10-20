"""Read-only portfolio valuation across paper books with market auto-marks.

Book marks are manual or last-fill prices. When a stored market quote is newer
than an instrument's mark, the summary values the position at the quote instead
(`mark_source = "market"`). Books themselves are not modified here.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Callable, Dict, Iterable, Optional

from .multi import value_book

Quote = Dict[str, Any]
MARKET_KINDS = ('stock', 'etf', 'crypto')


def _time(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    try:
        stamp = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    except ValueError:
        return None
    return stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)


def mark_book(book: Dict[str, Any], latest: Callable[[str], Optional[Quote]]) -> Dict[str, Any]:
    """Copy of `book` with fresher market quotes applied as marks, then valued."""
    marked = deepcopy(book)
    for item in marked['instruments']:
        item['mark_source'] = 'book' if item.get('mark') is not None else None
        item['day_change_percent'] = None
        if item['kind'] not in MARKET_KINDS:
            continue
        quote = latest(item['symbol'])
        if not quote or not isinstance(quote.get('price'), (int, float)) or quote['price'] <= 0:
            continue
        quote_time, mark_time = _time(quote.get('timestamp')), _time(item.get('mark_time'))
        item['day_change_percent'] = quote.get('change_percent')
        if item.get('mark') is None or (quote_time and (mark_time is None or quote_time > mark_time)):
            item.update(mark=str(quote['price']), mark_time=quote_time.isoformat() if quote_time else item.get('mark_time'), mark_source='market')
    return value_book(marked)


def _day_pnl(item: Dict[str, Any]) -> Decimal:
    change = item.get('day_change_percent')
    if item.get('mark_source') != 'market' or not isinstance(change, (int, float)) or change <= -100:
        return Decimal(0)
    value = Decimal(item['market_value'])
    return value * Decimal(str(change)) / (Decimal(100) + Decimal(str(change)))


def summarize(books: Iterable[Dict[str, Any]], latest: Callable[[str], Optional[Quote]]) -> Dict[str, Any]:
    totals = {key: Decimal(0) for key in ('cash', 'market_value', 'equity', 'unrealized_pnl', 'realized_pnl', 'day_pnl')}
    exposure: Dict[str, Decimal] = {}
    rows, positions = [], []
    for raw in books:
        book = mark_book(raw, latest)
        day = sum((_day_pnl(item) for item in book['instruments']), Decimal(0))
        for key in ('cash', 'market_value', 'equity', 'unrealized_pnl', 'realized_pnl'):
            totals[key] += Decimal(book[key])
        totals['day_pnl'] += day
        held = [item for item in book['instruments'] if Decimal(item['quantity']) != 0]
        rows.append({'id': book['id'], 'name': book['name'], 'cash': book['cash'], 'equity': book['equity'], 'unrealized_pnl': book['unrealized_pnl'],
                     'day_pnl': str(day), 'positions': len(held), 'updated_at': book.get('updated_at')})
        for item in held:
            exposure[item['kind']] = exposure.get(item['kind'], Decimal(0)) + abs(Decimal(item['market_value']))
            positions.append({'book_id': book['id'], 'book': book['name'], **{key: item.get(key) for key in (
                'id', 'symbol', 'kind', 'quantity', 'multiplier', 'average_cost', 'mark', 'mark_time', 'mark_source', 'market_value', 'unrealized_pnl', 'day_change_percent',
                'underlying', 'right', 'expiry', 'strike') if key in item or key not in ('underlying', 'right', 'expiry', 'strike')}})
    gross = sum(exposure.values(), Decimal(0))
    positions.sort(key=lambda row: abs(Decimal(row['market_value'])), reverse=True)
    from .greeks import summarize_greeks
    greeks = summarize_greeks(positions, latest)
    positions = greeks['positions']
    return {
        'as_of': datetime.now(timezone.utc).isoformat(),
        'totals': {key: str(value) for key, value in totals.items()},
        'books': rows,
        'positions': positions,
        'greeks': {'totals': greeks['totals'], 'by_underlying': greeks['by_underlying']},
        'exposure': [{'asset_class': kind, 'market_value': str(value), 'weight': float(value / gross) if gross else 0.0}
                     for kind, value in sorted(exposure.items(), key=lambda pair: -pair[1])],
        'assumptions': ['Market marks use the newest stored stream or watchlist quote when it is newer than the book mark.',
                        'Option contracts keep their book marks; their greeks use Black–Scholes with the volatility implied by that mark and the underlying\'s latest quote (4% rate).',
                        'Greeks are in dollars: delta as stock-equivalent exposure, gamma per 1% underlying move, vega per volatility point, theta per day.',
                        'Day P&L uses the quote change versus the previous close and covers market-marked positions only.'],
    }
