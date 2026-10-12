"""Shared market hub: ref-counted upstream subscriptions, coalesced fan-out and the WebSocket service."""
import asyncio
import json

import pytest

from quanterm.feeds.hub import MarketHub, normalize
from services.stream.server import StreamServer, allowed_origin


class FakeUpstream:
    """Stands in for the Yahoo socket: records subscribe messages and replays queued frames."""

    def __init__(self) -> None:
        self.sent: list[dict] = []
        self.frames: asyncio.Queue = asyncio.Queue()
        self.connections = 0

    def __call__(self, url, headers):
        upstream = self

        class Connection:
            async def __aenter__(self):
                upstream.connections += 1
                return self
            async def __aexit__(self, *exc):
                return False
            async def send(self, text):
                upstream.sent.append(json.loads(text))
            async def close(self):
                await upstream.frames.put(None)
            def __aiter__(self):
                return self
            async def __anext__(self):
                frame = await upstream.frames.get()
                if frame is None:
                    raise StopAsyncIteration
                return frame
        return Connection()

    async def tick(self, symbol: str, price: float, **extra) -> None:
        await self.frames.put(json.dumps({**extra, 'symbol': symbol, 'price': price, 'timestamp': '2026-10-12T14:00:00+00:00'}))


async def settle(seconds: float = 0.05) -> None:
    await asyncio.sleep(seconds)


def test_normalize_rejects_bad_prices() -> None:
    assert normalize({'symbol': 'aapl', 'price': 10, 'change_percent': 1.5})['cp'] == 1.5
    assert normalize({'symbol': 'AAPL', 'price': float('nan')}) is None
    assert normalize({'symbol': 'AAPL', 'price': -1}) is None


def test_hub_refcounts_symbols_and_coalesces_ticks() -> None:
    async def scenario():
        upstream = FakeUpstream()
        polled = []
        hub = MarketHub(connect=upstream, throttle=0.05, poll=lambda symbols: polled.extend(symbols) or [], poll_every=60)
        runner = asyncio.ensure_future(hub.run())
        a_msgs, b_msgs = [], []
        async def a_send(message): a_msgs.append(message)
        async def b_send(message): b_msgs.append(message)
        a, b = hub.attach(a_send), hub.attach(b_send)
        await hub.subscribe(a, ['^gspc', 'AAPL'])
        await hub.subscribe(b, ['AAPL'])
        await settle()
        assert upstream.connections == 1, 'one upstream socket for every client'
        assert sorted(upstream.sent[0]['subscribe']) == ['AAPL', '^GSPC']
        assert sorted(polled) == ['AAPL', '^GSPC'], 'quiet symbols use the quote fallback'
        for price in (101, 102, 103):
            await upstream.tick('AAPL', price, change_percent=1.0)
        await upstream.tick('MSFT', 50)  # not subscribed: ignored
        await settle(0.2)
        a_ticks = [t for m in a_msgs if m['type'] == 'ticks' for t in m['ticks']]
        assert a_ticks[-1]['p'] == 103 and len(a_ticks) < 3, 'bursts are coalesced to the latest price'
        assert any(t['s'] == 'AAPL' for m in b_msgs if m['type'] == 'ticks' for t in m['ticks'])
        assert 'MSFT' not in hub.last
        await hub.unsubscribe(a, ['AAPL'])
        assert 'AAPL' in hub.refs, 'still watched by b'
        await hub.detach(b)
        await settle()
        assert {'unsubscribe': ['AAPL']} in upstream.sent
        late = []
        async def late_send(message): late.append(message)
        c = hub.attach(late_send)
        await hub.subscribe(c, ['^GSPC', 'AAPL'])
        await upstream.tick('^GSPC', 5000)
        await settle(0.2)
        assert {t['s'] for m in late if m['type'] == 'ticks' for t in m['ticks']} >= {'AAPL', '^GSPC'}, 'new clients get the last known price'
        with pytest.raises(ValueError):
            await hub.subscribe(c, ['bad;symbol'])
        await hub.detach(a); await hub.detach(c)
        runner.cancel()
        await asyncio.gather(runner, return_exceptions=True)
    asyncio.run(scenario())


def test_stream_service_protocol_and_origin_policy() -> None:
    from websockets.asyncio.client import connect
    from websockets.asyncio.server import serve
    from websockets.exceptions import InvalidStatus

    assert allowed_origin('http://localhost:3000') and allowed_origin('http://127.0.0.1:3300') and allowed_origin(None)
    assert not allowed_origin('https://evil.example') and allowed_origin('https://desk.example', frozenset({'https://desk.example'}))

    async def scenario():
        upstream = FakeUpstream()
        hub = MarketHub(connect=upstream, throttle=0.02, poll_every=60)
        server = StreamServer(hub)
        runner = asyncio.ensure_future(hub.run())
        async with serve(server.handler, '127.0.0.1', 0, process_request=server.process_request) as ws_server:
            port = ws_server.sockets[0].getsockname()[1]
            url = f'ws://127.0.0.1:{port}'
            with pytest.raises(InvalidStatus):
                async with connect(url, origin='https://evil.example'):
                    pass
            async with connect(url, origin='http://localhost:3000') as ws:
                assert json.loads(await ws.recv())['type'] == 'status'
                await ws.send(json.dumps({'op': 'sub', 'symbols': ['EURUSD=X']}))
                await settle()
                await upstream.tick('EURUSD=X', 1.12)
                messages = []
                while not any(m.get('type') == 'ticks' for m in messages):
                    messages.append(json.loads(await asyncio.wait_for(ws.recv(), 2)))
                tick = next(m for m in messages if m['type'] == 'ticks')['ticks'][0]
                assert tick['s'] == 'EURUSD=X' and tick['p'] == pytest.approx(1.12)
                await ws.send(json.dumps({'op': 'sub', 'symbols': 'AAPL'}))
                await ws.send('not json')
                errors = []
                while len(errors) < 2:
                    message = json.loads(await asyncio.wait_for(ws.recv(), 2))
                    if message['type'] == 'error':
                        errors.append(message)
                await hub.broadcast({'type': 'job', 'id': 'x', 'status': 'running'})
                while json.loads(await asyncio.wait_for(ws.recv(), 2)).get('type') != 'job':
                    pass
            await settle()
            assert not hub.clients and not hub.refs, 'disconnects release subscriptions'
        runner.cancel()
        await asyncio.gather(runner, return_exceptions=True)
    asyncio.run(scenario())
