"""API-backed DataFeed implementations.

The feed classes are provider-agnostic. Config selects the provider, such as
``provider: yahoo_finance``, and the feed delegates to that provider strategy.
"""
from __future__ import annotations

import asyncio
import json
import time
from datetime import datetime, time as datetime_time, timedelta, timezone
from typing import Any, AsyncIterable, AsyncIterator, Awaitable, Callable, Dict, Iterable, Iterator, List, Mapping, Optional, Sequence, Union
from urllib.parse import urlencode
from urllib.error import HTTPError
import urllib.request

from .datafeed import DataFeed

# Optional: prefer aiohttp for async fetches if available
try:
    import aiohttp  # type: ignore
except Exception:
    aiohttp = None


SyncFetchCallable = Callable[[], Iterable[Dict[str, Any]]]
AsyncFetchCallable = Callable[[], AsyncIterable[Dict[str, Any]]]
DEFAULT_HTTP_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) QuanTerm/0.1",
    "Accept": "application/json,text/plain,*/*",
}


class ApiRateLimitError(RuntimeError):
    """Raised when a provider keeps returning HTTP 429 after retries."""

    def __init__(self, provider: str, retry_after: Optional[float] = None) -> None:
        message = f"{provider} rate limit exceeded"
        if retry_after is not None:
            message = f"{message}; retry after {retry_after:g}s"
        super().__init__(message)
        self.provider = provider
        self.retry_after = retry_after


class ApiAuthorizationError(RuntimeError):
    """Raised when a provider rejects a request with HTTP 401/403."""

    def __init__(self, provider: str, status_code: int) -> None:
        super().__init__(f"{provider} rejected the request with HTTP {status_code}")
        self.provider = provider
        self.status_code = status_code


class ApiDataFeed(DataFeed):
    """Generic API-backed feed.

    Provide either `sync_fetch` (callable returning iterable of rows) or `async_fetch`
    (async iterable or callable returning one). Supports 'snapshot' and 'poll' modes.
    """

    def __init__(
        self,
        sync_fetch: Optional[SyncFetchCallable] = None,
        async_fetch: Optional[Union[AsyncFetchCallable, AsyncIterable[Dict[str, Any]]]] = None,
        poll_interval: float = 1.0,
        mode: str = "poll",
    ) -> None:
        if sync_fetch is None and async_fetch is None:
            raise ValueError("one of sync_fetch or async_fetch must be provided")
        self.sync_fetch = sync_fetch
        self.async_fetch = async_fetch
        self.poll_interval = poll_interval
        if mode not in ("snapshot", "poll"):
            raise ValueError("mode must be 'snapshot' or 'poll'")
        self.mode = mode
        self._running = False

    @classmethod
    def from_config(
        cls,
        config: Mapping[str, Any],
        urlopen: Optional[Callable[..., Any]] = None,
    ) -> "ApiDataFeed":
        request_config = config.get("request", {})
        response_config = config.get("response", {})
        fetcher = _build_http_fetcher(
            url=str(request_config["url"]),
            method=str(request_config.get("method", "GET")),
            params=request_config.get("params"),
            headers=request_config.get("headers"),
            body=request_config.get("body"),
            timeout=float(request_config.get("timeout", 20)),
            records_path=response_config.get("records_path"),
            urlopen=urlopen,
            max_retries=int(config.get("max_retries", request_config.get("max_retries", 2))),
            backoff_seconds=float(config.get("backoff_seconds", request_config.get("backoff_seconds", 1.0))),
        )
        return cls(
            sync_fetch=fetcher,
            poll_interval=float(config.get("poll_interval", 1.0)),
            mode=str(config.get("mode", "snapshot")),
        )

    def __iter__(self) -> Iterator[Dict[str, Any]]:
        if self.sync_fetch is None:
            raise RuntimeError("No sync_fetch provided for synchronous iteration")
        if self.mode == "snapshot":
            for row in self.sync_fetch():
                yield dict(row)
        else:
            try:
                self._running = True
                while self._running:
                    for row in self.sync_fetch():
                        yield dict(row)
                    time.sleep(self.poll_interval)
            finally:
                self._running = False

    async def __aiter__(self) -> AsyncIterator[Dict[str, Any]]:  # type: ignore[override]
        if self.async_fetch is not None:
            # if callable, call it
            if callable(self.async_fetch):
                async_iter = self.async_fetch()  # type: ignore[assignment]
            else:
                async_iter = self.async_fetch  # type: ignore[assignment]

            if self.mode == "snapshot":
                async for row in async_iter:
                    yield dict(row)
            else:
                try:
                    self._running = True
                    async for row in async_iter:
                        yield dict(row)
                        if not self._running:
                            break
                finally:
                    self._running = False
            return

        # fall back to sync fetch in threadpool
        if self.sync_fetch is None:
            raise RuntimeError("No fetch function available for async iteration")
        loop = asyncio.get_running_loop()
        try:
            self._running = True
            while self._running:
                rows = await loop.run_in_executor(None, lambda: list(self.sync_fetch()))
                for row in rows:
                    yield dict(row)
                if self.mode == "snapshot":
                    break
                await asyncio.sleep(self.poll_interval)
        finally:
            self._running = False

    def open(self) -> None:
        self._running = True

    def close(self) -> None:
        self._running = False


