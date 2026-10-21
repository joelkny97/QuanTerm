"""The ledger microservice's own database: documents (fingerprints and summaries, never the files), accounts, transactions,
categorisation rules, balance-sheet proposals and the links from accounts and holdings to balance-sheet items."""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Sequence
from uuid import uuid4

DEFAULT_PATH = Path(__file__).resolve().parents[2] / 'artifacts/ledger.sqlite3'
SCHEMA = (
    'CREATE TABLE IF NOT EXISTS documents (id TEXT PRIMARY KEY, sheet_id TEXT NOT NULL, filename TEXT NOT NULL, sha256 TEXT NOT NULL, uploaded_at TEXT NOT NULL, body TEXT NOT NULL)',
    'CREATE INDEX IF NOT EXISTS documents_sheet ON documents(sheet_id, sha256)',
    'CREATE TABLE IF NOT EXISTS accounts (id TEXT PRIMARY KEY, sheet_id TEXT NOT NULL, kind TEXT NOT NULL, name TEXT NOT NULL, institution TEXT, last4 TEXT, '
    'currency TEXT NOT NULL, balance TEXT, balance_date TEXT, updated_at TEXT NOT NULL)',
    'CREATE TABLE IF NOT EXISTS transactions (id TEXT PRIMARY KEY, sheet_id TEXT NOT NULL, account_id TEXT NOT NULL, document_id TEXT NOT NULL, date TEXT NOT NULL, '
    'amount TEXT NOT NULL, description TEXT NOT NULL, memo TEXT, category TEXT NOT NULL, category_source TEXT NOT NULL, flow TEXT NOT NULL, bank_category TEXT)',
    'CREATE INDEX IF NOT EXISTS transactions_sheet ON transactions(sheet_id, date)',
    'CREATE TABLE IF NOT EXISTS rules (id TEXT PRIMARY KEY, sheet_id TEXT NOT NULL, pattern TEXT NOT NULL, category TEXT NOT NULL, created_at TEXT NOT NULL)',
    'CREATE TABLE IF NOT EXISTS proposals (id TEXT PRIMARY KEY, sheet_id TEXT NOT NULL, key TEXT NOT NULL, status TEXT NOT NULL, created_at TEXT NOT NULL, '
    'updated_at TEXT NOT NULL, body TEXT NOT NULL)',
    'CREATE INDEX IF NOT EXISTS proposals_sheet ON proposals(sheet_id, status)',
    'CREATE TABLE IF NOT EXISTS links (sheet_id TEXT NOT NULL, key TEXT NOT NULL, item_id TEXT NOT NULL, PRIMARY KEY (sheet_id, key))',
)


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def ledger_path() -> str:
    return os.environ.get('QUANTERM_LEDGER_DB_PATH', str(DEFAULT_PATH))


