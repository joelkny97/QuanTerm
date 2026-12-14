"""Ledger microservice: reading statements and exports, detection, categorisation, cash flow, proposals applied through the Balance Sheet API."""
from __future__ import annotations

import io
from decimal import Decimal

import pytest

from quanterm.ledger import categorize, detect, infer, readers
from quanterm.ledger.normalize import date_order, parse_amount, parse_date
from quanterm.ledger.service import LedgerService
from quanterm.ledger.store import LedgerStore
from quanterm.storage import ResearchStore

CHASE = b'''Account: Chase Total Checking ...1234
Details,Posting Date,Description,Amount,Type,Balance,Check or Slip #
DEBIT,09/29/2026,"WHOLE FOODS MARKET #123",-84.12,DEBIT_CARD,8412.55,
CREDIT,09/15/2026,"ACME CORP PAYROLL PPD",4200.00,ACH_CREDIT,8496.67,
DEBIT,09/02/2026,"ROCKET MORTGAGE PMT",-2650.00,ACH_DEBIT,4296.67,
DEBIT,09/01/2026,"VANGUARD BUY INVESTMENT",-500.00,ACH_DEBIT,6946.67,
CREDIT,08/31/2026,"ACME CORP PAYROLL PPD",4200.00,ACH_CREDIT,7446.67,
DEBIT,08/20/2026,"CHASE CREDIT CRD AUTOPAY",-1200.00,ACH_DEBIT,3246.67,
DEBIT,08/12/2026,"TRADER JOE S #55",-120.00,DEBIT_CARD,4446.67,
DEBIT,08/02/2026,"ROCKET MORTGAGE PMT",-2650.00,ACH_DEBIT,4566.67,
CREDIT,08/01/2026,"ACME CORP PAYROLL PPD",4200.00,ACH_CREDIT,7216.67,
DEBIT,07/02/2026,"ROCKET MORTGAGE PMT",-2650.00,ACH_DEBIT,3016.67,
CREDIT,07/01/2026,"ACME CORP PAYROLL PPD",4200.00,ACH_CREDIT,5666.67,
'''
AMEX = b'''Date,Description,Amount,Category
09/25/2026,UBER *TRIP,23.10,Transportation-Taxis & Coach
09/24/2026,NETFLIX.COM,15.49,Entertainment
09/20/2026,ONLINE PAYMENT - THANK YOU,-1200.00,
09/18/2026,AMAZON MKTPLACE,64.99,Merchandise & Supplies
09/10/2026,AMAZON REFUND,-20.00,Merchandise & Supplies
'''
EUROPEAN = 'Datum;Beschreibung;Betrag\nIgnore this title;;\nDate;Description;Amount\n15/09/2026;Café Central;-12,50\n28/09/2026;Salary ACME PAYROLL;3.200,00\n'.encode('utf-8')
OFX_BANK = b'''OFXHEADER:100
DATA:OFXSGML
<OFX><SIGNONMSGSRSV1><SONRS><FI><ORG>Ally</ORG></FI></SONRS></SIGNONMSGSRSV1>
<BANKMSGSRSV1><STMTTRNRS><STMTRS><CURDEF>USD<BANKACCTFROM><BANKID>1<ACCTID>9988776655<ACCTTYPE>SAVINGS</BANKACCTFROM>
<BANKTRANLIST><DTSTART>20260901<DTEND>20260930
<STMTTRN><TRNTYPE>INT<DTPOSTED>20260930<TRNAMT>41.20<FITID>1<NAME>INTEREST PAID</STMTTRN>
<STMTTRN><TRNTYPE>XFER<DTPOSTED>20260905<TRNAMT>1000.00<FITID>2<NAME>ONLINE TRANSFER FROM CHK</STMTTRN>
</BANKTRANLIST><LEDGERBAL><BALAMT>26041.20<DTASOF>20260930120000</LEDGERBAL></STMTRS></STMTTRNRS></BANKMSGSRSV1></OFX>'''
QFX_CARD = b'''<?xml version="1.0"?><?OFX OFXHEADER="200" VERSION="220"?>
<OFX><SIGNONMSGSRSV1><SONRS><FI><ORG>Capital One</ORG></FI></SONRS></SIGNONMSGSRSV1><CREDITCARDMSGSRSV1><CCSTMTTRNRS><CCSTMTRS><CURDEF>USD</CURDEF>
<CCACCTFROM><ACCTID>4111111111114421</ACCTID></CCACCTFROM><BANKTRANLIST><DTSTART>20260901</DTSTART><DTEND>20260930</DTEND>
<STMTTRN><TRNTYPE>DEBIT</TRNTYPE><DTPOSTED>20260912</DTPOSTED><TRNAMT>-45.10</TRNAMT><FITID>a</FITID><NAME>SHELL OIL 123</NAME></STMTTRN>
<STMTTRN><TRNTYPE>CREDIT</TRNTYPE><DTPOSTED>20260920</DTPOSTED><TRNAMT>300.00</TRNAMT><FITID>b</FITID><NAME>PAYMENT THANK YOU</NAME></STMTTRN>
</BANKTRANLIST><LEDGERBAL><BALAMT>-2300.55</BALAMT><DTASOF>20260930</DTASOF></LEDGERBAL></CCSTMTRS></CCSTMTTRNRS></CREDITCARDMSGSRSV1></OFX>'''
OFX_INVEST = b'''OFXHEADER:100
<OFX><SIGNONMSGSRSV1><SONRS><FI><ORG>Vanguard</ORG></FI></SONRS></SIGNONMSGSRSV1><INVSTMTMSGSRSV1><INVSTMTTRNRS><INVSTMTRS><CURDEF>USD
<INVACCTFROM><BROKERID>vanguard.com<ACCTID>55443322</INVACCTFROM>
<INVPOSLIST><POSSTOCK><INVPOS><SECID><UNIQUEID>922908769<UNIQUEIDTYPE>CUSIP</SECID><HELDINACCT>CASH<POSTYPE>LONG<UNITS>85<UNITPRICE>612.40<MKTVAL>52054.00<DTPRICEASOF>20260930</INVPOS></POSSTOCK></INVPOSLIST>
<INVBAL><AVAILCASH>310.50</INVBAL></INVSTMTRS></INVSTMTTRNRS></INVSTMTMSGSRSV1>
<SECLISTMSGSRSV1><SECLIST><STOCKINFO><SECINFO><SECID><UNIQUEID>922908769<UNIQUEIDTYPE>CUSIP</SECID><SECNAME>Vanguard S&amp;P 500 ETF<TICKER>VOO</SECINFO></STOCKINFO></SECLIST></SECLISTMSGSRSV1></OFX>'''
FIDELITY = b'''Account Number,Account Name,Symbol,Description,Quantity,Last Price,Current Value,Cost Basis Total
Z123,ROTH IRA,SPAXX**,HELD IN MONEY MARKET,,,"$1,250.00",
Z123,ROTH IRA,VTI,VANGUARD TOTAL STOCK MKT ETF,40,$290.10,"$11,604.00","$9,000.00"
Z123,ROTH IRA,AAPL,APPLE INC,10,$230.00,"$2,300.00","$1,500.00"
"Total",,,,,,"$15,154.00",
'''


