"""Historical what-if replay for paper orders and signed two-leg pair research."""
from copy import deepcopy
from dataclasses import dataclass, asdict
from decimal import Decimal
from math import floor, isfinite
import hashlib
import json

from quanterm.analytics import performance_metrics, drawdown_series
from quanterm.feeds.adjustments import has_actions, prepare_rows
from quanterm.feeds.research import DailyBarFeed
from quanterm.portfolio.multi import apply_action, value_book
from quanterm.strategies.pairs import PAIR_STRATEGIES
from quanterm.strategies.builder import StrategyBuilder
from quanterm.strategies.catalog import build_strategy, definition_from_config, STRATEGIES
from .workflow import _json_value


@dataclass(frozen=True)
class PaperConfig:
    strategy: str = 'orders'
    leg_a: str = ''
    leg_b: str = ''
    lookback: int = 20
    entry: float = 2.0
    exit: float = 0.5
    stop: float = 4.0
    initial_cash: float = 10000.0
    gross_weight: float = 0.5
    commission_bps: float = 5.0
    slippage_bps: float = 5.0
    annual_borrow_rate: float = 0.03
    periods_per_year: int = 252
    strategy_definition: dict = None
    strategy_id: str = None

    def __post_init__(self):
        if self.strategy_id is not None and self.strategy_definition is None:
            raise ValueError('resolve the saved strategy ID to a definition before core execution')
        if self.strategy_definition is not None:
            definition = StrategyBuilder.from_definition(self.strategy_definition).definition()
            object.__setattr__(self, 'strategy_definition', definition)
            object.__setattr__(self, 'strategy', definition['kind'])
        if self.strategy not in ('orders', 'combine', *STRATEGIES, *PAIR_STRATEGIES):
            raise ValueError('unknown paper backtest strategy')
        if self.strategy not in ('orders', *PAIR_STRATEGIES):
            builder = StrategyBuilder.from_definition(self.strategy_definition) if self.strategy_definition is not None else StrategyBuilder(self.strategy)
            builder.build(mode='single')
        for value in (self.commission_bps,self.slippage_bps):
            if not isfinite(value) or not 0<=value<10000:
                raise ValueError('costs must be finite basis points in [0, 10000)')
        if not isfinite(self.initial_cash) or self.initial_cash<=0 or not isfinite(self.gross_weight) or not 0<self.gross_weight<=1:
            raise ValueError('positive capital and gross weight in (0, 1] are required')
        if not isfinite(self.annual_borrow_rate) or not 0<=self.annual_borrow_rate<=1:
            raise ValueError('annual borrow rate must be in [0, 1]')
        if type(self.periods_per_year) is not int or self.periods_per_year<=0:
            raise ValueError('periods per year must be positive')
        if self.strategy in PAIR_STRATEGIES:
            build_strategy(self, mode='pair')
            if not self.leg_a or self.leg_a==self.leg_b:
                raise ValueError('select two distinct pair legs')


