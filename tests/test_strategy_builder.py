from copy import deepcopy
import pytest
from quanterm.strategies import StrategyBuilder, StrategyRunner, strategy_catalog
from quanterm.feeds.research import DailyBarFeed
from quanterm.research import ResearchConfig, research_backtest, PaperConfig, paper_backtest
from quanterm.storage.strategies import StrategyStore
from quanterm.storage.research import ResearchStore
from quanterm.portfolio.multi import new_book, apply_action
from services.api import create_app


def rows():
    return [dict(timestamp=f'2026-01-{n+1:02d}',open=p,high=p+1,low=p-1,close=p,volume=1000) for n,p in enumerate([100,101,102,103,100,99,98,100,102,104])]


def definition():
    return StrategyBuilder().combine('all', {'kind':'buy_and_hold'}, {'kind':'moving_average','parameters':{'fast':2,'slow':3}}).definition()


def test_builder_isolates_state_and_input_and_live_runner_matches_backtest():
    data=definition(); original=deepcopy(data)
    builder=StrategyBuilder.from_definition(data)
    data['children'].clear()
    assert builder.definition()==original
    first,second=builder.build(),builder.build()
    bars=list(DailyBarFeed(rows(),symbol='AAA'))
    runner=StrategyRunner(first,'AAA')
    signals=[runner.on_bar(b,now=b.available_time) for b in bars]
    assert second.on_bar(bars[0]) is None
    second.reset()
    assert [second.on_bar(b) for b in bars]==signals
    report=research_backtest(rows(),ResearchConfig(symbol='AAA',strategy_definition=original))
    assert [s.target_weight for s in signals if s]==[s['target_weight'] for s in report['signals']]
    assert report['manifest']['strategy_definition']==original


@pytest.mark.parametrize('bad',[
    {'kind':'eval','parameters':{'code':'print(1)'}},
    {'kind':'moving_average','parameters':{'fast':True}},
    {'kind':'rsi','parameters':{'entry':float('nan')}},
    {'kind':'buy_and_hold','parameters':{'unknown':1}},
    {'kind':'combine','operator':'all','children':[{'kind':'pair_ratio'},{'kind':'buy_and_hold'}]},
    {'kind':'combine','operator':'any','children':[]},
])
def test_invalid_definitions_rejected(bad):
    with pytest.raises(ValueError):StrategyBuilder.from_definition(bad)


def test_mode_guards_and_depth_limit():
    with pytest.raises(ValueError):StrategyBuilder('pair_ratio').build(mode='single')
    data={'kind':'buy_and_hold'}
    for _ in range(6):data={'kind':'combine','operator':'any','children':[data,{'kind':'buy_and_hold'}]}
    with pytest.raises(ValueError):StrategyBuilder.from_definition(data)
    assert len(strategy_catalog())==7


def test_same_definition_same_fills_across_research_and_paper():
    data=definition()
    book=apply_action(new_book('Test',10000),'instruments',{'symbol':'AAA','kind':'stock'})
    key=book['instruments'][0]['id']
    research=research_backtest(rows(),ResearchConfig(symbol='AAA',strategy_definition=data,commission_bps=5,slippage_bps=5,max_weight=.5))
    paper=paper_backtest(book,{key:rows()},PaperConfig(leg_a=key,strategy_definition=data))
    assert paper['fills']==research['fills']
    assert paper['curves']['equity']==research['curves']['equity']
    assert paper['manifest']['strategy_definition']==data


def test_definitions_persist_and_api_resolves_before_execution(tmp_path):
    store=ResearchStore(tmp_path/'strategies.sqlite3')
    app=create_app(store=store);client=app.test_client()
    saved=client.post('/v1/strategies',json={'name':'My combined strategy','definition':definition()})
    assert saved.status_code==201
    key=saved.json['id']
    assert StrategyStore(ResearchStore(store.path)).get(key)==saved.json
    response=client.post('/v1/backtests/jobs',json={'rows':rows(),'config':{'symbol':'AAA','strategy_id':key}})
    assert response.status_code==202
    app.extensions['research_jobs'].shutdown()
    result=client.get('/v1/runs/'+response.json['id']).json
    assert result['manifest']['config']['strategy_id']==key
    assert result['manifest']['strategy_definition']==definition()
    book=client.post('/v1/portfolio-books',json={'name':'Reusable','cash':10000}).json
    route='/v1/portfolio-books/'+book['id']
    book=client.post(route+'/instruments',json={'symbol':'AAA','kind':'stock'}).json
    instrument=book['instruments'][0]['id']
    dataset=store.save_dataset({'symbol':'AAA','interval':'1d','backtest_ready':True,'rows':rows()},source='fixture',kind='ohlcv')
    response=client.post(route+'/backtests',json={'config':{'strategy_id':key,'leg_a':instrument},'datasets':{instrument:dataset}})
    assert response.status_code==202
    app.extensions['paper_jobs'].shutdown()
    result=client.get('/v1/paper-runs/'+response.json['id']).json
    assert result['manifest']['config']['strategy_id']==key
    assert result['manifest']['strategy_definition']==definition()
    assert client.get('/v1/strategies').json['saved'][0]['id']==key
    assert client.post('/v1/strategies',json={'name':'Bad','definition':{'kind':'unknown'}}).status_code==400


def test_pair_saved_definition_matches_legacy_parameters():
    book=new_book('Pairs',10000)
    for symbol in ('AAA','BBB'):book=apply_action(book,'instruments',{'kind':'stock','symbol':symbol})
    a,b=[i['id'] for i in book['instruments']]
    datasets={a:rows(),b:[{**r,'open':100,'high':101,'low':99,'close':100} for r in rows()]}
    config=dict(leg_a=a,leg_b=b,lookback=3,entry=1,exit=.5,stop=20)
    legacy=paper_backtest(book,datasets,PaperConfig(strategy='pair_ratio',**config))
    saved=paper_backtest(book,datasets,PaperConfig(leg_a=a,leg_b=b,strategy_definition=StrategyBuilder('pair_ratio').with_parameters(lookback=3,entry=1,exit=.5,stop=20).definition()))
    assert saved['fills']==legacy['fills']
    assert saved['signals']==legacy['signals']


def test_cli_accepts_portable_strategy_definition(tmp_path):
    import json
    from quanterm.cli.backtest import main
    bars_path=tmp_path/'bars.jsonl';definition_path=tmp_path/'strategy.json';report_path=tmp_path/'report.json'
    bars_path.write_text('\n'.join(json.dumps(row) for row in rows()))
    definition_path.write_text(json.dumps(definition()))
    main(['--input',str(bars_path),'--symbol','AAA','--strategy-definition',str(definition_path),'--output',str(report_path)])
    report=json.loads(report_path.read_text())
    assert report['manifest']['strategy_definition']==definition()
