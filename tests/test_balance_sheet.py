"""Personal balance sheets: validation, valuation (manual, market holdings, paper books), ratios, snapshots and API."""
from __future__ import annotations

import pytest

from quanterm.portfolio import balance_sheet as model
from quanterm.storage import ResearchStore
from quanterm.storage.balance import BalanceSheetStore
from quanterm.storage.multi import MultiBookStore


def sheet_with(*items, income='10000', expenses='6000'):
    sheet = model.new_sheet({'name': 'Household', 'monthly_income': income, 'monthly_expenses': expenses})
    for item in items:
        sheet = model.add_item(sheet, item)
    return sheet


def test_items_are_validated() -> None:
    sheet = model.new_sheet({'name': 'Me'})
    assert (sheet['currency'], sheet['monthly_income']) == ('USD', None)
    with pytest.raises(ValueError, match='category'):
        model.add_item(sheet, {'kind': 'asset', 'category': 'mortgage', 'name': 'x', 'value': 1})
    with pytest.raises(ValueError, match='at least 0'):
        model.add_item(sheet, {'kind': 'asset', 'category': 'cash', 'name': 'x', 'value': -5})
    with pytest.raises(ValueError, match='liabilities are entered manually'):
        model.add_item(sheet, {'kind': 'liability', 'category': 'mortgage', 'name': 'x', 'valuation': 'holding', 'symbol': 'AAPL', 'quantity': 1})
    with pytest.raises(ValueError, match='sheet currency'):
        model.add_item(sheet, {'kind': 'asset', 'category': 'cash', 'name': 'x', 'value': 1, 'currency': 'EUR'})
    with pytest.raises(ValueError, match='greater than 0'):
        model.add_item(sheet, {'kind': 'asset', 'category': 'investments', 'name': 'x', 'valuation': 'holding', 'symbol': 'AAPL', 'quantity': 0})
    with pytest.raises(ValueError, match='paper book id'):
        model.add_item(sheet, {'kind': 'asset', 'category': 'investments', 'name': 'x', 'valuation': 'paper_book', 'book_id': 'nope'})
    with pytest.raises(ValueError, match='interest rate'):
        model.add_item(sheet, {'kind': 'liability', 'category': 'credit_card', 'name': 'Card', 'value': 100, 'interest_rate': 250})
    with pytest.raises(ValueError, match='unknown fields'):
        model.add_item(sheet, {'kind': 'asset', 'category': 'cash', 'name': 'x', 'value': 1, 'colour': 'red'})
    card = model.add_item(sheet, {'kind': 'liability', 'category': 'credit_card', 'name': 'Card', 'value': '1,250.50', 'interest_rate': 24.99})['items'][0]
    assert (card['value'], card['interest_rate'], card['liquid']) == ('1250.5', '24.99', True), 'commas are accepted; credit cards are short-term'
    checking = model.add_item(sheet, {'kind': 'asset', 'category': 'cash', 'name': 'Checking', 'value': 100})
    changed = model.edit_item(checking, checking['items'][0]['id'], {'value': 250})
    assert (changed['items'][0]['value'], changed['items'][0]['name']) == ('250', 'Checking'), 'edits keep the fields not sent'
    with pytest.raises(ValueError, match='cannot become a liability'):
        model.edit_item(checking, checking['items'][0]['id'], {'kind': 'liability'})
    assert model.edit_item(checking, checking['items'][0]['id'], None)['items'] == []
    with pytest.raises(KeyError):
        model.edit_item(checking, 'f' * 32, None)


def test_valuation_totals_and_ratios() -> None:
    sheet = sheet_with(
        {'kind': 'asset', 'category': 'cash', 'name': 'Checking', 'value': 12000},
        {'kind': 'asset', 'category': 'investments', 'name': 'Apple shares', 'valuation': 'holding', 'symbol': 'AAPL', 'quantity': 100, 'cost_basis': 15000},
        {'kind': 'asset', 'category': 'crypto', 'name': 'Bitcoin', 'valuation': 'holding', 'symbol': 'BTC-USD', 'quantity': 0.5, 'value': 30000},
        {'kind': 'asset', 'category': 'retirement', 'name': 'Paper 401k', 'valuation': 'paper_book', 'book_id': 'a' * 32},
        {'kind': 'asset', 'category': 'real_estate', 'name': 'Home', 'value': 500000},
        {'kind': 'liability', 'category': 'mortgage', 'name': 'Mortgage', 'value': 300000, 'interest_rate': 6, 'monthly_payment': 2200},
        {'kind': 'liability', 'category': 'credit_card', 'name': 'Card', 'value': 3000, 'interest_rate': 24, 'monthly_payment': 300},
    )
    quotes = {'AAPL': {'price': 200.0, 'timestamp': '2026-10-21T15:00:00Z'}}
    valued = model.value_sheet(sheet, quotes.get, lambda key: {'equity': '50000', 'name': 'Retirement book', 'updated_at': 'x'} if key == 'a' * 32 else None)
    items = {item['name']: item for item in valued['items']}
    assert (items['Apple shares']['current_value'], items['Apple shares']['value_source'], items['Apple shares']['unrealized_gain']) == ('20000', 'market', '5000')
    assert (items['Bitcoin']['current_value'], items['Bitcoin']['value_source']) == ('30000', 'last_entered'), 'no quote: the last value entered'
    assert (items['Paper 401k']['current_value'], items['Paper 401k']['book_name']) == ('50000', 'Retirement book')
    totals = valued['totals']
    assert (totals['assets'], totals['liabilities'], totals['net_worth']) == ('612000', '303000', '309000')
    assert (totals['liquid_assets'], totals['short_term_liabilities'], totals['invested_assets']) == ('62000', '3000', '100000')
    assert (totals['monthly_debt_payments'], totals['annual_interest']) == ('2500', '18720.00')
    ratios = valued['ratios']
    assert ratios['debt_to_assets'] == pytest.approx(303000 / 612000, abs=1e-4) and ratios['emergency_fund_months'] == pytest.approx(62000 / 6000, abs=0.05)
    assert (ratios['liquidity_ratio'], ratios['debt_to_income'], ratios['savings_rate']) == (20.67, 0.25, 0.4)
    assert ratios['weighted_apr'] == pytest.approx((300000 * 6 + 3000 * 24) / 303000, abs=1e-3)
    assert [row['category'] for row in valued['allocation']] == ['real_estate', 'retirement', 'crypto', 'investments', 'cash']
    assert valued['by_category']['liability'] == {'mortgage': '300000', 'credit_card': '3000'}
    assert valued['notes'] == ['Bitcoin: no market quote for BTC-USD; using the last value entered']
    empty = model.value_sheet(model.new_sheet({'name': 'Empty'}), lambda s: None, lambda k: None)
    assert empty['totals']['net_worth'] == '0' and all(value is None for value in empty['ratios'].values()), 'no ratio is invented from missing inputs'


