"""From parsed files and stored transactions to balance-sheet proposals and a monthly cash-flow picture. Pure functions."""
from __future__ import annotations

import re
import statistics
from collections import defaultdict
from datetime import date
from decimal import Decimal
from typing import Any, Dict, List, Optional

from .categorize import CATEGORIES
from .detect import Parsed
from .normalize import plain

ZERO = Decimal(0)
INCOME = ('salary', 'interest_income', 'other_income')
DEBT = {'auto_loan': 'auto_loan', 'student_loan': 'student_loan'}
MORTGAGE = re.compile(r'\b(MORTGAGE|MTG|HOME LOAN|LOANCARE|MR\.? COOPER|ROCKET)\b', re.I)


def _money(value: Decimal) -> str:
    return plain(value.quantize(Decimal('0.01')))


def _merchant(description: str) -> str:
    words = re.sub(r'[^A-Z ]', ' ', description.upper()).split()
    noise = {'PMT', 'PAYMENT', 'ACH', 'DEBIT', 'WEB', 'PPD', 'ID', 'ONLINE', 'AUTOPAY', 'AUTO', 'DES', 'CO', 'INDN', 'TEL'}
    kept = [word for word in words if word not in noise and len(word) > 1][:3]
    return ' '.join(kept).title() or description[:30]