class LedgerStore:
    def __init__(self, path: Optional[str] = None) -> None:
        self.path = str(path or ledger_path())
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute('PRAGMA journal_mode=WAL')
            for statement in SCHEMA:
                db.execute(statement)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.path, timeout=15)) as db:
            db.row_factory = sqlite3.Row
            with db:
                yield db

    # Documents -----------------------------------------------------------------------------------
    def find_document(self, sheet_id: str, sha256: str) -> Optional[Dict[str, Any]]:
        with self.connect() as db:
            row = db.execute('SELECT body FROM documents WHERE sheet_id=? AND sha256=?', (sheet_id, sha256)).fetchone()
        return json.loads(row[0]) if row else None

    def add_document(self, sheet_id: str, filename: str, sha256: str, summary: Dict[str, Any]) -> Dict[str, Any]:
        document = {'id': uuid4().hex, 'sheet_id': sheet_id, 'filename': filename, 'sha256': sha256, 'uploaded_at': now(), **summary}
        with self.connect() as db:
            db.execute('INSERT INTO documents VALUES (?,?,?,?,?,?)', (document['id'], sheet_id, filename, sha256, document['uploaded_at'], json.dumps(document, default=str)))
        return document

    def update_document(self, document: Dict[str, Any]) -> None:
        with self.connect() as db:
            db.execute('UPDATE documents SET body=? WHERE id=?', (json.dumps(document, default=str), document['id']))

    def documents(self, sheet_id: str) -> List[Dict[str, Any]]:
        with self.connect() as db:
            return [json.loads(row[0]) for row in db.execute('SELECT body FROM documents WHERE sheet_id=? ORDER BY uploaded_at DESC', (sheet_id,))]

    def delete_document(self, sheet_id: str, document_id: str) -> Dict[str, int]:
        """Remove a document, its transactions and its pending proposals. KeyError when it does not exist."""
        with self.connect() as db:
            if db.execute('SELECT 1 FROM documents WHERE id=? AND sheet_id=?', (document_id, sheet_id)).fetchone() is None:
                raise KeyError(document_id)
            removed = db.execute('DELETE FROM transactions WHERE document_id=?', (document_id,)).rowcount
            pending = [row[0] for row in db.execute("SELECT id FROM proposals WHERE sheet_id=? AND status='pending'", (sheet_id,))
                       if json.loads(db.execute('SELECT body FROM proposals WHERE id=?', (row[0],)).fetchone()[0]).get('document_id') == document_id]
            for key in pending:
                db.execute('DELETE FROM proposals WHERE id=?', (key,))
            db.execute('DELETE FROM documents WHERE id=?', (document_id,))
        return {'transactions': removed, 'proposals': len(pending)}

    # Accounts ------------------------------------------------------------------------------------
    def upsert_account(self, sheet_id: str, account: Any) -> Dict[str, Any]:
        """The stored account matching kind and last four digits (or name); created when new. A newer balance replaces an older one."""
        with self.connect() as db:
            rows = [dict(row) for row in db.execute('SELECT * FROM accounts WHERE sheet_id=? AND kind=?', (sheet_id, account.kind))]
            found = next((row for row in rows if account.last4 and row['last4'] == account.last4 and (row['institution'] or '') == (account.institution or '')), None) or \
                next((row for row in rows if row['name'].lower() == account.name.lower()), None)
            balance = None if account.balance is None else str(account.balance)
            if found is None:
                found = {'id': uuid4().hex, 'sheet_id': sheet_id, 'kind': account.kind, 'name': account.name, 'institution': account.institution, 'last4': account.last4,
                         'currency': account.currency, 'balance': balance, 'balance_date': account.balance_date, 'updated_at': now()}
                db.execute('INSERT INTO accounts VALUES (:id,:sheet_id,:kind,:name,:institution,:last4,:currency,:balance,:balance_date,:updated_at)', found)
            elif balance is not None and (found['balance_date'] or '') <= (account.balance_date or ''):
                found.update(balance=balance, balance_date=account.balance_date, updated_at=now())
                db.execute('UPDATE accounts SET balance=?, balance_date=?, updated_at=? WHERE id=?', (balance, account.balance_date, found['updated_at'], found['id']))
        return found

    def accounts(self, sheet_id: str) -> List[Dict[str, Any]]:
        with self.connect() as db:
            rows = [dict(row) for row in db.execute('SELECT * FROM accounts WHERE sheet_id=? ORDER BY kind, name', (sheet_id,))]
            counts = {row[0]: (row[1], row[2], row[3]) for row in db.execute(
                'SELECT account_id, count(*), min(date), max(date) FROM transactions WHERE sheet_id=? GROUP BY account_id', (sheet_id,))}
        for row in rows:
            row['transactions'], row['first_date'], row['last_date'] = counts.get(row['id'], (0, None, None))
        return rows

    # Transactions --------------------------------------------------------------------------------
    @staticmethod
    def transaction_id(sheet_id: str, account_id: str, row: Dict[str, Any], occurrence: int) -> str:
        """The same transaction in two overlapping statements gets the same id, so it is stored once."""
        description = ' '.join(row['description'].upper().split())
        return hashlib.sha1(f"{sheet_id}|{account_id}|{row['date']}|{row['amount']}|{description}|{occurrence}".encode()).hexdigest()[:24]

    def add_transactions(self, sheet_id: str, account_id: str, document_id: str, rows: Sequence[Dict[str, Any]]) -> Dict[str, int]:
        seen: Dict[tuple, int] = {}
        inserted = 0
        with self.connect() as db:
            for row in rows:
                identity = (row['date'], str(row['amount']), ' '.join(row['description'].upper().split()))
                seen[identity] = seen.get(identity, 0) + 1
                key = self.transaction_id(sheet_id, account_id, row, seen[identity])
                inserted += db.execute('INSERT OR IGNORE INTO transactions VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
                                       (key, sheet_id, account_id, document_id, row['date'], str(row['amount']), row['description'], row.get('memo'),
                                        row['category'], row['category_source'], row['flow'], row.get('bank_category'))).rowcount
        return {'added': inserted, 'duplicates': len(rows) - inserted}

    def transactions(self, sheet_id: str, *, account_id: Optional[str] = None, category: Optional[str] = None, start: Optional[str] = None,
                     end: Optional[str] = None, search: Optional[str] = None, limit: int = 500) -> List[Dict[str, Any]]:
        where, args = ['sheet_id=?'], [sheet_id]
        for column, value, op in (('account_id', account_id, '='), ('category', category, '='), ('date', start, '>='), ('date', end, '<=')):
            if value:
                where.append(f'{column} {op} ?')
                args.append(value)
        if search:
            where.append('upper(description) LIKE ?')
            args.append(f'%{search.upper()}%')
        with self.connect() as db:
            return [dict(row) for row in db.execute(f'SELECT * FROM transactions WHERE {" AND ".join(where)} ORDER BY date DESC, id LIMIT ?', (*args, limit))]

    def all_transactions(self, sheet_id: str) -> List[Dict[str, Any]]:
        with self.connect() as db:
            return [dict(row) for row in db.execute('SELECT * FROM transactions WHERE sheet_id=? ORDER BY date', (sheet_id,))]

    def set_category(self, sheet_id: str, transaction_id: str, category: str, flow: str, source: str = 'user') -> Dict[str, Any]:
        with self.connect() as db:
            if db.execute('UPDATE transactions SET category=?, category_source=?, flow=? WHERE id=? AND sheet_id=?',
                          (category, source, flow, transaction_id, sheet_id)).rowcount == 0:
                raise KeyError(transaction_id)
            return dict(db.execute('SELECT * FROM transactions WHERE id=?', (transaction_id,)).fetchone())

    # Rules ---------------------------------------------------------------------------------------
    def rules(self, sheet_id: str) -> List[Dict[str, Any]]:
        with self.connect() as db:
            return [dict(row) for row in db.execute('SELECT * FROM rules WHERE sheet_id=? ORDER BY created_at', (sheet_id,))]

    def add_rule(self, sheet_id: str, pattern: str, category: str) -> Dict[str, Any]:
        rule = {'id': uuid4().hex, 'sheet_id': sheet_id, 'pattern': pattern, 'category': category, 'created_at': now()}
        with self.connect() as db:
            db.execute('INSERT INTO rules VALUES (:id,:sheet_id,:pattern,:category,:created_at)', rule)
        return rule

    def delete_rule(self, sheet_id: str, rule_id: str) -> None:
        with self.connect() as db:
            if db.execute('DELETE FROM rules WHERE id=? AND sheet_id=?', (rule_id, sheet_id)).rowcount == 0:
                raise KeyError(rule_id)

    # Proposals and links -------------------------------------------------------------------------
    def propose(self, sheet_id: str, proposal: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Store a proposal; a pending one with the same key (the same account, holding or figure) is replaced by the newer one.

        Returns None when the same change was already applied (nothing new to propose).
        """
        stamp = now()
        with self.connect() as db:
            last = db.execute("SELECT body FROM proposals WHERE sheet_id=? AND key=? AND status='applied' ORDER BY updated_at DESC LIMIT 1", (sheet_id, proposal['key'])).fetchone()
            if last:
                applied = json.loads(last[0])
                written = applied.get('applied_payload') or applied.get('payload') or {}
                if all(written.get(field) == value for field, value in json.loads(json.dumps(proposal['payload'], default=str)).items()):
                    return None  # nothing the sheet does not already have
            db.execute("UPDATE proposals SET status='superseded', updated_at=? WHERE sheet_id=? AND key=? AND status='pending'", (stamp, sheet_id, proposal['key']))
            body = {'id': uuid4().hex, 'sheet_id': sheet_id, 'status': 'pending', 'created_at': stamp, **proposal}
            db.execute('INSERT INTO proposals VALUES (?,?,?,?,?,?,?)', (body['id'], sheet_id, proposal['key'], 'pending', stamp, stamp, json.dumps(body, default=str)))
        return body

    def proposals(self, sheet_id: str, status: Optional[str] = 'pending') -> List[Dict[str, Any]]:
        with self.connect() as db:
            rows = db.execute('SELECT status, body, updated_at FROM proposals WHERE sheet_id=?' + (' AND status=?' if status else '') + ' ORDER BY created_at DESC LIMIT 500',
                              (sheet_id, status) if status else (sheet_id,)).fetchall()
        return [{**json.loads(row[1]), 'status': row[0], 'updated_at': row[2]} for row in rows]

    def proposal(self, sheet_id: str, proposal_id: str) -> Dict[str, Any]:
        with self.connect() as db:
            row = db.execute('SELECT status, body FROM proposals WHERE id=? AND sheet_id=?', (proposal_id, sheet_id)).fetchone()
        if row is None:
            raise KeyError(proposal_id)
        return {**json.loads(row[1]), 'status': row[0]}

    def set_status(self, sheet_id: str, proposal_id: str, status: str, **extra: Any) -> Dict[str, Any]:
        proposal = {**self.proposal(sheet_id, proposal_id), **extra, 'status': status}
        with self.connect() as db:
            db.execute('UPDATE proposals SET status=?, updated_at=?, body=? WHERE id=?', (status, now(), json.dumps(proposal, default=str), proposal_id))
        return proposal

    def link(self, sheet_id: str, key: str) -> Optional[str]:
        with self.connect() as db:
            row = db.execute('SELECT item_id FROM links WHERE sheet_id=? AND key=?', (sheet_id, key)).fetchone()
        return row[0] if row else None

    def set_link(self, sheet_id: str, key: str, item_id: str) -> None:
        with self.connect() as db:
            db.execute('INSERT INTO links VALUES (?,?,?) ON CONFLICT(sheet_id, key) DO UPDATE SET item_id=excluded.item_id', (sheet_id, key, item_id))

    def forget_sheet(self, sheet_id: str) -> None:
        with self.connect() as db:
            for table in ('transactions', 'documents', 'accounts', 'rules', 'proposals', 'links'):
                db.execute(f'DELETE FROM {table} WHERE sheet_id=?', (sheet_id,))
