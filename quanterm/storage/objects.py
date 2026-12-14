"""Validated lifecycle operations for user-owned research records."""
from decimal import Decimal
from quanterm.feeds.research import DailyBarFeed
from quanterm.feeds.workspace import ticker
from quanterm.strategies.builder import StrategyBuilder
from quanterm.portfolio.multi import value_book, number
from .research import _pack, _unpack, _now
from quanterm.auth.context import owner

TABLES = {'strategies':'strategy_definitions','datasets':'datasets','portfolio-books':'multi_books',
          'portfolios':'portfolio_books','orderbooks':'order_books','reports':'runs','paper-runs':'paper_backtests'}


def name(value):
    if not isinstance(value,str) or not 1 <= len(value.strip()) <= 80:
        raise ValueError('name must contain 1–80 characters')
    return value.strip()


def validate_dataset(data, kind='ohlcv'):
    if not isinstance(data,dict):
        raise ValueError('expected a dataset object')
    rows = data.get('rows')
    if not isinstance(rows,list) or not 1 <= len(rows) <= 2000 or not all(isinstance(row,dict) for row in rows):
        raise ValueError('provide 1–2000 row objects')
    result = {k:v for k,v in data.items() if k in ('symbol','rows','interval','name','source')}
    result.update(symbol=ticker(data.get('symbol')), source=str(data.get('source','imported'))[:80],
                  interval=data.get('interval','1d'), bar_count=len(rows), backtest_ready=False, validation_error=None)
    if 'name' in result:
        result['name']=name(result['name'])
    if kind=='ohlcv' and result['interval']=='1d':
        try:
            bars=list(DailyBarFeed(rows,symbol=result['symbol']))
            if len(bars)!=len(rows):
                raise ValueError('all rows must match the dataset symbol')
            result['backtest_ready']=True
        except ValueError as exc:
            result['validation_error']=str(exc)
    # Reject non-JSON / NaN values before they reach persistence.
    _pack(result)
    return result


class ObjectStore:
    def __init__(self, store):
        self.store=store

    def update(self, kind, key, data):
        if not isinstance(data,dict):
            raise ValueError('expected a JSON object')
        table=TABLES[kind]
        with self.store.connect() as db:
            self.store.begin_write(db,table)
            row=db.execute(f'SELECT body FROM {table} WHERE id=? AND owner_id=?',(key,owner())).fetchone()
            if row is None:raise KeyError(key)
            old=_unpack(row[0])
            if kind=='strategies':
                if set(data)-{'name','definition','revision'}:raise ValueError('update name and definition only')
                revision=old.get('revision',1)
                if data.get('revision',revision)!=revision:raise ValueError('strategy changed; reload before updating')
                builder=StrategyBuilder.from_definition(data.get('definition',old['definition']))
                result={**old,'name':name(data.get('name',old['name'])),'definition':builder.definition(),
                        'mode':builder.mode,'revision':revision+1,'updated_at':_now()}
                db.execute('UPDATE strategy_definitions SET name=?,body=? WHERE id=? AND owner_id=?',(result['name'],_pack(result),key,owner()))
            elif kind=='datasets':
                if set(data)-{'name','symbol','rows','interval','source'}:raise ValueError('unknown dataset update fields')
                result={**old,**validate_dataset({**old,**data},old['kind']),'updated_at':_now()}
                db.execute('UPDATE datasets SET name=?,symbol=?,source=?,row_count=?,body=? WHERE id=?',
                           (result.get('name'),result['symbol'],result['source'],len(result['rows']),_pack(result),key))
            elif kind=='portfolio-books':
                if set(data)-{'name','cash'}:raise ValueError('update book name or cash only')
                result={**old,'name':name(data.get('name',old['name'])),'updated_at':_now()}
                if 'cash' in data:
                    if old['orders'] or old['fills'] or any(Decimal(i['quantity']) for i in old['instruments']):
                        raise ValueError('starting cash can only change before any orders or fills')
                    result['cash']=result['initial_cash']=str(number(data['cash'],'cash',positive=True))
                db.execute('UPDATE multi_books SET name=?,updated_at=?,body=? WHERE id=? AND owner_id=?',(result['name'],result['updated_at'],_pack(result),key,owner()))
                result=value_book(result)
            else:
                if set(data)!={'name'}:raise ValueError('generated records allow name edits only')
                result={**old,'name':name(data['name']),'updated_at':_now()}
                if kind=='portfolios':
                    db.execute('UPDATE portfolio_books SET name=?,body=? WHERE id=? AND owner_id=?',(result['name'],_pack(result),key,owner()))
                else:
                    db.execute(f'UPDATE {table} SET name=?,body=? WHERE id=? AND owner_id=?',(result['name'],_pack(result),key,owner()))
        return result

    def delete(self, kind, key):
        table=TABLES[kind]
        with self.store.connect() as db:
            self.store.begin_write(db,table)
            if db.execute(f'SELECT id FROM {table} WHERE id=? AND owner_id=?',(key,owner())).fetchone() is None:raise KeyError(key)
            if kind=='reports':
                # Generated books belong to this run; no dangling foreign keys.
                db.execute('DELETE FROM portfolio_books WHERE run_id=? AND owner_id=?',(key,owner()))
                db.execute('DELETE FROM order_books WHERE run_id=? AND owner_id=?',(key,owner()))
            db.execute(f'DELETE FROM {table} WHERE id=? AND owner_id=?',(key,owner()))
        return {'deleted':True,'id':key}
