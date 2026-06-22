"""API-backed DataFeed implementations.

The feed classes are provider-agnostic. Config selects the provider, such as
``provider: yahoo_finance``, and the feed delegates to that provider strategy.
"""
from __future__ import annotations

import asyncio
import json
import os
import time
from datetime import datetime, time as datetime_time, timedelta, timezone
from typing import Any, AsyncIterable, AsyncIterator, Awaitable, Callable, Dict, Iterable, Iterator, List, Mapping, Optional, Protocol, Sequence, Union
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


class QuoteProvider(Protocol):
    name: str
    display_name: str

    def fetch_quotes(
        self,
        symbols: Sequence[str],
        config: Mapping[str, Any],
        urlopen: Optional[Callable[..., Any]] = None,
        timeout: float = 20,
        max_retries: int = 2,
        backoff_seconds: float = 1.0,
    ) -> Iterable[Dict[str, Any]]:
        ...

    async def fetch_quotes_async(self, symbols: Sequence[str], config: Mapping[str, Any]) -> AsyncIterable[Dict[str, Any]]:
        ...


class HistoricalProvider(Protocol):
    name: str
    display_name: str

    def fetch_ohlcv(
        self,
        symbol: str,
        start: Union[str, datetime],
        end: Union[str, datetime],
        timeframe: str,
        config: Mapping[str, Any],
        urlopen: Optional[Callable[..., Any]] = None,
        timeout: float = 20,
        max_retries: int = 2,
        backoff_seconds: float = 1.0,
    ) -> Iterable[Dict[str, Any]]:
        ...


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


class YahooFinanceProvider:
    name = "yahoo_finance"
    display_name = "Yahoo Finance"

    def fetch_quotes(
        self,
        symbols: Sequence[str],
        config: Mapping[str, Any],
        urlopen: Optional[Callable[..., Any]] = None,
        timeout: float = 20,
        max_retries: int = 2,
        backoff_seconds: float = 1.0,
        sleep: Callable[[float], None] = time.sleep,
    ) -> Iterable[Dict[str, Any]]:
        base = "https://query1.finance.yahoo.com/v7/finance/quote"
        params = {"symbols": ",".join(symbols)}
        url = f"{base}?{urlencode(params)}"
        opener = urlopen or urllib.request.urlopen
        request = urllib.request.Request(url, headers=DEFAULT_HTTP_HEADERS, method="GET")
        with _open_with_retries(
            opener=opener,
            request=request,
            timeout=timeout,
            provider=self.display_name,
            max_retries=max_retries,
            backoff_seconds=backoff_seconds,
            sleep=sleep,
        ) as resp:
            data = json.load(resp)
        result = data.get("quoteResponse", {}).get("result", [])
        for row in result:
            yield row

    async def fetch_quotes_async(self, symbols: Sequence[str], config: Mapping[str, Any]) -> AsyncIterable[Dict[str, Any]]:
        if aiohttp is None:
            loop = asyncio.get_running_loop()
            rows = await loop.run_in_executor(None, lambda: list(self.fetch_quotes(symbols, config)))
            for row in rows:
                yield row
            return

        base = "https://query1.finance.yahoo.com/v7/finance/quote"
        params = {"symbols": ",".join(symbols)}
        url = f"{base}?{urlencode(params)}"
        async with aiohttp.ClientSession() as session:
            async with session.get(url, timeout=20) as resp:
                resp.raise_for_status()
                data = await resp.json()
        result = data.get("quoteResponse", {}).get("result", [])
        for row in result:
            yield row

    def fetch_ohlcv(
        self,
        symbol: str,
        start: Union[str, datetime],
        end: Union[str, datetime],
        timeframe: str,
        config: Mapping[str, Any],
        urlopen: Optional[Callable[..., Any]] = None,
        timeout: float = 20,
        max_retries: int = 2,
        backoff_seconds: float = 1.0,
        sleep: Callable[[float], None] = time.sleep,
    ) -> Iterable[Dict[str, Any]]:
        interval = _timeframe_to_yahoo_interval(timeframe, str(config.get("interval", "1d")))
        events = str(config.get("events", "history|div|split"))
        include_adjusted_close = bool(config.get("include_adjusted_close", True))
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
            provider=self.display_name,
            max_retries=max_retries,
            backoff_seconds=backoff_seconds,
            sleep=sleep,
        ) as resp:
            payload = json.load(resp)
        yield from _parse_yahoo_chart(symbol.upper(), payload)


