from datetime import datetime, timezone
from types import SimpleNamespace
import pytest
from quanterm.feeds.chart_history import ChartHistory, merge_candles
from quanterm.feeds.live import TickCandles
from quanterm.feeds.sources import ApiDataSources
from quanterm.storage.research import ResearchStore

NOW = datetime(2026,9,16,12,0,tzinfo=timezone.utc)


def bar(stamp='2026-09-16T11:55:00Z', **extra):
    return {'timestamp':stamp,'open':100,'high':102,'low':99,'close':101,'volume':500,**extra}


class Provider:
    def __init__(self): self.calls=[]; self.fail=False
    def fetch_ohlcv(self, **kwargs):
        self.calls.append(kwargs)
        if self.fail: raise RuntimeError('offline')
        return [bar(),bar('2026-09-16T11:59:00Z'),bar('2026-09-16T12:00:00Z')]


def service(tmp_path):
    store=ResearchStore(tmp_path/'history.sqlite3')
    provider=Provider()
    history=ChartHistory(store,ApiDataSources(),SimpleNamespace(get=lambda _:provider),clock=lambda:NOW)
    return store,provider,history


def test_provider_warmup_filters_forming_bars_and_reuses_saved_data(tmp_path):
    store,provider,history=service(tmp_path)
    saved=history.cached('AMZN','yahoo_stream',60,3600)
    rows,status=history.refresh('AMZN','yahoo_stream',60,3600,saved)
    assert len(rows)==2
    assert status['state']=='provider'
    assert all(row['origin']=='historical' for row in rows)
    assert provider.calls[0]['timeframe']=='1m'
    assert (provider.calls[0]['end']-provider.calls[0]['start']).total_seconds()==3600
    assert all(row['timestamp'] < NOW.isoformat() for row in rows)
    saved=history.cached('AMZN','yahoo_stream',60,3600)
    again,status=history.refresh('AMZN','yahoo_stream',60,3600,saved)
    assert again==rows and status['state']=='saved'
    assert len(provider.calls)==1
    provider.fail=True
    saved=history.cached('AMZN','yahoo_stream',60,432000)
    fallback,status=history.refresh('AMZN','yahoo_stream',60,432000,saved)
    assert fallback==rows and status['state']=='saved_fallback'
    assert len(provider.calls)==2
    restored=ChartHistory(ResearchStore(store.path),ApiDataSources(),clock=lambda:NOW)
    assert restored.cached('AMZN','yahoo_stream',60,3600)['rows']==rows


def test_saved_downloads_match_symbol_source_and_resolution(tmp_path):
    store,provider,history=service(tmp_path)
    for symbol,source,interval,close in [('AMZN','yahoo_daily','1m',101),('AMZN','yahoo_daily','5m',102),('AMZN','alpha_history','1m',99),('AAPL','yahoo_daily','1m',100)]:
        store.save_dataset({'symbol':symbol,'interval':interval,'rows':[bar(close=close)]},source=source,kind='ohlcv')
    assert history.cached('AMZN','yahoo_stream',60,3600)['rows'][0]['close']==101
    assert history.cached('AMZN','yahoo_stream',300,3600)['rows'][0]['close']==102
    assert history.cached('AMZN','yahoo_stream',15,3600)['rows']==[]
    rows,status=history.refresh('AMZN','yahoo_stream',15,3600,{'rows':[]})
    assert rows==[] and status['state']=='saved_only' and not provider.calls


def test_merging_does_not_double_count_or_overwrite_complete_history():
    ticks=TickCandles(60)
    ticks.update({'price':100,'timestamp':'2026-09-16T11:55:01Z'})
    ticks.update({'price':102,'timestamp':'2026-09-16T11:55:02Z'})
    merged=merge_candles(ticks.rows,ticks.rows)
    assert len(merged)==1 and merged[0]['tick_count']==2
    other=TickCandles(60)
    other.update({'price':103,'timestamp':'2026-09-16T11:55:03Z'})
    combined=merge_candles(merged,other.rows)[0]
    assert (combined['open'],combined['high'],combined['close'],combined['tick_count'])==(100,103,103,3)
    complete=bar('2026-09-16T11:55:00+00:00',origin='historical')
    assert merge_candles([complete],other.rows)==[complete]
    assert merge_candles(other.rows,[complete])==[complete]


def test_observed_history_is_saved_for_fifteen_second_candles(tmp_path):
    _,_,history=service(tmp_path)
    candles=TickCandles(15)
    candles.update({'price':100,'timestamp':'2026-09-16T11:59:31Z'})
    history.persist('AMZN','yahoo_stream',15,candles.rows)
    saved=history.cached('AMZN','yahoo_stream',15,3600)
    assert saved['rows'][0]['close']==100
    assert saved['rows'][0]['volume'] is None
    assert saved['rows'][0]['tick_count']==1
    assert history.cached('AMZN','yahoo_stream',60,3600)['rows']==[]


def test_session_merges_warmup_and_live_then_persists_on_stop(tmp_path):
    import asyncio
    import time
    from threading import Event
    from quanterm.feeds.live import LiveSessions
    store,provider,history=service(tmp_path)
    closed=Event()
    class Hub:
        sources=ApiDataSources()
        def quotes(self,items):return [{'symbol':i['symbol'],'status':'error'} for i in items]
    class Feed:
        async def __aiter__(self):
            try:
                yield {'symbol':'AMZN','price':103,'timestamp':'2026-09-16T12:00:00Z'}
                await asyncio.Event().wait()
            finally:closed.set()
        def close(self):pass
    live=LiveSessions(Hub(),lambda symbols,config:Feed(),history=history)
    session=live.start([{'symbol':'AMZN','source':'yahoo_stream'}],60,3600)
    end=time.monotonic()+3
    while time.monotonic()<end:
        stream=live.snapshot(session['id'])['streams'][0]
        if stream['history']['state']=='provider' and len(stream['rows'])==3:break
        time.sleep(.01)
    else: pytest.fail('history warm-up did not finish')
    assert stream['rows'][-1]['close']==103
    assert stream['rows'][0]['volume']==500
    assert stream['rows'][-1]['volume'] is None
    live.stop(session['id'])
    assert closed.wait(2)
    cached=history.cached('AMZN','yahoo_stream',60,3600)
    assert len(cached['rows'])==3
    assert cached['rows'][-1]['tick_count']==1