def _yahoo_quote_sync(
    symbols: List[str],
    urlopen: Optional[Callable[..., Any]] = None,
    timeout: float = 20,
    max_retries: int = 2,
    backoff_seconds: float = 1.0,
    sleep: Callable[[float], None] = time.sleep,
) -> Iterable[Dict[str, Any]]:
    """Sync fetcher using Yahoo's public quote endpoint."""
    base = "https://query1.finance.yahoo.com/v7/finance/quote"
    params = {"symbols": ",".join(symbols)}
    url = f"{base}?{urlencode(params)}"
    opener = urlopen or urllib.request.urlopen
    request = urllib.request.Request(url, headers=DEFAULT_HTTP_HEADERS, method="GET")
    with _open_with_retries(
        opener=opener,
        request=request,
        timeout=timeout,
        provider="Yahoo Finance",
        max_retries=max_retries,
        backoff_seconds=backoff_seconds,
        sleep=sleep,
    ) as resp:
        data = json.load(resp)
    result = data.get("quoteResponse", {}).get("result", [])
    for r in result:
        yield r


def _build_http_fetcher(
    url: str,
    method: str = "GET",
    params: Optional[Mapping[str, Any]] = None,
    headers: Optional[Mapping[str, str]] = None,
    body: Optional[Any] = None,
    timeout: float = 20,
    records_path: Optional[str] = None,
    urlopen: Optional[Callable[..., Any]] = None,
    max_retries: int = 2,
    backoff_seconds: float = 1.0,
    sleep: Callable[[float], None] = time.sleep,
) -> SyncFetchCallable:
    opener = urlopen or urllib.request.urlopen
    method = method.upper()

    def sync_fetch() -> Iterable[Dict[str, Any]]:
        request_url = _with_query(url, params) if method == "GET" else url
        data = None
        if method != "GET" and body is not None:
            data = json.dumps(body).encode("utf-8")
        request = urllib.request.Request(
            request_url,
            data=data,
            headers={**DEFAULT_HTTP_HEADERS, **dict(headers or {})},
            method=method,
        )
        with _open_with_retries(
            opener=opener,
            request=request,
            timeout=timeout,
            provider=str(url),
            max_retries=max_retries,
            backoff_seconds=backoff_seconds,
            sleep=sleep,
        ) as response:
            payload = json.load(response)
        records = _extract_records(payload, records_path)
        for record in records:
            yield dict(record)

    return sync_fetch


def _with_query(url: str, params: Optional[Mapping[str, Any]]) -> str:
    if not params:
        return url
    separator = "&" if "?" in url else "?"
    return f"{url}{separator}{urlencode(params, doseq=True)}"


def _extract_records(payload: Any, records_path: Optional[str]) -> Iterable[Mapping[str, Any]]:
    current = payload
    if records_path:
        for part in records_path.split("."):
            current = current[part]
    if isinstance(current, Mapping):
        return (current,)
    return current


