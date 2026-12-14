"""Specialist analysts: each owns one data domain and runs as its own LangGraph subgraph.

    gather (code) → gap_fill (capable profile only: at most one allowlisted tool call) → END

``gather`` calls QuanTerm's services for the assignment and turns what it finds into ledger facts; nothing here asks the
model which data to use. On the capable profile, ``gap_fill`` lets the model ask for one missing figure through the
toolbox (validated arguments, refused when off the question's path). The orchestrator merges every specialist's facts
into one ledger and numbers them.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Callable, Dict, List, Optional, Tuple

from .. import guardrails, market, references, toolbox
from . import ledger
from .router import EVENT_WORDS, FUND_WORDS, GRAPH_WORDS, OPTIONS_WORDS
from .sources import _entity, _events, _news, _news_summary, _options, _ranking, price_moves
from .state import Assignment, Fact, SpecialistState

NAMES = ('price', 'valuation', 'fundamentals', 'news', 'options', 'entity', 'research')
TITLES = {'price': 'Price', 'valuation': 'Valuation', 'fundamentals': 'Fundamentals', 'news': 'News and events', 'options': 'Options',
          'entity': 'Company graph', 'research': 'Saved research'}


@dataclass
class Deps:
    """What specialists may use. Services default to QuanTerm's own when None (tests pass fakes)."""
    store: Any
    llm: Callable[[], Any]
    profile: str = 'small'
    retrieve: Optional[Callable[[str, int], List[Dict[str, Any]]]] = None
    history: Any = None
    fundamentals: Any = None
    events: Any = None
    news: Any = None
    fetch: Any = None
    today: Optional[date] = None

    def day(self) -> date:
        return self.today or date.today()


class Gathered:
    """Collects data, facts and errors for one specialist run."""

    def __init__(self, name: str) -> None:
        self.name = name
        self.data: Dict[str, Any] = {}
        self.facts: List[Fact] = []
        self.errors: Dict[str, str] = {}
        self.sources: List[Dict[str, Any]] = []

    def collect(self, key: str, build: Callable[[], Any], *, subject: str = '', tool: str = '', args: Optional[Dict[str, Any]] = None,
                facts: bool = True) -> Any:
        try:
            value = build()
        except Exception as exc:
            self.errors[key] = str(exc)[:200]
            return None
        self.data[key] = value
        if facts:
            self.facts += ledger.facts_from(key, value, specialist=self.name, subject=subject, source={'tool': tool or key, 'args': args or {}})
        return value


# Gatherers --------------------------------------------------------------------------------------------
def gather_price(a: Assignment, d: Deps, out: Gathered) -> None:
    symbol = (a.get('symbols') or [None])[0]
    if not symbol:
        return
    out.collect('prices', lambda: market.price_summary(symbol, period='1y', history=d.history), subject=symbol, tool='get_price_history', args={'symbol': symbol})
    if a.get('intent') == 'price_move':
        window = a['window']
        out.collect('moves', lambda: price_moves(symbol, window['start'], window['end'], history=d.history), subject=symbol, tool='price_moves',
                    args={'symbol': symbol, **{k: window[k] for k in ('start', 'end')}})


def gather_valuation(a: Assignment, d: Deps, out: Gathered) -> None:
    symbols = a.get('symbols') or []
    if a.get('intent') == 'compare':
        found = out.collect('comparison', lambda: market.compare(symbols, history=d.history, fundamentals=d.fundamentals), facts=False)
        if found:
            rows = found['comparison']
            for symbol, row in rows.items():
                out.facts += ledger.facts_from('comparison', row, specialist='valuation', subject=symbol, source={'tool': 'compare_stocks', 'args': {'symbols': symbols}})
            out.data['ranking'] = _ranking(rows)
        return
    if symbols:
        out.collect('valuation', lambda: market.valuation(symbols[0], history=d.history, fundamentals=d.fundamentals), subject=symbols[0], tool='get_valuation',
                    args={'symbol': symbols[0]})


