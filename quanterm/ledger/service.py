"""The ledger service: ingest files for a balance sheet, keep transactions categorised, propose balance-sheet changes and apply the ones accepted.

Applying goes through a ``BalanceClient`` (the Balance Sheet API), so the ledger never writes another
service's data directly. Accepted items are linked to their source account or holding, so a newer
statement updates the same item instead of adding another.
"""
from __future__ import annotations

import hashlib
from decimal import Decimal
from typing import Any, Dict, List, Optional, Protocol

from . import categorize, detect, infer, interpret, readers
from .normalize import plain
from .store import LedgerStore, now


class BalanceClient(Protocol):
    def get_sheet(self, sheet_id: str) -> Dict[str, Any]: ...
    def add_item(self, sheet_id: str, payload: Dict[str, Any]) -> Dict[str, Any]: ...
    def update_item(self, sheet_id: str, item_id: str, payload: Dict[str, Any]) -> Dict[str, Any]: ...
    def update_sheet(self, sheet_id: str, payload: Dict[str, Any]) -> Dict[str, Any]: ...


OFX_KINDS = {'checking': 'checking', 'savings': 'savings', 'moneymrkt': 'savings', 'cd': 'savings', 'credit_card': 'credit_card', 'investment': 'brokerage'}


def from_statement(statement: readers.Statement, filename: str) -> List[detect.Parsed]:
    """OFX/QFX statements as parsed tables: their transactions, balance and positions are already structured."""
    from .normalize import parse_amount
    kind = OFX_KINDS.get(statement.account_type, 'checking')
    context = f'{filename} {statement.institution or ""}'
    account = detect.account_from(context, 'holdings' if kind == 'brokerage' else 'transactions', filename)
    account.kind = 'retirement' if kind == 'brokerage' and detect.RETIREMENT_HINTS.search(context) else kind
    account.institution = account.institution or statement.institution
    account.last4 = (statement.account_id or '')[-4:] or account.last4
    label = {'credit_card': 'Credit card', 'savings': 'Savings', 'checking': 'Checking', 'brokerage': 'Brokerage', 'retirement': 'Retirement'}[account.kind]
    account.name = ' '.join(part for part in (account.institution, label, f'…{account.last4}' if account.last4 else None) if part)
    account.currency = (statement.currency or 'USD').upper()
    account.balance = parse_amount(statement.balance)
    account.balance_date = statement.balance_date or statement.end
    parsed = []
    rows = [{'date': row['date'], 'amount': parse_amount(row['amount']), 'description': (row['description'] or row.get('memo') or row.get('type') or 'Transaction')[:200],
             'memo': row.get('memo'), 'category': None, 'balance': None} for row in statement.transactions if row['date'] and parse_amount(row['amount']) is not None]
    if account.kind in ('brokerage', 'retirement'):
        positions = [{'symbol': (position['symbol'] or '').upper() or None, 'name': position['name'], 'quantity': parse_amount(position['quantity']),
                      'price': parse_amount(position['price']), 'market_value': parse_amount(position['market_value']), 'cost_basis': None} for position in statement.positions]
        cash = parse_amount(statement.cash_balance)
        if cash:
            positions.append({'symbol': None, 'name': 'Cash and money market', 'quantity': None, 'price': None, 'market_value': cash, 'cost_basis': None, 'cash': True})
        parsed.append(detect.Parsed('holdings', account, positions=positions, source=filename))
        if rows:
            parsed.append(detect.Parsed('transactions', detect.Account(account.kind, account.name, account.institution, account.last4, account.currency), rows, source=filename))
    else:
        parsed.append(detect.Parsed('transactions', account, rows, source=filename))
    return parsed


