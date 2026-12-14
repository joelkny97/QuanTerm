"""Last-resort statement reader: when the deterministic rules recognise no transactions in a PDF's text,
a locally running language model infers them.

The model's answer is never trusted as given. ``interpret_statement`` conforms it here — dates and amounts are
re-parsed with the same normalisers the rule-based path uses, rows missing a date, amount or description are
dropped, and the count is capped — so only clean, typed transactions enter the ledger. The model only proposes;
nothing it returns is applied to a balance sheet without the user accepting the proposal.

The ``model`` is any callable turning a prompt into completion text, so this module stays free of a language-model
dependency and is easy to test with a stand-in. ``services.ledger`` wires in the configured chat model
(``quanterm.llm.config``), which is a local Ollama model when the assistant is set to the ``ollama`` provider.
"""
from __future__ import annotations

import json
import re
from typing import Any, Callable, Dict, List, Optional

from . import detect
from .normalize import parse_amount, parse_date

Model = Callable[[str], str]  # prompt → completion text

MAX_CHARS = 24_000       # statement text sent to the model
MAX_TRANSACTIONS = 2_000
KINDS = ('checking', 'savings', 'credit_card', 'brokerage', 'retirement')

PROMPT = """You convert a bank or credit-card statement into structured data.
Read the statement text below and reply with ONLY a JSON object — no prose, no code fences — shaped exactly like this:
{{"account": {{"kind": "checking|savings|credit_card|brokerage|retirement", "institution": string or null,
  "last4": string or null, "currency": "<ISO code>", "balance": number or null, "balance_date": "YYYY-MM-DD" or null}},
 "transactions": [{{"date": "YYYY-MM-DD", "description": string, "amount": number}}]}}
Rules:
- amount is from the account holder's point of view: money in is positive, money out (purchases, withdrawals, fees, interest) is negative.
- For a credit-card statement, purchases and fees are negative; payments and refunds to the card are positive.
- Give every transaction the correct full year from the statement period.
- Copy only transactions that are actually listed. Never invent transactions, and do not emit totals, subtotals or running balances as transactions.
- balance is the closing/new balance; for a credit card it is the amount owed (a positive number).
- If the text has no transactions, reply with {{"account": null, "transactions": []}}.

Statement (file {filename}, balance-sheet currency {currency}):
---
{text}
---"""


def _json(raw: str) -> Optional[Dict[str, Any]]:
    """The first JSON object in the model's reply, tolerating code fences and surrounding prose."""
    text = re.sub(r'```(?:json)?', '', raw or '', flags=re.I).strip()
    start, end = text.find('{'), text.rfind('}')
    if start < 0 or end <= start:
        return None
    try:
        found = json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return None
    return found if isinstance(found, dict) else None


def _conform_rows(raw: Any) -> List[Dict[str, Any]]:
    """Validated transaction rows in the same shape ``detect.parse_transactions`` produces; junk is dropped."""
    out: List[Dict[str, Any]] = []
    if not isinstance(raw, list):
        return out
    for item in raw[:MAX_TRANSACTIONS]:
        if not isinstance(item, dict):
            continue
        day = parse_date(str(item.get('date', '')))
        amount = parse_amount(item.get('amount'))
        description = ' '.join(str(item.get('description') or '').split())[:200]
        if day is None or amount is None or not description:
            continue
        out.append({'date': day, 'amount': amount, 'description': description, 'memo': None,
                    'category': None, 'balance': None, 'account_hint': None})
    return out


def _conform_account(raw: Any, filename: str, currency: str, rows: List[Dict[str, Any]]) -> detect.Account:
    raw = raw if isinstance(raw, dict) else {}
    kind = str(raw.get('kind') or '').strip().lower()
    context = f"{filename} {raw.get('institution') or ''} {raw.get('kind') or ''}"
    account = detect.account_from(context, 'holdings' if kind in ('brokerage', 'retirement') else 'transactions', filename)
    if kind in KINDS:
        account.kind = kind
    last4 = re.sub(r'\D', '', str(raw.get('last4') or ''))[-4:]
    if last4:
        account.last4 = last4
        if account.last4 not in account.name:
            account.name = f'{account.name} …{last4}'
    account.currency = (str(raw.get('currency') or currency).strip()[:3] or currency).upper()
    balance = parse_amount(raw.get('balance'))
    if balance is not None:
        account.balance = balance
        account.balance_date = parse_date(str(raw.get('balance_date') or '')) or max((row['date'] for row in rows), default=None)
    return account


def interpret_statement(text: str, model: Model, *, filename: str, currency: str = 'USD') -> List[detect.Parsed]:
    """Ask the model to read the statement text and return its transactions, conformed. ``[]`` when it finds none.

    Raises ``ValueError`` if the model errors or returns nothing usable, so the caller can report that the fallback
    did not help (rather than silently importing an empty statement).
    """
    if not text.strip():
        return []
    prompt = PROMPT.format(filename=filename[:120], currency=currency, text=text[:MAX_CHARS])
    try:
        raw = model(prompt)
    except Exception as exc:
        raise ValueError(f'the statement reader (local model) was unavailable: {exc}') from exc
    data = _json(raw or '')
    if data is None:
        raise ValueError('the statement reader (local model) did not return readable data')
    rows = _conform_rows(data.get('transactions'))
    if not rows:
        return []
    account = _conform_account(data.get('account'), filename, currency, rows)
    return [detect.Parsed('transactions', account, rows, source=filename,
                          notes=['read by the local language model from the PDF text — review the transactions and categories before applying'])]
