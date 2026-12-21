"""Run notifications: a signed JSON webhook (n8n's Webhook node, Slack relays, anything HTTP).

Set ``QUANTERM_AUTOQUANT_WEBHOOK_URL`` to receive one POST per finished run, and optionally
``QUANTERM_AUTOQUANT_WEBHOOK_SECRET`` to sign it (``X-AutoQuant-Signature: sha256=<hmac>`` over
the raw body). The payload is a summary — statuses, stage summaries, candidate metrics — passed
through the tracing redactor; it never contains data values. Delivery is best-effort with a
5-second timeout and never fails a run.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import urllib.request
from typing import Any, Callable, Dict, Mapping, Optional

log = logging.getLogger(__name__)


def summary(record: Mapping[str, Any]) -> Dict[str, Any]:
    from quanterm.tracing.langfuse import redact
    stages = [{'name': s['name'], 'status': s['status'], 'summary': str(s.get('summary', ''))[:300]} for s in record.get('stages', [])]
    return redact({'event': 'autoquant.run.finished', 'run_id': record.get('run_id'), 'status': record.get('status'), 'summary': str(record.get('summary', ''))[:500],
                   'request': str(record.get('request', ''))[:200], 'universe': list(record.get('universe', []))[:20], 'as_of': record.get('as_of'),
                   'ended_at': record.get('ended_at'), 'stages': stages, 'candidate': record.get('candidate')})


def notify(record: Mapping[str, Any], *, url: Optional[str] = None, secret: Optional[str] = None, opener: Callable[..., Any] = urllib.request.urlopen) -> bool:
    url = url if url is not None else os.environ.get('QUANTERM_AUTOQUANT_WEBHOOK_URL', '')
    if not url:
        return False
    if not url.startswith(('https://', 'http://')):
        log.warning('AutoQuant webhook URL must be http(s); notification skipped')
        return False
    secret = secret if secret is not None else os.environ.get('QUANTERM_AUTOQUANT_WEBHOOK_SECRET', '')
    data = json.dumps(summary(record), separators=(',', ':'), default=str).encode()
    headers = {'Content-Type': 'application/json', 'User-Agent': 'quanterm-autoquant'}
    if secret:
        headers['X-AutoQuant-Signature'] = 'sha256=' + hmac.new(secret.encode(), data, hashlib.sha256).hexdigest()
    try:
        with opener(urllib.request.Request(url, data=data, headers=headers, method='POST'), timeout=5) as response:
            return 200 <= getattr(response, 'status', 200) < 300
    except Exception:
        log.warning('AutoQuant webhook delivery failed', exc_info=True)
        return False
