import pytest
from quanterm.feeds.research import DailyBarFeed
from quanterm.strategies import DonchianBreakout, BollingerMeanReversion, RSIMeanReversion
from quanterm.research import ResearchConfig, research_backtest


def bars(prices):
    return tuple(DailyBarFeed([{'symbol':'TEST', 'timestamp':f'2026-01-{i+1:02}', 'open':p, 'high':p+0.1, 'low':p-0.1, 'close':p, 'volume':100} for i,p in enumerate(prices)], symbol='TEST'))


@pytest.mark.parametrize('strategy,prices,expected', [
    (DonchianBreakout(2), [10,11,12,11,9], [None,None,1,1,0]),
    (BollingerMeanReversion(2, 1, 0), [10,11,8,12], [None,None,1,0]),
    (RSIMeanReversion(2), [12,11,10,11,12], [None,None,1,1,0]),
])
def test_signals_warmup_and_reset(strategy, prices, expected):
    def run(): return [s.target_weight if (s := strategy.on_bar(b)) else None for b in bars(prices)]
    assert run() == expected
    strategy.reset()
    assert run() == expected


@pytest.mark.parametrize('name', ['donchian','bollinger','rsi'])
def test_research_strategies_use_next_open(name, daily_rows):
    report = research_backtest(daily_rows, ResearchConfig(symbol='TEST', strategy=name, lookback=2, fast=1, slow=2))
    assert report['manifest']['config']['strategy'] == name
    assert len(report['signals']) == len(daily_rows)-2
    for fill in report['fills']:
        assert fill['timestamp'] > report['signals'][0]['decision_time']
