"""What a table is (transactions, holdings or a P&L report), which column holds what, and the account it belongs to."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

from .normalize import date_order, parse_amount, parse_date
from .readers import Table

FIELDS: Dict[str, Tuple[str, ...]] = {
    'date': ('transaction date', 'trans date', 'trans. date', 'date', 'posting date', 'post date', 'posted date', 'posted', 'trade date', 'txn date', 'value date', 'run date'),
    'description': ('description', 'transaction description', 'payee', 'merchant', 'merchant name', 'name', 'details', 'narrative', 'transaction', 'activity', 'action'),
    'memo': ('memo', 'notes', 'note', 'reference', 'extended details', 'additional information'),
    'amount': ('amount', 'transaction amount', 'amount (usd)', 'amount usd', 'net amount', 'amt', 'amount ($)'),
    'debit': ('debit', 'debits', 'withdrawal', 'withdrawals', 'withdrawal amount', 'money out', 'charges', 'paid out', 'outflow', 'debit amount', 'spent'),
    'credit': ('credit', 'credits', 'deposit', 'deposits', 'deposit amount', 'money in', 'paid in', 'inflow', 'credit amount', 'received'),
    'balance': ('balance', 'running balance', 'running bal.', 'running bal', 'available balance', 'ledger balance', 'closing balance', 'balance ($)'),
    'category': ('category', 'categories', 'transaction category'),
    'type': ('type', 'transaction type', 'dr/cr', 'debit/credit', 'cr/dr'),
    'account': ('account', 'account name', 'account number', 'card', 'card number', 'card no.', 'card member', 'account type'),
    'symbol': ('symbol', 'ticker', 'symbol/cusip', 'security id', 'ticker symbol'),
    'quantity': ('quantity', 'shares', 'units', 'qty', 'share balance', 'shares held', 'quantity held'),
    'price': ('price', 'last price', 'current price', 'market price', 'close price', 'price ($)', 'last'),
    'market_value': ('market value', 'current value', 'value', 'total value', 'marketvalue', 'position value', 'market value ($)', 'current value ($)'),
    'cost_basis': ('cost basis', 'cost basis total', 'total cost', 'book value', 'cost', 'total cost basis', 'cost basis ($)'),
    'security': ('security description', 'security name', 'investment name', 'description', 'name', 'security'),
}
CARD_HINTS = re.compile(r'\b(credit card|card ?member|visa|mastercard|master card|amex|american express|discover|sapphire|freedom|venture|quicksilver|platinum card|gold card|card ending)\b', re.I)
SAVINGS_HINTS = re.compile(r'\bsavings?\b|\bmoney market\b|\bhigh[- ]yield\b', re.I)
RETIREMENT_HINTS = re.compile(r'\b(401\s?\(?k\)?|403\s?\(?b\)?|ira|roth|retirement|457|sep ira|simple ira|tsp)\b', re.I)
PAYMENT_HINTS = re.compile(r'\b(payment|thank you|autopay|auto pay|epay|online pymt|pymt)\b', re.I)
MONTHS = re.compile(r'^(jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\s*(\d{2,4})?$', re.I)


def _key(text: str) -> str:
    return re.sub(r'\s+', ' ', re.sub(r'[^a-z0-9$()/ .%-]', ' ', text.lower())).strip()


def map_columns(header: List[str], wanted: Tuple[str, ...]) -> Dict[str, int]:
    """Field → column index. Exact header matches first, then headers that contain a synonym; each column is used once."""
    keys = [_key(cell) for cell in header]
    found: Dict[str, int] = {}
    used = set()
    for exact in (True, False):
        for name in wanted:
            if name in found:
                continue
            for synonym in FIELDS[name]:
                hit = next((i for i, key in enumerate(keys) if i not in used and (key == synonym if exact else re.search(rf'\b{re.escape(synonym)}\b', key))), None)
                if hit is not None:
                    found[name] = hit
                    used.add(hit)
                    break
    return found


@dataclass
class Account:
    kind: str  # checking, savings, credit_card, brokerage, retirement
    name: str
    institution: Optional[str] = None
    last4: Optional[str] = None
    currency: str = 'USD'
    balance: Optional[Decimal] = None
    balance_date: Optional[str] = None


@dataclass
class Parsed:
    """One table or statement, normalised. Amounts are from the account holder's side: money in is positive."""
    kind: str  # transactions, holdings, pnl
    account: Optional[Account]
    transactions: List[Dict[str, Any]] = field(default_factory=list)
    positions: List[Dict[str, Any]] = field(default_factory=list)
    pnl: Optional[Dict[str, Any]] = None
    notes: List[str] = field(default_factory=list)
    source: str = ''


