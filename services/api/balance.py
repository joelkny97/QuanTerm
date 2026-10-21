"""Personal balance sheet routes: sheets, assets and liabilities, valuation with ratios, and net-worth history."""
from __future__ import annotations

import re
from typing import Any

from flask import Blueprint, Response, jsonify, request

from quanterm.portfolio import balance_sheet as model
from quanterm.storage.balance import BalanceSheetStore

ID = re.compile(r'^[a-f0-9]{32}$')


def balance_routes(store: Any) -> Blueprint:
    api = Blueprint('balance', __name__)
    state = {'sheets': None}

    def sheets() -> BalanceSheetStore:
        if state['sheets'] is None:
            state['sheets'] = BalanceSheetStore(store)
        return state['sheets']

    @api.errorhandler(ValueError)
    def invalid(exc: ValueError):
        return jsonify(error=str(exc)), 400

    @api.errorhandler(KeyError)
    def missing(exc: KeyError):
        return jsonify(error='balance sheet or item not found'), 404

    def body() -> dict:
        found = request.get_json(silent=True)
        if not isinstance(found, dict):
            raise ValueError('send a JSON object')
        return found

    def key(value: str) -> str:
        if not ID.match(value):
            raise KeyError(value)
        return value

    @api.get('/v1/balance-sheets/catalog')
    def catalog() -> Response:
        return jsonify(model.catalog())

    @api.get('/v1/balance-sheets')
    def list_sheets() -> Response:
        return jsonify(sheets=sheets().list())

    @api.post('/v1/balance-sheets')
    def create() -> Response:
        return jsonify(sheets().create(body())), 201

    @api.route('/v1/balance-sheets/<sheet_id>', methods=['GET', 'PATCH', 'DELETE'])
    def sheet(sheet_id: str) -> Response:
        sheet_id = key(sheet_id)
        if request.method == 'GET':
            return jsonify(sheets().get(sheet_id))
        if request.method == 'DELETE':
            sheets().delete(sheet_id)
            return jsonify(deleted=sheet_id)
        payload = body()
        return jsonify(sheets().change(sheet_id, lambda current: model.update_sheet(current, payload)))

    @api.post('/v1/balance-sheets/<sheet_id>/items')
    def add(sheet_id: str) -> Response:
        payload = body()
        return jsonify(sheets().change(key(sheet_id), lambda current: model.add_item(current, payload))), 201

    @api.route('/v1/balance-sheets/<sheet_id>/items/<item_id>', methods=['PATCH', 'DELETE'])
    def item(sheet_id: str, item_id: str) -> Response:
        payload = None if request.method == 'DELETE' else body()
        return jsonify(sheets().change(key(sheet_id), lambda current: model.edit_item(current, key(item_id), payload)))

    @api.route('/v1/balance-sheets/<sheet_id>/snapshots', methods=['GET', 'POST'])
    def snapshots(sheet_id: str) -> Response:
        """GET: the daily net-worth history. POST: value the sheet now and keep it as today's snapshot."""
        sheet_id = key(sheet_id)
        if request.method == 'POST':
            return jsonify(sheets().record(sheet_id))
        return jsonify(history=sheets().history(sheet_id))

    return api
