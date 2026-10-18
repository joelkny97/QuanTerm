from copy import deepcopy
from datetime import date, timedelta
import pytest
from quanterm.portfolio.multi import new_book, apply_action
from quanterm.research.paper import PaperConfig, paper_backtest
from quanterm.strategies.pairs import PairMeanReversion
from quanterm.storage.research import ResearchStore
from services.api import create_app


def fixture():
    book=new_book('Pair research',10000)
    for symbol in ('AAA','BBB'):
        book=apply_action(book,'instruments',{'kind':'stock','symbol':symbol})
    ids=[i['id'] for i in book['instruments']]
    prices=[100,101,99,102,98,104,101,99,100,103,97,100]
    def rows(values,symbol):
        return [dict(timestamp=str(date(2026,1,1)+timedelta(days=n)),symbol=symbol,open=p,high=p+2,low=p-2,close=p,volume=1000) for n,p in enumerate(values)]
    return book,ids,{ids[0]:rows(prices,'AAA'),ids[1]:rows([100]*len(prices),'BBB')}


def test_order_replay_limits_rejection_and_immutable_book():
    book,ids,data=fixture()
    for side,kind,qty,limit in [('buy','market',2,None),('buy','limit',1,99),('buy','limit',1,1),('sell','market',100,None),('buy','market',10000,None)]:
        book=apply_action(book,'orders',dict(instrument_id=ids[0],side=side,type=kind,quantity=qty,limit_price=limit))
    original=deepcopy(book)
    report=paper_backtest(book,data,PaperConfig(commission_bps=0,slippage_bps=0))
    assert book==original
    assert [o['status'] for o in report['orders']]==['filled','filled','pending','rejected','rejected']
    assert [f['price'] for f in report['fills']]==[100,99]
    assert [f['execution'] for f in report['fills']]==['open','touch']
    assert float(report['final_book']['cash'])==9701
    assert report['snapshots'][0]['equity']==10001


@pytest.mark.parametrize('method',['pair_ratio','pair_ols'])
def test_pair_next_open_accounting_and_no_future_dependency(method):
    book,ids,data=fixture()
    if method=='pair_ols':
        for n,row in enumerate(data[ids[1]]):
            row.update(open=100+n,close=100+n,high=102+n,low=98+n)
        for n,row in enumerate(data[ids[0]]):
            row.update(open=row['open']+n,close=row['close']+n,high=row['high']+n,low=row['low']+n)
    config=PaperConfig(strategy=method,leg_a=ids[0],leg_b=ids[1],lookback=3,entry=1,exit=.3,stop=20)
    report=paper_backtest(book,data,config)
    assert len(report['fills'])>=2
    assert all(f['decision_time']<f['timestamp'] for f in report['fills'])
    assert report['fills'][0]['quantity']*report['fills'][1]['quantity']<0
    assert report['fills'][0]['timestamp']==report['fills'][1]['timestamp']
    assert report['metrics']['fees_paid']>0
    assert report['borrow_cost']>0
    truncated=paper_backtest(book,{k:v[:8] for k,v in data.items()},config)
    assert truncated['snapshots']==report['snapshots'][:8]
    cash=config.initial_cash-report['borrow_cost']-sum(f['quantity']*f['price']+f['fee'] for f in report['fills'])
    assert report['final_book']['cash']==pytest.approx(cash)
    final=report['final_book']
    assert final['equity']==pytest.approx(cash+sum(final['positions'][k]*data[k][-1]['close'] for k in ids))


def test_pair_warmup_uses_prior_window_and_tiny_capital_does_not_open_one_leg():
    signal=PairMeanReversion(lookback=3,entry=1,exit=.2,stop=20)
    assert all(signal.on_prices(p,100) is None for p in (99,100,101))
    assert signal.on_prices(103,100)['weights']==(-.5,.5)
    signal.reset()
    assert signal.on_prices(103,100) is None
    book,ids,data=fixture()
    report=paper_backtest(book,data,PaperConfig(strategy='pair_ratio',leg_a=ids[0],leg_b=ids[1],lookback=3,entry=1,stop=20,initial_cash=1))
    assert report['fills']==[]


