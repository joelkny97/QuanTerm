"""Notebook routes for the ML lab: runtimes (local EDA server, Colab/Kaggle, JupyterHub, any Jupyter server), notebooks, cell runs,
training sets sent to a runtime and models imported back into the registry."""
from __future__ import annotations

import json
import re
from typing import Any, Optional

from flask import Blueprint, Response, jsonify, request

from quanterm.notebook.jupyter import JupyterAuthError, JupyterError
from quanterm.notebook.service import NotebookService, to_ipynb

ID = re.compile(r'^[a-f0-9]{32}$')


def notebook_routes(store: Any, service: Optional[NotebookService] = None) -> Blueprint:
    api = Blueprint('notebooks', __name__)
    state = {'service': service}

    def notebooks() -> NotebookService:
        if state['service'] is None:
            state['service'] = NotebookService(store)
        return state['service']

    def body() -> Any:
        found = request.get_json(silent=True)
        if not isinstance(found, dict):
            raise ValueError('send a JSON object')
        return found

    def key(value: str, *, local: bool = False) -> str:
        if not (ID.match(value) or (local and value == 'local')):
            raise KeyError(value)
        return value

    @api.errorhandler(ValueError)
    def invalid(exc):
        return jsonify(error=str(exc)), 400

    @api.errorhandler(KeyError)
    def missing(exc):
        return jsonify(error='not found'), 404

    @api.errorhandler(JupyterAuthError)
    def rejected(exc):
        return jsonify(error=str(exc)), 400

    @api.errorhandler(JupyterError)
    def unreachable(exc):
        return jsonify(error=str(exc)), 502

    @api.errorhandler(RuntimeError)
    def unavailable(exc):
        return jsonify(error=str(exc)), 503

    @api.get('/v1/notebooks/catalog')
    def catalog() -> Response:
        return jsonify(notebooks().catalog())

    @api.route('/v1/notebooks/runtimes', methods=['GET', 'POST'])
    def runtimes() -> Response:
        if request.method == 'POST':
            return jsonify(notebooks().add_runtime(body())), 201
        return jsonify(runtimes=notebooks().runtimes())

    @api.route('/v1/notebooks/runtimes/<runtime>', methods=['PATCH', 'DELETE'])
    def runtime(runtime: str) -> Response:
        runtime = key(runtime)
        if request.method == 'DELETE':
            return jsonify(notebooks().delete_runtime(runtime))
        return jsonify(notebooks().update_runtime(runtime, body()))

    @api.post('/v1/notebooks/runtimes/<runtime>/<action>')
    def runtime_action(runtime: str, action: str) -> Response:
        runtime = key(runtime, local=True)
        actions = {'connect': notebooks().connect, 'disconnect': notebooks().disconnect, 'interrupt': notebooks().interrupt, 'restart': notebooks().restart}
        if action == 'training-set':
            return jsonify(notebooks().send_training_set(runtime, body())), 202
        if action == 'import-model':
            return jsonify(notebooks().import_model(runtime, body())), 202
        if action not in actions:
            raise KeyError(action)
        return jsonify(actions[action](runtime))

    @api.get('/v1/notebooks/runtimes/<runtime>/files')
    def files(runtime: str) -> Response:
        return jsonify(files=notebooks().files(key(runtime, local=True), request.args.get('path', 'quanterm_data')[:300]))

    @api.route('/v1/notebooks', methods=['GET', 'POST'])
    def collection() -> Response:
        if request.method == 'POST':
            return jsonify(notebooks().create(body())), 201
        return jsonify(notebooks=notebooks().notebooks())

    @api.route('/v1/notebooks/<notebook>', methods=['GET', 'PUT', 'DELETE'])
    def notebook(notebook: str) -> Response:
        notebook = key(notebook)
        if request.method == 'DELETE':
            return jsonify(notebooks().delete(notebook))
        if request.method == 'PUT':
            return jsonify(notebooks().save(notebook, body()))
        return jsonify(notebooks().notebook(notebook))

    @api.get('/v1/notebooks/<notebook>/ipynb')
    def export(notebook: str) -> Response:
        found = notebooks().notebook(key(notebook))
        filename = re.sub(r'[^A-Za-z0-9._-]+', '-', found['name']).strip('-') or 'notebook'
        return Response(json.dumps(to_ipynb(found), indent=1), mimetype='application/x-ipynb+json',
                        headers={'Content-Disposition': f'attachment; filename="{filename}.ipynb"', 'Cache-Control': 'no-store'})

    @api.post('/v1/notebooks/<notebook>/run')
    def run(notebook: str) -> Response:
        return jsonify(notebooks().run(key(notebook), body())), 202

    @api.get('/v1/notebooks/tasks/<task>')
    def task(task: str) -> Response:
        return jsonify(notebooks().task(key(task)))

    return api