class AlphaVantageProvider:
    name = "alpha_vantage"
    display_name = "Alpha Vantage"

    def fetch_quotes(
        self,
        symbols: Sequence[str],
        config: Mapping[str, Any],
        urlopen: Optional[Callable[..., Any]] = None,
        timeout: float = 20,
        max_retries: int = 2,
        backoff_seconds: float = 1.0,
        sleep: Callable[[float], None] = time.sleep,
    ) -> Iterable[Dict[str, Any]]:
        opener = urlopen or urllib.request.urlopen
        for symbol in symbols:
            params = {
                "function": str(config.get("quote_function", "GLOBAL_QUOTE")),
                "symbol": symbol,
                "apikey": _api_key_from_config(config),
            }
            request = urllib.request.Request(
                _with_query(str(config.get("base_url", "https://www.alphavantage.co/query")), params),
                headers=DEFAULT_HTTP_HEADERS,
                method="GET",
            )
            with _open_with_retries(
                opener=opener,
                request=request,
                timeout=timeout,
                provider=self.display_name,
                max_retries=max_retries,
                backoff_seconds=backoff_seconds,
                sleep=sleep,
            ) as response:
                payload = json.load(response)
            quote = payload.get("Global Quote") or payload
            yield _strip_numbered_keys(quote)

    async def fetch_quotes_async(self, symbols: Sequence[str], config: Mapping[str, Any]) -> AsyncIterable[Dict[str, Any]]:
        loop = asyncio.get_running_loop()
        rows = await loop.run_in_executor(None, lambda: list(self.fetch_quotes(symbols, config)))
        for row in rows:
            yield row

    def fetch_ohlcv(
        self,
        symbol: str,
        start: Union[str, datetime],
        end: Union[str, datetime],
        timeframe: str,
        config: Mapping[str, Any],
        urlopen: Optional[Callable[..., Any]] = None,
        timeout: float = 20,
        max_retries: int = 2,
        backoff_seconds: float = 1.0,
        sleep: Callable[[float], None] = time.sleep,
    ) -> Iterable[Dict[str, Any]]:
        params = {
            "function": str(config.get("history_function", "TIME_SERIES_DAILY")),
            "symbol": symbol,
            "outputsize": str(config.get("outputsize", "full")),
            "datatype": "json",
            "apikey": _api_key_from_config(config),
        }
        opener = urlopen or urllib.request.urlopen
        request = urllib.request.Request(
            _with_query(str(config.get("base_url", "https://www.alphavantage.co/query")), params),
            headers=DEFAULT_HTTP_HEADERS,
            method="GET",
        )
        with _open_with_retries(
            opener=opener,
            request=request,
            timeout=timeout,
            provider=self.display_name,
            max_retries=max_retries,
            backoff_seconds=backoff_seconds,
            sleep=sleep,
        ) as response:
            payload = json.load(response)
        for row in _parse_alpha_vantage_daily(symbol, payload):
            if _timestamp_in_range(str(row["timestamp"]), start, end):
                yield row


class ApiProviderRegistry:
    """Registry for provider-specific API strategies."""

    def __init__(self, providers: Optional[Sequence[Any]] = None) -> None:
        self._providers: Dict[str, Any] = {}
        for provider in providers or [YahooFinanceProvider(), AlphaVantageProvider()]:
            self.register(provider)

    def register(self, provider: Any) -> None:
        self._providers[str(provider.name)] = provider

    def get(self, provider_name: str) -> Any:
        try:
            return self._providers[provider_name]
        except KeyError as exc:
            supported = ", ".join(sorted(self._providers))
            raise ValueError(f"Unsupported provider '{provider_name}'. Supported providers: {supported}") from exc