def pnl_workbook() -> bytes:
    from openpyxl import Workbook
    book = Workbook()
    sheet = book.active
    sheet.title = 'P&L'
    for row in (['Household budget: profit and loss'], ['Jan 2026 - Mar 2026'], [None, 'Jan 2026', 'Feb 2026', 'Mar 2026', 'Total'], ['Income'],
                ['Salary', 9000, 9000, 9000, 27000], ['Total Income', 9000, 9000, 9000, 27000], ['Expenses'], ['Rent', 3000, 3000, 3000, 9000],
                ['Food', 900, 1100, 1000, 3000], ['Total Expenses', 3900, 4100, 4000, 12000], ['Net Income', 5100, 4900, 5000, 15000]):
        sheet.append(row)
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


# Parsing --------------------------------------------------------------------------------------------
def test_amounts_dates_and_headers_as_banks_write_them() -> None:
    assert [parse_amount(text) for text in ('$1,234.56', '(12.00)', '-12', '45.10 DR', '12.00 CR', '1.234,56 €', '12,50', '', '—')] == [
        Decimal('1234.56'), Decimal('-12.00'), Decimal('-12'), Decimal('-45.10'), Decimal('12.00'), Decimal('1234.56'), Decimal('12.50'), None, None]
    assert date_order(['03/04/2026', '25/04/2026']) == 'dmy' and date_order(['03/04/2026', '04/25/2026']) == 'mdy'
    assert parse_date('03/04/2026', 'dmy') == '2026-04-03' and parse_date('Sep 29, 2026') == '2026-09-29' and parse_date('20260930') == '2026-09-30'
    table = readers.read(CHASE, 'Chase1234_Activity.csv')['tables'][0]
    assert table.header[:4] == ['Details', 'Posting Date', 'Description', 'Amount'] and table.preamble == ['Account: Chase Total Checking ...1234']
    with pytest.raises(ValueError, match='could not tell what this table is'):
        detect.classify(readers.read(b'colour,size\nred,1\nblue,2\n', 'odd.csv')['tables'][0], 'odd.csv')


