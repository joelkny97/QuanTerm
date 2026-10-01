"""Multi-instrument paper books. No broker routing, margin or short sales."""
from copy import deepcopy
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from uuid import uuid4


def number(value, name, *, positive=False):
    if isinstance(value, bool):
        raise ValueError(f'{name} must be numeric')
    try:
        result = Decimal(str(value))
    except (InvalidOperation, TypeError):
        raise ValueError(f'{name} must be numeric')
    if not result.is_finite() or result < 0 or (positive and result == 0) or result > Decimal('1e15'):
        raise ValueError(f'{name} must be finite and {"positive" if positive else "nonnegative"}')
    return result


def now():
    return datetime.now(timezone.utc).isoformat()


def new_book(name, cash):
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 80:
        raise ValueError('name must contain 1–80 characters')
    return {'id': uuid4().hex, 'name': name.strip(), 'currency': 'USD', 'initial_cash': str(number(cash, 'cash', positive=True)),
            'cash': str(number(cash, 'cash', positive=True)), 'instruments': [], 'orders': [], 'fills': [],
            'realized_pnl': '0', 'created_at': now(), 'updated_at': now(), 'kind': 'multi_instrument_paper'}


def apply_action(original, action, payload):
    """Copy-on-write accounting; caller commits the returned book atomically."""
    if not isinstance(payload, dict):
        raise ValueError('expected an object')
    book = deepcopy(original)
    if action == 'instruments':
        kind, symbol = payload.get('kind'), payload.get('symbol')
        if kind not in ('stock', 'etf', 'crypto', 'option') or not isinstance(symbol, str) or not 1 <= len(symbol.strip()) <= 40:
            raise ValueError('choose stock, etf, crypto or option and a symbol of 1–40 characters')
        if len(book['instruments']) >= 100:
            raise ValueError('book supports up to 100 instruments')
        instrument = {'id': uuid4().hex, 'symbol': symbol.strip().upper(), 'kind': kind, 'currency': 'USD',
                      'quantity': '0', 'average_cost': '0', 'mark': None, 'mark_time': None, 'multiplier': '1'}
        if kind == 'option':
            underlying = payload.get('underlying')
            if not isinstance(underlying, str) or not underlying.strip() or len(underlying) > 20 or payload.get('right') not in ('call', 'put'):
                raise ValueError('options require underlying, call/put, expiry, strike and multiplier')
            try:
                expiry = date.fromisoformat(payload.get('expiry', ''))
            except (TypeError, ValueError):
                raise ValueError('option expiry must be YYYY-MM-DD')
            instrument.update(underlying=underlying.strip().upper(), right=payload['right'], expiry=expiry.isoformat(),
                              strike=str(number(payload.get('strike'), 'strike', positive=True)),
                              multiplier=str(number(payload.get('multiplier', 100), 'multiplier', positive=True)))
        identity = lambda x: (x['kind'], x['symbol'], x.get('underlying'), x.get('right'), x.get('expiry'), Decimal(x['strike']) if 'strike' in x else None, Decimal(x['multiplier']))
        if any(identity(i) == identity(instrument) for i in book['instruments']):
            raise ValueError('instrument already exists in this book')
        book['instruments'].append(instrument)
    elif action in ('orders', 'marks'):
        instrument = next((i for i in book['instruments'] if i['id'] == payload.get('instrument_id')), None)
        if instrument is None:
            raise ValueError('instrument not found')
        if action == 'marks':
            instrument.update(mark=str(number(payload.get('price'), 'mark', positive=True)), mark_time=now())
        else:
            if len(book['orders']) >= 2000:
                raise ValueError('book supports up to 2000 orders')
            side, kind = payload.get('side'), payload.get('type')
            qty = number(payload.get('quantity'), 'quantity', positive=True)
            if instrument['kind'] != 'crypto' and qty != qty.to_integral_value():
                raise ValueError('stocks, ETFs and options require whole shares/contracts')
            if side not in ('buy', 'sell') or kind not in ('market', 'limit'):
                raise ValueError('select buy/sell and market/limit')
            limit = str(number(payload.get('limit_price'), 'limit price', positive=True)) if kind == 'limit' else None
            book['orders'].append({'id': uuid4().hex, 'instrument_id': instrument['id'], 'symbol': instrument['symbol'],
                                   'side': side, 'type': kind, 'quantity': str(qty), 'limit_price': limit,
                                   'status': 'pending', 'created_at': now()})
    elif action in ('fills', 'cancel'):
        order = next((o for o in book['orders'] if o['id'] == payload.get('order_id')), None)
        if order is None or order['status'] != 'pending':
            raise ValueError('select a pending order')
        if action == 'cancel':
            order.update(status='cancelled', updated_at=now())
        else:
            instrument = next(i for i in book['instruments'] if i['id'] == order['instrument_id'])
            price, fee = number(payload.get('price'), 'fill price', positive=True), number(payload.get('fee', 0), 'fee')
            qty, held, multiplier = Decimal(order['quantity']), Decimal(instrument['quantity']), Decimal(instrument['multiplier'])
            cost, cash = Decimal(instrument['average_cost']), Decimal(book['cash'])
            if order['type'] == 'limit':
                limit = Decimal(order['limit_price'])
                if (order['side'] == 'buy' and price > limit) or (order['side'] == 'sell' and price < limit):
                    raise ValueError('fill violates the order limit')
            notional = qty * price * multiplier
            if order['side'] == 'buy':
                if notional + fee > cash:
                    raise ValueError('insufficient cash')
                instrument.update(quantity=str(held+qty), average_cost=str((held*cost + qty*price)/(held+qty)))
                book['cash'] = str(cash-notional-fee)
                realized = -fee
            else:
                if qty > held:
                    raise ValueError('insufficient holdings; short selling is not supported')
                if cash + notional < fee:
                    raise ValueError('insufficient cash for fees')
                instrument.update(quantity=str(held-qty), average_cost=str(cost if held > qty else 0))
                book['cash'] = str(cash+notional-fee)
                realized = qty*(price-cost)*multiplier-fee
            book['realized_pnl'] = str(Decimal(book['realized_pnl'])+realized)
            instrument.update(mark=str(price), mark_time=now())
            order.update(status='filled', updated_at=now())
            book['fills'].append({'id':uuid4().hex, 'order_id':order['id'], 'instrument_id':instrument['id'],
                                  'symbol': instrument['symbol'], 'side':order['side'], 'quantity':str(qty),
                                  'price':str(price), 'fee':str(fee), 'multiplier':str(multiplier), 'timestamp':now()})
    else:
        raise ValueError('unknown book action')
    book['updated_at'] = now()
    return book


