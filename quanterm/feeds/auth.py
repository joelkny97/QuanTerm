"""Authentication strategies for API-backed data feeds."""
from __future__ import annotations

import http.cookiejar
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable, Dict, Mapping, Optional, Protocol
from urllib.error import HTTPError


@dataclass(frozen=True)
class AuthenticatedRequest:
    params: Dict[str, Any]
    headers: Dict[str, str]
    opener: Callable[..., Any]


class AuthStrategy(Protocol):
    def prepare(
        self,
        params: Mapping[str, Any],
        headers: Mapping[str, str],
        opener: Callable[..., Any],
        timeout: float,
    ) -> AuthenticatedRequest:
        ...

    def invalidate(self) -> None:
        ...


class NoAuthStrategy:
    def prepare(
        self,
        params: Mapping[str, Any],
        headers: Mapping[str, str],
        opener: Callable[..., Any],
        timeout: float,
    ) -> AuthenticatedRequest:
        return AuthenticatedRequest(dict(params), dict(headers), opener)

    def invalidate(self) -> None:
        return None


class StaticCookieCrumbAuthStrategy:
    def __init__(self, cookie: Optional[str] = None, crumb: Optional[str] = None) -> None:
        self.cookie = cookie
        self.crumb = crumb

    def prepare(
        self,
        params: Mapping[str, Any],
        headers: Mapping[str, str],
        opener: Callable[..., Any],
        timeout: float,
    ) -> AuthenticatedRequest:
        request_params = dict(params)
        request_headers = dict(headers)
        if self.crumb:
            request_params["crumb"] = self.crumb
        if self.cookie:
            request_headers["Cookie"] = self.cookie
        return AuthenticatedRequest(request_params, request_headers, opener)

    def invalidate(self) -> None:
        return None


class YahooSessionAuthStrategy:
    """Fetches Yahoo cookies and crumb dynamically with a shared cookie jar."""

    def __init__(
        self,
        web_base_url: str = "https://finance.yahoo.com",
        crumb_url: str = "https://query2.finance.yahoo.com/v1/test/getcrumb",
        seed_path: str = "/quote/AAPL/",
        ignore_seed_errors: bool = True,
        opener: Optional[Any] = None,
    ) -> None:
        self.web_base_url = web_base_url
        self.crumb_url = crumb_url
        self.seed_path = seed_path
        self.ignore_seed_errors = ignore_seed_errors
        self.cookie_jar = http.cookiejar.CookieJar()
        self.opener = opener or urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.cookie_jar))
        self.crumb: Optional[str] = None

    def prepare(
        self,
        params: Mapping[str, Any],
        headers: Mapping[str, str],
        opener: Callable[..., Any],
        timeout: float,
    ) -> AuthenticatedRequest:
        if self.crumb is None:
            self.refresh(headers, timeout)
        request_params = dict(params)
        request_headers = dict(headers)
        if self.crumb:
            request_params["crumb"] = self.crumb
        cookie = self._cookie_header()
        if cookie:
            request_headers["Cookie"] = cookie
        return AuthenticatedRequest(request_params, request_headers, self.opener.open)

    def refresh(self, headers: Mapping[str, str], timeout: float) -> None:
        seed_url = _join_url(self.web_base_url, self.seed_path)
        try:
            self.opener.open(urllib.request.Request(seed_url, headers=dict(headers), method="GET"), timeout=timeout)
        except HTTPError:
            if not self.ignore_seed_errors:
                raise
        with self.opener.open(urllib.request.Request(self.crumb_url, headers=dict(headers), method="GET"), timeout=timeout) as response:
            crumb = response.read().decode("utf-8").strip()
        if not crumb:
            raise RuntimeError("Yahoo Finance crumb endpoint returned an empty crumb")
        self.crumb = crumb

    def invalidate(self) -> None:
        self.crumb = None

    def _cookie_header(self) -> str:
        return "; ".join(f"{cookie.name}={cookie.value}" for cookie in self.cookie_jar)


def _join_url(base_url: str, path: str) -> str:
    if path.startswith(("http://", "https://")):
        return path
    return f"{base_url.rstrip('/')}/{path.lstrip('/')}"


__all__ = [
    "AuthenticatedRequest",
    "AuthStrategy",
    "NoAuthStrategy",
    "StaticCookieCrumbAuthStrategy",
    "YahooSessionAuthStrategy",
]
