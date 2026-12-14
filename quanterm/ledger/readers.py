"""Read uploaded files into tables (CSV, Excel, PDF) or parsed statements (OFX/QFX). Files are only held in memory."""
from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

MAX_BYTES = 5_000_000
MAX_ROWS = 50_000
MAX_PDF_PAGES = 100
EXTENSIONS = ('.csv', '.txt', '.tsv', '.xlsx', '.xlsm', '.pdf', '.ofx', '.qfx')


@dataclass
class Table:
    """Rows of text cells with the header row found, plus any lines above it (account names, statement periods)."""
    name: str
    header: List[str]
    rows: List[List[str]]
    preamble: List[str] = field(default_factory=list)


@dataclass
class Statement:
    """An OFX/QFX statement: account, balance, transactions and (for investment accounts) positions."""
    account_type: str  # checking, savings, credit_card, investment, …
    account_id: Optional[str]
    institution: Optional[str]
    currency: Optional[str]
    start: Optional[str]
    end: Optional[str]
    balance: Optional[str]
    balance_date: Optional[str]
    transactions: List[Dict[str, Any]]
    positions: List[Dict[str, Any]] = field(default_factory=list)
    cash_balance: Optional[str] = None


def decode(data: bytes) -> str:
    for encoding in ('utf-8-sig', 'utf-16', 'cp1252', 'latin-1'):
        try:
            text = data.decode(encoding)
            if encoding == 'utf-16' and not data.startswith((b'\xff\xfe', b'\xfe\xff')):
                continue
            return text
        except UnicodeDecodeError:
            continue
    raise ValueError('the file is not readable text')


def _header_score(cells: List[str]) -> int:
    words = ' '.join(cell.lower() for cell in cells)
    hits = sum(word in words for word in ('date', 'description', 'amount', 'debit', 'credit', 'balance', 'symbol', 'quantity', 'shares', 'payee',
                                           'memo', 'category', 'transaction', 'value', 'price', 'account', 'total', 'type', 'name'))
    filled = sum(1 for cell in cells if cell.strip())
    numeric = sum(1 for cell in cells if re.fullmatch(r'[\s$€£(),.\-+\d]+', cell or '') and any(c.isdigit() for c in cell))
    return hits * 3 + filled - numeric * 6


def find_header(rows: List[List[str]]) -> int:
    """The header row: the best-scoring of the first 25 non-empty rows (banks often put account details above it)."""
    best, index = -999, 0
    for i, row in enumerate(rows[:25]):
        filled = sum(1 for cell in row if cell.strip())
        score = _header_score(row)
        if filled < 2 and not (len(row) > 1 and not row[0].strip() and score > 1):  # a lone ",Total" header (P&L reports) still counts
            continue
        if score > best:
            best, index = score, i
    return index


def tables_from_rows(name: str, rows: List[List[Any]]) -> Table:
    rows = [[('' if cell is None else str(cell)).strip() for cell in row] for row in rows]
    rows = [row for row in rows if any(row)]
    if not rows:
        raise ValueError(f'{name} is empty')
    at = find_header(rows)
    header = rows[at]
    width = len(header)
    body = [(row + [''] * width)[:width] for row in rows[at + 1:at + 1 + MAX_ROWS]]
    return Table(name, header, body, [' '.join(cell for cell in row if cell) for row in rows[:at]])


def read_csv(data: bytes, name: str) -> List[Table]:
    text = decode(data)
    sample = '\n'.join(text.splitlines()[:40])
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=',;\t|')
    except csv.Error:
        dialect = csv.excel_tab if name.lower().endswith('.tsv') else csv.excel
    return [tables_from_rows(name, list(csv.reader(io.StringIO(text), dialect)))]


def read_excel(data: bytes, name: str) -> List[Table]:
    from openpyxl import load_workbook
    try:
        workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as exc:
        raise ValueError(f'{name} is not a readable Excel workbook') from exc
    tables = []
    for sheet in workbook.worksheets:
        rows = []
        for row in sheet.iter_rows(values_only=True):
            rows.append([cell.isoformat()[:10] if hasattr(cell, 'isoformat') else cell for cell in row])
            if len(rows) > MAX_ROWS + 25:
                break
        if any(any(cell not in (None, '') for cell in row) for row in rows):
            tables.append(tables_from_rows(f'{name} › {sheet.title}', rows))
    if not tables:
        raise ValueError(f'{name} has no data')
    return tables


