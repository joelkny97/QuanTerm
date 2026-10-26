"""Conversation turns over Server-Sent Events.

A turn runs on a background thread (as the asking user) and pushes events onto a queue; the HTTP response reads the
queue and writes SSE, with a heartbeat while a slow local model is thinking. Closing the browser does not stop the
turn: it finishes and is saved, and the conversation shows it on reload.

Events: ``turn`` (ids), ``step`` (one per trace entry), ``plan`` (the specialists and analysis steps), ``facts`` (how
many were numbered), ``interrupt`` (the turn is waiting for an answer, e.g. a ticker), ``final`` (the finished turn)
and ``error``. The answer is only ever sent in ``final``, after it has been verified.
"""
from __future__ import annotations

import json
import queue
import re
import threading
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

from quanterm.auth.context import carry
from quanterm.core.instruments import validate_symbol

from .. import references
from .memory import Threads, prune
from .router import INTENTS

HEARTBEAT_SECONDS = 15
MAX_QUESTION = 2000
_DONE = object()


def validate(question: Any, *, symbol: Any = None, mode: Any = None, refs: Any = None) -> Tuple[str, Optional[str], Optional[str], List[Dict[str, Any]]]:
    question = str(question or '').strip()
    if not 2 <= len(question) <= MAX_QUESTION:
        raise ValueError(f'ask a question of 2–{MAX_QUESTION} characters')
    if mode is not None and mode not in INTENTS:
        raise ValueError(f'mode must be one of {", ".join(INTENTS)}')
    if not isinstance(refs or [], list) or len(refs or []) > 3:
        raise ValueError('refs must be a list of at most 3 references')
    clean = []
    for ref in refs or []:
        if not isinstance(ref, dict) or not re.fullmatch(r'[a-f0-9]{32}', str(ref.get('id', ''))) or ref.get('kind') not in (None, *references.KINDS):
            raise ValueError('refs are {kind, id} with a 32-character hex id')
        clean.append({'kind': ref.get('kind'), 'id': ref['id']})
    return question, (validate_symbol(symbol) if symbol else None), mode or None, clean


def sse(kind: str, payload: Any) -> str:
    return f'event: {kind}\ndata: {json.dumps(payload, default=str)}\n\n'


class ThreadRunner:
    """Runs and saves conversation turns; one turn at a time per thread (per API process)."""

    def __init__(self, orchestrator: Callable[..., Any], store: Any, choose: Optional[Callable[[str], str]] = None) -> None:
        """``orchestrator(variant)`` returns the implementation for a variant; ``choose(thread_id)`` assigns one (A/B mode)."""
        self._factory, self._choose = orchestrator, choose
        self.store = store
        self.threads = Threads(store)
        self._busy: set = set()
        self._lock = threading.Lock()

    def busy(self, thread_id: str) -> bool:
        return thread_id in self._busy

    def message(self, thread_id: str, question: str, *, symbol: Optional[str] = None, mode: Optional[str] = None,
                refs: Optional[List[Dict[str, Any]]] = None) -> Iterator[Tuple[str, Any]]:
        self.threads.get(thread_id)  # owner check before anything runs
        agent = self._agent(thread_id)
        return self._run(thread_id, lambda _: agent.turn(question, symbol=symbol, mode=mode, refs=refs, thread_id=thread_id))

    def resume(self, thread_id: str, value: Any) -> Iterator[Tuple[str, Any]]:
        self.threads.get(thread_id)
        agent = self._agent(thread_id)
        if not agent.pending(thread_id):
            raise ValueError('this conversation is not waiting for an answer')
        return self._run(thread_id, lambda _: agent.resume(thread_id, value))

    def _agent(self, thread_id: str) -> Any:
        return self._orchestrator(self.threads.variant(thread_id, self._choose))

    def _orchestrator(self, variant: str = 'orchestrated') -> Any:
        import inspect
        return self._factory(variant) if inspect.signature(self._factory).parameters else self._factory()  # factories without variants: tests

    def pending(self, thread_id: str) -> Optional[Dict[str, Any]]:
        return self._agent(thread_id).pending(thread_id)

    def _run(self, thread_id: str, start: Callable[[Any], Iterator[Tuple[str, Any]]]) -> Iterator[Tuple[str, Any]]:
        with self._lock:
            if thread_id in self._busy:
                raise RuntimeError('this conversation is still answering; wait for it to finish')
            self._busy.add(thread_id)
        events: 'queue.Queue[Any]' = queue.Queue()

        def work() -> None:
            sent_steps, announced, numbered, last = 0, False, False, None
            try:
                for kind, payload in start(self._orchestrator()):
                    if kind == 'interrupt':
                        self.threads.save_turn(thread_id, {**(last or {}), 'interrupt': payload}, 'waiting')
                        events.put(('interrupt', payload))
                        continue
                    last = payload
                    if kind == 'update':
                        if sent_steps == 0 and payload.get('turn_id'):
                            events.put(('turn', {'thread_id': thread_id, 'turn_id': payload['turn_id']}))
                        for step in (payload.get('trace') or [])[sent_steps:]:
                            events.put(('step', step))
                        sent_steps = len(payload.get('trace') or [])
                        if not announced and (payload.get('specialists') or payload.get('plan')):
                            announced = True
                            events.put(('plan', {'specialists': payload.get('specialists') or [], 'steps': payload.get('plan') or []}))
                        if not numbered and payload.get('ledger'):
                            numbered = True
                            events.put(('facts', {'count': len(payload['ledger'])}))
                    elif kind == 'done' and not (payload.get('interrupt')):
                        finished = (payload.get('trace') or [{}])[-1].get('node') == 'finalize'
                        if finished:
                            self.threads.save_turn(thread_id, payload, 'succeeded')
                            prune(self.store, thread_id)
                            events.put(('final', payload))
            except Exception as exc:
                if last and last.get('turn_id'):
                    self.threads.save_turn(thread_id, {**last, 'error': f'{type(exc).__name__}: {exc}'[:500]}, 'failed')
                events.put(('error', {'error': f'{type(exc).__name__}: {exc}'[:500]}))
            finally:
                with self._lock:
                    self._busy.discard(thread_id)
                events.put(_DONE)

        threading.Thread(target=carry(work), daemon=True, name=f'assistant-{thread_id[:8]}').start()

        def drain() -> Iterator[Tuple[str, Any]]:
            while True:
                try:
                    item = events.get(timeout=HEARTBEAT_SECONDS)
                except queue.Empty:
                    yield 'heartbeat', None
                    continue
                if item is _DONE:
                    return
                yield item
        return drain()
