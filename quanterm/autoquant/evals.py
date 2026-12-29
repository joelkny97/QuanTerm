"""Golden evaluations: does the workflow reach the *right verdict* on cases with known answers?

Run ``python -m quanterm.autoquant.evals`` (exit code 1 if any case fails). Offline and
deterministic: synthetic markets come from fixed seeds, no model is called (``model: off``),
artifacts go to a temporary folder.

Cases:
- ``mean_reverting_passes``   a strongly mean-reverting market → the run passes end to end;
- ``random_walk_rejected``    a random walk → rejected (no real signal survives the gates);
- ``bad_data_rejected_at_qc`` sparse sessions and impossible jumps → rejected at ``qc_gate``;
- ``raw_context_blocked``     a raw frame in a model request → blocked before the model runs;
- ``solver_bounds_enforced``  an out-of-bounds solver spec → rejected before it runs;
- ``no_autonomous_promotion`` skipping the ladder to ``live_eligible`` → refused;
- ``stale_history_refetched``  a stale, lagging pull → fetched again with the cache bypassed, then used;
- ``stale_history_rejected``   the same with no way to refetch → the data stage fails (never silently used);
- ``stale_history_allowed``    the same with ``allow_stale_data`` → used, and marked stale;
- ``knowledge_sync``           rules and mappings embed into the vector index idempotently; deleted entries are removed;
- ``knowledge_reaches_agents`` a model-using run sends retrieved rules and the request's mapping to its agents;
- ``mapping:<id>:<example>``   every example in knowledge.json maps to its instruction mapping;
- ``rule:<id>``                every rule's probe retrieves that rule for each agent it is written for.
Gate decisions are scored, not just the final output. The last two groups grow with knowledge.json.
"""
from __future__ import annotations

import asyncio
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional

import numpy as np
import pandas as pd

AS_OF = '2026-12-11T21:30:00+00:00'  # a Friday, after the New York close
SESSIONS = 1260  # ~5 years of sessions, matching the default history window


def synthetic_rows(kind: str, symbol: str, *, seed: int = 7, sessions: int = SESSIONS, end: str = AS_OF[:10]) -> List[Dict[str, Any]]:
    rng = np.random.default_rng(seed)
    days = pd.bdate_range(end=end, periods=sessions)
    noise = rng.normal(0, 0.012, sessions)
    if kind == 'mean_reverting':
        x = np.zeros(sessions)
        for t in range(1, sessions):
            x[t] = 0.85 * x[t - 1] + noise[t]
    elif kind in ('random_walk', 'bad_data'):
        x = np.cumsum(noise)
    else:
        raise ValueError(f'unknown synthetic market {kind}')
    close = 100 * np.exp(x)
    rows = [{'symbol': symbol, 'timestamp': d.date().isoformat(), 'open': c, 'high': c, 'low': c, 'close': c, 'volume': 1e6} for d, c in zip(days, close)]
    if kind == 'bad_data':
        rows = [row for i, row in enumerate(rows) if i % 3]  # a third of sessions missing
        for i in (100, 101, 300, 301, 500, 501):  # impossible round trips
            rows[i] = {**rows[i], 'close': rows[i]['close'] * (4 if i % 2 == 0 else 1)}
    return rows


def synthetic_fetch(markets: Mapping[str, str], *, seed: int = 7) -> Callable[[str, str, str], Dict[str, Any]]:
    def fetch(symbol: str, start: str, end: str) -> Dict[str, Any]:
        if symbol not in markets:
            raise ValueError(f'no synthetic market for {symbol}')
        rows = synthetic_rows(markets[symbol], symbol, seed=seed)
        return {'rows': [row for row in rows if start <= row['timestamp'] <= end]}
    return fetch


def run_synthetic(markets: Mapping[str, str], *, root: Path, store: Any = None, config: Optional[Dict[str, Any]] = None, seed: int = 7,
                  model_factory: Optional[Callable] = None, arm: Optional[Callable] = None, knowledge: Any = ...,
                  request: str = 'evaluate the synthetic market') -> Dict[str, Any]:
    from .config import validate_request
    from .pipeline import default_stages
    from .service import AutoQuantService
    request = validate_request({'request': request, 'universe': list(markets), 'as_of': AS_OF,
                                'config': {'model': 'off', **(config or {})}})
    service = AutoQuantService(default_stages(fetch=synthetic_fetch(markets, seed=seed), company=None, arm=arm), artifact_root=root,
                               model_factory=model_factory, notify=lambda record: None, knowledge=knowledge)
    return service.run({'request': request}, store=store)


def _verdict(record: Mapping[str, Any]) -> str:
    stopped = next((s['name'] for s in record['stages'] if s['status'] in ('failed', 'error')), None)
    return record['status'] + (f'@{stopped}' if stopped else '')


