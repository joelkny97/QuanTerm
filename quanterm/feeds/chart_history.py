"""Saved/provider intraday warm-up and timestamp-safe candle merging."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from math import isfinite

from .api import DEFAULT_PROVIDER_REGISTRY
from quanterm.storage.research import _pack, _unpack
from quanterm.auth.context import owner

WINDOWS = (3600, 86400, 432000)
MAX_ROWS = 3000


def epoch(value):
    stamp = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    if stamp.tzinfo is None:
        raise ValueError('intraday timestamps must include timezone')
    return stamp.timestamp()


def merge_candles(*collections):
    """Completed provider bars win over partial observed bars at the same time.

    Observed windows keep their earliest open and latest close. Count is unknown
    for overlapping captures from different sessions; it is never double-counted.
    """
    rows = {}
    for collection in collections:
        for incoming in collection:
            row = deepcopy(incoming)
            key = row['timestamp']
            old = rows.get(key)
            if old is None or row.get('origin') == 'historical':
                rows[key] = row
            elif old.get('origin') == 'historical':
                continue
            elif old.get('capture_id') == row.get('capture_id'):
                rows[key] = row if row.get('last_event', 0) >= old.get('last_event', 0) else old
            else:
                first = min((old, row), key=lambda r: r.get('first_event', 0))
                last = max((old, row), key=lambda r: r.get('last_event', 0))
                disjoint = old.get('last_event', 0) < row.get('first_event', 0) or row.get('last_event', 0) < old.get('first_event', 0)
                count = (old['tick_count'] + row['tick_count']) if disjoint and old.get('tick_count') is not None and row.get('tick_count') is not None else None
                rows[key] = {**last, 'open':first['open'], 'close':last['close'], 'high':max(old['high'],row['high']),
                             'low':min(old['low'],row['low']), 'first_event':first.get('first_event'), 'tick_count':count,
                             'capture_id':'merged', 'volume':None}
    return sorted(rows.values(), key=lambda r: r['timestamp'])[-MAX_ROWS:]


class ChartHistory:
    def __init__(self, store, sources, provider_registry=None, clock=None):
        self.store, self.sources = store, sources
        self.registry = provider_registry or DEFAULT_PROVIDER_REGISTRY
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        with store.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS live_chart_history (symbol TEXT, source TEXT, seconds INTEGER, body BLOB NOT NULL, PRIMARY KEY(symbol,source,seconds))')

    def history_source(self, source):
        """The same provider's history source for warming up a live chart (None when the provider has none)."""
        from quanterm.datasources import catalog
        provider = catalog.SOURCES[source].provider
        return next((item.id for item in catalog.sources_for('history') if item.provider == provider), None)

    def normalize(self, rows, seconds, *, historical):
        now = self.clock().timestamp()
        result = []
        for item in rows:
            try:
                moment = epoch(item['timestamp'])
                if moment > now or (historical and moment + seconds > now):
                    continue  # do not mistake a forming provider bar for complete history
                values = {key: float(item[key]) for key in ('open','high','low','close')}
                if not all(isfinite(v) and v > 0 for v in values.values()) or values['low'] > min(values['open'],values['close']) or values['high'] < max(values['open'],values['close']):
                    continue
                volume = item.get('volume')
                volume = float(volume) if volume is not None else None
                if volume is not None and (not isfinite(volume) or volume < 0):
                    volume = None
                stamp = datetime.fromtimestamp(int(moment//seconds)*seconds, timezone.utc).isoformat()
                result.append({**item, **values, 'timestamp':stamp, 'volume':volume,
                               'origin':'historical' if historical else item.get('origin','observed')})
            except (KeyError, ValueError, TypeError, OverflowError):
                continue
        return result

    def cached(self, symbol, source, seconds, lookback):
        history_source = self.history_source(source)
        with self.store.connect() as db:
            cached = db.execute('SELECT body FROM live_chart_history WHERE symbol=? AND source=? AND seconds=?', (symbol,source,seconds)).fetchone()
            # Saved downloads use their explicit interval; daily bars never seed intraday charts.
            documents = db.execute("SELECT body FROM datasets WHERE symbol=? AND source=? AND kind='ohlcv' AND owner_id=? ORDER BY created_at DESC LIMIT 20", (symbol,history_source,owner())).fetchall()
        data = _unpack(cached[0]) if cached else {'rows':[]}
        saved = []
        expected = {15:'15s',60:'1m',300:'5m'}[seconds]
        for document in reversed(documents):
            document = _unpack(document[0])
            if document.get('interval') == expected:
                saved.extend(self.normalize(document['rows'], seconds, historical=True))
        data['rows'] = self.window(merge_candles(self.normalize(data['rows'],seconds,historical=False),saved),lookback)
        return data

    def window(self, rows, lookback):
        start = self.clock().timestamp()-lookback
        return [r for r in rows if start <= epoch(r['timestamp']) <= self.clock().timestamp()][-MAX_ROWS:]

    def persist(self, symbol, source, seconds, rows, metadata=None):
        with self.store.connect() as db:
            self.store.begin_write(db, 'live_chart_history')
            previous = db.execute('SELECT body FROM live_chart_history WHERE symbol=? AND source=? AND seconds=?',(symbol,source,seconds)).fetchone()
            data = _unpack(previous[0]) if previous else {'rows':[]}
            data['rows'] = self.window(merge_candles(data['rows'],rows),max(WINDOWS))
            if metadata:
                data.update(metadata)
            db.execute('INSERT INTO live_chart_history VALUES (?,?,?,?) ON CONFLICT(symbol,source,seconds) DO UPDATE SET body=excluded.body', (symbol,source,seconds,_pack(data)))
        return data

    def refresh(self, symbol, source, seconds, lookback, saved):
        now = self.clock()
        begin = now - timedelta(seconds=lookback)
        if seconds == 15:
            return saved['rows'], {'state':'saved_only', 'message':'15-second history uses recorded ticks only; providers do not supply this resolution.'}
        if saved.get('fetched_at',0) >= now.timestamp()-300 and saved.get('requested_start',float('inf')) <= begin.timestamp():
            return saved['rows'], {'state':'saved', 'message':'Using recent saved history; provider refresh cached for five minutes.'}
        name = self.history_source(source)
        try:
            config = self.sources.resolve(name,'history')
            if config['provider'] == 'alpha_vantage':
                config.update(history_function='TIME_SERIES_INTRADAY', outputsize='full')
            provider = self.registry.get(config['provider'])
            rows = list(provider.fetch_ohlcv(symbol=symbol,start=begin,end=now,timeframe={60:'1m',300:'5m'}[seconds],config=config,timeout=8,max_retries=0))
            completed = self.window(self.normalize(rows,seconds,historical=True),lookback)
            if not completed:
                raise ValueError('no completed intraday bars in the requested window')
            stored = self.persist(symbol,source,seconds,completed,{'fetched_at':now.timestamp(),'requested_start':begin.timestamp()})
            return self.window(stored['rows'],lookback), {'state':'provider', 'source':name, 'message':f'Completed {seconds//60}-minute history loaded and saved. Up to {MAX_ROWS:,} bars retained.'}
        except Exception:
            # A failed provider must not discard an offline saved chart or stop ticks.
            return saved['rows'], {'state':'saved_fallback' if saved['rows'] else 'unavailable',
                                  'source':name, 'message':'Historical provider unavailable or empty for this window; retaining saved candles and live updates.'}
