"""Context filtering: nothing large or raw ever reaches a model.

``ContextBroker.build`` turns a stage's output into a typed, JSON-only, token-bounded context:
- frames, series and arrays are stored as artifacts and replaced by their handle summary
  (schema, shape, statistics) plus a small deterministic sample;
- long strings and lists are truncated and every reduction is recorded in ``dropped``;
- long reference material comes in through an injected retriever, top-k only;
- if the result still exceeds the budget after every reduction, it raises — it never
  sends the overflow (fail closed).

``GuardedLLMProvider`` wraps any ``quanterm.agents.BaseLLMProvider`` so that *every*
model call made through ``WorkflowAgentService`` is checked before it leaves the process:
a context containing raw data, non-JSON values, or more than the token budget raises
``ContextError`` without calling the model. Phase 3 hands this wrapped provider to the host.

Token counts use a conservative ~4 characters per token estimate (the repo has no
tokenizer dependency); pass ``counter=`` to use a model's real tokenizer.
"""
from __future__ import annotations

import json
import math
from copy import deepcopy
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple
from uuid import uuid4

import numpy as np
import pandas as pd

from quanterm.agents.base import BaseLLMProvider
from quanterm.agents.contracts import LLMRequest, LLMResponse

from .artifacts import ArtifactHandle, ArtifactStore, json_safe

Counter = Callable[[str], int]
Retriever = Callable[[str, int], Sequence[Mapping[str, Any]]]
RAW_TYPES = (pd.DataFrame, pd.Series, np.ndarray, bytes, bytearray, memoryview)
MIN_STRING_CHARS = 120
MIN_LIST_ITEMS = 2
MIN_STAT_COLUMNS = 3


class ContextError(ValueError):
    """A model context held raw data or exceeded its token budget; nothing was sent."""


def estimate_tokens(text: str) -> int:
    """Conservative token estimate (~4 characters per token for English and JSON)."""
    return math.ceil(len(text) / 4)


def dumps(context: Any) -> str:
    return json.dumps(context, separators=(',', ':'), sort_keys=True, ensure_ascii=False, allow_nan=False)


def assert_safe(value: Any, path: str = 'context') -> None:
    """Raise ContextError unless ``value`` is plain JSON (str keys, finite numbers) with no raw data."""
    if isinstance(value, RAW_TYPES):
        raise ContextError(f'{path} holds raw {type(value).__name__} data; store it as an artifact and pass its summary')
    if isinstance(value, ArtifactHandle):
        raise ContextError(f'{path} holds an artifact handle; pass handle.summary() instead')
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise ContextError(f'{path} has a non-string key {key!r}')
            assert_safe(item, f'{path}.{key}')
        return
    if isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            assert_safe(item, f'{path}[{index}]')
        return
    if isinstance(value, float) and not math.isfinite(value):
        raise ContextError(f'{path} is not a finite number')
    if value is None or isinstance(value, (str, bool, int, float)):
        return
    raise ContextError(f'{path} holds {type(value).__name__}, which is not plain JSON')


@dataclass(frozen=True)
class BuiltContext:
    context: Dict[str, Any]
    tokens: int
    budget: int
    dropped: Tuple[str, ...]
    artifacts: Tuple[str, ...]

    def request(self, instruction: str, *, max_output_tokens: int = 2048) -> LLMRequest:
        return LLMRequest(instruction=instruction, context=self.context, max_output_tokens=max_output_tokens)


