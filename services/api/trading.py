"""Local live-session and paper-portfolio adapters."""
from flask import Blueprint, jsonify, request
from types import SimpleNamespace
from quanterm.research.paper import PaperConfig, paper_backtest, aligned_data
from services.api.jobs import JobCapacityError, make_jobs
from quanterm.feeds.live import LiveSessions
from quanterm.feeds.chart_history import ChartHistory
from quanterm.auth.context import owner
from decimal import Decimal
from quanterm.portfolio.summary import mark_book, summarize
from quanterm.storage.multi import MultiBookStore
from quanterm.storage.strategies import StrategyStore


def trading_routes(store, hub):
    api = Blueprint('trading', __name__)
    live, books = LiveSessions(hub, history=ChartHistory(store, hub.sources)), MultiBookStore(store)

    definitions = StrategyStore(store)

    def run_paper(rows, context, **kwargs):
        return paper_backtest(context.book, {r['instrument_id']:r['rows'] for r in rows}, context.config)

    jobs = make_jobs(store, 'paper', runner=run_paper, on_complete=books.save_report)

    @api.record_once
    def register(state):
        state.app.extensions['paper_jobs'] = jobs

    @api.errorhandler(JobCapacityError)
    def capacity(exc):
        return jsonify(error=str(exc)), 503

    @api.post('/v1/portfolio-books/<key>/backtests')
    def backtest(key):
        data = payload()
        try:
            config = PaperConfig(**definitions.resolve(data.get('config', {})))
        except (TypeError, OverflowError) as exc:
            raise ValueError('invalid paper configuration') from exc
        mapping = data.get('datasets')
        if not isinstance(mapping, dict) or not 1 <= len(mapping) <= 12:
            raise ValueError('select saved datasets for up to 12 instruments')
        book = books.get(key)
        instruments = {i['id']: i for i in book['instruments']}
        datasets = {}
        for instrument_id, dataset_id in mapping.items():
            if not isinstance(dataset_id, str):
                raise ValueError('dataset IDs must be strings')
            dataset = store.dataset(dataset_id)
            if instrument_id not in instruments or dataset is None:
                raise ValueError('instrument or dataset not found')
            if dataset.get('interval', '1d') != '1d' or not dataset.get('backtest_ready'):
                raise ValueError('select backtest-ready daily OHLCV datasets')
            if dataset.get('symbol') != instruments[instrument_id]['symbol']:
                raise ValueError('dataset symbol must match the instrument, including the option contract symbol')
            datasets[instrument_id] = dataset['rows']
        aligned_data(book, datasets, config)
        context = SimpleNamespace(book=book, config=config, symbol=book['name'], strategy=config.strategy)
        return jsonify(jobs.submit([{'instrument_id':k,'rows':v} for k,v in datasets.items()], context)), 202

    @api.get('/v1/portfolio/summary')
    def summary():
        return jsonify(summarize(books.all(), store.latest_market_quote))

    @api.post('/v1/portfolio-books/<key>/live-marks')
    def live_marks(key):
        """Persist market marks for held stocks, ETFs and crypto from the newest stored quotes."""
        marked = mark_book(books.get(key), store.latest_market_quote)
        book = None
        for item in marked['instruments']:
            if item.get('mark_source') == 'market' and Decimal(item['quantity']) != 0:
                book = books.update(key, 'marks', {'instrument_id': item['id'], 'price': item['mark']})
        return jsonify(book or books.get(key))

    @api.get('/v1/portfolio-books/<key>/backtests')
    def reports(key):
        books.get(key)
        return jsonify(reports=books.reports(key))

    @api.get('/v1/paper-jobs/<key>')
    def job(key):
        result = jobs.get(key)
        if result is None:
            books.report(key)
            result = {'id':key, 'status':'succeeded'}
        return jsonify(result)

    @api.post('/v1/paper-jobs/<key>/cancel')
    def cancel(key):
        try:
            result = jobs.cancel(key)
        except ValueError as exc:
            return jsonify(error=str(exc)), 409
        if result is None:
            return jsonify(error='job not found'), 404
        return jsonify(result)

    @api.get('/v1/paper-runs/<key>')
    def report(key):
        return jsonify(books.report(key))

    def payload():
        value = request.get_json()
        if not isinstance(value, dict):
            raise ValueError('expected a JSON object')
        return value

    @api.errorhandler(ValueError)
    def invalid(exc):
        return jsonify(error=str(exc)), 400

    @api.errorhandler(KeyError)
    def missing(exc):
        return jsonify(error='book or session not found'), 404

    @api.post('/v1/live-sessions')
    def start():
        data = payload()
        return jsonify(live.start(data.get('subscriptions'), data.get('interval', 60), data.get('lookback', 86400)))

    @api.get('/v1/live-sessions/<key>')
    def snapshot(key):
        return jsonify(live.snapshot(key))

    @api.post('/v1/live-sessions/<key>/stop')
    def stop(key):
        return jsonify(live.stop(key))

    @api.get('/v1/paper-runs')
    def all_reports():
        with store.connect() as db:
            rows=[dict(row) for row in db.execute('SELECT id,name,book_id,strategy,created_at FROM paper_backtests WHERE owner_id=? ORDER BY created_at DESC LIMIT 200', (owner(),))]
        return jsonify(reports=rows)

    @api.route('/v1/portfolio-books/<key>/<component>/<item_id>', methods=['PATCH','DELETE'])
    def component(key,component,item_id):
        if component not in ('instruments','orders'):
            raise ValueError('unknown component')
        return jsonify(books.component(key,component,item_id,payload() if request.method=='PATCH' else None))

    @api.get('/v1/portfolio-books')
    def listing():
        return jsonify(books=books.list())

    @api.post('/v1/portfolio-books')
    def create():
        data = payload()
        return jsonify(books.create(data.get('name'), data.get('cash')))

    @api.get('/v1/portfolio-books/<key>')
    def detail(key):
        return jsonify(books.get(key))

    @api.post('/v1/portfolio-books/<key>/<action>')
    def update(key, action):
        return jsonify(books.update(key, action, payload()))

    return api