def card_statement_pdf() -> bytes:
    """A one-page, text-based credit-card statement: a date-led transaction line per row, like a bank's PDF export."""
    pytest.importorskip('reportlab')  # only to build the fixture; pdfplumber reads it
    from reportlab.pdfgen import canvas
    out = io.BytesIO()
    pdf = canvas.Canvas(out)
    pdf.setFont('Helvetica', 10)
    lines = ['Capital One Statement', 'Visa Signature card ending in 8638', 'Payment Due Date 11/11/2026', 'New Balance: $11.35', '',
             'Transactions', '10/10 INTERNET PAYMENT - THANKYOU - $221.52', '10/17 CARBON COUNTY PA PARKING JIM THORPE PA $25.00',
             '10/24 TST*ZEPPELIN HALL JERSEY CITY NJ $69.01', '11/05 MTA*NYCT PAYGO NEW YORK NY $3.00',
             'TOTAL FEES FOR THIS PERIOD $0.00']
    y = 800
    for line in lines:
        pdf.drawString(40, y, line)
        y -= 18
    pdf.showPage()
    pdf.save()
    return out.getvalue()


def test_pdf_transaction_lines_are_read() -> None:
    # transaction_rows is pure: a date at the start and an amount at the end; the year comes from the statement.
    rows = readers.transaction_rows('Statement period 10/10/2026 - 11/11/2026\n10/17 COFFEE SHOP NY $4.50\nTOTAL $4.50\n')
    assert rows == [['10/17/2026', 'COFFEE SHOP NY', '$4.50']], 'totals without a leading date are skipped'
    pytest.importorskip('pdfplumber')
    with pytest.raises(ValueError, match='not a readable PDF'):
        readers.read(b'%PDF-1.7 not really a pdf', 'statement.pdf')
    content = readers.read(card_statement_pdf(), 'Statement_8638.pdf')
    assert 'INTERNET PAYMENT' in content['text'], 'the full text is returned for the model fallback'
    parsed = detect.classify(content['tables'][0], 'Statement_8638.pdf')
    assert (parsed.kind, parsed.account.kind, parsed.account.last4) == ('transactions', 'credit_card', '8638')
    # Card convention: the payment is money in (positive), purchases and fees are outflows (negative).
    assert [(row['date'], str(row['amount'])) for row in parsed.transactions] == [
        ('2026-10-10', '221.52'), ('2026-10-17', '-25.00'), ('2026-10-24', '-69.01'), ('2026-11-05', '-3.00')]


def test_local_model_fallback_reads_and_conforms_a_statement() -> None:
    from quanterm.ledger import interpret
    reply = '''Here you go:
```json
{"account": {"kind": "credit_card", "institution": "Capital One", "last4": "8638", "currency": "USD", "balance": 11.35, "balance_date": "2026-11-11"},
 "transactions": [{"date": "2026-10-17", "description": "Carbon County Parking", "amount": -25.00},
                  {"date": "bad", "description": "dropped: no date", "amount": -5},
                  {"date": "2026-10-10", "description": "Internet payment", "amount": 221.52}]}
```'''
    parsed = interpret.interpret_statement('statement text', lambda prompt: reply, filename='statement.pdf', currency='USD')[0]
    assert (parsed.kind, parsed.account.kind, parsed.account.last4) == ('transactions', 'credit_card', '8638')
    assert parsed.account.balance == Decimal('11.35') and parsed.account.balance_date == '2026-11-11'
    assert [(r['date'], str(r['amount']), r['description']) for r in parsed.transactions] == [
        ('2026-10-17', '-25.0', 'Carbon County Parking'), ('2026-10-10', '221.52', 'Internet payment')], 'the undated row is dropped; signs are kept as the model gave them'
    assert parsed.notes and 'local language model' in parsed.notes[0]
    assert interpret.interpret_statement('text', lambda prompt: '{"account": null, "transactions": []}', filename='s.pdf') == []
    with pytest.raises(ValueError, match='did not return readable data'):
        interpret.interpret_statement('text', lambda prompt: 'sorry, I cannot help', filename='s.pdf')


