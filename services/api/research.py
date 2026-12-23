"""Research lab routes: block catalog, background evaluate/stats jobs, sessions and strategy export."""
from flask import Blueprint, jsonify, request

from quanterm.research import blocks, lab
from quanterm.storage.results import ResultStore, SessionStore
from quanterm.storage.strategies import StrategyStore

from .jobs import JobCapacityError, make_jobs

TESTS = [
    {'name': 'stationarity', 'label': 'Stationarity (ADF, KPSS, Hurst, half-life)', 'min_instruments': 1, 'params': ['transform']},
    {'name': 'cointegration', 'label': 'Cointegration (Engle–Granger, Johansen)', 'min_instruments': 2, 'params': ['transform']},
    {'name': 'autocorrelation', 'label': 'Autocorrelation (ACF, PACF, Ljung–Box)', 'min_instruments': 1, 'params': ['transform', 'nlags']},
    {'name': 'regression', 'label': 'Factor regression (first instrument on the rest)', 'min_instruments': 2, 'params': []},
    {'name': 'clusters', 'label': 'Correlation clustering', 'min_instruments': 3, 'params': []},
]


def research_routes(store):
    api = Blueprint('research', __name__)
    queues = {'research_eval': make_jobs(store, 'research_eval'), 'research_stats': make_jobs(store, 'research_stats'), 'ml_train': make_jobs(store, 'ml_train'), 'forecast': make_jobs(store, 'forecast'), 'research_custom': make_jobs(store, 'research_custom'), 'portfolio': make_jobs(store, 'portfolio'), 'research_frontier': make_jobs(store, 'research_frontier')}
    sessions, strategies = SessionStore(store), StrategyStore(store)

    @api.record_once
    def register(state):
        state.app.extensions['lab_jobs'] = queues

    @api.errorhandler(ValueError)
    def invalid(exc):
        return jsonify(error=str(exc)), 400

    @api.errorhandler(KeyError)
    def missing(exc):
        return jsonify(error='research record not found'), 404

    @api.errorhandler(JobCapacityError)
    def capacity(exc):
        response = jsonify(error=str(exc))
        response.headers['Retry-After'] = '2'
        return response, 503

    def body():
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            raise ValueError('expected a JSON object')
        return data

    @api.get('/v1/research/portfolio/catalog')
    def portfolio_catalog():
        from quanterm.portfolio.backtest import BUILTINS, MAX_UNIVERSE, REBALANCE
        modules = [item for item in sdk_listing()['strategies'] if item.get('kind') == 'portfolio']
        return jsonify(builtins=[{'kind': key, **value} for key, value in BUILTINS.items()], modules=modules, rebalance=list(REBALANCE), max_universe=MAX_UNIVERSE)

    @api.post('/v1/research/portfolio')
    def portfolio_submit():
        from quanterm.portfolio.backtest import validate as validate_portfolio
        return jsonify(queues['portfolio'].submit([], validate_portfolio(body()))), 202

    @api.get('/v1/research/frontier/catalog')
    def frontier_catalog():
        from quanterm.portfolio import frontier as frontier_tools
        return jsonify(max_universe=frontier_tools.MAX_UNIVERSE, returns=list(frontier_tools.RETURN_ESTIMATORS),
                       covariance=list(frontier_tools.COVARIANCE_ESTIMATORS), min_sessions=frontier_tools.MIN_SESSIONS,
                       simulations={'default': 5000, 'min': 100, 'max': 20000})

    @api.post('/v1/research/frontier')
    def frontier_submit():
        from quanterm.portfolio.frontier import validate as validate_frontier
        return jsonify(queues['research_frontier'].submit([], validate_frontier(body()))), 202

    @api.get('/v1/research/blocks')
    def catalog():
        return jsonify(blocks=blocks.catalog(), fields=list(blocks.FIELDS), tests=TESTS, max_blocks=blocks.MAX_BLOCKS)

    @api.post('/v1/research/evaluate')
    def evaluate():
        return jsonify(queues['research_eval'].submit([], lab.validate_evaluate(body()))), 202

    @api.post('/v1/research/stats')
    def stats():
        return jsonify(queues['research_stats'].submit([], lab.validate_stats(body()))), 202

    def find(key):
        for queue in queues.values():
            job = queue.get(key, include_result=True)
            if job is not None:
                return queue, job
        raise KeyError(key)

    @api.get('/v1/research/jobs/<key>')
    def job(key):
        _, value = find(key)
        return jsonify(value)

    @api.post('/v1/research/jobs/<key>/cancel')
    def cancel(key):
        queue, _ = find(key)
        return jsonify(queue.cancel(key))

    @api.get('/v1/research/sessions')
    def list_sessions():
        return jsonify(sessions=sessions.list())

    @api.post('/v1/research/sessions')
    def create_session():
        return jsonify(sessions.create(body())), 201

    @api.route('/v1/research/sessions/<key>', methods=['GET', 'PATCH', 'DELETE'])
    def session(key):
        if request.method == 'GET':
            return jsonify(sessions.get(key))
        if request.method == 'DELETE':
            return jsonify(sessions.delete(key))
        return jsonify(sessions.update(key, body()))

    @api.post('/v1/research/sessions/<key>/to-strategy')
    def to_strategy(key):
        current = sessions.get(key)
        pipeline = blocks.validate(current['state'].get('pipeline'))
        name = body().get('name') or current['name']
        return jsonify(strategies.save(name, lab.to_definition(pipeline))), 201

    # Machine-learning models -------------------------------------------------------------
    from quanterm.ml import labels as ml_labels, models as ml_models, train as ml_train, validation as ml_validation
    from quanterm.ml.registry import ModelStore
    models = ModelStore(store)

    @api.get('/v1/ml/catalog')
    def ml_catalog():
        return jsonify(models=ml_models.catalog(), labels=[{'type': key, **value} for key, value in ml_labels.LABELS.items()], schemes=list(ml_validation.SCHEMES))

    @api.post('/v1/ml/train')
    def ml_submit():
        return jsonify(queues['ml_train'].submit([], ml_train.validate_request(body()))), 202

    @api.get('/v1/ml/models')
    def ml_list():
        return jsonify(models=models.list())

    @api.route('/v1/ml/models/<key>', methods=['GET', 'DELETE'])
    def ml_model(key):
        return jsonify(models.delete(key) if request.method == 'DELETE' else models.get(key))

    @api.post('/v1/ml/models/<key>/predict')
    def ml_predict(key):
        models.get(key)
        data = request.get_json(silent=True) or {}
        return jsonify(ml_train.predict_latest(key, store=store, instruments=data.get('instruments')))

    @api.post('/v1/ml/models/<key>/to-strategy')
    def ml_to_strategy(key):
        record, data = models.get(key), body()
        definition = {'kind': 'model', 'model_id': key, **({'threshold': data['threshold']} if data.get('threshold') is not None else {})}
        return jsonify(strategies.save(data.get('name') or record['name'], definition)), 201

    # Projections, forecasts and stress tests -----------------------------------------------
    from quanterm import forecast as forecast_tools
    from quanterm.forecast import ForecastIndex, scenarios
    index = ForecastIndex(store)

    @api.get('/v1/forecasts/catalog')
    def forecast_catalog():
        return jsonify(types=list(forecast_tools.TYPES), projection_methods=list(forecast_tools.projections.METHODS),
                       simulation={'models': [{'key': k, 'label': v} for k, v in forecast_tools.simulations.MODELS.items()],
                                   'drifts': [{'key': k, 'label': v} for k, v in forecast_tools.simulations.DRIFTS.items()],
                                   'volatilities': [{'key': k, 'label': v} for k, v in forecast_tools.simulations.VOLATILITIES.items()]},
                       models=[{'key': k, 'label': v['label'], 'params': [{'name': n, 'default': d, 'min': lo, 'max': hi} for n, (d, lo, hi) in v['params'].items()]} for k, v in forecast_tools.forecasts.MODELS.items()],
                       episodes=[{'key': k, **v} for k, v in scenarios.EPISODES.items()], asset_classes=list(scenarios.ASSET_CLASSES))

    @api.post('/v1/forecasts')
    def forecast_submit():
        request_ = forecast_tools.validate(body())
        if request_['type'] == 'replay':
            strategies.resolve(request_['config'])  # Unknown saved strategies fail now, not in the worker.
        return jsonify(queues['forecast'].submit([], request_)), 202

    @api.get('/v1/forecasts')
    def forecast_list():
        return jsonify(forecasts=index.list())

    @api.route('/v1/forecasts/<key>', methods=['GET', 'DELETE'])
    def forecast_detail(key):
        if request.method == 'DELETE':
            index.delete(key)
            return jsonify(deleted=key)
        result = ResultStore(store).get(key)
        if result is None:
            raise KeyError(key)
        return jsonify(result)

    # Custom strategy SDK ---------------------------------------------------------------------
    from quanterm.sdk import loader as sdk_loader
    from quanterm.sdk.check import check as sdk_check

    def sdk_listing(reload=False):
        found = sdk_loader.discover(reload=reload)
        return {'path': found['path'], 'strategies': [sdk_loader.describe(info) for info in found['strategies'].values()],
                'errors': [{'file': name, 'error': error} for name, error in found['errors'].items()]}

    @api.get('/v1/sdk/strategies')
    def sdk_list():
        return jsonify(sdk_listing())

    @api.post('/v1/sdk/reload')
    def sdk_reload():
        return jsonify(sdk_listing(reload=True))

    @api.post('/v1/sdk/check')
    def sdk_run_check():
        data = body()
        return jsonify(sdk_check(sdk_loader.get(data.get('key')), data.get('params') or {}))

    @api.post('/v1/sdk/evaluate')
    def sdk_evaluate():
        return jsonify(queues['research_custom'].submit([], lab.validate_custom(body()))), 202

    @api.post('/v1/sdk/to-strategy')
    def sdk_to_strategy():
        data = body()
        definition = {'kind': 'custom', 'key': data.get('key'), 'params': data.get('params') or {}}
        name = data.get('name') or sdk_loader.get(data.get('key')).name or data.get('key')
        return jsonify(strategies.save(name, definition)), 201

    return api
