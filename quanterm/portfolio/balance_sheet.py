"""Personal balance sheets: assets and liabilities, net worth, ratios and history.

A sheet holds items in one currency. Assets are valued one of three ways:

- ``manual``: the value entered (a bank balance, a house, a car)
- ``holding``: ``quantity`` × the latest stored market quote for ``symbol`` (falls back to the
  last value entered when no quote is available)
- ``paper_book``: the equity of a QuanTerm paper book, marked to market

Liabilities are balances with an optional APR and monthly payment. Amounts are decimal strings,
like the paper books, so totals never pick up float rounding.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Callable, Dict, List, Optional
from uuid import uuid4

ASSET_CATEGORIES = {
    'cash': ('Cash & equivalents', True), 'investments': ('Taxable investments', True), 'retirement': ('Retirement accounts', False),
    'crypto': ('Crypto', True), 'real_estate': ('Real estate', False), 'vehicles': ('Vehicles', False), 'business': ('Business interests', False),
    'receivables': ('Money owed to you', False), 'other_asset': ('Other assets', False),
}
LIABILITY_CATEGORIES = {
    'mortgage': ('Mortgage', False), 'auto_loan': ('Auto loan', False), 'student_loan': ('Student loan', False), 'credit_card': ('Credit card', True),
    'personal_loan': ('Personal loan', True), 'heloc': ('Home equity line', False), 'taxes_due': ('Taxes due', True), 'other_liability': ('Other liabilities', True),
}  # (label, liquid asset / short-term debt)
VALUATIONS = ('manual', 'holding', 'paper_book')
CURRENCIES = ('USD', 'EUR', 'GBP', 'CAD', 'AUD', 'JPY', 'CHF', 'INR', 'SGD', 'HKD')
ZERO = Decimal(0)

Quote = Dict[str, Any]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def amount(value: Any, field: str, *, allow_none: bool = False, positive: bool = False, limit: Decimal = Decimal('1e13')) -> Optional[str]:
    """A validated decimal string (non-negative, below ``limit``)."""
    if value is None or value == '':
        if allow_none:
            return None
        raise ValueError(f'{field} is required')
    try:
        number = Decimal(str(value).replace(',', '').strip())
    except (InvalidOperation, ValueError):
        raise ValueError(f'{field} must be a number')
    if not number.is_finite() or number < 0 or (positive and number == 0) or number >= limit:
        raise ValueError(f'{field} must be {"greater than" if positive else "at least"} 0 and below {limit:,.0f}')
    return plain(number)


def plain(number: Decimal) -> str:
    """'250', '1250.5', '0.0001' — never exponent notation."""
    text = format(number.normalize(), 'f')
    return text if text not in ('-0',) else '0'


def _text(value: Any, field: str, *, required: bool = False, limit: int = 80) -> Optional[str]:
    if value is None or (isinstance(value, str) and not value.strip()):
        if required:
            raise ValueError(f'{field} is required')
        return None
    if not isinstance(value, str) or len(value.strip()) > limit:
        raise ValueError(f'{field} must be text of at most {limit} characters')
    return value.strip()


def new_sheet(payload: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError('expected an object')
    currency = (payload.get('currency') or 'USD').upper()
    if currency not in CURRENCIES:
        raise ValueError(f'currency must be one of {", ".join(CURRENCIES)}')
    sheet = {'id': uuid4().hex, 'name': _text(payload.get('name'), 'name', required=True), 'currency': currency, 'monthly_income': None, 'monthly_expenses': None,
             'items': [], 'created_at': _now(), 'updated_at': _now()}
    return update_sheet(sheet, {key: value for key, value in payload.items() if key in ('monthly_income', 'monthly_expenses')})


def update_sheet(sheet: Dict[str, Any], payload: Dict[str, Any]) -> Dict[str, Any]:
    """Copy of the sheet with its name, monthly income or monthly expenses changed."""
    if not isinstance(payload, dict) or set(payload) - {'name', 'monthly_income', 'monthly_expenses'}:
        raise ValueError('a sheet has name, monthly_income and monthly_expenses')
    sheet = deepcopy(sheet)
    if 'name' in payload:
        sheet['name'] = _text(payload['name'], 'name', required=True)
    for key in ('monthly_income', 'monthly_expenses'):
        if key in payload:
            sheet[key] = amount(payload[key], key.replace('_', ' '), allow_none=True)
    sheet['updated_at'] = _now()
    return sheet


def clean_item(payload: Dict[str, Any], currency: str, existing: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """A validated asset or liability; ``existing`` is the item being edited (unchanged fields are kept)."""
    if not isinstance(payload, dict):
        raise ValueError('expected an object')
    allowed = {'kind', 'category', 'name', 'institution', 'valuation', 'value', 'symbol', 'quantity', 'cost_basis', 'book_id', 'interest_rate',
               'monthly_payment', 'liquid', 'notes', 'currency'}
    unknown = set(payload) - allowed
    if unknown:
        raise ValueError(f'unknown fields: {", ".join(sorted(unknown))}')
    merged = {**(existing or {}), **payload}
    kind = merged.get('kind')
    if kind not in ('asset', 'liability'):
        raise ValueError('kind must be asset or liability')
    categories = ASSET_CATEGORIES if kind == 'asset' else LIABILITY_CATEGORIES
    if merged.get('category') not in categories:
        raise ValueError(f'{kind} category must be one of {", ".join(categories)}')
    if (merged.get('currency') or currency).upper() != currency:
        raise ValueError(f'items must be in the sheet currency ({currency})')
    valuation = merged.get('valuation') or 'manual'
    if valuation not in VALUATIONS or (kind == 'liability' and valuation != 'manual'):
        raise ValueError('liabilities are entered manually; assets are manual, holding or paper_book')
    item = {'id': (existing or {}).get('id') or uuid4().hex, 'kind': kind, 'category': merged['category'], 'name': _text(merged.get('name'), 'name', required=True),
            'institution': _text(merged.get('institution'), 'institution'), 'valuation': valuation, 'notes': _text(merged.get('notes'), 'notes', limit=400),
            'value': amount(merged.get('value'), 'value', allow_none=valuation != 'manual'), 'symbol': None, 'quantity': None, 'cost_basis': None, 'book_id': None,
            'interest_rate': None, 'monthly_payment': None, 'liquid': bool(merged['liquid']) if merged.get('liquid') is not None else categories[merged['category']][1],
            'updated_at': _now()}
    if valuation == 'holding':
        symbol = merged.get('symbol')
        from quanterm.core.instruments import validate_symbol
        item.update(symbol=validate_symbol(symbol), quantity=amount(merged.get('quantity'), 'quantity', positive=True),
                    cost_basis=amount(merged.get('cost_basis'), 'cost basis', allow_none=True))
    if valuation == 'paper_book':
        book = merged.get('book_id')
        if not isinstance(book, str) or len(book) != 32 or not all(c in '0123456789abcdef' for c in book):
            raise ValueError('book_id must be a paper book id')
        item['book_id'] = book
    if kind == 'liability':
        rate = amount(merged.get('interest_rate'), 'interest rate', allow_none=True, limit=Decimal(100))
        item.update(interest_rate=rate, monthly_payment=amount(merged.get('monthly_payment'), 'monthly payment', allow_none=True))
    return item


def add_item(sheet: Dict[str, Any], payload: Dict[str, Any]) -> Dict[str, Any]:
    sheet = deepcopy(sheet)
    if len(sheet['items']) >= 500:
        raise ValueError('a sheet holds at most 500 items')
    sheet['items'].append(clean_item(payload, sheet['currency']))
    sheet['updated_at'] = _now()
    return sheet


def edit_item(sheet: Dict[str, Any], item_id: str, payload: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Copy of the sheet with one item changed, or removed when ``payload`` is None. KeyError when the item does not exist."""
    sheet = deepcopy(sheet)
    index = next((i for i, item in enumerate(sheet['items']) if item['id'] == item_id), None)
    if index is None:
        raise KeyError(item_id)
    if payload is None:
        sheet['items'].pop(index)
    else:
        if 'kind' in payload and payload['kind'] != sheet['items'][index]['kind']:
            raise ValueError('an asset cannot become a liability; delete it and add a new item')
        sheet['items'][index] = clean_item(payload, sheet['currency'], sheet['items'][index])
    sheet['updated_at'] = _now()
    return sheet