def test_ingest_falls_back_to_the_local_model_when_rules_find_nothing(setup) -> None:
    pytest.importorskip('pdfplumber')
    pytest.importorskip('reportlab')
    from reportlab.pdfgen import canvas
    service, balance, sheet_id = setup
    out = io.BytesIO()  # a PDF of prose only — no date-led lines for the rules to catch
    pdf = canvas.Canvas(out)
    pdf.drawString(40, 800, 'Monthly account statement. See the enclosed pages for your activity.')
    pdf.showPage(); pdf.save()
    prose = out.getvalue()
    with pytest.raises(ValueError, match='no transactions recognised'):
        service.ingest(sheet_id, 'prose.pdf', prose)  # no interpreter configured
    reply = '{"account": {"kind": "checking", "institution": "Ally", "currency": "USD"}, "transactions": [{"date": "2026-10-05", "description": "ACME PAYROLL", "amount": 4200.00}]}'
    with_llm = LedgerService(service.store, interpreter=lambda prompt: reply)
    result = with_llm.ingest(sheet_id, 'prose.pdf', prose, currency='USD')
    assert result['proposals'], 'the model-inferred transaction produced a proposal'
    assert with_llm.store.transactions(sheet_id, search='payroll')[0]['amount'] == '4200'


def test_detection_of_accounts_signs_holdings_and_pnl() -> None:
    chase = detect.classify(readers.read(CHASE, 'Chase1234_Activity.csv')['tables'][0], 'Chase1234_Activity.csv')
    assert (chase.kind, chase.account.kind, chase.account.name, chase.account.last4) == ('transactions', 'checking', 'Chase Checking …1234', '1234')
    assert (chase.account.balance, chase.account.balance_date) == (Decimal('8412.55'), '2026-09-29'), 'the newest row holds the ending balance'
    amex = detect.classify(readers.read(AMEX, 'amex_activity.csv')['tables'][0], 'amex_activity.csv')
    assert amex.account.kind == 'credit_card' and amex.account.institution == 'American Express'
    assert [str(row['amount']) for row in amex.transactions] == ['-23.10', '-15.49', '1200.00', '-64.99', '20.00'], 'card charges become outflows'
    european = detect.classify(readers.read(EUROPEAN, 'konto.csv')['tables'][0], 'konto.csv')
    assert [(row['date'], str(row['amount'])) for row in european.transactions] == [('2026-09-15', '-12.50'), ('2026-09-28', '3200.00')]
    fidelity = detect.classify(readers.read(FIDELITY, 'Portfolio_Positions.csv')['tables'][0], 'Portfolio_Positions.csv')
    assert (fidelity.account.kind, fidelity.account.name) == ('retirement', 'Roth IRA')
    assert [(p['symbol'], str(p['market_value'])) for p in fidelity.positions] == [('VTI', '11604.00'), ('AAPL', '2300.00'), (None, '1250.00')], 'money market is cash; totals skipped'
    pnl = detect.classify(readers.read(pnl_workbook(), 'budget.xlsx')['tables'][0], 'budget.xlsx')
    assert (pnl.kind, pnl.pnl['income'], pnl.pnl['expenses'], pnl.pnl['months']) == ('pnl', Decimal('27000'), Decimal('12000'), 3)
    statements = readers.read(OFX_BANK, 'ally.ofx')['statements']
    assert (statements[0].account_type, statements[0].balance, statements[0].balance_date, len(statements[0].transactions)) == ('savings', '26041.20', '2026-09-30', 2)
    card = readers.read(QFX_CARD, 'card.qfx')['statements'][0]
    assert (card.account_type, card.account_id, card.balance, card.institution) == ('credit_card', '4111111111114421', '-2300.55', 'Capital One')
    invest = readers.read(OFX_INVEST, 'vanguard.qfx')['statements'][0]
    assert (invest.positions[0]['symbol'], invest.positions[0]['quantity'], invest.cash_balance) == ('VOO', '85', '310.50')


