"""Storage for personal balance sheets and their daily net-worth snapshots (SQLite or Postgres via ResearchStore)."""
from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional

from quanterm.portfolio import balance_sheet as model

from .research import _pack, _unpack
from quanterm.auth.context import owner


class BalanceSheetStore:
    """Sheets are stored whole and changed copy-on-write; every change records today's snapshot so net worth has a history."""

    def __init__(self, store: Any) -> None:
        self.store = store
        with store.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS balance_sheets (id TEXT PRIMARY KEY, name TEXT NOT NULL, updated_at TEXT NOT NULL, body BLOB NOT NULL)')
            db.execute('CREATE TABLE IF NOT EXISTS balance_snapshots (sheet_id TEXT NOT NULL, day TEXT NOT NULL, recorded_at TEXT NOT NULL, body BLOB NOT NULL, '
                       'PRIMARY KEY (sheet_id, day))')
            from quanterm.auth import ownership
            ownership.ensure(store, db, 'balance_sheets')
            ownership.ensure(store, db, 'balance_snapshots')

    # Valuation ----------------------------------------------------------------------------------
    def _book(self, key: str) -> Optional[Dict[str, Any]]:
        from quanterm.portfolio.summary import mark_book
        from .multi import MultiBookStore
        try:
            raw = next((book for book in MultiBookStore(self.store).all(500) if book['id'] == key), None)
        except Exception:
            return None
        return mark_book(raw, self.store.latest_market_quote) if raw else None

    def value(self, sheet: Dict[str, Any]) -> Dict[str, Any]:
        return model.value_sheet(sheet, self.store.latest_market_quote, self._book)

    # Sheets -------------------------------------------------------------------------------------
    def list(self) -> List[Dict[str, Any]]:
        with self.store.connect() as db:
            rows = db.execute('SELECT body FROM balance_sheets WHERE owner_id=? ORDER BY updated_at DESC LIMIT 100', (owner(),)).fetchall()
        out = []
        for row in rows:
            valued = self.value(_unpack(row[0]))
            out.append({key: valued[key] for key in ('id', 'name', 'currency', 'updated_at')} | {'net_worth': valued['totals']['net_worth'], 'items': len(valued['items'])})
        return out

    def raw(self, key: str) -> Dict[str, Any]:
        with self.store.connect() as db:
            row = db.execute('SELECT body FROM balance_sheets WHERE id=? AND owner_id=?', (key, owner())).fetchone()
        if row is None:
            raise KeyError(key)
        return _unpack(row[0])

    def get(self, key: str) -> Dict[str, Any]:
        return self.value(self.raw(key))

    def create(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        sheet = model.new_sheet(payload)
        with self.store.connect() as db:
            db.execute('INSERT INTO balance_sheets (id, name, updated_at, body, owner_id) VALUES (?,?,?,?,?)', (sheet['id'], sheet['name'], sheet['updated_at'], _pack(sheet), owner()))
        return self.record(sheet['id'])

    def change(self, key: str, change: Callable[[Dict[str, Any]], Dict[str, Any]]) -> Dict[str, Any]:
        """Apply ``change`` to the stored sheet atomically, then record today's snapshot."""
        with self.store.connect() as db:
            self.store.begin_write(db, 'balance_sheets')
            row = db.execute('SELECT body FROM balance_sheets WHERE id=? AND owner_id=?', (key, owner())).fetchone()
            if row is None:
                raise KeyError(key)
            sheet = change(_unpack(row[0]))
            db.execute('UPDATE balance_sheets SET name=?, updated_at=?, body=? WHERE id=? AND owner_id=?', (sheet['name'], sheet['updated_at'], _pack(sheet), key, owner()))
        return self.record(key)

    def delete(self, key: str) -> None:
        with self.store.connect() as db:
            if db.execute('SELECT 1 FROM balance_sheets WHERE id=? AND owner_id=?', (key, owner())).fetchone() is None:
                raise KeyError(key)
            db.execute('DELETE FROM balance_snapshots WHERE sheet_id=? AND owner_id=?', (key, owner()))
            db.execute('DELETE FROM balance_sheets WHERE id=? AND owner_id=?', (key, owner()))

    # History ------------------------------------------------------------------------------------
    def record(self, key: str) -> Dict[str, Any]:
        """Value the sheet now and keep it as today's snapshot (replacing an earlier one from today). Returns the valued sheet."""
        valued = self.get(key)
        point = model.snapshot(valued)
        with self.store.connect() as db:
            db.execute('DELETE FROM balance_snapshots WHERE sheet_id=? AND day=? AND owner_id=?', (key, point['date'], owner()))
            db.execute('INSERT INTO balance_snapshots (sheet_id, day, recorded_at, body, owner_id) VALUES (?,?,?,?,?)', (key, point['date'], point['recorded_at'], _pack(point), owner()))
        return valued

    def history(self, key: str, limit: int = 3650) -> List[Dict[str, Any]]:
        self.raw(key)
        with self.store.connect() as db:
            rows = db.execute('SELECT body FROM balance_snapshots WHERE sheet_id=? AND owner_id=? ORDER BY day DESC LIMIT ?', (key, owner(), limit)).fetchall()
        return [_unpack(row[0]) for row in rows][::-1]