def _ratio(top: Decimal, bottom: Decimal, digits: int = 4) -> Optional[float]:
    return round(float(top / bottom), digits) if bottom > 0 else None


def value_sheet(sheet: Dict[str, Any], latest: Callable[[str], Optional[Quote]], book: Callable[[str], Optional[Dict[str, Any]]]) -> Dict[str, Any]:
    """The sheet with every item valued, totals by category, net worth and ratios.

    ``latest(symbol)`` returns the newest stored quote; ``book(id)`` returns a paper book valued at market marks (or None).
    """
    valued, notes = [], []
    for raw in sheet['items']:
        item = dict(raw)
        value, source, as_of = Decimal(raw['value']) if raw.get('value') is not None else None, 'manual', raw.get('updated_at')
        if raw['valuation'] == 'holding':
            quote = latest(raw['symbol'])
            price = quote.get('price') if quote else None
            if isinstance(price, (int, float)) and price > 0:
                value, source, as_of = Decimal(raw['quantity']) * Decimal(str(price)), 'market', quote.get('timestamp') or quote.get('time') or as_of
                item['price'] = plain(Decimal(str(price)))
            elif value is not None:
                source = 'last_entered'
                notes.append(f"{raw['name']}: no market quote for {raw['symbol']}; using the last value entered")
            else:
                notes.append(f"{raw['name']}: no market quote for {raw['symbol']} yet; valued at 0 until one is stored")
            if raw.get('cost_basis') and value is not None:
                item['unrealized_gain'] = plain(value - Decimal(raw['cost_basis']))
        elif raw['valuation'] == 'paper_book':
            found = book(raw['book_id'])
            if found is not None:
                value, source, as_of = Decimal(found['equity']), 'paper_book', found.get('updated_at') or as_of
                item['book_name'] = found['name']
            else:
                notes.append(f"{raw['name']}: the linked paper book no longer exists")
        item.update(current_value=plain(value if value is not None else ZERO), value_source=source, value_as_of=as_of)
        valued.append(item)

    def total(kind: str, test: Callable[[Dict[str, Any]], bool] = lambda item: True) -> Decimal:
        return sum((Decimal(item['current_value']) for item in valued if item['kind'] == kind and test(item)), ZERO)

    assets, liabilities = total('asset'), total('liability')
    liquid = total('asset', lambda item: item['liquid'])
    short_term = total('liability', lambda item: item['liquid'])
    invested = total('asset', lambda item: item['category'] in ('investments', 'retirement', 'crypto', 'business'))
    by_category = {kind: {category: plain(total(kind, lambda item, c=category: item['category'] == c)) for category in categories
                          if any(item['kind'] == kind and item['category'] == category for item in valued)}
                   for kind, categories in (('asset', ASSET_CATEGORIES), ('liability', LIABILITY_CATEGORIES))}
    debts = [item for item in valued if item['kind'] == 'liability']
    rated = [(Decimal(item['current_value']), Decimal(item['interest_rate'])) for item in debts if item.get('interest_rate') is not None]
    rated_balance = sum((balance for balance, _ in rated), ZERO)
    payments = sum((Decimal(item['monthly_payment']) for item in debts if item.get('monthly_payment')), ZERO)
    income = Decimal(sheet['monthly_income']) if sheet.get('monthly_income') else None
    expenses = Decimal(sheet['monthly_expenses']) if sheet.get('monthly_expenses') else None
    ratios = {
        'debt_to_assets': _ratio(liabilities, assets),
        'net_worth_to_assets': _ratio(assets - liabilities, assets),
        'liquidity_ratio': _ratio(liquid, short_term, 2),
        'emergency_fund_months': _ratio(liquid, expenses, 1) if expenses else None,
        'debt_to_income': _ratio(payments, income) if income else None,
        'savings_rate': _ratio(income - expenses, income) if income and expenses is not None else None,
        'invested_share': _ratio(invested, assets),
        'weighted_apr': round(float(sum((b * r for b, r in rated), ZERO) / rated_balance), 3) if rated_balance > 0 else None,
    }
    annual_interest = sum((balance * rate / 100 for balance, rate in rated), ZERO)
    allocation = sorted(({'category': category, 'label': ASSET_CATEGORIES[category][0], 'value': value,
                          'share': _ratio(Decimal(value), assets)} for category, value in by_category['asset'].items()), key=lambda row: -Decimal(row['value']))
    return {**{key: sheet[key] for key in ('id', 'name', 'currency', 'monthly_income', 'monthly_expenses', 'created_at', 'updated_at')},
            'items': valued, 'as_of': _now(),
            'totals': {'assets': plain(assets), 'liabilities': plain(liabilities), 'net_worth': plain(assets - liabilities), 'liquid_assets': plain(liquid),
                       'short_term_liabilities': plain(short_term), 'invested_assets': plain(invested), 'monthly_debt_payments': plain(payments),
                       'annual_interest': format(annual_interest.quantize(Decimal('0.01')), 'f')},
            'by_category': by_category, 'allocation': allocation, 'ratios': ratios, 'notes': notes}


def snapshot(valued: Dict[str, Any]) -> Dict[str, Any]:
    """The figures kept in the net-worth history (one per day)."""
    return {'date': valued['as_of'][:10], 'recorded_at': valued['as_of'], **{key: valued['totals'][key] for key in ('assets', 'liabilities', 'net_worth', 'liquid_assets', 'invested_assets')},
            'by_category': valued['by_category']}


def catalog() -> Dict[str, Any]:
    return {'assets': [{'key': key, 'label': label, 'liquid': liquid} for key, (label, liquid) in ASSET_CATEGORIES.items()],
            'liabilities': [{'key': key, 'label': label, 'short_term': short} for key, (label, short) in LIABILITY_CATEGORIES.items()],
            'valuations': list(VALUATIONS), 'currencies': list(CURRENCIES)}