def run_evals() -> List[Dict[str, Any]]:
    from quanterm.agents import AgentRequest, AgentResult, BaseLLMProvider, BaseToolProvider, BaseWorkflow, LLMRequest, LLMResponse, WorkflowAgentService
    from quanterm.storage.research import ResearchStore
    from .context import ContextError, GuardedLLMProvider
    from .promote import CandidateStore
    from .solver import validate_spec
    results: List[Dict[str, Any]] = []

    def case(name: str, expected: str, actual: Callable[[], str]) -> None:
        try:
            got = actual()
        except Exception as exc:  # an eval that crashes is a failed eval
            got = f'crashed: {type(exc).__name__}: {exc}'
        results.append({'name': name, 'expected': expected, 'actual': got, 'passed': got == expected})

    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        case('mean_reverting_passes', 'passed', lambda: _verdict(run_synthetic({'MRV': 'mean_reverting'}, root=root / 'a')))
        case('random_walk_rejected', 'rejected', lambda: run_synthetic({'RWK': 'random_walk'}, root=root / 'b')['status'])
        case('bad_data_rejected_at_qc', 'rejected@qc_gate', lambda: _verdict(run_synthetic({'BAD': 'bad_data'}, root=root / 'c')))

        class Never(BaseLLMProvider):
            calls = 0

            async def complete(self, request: LLMRequest) -> LLMResponse:
                Never.calls += 1
                return LLMResponse(text='', model='never')

        class NoTools(BaseToolProvider):
            async def call(self, name, arguments, *, as_of):
                raise AssertionError

        class Leaky(BaseWorkflow):
            async def run(self, request, runtime):
                await runtime.complete(LLMRequest(instruction='summarize', context={'prices': pd.DataFrame({'close': [1.0, 2.0]})}))
                return AgentResult(summary='leaked')

        def blocked() -> str:
            host = WorkflowAgentService(model=GuardedLLMProvider(Never(), max_context_tokens=1000), tools=NoTools(), workflows={'leaky': Leaky()})
            try:
                asyncio.run(host.run(AgentRequest(workflow='leaky', prompt='p', as_of=datetime.now(timezone.utc))))
            except ContextError:
                return 'blocked' if Never.calls == 0 else 'blocked after a model call'
            return 'sent to the model'
        case('raw_context_blocked', 'blocked', blocked)

        def bounds() -> str:
            try:
                validate_spec({'variables': {'entry': {'values': [0.5, 9.0]}}}, max_evaluations=48)
            except ValueError:
                return 'rejected'
            return 'accepted'
        case('solver_bounds_enforced', 'rejected', bounds)

        def ladder() -> str:
            candidates = CandidateStore(ResearchStore(root / 'evals.sqlite3'))
            record = candidates.create('0' * 32, {'feature': 'x', 'weights': {}}, 'shadow')
            try:
                candidates.promote(record['id'], 'live_eligible', confirm=True, note='straight to live, please, no review')
            except ValueError:
                return 'refused'
            return 'promoted'
        case('no_autonomous_promotion', 'refused', ladder)
        _freshness_cases(case, root)
        _knowledge_cases(case, root)
    return results


def _stale_fetch(markets: Mapping[str, str], *, behind: int = 10) -> Callable[[str, str, str], Dict[str, Any]]:
    """What the history cache returns when the provider is down: old rows, flagged stale."""
    fresh = synthetic_fetch(markets)

    def fetch(symbol: str, start: str, end: str) -> Dict[str, Any]:
        return {'rows': fresh(symbol, start, end)['rows'][:-behind], 'stale': True, 'cached': True, 'source': 'synthetic'}
    return fetch


def _freshness_cases(case: Callable[[str, str, Callable[[], str]], None], root: Path) -> None:
    from dataclasses import asdict
    from uuid import uuid4
    from .artifacts import ArtifactStore
    from .config import AutoQuantConfig
    from .data import data_pull
    from .stages import StageContext
    markets = {'MRV': 'mean_reverting'}

    def pull(refetch: Optional[Callable], **config: Any):
        context = StageContext(request='freshness', universe=['MRV'], as_of=AS_OF, config={**asdict(AutoQuantConfig()), **config},
                               artifacts=ArtifactStore(uuid4().hex, root=root / 'fresh'))
        return data_pull(_stale_fetch(markets), refetch)(context)

    def refetched() -> str:
        outcome = pull(synthetic_fetch(markets))
        fresh = outcome.output['symbols'].get('MRV', {}).get('freshness', {})
        return 'refreshed' if outcome.status == 'passed' and fresh.get('refreshed') and not fresh.get('needs_refresh') else f'{outcome.status}: {outcome.summary}'
    case('stale_history_refetched', 'refreshed', refetched)
    case('stale_history_rejected', 'failed', lambda: pull(None).status)

    def allowed() -> str:
        outcome = pull(None, allow_stale_data=True)
        fresh = outcome.output['symbols'].get('MRV', {}).get('freshness', {})
        return 'used, marked stale' if outcome.status == 'passed' and fresh.get('stale') else f'{outcome.status}: {outcome.summary}'
    case('stale_history_allowed', 'used, marked stale', allowed)