def test_categories_follow_user_rules_then_bank_then_builtin_rules() -> None:
    assert categorize.categorize('ACME CORP PAYROLL PPD', Decimal(4200)) == ('salary', 'builtin')
    assert categorize.categorize('CHASE CREDIT CRD AUTOPAY', Decimal(-1200)) == ('card_payment', 'builtin')
    assert categorize.categorize('AMAZON REFUND', Decimal(20)) == ('refund', 'builtin')
    assert categorize.categorize('UBER *TRIP', Decimal(-23), bank_category='Transportation-Taxis & Coach') == ('transport', 'bank')
    assert categorize.categorize('UBER *TRIP', Decimal(-23), user_rules=[{'pattern': 'uber', 'category': 'travel'}]) == ('travel', 'rule')
    assert categorize.categorize('MYSTERY LLC', Decimal(-5)) == ('other_expense', 'default')
    assert categorize.flow('card_payment') == 'transfer' and categorize.flow('salary') == 'income'


def test_cashflow_uses_complete_months_and_finds_loan_payments() -> None:
    rows = []
    for month in ('07', '08', '09'):
        rows += [{'date': f'2026-{month}-01', 'amount': '4200', 'category': 'salary', 'flow': 'income', 'description': 'PAYROLL'},
                 {'date': f'2026-{month}-02', 'amount': '-2650', 'category': 'housing', 'flow': 'expense', 'description': 'ROCKET MORTGAGE PMT'},
                 {'date': f'2026-{month}-10', 'amount': '-350', 'category': 'groceries', 'flow': 'expense', 'description': 'TRADER JOES'},
                 {'date': f'2026-{month}-20', 'amount': '-1200', 'category': 'card_payment', 'flow': 'transfer', 'description': 'CARD AUTOPAY'}]
    rows.append({'date': '2026-09-29', 'amount': '50', 'category': 'refund', 'flow': 'income', 'description': 'AMAZON REFUND'})
    summary = infer.cashflow(rows)
    assert summary['months'] == ['2026-07', '2026-08', '2026-09'] and summary['complete']
    assert (summary['average_income'], summary['average_expenses']) == ('4200', '2983.33'), 'card payments excluded; a refund reduces spending'
    assert summary['recurring'] == [{'kind': 'mortgage', 'merchant': 'Rocket Mortgage', 'monthly_payment': '2650', 'months_seen': 3, 'last_date': '2026-09-02'}]
    proposals = {p['key']: p for p in infer.cashflow_proposals(summary)}
    assert proposals['sheet:income_expenses']['confidence'] == 'high' and proposals['debt:mortgage:rocket mortgage']['needs'] == ['value']
    partial = infer.cashflow([{'date': '2026-09-10', 'amount': '-30', 'category': 'dining', 'flow': 'expense', 'description': 'CAFE'},
                              {'date': '2026-09-20', 'amount': '-30', 'category': 'dining', 'flow': 'expense', 'description': 'CAFE'}])
    assert not partial['complete'] and infer.cashflow_proposals(partial)[0]['confidence'] == 'low'


# Service: ingest → propose → apply through the Balance Sheet API ------------------------------------
class Balance:
    """The Balance Sheet API, called in-process (the ledger's HTTP client does the same over the network)."""

    def __init__(self, client):
        self.client = client

    def _check(self, response):
        if response.status_code == 404:
            raise KeyError('not found')
        if response.status_code == 400:
            raise ValueError(response.json['error'])
        return response.json

    def get_sheet(self, sheet_id):
        return self._check(self.client.get(f'/v1/balance-sheets/{sheet_id}'))

    def add_item(self, sheet_id, payload):
        return self._check(self.client.post(f'/v1/balance-sheets/{sheet_id}/items', json=payload))

    def update_item(self, sheet_id, item_id, payload):
        return self._check(self.client.patch(f'/v1/balance-sheets/{sheet_id}/items/{item_id}', json=payload))

    def update_sheet(self, sheet_id, payload):
        return self._check(self.client.patch(f'/v1/balance-sheets/{sheet_id}', json=payload))


@pytest.fixture
def setup(tmp_path):
    from services.api import create_app
    balance = Balance(create_app(store=ResearchStore(str(tmp_path / 'r.sqlite3'))).test_client())
    sheet = balance.client.post('/v1/balance-sheets', json={'name': 'Household'}).json
    return LedgerService(LedgerStore(str(tmp_path / 'ledger.sqlite3'))), balance, sheet['id']


