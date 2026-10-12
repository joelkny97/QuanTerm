"""Shared live market hub: one upstream Yahoo socket, ref-counted symbols, throttled fan-out.

Browsers subscribe through the stream service; each symbol is subscribed upstream
once no matter how many clients watch it. Ticks are coalesced per client and
flushed at most every `throttle` seconds. Symbols without stream ticks fall back
to periodic chart quotes so delayed or quiet markets still update.
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Dict, Iterable, Optional

from quanterm.core.instruments import validate_symbol

from .sockets import DEFAULT_WEBSOCKET_HEADERS, YahooPricingDecoder, websocket_connect

YAHOO_STREAM_URL = 'wss://streamer.finance.yahoo.com/?version=2'
MAX_CLIENT_SYMBOLS = 64
MAX_SYMBOLS = 200
log = logging.getLogger(__name__)

Send = Callable[[Dict[str, Any]], Awaitable[None]]


def _now() -> float:
    return datetime.now(timezone.utc).timestamp()


def normalize(message: Dict[str, Any], source: str = 'stream') -> Optional[Dict[str, Any]]:
    """Compact tick: s(ymbol), p(rice), c(hange), cp (change %), t(imestamp), src."""
    symbol, price = message.get('symbol'), message.get('price')
    if not isinstance(symbol, str) or not isinstance(price, (int, float)) or not math.isfinite(price) or price <= 0:
        return None
    tick = {'s': symbol.upper(), 'p': float(price), 't': message.get('timestamp'), 'src': source}
    for key, short in (('change', 'c'), ('change_percent', 'cp')):
        value = message.get(key)
        if isinstance(value, (int, float)) and math.isfinite(value):
            tick[short] = float(value)
    return tick


class Subscriber:
    """One browser connection. Pending ticks are coalesced per symbol until the next flush."""

    def __init__(self, send: Send, throttle: float = 0.25) -> None:
        self.send, self.throttle = send, throttle
        self.symbols: set[str] = set()
        self.pending: Dict[str, Dict[str, Any]] = {}
        self._wake = asyncio.Event()
        self._task: Optional[asyncio.Task] = None

    def push(self, tick: Dict[str, Any]) -> None:
        self.pending[tick['s']] = tick
        self._wake.set()

    def start(self) -> None:
        self._task = asyncio.ensure_future(self._flush_loop())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)

    async def _flush_loop(self) -> None:
        while True:
            await self._wake.wait()
            self._wake.clear()
            if self.pending:
                ticks, self.pending = list(self.pending.values()), {}
                try:
                    await self.send({'type': 'ticks', 'ticks': ticks})
                except Exception:
                    return
            await asyncio.sleep(self.throttle)


class MarketHub:
    def __init__(self, *, connect: Optional[Callable[..., Any]] = None, url: str = YAHOO_STREAM_URL,
                 poll: Optional[Callable[[list[str]], Iterable[Dict[str, Any]]]] = None,
                 poll_every: float = 30.0, quiet_after: float = 60.0, throttle: float = 0.25,
                 persist: Optional[Callable[[list[Dict[str, Any]]], None]] = None, persist_every: float = 15.0) -> None:
        self._connect = connect or websocket_connect
        self.url, self.throttle = url, throttle
        self._decoder = YahooPricingDecoder()
        self._poll, self.poll_every, self.quiet_after = poll, poll_every, quiet_after
        self._persist, self.persist_every = persist, persist_every
        self.clients: set[Subscriber] = set()
        self.refs: Dict[str, set[Subscriber]] = {}
        self.last: Dict[str, Dict[str, Any]] = {}
        self._stream_seen: Dict[str, float] = {}
        self._dirty: set[str] = set()
        self._ws: Any = None
        self._upstream_symbols: set[str] = set()
        self._wanted = asyncio.Event()
        self._changed = asyncio.Event()
        self.status = 'idle'

    # Client management -------------------------------------------------
    def attach(self, send: Send) -> Subscriber:
        client = Subscriber(send, self.throttle)
        self.clients.add(client)
        client.start()
        return client

    async def detach(self, client: Subscriber) -> None:
        await self.unsubscribe(client, list(client.symbols))
        self.clients.discard(client)
        await client.stop()

    async def subscribe(self, client: Subscriber, symbols: Iterable[Any]) -> list[str]:
        wanted = [validate_symbol(value) for value in symbols]
        if len(client.symbols | set(wanted)) > MAX_CLIENT_SYMBOLS:
            raise ValueError(f'subscribe to at most {MAX_CLIENT_SYMBOLS} symbols per connection')
        if len(set(self.refs) | set(wanted)) > MAX_SYMBOLS:
            raise ValueError('the market hub is at its symbol limit')
        for symbol in wanted:
            client.symbols.add(symbol)
            self.refs.setdefault(symbol, set()).add(client)
            if symbol in self.last:
                client.pending[symbol] = self.last[symbol]
        if client.pending:
            client._wake.set()
        await self._sync()
        return wanted

    async def unsubscribe(self, client: Subscriber, symbols: Iterable[Any]) -> None:
        for value in symbols:
            symbol = validate_symbol(value)
            client.symbols.discard(symbol)
            watchers = self.refs.get(symbol)
            if watchers is not None:
                watchers.discard(client)
                if not watchers:
                    del self.refs[symbol]
        await self._sync()

    async def broadcast(self, event: Dict[str, Any]) -> None:
        """Send a non-tick event (job progress, signals, status) to every client immediately."""
        await asyncio.gather(*(client.send(event) for client in list(self.clients)), return_exceptions=True)

    # Tick ingestion ----------------------------------------------------
    def ingest(self, message: Dict[str, Any], source: str = 'stream') -> Optional[Dict[str, Any]]:
        tick = normalize(message, source)
        if tick is None or tick['s'] not in self.refs:
            return None
        previous = self.last.get(tick['s'])
        if source == 'poll' and previous and previous['src'] == 'stream' and _now() - self._stream_seen.get(tick['s'], 0) < self.quiet_after:
            return None  # A fresher stream price wins over a polled snapshot.
        if previous and 'cp' not in tick and 'cp' in previous:
            tick['cp'], tick['c'] = previous['cp'], previous.get('c')
        if source == 'stream':
            self._stream_seen[tick['s']] = _now()
        self.last[tick['s']] = tick
        self._dirty.add(tick['s'])
        for client in self.refs[tick['s']]:
            client.push(tick)
        return tick

    # Upstream ----------------------------------------------------------
    def _set_status(self, status: str) -> None:
        if status != self.status:
            self.status = status
            asyncio.ensure_future(self.broadcast(self.status_event()))

    def status_event(self) -> Dict[str, Any]:
        return {'type': 'status', 'upstream': self.status, 'symbols': len(self.refs), 'clients': len(self.clients)}

    async def _sync(self) -> None:
        wanted = set(self.refs)
        if wanted:
            self._wanted.set()
        else:
            self._wanted.clear()
        self._changed.set()
        ws = self._ws
        if ws is None:
            return
        add, remove = sorted(wanted - self._upstream_symbols), sorted(self._upstream_symbols - wanted)
        try:
            if add:
                await ws.send(json.dumps({'subscribe': add}))
            if remove:
                await ws.send(json.dumps({'unsubscribe': remove}))
            self._upstream_symbols = wanted
            if not wanted:
                await ws.close()
        except Exception:
            log.warning('Upstream subscription update failed; reconnecting', exc_info=True)

    async def _upstream(self) -> None:
        delay = 1.0
        while True:
            await self._wanted.wait()
            try:
                self._set_status('connecting')
                async with self._connect(self.url, headers=dict(DEFAULT_WEBSOCKET_HEADERS)) as ws:
                    self._ws, self._upstream_symbols = ws, set()
                    await self._sync()
                    self._set_status('connected')
                    delay = 1.0
                    async for raw in ws:
                        message = self._decoder.decode(raw)
                        self.ingest(message, 'stream')
                self._set_status('idle' if not self.refs else 'reconnecting')
            except asyncio.CancelledError:
                raise
            except Exception:
                log.info('Upstream stream unavailable; retrying in %.0fs', delay)
                self._set_status('reconnecting')
                await asyncio.sleep(delay)
                delay = min(30.0, delay * 2)
            finally:
                self._ws, self._upstream_symbols = None, set()

    async def _poll_loop(self) -> None:
        while True:
            self._changed.clear()
            quiet = [symbol for symbol in list(self.refs) if _now() - self._stream_seen.get(symbol, 0) >= self.quiet_after][:24]
            if quiet and self._poll is not None:
                try:
                    for quote in await asyncio.to_thread(lambda: list(self._poll(quiet))):
                        self.ingest(quote, 'poll')
                except Exception:
                    log.warning('Quote fallback failed', exc_info=True)
            try:
                # Poll soon after new subscriptions so first prices arrive quickly.
                await asyncio.wait_for(self._changed.wait(), timeout=self.poll_every)
                await asyncio.sleep(0.2)
            except asyncio.TimeoutError:
                pass

    async def _persist_loop(self) -> None:
        while True:
            await asyncio.sleep(self.persist_every)
            if self._persist and self._dirty:
                ticks, self._dirty = [self.last[s] for s in self._dirty if s in self.last], set()
                try:
                    await asyncio.to_thread(self._persist, ticks)
                except Exception:
                    log.warning('Unable to persist last prices', exc_info=True)

    async def run(self) -> None:
        tasks = [asyncio.ensure_future(job) for job in (self._upstream(), self._poll_loop(), self._persist_loop())]
        try:
            await asyncio.gather(*tasks)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
