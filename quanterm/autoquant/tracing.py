"""Langfuse spans for AutoQuant runs: one trace per run, one span per stage.

Reuses the console-managed tracing settings (``quanterm.tracing``). When tracing is
off or unconfigured every call is a no-op, and tracing errors are logged, never
raised, so observability can never fail a research run. Payloads pass through the
client's redaction mask like assistant traces do.
"""
from __future__ import annotations

import logging
from contextlib import contextmanager
from typing import Any, Iterator, Optional

log = logging.getLogger(__name__)


class _Span:
    def __init__(self, handle: Any = None) -> None:
        self._handle = handle

    def update(self, **fields: Any) -> None:
        if self._handle is None:
            return
        try:
            self._handle.update(**{key: value for key, value in fields.items() if value is not None})
        except Exception:
            log.warning('AutoQuant span update failed', exc_info=True)


def _client(store: Any) -> Any:
    if store is None:
        return None
    try:
        from quanterm.tracing.langfuse import Tracer
        from quanterm.tracing.settings import TracingSettings
        return Tracer(TracingSettings(store)).client()
    except Exception:
        log.warning('AutoQuant tracing unavailable', exc_info=True)
        return None


class RunTrace:
    def __init__(self, store: Any = None, *, client: Any = None) -> None:
        self._client = client if client is not None else _client(store)

    @property
    def enabled(self) -> bool:
        return self._client is not None

    @contextmanager
    def span(self, name: str, **fields: Any) -> Iterator[_Span]:
        """A span around the block; exceptions from the block propagate unchanged."""
        manager: Optional[Any] = None
        handle: Any = None
        if self._client is not None:
            try:
                manager = self._client.start_as_current_span(name=name, **{key: value for key, value in fields.items() if value is not None})
                handle = manager.__enter__()
            except Exception:
                log.warning('AutoQuant span %s could not start', name, exc_info=True)
                manager, handle = None, None
        try:
            yield _Span(handle)
        except BaseException as exc:
            if manager is not None:
                try:
                    manager.__exit__(type(exc), exc, exc.__traceback__)
                except Exception:
                    log.warning('AutoQuant span %s could not close', name, exc_info=True)
            raise
        else:
            if manager is not None:
                try:
                    manager.__exit__(None, None, None)
                except Exception:
                    log.warning('AutoQuant span %s could not close', name, exc_info=True)

    def flush(self) -> None:
        if self._client is None:
            return
        try:
            self._client.flush()
        except Exception:
            log.warning('AutoQuant trace flush failed', exc_info=True)