def test_ingest_proposes_and_applies_balance_sheet_items(setup) -> None:
    service, balance, sheet_id = setup
    chase = service.ingest(sheet_id, 'Chase1234_Activity.csv', CHASE)
    part = chase['document']['parts'][0]
    assert (part['transactions'], part['added'], part['first_date'], part['last_date']) == (11, 11, '2026-07-01', '2026-09-29')
    keys = {p['key']: p for p in chase['proposals']}
    account = next(p for k, p in keys.items() if k.startswith('account:'))
    assert (account['title'], account['payload']['category'], account['payload']['value'], account['confidence']) == ('Chase Checking …1234: $8,412.55', 'cash', '8412.55', 'high')
    flows = keys['sheet:income_expenses']
    assert flows['payload'] == {'monthly_income': '5600', 'monthly_expenses': '2718.04'} and flows['confidence'] == 'high', \
        'Jul–Sep are complete (two paydays in August); the Vanguard transfer and card autopay are not spending'
    mortgage = keys['debt:mortgage:rocket mortgage']
    assert mortgage['payload']['monthly_payment'] == '2650' and mortgage['needs'] == ['value']

    with pytest.raises(ValueError, match='already imported'):
        service.ingest(sheet_id, 'copy.csv', CHASE)
    applied = service.apply(sheet_id, account['id'], balance)
    assert applied['status'] == 'applied' and not applied['updated_existing']
    with pytest.raises(ValueError, match='enter value'):
        service.apply(sheet_id, mortgage['id'], balance)
    service.apply(sheet_id, mortgage['id'], balance, {'value': '388000', 'interest_rate': '6.1'})
    service.apply(sheet_id, flows['id'], balance)
    sheet = balance.get_sheet(sheet_id)
    items = {item['name']: item for item in sheet['items']}
    assert items['Chase Checking …1234']['value'] == '8412.55' and 'Chase1234_Activity.csv' in items['Chase Checking …1234']['notes']
    assert (items['Mortgage: Rocket Mortgage']['value'], items['Mortgage: Rocket Mortgage']['monthly_payment'], items['Mortgage: Rocket Mortgage']['interest_rate']) == ('388000', '2650', '6.1')
    assert (sheet['monthly_income'], sheet['monthly_expenses']) == ('5600', '2718.04')

    newer = CHASE.replace(b'8412.55', b'9100.00').replace(b'09/29/2026,"WHOLE FOODS', b'09/30/2026,"WHOLE FOODS')
    second = service.ingest(sheet_id, 'Chase1234_Oct.csv', newer)
    assert second['document']['parts'][0]['duplicates'] == 10, 'overlapping statements store each transaction once'
    assert not any(p['key'] == mortgage['key'] for p in second['proposals']), 'an unchanged, already applied fact is not proposed again'
    newest = newer.replace(b'Details,Posting Date,Description,Amount,Type,Balance,Check or Slip #\n',
                           b'Details,Posting Date,Description,Amount,Type,Balance,Check or Slip #\nDEBIT,10/01/2026,"ROCKET MORTGAGE PMT",-2700.00,ACH_DEBIT,6400.00,\n')
    third = {p['key']: p for p in service.ingest(sheet_id, 'Chase1234_Nov.csv', newest)['proposals']}
    assert [p['key'] for p in service.store.proposals(sheet_id, 'superseded')].count(account['key']) == 1, 'a newer statement replaces the older pending balance'
    assert third[account['key']]['update'] and mortgage['key'] not in third, 'the median payment is unchanged by one higher month, so nothing new to propose'
    assert service.apply(sheet_id, third[account['key']]['id'], balance)['updated_existing'] is True
    sheet = balance.get_sheet(sheet_id)
    assert [item['value'] for item in sheet['items'] if item['name'] == 'Chase Checking …1234'] == ['6400'], 'the same item is updated, not duplicated'
    loan = next(item for item in sheet['items'] if item['name'] == 'Mortgage: Rocket Mortgage')
    assert (loan['value'], loan['monthly_payment']) == ('388000', '2650'), 'the balance entered stays'


