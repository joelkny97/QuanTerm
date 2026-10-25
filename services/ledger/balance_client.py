"""HTTP client for the Balance Sheet API, the only other service the ledger talks to.

Calls carry the signed-in user's ``Authorization`` header from the current request, so the API applies that user's
ownership and permissions: the ledger can only read or change balance sheets the caller owns.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Any, Dict, Optional


class Denied(Exception):
    """The Balance Sheet API refused the caller (HTTP 401 or 403); carries the status and message."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


def _caller_auth() -> Dict[str, str]:
    try:
        from flask import has_request_context, request
    except ImportError:
        return {}
    if has_request_context() and request.headers.get('Authorization'):
        return {'Authorization': request.headers['Authorization']}
    return {}


class HttpBalanceClient:
    def __init__(self, base_url: Optional[str] = None, timeout: float = 15.0) -> None:
        self.base = (base_url or os.environ.get('QUANTERM_API_URL') or 'http://127.0.0.1:5001').rstrip('/')
        self.timeout = timeout

    def _call(self, method: str, path: str, body: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        request = urllib.request.Request(f'{self.base}{path}', method=method, data=json.dumps(body).encode() if body is not None else None,
                                         headers={'Content-Type': 'application/json', 'Accept': 'application/json', **_caller_auth()})
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return json.loads(response.read() or b'{}')
        except urllib.error.HTTPError as exc:
            try:
                message = json.loads(exc.read()).get('error')
            except Exception:
                message = None
            if exc.code in (401, 403):
                raise Denied(exc.code, message or 'not allowed')
            if exc.code == 404:
                raise KeyError(message or 'balance sheet not found')
            if exc.code == 400:
                raise ValueError(message or 'the balance sheet rejected the change')
            raise RuntimeError(f'the balance sheet service returned HTTP {exc.code}')
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise RuntimeError('the balance sheet service is unreachable') from exc

    def get_sheet(self, sheet_id: str) -> Dict[str, Any]:
        return self._call('GET', f'/v1/balance-sheets/{sheet_id}')

    def add_item(self, sheet_id: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        return self._call('POST', f'/v1/balance-sheets/{sheet_id}/items', payload)

    def update_item(self, sheet_id: str, item_id: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        return self._call('PATCH', f'/v1/balance-sheets/{sheet_id}/items/{item_id}', payload)

    def update_sheet(self, sheet_id: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        return self._call('PATCH', f'/v1/balance-sheets/{sheet_id}', payload)
