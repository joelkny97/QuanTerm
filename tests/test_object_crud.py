import pytest
from quanterm.storage import ResearchStore
from quanterm.storage.strategies import StrategyStore
from quanterm.storage.multi import MultiBookStore
from quanterm.storage.objects import ObjectStore
from services.api import create_app


def bars():
    return [dict(timestamp=f'2026-01-0{n+1}',open=p,high=p+1,low=p-1,close=p,volume=100) for n,p in enumerate([100,102,101,103])]


def exercise_crud(store):
    app=create_app(store=store);client=app.test_client()
    strategy=client.post('/v1/strategies',json={'name':'Original','definition':{'kind':'buy_and_hold'}}).json
    sid=strategy['id'];route='/v1/strategies/'+sid
    run=client.post('/v1/backtests',json={'rows':bars(),'config':{'symbol':'AAA','strategy_id':sid}})
    assert run.status_code==200
    run_id=client.get('/v1/reports').json['reports'][0]['id']
    updated=client.patch(route,json={'name':'Changed','definition':{'kind':'moving_average','parameters':{'fast':1,'slow':2}},'revision':1})
    assert updated.status_code==200 and updated.json['revision']==2
    assert client.patch(route,json={'name':'Stale','revision':1}).status_code==400
    assert client.get('/v1/runs/'+run_id).json['manifest']['strategy_definition']['kind']=='buy_and_hold'
    assert client.delete(route).status_code==200
    assert client.get(route).status_code==404
    assert client.delete(route).status_code==404
    dataset=client.post('/v1/datasets',json={'symbol':'AAA','rows':bars()}).json['id'];route='/v1/datasets/'+dataset
    assert client.get(route).json['backtest_ready']
    bad=bars();bad[0]['split_ratio']=2
    assert client.put(route,json={'rows':bad,'name':'Split data'}).status_code==200
    assert not client.get(route).json['backtest_ready']
    assert client.patch(route,json={'rows':[]}).status_code==400
    assert len(client.get(route).json['rows'])==4
    assert client.delete(route).status_code==200
    assert client.get(route).status_code==404
    book=client.post('/v1/portfolio-books',json={'name':'New','cash':1000}).json
    route='/v1/portfolio-books/'+book['id']
    assert client.patch(route,json={'name':'Renamed','cash':2000}).json['cash']=='2000'
    book=client.post(route+'/instruments',json={'kind':'stock','symbol':'AAA'}).json
    instrument=book['instruments'][0]['id']
    assert client.patch(route+'/instruments/'+instrument,json={'symbol':'BBB'}).json['instruments'][0]['symbol']=='BBB'
    book=client.post(route+'/orders',json={'instrument_id':instrument,'quantity':1,'type':'market','side':'buy'}).json
    order=book['orders'][0]['id']
    assert client.patch(route,json={'cash':100}).status_code==400
    assert client.patch(route+'/orders/'+order,json={'quantity':2}).json['orders'][0]['quantity']=='2'
    assert client.delete(route+'/instruments/'+instrument).status_code==400
    assert client.delete(route+'/orders/'+order).json['orders']==[]
    assert client.delete(route+'/instruments/'+instrument).json['instruments']==[]
    assert client.delete(route).status_code==200
    assert client.get(route).status_code==404
    assert client.patch('/v1/runs/'+run_id,json={'name':'Renamed report'}).status_code==200
    assert client.get('/v1/runs/'+run_id).json['name']=='Renamed report'
    assert client.delete('/v1/runs/'+run_id).status_code==200
    assert client.get('/v1/runs/'+run_id).status_code==404
    assert client.get('/v1/books/portfolios/'+run_id).status_code==404
    assert client.get('/v1/books/orderbooks/'+run_id).status_code==404
    app.extensions['research_jobs'].shutdown();app.extensions['paper_jobs'].shutdown()


