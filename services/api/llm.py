"""Assistant routes: status, the guarded chat flow (synchronous /chat, or /analyze with live steps), retrieval, ingest and saved-work references."""
from __future__ import annotations

from typing import Any, Dict, Optional
from urllib.parse import quote

from flask import Blueprint, Response, g, jsonify, request

from quanterm.core.instruments import validate_symbol
from quanterm.llm.service import LlmService

from .jobs import JobCapacityError, make_jobs


def llm_routes(store: Any, service: Optional[LlmService] = None, jobs: Any = None, analyses: Any = None) -> Blueprint:
    api = Blueprint('llm', __name__)
    state = {'service': service, 'analyses': analyses}
    queue = jobs if jobs is not None else make_jobs(store, 'llm_ingest')

    def assistant() -> LlmService:
        if state['service'] is None:
            state['service'] = LlmService(store)
        return state['service']

    def analysis_runner() -> Any:
        if state['analyses'] is None:
            from quanterm.llm.reasoning import Analyses
            state['analyses'] = Analyses(lambda: assistant().analyst())  # the service's guarded flow, built on first use
        return state['analyses']

    @api.record_once
    def register(setup):
        setup.app.extensions.setdefault('lab_jobs', {})['llm_ingest'] = queue

    @api.errorhandler(ValueError)
    def invalid(exc: ValueError):
        return jsonify(error=str(exc)), 400

    @api.errorhandler(JobCapacityError)
    def capacity(exc):
        response = jsonify(error=str(exc))
        response.headers['Retry-After'] = '2'
        return response, 503

    @api.get('/v1/llm/status')
    def status() -> Response:
        return jsonify(assistant().status())

    @api.get('/v1/llm/search')
    def search() -> Response:
        text = request.args.get('q', '').strip()
        if not 1 <= len(text) <= 500:
            raise ValueError('q must be 1 to 500 characters')
        try:
            k = min(max(int(request.args.get('k', 6)), 1), 20)
        except ValueError as exc:
            raise ValueError('k must be an integer') from exc
        kind = request.args.get('kind') if request.args.get('kind') in ('news', 'social') else None
        try:
            return jsonify(query=text, results=assistant().search(text, k=k, kind=kind))
        except Exception as exc:
            return jsonify(error=f'retrieval failed: {exc}'[:300], configure='OLLAMA_BASE_URL'), 503

    @api.post('/v1/llm/chat')
    def chat() -> Response:
        body = request.get_json(silent=True) or {}
        if not isinstance(body, dict):
            raise ValueError('send a JSON object')
        prompt = body.get('prompt') or body.get('message')
        if not isinstance(prompt, str) or not 1 <= len(prompt.strip()) <= 4000:
            raise ValueError('prompt must be 1 to 4000 characters')
        symbol = validate_symbol(body['symbol']) if body.get('symbol') else None
        try:
            return jsonify(assistant().chat(prompt, symbol=symbol))
        except ValueError:
            raise
        except Exception as exc:
            return jsonify(error=f'the assistant is unavailable: {exc}'[:300], configure='OLLAMA_BASE_URL'), 503

    @api.post('/v1/llm/ingest')
    def ingest() -> Response:
        body = request.get_json(silent=True) or {}
        if not isinstance(body, dict):
            raise ValueError('send a JSON object')
        seeds = body.get('symbols') or []
        if not isinstance(seeds, list) or len(seeds) > 50:
            raise ValueError('symbols must be a list of at most 50 symbols')
        try:
            days = min(max(int(body.get('days', 120)), 1), 365)
        except (TypeError, ValueError) as exc:
            raise ValueError('days must be an integer') from exc
        return jsonify(queue.submit([], {'symbols': [validate_symbol(s) for s in seeds], 'days': days})), 202

    @api.post('/v1/llm/analyze')
    def analyze() -> Response:
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            raise ValueError('send a JSON object')
        refs = body.get('refs') or []
        if not isinstance(refs, list) or len(refs) > 3:
            raise ValueError('refs must be a list of at most 3 references')
        return jsonify(analysis_runner().submit(str(body.get('question') or ''), symbol=body.get('symbol') or None,
                                                mode=body.get('mode') or None, refs=refs)), 202

    trace_paths: Dict[str, Optional[str]] = {}

    def present(task: Dict[str, Any]) -> Dict[str, Any]:
        """Trace ids never reach the browser; administrators get a link that opens the trace through the admin console."""
        out = dict(task)
        trace_id = out.pop('trace_id', None)
        if trace_id and out.get('status') != 'running' and 'users.manage' in ((g.get('user') or {}).get('permissions') or []):
            if trace_id not in trace_paths:
                trace_paths[trace_id] = assistant().tracer().trace_path(trace_id)
            if trace_paths[trace_id]:
                out['trace_url'] = '/admin/tracing/open?next=' + quote(trace_paths[trace_id], safe='')
        return out

    @api.get('/v1/llm/analyses/<key>')
    def analysis(key: str) -> Response:
        try:
            return jsonify(present(analysis_runner().get(key)))
        except KeyError:
            return jsonify(error='analysis not found'), 404

    @api.post('/v1/llm/analyses/<key>/feedback')
    def feedback(key: str) -> Response:
        """👍 (1) or 👎 (0) on an answer: stored for the user, and sent to Langfuse as a score when tracing is on."""
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            raise ValueError('send a JSON object')
        runner = analysis_runner()
        try:
            runner.get(key)
        except KeyError:
            return jsonify(error='analysis not found'), 404
        task = runner.tasks[key]
        from quanterm.llm.feedback import Feedback
        saved = Feedback(store).record(task.get('turn_id') or key, body.get('value'), trace_id=task.get('trace_id'), comment=body.get('comment'))
        try:
            scored = assistant().tracer().score(task.get('trace_id'), saved['value'], body.get('comment'))
        except Exception:
            scored = False  # feedback is kept locally even when Langfuse is down
        return jsonify(saved={k: v for k, v in saved.items() if k != 'trace_id'}, traced=scored)

    @api.get('/v1/llm/references')
    def saved_references() -> Response:
        from quanterm.llm import references
        return jsonify(references=references.catalog(store, request.args.get('q', '')[:100]))

    @api.get('/v1/llm/jobs/<key>')
    def job(key: str) -> Response:
        found = queue.get(key, include_result=True)
        return (jsonify(found), 200) if found is not None else (jsonify(error='ingest job not found'), 404)

    return api