def gather_fundamentals(a: Assignment, d: Deps, out: Gathered) -> None:
    symbol = (a.get('symbols') or [None])[0]
    if not symbol:
        return
    for period, name, periods in (('Q', 'quarterly', 8), ('FY', 'annual', 4)):
        raw: Dict[str, Any] = {}

        def table(period: str = period, periods: int = periods, raw: Dict[str, Any] = raw) -> Dict[str, Any]:
            raw.update(market._fundamentals(d.fundamentals).statements(symbol, period=period, limit=periods))
            return market.fundamentals_table(symbol, period=period, periods=periods, fundamentals=d.fundamentals)
        out.collect(name, table, subject=symbol, tool='get_fundamentals', args={'symbol': symbol, 'period': period, 'periods': periods})
        if raw:
            out.collect(f'derived_{name}', lambda raw=raw, period=period: guardrails.derive_fundamentals(raw, period), subject=symbol, tool='derive_fundamentals')


def gather_news(a: Assignment, d: Deps, out: Gathered) -> None:
    symbol = (a.get('symbols') or [None])[0]
    intent, question, window = a.get('intent'), a.get('question', ''), a.get('window') or {}
    if symbol and intent == 'price_move':
        found = out.collect('events', lambda: _events(symbol, window['start'], window['end'], d.events), facts=False)
        out.facts += ledger.text_facts('events', found or [], specialist='news', subject=symbol, fields=('type', 'label', 'timing'), period_key='session')
        try:  # headlines on the largest-move days rank first
            dates = [day['date'] for day in price_moves(symbol, window['start'], window['end'], history=d.history)['largest_moves']]
        except Exception:
            dates = []
        found = out.collect('news', lambda: _news(d.store, symbol, window['start'], window['end'], dates, d.news), facts=False)
        out.facts += ledger.text_facts('news', found or [], specialist='news', subject=symbol, fields=('title', 'source'))
    if symbol and intent == 'news':
        found = out.collect('news_summary', lambda: _news_summary(d.store, symbol, d.news), facts=False)
        if found:
            out.facts += ledger.facts_from('news_summary', {k: v for k, v in found.items() if k != 'headlines'}, specialist='news', subject=symbol)
            out.facts += ledger.text_facts('headlines', found.get('headlines') or [], specialist='news', subject=symbol, fields=('title', 'source'))
    if symbol and intent == 'lookup' and EVENT_WORDS.search(question):
        end = d.day()
        found = out.collect('events', lambda: _events(symbol, (end - timedelta(days=180)).isoformat(), (end + timedelta(days=90)).isoformat(), d.events), facts=False)
        out.facts += ledger.text_facts('events', found or [], specialist='news', subject=symbol, fields=('type', 'label', 'timing'), period_key='session')
    if intent in ('news', 'lookup') and d.retrieve is not None:
        try:
            hits = d.retrieve(f'{symbol or ""} {question}'.strip(), 6)
        except Exception as exc:
            out.errors['retrieval'] = str(exc)[:200]
            hits = []
        out.sources = [{'n': index + 1, 'kind': hit.get('kind'), 'score': hit.get('score'), 'text': (hit.get('text') or '')[:500],
                        **{key: (hit.get('meta') or {}).get(key) for key in ('title', 'source', 'url', 'published_at')}} for index, hit in enumerate(hits)]
        if out.sources:
            out.data['retrieved'] = [{'n': item['n'], 'source': item['source'], 'date': (item['published_at'] or '')[:10], 'text': item['text']} for item in out.sources]
            out.facts += ledger.text_facts('retrieved', [{'title': f"[{item['n']}] {item['text'][:200]}", 'date': item['date']} for item in out.data['retrieved']],
                                           specialist='news', subject=symbol or '')


def gather_options(a: Assignment, d: Deps, out: Gathered) -> None:
    symbol = (a.get('symbols') or [None])[0]
    if symbol:
        out.collect('options', lambda: _options(d.store, symbol), subject=symbol, tool='get_options_metrics', args={'symbol': symbol})


def gather_entity(a: Assignment, d: Deps, out: Gathered) -> None:
    symbol = (a.get('symbols') or [None])[0]
    if symbol:
        found = out.collect('entity', lambda: _entity(symbol), subject=symbol, tool='lookup_entity', args={'symbol': symbol})
        if found and isinstance(found.get('node'), dict):
            node = found['node']
            out.facts += ledger.text_facts('entity', [{'title': ' · '.join(str(node[k]) for k in ('name', 'label', 'industry', 'sector') if node.get(k))}],
                                           specialist='entity', subject=symbol)


