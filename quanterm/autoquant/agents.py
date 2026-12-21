"""AutoQuant's agents and the gateway that runs them inside the guarded agent host.

Agents only make *choices from allowlists* or write *prose*; they never produce numbers that
drive decisions. Each is a ``quanterm.agents.BaseWorkflow`` run by ``WorkflowAgentService``,
so every call is bounded by ``RunLimits`` and every model request passes ``GuardedLLMProvider``
(no raw data, within the token budget). Contexts are built by ``ContextBroker``.

- ``feature_scout``  narrows the factor palette to the presets worth testing (fewer trials);
- ``hypothesis``     picks one hypothesis candidate by id;
- ``solver_author``  picks objective / method / weighting from the solver's allowlists;
- ``explainer``      writes the run summary; any number not present in its evidence voids it.

Every agent has a deterministic fallback, used when no model is configured, the run's model
budget is spent, the model fails, or its reply does not validate. The gateway records what
happened for each agent in the run record. ``agno`` is not a dependency: an agno-backed agent
would implement the same ``Agent`` interface here and nothing outside this module would change.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from datetime import datetime
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence

from quanterm.agents import AgentLimitError, AgentRequest, AgentResult, BaseLLMProvider, BaseWorkflow, LLMRequest, LLMResponse, RunLimits, ToolAccessError, WorkflowAgentService
from quanterm.agents.base import BaseToolProvider

from .context import ContextBroker, ContextError, GuardedLLMProvider, estimate_tokens
from .tools import AutoQuantToolProvider

log = logging.getLogger(__name__)
_NUMBER = re.compile(r'(?<![A-Za-z_])[-+]?\d+(?:[.,]\d+)?%?')


def extract_json(text: str) -> Dict[str, Any]:
    start, end = text.find('{'), text.rfind('}')
    if start < 0 or end <= start:
        raise ValueError('reply has no JSON object')
    found = json.loads(text[start:end + 1])
    if not isinstance(found, dict):
        raise ValueError('reply JSON is not an object')
    return found


def _rationale(data: Mapping[str, Any]) -> str:
    return str(data.get('rationale') or '').strip()[:500]


class Agent(BaseWorkflow):
    name = 'agent'
    allowed_tools: tuple = ()
    instruction = ''

    def parse(self, text: str, payload: Mapping[str, Any]) -> Dict[str, Any]:
        raise NotImplementedError

    async def gather(self, runtime: Any, payload: Mapping[str, Any]) -> Dict[str, Any]:
        """Extra evidence fetched through allowlisted tools (counted against the tool budget)."""
        return {}

    async def run(self, request: AgentRequest, runtime: Any) -> AgentResult:
        context = dict(request.inputs['context'])
        extra = await self.gather(runtime, request.inputs['payload'])
        if extra:
            context['tools'] = extra
        reply = await runtime.complete(LLMRequest(instruction=self.instruction, context=context, max_output_tokens=int(request.inputs['max_output_tokens'])))
        return AgentResult(summary=self.name, data={**self.parse(reply.text, {**request.inputs['payload'], '_evidence': context}), 'model': reply.model})


class FeatureScout(Agent):
    name = 'feature_scout'
    instruction = ('You choose which candidate quant features are worth testing for the research request. '
                   'Reply with JSON only: {"presets": ["<name>", ...], "rationale": "<one sentence>"}. '
                   'Use only names from "palette"; choose between 3 and all of them.')

    def parse(self, text, payload):
        data = extract_json(text)
        allowed = [item['name'] for item in payload['palette']]
        names = [name for name in data.get('presets') or [] if name in allowed]
        if len(set(names)) < min(3, len(allowed)) or len(names) != len(data.get('presets') or []):
            raise ValueError('presets must be at least 3 names from the palette')
        return {'presets': list(dict.fromkeys(names)), 'rationale': _rationale(data)}


class HypothesisChooser(Agent):
    name = 'hypothesis'
    instruction = ('You choose the hypothesis to test for the research request from "candidates" (in-sample evidence is given). '
                   'Prefer economic sense and style fit over the largest number. '
                   'Reply with JSON only: {"choice": "<candidate id>", "rationale": "<one or two sentences>"}.')

    def parse(self, text, payload):
        data = extract_json(text)
        if data.get('choice') not in {item['id'] for item in payload['candidates']}:
            raise ValueError('choice must be one of the candidate ids')
        return {'choice': data['choice'], 'rationale': _rationale(data) or 'chosen by the model'}


class SolverAuthor(Agent):
    name = 'solver_author'
    instruction = ('You configure a parameter search for a trading-rule backtest. Pick from the allowed values only. '
                   'Reply with JSON only: {"objective": "...", "method": "...", "weighting": "...", "rationale": "<one sentence>"}.')

    def parse(self, text, payload):
        data = extract_json(text)
        choice = {key: data.get(key) for key in ('objective', 'method', 'weighting')}
        for key, allowed in payload['allowed'].items():
            if choice[key] not in allowed:
                raise ValueError(f'{key} must be one of {", ".join(allowed)}')
        return {**choice, 'rationale': _rationale(data)}


class Explainer(Agent):
    name = 'explainer'
    allowed_tools = ('stage_output',)
    instruction = ('Summarize this automated research run for a portfolio manager in at most 6 sentences of plain text: '
                   'the idea, what the evidence showed, the main risks. Use only numbers that appear in the evidence; '
                   'do not invent or round numbers. No JSON, no headings.')

    async def gather(self, runtime, payload):
        try:
            result = await runtime.call_tool('stage_output', {'stage': 'backtest_gate'})
        except (ValueError, ToolAccessError, AgentLimitError):
            return {}
        return {'backtest_gate': dict(result.data)}

    def parse(self, text, payload):
        prose = ' '.join(text.split())[:1500]
        if len(prose) < 20:
            raise ValueError('summary too short')
        evidence = json.dumps(payload['_evidence'])
        known = {token.rstrip('%').replace(',', '') for token in _NUMBER.findall(evidence)}
        unsupported = [token for token in _NUMBER.findall(prose) if token.rstrip('%').replace(',', '').lstrip('+') not in known
                       and token.rstrip('%').replace(',', '').lstrip('+').lstrip('-') not in known]
        if unsupported:
            raise ValueError(f'summary uses numbers not in the evidence: {", ".join(unsupported[:5])}')
        return {'text': prose}


class _Counting(BaseLLMProvider):
    def __init__(self, inner: BaseLLMProvider) -> None:
        self.inner, self.calls = inner, 0

    async def complete(self, request: LLMRequest) -> LLMResponse:
        self.calls += 1
        return await self.inner.complete(request)


class _CountingTools(BaseToolProvider):
    def __init__(self, inner: BaseToolProvider) -> None:
        self.inner, self.calls = inner, 0

    async def call(self, name, arguments, *, as_of):
        self.calls += 1
        return await self.inner.call(name, arguments, as_of=as_of)


class AgentGateway:
    """Runs agents for one AutoQuant run under one budget; the model is resolved lazily on first use."""

    def __init__(self, context: Any, *, model_factory: Callable[[Mapping[str, Any]], Optional[BaseLLMProvider]]) -> None:
        self.context = context
        self.config = context.config
        self._factory = model_factory
        self._model: Any = ...  # unresolved
        self._why_none = 'no model configured (or model: off); deterministic rule used'
        self.used = {'model_calls': 0, 'tool_calls': 0}
        self.log: List[Dict[str, Any]] = []
        self.knowledge = getattr(context, 'knowledge', None)
        self.mapping: Optional[Dict[str, Any]] = None
        if self.knowledge is not None:
            from .knowledge import map_request
            self.mapping = map_request(context.request, self.knowledge.data)

    def knowledge_summary(self) -> Dict[str, Any]:
        """For the run record: the mapping the request matched, which of its families the run did not enable, and retrieval mode."""
        if self.knowledge is None:
            return {}
        from .knowledge import fingerprint
        enabled = set(self.config.get('feature_universes') or ())
        mapping = self.mapping
        return {'fingerprint': fingerprint(self.knowledge.docs), 'documents': len(self.knowledge.docs), 'mode': self.knowledge.mode,
                'reason': self.knowledge.reason, 'mapping': mapping['id'] if mapping else None,
                'suggested_families': list(mapping['families']) if mapping else [],
                'missing_families': [family for family in (mapping['families'] if mapping else []) if family not in enabled]}

    @property
    def model(self) -> Optional[BaseLLMProvider]:
        if self._model is ...:
            try:
                self._model = self._factory(self.config)
            except Exception:
                log.warning('AutoQuant model factory failed', exc_info=True)
                self._model = None
        return self._model

    def note(self, agent: str, message: str, **fields: Any) -> None:
        self.log.append({'agent': agent, 'used_model': False, 'note': message[:300], **fields})

    def _run(self, agent: Agent, payload: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
        if self.model is None:
            self.note(agent.name, self._why_none)
            return None
        remaining = int(self.config['max_model_calls']) - self.used['model_calls']
        if remaining <= 0:
            self.note(agent.name, 'run model budget spent; deterministic rule used')
            return None
        budget = int(self.config['max_context_tokens'])
        retriever, query, extra = None, None, {}
        if self.knowledge is not None:
            from .knowledge import guidance
            self.knowledge.ensure()  # sync the vector index once per run, only when a model will actually read the result
            retriever = lambda text, k: self.knowledge.retrieve(text, stage=agent.name, k=k)  # noqa: E731
            query = f'{self.context.request} {agent.name.replace("_", " ")}'
            hint = guidance(self.mapping, [item['name'] for item in payload['palette']] if 'palette' in payload else None)
            extra = {'guidance': hint} if hint else {}
        try:
            built = ContextBroker(budget_tokens=budget, artifacts=self.context.artifacts, sample_rows=0, max_list_items=12, max_string_chars=600,
                                  retriever=retriever, top_k=3) \
                .build({'request': self.context.request, **payload, **extra}, query=query, reserve_tokens=estimate_tokens(agent.instruction) + 64)
        except ContextError as exc:
            self.note(agent.name, f'context could not be filtered within budget: {exc}')
            return None
        model = _Counting(GuardedLLMProvider(self.model, max_context_tokens=budget))
        tools = _CountingTools(AutoQuantToolProvider(self.context, budget_tokens=max(256, budget // 4)))
        limits = RunLimits(max_model_calls=remaining, max_tool_calls=max(1, int(self.config['max_tool_calls']) - self.used['tool_calls']),
                           max_output_tokens=int(self.config['max_output_tokens']), timeout_seconds=float(self.config['model_timeout_seconds']))
        host = WorkflowAgentService(model=model, tools=tools, workflows={agent.name: agent}, allowed_tools={agent.name: agent.allowed_tools}, limits=limits)
        request = AgentRequest(workflow=agent.name, prompt=self.context.request, as_of=datetime.fromisoformat(self.context.as_of),
                               inputs={'context': built.context, 'payload': payload, 'max_output_tokens': int(self.config['max_output_tokens'])})
        entry = {'agent': agent.name, 'context_tokens': built.tokens, 'dropped': list(built.dropped),
                 'references': [item['source'] for item in built.context.get('references') or []]}
        try:
            result = asyncio.run(host.run(request))
        except (ValueError, AgentLimitError, ToolAccessError, asyncio.TimeoutError) as exc:  # bad reply, budget, policy: keep the model
            self.log.append({**entry, 'used_model': False, 'model_calls': model.calls, 'note': f'fallback: {type(exc).__name__}: {str(exc)[:200]}'})
            return None
        except Exception as exc:  # the model itself is unreachable or failing: stop asking it this run
            self._model = None
            self._why_none = f'model unavailable earlier in this run ({type(exc).__name__}); deterministic rule used'
            self.log.append({**entry, 'used_model': False, 'model_calls': model.calls, 'note': f'model unavailable ({type(exc).__name__}); deterministic rules for the rest of the run'})
            return None
        finally:
            self.used['model_calls'] += model.calls
            self.used['tool_calls'] += tools.calls
        data = dict(result.data)
        self.log.append({**entry, 'used_model': True, 'model': data.pop('model', None), 'model_calls': model.calls, 'tool_calls': tools.calls,
                         'note': data.get('rationale', '')[:300] if isinstance(data.get('rationale'), str) else ''})
        return data

    # The four decisions -------------------------------------------------------------------------
    def choose_features(self, palette: Sequence[Dict[str, Any]], context: Any) -> List[Dict[str, Any]]:
        if len(palette) <= 3:
            return list(palette)
        payload = {'palette': [{'name': p['name'], 'label': p['label'], 'universe': p['universe']} for p in palette],
                   'styles': context.outputs.get('stat_gate', {}).get('styles', {})}
        data = self._run(FeatureScout(), payload)
        if not data:
            return list(palette)
        keep = set(data['presets'])
        return [preset for preset in palette if preset['name'] in keep]

    def choose_hypothesis(self, options: Sequence[Dict[str, Any]], context: Any) -> Optional[Dict[str, Any]]:
        if len(options) < 2:
            return None
        payload = {'candidates': [{key: item[key] for key in ('id', 'statement', 'direction', 'ic', 't', 'style_fit', 'universe')} for item in options]}
        return self._run(HypothesisChooser(), payload)

    def author_solver(self, default: Any, context: Any) -> Optional[Dict[str, Any]]:
        from .solver import METHODS, OBJECTIVES, WEIGHTINGS
        data = self._run(SolverAuthor(), {'allowed': {'objective': list(OBJECTIVES), 'method': list(METHODS), 'weighting': list(WEIGHTINGS)},
                                          'default': {'objective': default.objective, 'method': default.method, 'weighting': default.weighting},
                                          'symbols': len(context.outputs.get('stat_gate', {}).get('usable', []))})
        if not data:
            return None
        spec = default.to_dict()
        spec.update(objective=data['objective'], method=data['method'], weighting=data['weighting'])
        if data['method'] == 'scipy':
            spec['variables'] = {'window': {'values': [60]}, 'entry': {'low': 0.5, 'high': 2.0}, 'exit': {'low': 0.0, 'high': 0.5}}
        elif data['method'] == 'random':
            spec['variables'] = {'window': {'low': 20, 'high': 120}, 'entry': {'low': 0.5, 'high': 2.0}, 'exit': {'low': 0.0, 'high': 0.5}}
        return spec

    def explain(self, evidence: Mapping[str, Any]) -> Optional[str]:
        data = self._run(Explainer(), {'evidence': evidence})
        return data['text'] if data else None