DEFAULT_PROVIDER_REGISTRY = ApiProviderRegistry()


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
        provider_registry: Optional[ApiProviderRegistry] = None,
        provider_config: Optional[Mapping[str, Any]] = None,
    ) -> None:
        self.provider = provider
        self.provider_strategy = (provider_registry or DEFAULT_PROVIDER_REGISTRY).get(provider)
        self.provider_config = dict(provider_config or {})
        if isinstance(symbols, str):
            symbols = _split_symbols(symbols)
        if use_async:
            super().__init__(
                async_fetch=lambda: self.provider_strategy.fetch_quotes_async(symbols, self.provider_config),
                poll_interval=poll_interval,
                mode=mode,
            )
        else:
            super().__init__(
                sync_fetch=lambda: self.provider_strategy.fetch_quotes(
                    symbols,
                    config=self.provider_config,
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
        provider_registry: Optional[ApiProviderRegistry] = None,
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
            provider_registry=provider_registry,
            provider_config=config,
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
        provider_registry: Optional[ApiProviderRegistry] = None,
        provider_config: Optional[Mapping[str, Any]] = None,
    ) -> None:
        self.provider = provider
        self.provider_strategy = (provider_registry or DEFAULT_PROVIDER_REGISTRY).get(provider)
        self.provider_config = dict(provider_config or {})
        self.provider_config.update({
            "interval": interval,
            "events": events,
            "include_adjusted_close": include_adjusted_close,
        })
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
            raise ValueError(f"{self.provider} historical requests require start and end dates")
        for symbol in request.symbols:
            yield from self.provider_strategy.fetch_ohlcv(
                symbol=symbol,
                start=request.start,
                end=request.end,
                timeframe=request.timeframe,
                config=self.provider_config,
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
        provider_registry: Optional[ApiProviderRegistry] = None,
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
            provider_registry=provider_registry,
            provider_config=config,
        )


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


def _parse_alpha_vantage_daily(symbol: str, payload: Mapping[str, Any]) -> Iterable[Dict[str, Any]]:
    if "Error Message" in payload:
        raise RuntimeError(f"Alpha Vantage error for {symbol}: {payload['Error Message']}")
    if "Note" in payload:
        raise ApiRateLimitError("Alpha Vantage")

    series = (
        payload.get("Time Series (Daily)")
        or payload.get("Time Series (5min)")
        or payload.get("Time Series (1min)")
        or payload.get("Time Series (15min)")
        or payload.get("Time Series (30min)")
        or payload.get("Time Series (60min)")
    )
    if not isinstance(series, Mapping):
        return []

    for timestamp, values in sorted(series.items()):
        if not isinstance(values, Mapping):
            continue
        row = _strip_numbered_keys(values)
        yield {
            "symbol": symbol.upper(),
            "timestamp": _alpha_vantage_timestamp_to_iso(str(timestamp)),
            "open": _float_or_none(row.get("open")),
            "high": _float_or_none(row.get("high")),
            "low": _float_or_none(row.get("low")),
            "close": _float_or_none(row.get("close")),
            "volume": _float_or_none(row.get("volume")) or 0,
            "available_time": _alpha_vantage_timestamp_to_iso(str(timestamp)),
        }


def _api_key_from_config(config: Mapping[str, Any]) -> str:
    value = config.get("api_key")
    if value:
        return str(value)
    env_name = config.get("api_key_env")
    if env_name:
        env_value = os.environ.get(str(env_name))
        if env_value:
            return env_value
        raise ValueError(f"Missing API key environment variable: {env_name}")
    raise ValueError("Provider config requires api_key or api_key_env")


def _strip_numbered_keys(row: Mapping[str, Any]) -> Dict[str, Any]:
    stripped: Dict[str, Any] = {}
    for key, value in row.items():
        text = str(key)
        if ". " in text and text.split(". ", 1)[0].isdigit():
            text = text.split(". ", 1)[1]
        stripped[text] = value
    return stripped


def _float_or_none(value: Any) -> Optional[float]:
    if value in (None, ""):
        return None
    return float(value)


def _alpha_vantage_timestamp_to_iso(value: str) -> str:
    if len(value) == 10:
        dt = datetime.fromisoformat(value).replace(tzinfo=timezone.utc)
    else:
        dt = datetime.fromisoformat(value).replace(tzinfo=timezone.utc)
    return dt.replace(microsecond=0).isoformat()


def _timestamp_in_range(timestamp: str, start: Union[str, datetime], end: Union[str, datetime]) -> bool:
    epoch = _to_epoch_seconds(timestamp)
    return _to_epoch_seconds(start) <= epoch < _to_epoch_seconds(end, inclusive_date=True)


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


__all__ = [
    "ApiAuthorizationError",
    "ApiDataFeed",
    "ApiProviderRegistry",
    "ApiRateLimitError",
    "AlphaVantageProvider",
    "DEFAULT_PROVIDER_REGISTRY",
    "QuoteApiDataFeed",
    "HistoricalApiDataFeed",
    "YahooFinanceProvider",
]