# PDF ------------------------------------------------------------------------------------------------
_DATE_AT_START = r'\d{1,2}[/-]\d{1,2}(?:[/-]\d{2,4})?'
# A money amount at the end of the line: optional leading sign/$, cents required, optional trailing -, CR or DR.
_AMOUNT_AT_END = r'[-(]?\s*\$?[\d,]+\.\d{2}\)?\s*-?(?:\s*(?:CR|DR))?'
_TXN_LINE = re.compile(rf'^({_DATE_AT_START})\s+(.*?\S)\s+({_AMOUNT_AT_END})$')
_INFO_LINE = re.compile(r'ending in|account (?:number|no)|\bcard\b|new balance|statement|\bvisa\b|mastercard|discover|amex', re.I)


def _statement_year(text: str) -> Optional[str]:
    """The year to attach to month/day-only transaction dates, taken from a full date on the statement."""
    match = re.search(r'\b\d{1,2}[/-]\d{1,2}[/-](\d{4})\b', text) or re.search(r'\b(20\d{2})\b', text)
    return match.group(1) if match else None


def transaction_rows(text: str) -> List[List[str]]:
    """``[date, description, amount]`` rows from statement lines that begin with a date and end with an amount.

    This reads the plain text of statements that have no ruled table (most bank and credit-card PDFs): a strong
    date-prefix-and-trailing-amount shape, so running balances, totals and marketing lines are left out.
    """
    year = _statement_year(text)
    rows = []
    for line in text.splitlines():
        match = _TXN_LINE.match(line.strip())
        if not match:
            continue
        date, description, amount = match.group(1), match.group(2).strip(), match.group(3).strip()
        if year and re.fullmatch(r'\d{1,2}[/-]\d{1,2}', date):  # month/day only — attach the statement's year
            date = f'{date}/{year}'
        rows.append([date, description, amount])
    return rows


def read_pdf(data: bytes, name: str) -> Tuple[List[Table], str]:
    """Tables and the full extracted text of a text-based PDF statement.

    Transactions are read from the text layout (``transaction_rows``) as one ``Transaction Date / Description /
    Amount`` table; only when none are found are any ruled tables (brokerage positions, spreadsheet exports)
    classified instead. The text is returned too, so a caller can fall back to a language model when the rules
    recognise nothing. Scanned, image-only PDFs hold no extractable text and are rejected.
    """
    try:
        import pdfplumber
    except ModuleNotFoundError as exc:  # optional dependency, like openpyxl for Excel
        raise ValueError('reading PDF statements needs the pdfplumber package (install quanterm[connectors])') from exc
    try:
        document = pdfplumber.open(io.BytesIO(data))
    except Exception as exc:
        raise ValueError(f'{name} is not a readable PDF') from exc
    pages, ruled = [], []
    with document:
        for page in document.pages[:MAX_PDF_PAGES]:
            pages.append(page.extract_text() or '')
            for raw in page.extract_tables() or []:
                rows = [[('' if cell is None else ' '.join(str(cell).split())) for cell in row] for row in raw]
                rows = [row for row in rows if any(row)]
                if rows:
                    ruled.append(rows)
    text = '\n'.join(pages).strip()
    tables: List[Table] = []
    rows = transaction_rows(text)
    if rows:
        info = [line.strip() for line in text.splitlines() if _INFO_LINE.search(line)][:8]
        tables.append(Table(name, ['Transaction Date', 'Description', 'Amount'], rows[:MAX_ROWS], info))
    else:
        for index, group in enumerate(ruled):  # spreadsheet-style or holdings PDFs: let the classifier read the ruled tables
            tables.append(tables_from_rows(name if len(ruled) == 1 else f'{name} › table {index + 1}', group))
    if not tables and not text:
        raise ValueError(f'{name} has no readable text (a scanned PDF?); export the statement as CSV, Excel or OFX/QFX instead')
    return tables, text


# OFX / QFX ------------------------------------------------------------------------------------------
def _ofx_value(block: str, tag: str) -> Optional[str]:
    """A leaf value; OFX 1.x (SGML) leaves have no closing tag, OFX 2.x (XML) leaves do."""
    match = re.search(rf'<{tag}>([^<\r\n]*)', block, re.I)
    value = match.group(1).strip() if match else None
    return value or None


def _ofx_blocks(text: str, tag: str) -> List[str]:
    return re.findall(rf'<{tag}>(.*?)</{tag}>', text, re.I | re.S)


def _ofx_date(value: Optional[str]) -> Optional[str]:
    if not value or not re.match(r'\d{8}', value):
        return None
    return f'{value[:4]}-{value[4:6]}-{value[6:8]}'


