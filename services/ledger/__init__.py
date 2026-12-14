"""Ledger microservice: ingests transaction exports, bank and card statements, P&L reports and holdings for a balance sheet.

Runs as its own process (``python -m services.ledger``, port 5004 by default, bound to localhost) with
its own database (``QUANTERM_LEDGER_DB_PATH``). It parses files with deterministic rules; uploaded files
are discarded after parsing. With ``QUANTERM_LEDGER_LLM=1`` a language model reads PDF statements the
rules cannot (a local Ollama model keeps them on this machine; the ``anthropic`` provider sends the text
to the Claude API) — off by default, and even then the model only proposes. Accepted proposals are
written through the Balance Sheet API (``QUANTERM_API_URL``).

Every request about a sheet is authorized by the Balance Sheet API with the caller's own token: only the sheet's
owner (with the portfolio.manage permission) gets past ``authorize``; results are cached for a minute.
"""
from __future__ import annotations

import hashlib
import os
import re
import time
from typing import Any, Callable, Dict, Optional, Tuple

from flask import Flask, Response, jsonify, request

from quanterm.ledger import categorize, readers
from quanterm.ledger.service import LedgerService

ID = re.compile(r'^[a-f0-9]{24,32}$')
MAX_FILES = 20


def _llm_enabled() -> bool:
    """Whether the optional local-model fallback for PDFs the rules cannot parse is turned on (``QUANTERM_LEDGER_LLM``)."""
    return (os.environ.get('QUANTERM_LEDGER_LLM') or '').strip().lower() in ('1', 'true', 'yes', 'on')


def _build_interpreter() -> Optional[Callable[[str], str]]:
    """The configured chat model as a prompt→text callable, or None when the fallback is off.

    Uses ``quanterm.llm.config`` — a local Ollama model when the assistant is set to the ``ollama`` provider, which
    keeps statements on this machine. With the ``anthropic`` provider the statement text is sent to the Claude API.
    """
    if not _llm_enabled():
        return None
    from quanterm.llm.config import LlmConfig, chat_model
    chat = chat_model(LlmConfig.from_env(), temperature=0)

    def ask(prompt: str) -> str:
        message = chat.invoke(prompt)
        content = getattr(message, 'content', message)
        if isinstance(content, list):  # some providers return a list of content blocks
            return ''.join(part.get('text', '') if isinstance(part, dict) else str(part) for part in content)
        return str(content or '')

    return ask


