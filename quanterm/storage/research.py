"""SQLite research records with compressed payloads and transactional books."""
from __future__ import annotations

import json
import sqlite3
import zlib
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, Optional
from uuid import uuid4

from quanterm.auth.context import owner


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _pack(value: Any) -> bytes:
    return zlib.compress(json.dumps(value, allow_nan=False, separators=(',', ':')).encode())


def _unpack(value: bytes) -> Any:
    return json.loads(zlib.decompress(value))



def ensure_name_column(store: Any, db: Any, table: str) -> None:
    """A display ``name`` column for records renamed in Library → Manage objects, so lists need not unpack bodies.
    Added once to older databases and filled from names already saved in the bodies."""
    from quanterm.auth.ownership import _columns
    if 'name' in _columns(db, store, table):
        return
    db.execute(f'ALTER TABLE {table} ADD COLUMN name TEXT')
    for key, body in db.execute(f'SELECT id, body FROM {table}').fetchall():
        label = _unpack(body).get('name')
        if isinstance(label, str) and label.strip():
            db.execute(f'UPDATE {table} SET name=? WHERE id=?', (label.strip()[:80], key))

class ResearchStore:
    def __init__(self, path: str) -> None:
        self.postgres = str(path).startswith(('postgresql://', 'postgres://'))
        self.path = str(path) if self.postgres else str(Path(path).expanduser())
        if not self.postgres:
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            if not self.postgres:
                db.execute('PRAGMA journal_mode=WAL')
            db.executescript('''
                CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
                CREATE TABLE IF NOT EXISTS quotes (symbol TEXT, source TEXT, timestamp TEXT, body BLOB, PRIMARY KEY(symbol,source,timestamp));
                CREATE TABLE IF NOT EXISTS tickers (symbol TEXT NOT NULL, source TEXT NOT NULL, created_at TEXT NOT NULL, PRIMARY KEY(symbol, source));
                CREATE TABLE IF NOT EXISTS datasets (id TEXT PRIMARY KEY, symbol TEXT NOT NULL, source TEXT NOT NULL, kind TEXT NOT NULL, created_at TEXT NOT NULL, row_count INTEGER NOT NULL, body BLOB NOT NULL);
                CREATE TABLE IF NOT EXISTS runs (id TEXT PRIMARY KEY, symbol TEXT NOT NULL, strategy TEXT NOT NULL, created_at TEXT NOT NULL, metrics TEXT NOT NULL, body BLOB NOT NULL);
                CREATE TABLE IF NOT EXISTS portfolio_books (id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(id), name TEXT NOT NULL, symbol TEXT NOT NULL, created_at TEXT NOT NULL, body BLOB NOT NULL);
                CREATE TABLE IF NOT EXISTS order_books (id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(id), symbol TEXT NOT NULL, created_at TEXT NOT NULL, body BLOB NOT NULL);
            ''')
            from quanterm.auth import ownership
            for table in ('runs', 'portfolio_books', 'order_books', 'datasets'):
                ownership.ensure(self, db, table)
            ownership.ensure_watchlist(self, db)
            for table in ('datasets', 'runs', 'order_books'):
                ensure_name_column(self, db, table)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        if self.postgres:
            import psycopg
            from .database import PostgresConnection, record_factory
            with psycopg.connect(self.path, row_factory=record_factory, connect_timeout=10) as connection:
                yield PostgresConnection(connection)
            return
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        try:
            with db:
                yield db
        finally:
            db.close()

    def begin_write(self, db, table):
        # Serialize read/modify/write operations, including inserts of absent keys.
        allowed = {'multi_books','live_chart_history','strategy_definitions','datasets','portfolio_books','order_books','runs','tickers','paper_backtests','balance_sheets'}
        if table not in allowed:
            raise ValueError('unknown write table')
        if self.postgres:
            db.execute(f'LOCK TABLE {table} IN SHARE ROW EXCLUSIVE MODE')
        else:
            db.execute('BEGIN IMMEDIATE')

    def seed_watchlist(self) -> None:
        """Starter watchlist for the built-in local user (single-user mode); signed-in users get theirs when created."""
        with self.connect() as db:
            if db.execute("SELECT 1 FROM settings WHERE key='watchlist_initialized'").fetchone() is None:
                for symbol in ('AMZN', 'AAPL', 'MSFT', 'SPY'):
                    db.execute("INSERT INTO tickers (owner_id, symbol, source, created_at) VALUES ('local', ?, ?, ?) ON CONFLICT DO NOTHING", (symbol, 'yahoo_quotes', _now()))
                db.execute("INSERT INTO settings VALUES ('watchlist_initialized', '1') ON CONFLICT(key) DO NOTHING")

    def save_quotes(self, quotes: list[Dict[str, Any]]) -> None:
        with self.connect() as db:
            for quote in quotes:
                if quote.get('status') == 'ok' and quote.get('timestamp'):
                    db.execute('INSERT INTO quotes VALUES (?, ?, ?, ?) ON CONFLICT(symbol,source,timestamp) DO UPDATE SET body=excluded.body', (quote['symbol'], quote['source'], quote['timestamp'], _pack(quote)))

    def latest_quote(self, symbol: str, source: str) -> Optional[Dict[str, Any]]:
        with self.connect() as db:
            row = db.execute('SELECT body FROM quotes WHERE symbol=? AND source=? ORDER BY timestamp DESC LIMIT 1', (symbol, source)).fetchone()
        return _unpack(row[0]) if row else None

    def latest_market_quote(self, symbol: str, sources: tuple = ('yahoo_stream', 'yahoo_quotes')) -> Optional[Dict[str, Any]]:
        """Newest stored quote for a symbol across market sources."""
        placeholders = ','.join('?' * len(sources))
        with self.connect() as db:
            row = db.execute(f'SELECT body FROM quotes WHERE symbol=? AND source IN ({placeholders}) ORDER BY timestamp DESC LIMIT 1', (symbol, *sources)).fetchone()
        return _unpack(row[0]) if row else None

    def tickers(self) -> list[Dict[str, Any]]:
        with self.connect() as db:
            return [dict(row) for row in db.execute('SELECT symbol, source, created_at FROM tickers WHERE owner_id=? ORDER BY created_at, symbol', (owner(),))]

    def save_ticker(self, symbol: str, source: str) -> None:
        with self.connect() as db:
            self.begin_write(db, 'tickers')
            exists = db.execute('SELECT 1 FROM tickers WHERE owner_id=? AND symbol=? AND source=?', (owner(), symbol, source)).fetchone()
            if not exists and db.execute('SELECT COUNT(*) FROM tickers WHERE owner_id=?', (owner(),)).fetchone()[0] >= 12:
                raise ValueError('watchlist supports up to 12 saved ticker/source pairs')
            db.execute('INSERT INTO tickers (owner_id, symbol, source, created_at) VALUES (?, ?, ?, ?) ON CONFLICT DO NOTHING', (owner(), symbol, source, _now()))

    def remove_ticker(self, symbol: str, source: str) -> None:
        with self.connect() as db:
            db.execute('DELETE FROM tickers WHERE owner_id=? AND symbol=? AND source=?', (owner(), symbol, source))

    def save_dataset(self, dataset: Dict[str, Any], *, source: str, kind: str) -> str:
        key = uuid4().hex
        document = {**dataset, 'id': key, 'source': source, 'kind': kind}
        with self.connect() as db:
            db.execute('INSERT INTO datasets (id, symbol, source, kind, created_at, row_count, body, owner_id, name) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
                       (key, str(dataset.get('symbol', 'MULTI')), source, kind, _now(), len(dataset['rows']), _pack(document), owner(),
                        str(dataset['name']).strip()[:80] or None if isinstance(dataset.get('name'), str) else None))
        return key

    def datasets(self) -> list[Dict[str, Any]]:
        with self.connect() as db:
            return [dict(row) for row in db.execute('SELECT id,name,symbol,source,kind,created_at,row_count FROM datasets WHERE owner_id=? ORDER BY created_at DESC LIMIT 200', (owner(),))]

    def dataset(self, key: str) -> Optional[Dict[str, Any]]:
        with self.connect() as db:
            row = db.execute('SELECT body FROM datasets WHERE id=? AND owner_id=?', (key, owner())).fetchone()
        return _unpack(row[0]) if row else None

    def save_run(self, key: str, report: Dict[str, Any]) -> None:
        config, created = report['manifest']['config'], _now()
        symbol = config['symbol']
        portfolio = {'run_id': key, 'symbol': symbol, 'kind': 'simulated_portfolio', 'snapshots': report['snapshots'], 'final': report['snapshots'][-1]}
        orders = {'run_id': key, 'symbol': symbol, 'kind': 'simulated_executions', 'fills': report['fills'], 'signals': report['signals'], 'pending_signal': report['pending_signal'], 'note': 'Executed rebalance requests, not exchange depth or persistent resting orders.'}
        with self.connect() as db:
            mine = owner()
            db.execute('INSERT INTO runs (id, symbol, strategy, created_at, metrics, body, owner_id) VALUES (?, ?, ?, ?, ?, ?, ?) '
                       'ON CONFLICT(id) DO UPDATE SET metrics=excluded.metrics,body=excluded.body', (key, symbol, config['strategy'], created, json.dumps(report['metrics']), _pack(report), mine))
            db.execute('INSERT INTO portfolio_books (id, run_id, name, symbol, created_at, body, owner_id) VALUES (?, ?, ?, ?, ?, ?, ?) '
                       'ON CONFLICT(id) DO UPDATE SET body=excluded.body', (key, key, f"{symbol} · {config['strategy']}", symbol, created, _pack(portfolio), mine))
            db.execute('INSERT INTO order_books (id, run_id, symbol, created_at, body, owner_id) VALUES (?, ?, ?, ?, ?, ?) '
                       'ON CONFLICT(id) DO UPDATE SET body=excluded.body', (key, key, symbol, created, _pack(orders), mine))

    def runs(self) -> list[Dict[str, Any]]:
        with self.connect() as db:
            rows = [dict(row) for row in db.execute('SELECT id,name,symbol,strategy,created_at,metrics FROM runs WHERE owner_id=? ORDER BY created_at DESC LIMIT 200', (owner(),))]
        for row in rows:
            row['metrics'] = json.loads(row['metrics'])
            row.update(status='succeeded', error=None, started_at=row['created_at'], completed_at=row['created_at'], persisted=True)
        return rows

    def run(self, key: str) -> Optional[Dict[str, Any]]:
        with self.connect() as db:
            row = db.execute('SELECT body FROM runs WHERE id=? AND owner_id=?', (key, owner())).fetchone()
        return _unpack(row[0]) if row else None

    def books(self) -> Dict[str, Any]:
        with self.connect() as db:
            portfolios = [dict(row) for row in db.execute('SELECT id,run_id,name,symbol,created_at FROM portfolio_books WHERE owner_id=? ORDER BY created_at DESC LIMIT 200', (owner(),))]
            orders = [dict(row) for row in db.execute('SELECT id,run_id,name,symbol,created_at FROM order_books WHERE owner_id=? ORDER BY created_at DESC LIMIT 200', (owner(),))]
        return {'portfolios': portfolios, 'orderbooks': orders}

    def book(self, key: str, kind: str) -> Optional[Dict[str, Any]]:
        table = {'portfolios': 'portfolio_books', 'orderbooks': 'order_books'}[kind]
        with self.connect() as db:
            row = db.execute(f'SELECT body FROM {table} WHERE id=? AND owner_id=?', (key, owner())).fetchone()
        return _unpack(row[0]) if row else None

    def name_portfolio(self, run_id: str, name: str) -> str:
        source = self.book(run_id, 'portfolios')
        if source is None:
            raise ValueError('saved run not found')
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 80:
            raise ValueError('portfolio name must contain 1–80 characters')
        key = uuid4().hex
        with self.connect() as db:
            db.execute('INSERT INTO portfolio_books (id, run_id, name, symbol, created_at, body, owner_id) VALUES (?, ?, ?, ?, ?, ?, ?)',
                       (key, run_id, name.strip(), source['symbol'], _now(), _pack(source), owner()))
        return key
