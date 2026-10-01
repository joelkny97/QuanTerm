"""Opt-in integration tests use an isolated schema in a disposable PostgreSQL DB."""
import os
from uuid import uuid4
from urllib.parse import quote
import pytest

URL=os.environ.get('TEST_POSTGRES_URL')
pytestmark=pytest.mark.skipif(not URL,reason='set TEST_POSTGRES_URL for actual PostgreSQL integration')


def test_postgres_crud_quotes_and_atomic_books():
    import psycopg
    from psycopg import sql
    from concurrent.futures import ThreadPoolExecutor
    from test_object_crud import exercise_crud
    from quanterm.storage import ResearchStore
    from quanterm.storage.multi import MultiBookStore
    schema='test_'+uuid4().hex
    with psycopg.connect(URL,autocommit=True) as conn:
        conn.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(schema)))
    scoped=URL+('&' if '?' in URL else '?')+'options='+quote('-csearch_path='+schema)
    try:
        store=ResearchStore(scoped)
        exercise_crud(store)
        store.seed_watchlist();store.seed_watchlist()
        assert len(store.tickers())==4
        quote_data={'symbol':'AAA','source':'test','timestamp':'2026-01-01','status':'ok','price':1}
        store.save_quotes([quote_data]);store.save_quotes([{**quote_data,'price':2}])
        assert store.latest_quote('AAA','test')['price']==2
        books=MultiBookStore(store);book=books.create('Atomic',100)
        book=books.update(book['id'],'instruments',{'symbol':'AAA','kind':'stock'})
        for _ in range(2):book=books.update(book['id'],'orders',{'instrument_id':book['instruments'][0]['id'],'quantity':1,'side':'buy','type':'market'})
        def fill(order):
            try:books.update(book['id'],'fills',{'order_id':order['id'],'price':75});return True
            except ValueError:return False
        with ThreadPoolExecutor(2) as pool:assert sum(pool.map(fill,book['orders']))==1
    finally:
        with psycopg.connect(URL,autocommit=True) as conn:
            conn.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(schema)))
