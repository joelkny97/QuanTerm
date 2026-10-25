"""Bulk data pulls: one feed (prices, quotes, fundamentals, events, options, news) for many symbols, downloadable as CSV or ZIP.

Jobs run in the background inside the API process, a few symbols at a time per feed so price, SEC and
Cboe rate limits are respected. Each symbol's rows are written to their own CSV as they arrive; a
failure on one symbol is recorded and the rest continue. The newest jobs are kept on disk
(``QUANTERM_BULK_DIR``, default ``artifacts/bulk``).
"""
from __future__ import annotations

import csv
import io
import json
import os
import re
import shutil
import threading
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional
from uuid import uuid4

from quanterm.auth.context import LOCAL_USER, carry, owner

DEFAULT_DIR = Path(__file__).resolve().parents[2] / 'artifacts/bulk'
MAX_SYMBOLS = 600
KEEP_JOBS = 25

FEEDS: Dict[str, Dict[str, Any]] = {
    'history': {'label': 'Daily prices (OHLCV)', 'workers': 4, 'params': {'start': 'date', 'end': 'date'}},
    'quotes': {'label': 'Latest quotes', 'workers': 1, 'params': {}},
    'fundamentals': {'label': 'Financial statements', 'workers': 2, 'params': {'period': ['Q', 'FY'], 'limit': 'int'}},
    'events': {'label': 'Earnings and corporate events', 'workers': 2, 'params': {'start': 'date', 'end': 'date'}},
    'options_metrics': {'label': 'Options metrics (IV, skew, put/call, gamma)', 'workers': 3, 'params': {}},
    'options_chain': {'label': 'Option chains', 'workers': 3, 'params': {'expirations': ['nearest', 'all']}, 'max_symbols': 100},
    'news': {'label': 'News and social posts', 'workers': 2, 'params': {'days': 'int'}},
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def validate(feed: str, symbols: List[str], params: Dict[str, Any]) -> Dict[str, Any]:
    from quanterm.core.instruments import validate_symbol
    if feed not in FEEDS:
        raise ValueError(f'feed must be one of {", ".join(FEEDS)}')
    if not isinstance(symbols, list) or not symbols:
        raise ValueError('pick at least one symbol')
    clean = list(dict.fromkeys(validate_symbol(symbol) for symbol in symbols))
    limit = FEEDS[feed].get('max_symbols', MAX_SYMBOLS)
    if len(clean) > limit:
        raise ValueError(f'{FEEDS[feed]["label"]}: at most {limit} symbols per job ({len(clean)} picked)')
    if not isinstance(params, dict) or set(params) - set(FEEDS[feed]['params']):
        raise ValueError(f'{feed} takes {", ".join(FEEDS[feed]["params"]) or "no parameters"}')
    out: Dict[str, Any] = {}
    for name, kind in FEEDS[feed]['params'].items():
        value = params.get(name)
        if value in (None, ''):
            continue
        if kind == 'date':
            date.fromisoformat(str(value))
            out[name] = str(value)
        elif kind == 'int':
            out[name] = int(value)
            if not 1 <= out[name] <= 400:
                raise ValueError(f'{name} must be 1–400')
        elif value not in kind:
            raise ValueError(f'{name} must be one of {", ".join(kind)}')
        else:
            out[name] = value
    if 'start' in out and 'end' in out and out['start'] > out['end']:
        raise ValueError('start must be before end')
    return {'symbols': clean, 'params': out}


class Fetchers:
    """Per-symbol fetch functions returning flat rows; services are built lazily so unused feeds cost nothing."""

    def __init__(self, store: Any, hub: Any = None) -> None:
        self.store, self.hub = store, hub
        self._services: Dict[str, Any] = {}
        self._lock = threading.Lock()

    def service(self, name: str, build: Callable[[], Any]) -> Any:
        with self._lock:
            if name not in self._services:
                self._services[name] = build()
            return self._services[name]

    def history(self, symbol: str, params: Dict[str, Any]) -> List[Dict[str, Any]]:
        from quanterm.feeds.history import HistoryService
        end = params.get('end') or date.today().isoformat()
        start = params.get('start') or (date.fromisoformat(end) - timedelta(days=365)).isoformat()
        rows = self.service('history', HistoryService).fetch(symbol, start, end)['rows']
        return [{'symbol': symbol, **{key: value for key, value in row.items() if key != 'symbol'}} for row in rows]

    def fundamentals(self, symbol: str, params: Dict[str, Any]) -> List[Dict[str, Any]]:
        from quanterm.fundamentals import FundamentalsService
        table = self.service('fundamentals', FundamentalsService).statements(symbol, period=params.get('period', 'Q'), limit=params.get('limit', 8))
        rows = []
        for index, end in enumerate(table['ends']):
            for metric, values in table['metrics'].items():
                if values[index] is not None:
                    rows.append({'symbol': symbol, 'period_end': end, 'period': table['labels'][index], 'filed': table['filed'][index], 'metric': metric,
                                 'value': values[index], 'currency': table['currency'], 'source': table['source']})
        return rows

    def events(self, symbol: str, params: Dict[str, Any]) -> List[Dict[str, Any]]:
        from quanterm.events import EventsService
        end = params.get('end') or date.today().isoformat()
        start = params.get('start') or (date.fromisoformat(end) - timedelta(days=730)).isoformat()
        found = self.service('events', EventsService).events(symbol, start, end, include_prices=False)['events']
        keys = ('session', 'type', 'label', 'timing', 'timestamp', 'filed', 'form', 'accession', 'url', 'fiscal_period_end', 'eps_reported', 'split_ratio', 'dividend')
        return [{'symbol': symbol, **{key: event.get(key) for key in keys}} for event in found]

    def options_metrics(self, symbol: str, params: Dict[str, Any]) -> List[Dict[str, Any]]:
        from quanterm.options.service import OptionsMetricsService
        latest = self.service('options', lambda: OptionsMetricsService(self.store)).latest(symbol)
        return [{'symbol': symbol, **{key: value for key, value in latest.items() if not isinstance(value, (dict, list)) and key != 'symbol'}}]

    def options_chain(self, symbol: str, params: Dict[str, Any]) -> List[Dict[str, Any]]:
        from quanterm.feeds.options import fetch_chain, fetch_contracts
        found = fetch_contracts(symbol) if params.get('expirations') == 'all' else fetch_chain(symbol)
        return [{'symbol': symbol, 'underlying_price': found.get('underlying'), 'quote_time': found.get('quote_time'), **row} for row in found['rows']]

    def news(self, symbol: str, params: Dict[str, Any]) -> List[Dict[str, Any]]:
        from quanterm.news.service import NewsService
        service = self.service('news', lambda: NewsService(self.store))
        service.fetch(symbol)
        return [{'symbol': symbol, 'published_at': item.get('published_at'), 'kind': item['kind'], 'source': item['source'], 'title': item['title'], 'url': item['url'],
                 'sentiment': item['sentiment'], 'direction': item['direction'], 'tickers': ' '.join(item['tickers']), 'events': ' '.join(item.get('events') or [])}
                for item in service.items(symbol, days=params.get('days', 30))]

    def quotes(self, symbols: List[str]) -> Dict[str, List[Dict[str, Any]]]:
        """Quotes come in batches of 12 from the market-data hub."""
        if self.hub is None:
            from quanterm.feeds.workspace import ResearchDataHub
            self.hub = ResearchDataHub()
        out: Dict[str, List[Dict[str, Any]]] = {}
        for start in range(0, len(symbols), 12):
            for quote in self.hub.quotes([{'symbol': symbol, 'source': 'yahoo_quotes'} for symbol in symbols[start:start + 12]]):
                out[quote.get('symbol', '')] = [{key: value for key, value in quote.items() if not isinstance(value, (dict, list))}]
        return out


class BulkJobs:
    def __init__(self, store: Any, *, root: Optional[str] = None, fetchers: Optional[Fetchers] = None, max_jobs: int = 2) -> None:
        self.root = Path(root or os.environ.get('QUANTERM_BULK_DIR') or DEFAULT_DIR)
        self.root.mkdir(parents=True, exist_ok=True)
        self.fetchers = fetchers or Fetchers(store)
        self.jobs: Dict[str, Dict[str, Any]] = {}
        self._lock = threading.Lock()
        self._pool = ThreadPoolExecutor(max_workers=max_jobs)
        for path in sorted(self.root.glob('*/manifest.json')):  # finished jobs survive a restart
            try:
                job = json.loads(path.read_text())
                job['status'] = job['status'] if job['status'] in ('succeeded', 'failed', 'cancelled', 'partial') else 'failed'
                self.jobs[job['id']] = job
            except (OSError, ValueError):
                continue

    def submit(self, feed: str, symbols: List[str], params: Optional[Dict[str, Any]] = None, *, basket: Optional[str] = None) -> Dict[str, Any]:
        clean = validate(feed, symbols, params or {})
        job = {'id': uuid4().hex, 'feed': feed, 'label': FEEDS[feed]['label'], 'symbols': clean['symbols'], 'params': clean['params'], 'basket': basket,
               'status': 'queued', 'created_at': _now(), 'finished_at': None, 'done': 0, 'total': len(clean['symbols']), 'rows': 0,
               'results': {}, 'cancel': False, 'owner_id': owner()}
        with self._lock:
            self.jobs[job['id']] = job
        (self.root / job['id']).mkdir()
        self._pool.submit(carry(self._run), job['id'])
        self._prune()
        return self.view(job)

    def _write(self, job: Dict[str, Any], symbol: str, rows: List[Dict[str, Any]]) -> None:
        columns = list(dict.fromkeys(key for row in rows for key in row))
        with open(self.root / job['id'] / f'{re.sub(r"[^A-Za-z0-9.^=-]", "_", symbol)}.csv', 'w', newline='') as handle:
            writer = csv.DictWriter(handle, fieldnames=columns, extrasaction='ignore')
            writer.writeheader()
            writer.writerows(rows)

    def _record(self, job: Dict[str, Any], symbol: str, rows: Optional[List[Dict[str, Any]]], error: Optional[str]) -> None:
        if rows:
            self._write(job, symbol, rows)
        with self._lock:
            job['results'][symbol] = {'ok': error is None, 'rows': len(rows or []), **({'error': error[:300]} if error else {})}
            job['done'] += 1
            job['rows'] += len(rows or [])

    def _run(self, job_id: str) -> None:
        job = self.jobs[job_id]
        job['status'] = 'running'
        feed = job['feed']
        try:
            if feed == 'quotes':
                found = self.fetchers.quotes(job['symbols'])
                for symbol in job['symbols']:
                    rows = found.get(symbol) or []
                    failed = not rows or rows[0].get('status') == 'error'
                    self._record(job, symbol, None if failed else rows, (rows[0].get('error') if rows else 'no quote') if failed else None)
            else:
                fetch = getattr(self.fetchers, feed)

                def one(symbol: str) -> None:
                    if job['cancel']:
                        return
                    try:
                        rows = fetch(symbol, job['params'])
                        self._record(job, symbol, rows, None if rows else 'no data for this symbol')
                    except Exception as exc:  # one symbol's failure never stops the job
                        self._record(job, symbol, None, f'{type(exc).__name__}: {exc}')
                with ThreadPoolExecutor(max_workers=FEEDS[feed]['workers']) as pool:
                    list(pool.map(one, job['symbols']))
            ok = sum(1 for result in job['results'].values() if result['ok'])
            job['status'] = 'cancelled' if job['cancel'] else 'succeeded' if ok == job['total'] else 'partial' if ok else 'failed'
        except Exception as exc:
            job['status'], job['error'] = 'failed', f'{type(exc).__name__}: {exc}'[:300]
        job['finished_at'] = _now()
        (self.root / job_id / 'manifest.json').write_text(json.dumps(self.view(job), default=str))

    def view(self, job: Dict[str, Any], *, detail: bool = True) -> Dict[str, Any]:
        out = {key: value for key, value in job.items() if key not in ('cancel', 'owner_id') and (detail or key not in ('results', 'symbols'))}
        if not detail:
            out['failed'] = sum(1 for result in job['results'].values() if not result['ok'])
        return out

    def _mine(self, job_id: str) -> Dict[str, Any]:
        job = self.jobs[job_id]
        if job.get('owner_id', LOCAL_USER) != owner():
            raise KeyError(job_id)
        return job

    def get(self, job_id: str) -> Dict[str, Any]:
        return self.view(self._mine(job_id))

    def list(self) -> List[Dict[str, Any]]:
        mine = [job for job in self.jobs.values() if job.get('owner_id', LOCAL_USER) == owner()]
        return [self.view(job, detail=False) for job in sorted(mine, key=lambda job: job['created_at'], reverse=True)]

    def cancel(self, job_id: str) -> Dict[str, Any]:
        job = self._mine(job_id)
        if job['status'] in ('queued', 'running'):
            job['cancel'] = True
        return self.view(job)

    def download(self, job_id: str, fmt: str = 'csv') -> tuple:
        """(bytes, filename, mimetype) for the combined CSV, or a ZIP of one CSV per symbol plus the manifest."""
        job = self._mine(job_id)
        if job['status'] in ('queued', 'running'):
            raise ValueError('the job is still running')
        folder = self.root / job_id
        files = sorted(path for path in folder.glob('*.csv'))
        if not files:
            raise ValueError('the job produced no data')
        stem = f"{job['feed']}-{(job.get('basket') or 'symbols').replace(':', '-')}-{job['created_at'][:10]}"
        if fmt == 'zip':
            buffer = io.BytesIO()
            with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
                for path in files:
                    archive.write(path, f'{stem}/{path.name}')
                archive.writestr(f'{stem}/manifest.json', json.dumps(self.view(job), indent=2, default=str))
            return buffer.getvalue(), f'{stem}.zip', 'application/zip'
        if fmt != 'csv':
            raise ValueError('format must be csv or zip')
        columns: List[str] = []
        tables = []
        for path in files:
            with open(path, newline='') as handle:
                reader = csv.DictReader(handle)
                columns += [column for column in reader.fieldnames or [] if column not in columns]
                tables.append(list(reader))
        out = io.StringIO()
        writer = csv.DictWriter(out, fieldnames=columns)
        writer.writeheader()
        for rows in tables:
            writer.writerows(rows)
        return out.getvalue().encode(), f'{stem}.csv', 'text/csv'

    def _prune(self) -> None:
        finished = sorted((job for job in self.jobs.values() if job['status'] not in ('queued', 'running')), key=lambda job: job['created_at'], reverse=True)
        for job in finished[KEEP_JOBS:]:
            shutil.rmtree(self.root / job['id'], ignore_errors=True)
            self.jobs.pop(job['id'], None)