def _open_with_retries(
    opener: Callable[..., Any],
    request: Any,
    timeout: float,
    provider: str,
    max_retries: int,
    backoff_seconds: float,
    sleep: Callable[[float], None],
) -> Any:
    attempt = 0
    while True:
        try:
            return opener(request, timeout=timeout)
        except HTTPError as exc:
            if exc.code != 429 or attempt >= max_retries:
                retry_after = _retry_after_seconds(exc)
                if exc.code == 429:
                    raise ApiRateLimitError(provider, retry_after=retry_after) from exc
                if exc.code in (401, 403):
                    raise ApiAuthorizationError(provider, status_code=exc.code) from exc
                raise

            retry_after = _retry_after_seconds(exc)
            delay = retry_after if retry_after is not None else backoff_seconds * (2 ** attempt)
            sleep(delay)
            attempt += 1


def _retry_after_seconds(error: HTTPError) -> Optional[float]:
    value = error.headers.get("Retry-After") if error.headers else None
    if value is None:
        return None
    try:
        return float(value)
    except ValueError:
        return None


async def _yahoo_quote_async(symbols: List[str]) -> AsyncIterable[Dict[str, Any]]:  # type: ignore[override]
    """Async fetcher using aiohttp if available; yields rows and then exits (snapshot)."""
    if aiohttp is None:
        # fallback: run sync in executor (not ideal but works)
        loop = asyncio.get_running_loop()
        rows = await loop.run_in_executor(None, lambda: list(_yahoo_quote_sync(symbols)))
        for r in rows:
            yield r
        return

    base = "https://query1.finance.yahoo.com/v7/finance/quote"
    params = {"symbols": ",".join(symbols)}
    url = f"{base}?{urlencode(params)}"
    async with aiohttp.ClientSession() as session:
        async with session.get(url, timeout=20) as resp:
            resp.raise_for_status()
            data = await resp.json()
    result = data.get("quoteResponse", {}).get("result", [])
    for r in result:
        yield r


class QuoteApiDataFeed(ApiDataFeed):
    """Provider-backed quote feed."""

    def __init__(
        self,
        symbols: Union[str, List[str]],
        provider: str = "yahoo_finance",
        poll_interval: float = 5.0,
        use_async: bool = False,
        mode: str = "poll",
        urlopen: Optional[Callable[..., Any]] = None,
        timeout: float = 20,
        max_retries: int = 2,
        backoff_seconds: float = 1.0,
    ) -> None:
        _ensure_provider(provider, {"yahoo_finance"})
        self.provider = provider
        if isinstance(symbols, str):
            symbols = _split_symbols(symbols)
        if use_async:
            super().__init__(async_fetch=lambda: _yahoo_quote_async(symbols), poll_interval=poll_interval, mode=mode)
        else:
            super().__init__(
                sync_fetch=lambda: _yahoo_quote_sync(
                    symbols,
                    urlopen=urlopen,
                    timeout=timeout,
                    max_retries=max_retries,
                    backoff_seconds=backoff_seconds,
                ),
                poll_interval=poll_interval,
                mode=mode,
            )

    @classmethod
    def from_config(
        cls,
        config: Mapping[str, Any],
        urlopen: Optional[Callable[..., Any]] = None,
    ) -> "QuoteApiDataFeed":
        symbols = config.get("symbols") or config.get("symbol")
        if symbols is None:
            raise ValueError("QuoteApiDataFeed config requires symbols or symbol")
        return cls(
            symbols=symbols,
            provider=str(config.get("provider", "yahoo_finance")),
            poll_interval=float(config.get("poll_interval", 5.0)),
            use_async=bool(config.get("use_async", False)),
            mode=str(config.get("mode", "snapshot")),
            urlopen=urlopen,
            timeout=float(config.get("timeout", 20)),
            max_retries=int(config.get("max_retries", 2)),
            backoff_seconds=float(config.get("backoff_seconds", 1.0)),
        )


def _split_symbols(symbols: str) -> List[str]:
    return [symbol.strip() for symbol in symbols.split(",") if symbol.strip()]