def gather_research(a: Assignment, d: Deps, out: Gathered) -> None:
    for ref in a.get('refs') or []:
        key = f"{ref['kind']}:{ref['id'][:8]}"
        out.data[key] = ref
        out.facts += ledger.facts_from(key, {k: v for k, v in ref.items() if k not in ('id', 'kind', 'title')}, specialist='research', subject=ref.get('title', ''),
                                       source={'tool': 'saved_work', 'args': {'ref': key}})
        if ref['kind'] == 'run':
            out.collect(f'derived_{key}', lambda ref=ref: guardrails.derive_run(ref), subject=ref.get('title', ''), tool='derive_run')


GATHER: Dict[str, Callable[[Assignment, Deps, Gathered], None]] = {
    'price': gather_price, 'valuation': gather_valuation, 'fundamentals': gather_fundamentals, 'news': gather_news,
    'options': gather_options, 'entity': gather_entity, 'research': gather_research,
}


def needed(intent: str, question: str, *, has_symbol: bool, retrieval: bool) -> List[str]:
    """Which specialists an intent calls (mirrors what the single flow gathered)."""
    if intent == 'compare':
        return ['valuation']
    if intent == 'research':
        return ['research'] + (['price'] if has_symbol else [])
    if intent == 'financials':
        return ['price', 'valuation', 'fundamentals']
    if intent == 'price_move':
        return ['price', 'valuation', 'news']
    if intent == 'news':
        return ['price', 'valuation', 'news']
    names = ['price', 'valuation']                         # lookup
    if FUND_WORDS.search(question):
        names.append('fundamentals')
    if OPTIONS_WORDS.search(question):
        names.append('options')
    if GRAPH_WORDS.search(question):
        names.append('entity')
    if EVENT_WORDS.search(question) or retrieval:
        names.append('news')
    return names


# Gap-filling (capable profile) -------------------------------------------------------------------
# The specialist whose gathering already covers a tool's data for the question's tickers.
TOOL_OWNER = {'get_valuation': 'valuation', 'compare_stocks': 'valuation', 'get_price_history': 'price', 'get_fundamentals': 'fundamentals',
              'get_news': 'news', 'get_events': 'news', 'get_options_metrics': 'options', 'lookup_entity': 'entity'}


def off_path(request: Dict[str, Any], a: Assignment, gathered: Dict[str, Any]) -> Optional[str]:
    """Tool calls that would take the answer off the question's path: data already gathered (here or by another specialist
    in the same plan), or dates outside the window being explained."""
    name, args = request['name'], request['args'] if isinstance(request['args'], dict) else {}
    symbol = str(args.get('symbol') or '').upper()
    own = symbol in (a.get('symbols') or [])
    owner = TOOL_OWNER.get(name)
    if owner and owner != a.get('specialist') and owner in (a.get('team') or []) and (own or name == 'compare_stocks') \
            and not (name in ('get_price_history', 'get_events') and (args.get('start') or args.get('end'))):
        return f'already gathered by the {TITLES[owner].lower()} specialist; use the data you have'
    already = {'compare_stocks': 'comparison' in gathered, 'get_valuation': own and 'valuation' in gathered, 'get_news': own and 'news_summary' in gathered,
               'get_price_history': own and 'prices' in gathered and not args.get('start') and args.get('period') in (None, '1y')}
    if already.get(name):
        return 'already gathered; use the data you have'
    window = a.get('window') or {}
    if a.get('intent') == 'price_move' and name in ('get_price_history', 'get_events') and (args.get('start') or args.get('end')):
        earliest = (date.fromisoformat(window['start']) - timedelta(days=31)).isoformat()
        start, end = str(args.get('start') or window['start'])[:10], str(args.get('end') or window['end'])[:10]
        if end < earliest or start > window['end']:
            return f"outside the question's window ({window['start']} to {window['end']})"
    return None


def _text(response: Any) -> str:
    content = getattr(response, 'content', response)
    if isinstance(content, list):  # Anthropic returns content blocks
        content = ''.join(part.get('text', '') if isinstance(part, dict) else str(part) for part in content)
    return str(content).strip()


