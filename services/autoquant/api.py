"""AutoQuant routes: runs, candidates and their promotion, and sweeps.

Runs execute on the ``autoquant`` Celery queue when QUANTERM_BROKER_URL is set (run a worker
with ``-Q autoquant``), otherwise in the API's local thread pool, through the same ``make_jobs``
path every other background job uses. Every submission — here or from a sweep — goes through
``control.submit_run`` (validation, daily quota, server-generated cancel key).

Automation (n8n or any client) uses these routes with a normal session token
(``Authorization: Bearer …``); there is no separate automation credential.
"""
from flask import Blueprint, jsonify, request

from quanterm.autoquant import PIPELINE, AutoQuantConfig
from quanterm.autoquant.control import CancelRegistry, QuotaExceeded, RunQuota, effective_mode, submit_run
from quanterm.autoquant.generate import arm_candidate, default_arm, pause_signals
from quanterm.autoquant.promote import CandidateStore
from quanterm.autoquant.schedules import SweepStore
from services.api.jobs import JobCapacityError, make_jobs


def autoquant_routes(store, *, jobs=None, arm=None):
    api = Blueprint('autoquant', __name__)
    runs = jobs or make_jobs(store, 'autoquant')
    cancels, candidates, sweeps = CancelRegistry(store), CandidateStore(store), SweepStore(store)

    @api.record_once
    def register(state):
        state.app.extensions['autoquant_jobs'] = runs

    @api.errorhandler(ValueError)
    def invalid(exc):
        return jsonify(error=str(exc)), 400

    @api.errorhandler(KeyError)
    def missing(exc):
        return jsonify(error='autoquant record not found'), 404

    @api.errorhandler(QuotaExceeded)
    def quota(exc):
        return jsonify(error=str(exc)), 429

    @api.errorhandler(JobCapacityError)
    def capacity(exc):
        response = jsonify(error=str(exc))
        response.headers['Retry-After'] = '5'
        return response, 503

    def body():
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            raise ValueError('expected a JSON object')
        return data

    def find(key):
        run = runs.get(key, include_result=True)
        if run is None:
            raise KeyError(key)
        return run

    # Runs ------------------------------------------------------------------------------------------
    @api.get('/v1/autoquant/catalog')
    def catalog():
        from dataclasses import asdict
        from quanterm.autoquant.metrics import PRESETS
        from quanterm.autoquant.solver import HARD_BOUNDS, METHODS, OBJECTIVES, WEIGHTINGS
        quota_left = RunQuota(store)
        return jsonify(stages=[{'name': name, 'gate': gate} for name, gate in PIPELINE], config=asdict(AutoQuantConfig()), backend=runs.backend,
                       features=[{k: p[k] for k in ('name', 'universe', 'label')} for p in PRESETS],
                       solver={'objectives': list(OBJECTIVES), 'methods': list(METHODS), 'weightings': list(WEIGHTINGS),
                               'bounds': {k: {'low': lo, 'high': hi, 'integer': i} for k, (lo, hi, i) in HARD_BOUNDS.items()}},
                       mode_cap=effective_mode('paper'), runs_today=quota_left.used_today(), daily_cap=quota_left.cap)

    @api.post('/v1/autoquant/runs')
    def submit():
        return jsonify(submit_run(runs, store, body())), 202

    @api.get('/v1/autoquant/runs')
    def list_runs():
        return jsonify(runs=runs.list())

    @api.get('/v1/autoquant/runs/<key>')
    def get_run(key):
        return jsonify(find(key))

    @api.post('/v1/autoquant/runs/<key>/cancel')
    def cancel_run(key):
        job = find(key)
        requested = cancels.request(key)  # a running run stops at its next stage boundary
        if job['status'] in ('queued', 'running'):
            try:
                runs.cancel(key)
            except ValueError:
                pass  # the local pool cannot interrupt a running job; the cooperative cancel above stops it
        return jsonify({**find(key), 'cancel_requested': requested})

    # Candidates ------------------------------------------------------------------------------------
    @api.get('/v1/autoquant/candidates')
    def list_candidates():
        return jsonify(candidates=candidates.list(request.args.get('status') or None))

    @api.get('/v1/autoquant/candidates/<key>')
    def get_candidate(key):
        return jsonify(candidates.get(key))

    @api.post('/v1/autoquant/candidates/<key>/promote')
    def promote(key):
        data = body()
        if set(data) - {'to', 'confirm', 'note'}:
            raise ValueError('promote takes to, confirm and note')
        arming = (arm or default_arm)(store)
        return jsonify(candidates.promote(key, str(data.get('to', '')), confirm=data.get('confirm'), note=data.get('note', ''),
                                          arm=lambda record: arm_candidate(store, record, arming), pause=lambda ids: pause_signals(store, ids),
                                          allow_paper=effective_mode('paper') == 'paper'))

    # Knowledge: rules and instruction mappings (knowledge.json), embedded for agent retrieval -----
    def knowledge_base():
        from quanterm.autoquant.knowledge import KnowledgeBase
        return KnowledgeBase(store)

    @api.get('/v1/autoquant/knowledge')
    def knowledge():
        base = knowledge_base()
        return jsonify(status=base.status(), **base.listing())

    @api.post('/v1/autoquant/knowledge/sync')
    def knowledge_sync():
        base = knowledge_base()
        try:
            result = base.sync()
        except Exception as exc:  # no embedder or model: say so; runs still use keyword ranking
            raise ValueError(f'could not embed the knowledge ({type(exc).__name__}); runs fall back to keyword ranking') from exc
        return jsonify(result=result, status=base.status())

    @api.get('/v1/autoquant/knowledge/map')
    def knowledge_map():
        from quanterm.autoquant.knowledge import map_request
        text = str(request.args.get('request') or '')[:2000]
        return jsonify(mapping=map_request(text) if text.strip() else None)

    # Sweeps ----------------------------------------------------------------------------------------
    @api.route('/v1/autoquant/sweeps', methods=['GET', 'POST'])
    def sweep_collection():
        if request.method == 'POST':
            return jsonify(sweeps.create(body())), 201
        return jsonify(sweeps=sweeps.list())

    @api.route('/v1/autoquant/sweeps/<key>', methods=['GET', 'PATCH', 'DELETE'])
    def sweep(key):
        if request.method == 'DELETE':
            return jsonify(sweeps.delete(key))
        if request.method == 'PATCH':
            return jsonify(sweeps.update(key, body()))
        return jsonify(sweeps.get(key))

    @api.post('/v1/autoquant/sweeps/<key>/run')
    def sweep_now(key):
        record = sweeps.run(sweeps.get(key), lambda request_body: submit_run(runs, store, request_body))
        if record.get('last_error'):
            raise ValueError(record['last_error'])
        return jsonify(record), 202

    return api