def read_ofx(data: bytes, name: str) -> List[Statement]:
    text = decode(data)
    if '<OFX' not in text.upper():
        raise ValueError(f'{name} is not an OFX/QFX file')
    institution = _ofx_value(text, 'ORG')
    statements = []
    for wrapper, kind in (('STMTRS', None), ('CCSTMTRS', 'credit_card'), ('INVSTMTRS', 'investment')):
        for block in _ofx_blocks(text, wrapper):
            account_type = kind or (_ofx_value(block, 'ACCTTYPE') or 'checking').lower()
            if account_type == 'creditline':
                account_type = 'credit_card'
            transactions = []
            for tx in _ofx_blocks(block, 'STMTTRN'):
                transactions.append({'date': _ofx_date(_ofx_value(tx, 'DTPOSTED')), 'amount': _ofx_value(tx, 'TRNAMT'), 'description': _ofx_value(tx, 'NAME') or _ofx_value(tx, 'PAYEE') or '',
                                     'memo': _ofx_value(tx, 'MEMO'), 'type': _ofx_value(tx, 'TRNTYPE'), 'id': _ofx_value(tx, 'FITID'), 'check': _ofx_value(tx, 'CHECKNUM')})
            for tx in _ofx_blocks(block, 'INVBANKTRAN'):
                transactions.append({'date': _ofx_date(_ofx_value(tx, 'DTPOSTED')), 'amount': _ofx_value(tx, 'TRNAMT'), 'description': _ofx_value(tx, 'NAME') or '',
                                     'memo': _ofx_value(tx, 'MEMO'), 'type': _ofx_value(tx, 'TRNTYPE'), 'id': _ofx_value(tx, 'FITID'), 'check': None})
            ledger = (_ofx_blocks(block, 'LEDGERBAL') or [''])[0]
            securities = {(_ofx_value(sec, 'UNIQUEID') or ''): {'symbol': _ofx_value(sec, 'TICKER'), 'name': _ofx_value(sec, 'SECNAME')}
                          for sec in re.findall(r'<(?:STOCKINFO|MFINFO|OPTINFO|DEBTINFO|OTHERINFO)>(.*?)</(?:STOCKINFO|MFINFO|OPTINFO|DEBTINFO|OTHERINFO)>', text, re.I | re.S)}
            positions = []
            for position in re.findall(r'<INVPOS>(.*?)</INVPOS>', block, re.I | re.S):
                security = securities.get(_ofx_value(position, 'UNIQUEID') or '', {})
                positions.append({'symbol': security.get('symbol'), 'name': security.get('name'), 'cusip': _ofx_value(position, 'UNIQUEID'),
                                  'quantity': _ofx_value(position, 'UNITS'), 'price': _ofx_value(position, 'UNITPRICE'), 'market_value': _ofx_value(position, 'MKTVAL'),
                                  'as_of': _ofx_date(_ofx_value(position, 'DTPRICEASOF'))})
            statements.append(Statement(
                account_type=account_type, account_id=_ofx_value(block, 'ACCTID'), institution=institution, currency=_ofx_value(block, 'CURDEF'),
                start=_ofx_date(_ofx_value(block, 'DTSTART')), end=_ofx_date(_ofx_value(block, 'DTEND')),
                balance=_ofx_value(ledger, 'BALAMT'), balance_date=_ofx_date(_ofx_value(ledger, 'DTASOF')), transactions=transactions, positions=positions,
                cash_balance=_ofx_value((_ofx_blocks(block, 'INVBAL') or [''])[0], 'AVAILCASH')))
    if not statements:
        raise ValueError(f'{name} has no bank, card or investment statement')
    return statements


def read(data: bytes, name: str) -> Dict[str, Any]:
    """{'tables': [...]} for spreadsheets and PDFs (PDFs add {'text': ...} for a fallback reader), {'statements': [...]} for OFX/QFX."""
    if len(data) > MAX_BYTES:
        raise ValueError(f'{name} is larger than {MAX_BYTES // 1_000_000} MB')
    lower = name.lower()
    if lower.endswith(('.ofx', '.qfx')) or data.lstrip()[:200].upper().find(b'OFXHEADER') >= 0 or b'<OFX>' in data[:2000].upper():
        return {'statements': read_ofx(data, name)}
    if lower.endswith(('.xlsx', '.xlsm')) or data[:4] == b'PK\x03\x04':
        return {'tables': read_excel(data, name)}
    if lower.endswith('.pdf') or data[:5] == b'%PDF-':
        tables, text = read_pdf(data, name)
        return {'tables': tables, 'text': text}
    if lower.endswith('.xls'):
        raise ValueError('old .xls workbooks are not supported: save the file as .xlsx or CSV')
    return {'tables': read_csv(data, name)}