def test_reject_missing_sessions_and_adjust_corporate_actions():
    book,ids,data=fixture()
    config=PaperConfig(strategy='pair_ratio',leg_a=ids[0],leg_b=ids[1])
    with pytest.raises(ValueError,match='identical'):
        paper_backtest(book,{**data,ids[1]:data[ids[1]][1:]},config)
    data[ids[0]][1]['dividend']=0.5
    report=paper_backtest(book,data,config)
    assert any('total-return' in note for note in report['manifest']['assumptions'])


def test_option_replay_multiplier_and_expiry():
    book=new_book('Option replay',10000)
    book=apply_action(book,'instruments',dict(kind='option',symbol='AAA-C',underlying='AAA',right='call',expiry='2026-01-02',strike=100))
    key=book['instruments'][0]['id']
    book=apply_action(book,'orders',dict(instrument_id=key,side='buy',type='market',quantity=2))
    rows=[dict(timestamp='2026-01-01',open=5,high=7,low=4,close=6,volume=100)]
    report=paper_backtest(book,{key:rows},PaperConfig(commission_bps=0,slippage_bps=0))
    assert report['snapshots'][0]['cash']==9000
    assert report['snapshots'][0]['equity']==10200
    rows[0]['timestamp']='2026-01-03'
    with pytest.raises(ValueError,match='expiry'):paper_backtest(book,{key:rows})


def test_api_background_report_persists_without_mutation(tmp_path):
    store=ResearchStore(tmp_path/'paper.sqlite3')
    app=create_app(store=store);client=app.test_client()
    book=client.post('/v1/portfolio-books',json={'name':'Test','cash':10000}).json
    route=f"/v1/portfolio-books/{book['id']}"
    book=client.post(route+'/instruments',json={'kind':'stock','symbol':'AAA'}).json
    key=book['instruments'][0]['id']
    book=client.post(route+'/orders',json={'instrument_id':key,'side':'buy','type':'market','quantity':2}).json
    _,ids,data=fixture()
    dataset=store.save_dataset({'symbol':'AAA','interval':'1d','backtest_ready':True,'rows':data[ids[0]]},source='test',kind='history')
    response=client.post(route+'/backtests',json={'datasets':{key:dataset}})
    assert response.status_code==202
    job=response.json['id']
    app.extensions['paper_jobs'].shutdown()
    assert client.get(f'/v1/paper-jobs/{job}').json['status']=='succeeded'
    report=client.get(f'/v1/paper-runs/{job}').json
    assert len(report['fills'])==1
    assert client.get(route).json==book
    restarted=create_app(store=store).test_client()
    assert restarted.get(f'/v1/paper-jobs/{job}').json['status']=='succeeded'
    assert restarted.get(route+'/backtests').json['reports'][0]['id']==job
    assert restarted.get(f'/v1/paper-runs/{job}').json==report
    assert client.post(route+'/backtests',json={'datasets':{key:dataset},'config':{'lookback':'bad','strategy':'pair_ratio'}}).status_code==400


def test_cli_report_matches_core(tmp_path):
    import json
    from quanterm.cli.paper_backtest import main
    book,ids,data=fixture()
    book=apply_action(book,'orders',dict(instrument_id=ids[0],side='buy',type='market',quantity=1))
    book_path=tmp_path/'book.json';data_path=tmp_path/'bars.json';output=tmp_path/'report.json'
    book_path.write_text(json.dumps(book));data_path.write_text(json.dumps(data))
    main(['--book',str(book_path),'--data',str(data_path),'--output',str(output)])
    report=json.loads(output.read_text())
    assert report['metrics']==paper_backtest(book,data)['metrics']
    assert report['manifest']['input_sha256']==paper_backtest(book,data)['manifest']['input_sha256']
