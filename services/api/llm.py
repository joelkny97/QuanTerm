"""Assistant routes: status, the guarded chat flow (synchronous /chat, or /analyze with live steps), retrieval, ingest and saved-work references."""
from __future__ import annotations

from typing import Any, Dict, Optional
from urllib.parse import quote

from flask import Blueprint, Response, g, jsonify, request, stream_with_context

from quanterm.core.instruments import validate_symbol
from quanterm.llm.service import LlmService

from .jobs import JobCapacityError, make_jobs


def llm_routes(store: Any, service: Optional[LlmService] = None, jobs: Any = None, analyses: Any = None, threads: Any = None) -> Blueprint:
    api = Blueprint('llm', __name__)
    state = {'service': service, 'analyses': analyses, 'threads': threads}
    queue = jobs if jobs is not None else make_jobs(store, 'llm_ingest')

    def assistant() -> LlmService:
        if state['service'] is None:
            state['service'] = LlmService(store)
        return state['service']

    def implementation(variant: str = 'orchestrated') -> Any:
        """The assistant for an A/B variant; services that predate variants (test doubles) take no argument."""
        import inspect
        service = assistant()
        return service.analyst(variant) if inspect.signature(service.analyst).parameters else service.analyst()

    def choose(key: str) -> str:
        return getattr(assistant(), 'choose', lambda _: 'orchestrated')(key)

    def analysis_runner() -> Any:
        if state['analyses'] is None:
            from quanterm.llm.agent.analyses import Analyses
            state['analyses'] = Analyses(implementation, choose=choose)
        return state['analyses']

    def conversations() -> Any:
        if state['threads'] is None:
            from quanterm.llm.agent.runner import ThreadRunner
            state['threads'] = ThreadRunner(implementation, store, choose=choose)
        return state['threads']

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
        admin = 'users.manage' in ((g.get('user') or {}).get('permissions') or [])
        variant = out.pop('variant', None)
        if admin and variant:  # A/B mode is blind to users; administrators see which implementation answered
            from quanterm.llm.variants import LABELS
            out['variant'] = LABELS.get(variant, variant)
        if trace_id and out.get('status') != 'running' and admin:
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

    # Conversations (threads) -------------------------------------------------------------------------
    def body() -> Dict[str, Any]:
        found = request.get_json(silent=True)
        if not isinstance(found, dict):
            raise ValueError('send a JSON object')
        return found

    def stream(events: Any) -> Response:
        from quanterm.llm.agent.runner import sse

        def generate() -> Any:
            for kind, payload in events:
                yield ': keep-alive\n\n' if kind == 'heartbeat' else sse(kind, present(payload) if kind == 'final' else payload)
        return Response(stream_with_context(generate()), mimetype='text/event-stream', headers={'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no'})

    @api.route('/v1/llm/threads', methods=['GET', 'POST'])
    def thread_collection() -> Any:
        runner = conversations()
        if request.method == 'POST':
            return jsonify(runner.threads.create((request.get_json(silent=True) or {}).get('title'))), 201
        return jsonify(threads=runner.threads.list())

    @api.route('/v1/llm/threads/<key>', methods=['GET', 'PATCH', 'DELETE'])
    def thread(key: str) -> Any:
        runner = conversations()
        try:
            if request.method == 'DELETE':
                if runner.busy(key):
                    return jsonify(error='this conversation is still answering; wait for it to finish'), 409
                return jsonify(runner.threads.delete(key))
            if request.method == 'PATCH':
                return jsonify(runner.threads.rename(key, body().get('title')))
            found = runner.threads.get(key)
            found['turns'] = [present(turn) for turn in found['turns']]
            found['busy'] = runner.busy(key)
            found['pending'] = runner.pending(key) if not found['busy'] else None
            return jsonify(found)
        except KeyError:
            return jsonify(error='conversation not found'), 404

    @api.post('/v1/llm/threads/<key>/messages')
    def thread_message(key: str) -> Any:
        """Ask in a conversation; the reply is a stream of events (text/event-stream) ending in the verified answer."""
        from quanterm.llm.agent.runner import validate
        data = body()
        question, symbol, mode, refs = validate(data.get('question'), symbol=data.get('symbol'), mode=data.get('mode'), refs=data.get('refs'))
        try:
            return stream(conversations().message(key, question, symbol=symbol, mode=mode, refs=refs))
        except KeyError:
            return jsonify(error='conversation not found'), 404
        except RuntimeError as exc:
            return jsonify(error=str(exc)), 409

    @api.post('/v1/llm/threads/<key>/resume')
    def thread_resume(key: str) -> Any:
        """Answer the question a paused turn asked (e.g. {"value": {"symbol": "AAPL"}}) and stream the rest of the turn."""
        try:
            return stream(conversations().resume(key, body().get('value')))
        except KeyError:
            return jsonify(error='conversation not found'), 404
        except RuntimeError as exc:
            return jsonify(error=str(exc)), 409

    @api.post('/v1/llm/threads/<key>/turns/<turn>/feedback')
    def turn_feedback(key: str, turn: str) -> Any:
        runner = conversations()
        try:
            found = next((item for item in runner.threads.get(key)['turns'] if item['id'] == turn), None)
        except KeyError:
            found = None
        if found is None:
            return jsonify(error='answer not found'), 404
        data = body()
        from quanterm.llm.feedback import Feedback
        trace_id = runner.threads.trace_id(turn)
        saved = Feedback(store).record(turn, data.get('value'), trace_id=trace_id, comment=data.get('comment'))
        try:
            scored = assistant().tracer().score(trace_id, saved['value'], data.get('comment'))
        except Exception:
            scored = False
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