def build(name: str, deps: Deps) -> Any:
    """The specialist's compiled subgraph."""
    from langgraph.graph import END, START, StateGraph

    def gather(state: SpecialistState) -> Dict[str, Any]:
        started = time.monotonic()
        out = Gathered(name)
        GATHER[name](state['assignment'], deps, out)
        found = ', '.join(out.data) or 'nothing'
        detail = f'collected {found}' + (f"; unavailable: {', '.join(out.errors)}" if out.errors else '')
        return {'data': out.data, 'facts': out.facts, 'errors': out.errors, 'sources': out.sources,
                'trace': [{'node': 'gather', 'specialist': name, 'detail': detail, 'ms': int((time.monotonic() - started) * 1000)}]}

    def gap_fill(state: SpecialistState) -> Dict[str, Any]:
        started = time.monotonic()
        a = state['assignment']
        steps = ', '.join(step['title'] for step in a.get('checklist') or []) or 'a direct answer'
        prompt = (f"Question: {a.get('question')}\nTickers: {', '.join(a.get('symbols') or []) or 'none'}\nYour part: {TITLES[name]} ({steps})\n"
                  f"Data already gathered: {', '.join(state.get('data') or {}) or 'none'}\nUnavailable: {', '.join(state.get('errors') or {}) or 'nothing'}\n\n"
                  'If one figure or calculation needed for your part is missing, call one tool (use calculate for any arithmetic). '
                  'If nothing is missing, reply with the single word DONE.')
        model = deps.llm()
        try:
            bound = model.bind_tools(toolbox.openai_tools())
        except (AttributeError, NotImplementedError, TypeError):
            return {'trace': [{'node': 'gap_fill', 'specialist': name, 'detail': 'the model cannot call tools', 'ms': 0}]}
        from .writer import SYSTEM
        reply = bound.invoke([('system', SYSTEM), ('human', prompt)])
        box = toolbox.Toolbox(deps.store, history=deps.history, fundamentals=deps.fundamentals, events=deps.events, news=deps.news, today=deps.today, budget=1)
        calls, facts = [], []
        for request in toolbox.tool_calls(reply)[:1]:
            refusal = off_path(request, a, state.get('data') or {})
            done = {'tool': request['name'], 'args': request['args'], 'ok': False, 'error': refusal} if refusal else box.run(request['name'], request['args'])
            calls.append({key: value for key, value in done.items() if key != 'result'} | {'specialist': name})
            if done['ok']:
                facts += ledger.facts_from(f"tool.{done['tool']}", done['result'], specialist='tools', subject=str((done['args'] or {}).get('symbol') or ''),
                                           source={'tool': done['tool'], 'args': done['args']})
        detail = '; '.join(f"{call['tool']}({json.dumps(call['args'], default=str)[:60]}) → {'ok' if call['ok'] else call['error'][:80]}" for call in calls) or 'no tools needed'
        return {'facts': (state.get('facts') or []) + facts, 'tool_calls': calls,
                'trace': [{'node': 'gap_fill', 'specialist': name, 'detail': detail, 'ms': int((time.monotonic() - started) * 1000)}]}

    graph = StateGraph(SpecialistState)
    graph.add_node('gather', gather)
    graph.add_edge(START, 'gather')
    if deps.profile == 'capable' and name not in ('research',):
        graph.add_node('gap_fill', gap_fill)
        graph.add_edge('gather', 'gap_fill')
        graph.add_edge('gap_fill', END)
    else:
        graph.add_edge('gather', END)
    return graph.compile()


def resolve_refs(store: Any, wanted: List[Dict[str, Any]], fetch: Any = None, limit: int = 3) -> Tuple[List[Dict[str, Any]], Dict[str, str]]:
    refs, errors, seen = [], {}, set()
    for ref in wanted:
        if ref['id'] in seen or len(refs) >= limit:
            continue
        seen.add(ref['id'])
        try:
            refs.append(references.resolve(store, ref['id'], ref.get('kind'), fetch=fetch))
        except KeyError:
            errors[f"ref {ref['id'][:8]}"] = 'nothing saved has this id'
        except Exception as exc:
            errors[f"ref {ref['id'][:8]}"] = str(exc)[:200]
    return refs, errors