def value_book(book):
    result = deepcopy(book)
    market, unrealized = Decimal(0), Decimal(0)
    for item in result['instruments']:
        qty, multiplier = Decimal(item['quantity']), Decimal(item['multiplier'])
        mark = Decimal(item['mark']) if item['mark'] is not None else None
        value = qty*mark*multiplier if mark is not None else Decimal(0)
        pnl = qty*(mark-Decimal(item['average_cost']))*multiplier if mark is not None else Decimal(0)
        item.update(market_value=str(value), unrealized_pnl=str(pnl))
        market += value
        unrealized += pnl
    result.update(market_value=str(market), equity=str(Decimal(book['cash'])+market), unrealized_pnl=str(unrealized))
    return result


def manage_component(original, component, key, payload=None):
    """Edit/delete unexecuted objects without rewriting the fill audit trail."""
    if component not in ('instruments','orders'):
        raise ValueError('unknown book component')
    book=deepcopy(original)
    item=next((i for i in book[component] if i['id']==key),None)
    if item is None:raise KeyError(key)
    if component=='instruments':
        if Decimal(item['quantity']) or any(o['instrument_id']==key for o in book['orders']):
            raise ValueError('instrument has holdings or order history; it cannot be changed or removed')
        allowed={'symbol','kind','underlying','right','expiry','strike','multiplier'}
    else:
        if item['status']!='pending':
            raise ValueError('only pending orders can be changed or removed')
        allowed={'instrument_id','side','type','quantity','limit_price'}
    index=book[component].index(item)
    book[component].pop(index)
    if payload is not None:
        if not isinstance(payload,dict) or set(payload)-allowed:raise ValueError('unknown component fields')
        values={k:v for k,v in item.items() if k in allowed}
        updated=apply_action(book,component,{**values,**payload})
        replacement=updated[component].pop()
        replacement['id']=key
        if component=='orders':replacement['created_at']=item['created_at']
        updated[component].insert(index,replacement)
        book=updated
    book['updated_at']=now()
    return book