def test_cards_holdings_ofx_and_pnl(setup) -> None:
    service, balance, sheet_id = setup
    card = service.ingest(sheet_id, 'card.qfx', QFX_CARD)['proposals']
    owed = next(p for p in card if p['key'].startswith('account:'))
    assert (owed['payload']['kind'], owed['payload']['category'], owed['payload']['value'], owed['payload']['name']) == ('liability', 'credit_card', '2300.55', 'Capital One Credit card …4421')
    amex = next(p for p in service.ingest(sheet_id, 'amex_activity.csv', AMEX)['proposals'] if p['key'].startswith('account:'))
    assert amex['needs'] == ['value'] and amex['confidence'] == 'low', 'no balance column: ask for the balance'
    savings = next(p for p in service.ingest(sheet_id, 'ally.ofx', OFX_BANK)['proposals'] if p['key'].startswith('account:'))
    assert (savings['payload']['name'], savings['payload']['value']) == ('Ally Savings …6655', '26041.2')
    invest = {p['key'].split(':')[-1]: p for p in service.ingest(sheet_id, 'vanguard.qfx', OFX_INVEST)['proposals']}
    assert (invest['VOO']['payload']['valuation'], invest['VOO']['payload']['symbol'], invest['VOO']['payload']['quantity'], invest['VOO']['payload']['value']) == ('holding', 'VOO', '85', '52054')
    assert invest['cash']['payload']['value'] == '310.5'
    roth = {p['key'].split(':')[-1]: p for p in service.ingest(sheet_id, 'Portfolio_Positions.csv', FIDELITY)['proposals']}
    assert roth['VTI']['payload']['category'] == 'retirement' and roth['VTI']['payload']['cost_basis'] == '9000' and roth['cash']['payload']['category'] == 'retirement'
    pnl = service.ingest(sheet_id, 'budget.xlsx', pnl_workbook())['proposals']
    assert pnl[0]['payload'] == {'monthly_income': '9000', 'monthly_expenses': '4000'} and 'over 3 months' in pnl[0]['detail']
    results = [service.apply(sheet_id, p['id'], balance) for p in (owed, savings, invest['VOO'], roth['VTI'])]
    assert all(result['status'] == 'applied' for result in results)
    sheet = balance.get_sheet(sheet_id)
    assert sheet['totals']['liabilities'] == '2300.55' and {item['valuation'] for item in sheet['items']} == {'manual', 'holding'}
    dismissed = service.dismiss(sheet_id, invest['cash']['id'])
    assert dismissed['status'] == 'dismissed'
    with pytest.raises(ValueError):
        service.apply(sheet_id, invest['cash']['id'], balance)


def test_rules_recategorize_and_documents_can_be_removed(setup) -> None:
    service, balance, sheet_id = setup
    document = service.ingest(sheet_id, 'Chase1234_Activity.csv', CHASE)['document']
    rows = service.store.transactions(sheet_id, search='TRADER JOE')
    assert rows[0]['category'] == 'groceries'
    rule = service.add_rule(sheet_id, 'trader joe', 'dining')
    assert rule['recategorized'] == 1 and service.store.transactions(sheet_id, search='TRADER JOE')[0]['category_source'] == 'rule'
    changed = service.recategorize(sheet_id, rows[0]['id'], 'shopping')
    assert (changed['category'], changed['category_source'], changed['flow']) == ('shopping', 'user', 'expense')
    service.add_rule(sheet_id, 'trader joe', 'groceries')
    assert service.store.transactions(sheet_id, search='TRADER JOE')[0]['category'] == 'shopping', 'a category set by hand wins over rules'
    with pytest.raises(ValueError):
        service.recategorize(sheet_id, rows[0]['id'], 'yachts')
    assert service.store.delete_document(sheet_id, document['id'])['transactions'] == 11 and service.store.transactions(sheet_id) == []
    service.store.forget_sheet(sheet_id)
    assert service.store.rules(sheet_id) == [] and service.store.documents(sheet_id) == []