def pretty(name: str) -> str:
    """'ROTH IRA' → 'Roth IRA', '401K PLAN' → '401(k) Plan'."""
    words = {'ira': 'IRA', 'hsa': 'HSA', 'sep': 'SEP', 'etf': 'ETF', '401k': '401(k)', '403b': '403(b)', 'llc': 'LLC', 'usa': 'USA', 'fsa': 'FSA', 'tsp': 'TSP'}
    return ' '.join(words.get(word.lower(), word.capitalize()) for word in name.split())


def _last4(text: str) -> Optional[str]:
    match = re.search(r'(?:x|\*|#|ending(?: in)?|acct\.?|account|card|…|\.\.\.)\s*[-:]?\s*(\d{4})\b', text, re.I) or \
        re.search(r'(?<=[A-Za-z])(\d{4})(?=[\s_\-.]|$)', text)  # Chase1234_Activity.csv
    if match and re.fullmatch(r'(19|20)\d\d', match.group(1)) and not re.search(r'(?:x|\*|ending|…)\s*' + match.group(1), text, re.I):
        return None  # a year, not an account number
    return match.group(1) if match else None


def account_from(context: str, kind: str, fallback_name: str) -> Account:
    """Account details from file name and preamble lines: kind hints, last four digits, a readable name."""
    if kind == 'holdings':
        account_kind = 'retirement' if RETIREMENT_HINTS.search(context) else 'brokerage'
    else:
        account_kind = 'credit_card' if CARD_HINTS.search(context) else 'savings' if SAVINGS_HINTS.search(context) else 'checking'
    institution = next((('American Express' if name == 'Amex' else name) for name in ('Chase', 'Bank of America', 'Wells Fargo', 'Citi', 'Capital One', 'American Express', 'Amex', 'Discover', 'US Bank', 'PNC',
                                          'Ally', 'Schwab', 'Fidelity', 'Vanguard', 'Robinhood', 'E*TRADE', 'Merrill', 'TD', 'SoFi', 'Marcus', 'Apple Card', 'USAA', 'Navy Federal')
                        if re.search(rf'(?<![A-Za-z]){re.escape(name)}(?![A-Za-z])', context, re.I)), None)
    stem = re.sub(r'\.(csv|tsv|txt|xlsx|xlsm|ofx|qfx)$', '', fallback_name, flags=re.I).split(' › ')[0]
    stem = re.sub(r'[_\-]+', ' ', stem).strip()
    last4 = _last4(context)
    label = {'credit_card': 'Credit card', 'savings': 'Savings', 'checking': 'Checking', 'brokerage': 'Brokerage', 'retirement': 'Retirement'}[account_kind]
    name = ' '.join(part for part in (institution, label if not institution or label.lower() not in stem.lower() else None) if part) or stem
    if last4:
        name = f'{name} …{last4}'
    return Account(account_kind, name if institution else (stem or label), institution, last4)


def _flip_card(rows: List[Dict[str, Any]]) -> bool:
    """Card exports often show charges as positive and payments as negative; detect that so charges become outflows."""
    payments = [row['amount'] for row in rows if PAYMENT_HINTS.search(row['description'])]
    others = [row['amount'] for row in rows if not PAYMENT_HINTS.search(row['description'])]
    if not others:
        return False
    positive = sum(1 for value in others if value > 0) / len(others)
    return positive > 0.6 and (not payments or sum(1 for value in payments if value < 0) >= len(payments) / 2)


def _sign_from_balance(rows: List[Dict[str, Any]]) -> Optional[int]:
    """With a running balance and unsigned amounts, the sign that makes balances add up (+1 as given, −1 flipped)."""
    with_balance = [row for row in rows if row.get('balance') is not None]
    if len(with_balance) < 3:
        return None
    votes = 0
    for order in (with_balance, list(reversed(with_balance))):
        for previous, current in zip(order, order[1:]):
            change = current['balance'] - previous['balance']
            if change == current['amount']:
                votes += 1
            elif change == -current['amount']:
                votes -= 1
    return 1 if votes > 0 else -1 if votes < 0 else None