def test_store_values_with_market_quotes_and_paper_books_and_keeps_daily_history(tmp_path) -> None:
    store = ResearchStore(str(tmp_path / 'r.sqlite3'))
    store.save_quotes([{'symbol': 'MSFT', 'source': 'yahoo_quotes', 'timestamp': '2026-10-21T15:00:00+00:00', 'price': 400.0, 'status': 'ok'}])
    book = MultiBookStore(store).create('Brokerage', '25000')
    sheets = BalanceSheetStore(store)
    created = sheets.create({'name': 'Household', 'monthly_expenses': '5000'})
    key = created['id']
    sheets.change(key, lambda s: model.add_item(s, {'kind': 'asset', 'category': 'investments', 'name': 'MSFT', 'valuation': 'holding', 'symbol': 'MSFT', 'quantity': 10}))
    valued = sheets.change(key, lambda s: model.add_item(s, {'kind': 'asset', 'category': 'investments', 'name': 'Paper', 'valuation': 'paper_book', 'book_id': book['id']}))
    assert valued['totals']['assets'] == '29000' and valued['ratios']['emergency_fund_months'] == 5.8
    history = sheets.history(key)
    assert len(history) == 1 and history[0]['net_worth'] == '29000', 'changes on one day keep one snapshot, the latest'
    assert sheets.list() == [{'id': key, 'name': 'Household', 'currency': 'USD', 'updated_at': valued['updated_at'], 'net_worth': '29000', 'items': 2}]
    sheets.delete(key)
    with pytest.raises(KeyError):
        sheets.get(key)
    with pytest.raises(KeyError):
        sheets.history(key)


def test_balance_sheet_api(tmp_path) -> None:
    from services.api import create_app
    client = create_app(store=ResearchStore(str(tmp_path / 'r.sqlite3'))).test_client()
    catalog = client.get('/v1/balance-sheets/catalog').json
    assert 'mortgage' in {c['key'] for c in catalog['liabilities']} and 'holding' in catalog['valuations']
    assert client.post('/v1/balance-sheets', json={'name': ''}).status_code == 400
    sheet = client.post('/v1/balance-sheets', json={'name': 'Household', 'monthly_income': 9000, 'monthly_expenses': 6000}).json
    key = sheet['id']
    added = client.post(f'/v1/balance-sheets/{key}/items', json={'kind': 'asset', 'category': 'cash', 'name': 'Savings', 'value': 18000})
    assert added.status_code == 201 and added.json['totals']['net_worth'] == '18000'
    loan = client.post(f'/v1/balance-sheets/{key}/items', json={'kind': 'liability', 'category': 'auto_loan', 'name': 'Car loan', 'value': 8000, 'interest_rate': 7,
                                                                'monthly_payment': 450}).json
    item_id = next(item['id'] for item in loan['items'] if item['name'] == 'Car loan')
    assert loan['totals']['net_worth'] == '10000' and loan['ratios']['debt_to_income'] == 0.05
    assert client.patch(f'/v1/balance-sheets/{key}/items/{item_id}', json={'value': 6000}).json['totals']['net_worth'] == '12000'
    assert client.patch(f'/v1/balance-sheets/{key}', json={'monthly_expenses': 4000}).json['ratios']['emergency_fund_months'] == 4.5
    assert client.post(f'/v1/balance-sheets/{key}/items', json={'kind': 'asset', 'category': 'nope', 'name': 'x', 'value': 1}).status_code == 400
    assert client.post(f'/v1/balance-sheets/{key}/items', json=[1]).status_code == 400
    assert client.get(f'/v1/balance-sheets/{"f" * 32}').status_code == 404 and client.get('/v1/balance-sheets/not-an-id').status_code == 404
    assert client.delete(f'/v1/balance-sheets/{key}/items/{"f" * 32}').status_code == 404
    assert client.post(f'/v1/balance-sheets/{key}/snapshots').json['totals']['net_worth'] == '12000'
    assert [point['net_worth'] for point in client.get(f'/v1/balance-sheets/{key}/snapshots').json['history']] == ['12000']
    assert client.get('/v1/balance-sheets').json['sheets'][0]['net_worth'] == '12000'
    assert client.delete(f'/v1/balance-sheets/{key}/items/{item_id}').json['totals']['liabilities'] == '0'
    assert client.delete(f'/v1/balance-sheets/{key}').json == {'deleted': key}
    assert client.get('/v1/balance-sheets').json['sheets'] == []
