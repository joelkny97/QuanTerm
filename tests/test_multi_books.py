from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import pytest
from quanterm.portfolio.multi import new_book, apply_action, value_book
from quanterm.storage.multi import MultiBookStore
from quanterm.storage.research import ResearchStore
from services.api import create_app


def test_stock_option_crypto_accounting_and_contract_identity():
    book = new_book('Mixed', 10000)
    for data in [{'kind':'stock','symbol':'AMZN'}, {'kind':'crypto','symbol':'BTC-USD'},
                 {'kind':'option','symbol':'AMZN-C','underlying':'AMZN','right':'call','expiry':'2027-01-15','strike':200,'multiplier':100},
                 {'kind':'option','symbol':'AMZN-C','underlying':'AMZN','right':'call','expiry':'2027-02-19','strike':200,'multiplier':100}]:
        book = apply_action(book, 'instruments', data)
    with pytest.raises(ValueError):
        apply_action(book, 'instruments', {'kind':'option','symbol':'AMZN-C','underlying':'AMZN','right':'call','expiry':'2027-01-15','strike':'200.0','multiplier':'100.0'})
    for instrument, qty, price in [(book['instruments'][0],10,100),(book['instruments'][1],'.01',10000),(book['instruments'][2],2,5)]:
        book=apply_action(book,'orders',{'instrument_id':instrument['id'],'side':'buy','type':'market','quantity':qty})
        book=apply_action(book,'fills',{'order_id':book['orders'][-1]['id'],'price':price,'fee':1})
    assert Decimal(book['cash']) == 7897
    assert Decimal(value_book(book)['equity']) == 9997
    option = book['instruments'][2]
    book=apply_action(book,'orders',{'instrument_id':option['id'],'side':'sell','type':'limit','quantity':1,'limit_price':6})
    order=book['orders'][-1]
    with pytest.raises(ValueError): apply_action(book,'fills',{'order_id':order['id'],'price':5})
    book=apply_action(book,'fills',{'order_id':order['id'],'price':6,'fee':1})
    assert Decimal(book['cash']) == 8496
    assert Decimal(book['realized_pnl']) == 96
    assert Decimal(value_book(book)['unrealized_pnl']) == 100
    with pytest.raises(ValueError): apply_action(book,'fills',{'order_id':order['id'],'price':6})
    with pytest.raises(ValueError): apply_action(book,'orders',{'instrument_id':option['id'],'side':'buy','type':'market','quantity':'.5'})


def test_atomic_full_fills_cannot_overspend(tmp_path):
    store=MultiBookStore(ResearchStore(tmp_path/'book.sqlite3'))
    book=store.create('Atomic',100)
    book=store.update(book['id'],'instruments',{'symbol':'AAPL','kind':'stock'})
    for _ in range(2): book=store.update(book['id'],'orders',{'instrument_id':book['instruments'][0]['id'],'side':'buy','type':'market','quantity':1})
    def fill(order):
        try: store.update(book['id'],'fills',{'order_id':order['id'],'price':75}); return True
        except ValueError: return False
    with ThreadPoolExecutor(2) as pool:
        assert sum(pool.map(fill,book['orders'])) == 1
    saved=store.get(book['id'])
    assert Decimal(saved['cash']) == 25
    assert saved['instruments'][0]['quantity'] == '1'
    pending=next(o for o in saved['orders'] if o['status']=='pending')
    store.update(book['id'],'cancel',{'order_id':pending['id']})
    assert store.get(book['id'])['orders'][1]['status'] in ('filled','cancelled')


def test_portfolio_api_persists_across_instances(tmp_path):
    store=ResearchStore(tmp_path/'api.sqlite3')
    client=create_app(store=store).test_client()
    book=client.post('/v1/portfolio-books',json={'name':'Test','cash':10000}).json
    route=f"/v1/portfolio-books/{book['id']}"
    response=client.post(route+'/instruments',json={'symbol':'SPY','kind':'etf'})
    assert response.status_code==200
    book=response.json
    response=client.post(route+'/orders',json={'instrument_id':book['instruments'][0]['id'],'quantity':1,'side':'sell','type':'market'})
    order=response.json['orders'][0]
    assert client.post(route+'/fills',json={'order_id':order['id'],'price':500}).status_code==400
    assert create_app(store=store).test_client().get(route).json['orders'][0]['status']=='pending'
    assert client.get('/v1/portfolio-books/missing').status_code==404
    assert client.post(route+'/marks',json={'instrument_id':'missing','price':100}).status_code==400
