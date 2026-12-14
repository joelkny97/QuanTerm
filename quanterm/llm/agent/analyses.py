"""Single questions in the background, polled by id (``/v1/llm/analyze`` and ``/v1/llm/analyses/<id>``).

Conversations (``runner.py``) are what the assistant page uses; this keeps the one-shot API for scripts and other
clients. Progress lives in memory (newest 100 per API process) and each run acts as the user who asked.
"""
from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional
from uuid import uuid4

from quanterm.auth.context import carry, owner

from .runner import validate

KEPT = ('variant', 'intent', 'symbol', 'symbols', 'window', 'trace', 'plan', 'notes', 'issues', 'facts', 'sources', 'errors', 'guard', 'tool_calls',
        'trace_id', 'turn_id', 'cited', 'ledger', 'specialists')


class Analyses:
    def __init__(self, analyst: Callable[..., Any], *, workers: int = 2, choose: Optional[Callable[[str], str]] = None) -> None:
        """``analyst(variant)`` returns the implementation for a variant; ``choose(task_id)`` assigns one (A/B mode)."""
        self._analyst, self._choose = analyst, choose
        self.tasks: Dict[str, Dict[str, Any]] = {}
        self._lock = threading.Lock()
        self._pool = ThreadPoolExecutor(max_workers=workers)

    def submit(self, question: str, *, symbol: Optional[str] = None, mode: Optional[str] = None, refs: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
        question, symbol, mode, clean = validate(question, symbol=symbol, mode=mode, refs=refs)
        task = {'id': uuid4().hex, 'status': 'running', 'question': question, 'created_at': datetime.now(timezone.utc).isoformat(), 'finished_at': None,
                'intent': None, 'mode': mode, 'symbol': symbol, 'symbols': [], 'trace': [], 'plan': [], 'notes': [], 'answer': None, 'issues': [], 'facts': {},
                'sources': [], 'refs': [], 'errors': {}, 'guard': {}, 'tool_calls': [], 'error': None, 'owner_id': owner()}
        with self._lock:
            self.tasks[task['id']] = task
            for old in sorted(self.tasks.values(), key=lambda item: item['created_at'])[:-100]:
                self.tasks.pop(old['id'], None)
        task['variant'] = self._choose(task['id']) if self._choose else 'orchestrated'
        self._pool.submit(carry(self._run), task, question, symbol, mode, clean)
        return self.view(task)

    def _run(self, task: Dict[str, Any], question: str, symbol: Optional[str], mode: Optional[str], refs: List[Dict[str, Any]]) -> None:
        def update(state: Dict[str, Any]) -> None:
            for key in KEPT:
                if key in state:
                    task[key] = state[key]
            if state.get('trace') and state['trace'][-1]['node'] == 'finalize':
                task['answer'] = state.get('answer')  # only the finalized answer is ever shown
            task['refs'] = [{'kind': ref['kind'], 'id': ref['id'], 'title': ref['title']} for ref in state.get('refs') or []]
        try:
            import inspect
            agent = self._analyst(task['variant']) if inspect.signature(self._analyst).parameters else self._analyst()
            update(agent.run(question, symbol=symbol, mode=mode, refs=refs, on_update=update))
            task['status'] = 'succeeded'
        except Exception as exc:
            task['status'], task['error'] = 'failed', f'{type(exc).__name__}: {exc}'[:500]
        task['finished_at'] = datetime.now(timezone.utc).isoformat()

    def view(self, task: Dict[str, Any]) -> Dict[str, Any]:
        return {**{k: v for k, v in task.items() if k != 'owner_id'}, 'plan': [{'title': step['title'], 'facts': step['facts']} for step in task.get('plan') or []]}

    def get(self, key: str) -> Dict[str, Any]:
        task = self.tasks[key]
        if task.get('owner_id') != owner():
            raise KeyError(key)
        return self.view(task)