class HistoricalApiDataFeed(ApiDataFeed):
    """Provider-backed historical OHLCV feed."""

    def __init__(
        self,
        provider: str = "yahoo_finance",
        interval: str = "1d",
        events: str = "history|div|split",
        include_adjusted_close: bool = True,
        mode: str = "snapshot",
        urlopen: Optional[Callable[..., Any]] = None,
        timeout: float = 20,
        max_retries: int = 2,
        backoff_seconds: float = 1.0,
    ) -> None:
        _ensure_provider(provider, {"yahoo_finance"})
        self.provider = provider
        self.interval = interval
        self.events = events
        self.include_adjusted_close = include_adjusted_close
        self.urlopen = urlopen
        self.timeout = timeout
        self.max_retries = max_retries
        self.backoff_seconds = backoff_seconds
        super().__init__(
            sync_fetch=lambda: (),
            mode=mode,
        )

    def fetch_ohlcv(self, request: Any) -> Iterable[Dict[str, Any]]:
        if request.start is None or request.end is None:
            raise ValueError("Yahoo historical requests require start and end dates")
        for symbol in request.symbols:
            yield from _yahoo_history_sync(
                symbol=symbol,
                start=request.start,
                end=request.end,
                interval=_timeframe_to_yahoo_interval(request.timeframe, self.interval),
                events=self.events,
                include_adjusted_close=self.include_adjusted_close,
                urlopen=self.urlopen,
                timeout=self.timeout,
                max_retries=self.max_retries,
                backoff_seconds=self.backoff_seconds,
            )

    @classmethod
    def from_config(
        cls,
        config: Mapping[str, Any],
        urlopen: Optional[Callable[..., Any]] = None,
    ) -> "HistoricalApiDataFeed":
        return cls(
            provider=str(config.get("provider", "yahoo_finance")),
            interval=str(config.get("interval", "1d")),
            events=str(config.get("events", "history|div|split")),
            include_adjusted_close=bool(config.get("include_adjusted_close", True)),
            mode=str(config.get("mode", "snapshot")),
            urlopen=urlopen,
            timeout=float(config.get("timeout", 20)),
            max_retries=int(config.get("max_retries", 2)),
            backoff_seconds=float(config.get("backoff_seconds", 1.0)),
        )


def _yahoo_history_sync(
    symbol: str,
    start: Union[str, datetime],
    end: Union[str, datetime],
    interval: str = "1d",
    events: str = "history|div|split",
    include_adjusted_close: bool = True,
    urlopen: Optional[Callable[..., Any]] = None,
    timeout: float = 20,
    max_retries: int = 2,
    backoff_seconds: float = 1.0,
    sleep: Callable[[float], None] = time.sleep,
) -> Iterable[Dict[str, Any]]:
    base = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol.upper()}"
    params = {
        "period1": _to_epoch_seconds(start),
        "period2": _to_epoch_seconds(end, inclusive_date=True),
        "interval": interval,
        "events": events,
        "includeAdjustedClose": str(include_adjusted_close).lower(),
    }
    request = urllib.request.Request(
        f"{base}?{urlencode(params)}",
        headers=DEFAULT_HTTP_HEADERS,
        method="GET",
    )
    opener = urlopen or urllib.request.urlopen
    with _open_with_retries(
        opener=opener,
        request=request,
        timeout=timeout,
        provider="Yahoo Finance",
        max_retries=max_retries,
        backoff_seconds=backoff_seconds,
        sleep=sleep,
    ) as resp:
        payload = json.load(resp)
    yield from _parse_yahoo_chart(symbol.upper(), payload)


def _parse_yahoo_chart(symbol: str, payload: Mapping[str, Any]) -> Iterable[Dict[str, Any]]:
    chart = payload.get("chart", {})
    error = chart.get("error")
    if error:
        raise RuntimeError(f"Yahoo chart error for {symbol}: {error}")

    results = chart.get("result") or []
    if not results:
        return []

    result = results[0]
    timestamps = result.get("timestamp") or []
    quote = (result.get("indicators", {}).get("quote") or [{}])[0]
    adjclose_rows = result.get("indicators", {}).get("adjclose") or [{}]
    adjclose = adjclose_rows[0].get("adjclose", []) if adjclose_rows else []

    for index, epoch in enumerate(timestamps):
        row = {
            "symbol": symbol,
            "timestamp": _epoch_to_iso(epoch),
            "open": _list_get(quote.get("open", []), index),
            "high": _list_get(quote.get("high", []), index),
            "low": _list_get(quote.get("low", []), index),
            "close": _list_get(quote.get("close", []), index),
            "volume": _list_get(quote.get("volume", []), index) or 0,
            "available_time": _epoch_to_iso(epoch),
        }
        adjusted_close = _list_get(adjclose, index)
        if adjusted_close is not None:
            row["adjusted_close"] = adjusted_close
        yield row


