import asyncio
import time
from threading import Event
import pytest
from quanterm.feeds.live import LiveSessions, TickCandles
from quanterm.feeds.sources import ApiDataSources


def test_candles_deduplicate_and_reject_late_ticks():
    book = TickCandles(60, limit=2)
    def tick(stamp, price):
        return book.update({'timestamp': f'2026-09-16T14:{stamp}+00:00', 'price':price})
    assert tick('00:00', 100)
    assert tick('00:10', 102)
    assert not tick('00:10', 102)
    assert not tick('00:05', 80)
    assert tick('00:20', 99)
    assert {k:v for k,v in book.rows[0].items() if k not in ('origin','capture_id','first_event','last_event')} == {'timestamp':'2026-09-16T14:00:00+00:00','open':100,'high':102,'low':99,'close':99,'volume':None,'tick_count':3}
    tick('01:00', 105)
    tick('03:00', 106)
    assert len(book.rows) == 2
    assert book.rows[-1]['timestamp'].endswith('14:03:00+00:00')
    assert not book.update({'timestamp':'invalid','price':100})
    assert not book.update({'timestamp':'2026-01-01','price':100})


def test_persistent_subscription_stop_and_idle_cleanup():
    connected, closed = Event(), Event()
    class Hub:
        sources = ApiDataSources()
        def quotes(self, items):
            return [{'symbol':i['symbol'], 'status':'error'} for i in items]
    class Feed:
        async def __aiter__(self):
            connected.set()
            try:
                yield {'symbol':'AMZN','price':100,'timestamp':'2026-09-16T14:00:00Z'}
                await asyncio.Event().wait()
            finally:
                closed.set()
        def close(self): pass
    service = LiveSessions(Hub(), lambda symbols, config: Feed())
    session = service.start([{'symbol':'AMZN','source':'yahoo_stream'}])
    assert connected.wait(2)
    end = time.monotonic()+2
    while not service.snapshot(session['id'])['streams'][0]['rows'] and time.monotonic()<end:
        time.sleep(.01)
    assert service.snapshot(session['id'])['streams'][0]['rows'][0]['close'] == 100
    with service.lock:
        service.sessions[session['id']]['items']['yahoo_stream:AMZN']['quote'] = {'price':101,'timestamp':'2026-09-16T14:01:00Z'}
    assert service.snapshot(session['id'])['streams'][0]['latest']['price'] == 101
    assert service.stop(session['id'])['active'] is False
    assert closed.wait(2)
    connected.clear(); closed.clear()
    other = service.start([{'symbol':'AMZN','source':'yahoo_stream'}])
    assert connected.wait(2)
    with service.lock:
        service.sessions[other['id']]['heartbeat'] -= 31
    assert closed.wait(2)
    assert not service.snapshot(other['id'])['active']
    with pytest.raises(ValueError): service.start([{'symbol':'AMZN','source':'yahoo_daily'}])
    with pytest.raises(ValueError): service.start([{'symbol':'AMZN','source':'yahoo_stream'}]*2)