class LedgerService:
    def __init__(self, store: Optional[LedgerStore] = None, *, interpreter: Optional[interpret.Model] = None) -> None:
        self.store = store or LedgerStore()
        # Optional last-resort reader for PDFs the rules cannot parse: a callable prompt → text (a local model).
        self.interpreter = interpreter

    # Ingestion -----------------------------------------------------------------------------------
    def ingest(self, sheet_id: str, filename: str, data: bytes, *, currency: str = 'USD') -> Dict[str, Any]:
        """Parse one file, store its transactions and propose balance-sheet changes. The file itself is not kept."""
        filename = (filename or 'upload').replace('\\', '/').split('/')[-1][:120]
        if not filename.lower().endswith(readers.EXTENSIONS):
            raise ValueError(f'{filename}: use CSV, TSV, Excel (.xlsx), PDF or OFX/QFX')
        sha = hashlib.sha256(data).hexdigest()
        earlier = self.store.find_document(sheet_id, sha)
        if earlier:
            raise ValueError(f"{filename} was already imported on {earlier['uploaded_at'][:10]} (as {earlier['filename']})")
        content = readers.read(data, filename)
        parsed: List[detect.Parsed] = []
        errors: List[str] = []
        for statement in content.get('statements', []):
            parsed += from_statement(statement, filename)
        for table in content.get('tables', []):
            try:
                parsed.append(detect.classify(table, filename))
            except ValueError as exc:
                errors.append(str(exc))
        if not parsed and content.get('text') and self.interpreter is not None:
            # The rules recognised nothing in the PDF's text; let the local model infer the transactions.
            parsed += interpret.interpret_statement(content['text'], self.interpreter, filename=filename, currency=currency)
        if not parsed:
            if content.get('text') is not None and self.interpreter is None:
                raise ValueError(errors[0] if errors else f'{filename}: no transactions recognised. Start the ledger service with '
                                 'QUANTERM_LEDGER_LLM=1 to let a local model read statements the rules cannot, or export the statement as CSV, Excel or OFX/QFX.')
            raise ValueError(errors[0] if errors else f'{filename}: nothing to import')
        document = self.store.add_document(sheet_id, filename, sha, {'parts': [], 'errors': errors})
        rules = self.store.rules(sheet_id)
        proposals: List[Dict[str, Any]] = []
        for part in parsed:
            account = self.store.upsert_account(sheet_id, part.account) if part.account else None
            if account and account['currency'] != currency:
                errors.append(f"{part.source}: {account['currency']} account in a {currency} sheet; amounts are not converted")
            summary: Dict[str, Any] = {'source': part.source, 'kind': part.kind, 'account_id': account and account['id'], 'account': account and account['name'],
                                       'notes': part.notes}
            if part.kind == 'transactions' and account:
                rows = []
                for row in part.transactions:
                    category, source = categorize.categorize(row['description'], row['amount'], memo=row.get('memo'), bank_category=row.get('category'), user_rules=rules)
                    rows.append({**row, 'amount': plain(row['amount']), 'category': category, 'category_source': source, 'flow': categorize.flow(category),
                                 'bank_category': row.get('category')})
                counts = self.store.add_transactions(sheet_id, account['id'], document['id'], rows)
                summary.update(transactions=len(rows), **counts, first_date=min((r['date'] for r in rows), default=None), last_date=max((r['date'] for r in rows), default=None))
            if part.kind == 'holdings':
                summary['positions'] = len(part.positions)
            if part.kind == 'pnl':
                summary['pnl'] = {key: (plain(value) if isinstance(value, Decimal) else value) for key, value in part.pnl.items() if key != 'lines'}
            document['parts'].append(summary)
            proposals += self._propose(sheet_id, infer.proposals_for(part, account, document))
        if any(part.kind == 'transactions' for part in parsed):
            proposals += self.refresh_cashflow(sheet_id)
        self.store.update_document(document)
        return {'document': document, 'proposals': proposals}

    def refresh_cashflow(self, sheet_id: str) -> List[Dict[str, Any]]:
        """Re-derive monthly income and expenses (and recurring loan payments) from every transaction, replacing pending proposals."""
        summary = infer.cashflow(self.store.all_transactions(sheet_id))
        return self._propose(sheet_id, infer.cashflow_proposals(summary))

    def _propose(self, sheet_id: str, proposals: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Store proposals. One for an account or holding already on the sheet becomes an update of that item (its balance is known there)."""
        stored = []
        for proposal in proposals:
            if self.store.link(sheet_id, proposal['key']) and proposal.get('needs'):
                proposal = {**proposal, 'needs': [], 'update': True, 'payload': {k: v for k, v in proposal['payload'].items() if v is not None and k != 'value'},
                            'detail': proposal['detail'].split(';')[0] + '; updates the item already on your sheet'}
            elif self.store.link(sheet_id, proposal['key']):
                proposal = {**proposal, 'update': True}
            found = self.store.propose(sheet_id, proposal)
            if found:
                stored.append(found)
        return stored

    def summary(self, sheet_id: str) -> Dict[str, Any]:
        return {**infer.cashflow(self.store.all_transactions(sheet_id)), 'accounts': self.store.accounts(sheet_id)}

    # Categories ----------------------------------------------------------------------------------
    def recategorize(self, sheet_id: str, transaction_id: str, category: str, *, remember: bool = False) -> Dict[str, Any]:
        if category not in categorize.CATEGORIES:
            raise ValueError(f'category must be one of {", ".join(categorize.CATEGORIES)}')
        row = self.store.set_category(sheet_id, transaction_id, category, categorize.flow(category))
        if remember:
            pattern = ' '.join(row['description'].upper().split()[:3])
            self.add_rule(sheet_id, pattern, category)
        self.refresh_cashflow(sheet_id)
        return row

    def add_rule(self, sheet_id: str, pattern: str, category: str) -> Dict[str, Any]:
        """A user rule ('description contains PATTERN → CATEGORY'); it recategorises every matching transaction not set by hand."""
        pattern = ' '.join(str(pattern or '').split())
        if not 2 <= len(pattern) <= 80:
            raise ValueError('pattern must be 2 to 80 characters')
        if category not in categorize.CATEGORIES:
            raise ValueError(f'category must be one of {", ".join(categorize.CATEGORIES)}')
        rule = self.store.add_rule(sheet_id, pattern, category)
        changed = 0
        for row in self.store.all_transactions(sheet_id):
            if row['category_source'] != 'user' and pattern.upper() in f"{row['description']} {row.get('memo') or ''}".upper() and row['category'] != category:
                self.store.set_category(sheet_id, row['id'], category, categorize.flow(category), source='rule')
                changed += 1
        self.refresh_cashflow(sheet_id)
        return {**rule, 'recategorized': changed}

    # Applying ------------------------------------------------------------------------------------
    def apply(self, sheet_id: str, proposal_id: str, balance: BalanceClient, overrides: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Write an accepted proposal to the balance sheet. Items already created from the same account or holding are updated."""
        proposal = self.store.proposal(sheet_id, proposal_id)
        if proposal['status'] != 'pending':
            raise ValueError(f"this proposal is {proposal['status']}")
        overrides = {key: value for key, value in (overrides or {}).items() if key in ('value', 'name', 'interest_rate', 'monthly_payment', 'category')}
        payload = {key: value for key, value in {**proposal['payload'], **overrides}.items() if value is not None}
        missing = [field for field in proposal.get('needs', []) if payload.get(field) in (None, '')]
        payload = {key: str(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else value for key, value in payload.items()}
        if missing:
            raise ValueError(f"enter {', '.join(missing)} before applying")
        if proposal['kind'] == 'sheet':
            balance.update_sheet(sheet_id, payload)
            return self.store.set_status(sheet_id, proposal_id, 'applied', applied_at=now(), applied_payload=payload)
        linked = self.store.link(sheet_id, proposal['key'])
        before = {item['id'] for item in balance.get_sheet(sheet_id)['items']}
        if linked in before:
            balance.update_item(sheet_id, linked, {key: value for key, value in payload.items() if key != 'kind'})
            item_id = linked
        else:
            after = balance.add_item(sheet_id, payload)
            item_id = next(item['id'] for item in after['items'] if item['id'] not in before)
            self.store.set_link(sheet_id, proposal['key'], item_id)
        return self.store.set_status(sheet_id, proposal_id, 'applied', applied_at=now(), item_id=item_id, updated_existing=linked in before, applied_payload=payload)

    def dismiss(self, sheet_id: str, proposal_id: str) -> Dict[str, Any]:
        if self.store.proposal(sheet_id, proposal_id)['status'] != 'pending':
            raise ValueError('only pending proposals can be dismissed')
        return self.store.set_status(sheet_id, proposal_id, 'dismissed')
