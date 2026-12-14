"""SEC EDGAR client: ticker → CIK, XBRL company facts and the filing index.

EDGAR is free and keyless but requires a declared contact in the User-Agent
(https://www.sec.gov/os/accessing-edgar-data). Set ``QUANTERM_SEC_USER_AGENT``
to something like ``"Jane Doe jane@example.com"``. Requests are throttled below
the SEC's 10/second limit, and responses are cached on disk.
"""
from __future__ import annotations

import gzip
import json
import os
import time
import urllib.request
from threading import Lock
from typing import Any, Callable, Dict, Optional
from urllib.error import HTTPError, URLError

from quanterm.feeds.doccache import document_cache_from_env

TICKERS_URL = 'https://www.sec.gov/files/company_tickers.json'
FACTS_URL = 'https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json'
SUBMISSIONS_URL = 'https://data.sec.gov/submissions/{name}'
ARCHIVE_URL = 'https://www.sec.gov/Archives/edgar/data/{cik}/{accession}/{document}'
DAY = 86400.0


class SecConfigError(ValueError):
    """EDGAR access is not configured on this server."""


class SecUnavailable(RuntimeError):
    """EDGAR could not be reached or refused the request."""


def user_agent() -> str:
    from quanterm.datasources.settings import credential
    value = (credential('QUANTERM_SEC_USER_AGENT') or '').strip()
    if '@' not in value or len(value.split()) < 2:
        raise SecConfigError('SEC EDGAR requires a contact: add "Your Name your.email@example.com" for SEC EDGAR in Settings → Data sources')
    return value


def sec_symbol(symbol: str) -> str:
    """EDGAR spells share classes with a dash (BRK-B) where some providers use a dot (BRK.B)."""
    return symbol.strip().upper().replace('.', '-')


class SecClient:
    def __init__(self, *, cache: Any = 'env', opener: Optional[Callable[..., Any]] = None, agent: Optional[str] = None,
                 min_interval: float = 0.12, retries: int = 2) -> None:
        self.cache = document_cache_from_env() if cache == 'env' else cache
        self.opener = opener or urllib.request.urlopen
        self.agent = agent
        self.min_interval, self.retries = min_interval, retries
        self._lock, self._last = Lock(), 0.0

    def _fetch(self, url: str, *, text: bool = False) -> Any:
        headers = {'User-Agent': self.agent or user_agent(), 'Accept-Encoding': 'gzip, deflate', 'Accept': '*/*' if text else 'application/json'}
        for attempt in range(self.retries + 1):
            with self._lock:
                wait = self.min_interval - (time.monotonic() - self._last)
                if wait > 0:
                    time.sleep(wait)
                self._last = time.monotonic()
            try:
                with self.opener(urllib.request.Request(url, headers=headers), timeout=20) as response:
                    body = response.read()
                    if response.headers.get('Content-Encoding') == 'gzip' or body[:2] == b'\x1f\x8b':
                        body = gzip.decompress(body)
                    return body.decode('utf-8', errors='replace') if text else json.loads(body)
            except HTTPError as exc:
                if exc.code == 404:
                    raise LookupError(url) from exc
                if exc.code == 403:
                    raise SecUnavailable('SEC EDGAR refused the request; check QUANTERM_SEC_USER_AGENT (name and email)') from exc
                if exc.code not in (429, 500, 502, 503) or attempt == self.retries:
                    raise SecUnavailable(f'SEC EDGAR returned HTTP {exc.code}') from exc
            except (URLError, TimeoutError, OSError) as exc:
                if attempt == self.retries:
                    raise SecUnavailable('SEC EDGAR is unreachable; retry later') from exc
            time.sleep(1.0 * (attempt + 1))
        raise SecUnavailable('SEC EDGAR request failed')

    def get(self, url: str, max_age: float) -> Any:
        """Cached JSON. A stale cached copy is served when EDGAR is unreachable."""
        if self.cache is not None:
            cached = self.cache.get(f'sec:{url}', max_age)
            if cached is not None:
                return cached
        try:
            document = self._fetch(url)
        except SecUnavailable:
            stale = self.cache.get(f'sec:{url}', float('inf')) if self.cache is not None else None
            if stale is None:
                raise
            return stale
        if self.cache is not None:
            self.cache.put(f'sec:{url}', document)
        return document

    def text(self, url: str) -> str:
        """An uncached text document (filing XML, Atom feeds). Callers cache what they parse from it."""
        return self._fetch(url, text=True)

    def tickers(self) -> Dict[str, Dict[str, Any]]:
        table = self.get(TICKERS_URL, 7 * DAY)
        return {row['ticker'].upper(): {'cik': int(row['cik_str']), 'name': row['title']} for row in table.values()}

    def company(self, symbol: str) -> Dict[str, Any]:
        """{'symbol', 'cik' (int), 'cik10', 'name'} for a US SEC filer; ValueError otherwise."""
        found = self.tickers().get(sec_symbol(symbol))
        if found is None:
            raise ValueError(f'{symbol.upper()} is not an SEC filer (EDGAR covers US-listed companies); use the Yahoo fundamentals source')
        return {'symbol': symbol.upper(), 'cik': found['cik'], 'cik10': f'{found["cik"]:010d}', 'name': found['name']}

    def company_facts(self, cik: int) -> Dict[str, Any]:
        return self.get(FACTS_URL.format(cik=f'{cik:010d}'), 0.5 * DAY)

    def submissions(self, cik: int, *, since: Optional[str] = None) -> Dict[str, Any]:
        """Company profile plus filings. Older filing pages are loaded only when ``since`` reaches before the recent page."""
        document = self.get(SUBMISSIONS_URL.format(name=f'CIK{cik:010d}.json'), 0.25 * DAY)
        recent = document['filings']['recent']
        columns = list(recent)
        filings = [dict(zip(columns, values)) for values in zip(*(recent[column] for column in columns))]
        for page in document['filings'].get('files', []):
            if since is None or page.get('filingTo', '') < since:
                continue
            older = self.get(SUBMISSIONS_URL.format(name=page['name']), 30 * DAY)
            filings.extend(dict(zip(list(older), values)) for values in zip(*(older[column] for column in older)))
        profile = {key: document.get(key) for key in ('cik', 'name', 'tickers', 'exchanges', 'sic', 'sicDescription', 'fiscalYearEnd', 'stateOfIncorporation', 'category', 'website')}
        return {'profile': profile, 'filings': filings}


def archive_url(cik: int, accession: str, document: str) -> str:
    return ARCHIVE_URL.format(cik=cik, accession=accession.replace('-', ''), document=document)