def _list_get(values: Sequence[Any], index: int) -> Any:
    return values[index] if index < len(values) else None


def _timeframe_to_yahoo_interval(timeframe: str, default_interval: str) -> str:
    if timeframe in ("1d", "1wk", "1mo", "1h", "1m", "5m", "15m", "30m", "60m", "90m"):
        return timeframe
    return default_interval


def _to_epoch_seconds(value: Union[str, datetime], inclusive_date: bool = False) -> int:
    if isinstance(value, datetime):
        dt = value
    else:
        text = str(value).strip()
        dt = datetime.fromisoformat(text)
        if "T" not in text and len(text) == 10:
            dt = datetime.combine(dt.date(), datetime_time.min)
            if inclusive_date:
                dt = dt + timedelta(days=1)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp())


def _epoch_to_iso(value: Any) -> str:
    return datetime.fromtimestamp(float(value), tz=timezone.utc).replace(microsecond=0).isoformat()


class WebSocketApiDataFeed(DataFeed):
    """Async provider-backed websocket feed."""

    def __init__(
        self,
        symbols: Union[str, Sequence[str]],
        url: str,
        provider: str = "yahoo_finance",
        headers: Optional[Mapping[str, str]] = None,
        connect: Optional[Callable[..., Any]] = None,
        max_messages: Optional[int] = None,
    ) -> None:
        _ensure_provider(provider, {"yahoo_finance"})
        self.provider = provider
        self.symbols = _split_symbols(symbols) if isinstance(symbols, str) else [str(symbol) for symbol in symbols]
        self.url = url
        self.headers = {
            "Origin": "https://finance.yahoo.com",
            "User-Agent": DEFAULT_HTTP_HEADERS["User-Agent"],
            **dict(headers or {}),
        }
        self.connect = connect
        self.max_messages = max_messages
        self._running = False

    @classmethod
    def from_config(
        cls,
        config: Mapping[str, Any],
        connect: Optional[Callable[..., Any]] = None,
    ) -> "WebSocketApiDataFeed":
        symbols = config.get("symbols") or config.get("symbol")
        if symbols is None:
            raise ValueError("WebSocketApiDataFeed config requires symbols or symbol")
        url = config.get("url")
        if url is None:
            raise ValueError("WebSocketApiDataFeed config requires url")
        return cls(
            symbols=symbols,
            url=str(url),
            provider=str(config.get("provider", "yahoo_finance")),
            headers=config.get("headers"),
            connect=connect,
            max_messages=config.get("max_messages"),
        )

    def __iter__(self) -> Iterator[Dict[str, Any]]:
        raise RuntimeError("WebSocketApiDataFeed is asynchronous; use `async for`")

    async def __aiter__(self) -> AsyncIterator[Dict[str, Any]]:  # type: ignore[override]
        connector = self.connect or _websocket_connect
        count = 0
        self._running = True
        async with connector(self.url, headers=self.headers) as websocket:
            await websocket.send(json.dumps({"subscribe": self.symbols}))
            while self._running:
                message = await websocket.recv()
                yield _decode_websocket_message(message)
                count += 1
                if self.max_messages is not None and count >= self.max_messages:
                    break
        self._running = False

    def close(self) -> None:
        self._running = False


def _websocket_connect(url: str, headers: Mapping[str, str]) -> Any:
    try:
        import websockets  # type: ignore
    except Exception as exc:
        raise RuntimeError("WebSocketApiDataFeed requires the 'websockets' package") from exc
    return websockets.connect(url, additional_headers=dict(headers))


def _ensure_provider(provider: str, supported: set[str]) -> None:
    if provider not in supported:
        choices = ", ".join(sorted(supported))
        raise ValueError(f"Unsupported provider '{provider}'. Supported providers: {choices}")


def _decode_websocket_message(message: Any) -> Dict[str, Any]:
    if isinstance(message, bytes):
        return {"raw": message}
    try:
        decoded = json.loads(message)
    except (TypeError, json.JSONDecodeError):
        return {"raw": message}
    return decoded if isinstance(decoded, dict) else {"data": decoded}


__all__ = [
    "ApiAuthorizationError",
    "ApiDataFeed",
    "ApiRateLimitError",
    "QuoteApiDataFeed",
    "HistoricalApiDataFeed",
    "WebSocketApiDataFeed",
]