def aligned_data(book, datasets, config):
    instruments={i['id']:i for i in book['instruments']}
    if config.strategy=='orders':
        wanted={i['id'] for i in book['instruments'] if Decimal(i['quantity'])>0}
        wanted.update(o['instrument_id'] for o in book['orders'] if o['status']=='pending')
        if not wanted: raise ValueError('add holdings or pending orders to replay')
    elif config.strategy not in PAIR_STRATEGIES:
        wanted={config.leg_a}
        if config.leg_a not in instruments or instruments[config.leg_a]['kind'] not in ('stock','etf'):
            raise ValueError('select a stock or ETF for strategy execution')
    else:
        wanted={config.leg_a,config.leg_b}
        if any(i not in instruments or instruments[i]['kind'] not in ('stock','etf') for i in wanted):
            raise ValueError('pair legs must be stocks or ETFs in this book')
        if instruments[config.leg_a]['symbol']==instruments[config.leg_b]['symbol']:
            raise ValueError('pair legs must have different symbols')
    if len(wanted)>12: raise ValueError('backtest up to 12 active instruments')
    feeds={}
    for key in sorted(wanted):
        rows=datasets.get(key)
        if not isinstance(rows,list) or not 1<=len(rows)<=2000:
            raise ValueError('supply 1–2000 daily bars for every active instrument')
        symbol=instruments[key]['symbol']
        if instruments[key]['kind'] in ('stock','etf') and has_actions(rows):
            # Split/dividend history: replay on total-return prices so legs stay continuous.
            prepared=prepare_rows(rows,symbol,'total_return')
            if len(prepared)!=len(rows): raise ValueError('dataset symbol must match its selected instrument')
            rows=prepared
        bars=list(DailyBarFeed(rows,symbol=symbol))
        if len(bars)!=len(rows): raise ValueError('dataset symbol must match its selected instrument')
        if instruments[key]['kind']=='option' and bars[-1].close_time.date().isoformat()>instruments[key]['expiry']:
            raise ValueError('option replay cannot cross expiry; settlement is not modeled')
        feeds[key]=bars
    first=next(iter(feeds.values()))
    sessions=[(b.open_time,b.close_time) for b in first]
    if any([(b.open_time,b.close_time) for b in bars]!=sessions for bars in feeds.values()):
        raise ValueError('datasets must have identical daily sessions; missing legs are not forward-filled')
    return instruments,feeds


def paper_backtest(book, datasets, config=None):
    config=config or PaperConfig()
    instruments,feeds=aligned_data(book,datasets,config)
    source=deepcopy(book)
    if config.strategy == 'orders':
        report = replay_orders(source,feeds,config)
    elif config.strategy in PAIR_STRATEGIES:
        report = replay_pair(source,feeds,config)
    else:
        report = replay_single(source, datasets, config)
    fingerprint={'book':book,'datasets':datasets,'config':asdict(config)}
    report['manifest']={'book_id':book['id'],'book_name':book['name'],'strategy':config.strategy,'config':asdict(config),
                        'strategy_definition':None if config.strategy=='orders' else paper_definition(config),
                        'input_sha256':hashlib.sha256(json.dumps(fingerprint,sort_keys=True,allow_nan=False).encode()).hexdigest(),
                        'bar_count':len(next(iter(feeds.values()))),'assumptions':[
                            'Daily synchronized OHLCV; stock and ETF legs with splits or dividends replay on total-return-adjusted prices.',
                            'No exchange calendar, queue position, liquidity limits or partial fills; these are scenario simulations.',
                            'Reports do not alter the working paper portfolio or route broker orders.',
                            *report.pop('assumptions')]}
    report['source_book']=deepcopy(book)
    report['inputs']=datasets
    capital=report['starting_equity']
    equity=[capital,*[s['equity'] for s in report['snapshots']]]
    if any(not isfinite(x) or x<=0 for x in equity):
        raise ValueError('simulation became insolvent; positive-equity performance metrics are undefined')
    report['metrics']={**performance_metrics(equity,periods_per_year=config.periods_per_year),
                       'fees_paid':sum(f['fee'] for f in report['fills']), 'borrow_cost':report.get('borrow_cost',0)}
    report['curves']={'timestamps':[s['timestamp'] for s in report['snapshots']], 'equity':equity[1:], 'drawdown':drawdown_series(equity)[1:]}
    return _json_value(report)