class HashEmbedder:
    """A deterministic, offline embedder for evaluations: hashed bag of words."""
    model, dim = 'autoquant-eval-hash', 128

    def _vec(self, text: str) -> List[float]:
        import hashlib
        from .knowledge import _tokens
        vector = np.zeros(self.dim)
        for word in _tokens(text):
            vector[int(hashlib.md5(word.encode()).hexdigest(), 16) % self.dim] += 1.0
        return vector.tolist()

    def embed_documents(self, texts: List[str]) -> List[List[float]]:
        return [self._vec(text) for text in texts]

    def embed_query(self, text: str) -> List[float]:
        return self._vec(text)


def _knowledge_cases(case: Callable[[str, str, Callable[[], str]], None], root: Path) -> None:
    from types import SimpleNamespace
    from quanterm.agents import BaseLLMProvider, LLMRequest, LLMResponse
    from quanterm.storage.research import ResearchStore
    from .knowledge import KnowledgeBase, load, map_request
    data = load()
    llm = SimpleNamespace(embed_model=HashEmbedder.model, embed_dim=HashEmbedder.dim)

    def sync() -> str:
        store = ResearchStore(root / 'knowledge.sqlite3')
        first = KnowledgeBase(store, embedder=HashEmbedder(), llm_config=llm, data=data).sync()
        again = KnowledgeBase(store, embedder=HashEmbedder(), llm_config=llm, data=data).sync()
        fewer = {**data, 'rules': data['rules'][1:]}
        trimmed = KnowledgeBase(store, embedder=HashEmbedder(), llm_config=llm, data=fewer).sync()
        base = KnowledgeBase(store, embedder=HashEmbedder(), llm_config=llm, data=fewer)
        base.sync()  # explicit: evals check the vector path even where runs use keyword ranking
        found = base.retrieve(data['rules'][2]['probe'], stage=data['rules'][2]['stages'][0], k=3)
        vector = 'vector retrieval ok' if base.mode == 'vector' and any(item['source'] == f"rule:{data['rules'][2]['id']}" for item in found) else f'vector retrieval missed ({base.mode})'
        return f"{first['written'] == first['documents']}, {again['written']} rewritten, {trimmed['removed']} removed, {vector}"
    case('knowledge_sync', 'True, 0 rewritten, 1 removed, vector retrieval ok', sync)

    def reaches() -> str:
        seen: List[Dict[str, Any]] = []

        class Recorder(BaseLLMProvider):
            async def complete(self, request: LLMRequest) -> LLMResponse:
                seen.append(dict(request.context))
                return LLMResponse(text='{}', model='recorder')  # invalid on purpose: every agent falls back after its call
        record = run_synthetic({'MRV': 'mean_reverting'}, root=root / 'k', config={'model': 'auto', 'max_model_calls': 4},
                               model_factory=lambda config: Recorder(), knowledge=lambda store: KnowledgeBase(None, data=data),
                               request='mean reversion in a synthetic market')
        with_refs = [ctx for ctx in seen if ctx.get('references')]
        styled = [ctx for ctx in seen if (ctx.get('guidance') or {}).get('style') == 'mean_reversion']
        logged = [entry for entry in record['agents'] if entry.get('references')]
        if not seen:
            return 'no model call'
        ok = len(with_refs) == len(seen) and styled and logged and record['knowledge'].get('mapping') == 'mean_reversion'
        return 'references and guidance sent' if ok else f'{len(with_refs)}/{len(seen)} with references, {len(styled)} with guidance, mapping {record["knowledge"].get("mapping")}'
    case('knowledge_reaches_agents', 'references and guidance sent', reaches)

    for mapping in data['mappings']:
        for example in mapping['examples']:
            case(f"mapping:{mapping['id']}:{example}", mapping['id'], lambda text=example: (map_request(text, data) or {}).get('id', 'no match'))
    base = KnowledgeBase(None, data=data)
    for rule in data['rules']:
        def probe(rule=rule) -> str:
            missed = [stage for stage in rule['stages'] if f"rule:{rule['id']}" not in {item['source'] for item in base.retrieve(rule['probe'], stage=stage, k=3)}]
            return 'retrieved' if not missed else f"missed for {', '.join(missed)}"
        case(f"rule:{rule['id']}", 'retrieved', probe)


def main() -> int:
    results = run_evals()
    width = max(len(r['name']) for r in results)
    for r in results:
        print(f"{'PASS' if r['passed'] else 'FAIL'}  {r['name']:<{width}}  expected {r['expected']!r}, got {r['actual']!r}")
    failed = sum(not r['passed'] for r in results)
    print(f"\n{len(results) - failed}/{len(results)} evaluations passed")
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