def parse_transactions(table: Table, columns: Dict[str, int], context: str) -> Parsed:
    get = lambda row, name: row[columns[name]] if name in columns and columns[name] < len(row) else ''
    order = date_order(get(row, 'date') for row in table.rows[:200])
    account = account_from(context, 'transactions', table.name)
    rows, skipped = [], 0
    for row in table.rows:
        day = parse_date(get(row, 'date'), order)
        if 'amount' in columns:
            amount = parse_amount(get(row, 'amount'))
            kind = get(row, 'type').strip().lower()
            if amount is not None and amount > 0 and kind in ('debit', 'dr', 'withdrawal', 'sale', 'purchase'):
                amount = -amount
        else:
            debit, credit = parse_amount(get(row, 'debit')), parse_amount(get(row, 'credit'))
            amount = None if debit is None and credit is None else (abs(credit or 0) - abs(debit or 0))
        description = ' '.join(part for part in (get(row, 'description'),) if part).strip() or get(row, 'memo').strip()
        if day is None or amount is None or not description or re.match(r'(?i)^(total|beginning balance|ending balance|opening balance|closing balance)\b', description):
            skipped += 1
            continue
        rows.append({'date': day, 'amount': amount, 'description': description[:200], 'memo': (get(row, 'memo') or None) and get(row, 'memo')[:200],
                     'category': get(row, 'category') or None, 'balance': parse_amount(get(row, 'balance')), 'account_hint': get(row, 'account') or None})
    notes = []
    if account.kind == 'credit_card' and rows and _flip_card(rows):
        for row in rows:
            row['amount'] = -row['amount']
        notes.append('charges were shown as positive amounts (card convention) and were turned into outflows')
    elif account.kind != 'credit_card' and rows and all(row['amount'] >= 0 for row in rows):
        sign = _sign_from_balance(rows)
        if sign is None and rows and all(row['amount'] >= 0 for row in rows):
            notes.append('every amount is positive and there is no debit/credit column: check that withdrawals were not counted as deposits')
    if account.kind != 'credit_card' and rows and not CARD_HINTS.search(context):
        payments = [row for row in rows if PAYMENT_HINTS.search(row['description'])]
        if payments and len(payments) >= len(rows) * 0.05 and _flip_card(rows):
            account.kind = 'credit_card'  # looks like a card export without card words in its name
            for row in rows:
                row['amount'] = -row['amount']
            notes.append('read as a credit card (charges positive, payments negative)')
    dated = [row for row in rows if row['balance'] is not None]
    if dated:
        chronological = sorted(enumerate(dated), key=lambda pair: (pair[1]['date'], pair[0] if dated[0]['date'] <= dated[-1]['date'] else -pair[0]))
        account.balance, account.balance_date = chronological[-1][1]['balance'], chronological[-1][1]['date']
        if account.kind == 'credit_card' and account.balance is not None and account.balance > 0 and _flip_card([{'amount': Decimal(1), 'description': ''}]):
            pass
    if skipped:
        notes.append(f'{skipped} rows without a date, amount or description were skipped (headers, totals, blank lines)')
    return Parsed('transactions', account, rows, notes=notes, source=table.name)


def parse_holdings(table: Table, columns: Dict[str, int], context: str) -> Parsed:
    get = lambda row, name: row[columns[name]] if name in columns and columns[name] < len(row) else ''
    account = account_from(context, 'holdings', table.name)
    positions, cash = [], Decimal(0)
    for row in table.rows:
        symbol = re.sub(r'[*\s]+$', '', get(row, 'symbol').strip()).upper()
        name = get(row, 'security').strip()
        quantity, price, value, cost = (parse_amount(get(row, key)) for key in ('quantity', 'price', 'market_value', 'cost_basis'))
        label = f'{symbol} {name}'.lower()
        if not symbol or re.match(r'(?i)^(total|account total|pending|grand total)', symbol) or re.match(r'(?i)^(total|account total)', name):
            continue
        is_cash = bool(re.search(r'money market|cash|core position|sweep|fdic', label)) or get(row, 'symbol').strip().endswith('**') or symbol in ('CASH', 'USD')
        if is_cash:
            cash += value if value is not None else (quantity or Decimal(0)) * (price or Decimal(1))
            continue
        if value is None and quantity is not None and price is not None:
            value = quantity * price
        if quantity is None and value is None:
            continue
        positions.append({'symbol': symbol, 'name': name or None, 'quantity': quantity, 'price': price, 'market_value': value, 'cost_basis': cost})
    notes = []
    if cash:
        positions.append({'symbol': None, 'name': 'Cash and money market', 'quantity': None, 'price': None, 'market_value': cash, 'cost_basis': None, 'cash': True})
    if not positions:
        notes.append('no positions found')
    return Parsed('holdings', account, positions=positions, notes=notes, source=table.name)


