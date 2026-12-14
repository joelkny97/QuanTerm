"""Atomic SQLite storage for manually managed multi-instrument paper books."""
from quanterm.portfolio.multi import new_book, apply_action, value_book
from .research import _pack, _unpack, ensure_name_column
from quanterm.auth.context import owner


class MultiBookStore:
    def __init__(self, store):
        self.store = store
        with store.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS paper_backtests (id TEXT PRIMARY KEY, book_id TEXT NOT NULL, strategy TEXT NOT NULL, created_at TEXT NOT NULL, body BLOB NOT NULL)')
            db.execute('CREATE TABLE IF NOT EXISTS multi_books (id TEXT PRIMARY KEY, name TEXT NOT NULL, updated_at TEXT NOT NULL, body BLOB NOT NULL)')
            from quanterm.auth import ownership
            ownership.ensure(store, db, 'paper_backtests')
            ownership.ensure(store, db, 'multi_books')
            ensure_name_column(store, db, 'paper_backtests')

    def list(self):
        with self.store.connect() as db:
            return [dict(row) for row in db.execute('SELECT id,name,updated_at FROM multi_books WHERE owner_id=? ORDER BY updated_at DESC LIMIT 200', (owner(),))]

    def all(self, limit=50):
        """Most recently updated books, unvalued, in one query."""
        with self.store.connect() as db:
            return [_unpack(row[0]) for row in db.execute('SELECT body FROM multi_books WHERE owner_id=? ORDER BY updated_at DESC LIMIT ?', (owner(), limit))]

    def create(self, name, cash):
        book = new_book(name, cash)
        with self.store.connect() as db:
            db.execute('INSERT INTO multi_books (id, name, updated_at, body, owner_id) VALUES (?,?,?,?,?)', (book['id'], book['name'], book['updated_at'], _pack(book), owner()))
        return value_book(book)

    def get(self, key):
        with self.store.connect() as db:
            row = db.execute('SELECT body FROM multi_books WHERE id=? AND owner_id=?', (key, owner())).fetchone()
        if row is None:
            raise KeyError(key)
        return value_book(_unpack(row[0]))

    def update(self, key, action, payload):
        with self.store.connect() as db:
            self.store.begin_write(db, 'multi_books')
            row = db.execute('SELECT body FROM multi_books WHERE id=? AND owner_id=?', (key, owner())).fetchone()
            if row is None:
                raise KeyError(key)
            book = apply_action(_unpack(row[0]), action, payload)
            db.execute('UPDATE multi_books SET updated_at=?,body=? WHERE id=? AND owner_id=?', (book['updated_at'], _pack(book), key, owner()))
        return value_book(book)

    def save_report(self, key, report):
        from datetime import datetime, timezone
        manifest = report['manifest']
        with self.store.connect() as db:
            db.execute('INSERT INTO paper_backtests (id, book_id, strategy, created_at, body, owner_id) VALUES (?,?,?,?,?,?)',
                       (key, manifest['book_id'], manifest['strategy'], datetime.now(timezone.utc).isoformat(), _pack(report), owner()))

    def reports(self, book_id):
        with self.store.connect() as db:
            return [dict(row) for row in db.execute('SELECT id,strategy,created_at FROM paper_backtests WHERE book_id=? AND owner_id=? ORDER BY created_at DESC LIMIT 50', (book_id, owner()))]

    def report(self, key):
        with self.store.connect() as db:
            row = db.execute('SELECT body FROM paper_backtests WHERE id=? AND owner_id=?', (key, owner())).fetchone()
        if row is None:
            raise KeyError(key)
        return _unpack(row[0])

    def component(self, key, component, item_id, payload=None):
        from quanterm.portfolio.multi import manage_component
        with self.store.connect() as db:
            self.store.begin_write(db,'multi_books')
            row=db.execute('SELECT body FROM multi_books WHERE id=? AND owner_id=?',(key, owner())).fetchone()
            if row is None:raise KeyError(key)
            book=manage_component(_unpack(row[0]),component,item_id,payload)
            db.execute('UPDATE multi_books SET updated_at=?,body=? WHERE id=? AND owner_id=?',(book['updated_at'],_pack(book),key,owner()))
        return value_book(book)
