"""The orchestrator: a deterministic LangGraph that fans out to specialist subgraphs (docs/assistant-architecture.md).

    route ─┬─ refuse / clarify ───────────────────────────────────────────────────────────→ finalize
           ├─ calculate ──────────────────────────────────────────────────────────────────→ finalize
           └─ plan ─Send→ specialist × n (parallel subgraphs) → merge ─┬─ metric template → finalize
                                                                      └─ analyze (drafts, CALC, compare) → write → verify ⇄ revise → finalize

Code routes, plans, gathers (in the specialists), numbers the evidence and checks the answer. The model only writes:
the answer from the numbered facts (citing them as [F#]) and, on the capable profile, one short note per analysis step
and at most one gap-filling tool call per specialist.
"""
from __future__ import annotations

import json
import re
import time
from datetime import date
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple
from uuid import uuid4

from langchain_core.runnables import RunnableConfig

from quanterm.core.instruments import validate_symbol

from .. import guardrails, references, toolbox
from . import answer as answering, drafts as drafting, ledger, planner, report, verifier, writer
from .router import LABELS, MOVE_WORDS, choose_intent, find_symbols, find_window, resolve_followup
from .specialists import NAMES, TITLES, Deps, _text, build, needed, off_path, resolve_refs
from .state import OrchestratorState

MAX_REFS = 3
MAX_REVISIONS = 1
WRITER_FACTS = {'small': 60, 'capable': 140}
DRAFTS = {'small': 2, 'capable': 3}
APPEND_KEYS = ('trace', 'tool_calls', 'findings', 'sources')


def _ms(started: float) -> int:
    return int((time.monotonic() - started) * 1000)