def create_ledger_app(service: Optional[LedgerService] = None, balance: Any = None) -> Flask:
    app = Flask(__name__)
    app.json.sort_keys = False
    app.config['MAX_CONTENT_LENGTH'] = readers.MAX_BYTES * 4
    state = {'service': service, 'balance': balance}

    def ledger() -> LedgerService:
        if state['service'] is None:
            state['service'] = LedgerService(interpreter=_build_interpreter())
        return state['service']

    def sheets():
        if state['balance'] is None:
            from .balance_client import HttpBalanceClient
            state['balance'] = HttpBalanceClient()
        return state['balance']

    allowed: Dict[Tuple[str, str], float] = {}  # (token digest, sheet id) → when the API last confirmed ownership

    @app.before_request
    def authorize():
        """Requests about a sheet need the caller to own it, as the Balance Sheet API sees them."""
        found = re.match(r'^/v1/ledger/sheets/([^/]+)', request.path)
        if not found:
            return None
        from .balance_client import Denied
        caller = hashlib.sha256(request.headers.get('Authorization', '').encode()).hexdigest()
        cache_key = (caller, found.group(1))
        if cache_key in allowed and time.monotonic() - allowed[cache_key] < 60:
            return None
        try:
            sheet(found.group(1))
        except Denied as exc:
            return jsonify(error=str(exc)), exc.status
        allowed[cache_key] = time.monotonic()
        if len(allowed) > 5000:
            allowed.clear()
        return None

    @app.errorhandler(ValueError)
    def invalid(exc):
        return jsonify(error=str(exc)), 400

    @app.errorhandler(KeyError)
    def missing(exc):
        return jsonify(error='not found'), 404

    @app.errorhandler(RuntimeError)
    def unavailable(exc):
        return jsonify(error=str(exc)), 503

    @app.errorhandler(413)
    def too_large(exc):
        return jsonify(error=f'upload too large: at most {readers.MAX_BYTES // 1_000_000} MB per file and {MAX_FILES} files'), 413

    def key(value: str) -> str:
        if not ID.match(value):
            raise KeyError(value)
        return value

    def sheet(sheet_id: str) -> dict:
        """The balance sheet (checked to exist through the Balance Sheet API)."""
        try:
            return sheets().get_sheet(key(sheet_id))
        except KeyError:
            raise KeyError(sheet_id)

    def body() -> dict:
        found = request.get_json(silent=True)
        if not isinstance(found, dict):
            raise ValueError('send a JSON object')
        return found

    @app.get('/health')
    def health() -> Response:
        return jsonify(status='ok', service='ledger', llm=_llm_enabled())

    @app.get('/v1/ledger/catalog')
    def catalog() -> Response:
        return jsonify(categories=categorize.catalog(), formats=['CSV / TSV transaction or statement exports', 'Excel (.xlsx) workbooks, every sheet',
                                                                  'PDF statements (text-based, not scanned)', 'OFX / QFX (bank, credit card and investment statements)'],
                       extensions=list(readers.EXTENSIONS), max_bytes=readers.MAX_BYTES, max_files=MAX_FILES, llm=_llm_enabled())

    @app.route('/v1/ledger/sheets/<sheet_id>/documents', methods=['GET', 'POST'])
    def documents(sheet_id: str) -> Response:
        if request.method == 'GET':
            return jsonify(documents=ledger().store.documents(key(sheet_id)))
        found = sheet(sheet_id)
        files = request.files.getlist('files') or request.files.getlist('file')
        if not files:
            raise ValueError('attach one or more files as "files"')
        if len(files) > MAX_FILES:
            raise ValueError(f'at most {MAX_FILES} files at a time')
        results = []
        for upload in files:
            data = upload.read(readers.MAX_BYTES + 1)
            try:
                results.append({'filename': upload.filename, 'ok': True, **ledger().ingest(found['id'], upload.filename or 'upload', data, currency=found['currency'])})
            except ValueError as exc:
                results.append({'filename': upload.filename, 'ok': False, 'error': str(exc)})
        return jsonify(results=results), 201 if any(result['ok'] for result in results) else 400

    @app.delete('/v1/ledger/sheets/<sheet_id>/documents/<document_id>')
    def delete_document(sheet_id: str, document_id: str) -> Response:
        removed = ledger().store.delete_document(key(sheet_id), key(document_id))
        ledger().refresh_cashflow(sheet_id)
        return jsonify(deleted=document_id, **removed)

    @app.get('/v1/ledger/sheets/<sheet_id>/accounts')
    def accounts(sheet_id: str) -> Response:
        return jsonify(accounts=ledger().store.accounts(key(sheet_id)))

    @app.get('/v1/ledger/sheets/<sheet_id>/transactions')
    def transactions(sheet_id: str) -> Response:
        args = request.args
        try:
            limit = min(max(int(args.get('limit', 500)), 1), 5000)
        except ValueError:
            raise ValueError('limit must be a whole number')
        for name in ('start', 'end'):
            if args.get(name) and not re.fullmatch(r'\d{4}-\d{2}-\d{2}', args[name]):
                raise ValueError(f'{name} must be YYYY-MM-DD')
        rows = ledger().store.transactions(key(sheet_id), account_id=args.get('account') or None, category=args.get('category') or None,
                                          start=args.get('start'), end=args.get('end'), search=(args.get('q') or '')[:80] or None, limit=limit)
        return jsonify(transactions=rows, count=len(rows))

    @app.patch('/v1/ledger/sheets/<sheet_id>/transactions/<transaction_id>')
    def recategorize(sheet_id: str, transaction_id: str) -> Response:
        data = body()
        return jsonify(ledger().recategorize(key(sheet_id), key(transaction_id), str(data.get('category')), remember=bool(data.get('remember'))))

    @app.get('/v1/ledger/sheets/<sheet_id>/summary')
    def summary(sheet_id: str) -> Response:
        return jsonify(ledger().summary(key(sheet_id)))

    @app.get('/v1/ledger/sheets/<sheet_id>/proposals')
    def proposals(sheet_id: str) -> Response:
        status = request.args.get('status', 'pending')
        if status not in ('pending', 'applied', 'dismissed', 'superseded', 'all'):
            raise ValueError('status must be pending, applied, dismissed, superseded or all')
        return jsonify(proposals=ledger().store.proposals(key(sheet_id), None if status == 'all' else status))

    @app.post('/v1/ledger/sheets/<sheet_id>/proposals/<proposal_id>/<action>')
    def act(sheet_id: str, proposal_id: str, action: str) -> Response:
        if action == 'apply':
            data = request.get_json(silent=True) or {}
            overrides = data.get('overrides') if isinstance(data, dict) else None
            return jsonify(ledger().apply(key(sheet_id), key(proposal_id), sheets(), overrides if isinstance(overrides, dict) else None))
        if action == 'dismiss':
            return jsonify(ledger().dismiss(key(sheet_id), key(proposal_id)))
        raise KeyError(action)

    @app.post('/v1/ledger/sheets/<sheet_id>/proposals/apply')
    def apply_many(sheet_id: str) -> Response:
        ids = body().get('ids')
        if not isinstance(ids, list) or not ids or len(ids) > 200:
            raise ValueError('ids must list 1 to 200 proposals')
        results = []
        for proposal_id in ids:
            try:
                results.append({'id': proposal_id, 'ok': True, 'proposal': ledger().apply(key(sheet_id), key(str(proposal_id)), sheets())})
            except (ValueError, KeyError) as exc:
                results.append({'id': proposal_id, 'ok': False, 'error': str(exc).strip("'")})
        return jsonify(results=results)

    @app.route('/v1/ledger/sheets/<sheet_id>/rules', methods=['GET', 'POST'])
    def rules(sheet_id: str) -> Response:
        if request.method == 'GET':
            return jsonify(rules=ledger().store.rules(key(sheet_id)))
        data = body()
        return jsonify(ledger().add_rule(key(sheet_id), data.get('pattern'), data.get('category'))), 201

    @app.delete('/v1/ledger/sheets/<sheet_id>/rules/<rule_id>')
    def delete_rule(sheet_id: str, rule_id: str) -> Response:
        ledger().store.delete_rule(key(sheet_id), key(rule_id))
        return jsonify(deleted=rule_id)

    @app.delete('/v1/ledger/sheets/<sheet_id>')
    def forget(sheet_id: str) -> Response:
        """Delete everything imported for a sheet (called when the sheet is deleted)."""
        ledger().store.forget_sheet(key(sheet_id))
        return jsonify(deleted=sheet_id)

    return app
