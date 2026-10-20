"""WebSocket service for live prices and job/signal events.

Protocol (JSON text frames):
  client → server  {"op": "sub" | "unsub", "symbols": ["^GSPC", "AAPL"]} · {"op": "ping"}
  server → client  {"type": "ticks", "ticks": [{"s", "p", "c", "cp", "t", "src"}]}
                   {"type": "status", "upstream", "symbols", "clients"} · {"type": "job", ...}
                   {"type": "signal", "armed_id", "symbol", "session", "target_weight", "action", ...}
                   {"type": "error", "message"} · {"type": "pong"}

Run: python -m services.stream.server  (QUANTERM_STREAM_HOST / QUANTERM_STREAM_PORT, default 127.0.0.1:5002)
With a research database configured, the service also evaluates armed strategies every
QUANTERM_SIGNAL_EVERY seconds (default 300; 0 disables) and pushes new signals to clients.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
from http import HTTPStatus
from typing import Any, Dict, Optional
from urllib.parse import urlsplit

from websockets.asyncio.server import ServerConnection, serve

from quanterm.feeds.hub import MarketHub

log = logging.getLogger('quanterm.stream')
MAX_CLIENTS = 200
LOCAL_HOSTS = {'127.0.0.1', 'localhost', '::1', '[::1]'}


def allowed_origin(origin: Optional[str], extra: frozenset = frozenset()) -> bool:
    """Browsers must come from a local page or an explicitly configured origin."""
    if origin is None:
        return True  # Non-browser clients (CLI, tests) send no Origin header.
    return origin in extra or (urlsplit(origin).hostname or '') in LOCAL_HOSTS


class StreamServer:
    def __init__(self, hub: MarketHub, *, origins: frozenset = frozenset(), max_clients: int = MAX_CLIENTS) -> None:
        self.hub, self.origins, self.max_clients = hub, origins, max_clients

    def process_request(self, connection: ServerConnection, request: Any) -> Any:
        if not allowed_origin(request.headers.get('Origin'), self.origins):
            return connection.respond(HTTPStatus.FORBIDDEN, 'Origin not allowed\n')
        if len(self.hub.clients) >= self.max_clients:
            return connection.respond(HTTPStatus.SERVICE_UNAVAILABLE, 'Too many stream clients\n')
        return None

    async def handler(self, websocket: ServerConnection) -> None:
        async def send(message: Dict[str, Any]) -> None:
            await websocket.send(json.dumps(message, separators=(',', ':')))
        client = self.hub.attach(send)
        try:
            await send(self.hub.status_event())
            async for raw in websocket:
                try:
                    message = json.loads(raw)
                    op = message.get('op') if isinstance(message, dict) else None
                    symbols = message.get('symbols', []) if isinstance(message, dict) else []
                    if op in ('sub', 'unsub') and not isinstance(symbols, list):
                        raise ValueError('symbols must be a list')
                    if op == 'sub':
                        await self.hub.subscribe(client, symbols)
                    elif op == 'unsub':
                        await self.hub.unsubscribe(client, symbols)
                    elif op == 'ping':
                        await send({'type': 'pong'})
                    else:
                        raise ValueError('unknown operation')
                except (ValueError, TypeError) as exc:
                    await send({'type': 'error', 'message': str(exc)})
        finally:
            await self.hub.detach(client)


async def forward_events(hub: MarketHub, url: str) -> None:
    """Relay job/signal events published by the API and workers to every client."""
    from redis.asyncio import Redis
    from quanterm.tasks.events import CHANNEL
    delay = 1.0
    while True:
        try:
            client = Redis.from_url(url)
            async with client.pubsub() as pubsub:
                await pubsub.subscribe(CHANNEL)
                delay = 1.0
                async for message in pubsub.listen():
                    if message.get('type') == 'message':
                        await hub.broadcast(json.loads(message['data']))
        except asyncio.CancelledError:
            raise
        except Exception:
            log.info('Event relay unavailable; retrying in %.0fs', delay)
            await asyncio.sleep(delay)
            delay = min(30.0, delay * 2)


async def signal_loop(hub: MarketHub, every: float, run_due: Optional[Any] = None) -> None:
    """Evaluate armed strategies periodically and broadcast new signals directly (no Redis needed)."""
    if run_due is None:
        from quanterm.live.signals import LiveSignals
        from quanterm.options.service import OptionsMetricsService
        from quanterm.tasks.worker import worker_store
        from quanterm.news.service import NewsService
        live, options, news = LiveSignals(worker_store()), OptionsMetricsService(worker_store()), NewsService(worker_store())

        def run_due():
            # Options metrics are captured once per session after the close (no-op otherwise);
            # news and social items for tracked symbols refresh hourly so their history accumulates.
            options.capture_due()
            try:
                news.capture_due()
            except Exception:
                log.warning('News capture failed', exc_info=True)
            return live.run_due()
    while True:
        try:
            for signal in await asyncio.to_thread(run_due):
                await hub.broadcast({'type': 'signal', **signal})
        except asyncio.CancelledError:
            raise
        except Exception:
            log.warning('Live signal evaluation failed', exc_info=True)
        await asyncio.sleep(every)


def default_hub() -> MarketHub:
    from quanterm.feeds.markets import MarketBoard
    board = MarketBoard()
    store = None
    if os.environ.get('DATABASE_URL') or os.environ.get('QUANTERM_DB_PATH'):
        from quanterm.tasks.worker import worker_store
        store = worker_store()

    def poll(symbols):
        for symbol in symbols:
            snap = board.snapshot(symbol)
            if snap.get('status') in ('ok', 'stale'):
                yield {'symbol': symbol, **snap}

    def persist(ticks):
        store.save_quotes([{'symbol': t['s'], 'source': 'yahoo_stream', 'price': t['p'], 'change_percent': t.get('cp'), 'timestamp': t['t'], 'status': 'ok'} for t in ticks if t.get('t')])

    return MarketHub(poll=poll, persist=persist if store else None)


async def serve_forever(host: str, port: int, hub: Optional[MarketHub] = None, origins: frozenset = frozenset(), events_url: Optional[str] = None) -> None:
    hub = hub or default_hub()
    server = StreamServer(hub, origins=origins)
    tasks = [asyncio.ensure_future(hub.run())]
    if events_url and events_url.startswith(('redis://', 'rediss://')):
        tasks.append(asyncio.ensure_future(forward_events(hub, events_url)))
    else:
        # Without Redis there is no Celery beat to evaluate signals, so the stream service does it.
        every = float(os.environ.get('QUANTERM_SIGNAL_EVERY', 300))
        if every > 0 and (os.environ.get('DATABASE_URL') or os.environ.get('QUANTERM_DB_PATH')):
            tasks.append(asyncio.ensure_future(signal_loop(hub, every)))
    async with serve(server.handler, host, port, process_request=server.process_request, max_size=64 * 1024, ping_interval=20):
        log.info('Market stream listening on ws://%s:%s', host, port)
        await asyncio.gather(*tasks)


def main() -> None:
    logging.basicConfig(level=os.environ.get('QUANTERM_LOG_LEVEL', 'INFO'))
    origins = frozenset(value.strip() for value in os.environ.get('QUANTERM_STREAM_ORIGINS', '').split(',') if value.strip())
    asyncio.run(serve_forever(os.environ.get('QUANTERM_STREAM_HOST', '127.0.0.1'), int(os.environ.get('QUANTERM_STREAM_PORT', 5002)),
                              origins=origins, events_url=os.environ.get('QUANTERM_BROKER_URL')))


if __name__ == '__main__':
    main()
