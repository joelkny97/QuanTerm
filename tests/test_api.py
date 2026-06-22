import asyncio
import io
import pytest
from urllib.error import HTTPError
from urllib.request import Request

from quanterm.feeds.api import ApiAuthorizationError, ApiDataFeed, ApiProviderRegistry, ApiRateLimitError, QuoteApiDataFeed
from quanterm.feeds.sockets import WebSocketApiDataFeed


def test_api_feed_sync_snapshot():
    
    def fetch():
        yield {"k": 1}
        yield {"k": 2}

    feed = ApiDataFeed(sync_fetch=fetch, mode="snapshot")
    assert list(feed) == [{"k": 1}, {"k": 2}]


def test_api_feed_async_snapshot():
    async def afetch():
        yield {"a": 1}
        yield {"a": 2}

    feed = ApiDataFeed(async_fetch=afetch, mode="snapshot")

    rows = []

    async def run():
        async for r in feed:
            rows.append(r)

    asyncio.get_event_loop().run_until_complete(run())
    assert rows == [{"a": 1}, {"a": 2}]


def test_quote_feed_uses_configured_provider_registry():
    class FakeQuoteProvider:
        name = "fake_quotes"
        display_name = "Fake Quotes"

        def fetch_quotes(self, symbols, **kwargs):
            yield {"symbol": symbols[0], "price": 123}

        async def fetch_quotes_async(self, symbols):
            yield {"symbol": symbols[0], "price": 123}

    registry = ApiProviderRegistry([FakeQuoteProvider()])
    feed = QuoteApiDataFeed("FAKE", provider="fake_quotes", provider_registry=registry, use_async=False, mode="snapshot")
    rows = list(feed)
    assert rows and rows[0]["symbol"] == "FAKE"


def test_yahoo_feed_retries_429_then_succeeds():
    attempts = []

    class FakeResponse(io.StringIO):
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, traceback):
            self.close()

    def flaky_urlopen(request: Request, timeout=20):
        attempts.append(request)
        if len(attempts) < 3:
            raise HTTPError(request.full_url, 429, "Too Many Requests", {"Retry-After": "0"}, None)
        return FakeResponse('{"quoteResponse":{"result":[{"symbol":"AAPL","regularMarketPrice":123}]}}')

    feed = QuoteApiDataFeed(
        "AAPL",
        mode="snapshot",
        urlopen=flaky_urlopen,
        max_retries=2,
        backoff_seconds=0,
    )

    assert list(feed) == [{"symbol": "AAPL", "regularMarketPrice": 123}]
    assert len(attempts) == 3


def test_yahoo_feed_raises_rate_limit_error_after_retries():
    def rate_limited_urlopen(request: Request, timeout=20):
        raise HTTPError(request.full_url, 429, "Too Many Requests", {"Retry-After": "0"}, None)

    feed = QuoteApiDataFeed(
        "AAPL",
        mode="snapshot",
        urlopen=rate_limited_urlopen,
        max_retries=1,
        backoff_seconds=0,
    )

    with pytest.raises(ApiRateLimitError, match="Yahoo Finance rate limit exceeded"):
        list(feed)


def test_yahoo_feed_raises_authorization_error_for_401():
    def unauthorized_urlopen(request: Request, timeout=20):
        raise HTTPError(request.full_url, 401, "Unauthorized", {}, None)

    feed = QuoteApiDataFeed("AAPL", mode="snapshot", urlopen=unauthorized_urlopen)

    with pytest.raises(ApiAuthorizationError, match="Yahoo Finance rejected the request with HTTP 401"):
        list(feed)


def test_yahoo_websocket_feed_subscribes_and_yields_messages():
    class FakeWebSocket:
        def __init__(self):
            self.sent = []
            self.messages = ['{"id":"ORCL","price":123.45}']

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, traceback):
            return None

        async def send(self, message):
            self.sent.append(message)

        async def recv(self):
            return self.messages.pop(0)

    socket = FakeWebSocket()

    def fake_connect(url, headers):
        assert url == "wss://streamer.finance.yahoo.com/?version=2"
        assert headers["Origin"] == "https://finance.yahoo.com"
        return socket

    feed = WebSocketApiDataFeed(
        "ORCL",
        url="wss://streamer.finance.yahoo.com/?version=2",
        connect=fake_connect,
        max_messages=1,
    )
    rows = []

    async def run():
        async for row in feed:
            rows.append(row)

    asyncio.get_event_loop().run_until_complete(run())

    assert socket.sent == ['{"subscribe": ["ORCL"]}']
    assert rows == [{"id": "ORCL", "price": 123.45}]


def test_yahoo_websocket_feed_uses_configured_pricing_decoder():
    feed = WebSocketApiDataFeed.from_config(
        {
            "provider": "yahoo_finance",
            "symbols": "MSFT",
            "url": "wss://streamer.finance.yahoo.com/?version=2",
            "decoder": {"type": "yahoo_pricing"},
        }
    )

    row = feed.decoder.decode(
        '{"type":"pricing","message":"CgRNU0ZUFT3qx0MY0Ljvz9ZnKgNOTVMwCDgERV4hHz9lgBQeQNgBBA=="}'
    )

    assert row["symbol"] == "MSFT"
    assert row["price"] == pytest.approx(399.8299865722656)
    assert row["timestamp"] == "2026-06-11T04:43:21+00:00"
    assert row["exchange"] == "NMS"
    assert row["quote_type"] == 8
    assert row["market_hours"] == 4
    assert row["change_percent"] == pytest.approx(0.6216028928756714)
    assert row["change"] == pytest.approx(2.470001220703125)
    assert row["price_hint"] == 4
    assert row["protobuf"]["length"] == 40
