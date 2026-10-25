"""API-backed DataFeed implementations.

The feed classes are provider-agnostic. Config selects the provider, such as
``provider: yahoo_finance``, and the feed delegates to that provider strategy.
"""
from __future__ import annotations

import asyncio
import csv
import json
import os
import time
from datetime import datetime, time as datetime_time, timedelta, timezone
from typing import Any, AsyncIterable, AsyncIterator, Awaitable, Callable, Dict, Iterable, Iterator, List, Mapping, Optional, Protocol, Sequence, Union
from urllib.parse import quote, urlencode
from urllib.error import HTTPError
import urllib.request

from .auth import AuthStrategy, NoAuthStrategy, StaticCookieCrumbAuthStrategy, YahooSessionAuthStrategy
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
    "Accept-Language": "en-US,en;q=0.9",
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


class OptionsProvider(Protocol):
    name: str
    display_name: str

    def fetch_options(
        self,
        symbols: Sequence[str],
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

    def __init__(self) -> None:
        self._auth_strategies: Dict[str, AuthStrategy] = {}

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
        base = _provider_url(config, "quote_path", "/v7/finance/quote")
        opener = urlopen or urllib.request.urlopen
        request, opener = self._request(base, {"symbols": ",".join(symbols)}, config, opener, timeout)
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

        base = _provider_url(config, "quote_path", "/v7/finance/quote")
        params, headers = self._authenticated_parts({"symbols": ",".join(symbols)}, config, urllib.request.urlopen, 20)
        url = _with_query(base, params)
        async with aiohttp.ClientSession() as session:
            async with session.get(url, headers=headers, timeout=20) as resp:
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
        base = _provider_url(
            config,
            "history_path",
            "/v8/finance/chart/{symbol}",
            symbol=symbol.upper(),
        )
        opener = urlopen or urllib.request.urlopen
        request, opener = self._request(
            base,
            {
                "period1": _to_epoch_seconds(start),
                "period2": _to_epoch_seconds(end, inclusive_date=True),
                "interval": interval,
                "events": events,
                "includeAdjustedClose": include_adjusted_close,
            },
            config,
            opener,
            timeout,
        )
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

    def fetch_chart_quote(self, symbol: str, config: Mapping[str, Any]) -> Dict[str, Any]:
        """Latest provider quote with its market timestamp, via chart metadata."""
        url = _provider_url(config, "history_path", "/v8/finance/chart/{symbol}", symbol=symbol)
        request, opener = self._request(url, {"range": "1d", "interval": "1d"}, config, urllib.request.urlopen, 8)
        with _open_with_retries(opener=opener, request=request, timeout=8, provider=self.display_name, max_retries=0, backoff_seconds=0, sleep=time.sleep) as response:
            payload = json.load(response)
        meta = payload["chart"]["result"][0]["meta"]
        price = float(meta["regularMarketPrice"])
        previous = meta.get("previousClose", meta.get("chartPreviousClose"))
        return {"symbol": symbol, "price": price, "timestamp": _epoch_to_iso(meta["regularMarketTime"]),
                "change_percent": (price / float(previous) - 1) * 100 if previous else None,
                "currency": meta.get("currency"), "exchange": meta.get("exchangeName")}

    def fetch_chart_snapshot(self, symbol: str, config: Mapping[str, Any], *, range_: str = "1d", interval: str = "5m") -> Dict[str, Any]:
        """Latest quote plus intraday bars from one chart request (used for sparklines and the markets board)."""
        url = _provider_url(config, "history_path", "/v8/finance/chart/{symbol}", symbol=symbol)
        params = {"range": range_, "interval": interval, "includePrePost": "false"}
        request, opener = self._request(url, params, config, urllib.request.urlopen, 8)
        with _open_with_retries(opener=opener, request=request, timeout=8, provider=self.display_name, max_retries=0, backoff_seconds=0, sleep=time.sleep) as response:
            payload = json.load(response)
        result = payload["chart"]["result"][0]
        meta = result["meta"]
        price = float(meta["regularMarketPrice"])
        previous = meta.get("chartPreviousClose", meta.get("previousClose"))
        quote = (result.get("indicators", {}).get("quote") or [{}])[0]
        rows = []
        for index, stamp in enumerate(result.get("timestamp") or []):
            values = {key: (quote.get(key) or [None] * (index + 1))[index] for key in ("open", "high", "low", "close", "volume")}
            if values["close"] is None:
                continue
            rows.append({"timestamp": _epoch_to_iso(stamp), **values})
        return {"symbol": symbol, "price": price, "previous_close": float(previous) if previous else None,
                "change": price - float(previous) if previous else None,
                "change_percent": (price / float(previous) - 1) * 100 if previous else None,
                "timestamp": _epoch_to_iso(meta["regularMarketTime"]), "currency": meta.get("currency"),
                "exchange": meta.get("exchangeName"), "exchange_timezone": meta.get("exchangeTimezoneName"), "rows": rows}

    def fetch_options(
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
        expiration_date = config.get("expiration", config.get("date"))
        for symbol in symbols:
            url = _provider_url(
                config,
                "options_path",
                "/v7/finance/options/{symbol}",
                symbol=symbol.upper(),
            )
            params: Dict[str, Any] = dict(config.get("options_params", {}))
            if expiration_date is not None:
                params["date"] = _option_expiration_epoch(expiration_date)
            request, request_opener = self._request(url, params, config, opener, timeout)
            with _open_with_retries(
                opener=request_opener,
                request=request,
                timeout=timeout,
                provider=self.display_name,
                max_retries=max_retries,
                backoff_seconds=backoff_seconds,
                sleep=sleep,
            ) as resp:
                payload = json.load(resp)
            yield from _parse_yahoo_options(symbol.upper(), payload)

    def _request(
        self,
        url: str,
        params: Mapping[str, Any],
        config: Mapping[str, Any],
        opener: Callable[..., Any],
        timeout: float,
    ) -> tuple[Any, Callable[..., Any]]:
        strategy = self._auth_strategy(config)
        prepared = strategy.prepare(params, _provider_headers(config), opener, timeout)
        request = urllib.request.Request(
            _with_query(url, prepared.params),
            headers=prepared.headers,
            method="GET",
        )
        return request, prepared.opener

    def _authenticated_parts(
        self,
        params: Mapping[str, Any],
        config: Mapping[str, Any],
        opener: Callable[..., Any],
        timeout: float,
    ) -> tuple[Dict[str, Any], Dict[str, str]]:
        strategy = self._auth_strategy(config)
        prepared = strategy.prepare(params, _provider_headers(config), opener, timeout)
        return prepared.params, prepared.headers

    def _auth_strategy(self, config: Mapping[str, Any]) -> AuthStrategy:
        cache_key = _auth_cache_key(config)
        if cache_key not in self._auth_strategies:
            self._auth_strategies[cache_key] = _auth_strategy_from_config(config)
        return self._auth_strategies[cache_key]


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
        base_url = _required_config_value(config, "base_url", self.display_name)
        for symbol in symbols:
            params = {
                "function": str(config.get("quote_function", "GLOBAL_QUOTE")),
                "symbol": symbol,
                "datatype": str(config.get("datatype", "json")),
                "apikey": _api_key_from_config(config),
            }
            entitlement = config.get("entitlement")
            if entitlement:
                params["entitlement"] = str(entitlement)
            request = urllib.request.Request(
                _with_query(base_url, params),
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
                if params["datatype"] == "csv":
                    yield from _parse_alpha_vantage_quote_csv(response)
                    continue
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
        function, extra_params = _alpha_vantage_history_params(
            timeframe=timeframe,
            default_interval=str(config.get("interval", "1d")),
            configured_function=config.get("history_function"),
        )
        base_url = _required_config_value(config, "base_url", self.display_name)
        params = {
            "function": function,
            "symbol": symbol,
        }
        params.update(extra_params)
        if function in ("TIME_SERIES_DAILY", "TIME_SERIES_DAILY_ADJUSTED", "TIME_SERIES_INTRADAY"):
            params["outputsize"] = str(config.get("outputsize", "compact"))
        params["datatype"] = "json"
        params["apikey"] = _api_key_from_config(config)
        opener = urlopen or urllib.request.urlopen
        request = urllib.request.Request(
            _with_query(base_url, params),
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
    return f"{url}{separator}{urlencode(_normalize_query_params(params), doseq=True)}"


def _normalize_query_params(params: Mapping[str, Any]) -> Dict[str, Any]:
    normalized: Dict[str, Any] = {}
    for key, value in params.items():
        if isinstance(value, bool):
            normalized[key] = str(value).lower()
        else:
            normalized[key] = value
    return normalized


def _provider_url(
    config: Mapping[str, Any],
    path_key: str,
    default_path: str,
    **path_values: Any,
) -> str:
    base_url = _required_config_value(config, "base_url", "provider")
    # Index/FX/futures symbols (^GSPC, EURUSD=X) must be percent-encoded in URL paths.
    path = str(config.get(path_key, default_path)).format(**{key: quote(str(value), safe='.-') for key, value in path_values.items()})
    if path.startswith(("http://", "https://")):
        return path
    return f"{base_url.rstrip('/')}/{path.lstrip('/')}"


def _provider_headers(config: Mapping[str, Any]) -> Dict[str, str]:
    return {**DEFAULT_HTTP_HEADERS, **dict(config.get("headers", {}))}


def _auth_strategy_from_config(config: Mapping[str, Any]) -> AuthStrategy:
    auth_config = config.get("auth")
    if isinstance(auth_config, Mapping):
        auth_type = str(auth_config.get("type", "none")).strip().lower()
        if auth_type in ("none", "no_auth"):
            return NoAuthStrategy()
        if auth_type in ("static", "static_cookie_crumb", "cookie_crumb"):
            return StaticCookieCrumbAuthStrategy(
                cookie=_config_value_or_env(auth_config, "cookie", "cookie_env"),
                crumb=_config_value_or_env(auth_config, "crumb", "crumb_env"),
            )
        if auth_type in ("yahoo_session", "session"):
            return YahooSessionAuthStrategy(
                web_base_url=str(auth_config.get("web_base_url", config.get("web_base_url", "https://finance.yahoo.com"))),
                crumb_url=str(auth_config.get("crumb_url", "https://query2.finance.yahoo.com/v1/test/getcrumb")),
                seed_path=str(auth_config.get("seed_path", "/quote/AAPL/")),
                ignore_seed_errors=bool(auth_config.get("ignore_seed_errors", True)),
            )
        raise ValueError(f"Unsupported auth strategy '{auth_type}'")

    cookie = _config_value_or_env(config, "cookie", "cookie_env")
    crumb = _config_value_or_env(config, "crumb", "crumb_env")
    if cookie or crumb:
        return StaticCookieCrumbAuthStrategy(cookie=cookie, crumb=crumb)
    return NoAuthStrategy()


def _auth_cache_key(config: Mapping[str, Any]) -> str:
    auth_config = config.get("auth")
    if isinstance(auth_config, Mapping):
        return json.dumps(auth_config, sort_keys=True, default=str)
    legacy_auth = {
        "cookie": _config_value_or_env(config, "cookie", "cookie_env"),
        "crumb": _config_value_or_env(config, "crumb", "crumb_env"),
    }
    return json.dumps(legacy_auth, sort_keys=True, default=str)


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


class OptionsApiDataFeed(ApiDataFeed):
    """Provider-backed options feed."""

    def __init__(
        self,
        symbols: Union[str, List[str]],
        provider: str,
        mode: str = "snapshot",
        poll_interval: float = 5.0,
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
        self.urlopen = urlopen
        self.timeout = timeout
        self.max_retries = max_retries
        self.backoff_seconds = backoff_seconds
        if isinstance(symbols, str):
            symbols = _split_symbols(symbols)
        self.symbols = tuple(symbols)
        super().__init__(
            sync_fetch=lambda: self.fetch_options(),
            poll_interval=poll_interval,
            mode=mode,
        )

    def fetch_options(self, symbols: Optional[Union[str, Sequence[str]]] = None) -> Iterable[Dict[str, Any]]:
        fetch = getattr(self.provider_strategy, "fetch_options", None)
        if not callable(fetch):
            raise NotImplementedError(f"{self.provider} provider does not support options data")
        request_symbols = self.symbols
        if symbols is not None:
            request_symbols = tuple(_split_symbols(symbols) if isinstance(symbols, str) else symbols)
        yield from fetch(
            request_symbols,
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
    ) -> "OptionsApiDataFeed":
        symbols = config.get("symbols") or config.get("symbol")
        if symbols is None:
            raise ValueError("OptionsApiDataFeed config requires symbols or symbol")
        return cls(
            symbols=symbols,
            provider=str(config["provider"]),
            mode=str(config.get("mode", "snapshot")),
            poll_interval=float(config.get("poll_interval", 5.0)),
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

    # Keep daily corporate-action metadata even when adjusted_close is absent
    # or Yahoo has already split-adjusted both close series. Downstream replay
    # must be able to reject actions it cannot account for.
    actions: Dict[str, Dict[str, float]] = {}
    for kind in ("dividends", "splits"):
        for event in (result.get("events", {}).get(kind) or {}).values():
            day = _epoch_to_iso(event["date"])[:10]
            values = actions.setdefault(day, {})
            if kind == "dividends":
                values["dividend"] = values.get("dividend", 0.0) + float(event["amount"])
            else:
                ratio = float(event["numerator"]) / float(event["denominator"])
                values["split_ratio"] = values.get("split_ratio", 1.0) * ratio

    rows = []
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
        rows.append(row)
    # An action dated on a day without a bar (a holiday or closure, e.g. 2001-09-12) takes
    # effect at the next session; dropping it would corrupt every earlier adjustment.
    days = [row["timestamp"][:10] for row in rows]
    for day in sorted(actions):
        target = next((i for i, session in enumerate(days) if session >= day), None)
        if target is None:
            continue
        row = rows[target]
        for key, value in actions[day].items():
            row[key] = row.get(key, 1.0 if key == "split_ratio" else 0.0) * value if key == "split_ratio" else row.get(key, 0.0) + value
    yield from rows


def _parse_yahoo_options(symbol: str, payload: Mapping[str, Any]) -> Iterable[Dict[str, Any]]:
    chain = payload.get("optionChain", {})
    error = chain.get("error")
    if error:
        raise RuntimeError(f"Yahoo options error for {symbol}: {error}")

    results = chain.get("result") or []
    if not results:
        return []

    result = results[0]
    options = result.get("options") or []
    for option_set in options:
        if not isinstance(option_set, Mapping):
            continue
        expiration = option_set.get("expirationDate")
        for option_type in ("calls", "puts"):
            contracts = option_set.get(option_type) or []
            for contract in contracts:
                if not isinstance(contract, Mapping):
                    continue
                row = dict(contract)
                row["underlying_symbol"] = symbol
                row["option_type"] = "call" if option_type == "calls" else "put"
                if expiration is not None:
                    row["expiration"] = expiration
                yield row


def _parse_alpha_vantage_daily(symbol: str, payload: Mapping[str, Any]) -> Iterable[Dict[str, Any]]:
    if "Error Message" in payload:
        raise RuntimeError(f"Alpha Vantage error for {symbol}: {payload['Error Message']}")
    if "Note" in payload:
        raise ApiRateLimitError("Alpha Vantage")
    if "Information" in payload:
        raise RuntimeError(f"Alpha Vantage information for {symbol}: {payload['Information']}")

    series = (
        payload.get("Time Series (Daily)")
        or payload.get("Weekly Time Series")
        or payload.get("Monthly Time Series")
        or payload.get("Time Series (5min)")
        or payload.get("Time Series (1min)")
        or payload.get("Time Series (15min)")
        or payload.get("Time Series (30min)")
        or payload.get("Time Series (60min)")
    )
    if not isinstance(series, Mapping):
        keys = ", ".join(str(key) for key in payload.keys()) or "<empty>"
        raise RuntimeError(f"Alpha Vantage response for {symbol} did not include a recognized time series. Keys: {keys}")

    for timestamp, values in sorted(series.items()):
        if not isinstance(values, Mapping):
            continue
        row = _strip_numbered_keys(values)
        normalized = {
            "symbol": symbol.upper(),
            "timestamp": _alpha_vantage_timestamp_to_iso(str(timestamp)),
            "open": _float_or_none(row.get("open")),
            "high": _float_or_none(row.get("high")),
            "low": _float_or_none(row.get("low")),
            "close": _float_or_none(row.get("close")),
            "volume": _float_or_none(row.get("volume")) or 0,
            "available_time": _alpha_vantage_timestamp_to_iso(str(timestamp)),
        }
        for source_key, target in (("adjusted close", "adjusted_close"), ("dividend amount", "dividend"), ("split coefficient", "split_ratio")):
            if source_key in row:
                normalized[target] = _float_or_none(row[source_key])
        yield normalized


def _parse_alpha_vantage_quote_csv(response: Any) -> Iterable[Dict[str, Any]]:
    text = response.read()
    if isinstance(text, bytes):
        text = text.decode("utf-8")
    rows = csv.DictReader(str(text).splitlines())
    for row in rows:
        yield dict(row)


def _api_key_from_config(config: Mapping[str, Any]) -> str:
    value = config.get("api_key")
    if value:
        return str(value)
    env_name = config.get("api_key_env")
    if env_name:
        from quanterm.datasources.settings import credential
        env_value = credential(str(env_name))  # Settings → Data sources first, then the environment
        if env_value:
            return env_value
        raise ValueError(f"Missing API key: add it in Settings → Data sources or set {env_name}")
    raise ValueError("add the provider's API key in Settings → Data sources")


def _config_value_or_env(config: Mapping[str, Any], value_key: str, env_key: str) -> Optional[str]:
    value = config.get(value_key)
    if value:
        return str(value)
    env_name = config.get(env_key)
    if env_name:
        return os.environ.get(str(env_name))
    return None


def _required_config_value(config: Mapping[str, Any], key: str, provider: str) -> str:
    value = config.get(key)
    if not value:
        raise ValueError(f"{provider} provider config requires {key}")
    return str(value)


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


def _option_expiration_epoch(value: Any) -> int:
    if isinstance(value, datetime):
        dt = value
    else:
        text = str(value).strip()
        if text.isdigit():
            return int(text)
        dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp())


def _timestamp_in_range(timestamp: str, start: Union[str, datetime], end: Union[str, datetime]) -> bool:
    epoch = _to_epoch_seconds(timestamp)
    return _to_epoch_seconds(start) <= epoch < _to_epoch_seconds(end, inclusive_date=True)


def _list_get(values: Sequence[Any], index: int) -> Any:
    return values[index] if index < len(values) else None


def _timeframe_to_yahoo_interval(timeframe: str, default_interval: str) -> str:
    if timeframe in ("1d", "1wk", "1mo", "1h", "1m", "5m", "15m", "30m", "60m", "90m"):
        return timeframe
    return default_interval


def _alpha_vantage_history_params(
    timeframe: str,
    default_interval: str,
    configured_function: Optional[Any] = None,
) -> tuple[str, Dict[str, str]]:
    selected = (timeframe or default_interval or "1d").strip().lower()
    interval_aliases = {
        "1m": "1min",
        "1min": "1min",
        "5m": "5min",
        "5min": "5min",
        "15m": "15min",
        "15min": "15min",
        "30m": "30min",
        "30min": "30min",
        "1h": "60min",
        "60m": "60min",
        "60min": "60min",
    }
    if configured_function:
        function = str(configured_function)
        extra_params: Dict[str, str] = {}
        if function == "TIME_SERIES_INTRADAY":
            extra_params["interval"] = interval_aliases.get(selected, interval_aliases.get(default_interval.lower(), "5min"))
        return function, extra_params

    if selected in ("1d", "d", "day", "daily"):
        return "TIME_SERIES_DAILY", {}
    if selected in ("1wk", "1w", "w", "wk", "week", "weekly"):
        return "TIME_SERIES_WEEKLY", {}
    if selected in ("1mo", "mo", "mon", "month", "monthly"):
        return "TIME_SERIES_MONTHLY", {}
    if selected in interval_aliases:
        return "TIME_SERIES_INTRADAY", {"interval": interval_aliases[selected]}
    return "TIME_SERIES_DAILY", {}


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
    "OptionsApiDataFeed",
    "QuoteApiDataFeed",
    "HistoricalApiDataFeed",
    "YahooFinanceProvider",
]