def test_crud_and_retained_run_snapshots(tmp_path):
    exercise_crud(ResearchStore(tmp_path/'crud.sqlite3'))


def test_filled_orders_cannot_be_rewritten_and_cash_is_atomic(tmp_path):
    store=MultiBookStore(ResearchStore(tmp_path/'books.sqlite3'))
    book=store.create('Test',1000);key=book['id']
    book=store.update(key,'instruments',{'kind':'stock','symbol':'AAA'})
    instrument=book['instruments'][0]['id']
    book=store.update(key,'orders',{'instrument_id':instrument,'quantity':1,'type':'market','side':'buy'})
    order=book['orders'][0]['id']
    book=store.update(key,'fills',{'order_id':order,'price':100})
    with pytest.raises(ValueError):store.component(key,'orders',order,{'quantity':2})
    with pytest.raises(ValueError):store.component(key,'orders',order)
    assert store.get(key)==book


def test_cached_report_deletion_does_not_resurrect(tmp_path):
    app=create_app(store=ResearchStore(tmp_path/'cache.sqlite3'));client=app.test_client()
    key=client.post('/v1/backtests/jobs',json={'rows':bars(),'config':{'symbol':'AAA','strategy':'buy_and_hold'}}).json['id']
    app.extensions['research_jobs'].shutdown()
    assert client.get('/v1/runs/'+key).status_code==200
    assert client.delete('/v1/runs/'+key).status_code==200
    assert client.get('/v1/runs/'+key).status_code==404
    assert all(r['id']!=key for r in client.get('/v1/jobs').json['jobs'])


def test_postgres_sql_adapter_preserves_bindings_and_row_access():
    from quanterm.storage.database import PostgresConnection, Record
    class Connection:
        def execute(self,sql,values):self.last=(sql,values)
    raw=Connection();db=PostgresConnection(raw)
    db.execute('CREATE TABLE test (body BLOB)')
    assert raw.last[0]=='CREATE TABLE test (body BYTEA)'
    db.execute('SELECT body FROM test WHERE id=?',("a'; DELETE FROM test",))
    assert raw.last==('SELECT body FROM test WHERE id=%s',("a'; DELETE FROM test",))
    row=Record(body=b'bytes',id='abc')
    assert row[0]==row['body']==b'bytes'


def test_renamed_records_show_their_names_in_lists_and_old_databases_are_backfilled(tmp_path):
    import sqlite3
    from quanterm.storage.research import _pack
    path=str(tmp_path/'names.sqlite3')
    with sqlite3.connect(path) as db:  # a dataset renamed before the name column existed: the name lived only in the body
        db.execute('CREATE TABLE datasets (id TEXT PRIMARY KEY, symbol TEXT NOT NULL, source TEXT NOT NULL, kind TEXT NOT NULL, created_at TEXT NOT NULL, row_count INTEGER NOT NULL, body BLOB NOT NULL, owner_id TEXT)')
        db.execute('INSERT INTO datasets VALUES (?,?,?,?,?,?,?,?)',('old1','AAA','imported','ohlcv','2026-01-01',4,_pack({'name':'Earlier name','rows':bars()}),'local'))
    client=create_app(store=ResearchStore(path)).test_client()
    assert client.get('/v1/datasets').json['datasets'][0]['name']=='Earlier name'
    dataset=client.post('/v1/datasets',json={'symbol':'BBB','rows':bars()}).json['id']
    client.post('/v1/backtests',json={'rows':bars(),'config':{'symbol':'AAA'}})
    run=client.get('/v1/reports').json['reports'][0]['id']
    assert client.patch('/v1/datasets/'+dataset,json={'name':'Renamed'}).status_code==200
    assert client.patch('/v1/runs/'+run,json={'name':'My run'}).status_code==200
    assert {d['id']:d['name'] for d in client.get('/v1/datasets').json['datasets']}[dataset]=='Renamed'
    assert client.get('/v1/reports').json['reports'][0]['name']=='My run'