def parse_pnl(table: Table, context: str) -> Parsed:
    """A profit-and-loss report: label rows with totals. Uses a Total column when there is one, else sums the period columns."""
    numeric_columns = [i for i in range(1, len(table.header)) if sum(1 for row in table.rows if parse_amount(row[i]) is not None) >= max(2, len(table.rows) // 4)]
    total_column = next((i for i in numeric_columns if re.search(r'(?i)total', table.header[i])), None)
    month_columns = [i for i in numeric_columns if MONTHS.match(table.header[i].strip())]
    def value(row: List[str]) -> Optional[Decimal]:
        if total_column is not None:
            return parse_amount(row[total_column])
        values = [parse_amount(row[i]) for i in (month_columns or numeric_columns)]
        values = [v for v in values if v is not None]
        return sum(values, Decimal(0)) if values else None
    lines = {re.sub(r'\s+', ' ', row[0]).strip().lower(): value(row) for row in table.rows if row and row[0].strip()}
    pick = lambda *patterns: next((amount for label, amount in lines.items() for pattern in patterns if amount is not None and re.fullmatch(pattern, label)), None)
    income = pick(r'total (income|revenues?|sales)', r'(income|revenues?|sales)', r'total operating income', r'gross income')
    expenses = pick(r'total (expenses|expenditures|spending|operating expenses|outgoings)', r'(expenses|expenditures|spending)')
    net = pick(r'net (income|profit|savings|operating income)', r'net (income|profit) \(loss\)', r'net')
    if expenses is None and income is not None and net is not None:
        expenses = income - net
    months = len(month_columns) or None
    span = re.search(r'(?i)(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s*(\d{4})?\s*(?:-|–|to|through)\s*(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s*(\d{4})', context)
    notes = []
    if months is None and span:
        names = ['jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec']
        first, last = names.index(span.group(1).lower()[:3]), names.index(span.group(3).lower()[:3])
        start_year = int(span.group(2) or span.group(4))
        months = (int(span.group(4)) - start_year) * 12 + last - first + 1
    if months is None:
        months = 12 if re.search(r'(?i)\b(annual|year|yearly|fy\s?\d{2,4}|ytd)\b', context) else None
        notes.append('the report period was not stated; assumed a full year' if months else 'the report period was not stated; amounts are treated as one month')
        months = months or 1
    if income is None and expenses is None:
        notes.append('no income or expense totals found (looked for rows such as "Total Income" and "Total Expenses")')
    return Parsed('pnl', None, pnl={'income': income, 'expenses': expenses, 'net': net, 'months': months,
                                     'lines': {label: amount for label, amount in list(lines.items())[:200] if amount is not None}}, notes=notes, source=table.name)


def classify(table: Table, filename: str) -> Parsed:
    """Transactions, holdings or a P&L report; ValueError naming the columns when it is none of them."""
    context = re.sub(r'[_]+', ' ', ' '.join([filename, table.name, *table.preamble]))
    holdings = map_columns(table.header, ('symbol', 'quantity', 'price', 'market_value', 'cost_basis', 'security', 'account'))
    if 'symbol' in holdings and ('quantity' in holdings or 'market_value' in holdings):
        names = list(dict.fromkeys(row[holdings['account']] for row in table.rows if 'account' in holdings and holdings['account'] < len(row) and row[holdings['account']].strip()))
        parsed = parse_holdings(table, holdings, ' '.join([context, *names[:3]]))
        if len(names) == 1 and parsed.account and not re.fullmatch(r'[\w-]*\d[\w-]*', names[0]):
            parsed.account.name = f'{parsed.account.institution + " " if parsed.account.institution else ""}{pretty(names[0])}'
        return parsed
    transactions = map_columns(table.header, ('date', 'amount', 'debit', 'credit', 'description', 'memo', 'balance', 'category', 'type', 'account'))
    if 'date' in transactions and ('amount' in transactions or 'debit' in transactions or 'credit' in transactions) and ('description' in transactions or 'memo' in transactions):
        return parse_transactions(table, transactions, context)
    labels = [row[0].lower() for row in table.rows if row and row[0]]
    if any(re.search(r'income|revenue|expense|net (income|profit)', label) for label in labels):
        return parse_pnl(table, context)
    raise ValueError(f'{table.name}: could not tell what this table is (columns: {", ".join(cell for cell in table.header if cell)[:200]}). '
                     'Expected transactions (date, description, amount), holdings (symbol, quantity) or a P&L report (income and expense rows).')