class Orchestrator:
    """Builds and runs the orchestrated graph. ``llm`` returns a LangChain chat model; ``retrieve(query, k)`` returns indexed documents."""

    def __init__(self, store: Any, llm: Callable[[], Any], *, profile: str = 'small', retrieve: Optional[Callable[[str, int], List[Dict[str, Any]]]] = None,
                 history: Any = None, fundamentals: Any = None, events: Any = None, news: Any = None, fetch: Any = None, today: Optional[date] = None,
                 checkpointer: Any = None, tracer: Any = None, trace_meta: Optional[Dict[str, Any]] = None, creative: Optional[Callable[[], Any]] = None,
                 drafts: Optional[int] = None, temperature: Optional[float] = None) -> None:
        self.deps = Deps(store=store, llm=llm, profile=profile, retrieve=retrieve, history=history, fundamentals=fundamentals, events=events, news=news,
                         fetch=fetch, today=today)
        self.profile = profile
        self.creative = creative or llm
        self.draft_count = DRAFTS.get(profile, 2) if drafts is None else max(0, min(int(drafts), 5))
        self.temperature = temperature
        self.tracer, self.trace_meta = tracer, dict(trace_meta or {})
        self.subgraphs = {name: build(name, self.deps) for name in NAMES}
        self.graph = self._build()
        self.threaded = self._build(checkpointer) if checkpointer is not None else None
        self.checkpointer = checkpointer

    def _ask(self, prompt: str) -> str:
        return _text(self.deps.llm().invoke([('system', writer.SYSTEM), ('human', prompt)]))

    # Nodes -----------------------------------------------------------------------------------------
    def route(self, state: OrchestratorState) -> Dict[str, Any]:
        started = time.monotonic()
        question = state['question']
        context = state.get('context') or {}
        follow = resolve_followup(question, context, symbol=state.get('symbol'))
        symbols = follow['symbols']
        wanted = (state.get('refs') or []) + references.find(question) + follow['refs']
        verdict = guardrails.check_input(question, has_context=bool(symbols or wanted))
        if not verdict.allowed:
            return {'intent': 'refuse', 'answer': verdict.message, 'guard': {'input': verdict.category}, 'symbols': [], 'refs': [], 'revisions': 0,
                    'trace': [{'node': 'route', 'detail': f'refused by the input guard ({verdict.category}); no model call', 'ms': _ms(started)}]}
        refs, errors = resolve_refs(self.deps.store, wanted, fetch=self.deps.fetch, limit=MAX_REFS)
        if not symbols:
            symbols = [ref.get('symbol') or ref.get('subject') for ref in refs if ref.get('symbol') or ref.get('subject')][:1]
        intent = choose_intent(question, refs=refs, symbols=symbols, requested=state.get('mode') or follow['intent'])
        if intent == 'research' and not refs:
            intent = 'price_move' if MOVE_WORDS.search(question) else 'financials'
            errors['research'] = 'no saved run, session, model or result was referenced'
        if intent == 'compare' and len(symbols) < 2:
            intent = 'lookup'
        window = follow['window'] or find_window(question, self.deps.today)
        update: Dict[str, Any] = {'intent': intent, 'symbols': symbols, 'symbol': symbols[0] if symbols else None, 'refs': refs, 'window': window,
                                  'errors': errors, 'revisions': 0, 'guard': {'input': 'ok'}}
        if intent not in ('calculate', 'research') and not symbols:
            update.update(intent='clarify', answer='Which ticker do you mean? Name one, e.g. $AAPL, set a focus ticker, or attach a saved run, session or model.')
        detail = LABELS[update['intent']] + (f" · {', '.join(symbols)}" if symbols else '') + (f" · {', '.join(ref['title'] for ref in refs)}" if refs else '') \
            + (f" · {window['label']}" if update['intent'] == 'price_move' else '') + (f" · {follow['note']}" if follow['note'] else '')
        return {**update, 'trace': [{'node': 'route', 'detail': detail, 'ms': _ms(started)}]}

    def clarify(self, state: OrchestratorState) -> Dict[str, Any]:
        """Conversations ask instead of guessing: pause for a ticker, then route the same question again with it."""
        from langgraph.types import interrupt
        answer = interrupt({'kind': 'ticker', 'message': state.get('answer') or 'Which ticker do you mean?', 'question': state['question'],
                            'suggestions': ((state.get('context') or {}).get('symbols') or [])[:3]})
        raw = answer.get('symbol') if isinstance(answer, dict) else answer
        try:
            symbol = validate_symbol(str(raw or '').strip().lstrip('$'))
        except ValueError:
            return {'symbol': None, 'trace': [{'node': 'clarify', 'detail': f'not a ticker: {str(raw)[:20]}; asking again', 'ms': 0}]}
        return {'symbol': symbol, 'trace': [{'node': 'clarify', 'detail': f'you chose {symbol}', 'ms': 0}]}

    def calculate(self, state: OrchestratorState) -> Dict[str, Any]:
        found = guardrails.parse_calculation(state['question'])
        if not found:
            return {'answer': 'I only calculate what I can read exactly. Write it as an expression, e.g. "calculate (210.96 - 347.73) / 347.73", '
                              '"what is 15% of 230" or "CAGR from 100 to 250 over 5 years".', 'trace': [{'node': 'calculate', 'detail': 'could not read a calculation', 'ms': 0}]}
        try:
            value = guardrails.calculate(found['expression'])
        except ValueError as exc:
            return {'answer': f"I could not calculate {found['expression']}: {exc}.", 'trace': [{'node': 'calculate', 'detail': str(exc), 'ms': 0}]}
        result = guardrails.format_result(value, found['format'])
        return {'answer': f"{found['kind'].capitalize()}: {found['expression']} = {result}", 'data': {'calculation': {**found, 'result': value}},
                'trace': [{'node': 'calculate', 'detail': f"{found['expression']} = {result} (computed, not generated)", 'ms': 0}]}

    def plan(self, state: OrchestratorState) -> Dict[str, Any]:
        intent, question, symbols = state['intent'], state['question'], state.get('symbols') or []
        steps = planner.checklist(intent, state.get('refs') or [])
        names = needed(intent, question, has_symbol=bool(symbols), retrieval=self.deps.retrieve is not None)
        assignments = [{'specialist': name, 'question': question, 'symbols': symbols, 'window': state.get('window') or {}, 'refs': state.get('refs') or [],
                        'intent': intent, 'team': names, 'checklist': [step for step in steps if step['specialist'] == name]} for name in names]
        detail = ' + '.join(TITLES[name] for name in names) + (f" · steps: {' → '.join(step['title'] for step in steps)}" if steps else '')
        return {'plan': assignments, 'steps': steps, 'trace': [{'node': 'plan', 'detail': detail, 'ms': 0}]}

    def specialist(self, payload: Dict[str, Any], config: Optional[RunnableConfig] = None) -> Dict[str, Any]:
        assignment = payload['assignment']
        out = self.subgraphs[assignment['specialist']].invoke({'assignment': assignment}, config)
        return {'ledger': out.get('facts') or [], 'data': out.get('data') or {}, 'errors': out.get('errors') or {}, 'sources': out.get('sources') or [],
                'tool_calls': out.get('tool_calls') or [], 'trace': out.get('trace') or []}

    def merge(self, state: OrchestratorState) -> Dict[str, Any]:
        facts = ledger.number_facts(state.get('ledger') or [])
        update: Dict[str, Any] = {'facts': facts, 'findings': self._computed_notes(state, facts)}
        detail = f'{len(facts)} facts numbered F1–F{len(facts)}' if facts else 'no facts gathered'
        if state['intent'] == 'lookup':
            direct = planner.direct_answer(state['question'], state.get('data') or {})
            if direct:
                return {**update, 'direct': True, 'answer': direct, 'trace': [{'node': 'merge', 'detail': detail + '; answered from the data by a template, no model call', 'ms': 0}]}
        return {**update, 'direct': False, 'trace': [{'node': 'merge', 'detail': detail, 'ms': 0}]}

    @staticmethod
    def _computed_notes(state: OrchestratorState, facts: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Comparisons computed in code (highest and lowest per metric), written with citations so the writer can quote them."""
        ranking = (state.get('data') or {}).get('ranking') or {}
        if not ranking:
            return []
        by_key = {fact['key']: fact for fact in facts}
        lines = []
        for metric, found in list(ranking.items())[:10]:
            high, low = by_key.get(f"comparison.{found['highest']}.{metric}"), by_key.get(f"comparison.{found['lowest']}.{metric}")
            if high and low:
                lines.append(f"- {metric.replace('_', ' ')}: highest {found['highest']} {high['value']} [{high['id']}], lowest {found['lowest']} {low['value']} [{low['id']}]")
        return [{'title': 'Ranking (computed)', 'text': '\n'.join(lines), 'specialist': 'valuation', 'computed': True}] if lines else []

    def analyze(self, state: OrchestratorState, config: Optional[RunnableConfig] = None) -> Dict[str, Any]:
        """Drafts that interpret the facts, at a higher temperature; their CALC requests are computed in code as new facts,
        their figures verified, and their agreement measured. Gathered facts are never changed."""
        facts = list(state.get('facts') or [])
        computed = [note for note in state.get('findings') or [] if note.get('computed')]
        outline = [step['title'] for step in state.get('steps') or []]
        out, calculations, trace = [], [], []
        for index in range(self.draft_count):
            started = time.monotonic()
            prompt = writer.draft_prompt(state['question'], ledger.select(facts, WRITER_FACTS.get(self.profile, 60)), outline=outline,
                                         missing=state.get('errors') or None, notes=computed)
            text = _text(self.creative().invoke([('system', writer.SYSTEM), ('human', prompt)]))
            text, created, log = drafting.run_calcs(text, facts)
            facts += created
            calculations += log
            draft = drafting.check(text, facts)
            out.append(draft)
            detail = f"draft {index + 1}: {draft['figures'] - draft['wrong']} of {draft['figures']} figures matched" + (
                f"; {sum(1 for item in log if item['ok'])} calculated by QuanTerm" if log else '')
            trace.append({'node': 'draft', 'detail': detail, 'ms': _ms(started)})
        agree = drafting.agreement(out)
        trace.append({'node': 'compare', 'detail': f'{len(out)} drafts · {agree:.0%} overlap in the facts they rely on', 'ms': 0})
        return {'facts': facts, 'drafts': out, 'calculations': calculations, 'trace': trace}

    def write(self, state: OrchestratorState) -> Dict[str, Any]:
        started = time.monotonic()
        order = {step['title']: index for index, step in enumerate(state.get('steps') or [])}
        findings = sorted(state.get('findings') or [], key=lambda note: order.get(note['title'], -1))
        facts = ledger.select(state.get('facts') or [], WRITER_FACTS.get(self.profile, 60))
        revising = bool(state.get('issues') and state.get('revisions'))
        table = report.health_table(state.get('facts') or [], state['symbols'][0]) if state['intent'] == 'financials' and len(state.get('symbols') or []) == 1 else None
        if state.get('drafts'):
            prompt = writer.final_prompt(state['question'], facts, state['drafts'], profile=self.profile, notes=findings, missing=state.get('errors') or None,
                                         retrieved=bool(state.get('sources')), issues=state.get('issues') if revising else None, table=table)
        else:
            prompt = writer.write_prompt(state['question'], facts, profile=self.profile, findings=findings, missing=state.get('errors') or None,
                                         retrieved=bool(state.get('sources')), issues=state.get('issues') if revising else None,
                                         outline=[step['title'] for step in state.get('steps') or []] if self.profile == 'small' else None)
        if not state.get('drafts'):
            answer = self._ask(prompt)
            return {'answer': answer, 'trace': [{'node': 'rewrite' if revising else 'write', 'detail': f'{len(answer)} characters from {len(facts)} facts', 'ms': _ms(started)}]}
        assignment = {'specialist': 'answer', 'intent': state['intent'], 'symbols': state.get('symbols') or [], 'window': state.get('window') or {}, 'team': []}
        box = lambda: toolbox.Toolbox(self.deps.store, history=self.deps.history, fundamentals=self.deps.fundamentals, events=self.deps.events,
                                      news=self.deps.news, today=self.deps.today, budget=answering.MAX_CALLS)
        answer, all_facts, calls = answering.run(self.deps.llm(), writer.SYSTEM, prompt, list(state.get('facts') or []), capable=self.profile == 'capable', box=box,
                                                 off_path=lambda request: off_path(request, assignment, state.get('data') or {}))
        tools = [{'node': 'tool', 'detail': f"{call['tool']}({json.dumps(call['args'], default=str)[:60]}) → "
                  + (f"[{call['fact']}] = {call['result']}" if call.get('fact') else 'ok' if call['ok'] else call.get('error', '')[:80]), 'ms': 0} for call in calls]
        node = 'rewrite' if revising else 'write'
        answer = re.sub(r'\(\s*(F\d+(?:\s*,\s*F\d+)*)\s*\)', r'[\1]', answer)  # small models write (F12) for [F12]
        if table:
            answer = report.insert_after_verdict(answer, table)
        return {'answer': answer, 'facts': all_facts, 'tool_calls': calls,
                'trace': tools + [{'node': node, 'detail': f'{len(answer)} characters; {len(calls)} tool call(s) while answering', 'ms': _ms(started)}]}

    def verify(self, state: OrchestratorState) -> Dict[str, Any]:
        checked = verifier.verify(state.get('answer') or '', state.get('facts') or [], state['question'])
        report = checked['report']
        detail = (f"{len(report['cited'])} cited figures match their facts; no guesses or advice" if not checked['issues'] else '; '.join(checked['issues']))
        return {'unsupported': checked['unsupported'], 'issues': checked['issues'], 'trace': [{'node': 'verify', 'detail': detail, 'ms': 0}]}

    def revise(self, state: OrchestratorState) -> Dict[str, Any]:
        return {'revisions': state.get('revisions', 0) + 1, 'trace': [{'node': 'revise', 'detail': 'sent back to fix: ' + '; '.join(state.get('issues') or []), 'ms': 0}]}

    @staticmethod
    def _context(state: OrchestratorState) -> Dict[str, Any]:
        """What the next turn of the thread may refer back to."""
        return {'symbols': state.get('symbols') or [], 'intent': state.get('intent'), 'window': state.get('window'), 'question': state['question'],
                'refs': [{'kind': ref['kind'], 'id': ref['id'], 'title': ref.get('title')} for ref in state.get('refs') or []]}

    def finalize(self, state: OrchestratorState) -> Dict[str, Any]:
        out = self._finalize(state)
        if state.get('intent') not in ('refuse', 'clarify'):
            out['context'] = self._context(state)
        return out

    def _finalize(self, state: OrchestratorState) -> Dict[str, Any]:
        guard = dict(state.get('guard') or {})
        if state.get('intent') in ('refuse', 'clarify'):
            return {'trace': [{'node': 'finalize', 'detail': 'fixed response, no model call', 'ms': 0}]}
        if state.get('intent') == 'calculate':
            return {'guard': {**guard, 'output': 'computed'}, 'trace': [{'node': 'finalize', 'detail': 'result computed in code', 'ms': 0}]}
        if state.get('direct'):
            return {'answer': guardrails.finalize(state.get('answer') or '', [], state['question']), 'guard': {**guard, 'output': 'from_data'},
                    'trace': [{'node': 'finalize', 'detail': 'template answer from the data; disclaimer added', 'ms': 0}]}
        done = verifier.finalize(state.get('answer') or '', state.get('facts') or [], state['question'])
        sure = drafting.confidence(state['drafts'], done['status']) if state.get('drafts') else None
        detail = (f"replaced {len(done['unsupported'])} unverified figure(s); " if done['unsupported'] else '') + f"{len(done['cited'])} facts cited; disclaimer added" + (
            f"; confidence {sure['level']}" if sure else '')
        return {'answer': done['answer'], 'cited': done['cited'], 'unsupported': done['unsupported'], 'confidence': sure,
                'guard': {**guard, 'output': done['status'], 'revisions': state.get('revisions', 0)}, 'trace': [{'node': 'finalize', 'detail': detail, 'ms': 0}]}

    # Graph -----------------------------------------------------------------------------------------
    def _after_merge(self, state: OrchestratorState) -> Any:
        if state.get('direct'):
            return 'finalize'
        return 'analyze' if self.draft_count else 'write'

    def _build(self, checkpointer: Any = None) -> Any:
        """With a checkpointer the graph is a conversation: a missing ticker pauses it (``clarify``) instead of ending the turn."""
        from langgraph.graph import END, START, StateGraph
        from langgraph.types import Send
        graph = StateGraph(OrchestratorState)
        for name in ('route', 'calculate', 'plan', 'specialist', 'merge', 'analyze', 'write', 'verify', 'revise', 'finalize'):
            graph.add_node(name, getattr(self, name))
        ask = checkpointer is not None
        if ask:
            graph.add_node('clarify', self.clarify)
            graph.add_edge('clarify', 'route')
        graph.add_edge(START, 'route')
        graph.add_conditional_edges('route', lambda s: 'finalize' if s['intent'] == 'refuse' or (s['intent'] == 'clarify' and not ask)
                                    else 'clarify' if s['intent'] == 'clarify' else 'calculate' if s['intent'] == 'calculate' else 'plan',
                                    ['finalize', 'calculate', 'plan'] + (['clarify'] if ask else []))
        graph.add_edge('calculate', 'finalize')
        graph.add_conditional_edges('plan', lambda s: [Send('specialist', {'assignment': a}) for a in s['plan']] or 'merge', ['specialist', 'merge'])
        graph.add_edge('specialist', 'merge')
        graph.add_conditional_edges('merge', self._after_merge, ['finalize', 'analyze', 'write'])
        graph.add_edge('analyze', 'write')
        graph.add_edge('write', 'verify')
        graph.add_conditional_edges('verify', lambda s: 'revise' if s.get('issues') and s.get('revisions', 0) < MAX_REVISIONS else 'finalize', ['revise', 'finalize'])
        graph.add_edge('revise', 'write')
        graph.add_edge('finalize', END)
        return graph.compile(checkpointer=checkpointer)

    # Running ---------------------------------------------------------------------------------------
    def initial(self, question: str, *, symbol: Optional[str] = None, mode: Optional[str] = None, refs: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
        return {'question': question, 'turn_id': uuid4().hex, 'symbol': validate_symbol(symbol) if symbol else None, 'mode': mode, 'refs': refs or [],
                # Per-turn values reset explicitly: with a checkpointer, a thread's previous turn is still in the state.
                'ledger': None, 'facts': [], 'findings': None, 'sources': None, 'tool_calls': None, 'trace': None, 'data': None, 'errors': None, 'issues': [], 'unsupported': [],
                'answer': '', 'direct': False, 'steps': [], 'plan': [], 'cited': [], 'revisions': 0, 'guard': {}, 'drafts': [], 'calculations': [], 'confidence': None}

    def run(self, question: str, *, symbol: Optional[str] = None, mode: Optional[str] = None, refs: Optional[List[Dict[str, Any]]] = None,
            on_update: Callable[[Dict[str, Any]], None] = lambda _: None, config: Optional[Dict[str, Any]] = None,
            thread_id: Optional[str] = None) -> Dict[str, Any]:
        """One turn. With ``thread_id`` (and a checkpointer) the thread's earlier turns are the context for follow-ups."""
        result: Dict[str, Any] = {}
        for kind, payload in self.turn(question, symbol=symbol, mode=mode, refs=refs, config=config, thread_id=thread_id):
            if kind in ('update', 'interrupt', 'done'):
                result = payload if kind != 'interrupt' else {**result, 'interrupt': payload}
                if kind == 'update':
                    on_update(payload)
        return result

    def turn(self, question: str, *, symbol: Optional[str] = None, mode: Optional[str] = None, refs: Optional[List[Dict[str, Any]]] = None,
             config: Optional[Dict[str, Any]] = None, thread_id: Optional[str] = None) -> Iterator[Tuple[str, Any]]:
        """Run a turn, yielding ('update', view) after every step, ('interrupt', {...}) if it pauses to ask, ('done', view)."""
        state = self.initial(question, symbol=symbol, mode=mode, refs=refs)
        yield from self._drive(state, dict(state), config=config, thread_id=thread_id)

    def resume(self, thread_id: str, value: Any, *, config: Optional[Dict[str, Any]] = None) -> Iterator[Tuple[str, Any]]:
        """Continue a thread paused by an interrupt (e.g. the ticker it asked for)."""
        from langgraph.types import Command
        if self.threaded is None:
            raise ValueError('conversations need a checkpointer')
        snapshot = self.threaded.get_state({'configurable': {'thread_id': thread_id}})
        if not snapshot.next:
            raise ValueError('this conversation is not waiting for an answer')
        yield from self._drive(Command(resume=value), dict(snapshot.values), config=config, thread_id=thread_id)

    def pending(self, thread_id: str) -> Optional[Dict[str, Any]]:
        """The question a paused thread is waiting on, if any."""
        if self.threaded is None:
            return None
        snapshot = self.threaded.get_state({'configurable': {'thread_id': thread_id}})
        for task in snapshot.tasks or ():
            for item in getattr(task, 'interrupts', ()) or ():
                return {'id': getattr(item, 'id', None), **(item.value if isinstance(item.value, dict) else {'message': str(item.value)})}
        return None

    def _drive(self, payload: Any, final: Dict[str, Any], *, config: Optional[Dict[str, Any]], thread_id: Optional[str]) -> Iterator[Tuple[str, Any]]:
        graph = self.graph
        if thread_id:
            if self.threaded is None:
                raise ValueError('conversations need a checkpointer')
            graph, config = self.threaded, {**(config or {}), 'configurable': {**(config or {}).get('configurable', {}), 'thread_id': thread_id}}
        traced = self._traced(final, session_id=thread_id or (config or {}).get('configurable', {}).get('thread_id'))
        run_config = {'recursion_limit': 60, **(config or {})}
        if traced:
            run_config = {**run_config, 'callbacks': traced.config['callbacks'], 'run_name': traced.config['run_name'],
                          'metadata': {**run_config.get('metadata', {}), **traced.config['metadata']}}
        for update in graph.stream(payload, stream_mode='updates', config=run_config):
            for node, change in update.items():
                if node == '__interrupt__':
                    for item in change or ():
                        if traced:
                            final['trace_id'] = traced.trace_id
                        yield 'interrupt', {'id': getattr(item, 'id', None), **(item.value if isinstance(item.value, dict) else {'message': str(item.value)})}
                    continue
                apply(final, change or {})
                yield 'update', view(final)
        if traced:
            final['trace_id'] = traced.trace_id
        yield 'done', view(final)

    def _traced(self, state: Dict[str, Any], *, session_id: Optional[str] = None) -> Any:
        """A Langfuse callback for this turn when tracing is on (quanterm/tracing): session = thread, user = opaque owner id."""
        if self.tracer is None:
            return None
        from quanterm.auth.context import owner
        question = state['question']
        guess = choose_intent(question, refs=references.find(question), symbols=find_symbols(question) or ([state['symbol']] if state.get('symbol') else []),
                              requested=state.get('mode'))
        try:
            return self.tracer.start(session_id=session_id or state['turn_id'], user_id=owner(), tags=['assistant', f'intent:{guess}', f'profile:{self.profile}', 'variant:orchestrated'],
                                     metadata={'turn_id': state['turn_id'], 'profile': self.profile, **self.trace_meta})
        except Exception:
            return None  # tracing never stops an answer


def apply(final: Dict[str, Any], change: Dict[str, Any]) -> None:
    """Fold one node's update into the running result the way the graph's reducers do."""
    for key, value in change.items():
        if key in APPEND_KEYS or key == 'ledger':
            final[key] = (final.get(key) or []) + list(value or [])
        elif key in ('data', 'errors'):
            final[key] = {**(final.get(key) or {}), **(value or {})}
        else:
            final[key] = value


def view(final: Dict[str, Any]) -> Dict[str, Any]:
    """The result in the shape the API and the assistant page read (compatible with the single flow's output)."""
    steps = final.get('steps') or []
    order = {step['title']: index for index, step in enumerate(steps)}
    notes = sorted((note for note in final.get('findings') or [] if not note.get('computed')), key=lambda note: order.get(note['title'], 99))
    return {**{key: final.get(key) for key in ('question', 'turn_id', 'intent', 'symbol', 'symbols', 'window', 'refs', 'sources', 'errors', 'guard',
                                               'tool_calls', 'trace', 'answer', 'issues', 'unsupported', 'cited', 'confidence', 'calculations')},
            'drafts': [{key: draft[key] for key in ('text', 'score', 'figures', 'wrong', 'cited')} for draft in final.get('drafts') or []],
            'plan': [{'title': step['title'], 'facts': [step['specialist']], 'ask': step['ask']} for step in steps],
            'notes': [{'step': note['title'], 'text': note['text']} for note in notes],
            'specialists': [assignment['specialist'] for assignment in final.get('plan') or []],
            'facts': final.get('data') or {}, 'ledger': final.get('facts') or [], 'trace_id': final.get('trace_id'), 'variant': 'orchestrated'}