def replay_orders(book,feeds,config):
    first={key:bars[0] for key,bars in feeds.items()}
    starting=float(book['cash'])+sum(float(i['quantity'])*first[i['id']].open*float(i['multiplier']) for i in book['instruments'] if i['id'] in first)
    # Filled/cancelled source orders are audit context, not orders to execute again.
    book['orders']=[o for o in book['orders'] if o['status']=='pending']
    book['fills']=[]
    snapshots,fills=[],[]
    for index in range(len(next(iter(feeds.values())))):
        bars={key:values[index] for key,values in feeds.items()}
        opened=next(iter(bars.values())).open_time
        closed=next(iter(bars.values())).close_time
        for phase in ('open','touch'):
            for order in list(book['orders']):
                if order['status']!='pending':continue
                bar=bars[order['instrument_id']]
                buy=order['side']=='buy'
                limit=float(order['limit_price']) if order['type']=='limit' else None
                at_open=limit is None or (bar.open<=limit if buy else bar.open>=limit)
                if phase=='open' and not at_open:continue
                if phase=='touch' and (at_open or limit is None or not (bar.low<=limit if buy else bar.high>=limit)):continue
                price=bar.open*(1+(1 if buy else -1)*config.slippage_bps/10000) if phase=='open' else limit
                if limit is not None:price=min(price,limit) if buy else max(price,limit)
                instrument=next(i for i in book['instruments'] if i['id']==order['instrument_id'])
                fee=float(order['quantity'])*float(instrument['multiplier'])*price*config.commission_bps/10000
                stamp=opened if phase=='open' else closed
                try:
                    updated=apply_action(book,'fills',{'order_id':order['id'],'price':price,'fee':fee})
                    updated['fills'][-1]['timestamp']=stamp.isoformat()
                    filled=next(o for o in updated['orders'] if o['id']==order['id'])
                    filled['updated_at']=stamp.isoformat()
                    fills.append({**updated['fills'][-1],'quantity':float(order['quantity'])*(1 if buy else -1),'price':price,'fee':fee,'execution':phase})
                    book=updated
                except ValueError as exc:
                    next(o for o in book['orders'] if o['id']==order['id']).update(status='rejected',reason=str(exc))
        for instrument in book['instruments']:
            if instrument['id'] in bars:
                instrument.update(mark=str(bars[instrument['id']].close),mark_time=closed.isoformat())
        snapshot=value_book(book)
        snapshots.append({'timestamp':closed,'cash':float(book['cash']),'equity':float(snapshot['equity']),
                          'positions':{i['id']:float(i['quantity']) for i in book['instruments']}})
    book['updated_at']=closed.isoformat()
    return {'starting_equity':starting,'snapshots':snapshots,'fills':fills,'signals':[], 'final_book':value_book(book),'orders':book['orders'],
            'assumptions':['What-if scenario: current cash/holdings and all pending orders are placed before the first historical open, regardless of their real creation dates.',
                           'Starting equity marks current holdings at the first supplied open; past manual fills are not replayed.',
                           'Market/marketable-limit orders fill at the open with slippage, capped by limits. Other touched limits fill at their limit at a close-time proxy.',
                           'Open fills precede intraday touches; same-phase orders use stored order sequence. Rejected orders do not retry.',
                           'No shorting, margin, FX conversion or option settlement. Contract multiplier applies to cash and fees.']}