def test_ledger_microservice_api(setup) -> None:
    from services.ledger import create_ledger_app
    service, balance, sheet_id = setup
    client = create_ledger_app(service, balance).test_client()
    assert client.get('/health').json == {'status': 'ok', 'service': 'ledger', 'llm': False}
    assert 'card_payment' in {c['key'] for c in client.get('/v1/ledger/catalog').json['categories']}
    upload = client.post(f'/v1/ledger/sheets/{sheet_id}/documents', data={'files': [(io.BytesIO(CHASE), 'Chase1234_Activity.csv'), (io.BytesIO(b'%PDF-1.4'), 'statement.pdf'),
                                                                                    (io.BytesIO(AMEX), 'amex.csv')]}, content_type='multipart/form-data')
    assert upload.status_code == 201
    results = {r['filename']: r for r in upload.json['results']}
    assert results['Chase1234_Activity.csv']['ok'] and not results['statement.pdf']['ok'] and 'PDF' in results['statement.pdf']['error']
    assert client.post(f'/v1/ledger/sheets/{"f" * 32}/documents', data={'files': [(io.BytesIO(CHASE), 'x.csv')]}, content_type='multipart/form-data').status_code == 404
    assert len(client.get(f'/v1/ledger/sheets/{sheet_id}/documents').json['documents']) == 2
    assert {a['kind'] for a in client.get(f'/v1/ledger/sheets/{sheet_id}/accounts').json['accounts']} == {'checking', 'credit_card'}
    rows = client.get(f'/v1/ledger/sheets/{sheet_id}/transactions?q=netflix').json['transactions']
    assert rows[0]['category'] == 'entertainment'
    assert client.patch(f"/v1/ledger/sheets/{sheet_id}/transactions/{rows[0]['id']}", json={'category': 'subscriptions', 'remember': True}).json['category'] == 'subscriptions'
    assert client.get(f'/v1/ledger/sheets/{sheet_id}/rules').json['rules'][0]['pattern'] == 'NETFLIX.COM'
    assert client.get(f'/v1/ledger/sheets/{sheet_id}/transactions?start=bad').status_code == 400
    summary = client.get(f'/v1/ledger/sheets/{sheet_id}/summary').json
    assert summary['average_income'] == '5600' and summary['recurring'][0]['kind'] == 'mortgage'
    pending = client.get(f'/v1/ledger/sheets/{sheet_id}/proposals').json['proposals']
    account = next(p for p in pending if p['title'].startswith('Chase Checking'))
    applied = client.post(f'/v1/ledger/sheets/{sheet_id}/proposals/apply', json={'ids': [account['id'], 'f' * 32]}).json['results']
    assert applied[0]['ok'] and not applied[1]['ok']
    assert client.post(f"/v1/ledger/sheets/{sheet_id}/proposals/{account['id']}/apply").status_code == 400, 'already applied'
    card = next(p for p in pending if p['title'].startswith('American Express'))
    assert client.post(f"/v1/ledger/sheets/{sheet_id}/proposals/{card['id']}/apply", json={'overrides': {'value': '980.25'}}).json['status'] == 'applied'
    assert balance.get_sheet(sheet_id)['totals']['net_worth'] == '7432.3'
    assert client.get(f'/v1/ledger/sheets/{sheet_id}/proposals?status=applied').json['proposals'][0]['status'] == 'applied'
    assert client.delete(f'/v1/ledger/sheets/{sheet_id}').json == {'deleted': sheet_id}
    assert client.get(f'/v1/ledger/sheets/{sheet_id}/documents').json['documents'] == []


def test_a_changed_payment_updates_the_linked_liability_without_asking_for_its_balance(setup) -> None:
    service, balance, sheet_id = setup
    first = {p['key']: p for p in service.ingest(sheet_id, 'Chase1234_Activity.csv', CHASE)['proposals']}
    service.apply(sheet_id, first['debt:mortgage:rocket mortgage']['id'], balance, {'value': '388000'})
    raised = (b'Details,Posting Date,Description,Amount,Type,Balance\n'
              b'DEBIT,12/02/2026,"ROCKET MORTGAGE PMT",-2900.00,ACH_DEBIT,1000.00\nDEBIT,11/02/2026,"ROCKET MORTGAGE PMT",-2900.00,ACH_DEBIT,3900.00\n'
              b'DEBIT,10/02/2026,"ROCKET MORTGAGE PMT",-2900.00,ACH_DEBIT,6800.00\nDEBIT,10/01/2026,"ROCKET MORTGAGE PMT",-2900.00,ACH_DEBIT,9700.00\n')
    update = next(p for p in service.ingest(sheet_id, 'Chase1234_Dec.csv', raised)['proposals'] if p['key'] == 'debt:mortgage:rocket mortgage')
    assert (update['update'], update['needs'], 'value' in update['payload'], update['payload']['monthly_payment']) == (True, [], False, '2900')
    service.apply(sheet_id, update['id'], balance)
    loan = next(item for item in balance.get_sheet(sheet_id)['items'] if item['name'] == 'Mortgage: Rocket Mortgage')
    assert (loan['value'], loan['monthly_payment']) == ('388000', '2900')