def proposals_for(parsed: Parsed, account: Optional[Dict[str, Any]], document: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Balance-sheet proposals one parsed table or statement supports on its own."""
    evidence = {'document_id': document['id'], 'filename': document['filename']}
    out: List[Dict[str, Any]] = []
    if parsed.kind == 'transactions' and account:
        balance = Decimal(account['balance']) if account.get('balance') is not None else None
        as_of = account.get('balance_date')
        if account['kind'] == 'credit_card':
            owed = abs(balance) if balance is not None and balance != 0 else balance
            out.append({'key': f"account:{account['id']}", 'kind': 'item', 'confidence': 'high' if balance is not None else 'low',
                        'title': f"{account['name']}: {'$' + format(owed, ',.2f') + ' owed' if owed is not None else 'balance owed'}",
                        'detail': f'Statement balance as of {as_of}' if balance is not None else 'The file has no balance column: enter the balance you owe to add it',
                        'needs': [] if balance is not None else ['value'],
                        'payload': {'kind': 'liability', 'category': 'credit_card', 'name': account['name'], 'institution': account.get('institution'),
                                    'value': plain(owed) if owed is not None else None, 'notes': f"From {document['filename']}" + (f' (balance as of {as_of})' if as_of else '')},
                        **evidence})
        elif balance is not None:
            out.append({'key': f"account:{account['id']}", 'kind': 'item', 'confidence': 'high', 'title': f"{account['name']}: ${balance:,.2f}",
                        'detail': f'Ending balance on {as_of}', 'needs': [],
                        'payload': {'kind': 'asset', 'category': 'cash', 'name': account['name'], 'institution': account.get('institution'), 'value': plain(max(balance, ZERO)),
                                    'notes': f"From {document['filename']} (balance as of {as_of})"}, **evidence})
    if parsed.kind == 'holdings' and account:
        category = 'retirement' if account['kind'] == 'retirement' else 'investments'
        for position in parsed.positions:
            value = position.get('market_value')
            if position.get('cash'):
                out.append({'key': f"holding:{account['id']}:cash", 'kind': 'item', 'confidence': 'high', 'title': f"{account['name']}: cash ${value:,.2f}",
                            'detail': 'Cash and money-market balance in the account', 'needs': [],
                            'payload': {'kind': 'asset', 'category': 'cash' if category == 'investments' else category, 'name': f"{account['name']} cash",
                                        'institution': account.get('institution'), 'value': plain(value), 'notes': f"From {document['filename']}"}, **evidence})
                continue
            symbol = position.get('symbol')
            tradable = bool(symbol and re.fullmatch(r'\^?[A-Z0-9][A-Z0-9.\-]{0,19}', symbol) and position.get('quantity'))
            title = f"{symbol or position.get('name')}: {format(position['quantity'], 'f') + ' shares' if position.get('quantity') else ''}" + (f" (${value:,.2f})" if value is not None else '')
            payload = {'kind': 'asset', 'category': category, 'name': f"{symbol or position.get('name') or 'Holding'} ({account['name']})"[:80], 'institution': account.get('institution'),
                       'notes': f"From {document['filename']}"}
            if tradable:
                payload.update(valuation='holding', symbol=symbol, quantity=plain(position['quantity']),
                               cost_basis=plain(position['cost_basis']) if position.get('cost_basis') is not None else None, value=plain(value) if value is not None else None)
            else:
                payload.update(valuation='manual', value=plain(value) if value is not None else None)
            out.append({'key': f"holding:{account['id']}:{symbol or position.get('name')}", 'kind': 'item', 'confidence': 'high' if tradable or value is not None else 'low',
                        'title': title, 'detail': 'Valued at market prices once QuanTerm has a quote' if tradable else 'No ticker: kept at the value in the file',
                        'needs': [] if tradable or value is not None else ['value'], 'payload': payload, **evidence})
    if parsed.kind == 'pnl' and parsed.pnl:
        report = parsed.pnl
        months = Decimal(report['months'])
        payload = {}
        if report.get('income') is not None:
            payload['monthly_income'] = _money(report['income'] / months)
        if report.get('expenses') is not None:
            payload['monthly_expenses'] = _money(abs(report['expenses']) / months)
        if payload:
            out.append({'key': 'sheet:income_expenses', 'kind': 'sheet', 'confidence': 'medium',
                        'title': ' · '.join(f"{label} ${Decimal(payload[key]):,.0f}/mo" for key, label in (('monthly_income', 'Income'), ('monthly_expenses', 'Expenses')) if key in payload),
                        'detail': f"From the P&L report over {report['months']} month{'s' if report['months'] != 1 else ''}", 'needs': [], 'payload': payload, **evidence})
    return out


def _complete_months(dates: List[str]) -> List[str]:
    """Months fully covered by the data: the first month counts if data starts by the 5th, the last if it runs to the 25th."""
    first, last = date.fromisoformat(dates[0]), date.fromisoformat(dates[-1])
    months = []
    year, month = first.year, first.month
    while (year, month) <= (last.year, last.month):
        key = f'{year:04d}-{month:02d}'
        starts = (year, month) != (first.year, first.month) or first.day <= 5
        ends = (year, month) != (last.year, last.month) or last.day >= 25
        if starts and ends:
            months.append(key)
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return months


def cashflow(transactions: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Monthly income and spending from stored transactions (transfers and card payments excluded; refunds reduce spending)."""
    if not transactions:
        return {'months': [], 'monthly': [], 'average_income': None, 'average_expenses': None, 'savings_rate': None, 'by_category': [], 'recurring': [], 'range': None}
    dates = sorted(row['date'] for row in transactions)
    complete = _complete_months(dates)
    per_month: Dict[str, Dict[str, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
    for row in transactions:
        amount = Decimal(row['amount'])
        month = row['date'][:7]
        if row['flow'] == 'transfer':
            continue
        if row['category'] in INCOME and amount > 0:
            per_month[month]['income'] += amount
        elif row['flow'] == 'expense' or row['category'] == 'refund':
            per_month[month]['expenses'] -= amount  # outflows are negative; refunds (positive) reduce spending
        per_month[month][f"cat:{row['category']}"] -= amount
    all_months = sorted(per_month)
    monthly = [{'month': month, 'income': _money(per_month[month]['income']), 'expenses': _money(per_month[month]['expenses']),
                'net': _money(per_month[month]['income'] - per_month[month]['expenses']), 'complete': month in complete} for month in all_months]
    basis = complete or all_months
    span = len(basis) if complete else max(1.0, (date.fromisoformat(dates[-1]) - date.fromisoformat(dates[0])).days / 30.4375)
    income = sum((per_month[m]['income'] for m in basis), ZERO) / Decimal(str(span))
    expenses = sum((per_month[m]['expenses'] for m in basis), ZERO) / Decimal(str(span))
    categories: Dict[str, Decimal] = defaultdict(Decimal)
    for month in basis:
        for key, value in per_month[month].items():
            if key.startswith('cat:'):
                categories[key[4:]] += value
    by_category = sorted(({'category': key, 'label': CATEGORIES.get(key, (key, ''))[0], 'flow': CATEGORIES.get(key, ('', 'expense'))[1],
                           'monthly': _money(abs(total) / Decimal(str(span)))} for key, total in categories.items() if total and CATEGORIES.get(key, ('', ''))[1] != 'transfer'),
                         key=lambda row: -Decimal(row['monthly']))
    recurring = []
    groups: Dict[tuple, List[Dict[str, Any]]] = defaultdict(list)
    for row in transactions:
        amount = Decimal(row['amount'])
        if amount >= 0:
            continue
        kind = DEBT.get(row['category']) or ('mortgage' if row['category'] == 'housing' and MORTGAGE.search(row['description']) else None)
        if kind:
            groups[(kind, _merchant(row['description']))].append(row)
    for (kind, merchant), rows in groups.items():
        months = {row['date'][:7] for row in rows}
        if len(months) >= 2 or len(all_months) <= 1:
            payment = statistics.median(abs(Decimal(row['amount'])) for row in rows)
            recurring.append({'kind': kind, 'merchant': merchant, 'monthly_payment': _money(Decimal(payment)), 'months_seen': len(months), 'last_date': max(row['date'] for row in rows)})
    return {'months': basis, 'complete': bool(complete), 'monthly': monthly, 'average_income': _money(income), 'average_expenses': _money(expenses),
            'savings_rate': round(float((income - expenses) / income), 4) if income > 0 else None, 'by_category': by_category,
            'recurring': sorted(recurring, key=lambda row: -Decimal(row['monthly_payment'])), 'range': {'start': dates[0], 'end': dates[-1]}}


def cashflow_proposals(summary: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Monthly income and expenses from transactions, and liabilities behind recurring loan payments."""
    out = []
    if summary.get('average_income') is not None:
        months = len(summary['months'])
        out.append({'key': 'sheet:income_expenses', 'kind': 'sheet', 'confidence': 'high' if summary.get('complete') and months >= 3 else 'medium' if summary.get('complete') else 'low',
                    'title': f"Income ${Decimal(summary['average_income']):,.0f}/mo · Expenses ${Decimal(summary['average_expenses']):,.0f}/mo",
                    'detail': (f"Average of {months} complete month{'s' if months != 1 else ''} of transactions" if summary.get('complete')
                               else 'Less than one complete month of transactions: a rough estimate') + ' (transfers and card payments excluded)',
                    'needs': [], 'payload': {'monthly_income': summary['average_income'], 'monthly_expenses': summary['average_expenses']},
                    'document_id': None, 'filename': 'all imported transactions'})
    labels = {'mortgage': ('mortgage', 'Mortgage'), 'auto_loan': ('auto_loan', 'Auto loan'), 'student_loan': ('student_loan', 'Student loan')}
    for row in summary.get('recurring', []):
        category, label = labels[row['kind']]
        out.append({'key': f"debt:{row['kind']}:{row['merchant'].lower()}", 'kind': 'item', 'confidence': 'medium',
                    'title': f"{label} ({row['merchant']}): ${Decimal(row['monthly_payment']):,.0f}/mo", 'needs': ['value'],
                    'detail': f"Recurring payment seen in {row['months_seen']} month{'s' if row['months_seen'] != 1 else ''}; enter the balance still owed to add it",
                    'payload': {'kind': 'liability', 'category': category, 'name': f"{label}: {row['merchant']}", 'monthly_payment': row['monthly_payment'], 'value': None,
                                'notes': 'Payment detected from imported transactions'},
                    'document_id': None, 'filename': 'all imported transactions'})
    return out
