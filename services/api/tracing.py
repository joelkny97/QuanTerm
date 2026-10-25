"""Endpoints the tracing gate (nginx in front of Langfuse) calls. Both are public routes: the gate cookie or ticket is the credential.

- ``GET /v1/tracing/auth``: nginx ``auth_request`` on every gate request; 204 when the ``qt_tracing`` cookie belongs to a
  live gate session of an active administrator, else 401 (nginx then sends the browser to the admin console).
- ``GET /v1/tracing/enter?ticket=…&next=…``: trades a single-use ticket from the admin console for a gate session cookie.
"""
from __future__ import annotations

import os
from typing import Any

from flask import Blueprint, Response, redirect, request

from quanterm.tracing.gate import COOKIE, SESSION_HOURS, TracingGate, safe_next

EXPIRED = ('<!doctype html><meta charset="utf-8"><title>Tracing</title><body style="font-family:system-ui;margin:3rem">'
           '<h1>This link has expired</h1><p>Open Langfuse again from the QuanTerm admin console: <b>Tracing → Open Langfuse</b>.</p></body>')


def tracing_routes(gate: TracingGate) -> Blueprint:
    api = Blueprint('tracing_gate', __name__)

    @api.get('/v1/tracing/auth')
    def auth() -> Any:
        return ('', 204) if gate.check(request.cookies.get(COOKIE)) else ('', 401)

    @api.get('/v1/tracing/enter')
    def enter() -> Any:
        found = gate.redeem(request.args.get('ticket'))
        if found is None:
            return Response(EXPIRED, 403, mimetype='text/html')
        session, next_path = found
        response = redirect(safe_next(request.args.get('next') or next_path))
        response.set_cookie(COOKIE, session, max_age=SESSION_HOURS * 3600, httponly=True, samesite='Lax', path='/',
                            secure=os.environ.get('QUANTERM_SECURE_COOKIES', '0') == '1')
        return response

    return api
