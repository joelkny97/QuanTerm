"""Portfolio summary: market auto-marks, day P&L, exposure, and persisted live marks."""
from decimal import Decimal

from quanterm.portfolio.multi import apply_action, new_book
from quanterm.portfolio.summary import mark_book, summarize
from quanterm.storage.research import ResearchStore
from services.api import create_app


def filled_book():
    book = new_book('Growth', 10000)
    for kind, symbol in (('stock', 'AAPL'), ('crypto', 'BTC-USD'), ('option', 'AAPL-C')):
        extra = {'underlying': 'AAPL', 'right': 'call', 'expiry': '2027-01-15', 'strike': 200} if kind == 'option' else {}
        book = apply_action(book, 'instruments', {'kind': kind, 'symbol': symbol, **extra})
    ids = {item['symbol']: item['id'] for item in book['instruments']}
    for symbol, qty, price in (('AAPL', 10, 100), ('BTC-USD', '0.01', 50000), ('AAPL-C', 1, 5)):
        book = apply_action(book, 'orders', {'instrument_id': ids[symbol], 'side': 'buy', 'type': 'market', 'quantity': qty})
        book = apply_action(book, 'fills', {'order_id': book['orders'][-1]['id'], 'price': price})
    return book


QUOTES = {
    'AAPL': {'price': 110.0, 'change_percent': 10.0, 'timestamp': '2999-01-01T00:00:00+00:00'},
    'BTC-USD': {'price': 40000.0, 'change_percent': -2.0, 'timestamp': '2000-01-01T00:00:00+00:00'},  # older than the fill mark
    'AAPL-C': {'price': 999.0, 'timestamp': '2999-01-01T00:00:00+00:00'},
}


def test_newer_market_quotes_mark_positions_without_touching_options() -> None:
    book = filled_book()
    marked = mark_book(book, QUOTES.get)
    by_symbol = {item['symbol']: item for item in marked['instruments']}
    assert by_symbol['AAPL']['mark_source'] == 'market' and by_symbol['AAPL']['market_value'] == str(Decimal('110.0') * 10)
    assert by_symbol['BTC-USD']['mark_source'] == 'book', 'stale quotes do not override the fill mark'
    assert by_symbol['AAPL-C']['mark'] == '5' and by_symbol['AAPL-C']['mark_source'] == 'book'
    assert book['instruments'][0]['mark'] == '100', 'the stored book is not modified'


def test_summary_totals_day_pnl_and_exposure() -> None:
    summary = summarize([filled_book(), new_book('Cash only', 500)], QUOTES.get)
    totals = {key: Decimal(value) for key, value in summary['totals'].items()}
    assert totals['cash'] == Decimal(10000 - 1000 - 500 - 500 + 500)
    assert totals['unrealized_pnl'] == Decimal(100)
    assert totals['day_pnl'] == Decimal(100), 'AAPL rose 10% to 110 → +100 today'
    assert totals['equity'] == totals['cash'] + totals['market_value']
    assert [row['symbol'] for row in summary['positions']][0] == 'AAPL'
    assert {row['asset_class'] for row in summary['exposure']} == {'stock', 'crypto', 'option'}
    assert abs(sum(row['weight'] for row in summary['exposure']) - 1) < 1e-9
    assert summary['books'][1]['positions'] == 0


def test_summary_and_live_mark_endpoints(tmp_path) -> None:
    store = ResearchStore(tmp_path / 'p.sqlite3')
    client = create_app(store=store).test_client()
    book = client.post('/v1/portfolio-books', json={'name': 'Live', 'cash': 5000}).json
    route = f"/v1/portfolio-books/{book['id']}"
    book = client.post(route + '/instruments', json={'kind': 'stock', 'symbol': 'MSFT'}).json
    key = book['instruments'][0]['id']
    book = client.post(route + '/orders', json={'instrument_id': key, 'side': 'buy', 'type': 'market', 'quantity': 2}).json
    client.post(route + '/fills', json={'order_id': book['orders'][0]['id'], 'price': 400})
    store.save_quotes([{'symbol': 'MSFT', 'source': 'yahoo_stream', 'price': 410.5, 'change_percent': 1.0, 'timestamp': '2999-01-01T00:00:00+00:00', 'status': 'ok'}])
    summary = client.get('/v1/portfolio/summary').json
    assert summary['positions'][0]['mark_source'] == 'market'
    assert Decimal(summary['totals']['unrealized_pnl']) == Decimal('21.0')
    assert client.get(route).json['instruments'][0]['mark'] == '400', 'summaries are read-only'
    persisted = client.post(route + '/live-marks').json
    assert persisted['instruments'][0]['mark'] == '410.5'
