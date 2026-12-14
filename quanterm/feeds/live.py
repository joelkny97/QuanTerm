"""Bounded live sessions: persistent upstream streams, snapshot transport to UI."""
from __future__ import annotations

import asyncio
from collections import OrderedDict
from copy import deepcopy
from datetime import datetime, timezone
from math import isfinite
from threading import RLock, Thread
from time import monotonic
from uuid import uuid4

from .sockets import WebSocketApiDataFeed, YahooPricingDecoder
from .workspace import ticker
from .chart_history import merge_candles, WINDOWS
from quanterm.auth.context import LOCAL_USER, owner


class TickCandles:
    """Observed-price candles; no invented trade volume or missing bars.

    Duplicate events and late events are ignored. Same timestamp/different price
    is accepted in receive order, as Yahoo has no sequence number here.
    """
    def __init__(self, seconds=60, limit=180):
        if seconds not in (15, 60, 300):
            raise ValueError('candle interval must be 15, 60 or 300 seconds')
        self.seconds, self.limit = seconds, limit
        self.capture_id = uuid4().hex
        self.rows = []
        self.last_time = None
        self.seen = set()

    def update(self, message):
        try:
            price = float(message['price'])
            stamp = datetime.fromisoformat(str(message['timestamp']).replace('Z', '+00:00'))
            if stamp.tzinfo is None or not isfinite(price) or price <= 0:
                return False
            moment = stamp.timestamp()
        except (ValueError, TypeError, KeyError, OverflowError):
            return False
        if self.last_time is not None and moment < self.last_time:
            return False
        if moment != self.last_time:
            self.seen.clear()
        if price in self.seen:
            return False
        self.seen.add(price)
        self.last_time = moment
        bucket = int(moment // self.seconds) * self.seconds
        timestamp = datetime.fromtimestamp(bucket, timezone.utc).isoformat()
        if not self.rows or self.rows[-1]['timestamp'] != timestamp:
            self.rows.append({'timestamp': timestamp, 'open': price, 'high': price, 'low': price,
                              'close': price, 'volume': None, 'tick_count': 1, 'origin':'observed',
                              'capture_id':self.capture_id, 'first_event':moment, 'last_event':moment})
            self.rows = self.rows[-self.limit:]
        else:
            row = self.rows[-1]
            row.update(high=max(row['high'], price), low=min(row['low'], price), close=price,
                       tick_count=row['tick_count'] + 1, last_event=moment)
        return True


class LiveSessions:
    """Single-process local service. Four active sessions, six feeds each.

    Browser heartbeats renew a 30-second lease. Daemon workers reconnect with
    backoff and release sockets on stop/lease expiry. Session bars are in memory.
    """
    def __init__(self, hub, feed_factory=None, history=None):
        self.history = history
        self.hub = hub
        self.feed_factory = feed_factory or (lambda symbols, config: WebSocketApiDataFeed(symbols, config['url'], decoder=YahooPricingDecoder()))
        self.lock = RLock()
        self.sessions = OrderedDict()

    def start(self, subscriptions, seconds=60, lookback=86400):
        if type(lookback) is not int or lookback not in WINDOWS:
            raise ValueError("history window must be 3600, 86400 or 432000 seconds")
        if not isinstance(subscriptions, list) or not 1 <= len(subscriptions) <= 6:
            raise ValueError('select 1–6 symbol/source pairs')
        TickCandles(seconds)
        sources = {s['id']: s for s in self.hub.sources.public()}
        items = {}
        for item in subscriptions:
            if not isinstance(item, dict):
                raise ValueError('subscriptions must be objects')
            symbol, source = ticker(item.get('symbol')), item.get('source')
            if not isinstance(source, str) or source not in sources or sources[source]['kind'] not in ('stream', 'quotes'):
                raise ValueError('select a configured stream or quote source')
            kind = sources[source]['kind']
            config = self.hub.sources.resolve(source, kind)
            key = f'{source}:{symbol}'
            if key in items:
                raise ValueError('duplicate subscription')
            items[key] = {'symbol': symbol, 'source': source, 'kind': kind, 'config': config,
                          'candles': TickCandles(seconds), 'latest': None, 'quote': None,
                          'status': 'connecting', 'error': None, 'history_rows':[],
                          'history':{'state':'loading' if self.history else 'disabled', 'message':'Loading saved history…' if self.history else 'History not configured.'}}
        with self.lock:
            if sum(s['active'] for s in self.sessions.values()) >= 4:
                raise ValueError('four live sessions are already active; stop one first')
            key = uuid4().hex
            self.sessions[key] = {'id': key, 'items': items, 'active': True, 'heartbeat': monotonic(), 'interval': seconds, 'lookback':lookback, 'owner_id': owner()}
            while len(self.sessions) > 32:
                old = next(k for k, s in self.sessions.items() if not s['active'])
                del self.sessions[old]
            Thread(target=lambda: asyncio.run(self._run(key)), daemon=True).start()
        return self.snapshot(key)

    def snapshot(self, key):
        with self.lock:
            session = self.sessions.get(key)
            if session is None or session.get('owner_id', LOCAL_USER) != owner():  # another user's session is not found
                raise KeyError(key)
            session['heartbeat'] = monotonic()
            streams = []
            now = datetime.now(timezone.utc)
            for item in session['items'].values():
                def quote_time(quote):
                    try:
                        stamp = datetime.fromisoformat(str(quote.get('timestamp')).replace('Z', '+00:00'))
                        return stamp.timestamp() if stamp.tzinfo else float('-inf')
                    except (ValueError, TypeError, OverflowError):
                        return float('-inf')
                candidates = [q for q in (item['latest'], item['quote']) if q and q.get('price') is not None]
                latest = max(candidates, key=quote_time) if candidates else None
                stamp = latest.get('timestamp') if latest else None
                try:
                    age = max(0, (now - datetime.fromisoformat(stamp.replace('Z', '+00:00'))).total_seconds())
                except (ValueError, TypeError, AttributeError):
                    age = None
                streams.append({'symbol': item['symbol'], 'source': item['source'], 'kind': item['kind'],
                                'status': item['status'], 'error': item['error'], 'latest': deepcopy(latest),
                                'quote': deepcopy(item['quote']), 'stale': age is None or age > 120,
                                'age_seconds': age, 'history':deepcopy(item['history']),
                                'rows': self.history.window(merge_candles(item['history_rows'], item['candles'].rows), session['lookback']) if self.history else deepcopy(item['candles'].rows)})
            return {'id': key, 'active': session['active'], 'interval': session['interval'], 'lookback':session['lookback'], 'streams': streams}

    def stop(self, key):
        with self.lock:
            if key not in self.sessions or self.sessions[key].get('owner_id', LOCAL_USER) != owner():
                raise KeyError(key)
            self.sessions[key]['active'] = False
        self._checkpoint(key)
        return self.snapshot(key)

    def _checkpoint(self, key):
        if not self.history:
            return
        with self.lock:
            session = self.sessions.get(key)
            if not session:
                return
            batches = [(item, merge_candles(item['history_rows'], item['candles'].rows)) for item in session['items'].values()]
        for item, rows in batches:
            if not rows:
                continue
            try:
                saved = self.history.persist(item['symbol'],item['source'],session['interval'],rows)
                with self.lock:
                    item['history_rows'] = self.history.window(saved['rows'],session['lookback'])
            except Exception:
                with self.lock:
                    item['history']['message'] = 'Could not save recent ticks; current live chart remains available.'

    def _ingest(self, key, source, message):
        with self.lock:
            session = self.sessions.get(key)
            if not session or not session['active']:
                return
            item = session['items'].get(f"{source}:{message.get('symbol')}")
            if item and item['candles'].update(message):
                item['latest'] = {k: message.get(k) for k in ('symbol', 'price', 'timestamp', 'change_percent', 'currency')}
                item.update(status='receiving', error=None)

    async def _run(self, key):
        with self.lock:
            session = self.sessions.get(key)
            if session is None:
                return
            items = session['items']
        groups = {}
        for item in items.values():
            if item['kind'] == 'stream':
                groups.setdefault(item['source'], []).append(item)

        async def stream(source, selected):
            delay = 1
            while True:
                feed = self.feed_factory([x['symbol'] for x in selected], selected[0]['config'])
                try:
                    async for message in feed:
                        self._ingest(key, source, message)
                        delay = 1
                    raise RuntimeError('stream ended')
                except asyncio.CancelledError:
                    raise
                except Exception:
                    with self.lock:
                        for item in selected:
                            item.update(status='reconnecting', error='Stream unavailable; reconnecting. Quote fallback may be delayed.')
                    await asyncio.sleep(delay)
                    delay = min(30, delay*2)
                finally:
                    feed.close()

        async def quotes():
            while True:
                requests = [{'symbol': i['symbol'], 'source': 'yahoo_quotes' if i['kind'] == 'stream' else i['source']} for i in items.values()]
                try:
                    rows = await asyncio.to_thread(self.hub.quotes, requests)
                    with self.lock:
                        if not session['active']:
                            return
                        for item, row in zip(items.values(), rows):
                            item['quote'] = row
                            if item['kind'] == 'quotes':
                                item.update(status=row.get('status', 'error'), error=row.get('error'))
                                if row.get('status') == 'ok':
                                    self._ingest(key, item['source'], row)
                except Exception:
                    with self.lock:
                        for item in items.values():
                            if item['kind'] == 'quotes':
                                item.update(status='error', error='Quote request failed; retrying.')
                await asyncio.sleep(30)

        history_slots = asyncio.Semaphore(2)
        async def warmup(item):
            if not self.history:
                return
            args = (item['symbol'], item['source'], session['interval'], session['lookback'])
            try:
                async with history_slots:
                    saved = await asyncio.to_thread(self.history.cached, *args)
                    with self.lock:
                        item['history_rows'] = saved['rows']
                        item['history'] = {'state':'refreshing', 'message':f"{len(saved['rows'])} saved bars loaded; checking historical provider…"}
                    rows, metadata = await asyncio.to_thread(self.history.refresh, *args, saved)
                    with self.lock:
                        item['history_rows'] = merge_candles(item['history_rows'], rows)
                        item['history'] = metadata
            except Exception:
                with self.lock:
                    item['history'] = {'state':'unavailable', 'message':'History unavailable; live updates continue.'}

        async def checkpoint_loop():
            while True:
                await asyncio.sleep(15)
                await asyncio.to_thread(self._checkpoint, key)

        tasks = [asyncio.create_task(stream(source, selected)) for source, selected in groups.items()]
        tasks.append(asyncio.create_task(quotes()))
        tasks.extend(asyncio.create_task(warmup(item)) for item in items.values())
        tasks.append(asyncio.create_task(checkpoint_loop()))
        try:
            while True:
                with self.lock:
                    if not session['active'] or monotonic() - session['heartbeat'] > 30:
                        session['active'] = False
                        break
                await asyncio.sleep(0.5)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await asyncio.to_thread(self._checkpoint, key)