def replay_pair(book,feeds,config):
    ids=(config.leg_a,config.leg_b)
    symbols=[next(i['symbol'] for i in book['instruments'] if i['id']==key) for key in ids]
    strategy=build_strategy(config, mode='pair')
    cash=config.initial_cash
    qty=[0,0]; target=(0.0,0.0); pending=None
    snapshots,fills,signals,orders=[],[],[],[]
    borrow=0.0
    previous=None
    for index in range(len(feeds[ids[0]])):
        bars=[feeds[key][index] for key in ids]
        opened,closed=bars[0].open_time,bars[0].close_time
        if previous:
            days=(opened-previous[0].open_time).total_seconds()/86400
            charge=sum(abs(min(q,0))*b.close for q,b in zip(qty,previous))*config.annual_borrow_rate*days/365
            cash-=charge;borrow+=charge
        equity=cash+sum(q*b.open for q,b in zip(qty,bars))
        if equity<=0:raise ValueError('pair portfolio insolvent at the next open')
        forced=sum(abs(q)*b.open for q,b in zip(qty,bars))>equity
        if forced:
            pending={'weights':(0.0,0.0),'decision_time':opened,'reason':'gross_exposure_liquidation'}
            strategy.flatten()
        if pending and (forced or pending['decision_time']<opened) and tuple(pending['weights'])!=target:
            # Close existing legs first, then open the next pair as one synthetic group.
            group=f'pair-{index}'
            def trade(leg,delta,reason):
                nonlocal cash
                if not delta:return
                price=bars[leg].open*(1+(1 if delta>0 else -1)*config.slippage_bps/10000)
                fee=abs(delta)*price*config.commission_bps/10000
                cash-=delta*price+fee
                qty[leg]+=delta
                fill={'order_id':f'{group}-{len(fills)}','group_id':group,'instrument_id':ids[leg],'symbol':symbols[leg],
                      'quantity':delta,'price':price,'fee':fee,'timestamp':opened,'decision_time':pending['decision_time'],'reason':reason}
                fills.append(fill);orders.append({**fill,'status':'filled','type':'market','side':'buy' if delta>0 else 'sell'})
            for leg in range(2):trade(leg,-qty[leg],'close_pair')
            weights=tuple(pending['weights'])
            if any(weights):
                budget=max(0,cash)*config.gross_weight/(1+config.gross_weight*((config.commission_bps+config.slippage_bps)/10000+config.commission_bps*config.slippage_bps/100000000))
                wanted=[int((1 if w>0 else -1)*floor(abs(w)*budget/bar.open)) for w,bar in zip(weights,bars)]
                if all(wanted):
                    for leg in range(2):trade(leg,wanted[leg],'open_pair')
                else:
                    weights=(0.0,0.0);strategy.flatten()
            target=weights
        equity=cash+sum(q*b.close for q,b in zip(qty,bars))
        snapshots.append({'timestamp':closed,'cash':cash,'equity':equity,'positions':dict(zip(ids,qty))})
        signal=strategy.on_prices(bars[0].close,bars[1].close)
        pending={**signal,'decision_time':max(b.available_time for b in bars)} if signal else None
        if pending:signals.append(pending)
        previous=bars
    return {'starting_equity':config.initial_cash,'snapshots':snapshots,'fills':fills,'signals':signals,'orders':orders,'borrow_cost':borrow,
            'final_book':{'cash':cash,'equity':snapshots[-1]['equity'],'positions':dict(zip(ids,qty))},
            'assumptions':['Pair simulation starts flat with the configured research capital, independent of current paper positions/orders.',
                           'Prior-window log-ratio or OLS residual z-score; this is not a cointegration test or a pair-selection recommendation.',
                           'Entry weights are frozen until exit; both integer-share legs fill at the next synchronized open. No end-of-sample forced liquidation.',
                           'Synthetic shorting assumes borrow availability; calendar-day borrow fee is charged on previous-close short notional. No rebate or cash interest.',
                           'Entry gross weight is capped at one times NAV; exposure exceeding NAV at a later open triggers liquidation. Real broker margin rules are not modeled.']}


def paper_definition(config):
    if config.strategy_definition is not None or config.strategy in PAIR_STRATEGIES:
        return definition_from_config(config)
    return StrategyBuilder(config.strategy).definition()


def replay_single(book, datasets, config):
    from .workflow import ResearchConfig, research_backtest
    instrument = next(i for i in book['instruments'] if i['id']==config.leg_a)
    result = research_backtest(datasets[config.leg_a], ResearchConfig(
        symbol=instrument['symbol'], strategy_definition=paper_definition(config),
        strategy_id=config.strategy_id, initial_cash=config.initial_cash,
        commission_bps=config.commission_bps, slippage_bps=config.slippage_bps,
        max_weight=config.gross_weight, periods_per_year=config.periods_per_year))
    fills = result['fills']
    snapshots = result['snapshots']
    return {'starting_equity':config.initial_cash,'snapshots':snapshots,'fills':fills,
            'signals':result['signals'],'pending_signal':result['pending_signal'],
            'orders':[dict(fill, status='filled',type='market',side='buy' if fill['quantity']>0 else 'sell',instrument_id=config.leg_a) for fill in fills],
            'final_book':snapshots[-1],
            'assumptions':result['manifest']['assumptions']+[
                'Single-instrument strategy starts flat with configured capital; current holdings/orders are not replayed.']}
