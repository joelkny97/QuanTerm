"""The Langfuse client for assistant runs: a LangChain callback handler per run, redaction, scores and trace links.

Nothing is created while tracing is off or unconfigured, and no process-wide environment is set, so turning tracing
off in the console takes effect within seconds. Everything sent passes through ``redact``: emails, API keys, bearer
tokens, JWTs and ``secret=…``-style values are masked before they leave the API.
"""
from __future__ import annotations

import re
import threading
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

from .settings import TracingSettings

_PATTERNS = [
    (re.compile(r'[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}'), '[email]'),
    (re.compile(r'\b(?:sk|pk)-lf-[A-Za-z0-9-]{8,}\b|\bsk-(?:ant-)?[A-Za-z0-9_-]{16,}\b'), '[key]'),
    (re.compile(r'\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b'), '[token]'),
    (re.compile(r'(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{16,}'), 'Bearer [token]'),
    (re.compile(r'(?i)\b(api[_-]?key|secret|token|password|passwd)(\s*[:=]\s*)["\']?[^\s"\',;]{6,}'), r'\1\2[redacted]'),
]


def redact(value: Any) -> Any:
    """Mask secrets and emails in strings, recursively through dicts and lists."""
    if isinstance(value, str):
        for pattern, replacement in _PATTERNS:
            value = pattern.sub(replacement, value)
        return value
    if isinstance(value, dict):
        return {key: redact(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact(item) for item in value]
    return value


def _mask(*, data: Any, **_: Any) -> Any:
    return redact(data)


@dataclass
class TracedRun:
    handler: Any
    config: Dict[str, Any]

    @property
    def trace_id(self) -> Optional[str]:
        return getattr(self.handler, 'last_trace_id', None)


class Tracer:
    """One Langfuse client per configuration, rebuilt when the console's settings change."""

    def __init__(self, settings: TracingSettings) -> None:
        self.settings = settings
        self._client: Any = None
        self._key: Optional[Tuple[str, str, str]] = None
        self._lock = threading.Lock()

    def client(self) -> Any:
        current = self.settings.current()
        if not (current['enabled'] and current['configured']):
            return None
        key = (current['host'], current['public_key'], current['secret_key'])
        with self._lock:
            if self._client is None or key != self._key:
                from langfuse import Langfuse
                old, self._key = self._client, key
                self._client = Langfuse(public_key=current['public_key'], secret_key=current['secret_key'], host=current['host'], mask=_mask, tracing_enabled=True)
                if old is not None:
                    threading.Thread(target=old.shutdown, daemon=True).start()
            return self._client

    def start(self, *, session_id: str, user_id: str, tags: List[str], metadata: Dict[str, Any], run_name: str = 'assistant') -> Optional[TracedRun]:
        """A callback handler and run config for one assistant turn, or None when tracing is off."""
        client = self.client()
        if client is None:
            return None
        from langfuse.langchain import CallbackHandler
        handler = CallbackHandler(public_key=self._key[1])
        config = {'callbacks': [handler], 'run_name': run_name,
                  'metadata': {**metadata, 'langfuse_session_id': session_id, 'langfuse_user_id': user_id, 'langfuse_tags': tags}}
        return TracedRun(handler=handler, config=config)

    def trace_path(self, trace_id: Optional[str]) -> Optional[str]:
        """The trace's path in the Langfuse UI ('/project/<id>/traces/<trace>'), opened through the gate."""
        client = self.client()
        if client is None or not trace_id:
            return None
        try:
            url = client.get_trace_url(trace_id=trace_id)
        except Exception:
            return None
        return urlparse(url).path if url else None

    def score(self, trace_id: Optional[str], value: float, comment: Optional[str] = None) -> bool:
        client = self.client()
        if client is None or not trace_id:
            return False
        client.create_score(name='user_rating', value=float(value), trace_id=trace_id, data_type='NUMERIC', comment=redact(comment) if comment else None)
        return True

    def test(self) -> Dict[str, Any]:
        current = self.settings.current()
        if not current['configured']:
            return {'ok': False, 'detail': 'set the host, public key and secret key first'}
        try:
            from langfuse import Langfuse
            probe = Langfuse(public_key=current['public_key'], secret_key=current['secret_key'], host=current['host'], tracing_enabled=False)
            ok = bool(probe.auth_check())
            return {'ok': ok, 'detail': f"connected to {current['host']}" if ok else 'Langfuse rejected the keys'}
        except Exception as exc:
            return {'ok': False, 'detail': f'{type(exc).__name__}: {exc}'[:300]}