class ContextBroker:
    def __init__(self, *, budget_tokens: int, artifacts: Optional[ArtifactStore] = None, counter: Counter = estimate_tokens,
                 max_string_chars: int = 2000, max_list_items: int = 20, sample_rows: int = 5,
                 retriever: Optional[Retriever] = None, top_k: int = 4) -> None:
        if type(budget_tokens) is not int or budget_tokens <= 0:
            raise ValueError('budget_tokens must be a positive integer')
        self.budget = budget_tokens
        self.artifacts = artifacts
        self.counter = counter
        self.max_string_chars = max(max_string_chars, MIN_STRING_CHARS)
        self.max_list_items = max(max_list_items, MIN_LIST_ITEMS)
        self.sample_rows = sample_rows
        self.retriever = retriever
        self.top_k = top_k

    # Normalization ---------------------------------------------------------------------------
    def _summarize(self, handle: ArtifactHandle) -> Dict[str, Any]:
        summary = handle.summary()
        if self.artifacts is not None and self.sample_rows > 0 and handle.run_id == self.artifacts.run_id:
            sample = self.artifacts.sample(handle, self.sample_rows)
            if sample is not None:
                summary['sample'] = sample
        return summary

    def _normalize(self, value: Any, notes: Dict[str, int], stored: List[str], path: str) -> Any:
        if isinstance(value, ArtifactHandle):
            return self._summarize(value)
        if isinstance(value, RAW_TYPES):
            if self.artifacts is None:
                raise ContextError(f'{path} holds raw {type(value).__name__} data and no artifact store is available to hold it')
            handle = self.artifacts.put(value, f'ctx-{uuid4().hex[:12]}')
            stored.append(handle.id)
            notes['raw values stored as artifacts'] = notes.get('raw values stored as artifacts', 0) + 1
            return self._summarize(handle)
        if isinstance(value, Mapping):
            return {str(key): self._normalize(item, notes, stored, f'{path}.{key}') for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            items = [self._normalize(item, notes, stored, f'{path}[{index}]') for index, item in enumerate(value[:self.max_list_items])]
            if len(value) > self.max_list_items:
                notes['lists truncated'] = notes.get('lists truncated', 0) + 1
                items.append(f'… {len(value) - self.max_list_items} more items omitted')
            return items
        if isinstance(value, str):
            if len(value) > self.max_string_chars:
                notes['strings truncated'] = notes.get('strings truncated', 0) + 1
                return value[:self.max_string_chars] + f'… [{len(value) - self.max_string_chars} characters omitted]'
            return value
        safe = json_safe(value)
        if safe is None or isinstance(safe, (bool, int, float)) or (isinstance(safe, str) and not isinstance(value, str) and hasattr(value, 'isoformat')):
            return safe
        raise ContextError(f'{path} holds {type(value).__name__}, which cannot be passed to a model')

    # Reductions applied in order until the context fits --------------------------------------
    @staticmethod
    def _walk(value: Any, visit: Callable[[Any], Any]) -> Any:
        value = visit(value)
        if isinstance(value, dict):
            return {key: ContextBroker._walk(item, visit) for key, item in value.items()}
        if isinstance(value, list):
            return [ContextBroker._walk(item, visit) for item in value]
        return value

    def _reductions(self) -> List[Tuple[str, Callable[[Any], Any]]]:
        steps: List[Tuple[str, Callable[[Any], Any]]] = []

        def no_samples(node: Any) -> Any:
            return {k: v for k, v in node.items() if k != 'sample'} if isinstance(node, dict) and 'artifact' in node else node
        steps.append(('artifact samples removed', no_samples))

        def trim_stats(columns: int) -> Callable[[Any], Any]:
            def visit(node: Any) -> Any:
                if isinstance(node, dict) and 'artifact' in node and isinstance(node.get('stats'), dict) and isinstance(node['stats'].get('columns'), dict):
                    stats = dict(node['stats'])
                    names = list(stats['columns'])
                    if len(names) > columns:
                        stats['columns'] = {name: stats['columns'][name] for name in names[:columns]}
                        stats['columns_truncated'] = stats.get('columns_truncated', 0) + len(names) - columns
                    return {**node, 'stats': stats, 'schema': dict(list(node['schema'].items())[:columns])}
                return node
            return visit
        columns = 16
        while columns >= MIN_STAT_COLUMNS:
            steps.append((f'artifact statistics trimmed to {columns} columns', trim_stats(columns)))
            columns //= 2

        def cap_strings(limit: int) -> Callable[[Any], Any]:
            return lambda node: node[:limit] + '…' if isinstance(node, str) and len(node) > limit else node
        limit = self.max_string_chars // 2
        while limit >= MIN_STRING_CHARS:
            steps.append((f'strings truncated to {limit} characters', cap_strings(limit)))
            limit //= 2

        def cap_lists(size: int) -> Callable[[Any], Any]:
            return lambda node: node[:size] + [f'… {len(node) - size} more items omitted'] if isinstance(node, list) and len(node) > size + 1 else node
        size = self.max_list_items // 2
        while size >= MIN_LIST_ITEMS:
            steps.append((f'lists truncated to {size} items', cap_lists(size)))
            size //= 2
        return steps

    def _tokens(self, context: Any) -> int:
        return self.counter(dumps(context))

    def build(self, payload: Mapping[str, Any], *, query: Optional[str] = None, reserve_tokens: int = 0) -> BuiltContext:
        """A context within ``budget - reserve_tokens`` (reserve room for the instruction), or ContextError."""
        if not isinstance(payload, Mapping):
            raise ContextError('a model context must be an object')
        budget = self.budget - reserve_tokens
        if budget <= 0:
            raise ContextError('the instruction alone uses the whole context budget')
        notes: Dict[str, int] = {}
        stored: List[str] = []
        context = self._normalize(payload, notes, stored, 'context')
        if query and self.retriever is not None:
            if 'references' in context:
                raise ContextError('"references" is reserved for retrieved snippets')
            found = list(self.retriever(query, self.top_k))[:self.top_k]
            context['references'] = [{'text': self._normalize(str(item.get('text', '')), notes, stored, 'references'),
                                      'source': str(item.get('source', ''))[:200]} for item in found]
        assert_safe(context)
        dropped = [f'{name} ({count})' for name, count in notes.items()]
        tokens = self._tokens(context)
        for label, visit in self._reductions():
            if tokens <= budget:
                break
            reduced = self._walk(deepcopy(context), visit)
            if reduced != context:
                context, tokens = reduced, self._tokens(reduced)
                dropped.append(label)
        if tokens > budget and isinstance(context.get('references'), list) and context['references']:
            context = {key: value for key, value in context.items() if key != 'references'}
            tokens = self._tokens(context)
            dropped.append('references removed')
        if tokens > budget:
            raise ContextError(f'context needs about {tokens} tokens after every reduction; the budget is {budget}. Narrow the stage output.')
        return BuiltContext(context=context, tokens=tokens, budget=budget, dropped=tuple(dropped), artifacts=tuple(stored))


def check_request(request: LLMRequest, *, max_context_tokens: int, counter: Counter = estimate_tokens) -> int:
    """Raise ContextError unless the request is plain JSON within budget; returns its token estimate."""
    assert_safe(dict(request.context))
    tokens = counter(request.instruction) + counter(dumps(dict(request.context)))
    if tokens > max_context_tokens:
        raise ContextError(f'model request needs about {tokens} tokens; the context budget is {max_context_tokens}')
    return tokens


class GuardedLLMProvider(BaseLLMProvider):
    """The single choke point: every model request is checked before the wrapped provider sees it."""

    def __init__(self, inner: BaseLLMProvider, *, max_context_tokens: int, counter: Counter = estimate_tokens) -> None:
        if type(max_context_tokens) is not int or max_context_tokens <= 0:
            raise ValueError('max_context_tokens must be a positive integer')
        self.inner = inner
        self.max_context_tokens = max_context_tokens
        self.counter = counter

    async def complete(self, request: LLMRequest) -> LLMResponse:
        check_request(request, max_context_tokens=self.max_context_tokens, counter=self.counter)
        return await self.inner.complete(request)
