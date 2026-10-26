"""The final answer as a small agent: a bounded tool-calling loop that writes one proper answer to the user.

The answering model (temperature 0) gets the question, the numbered facts and the analysts' observations (the drafts,
already checked, presented as notes to verify, never quoted as drafts). While writing it may:

- ``find_facts(query)``: look up facts by name when the one it needs is not in view (the ledger can be long);
- ``calculate(expression)``: a calculation over fact ids, e.g. ``([F3] - [F9]) / [F9]``, computed in code with the safe
  calculator and added as a new cited fact (the model never does arithmetic);
- on the capable profile, QuanTerm's data tools (``toolbox.py``) for one missing figure.

At most ``MAX_CALLS`` tool calls and ``MAX_TURNS`` model turns; the reply without tool calls is the answer, which is
then verified like any other. Models that cannot call tools answer in one call.
"""
from __future__ import annotations

import re
from typing import Any, Callable, Dict, List, Optional, Tuple

from .. import toolbox
from . import drafts as drafting, ledger
from .state import Fact

MAX_CALLS = 4
MAX_TURNS = 5

TOOLS = [
    {'name': 'find_facts', 'description': 'Find numbered facts by words in their name, e.g. "net margin", "revenue growth", "52-week high". Returns matching fact lines with ids.',
     'parameters': {'type': 'object', 'properties': {'query': {'type': 'string'}}, 'required': ['query']}},
    {'name': 'calculate', 'description': 'Exact arithmetic over facts. Write the expression with fact ids, e.g. "([F3] - [F9]) / [F9]" or "[F12] * 100". '
                                          'Returns the result as a new fact id to cite. Use it for every difference, ratio or growth rate.',
     'parameters': {'type': 'object', 'properties': {'expression': {'type': 'string'}}, 'required': ['expression']}},
]


def specs(capable: bool) -> List[Dict[str, Any]]:
    data = [spec for spec in toolbox.openai_tools() if spec['function']['name'] != 'calculate'] if capable else []
    return [{'type': 'function', 'function': spec} for spec in TOOLS] + data


def find_facts(query: str, facts: List[Fact], limit: int = 8) -> str:
    words = [word for word in re.findall(r'[a-z0-9/]+', (query or '').lower()) if len(word) > 1]
    scored = []
    for fact in facts:
        text = f"{fact.get('label', '')} {fact.get('key', '')}".lower().replace('_', ' ')
        score = sum(1 for word in words if word in text)
        if score:
            scored.append((score, fact))
    found = [fact for _, fact in sorted(scored, key=lambda pair: -pair[0])[:limit]]
    return ledger.ledger_text(found) or 'No facts match; say the figure is not available.'


def run(model: Any, system: str, prompt: str, facts: List[Fact], *, capable: bool = False, box: Optional[Callable[[], Any]] = None,
        off_path: Optional[Callable[[Dict[str, Any]], Optional[str]]] = None) -> Tuple[str, List[Fact], List[Dict[str, Any]]]:
    """(answer text, facts including any computed or fetched, tool calls made)."""
    from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
    facts = list(facts)
    try:
        bound = model.bind_tools(specs(capable))
    except (AttributeError, NotImplementedError, TypeError):
        return _text(model.invoke([('system', system), ('human', prompt)])), facts, []
    messages: List[Any] = [SystemMessage(content=system), HumanMessage(content=prompt)]
    calls: List[Dict[str, Any]] = []
    data_box = box() if (capable and box) else None
    for turn in range(MAX_TURNS):
        reply = bound.invoke(messages)
        requested = toolbox.tool_calls(reply)
        if not requested or len(calls) >= MAX_CALLS:
            text = _text(reply)
            if text:
                return text, facts, calls
            break  # tool calls past the budget: ask once more without tools below
        messages.append(reply if isinstance(reply, AIMessage) else AIMessage(content=_text(reply), tool_calls=[
            {'name': item['name'], 'args': item['args'], 'id': f'call{turn}{index}'} for index, item in enumerate(requested)]))
        ids = [call.get('id') for call in (getattr(reply, 'tool_calls', None) or [])]
        for index, request in enumerate(requested):
            result, call = _execute(request, facts, data_box, off_path, budget_left=MAX_CALLS - len(calls))
            calls.append(call)
            messages.append(ToolMessage(content=result, tool_call_id=(ids[index] if index < len(ids) and ids[index] else f'call{turn}{index}')))
    # Out of turns or budget: one final reply without tools.
    final = model.invoke([*[(('system' if isinstance(m, SystemMessage) else 'human'), m.content) for m in messages[:2]],
                          ('human', 'Write the final answer now, without calling tools. Facts found so far:\n'
                                    + '\n'.join(str(m.content) for m in messages if isinstance(m, ToolMessage)))])
    return _text(final), facts, calls


def _execute(request: Dict[str, Any], facts: List[Fact], data_box: Any, off_path: Any, budget_left: int) -> Tuple[str, Dict[str, Any]]:
    name, args = request['name'], request['args'] if isinstance(request['args'], dict) else {}
    call = {'tool': name, 'args': args, 'ok': False, 'stage': 'answer'}
    if budget_left <= 0:
        return 'Tool budget used up; answer with the facts you have.', {**call, 'error': 'budget used up'}
    if name == 'find_facts':
        return find_facts(str(args.get('query') or ''), facts), {**call, 'ok': True}
    if name == 'calculate':
        _, created, log = drafting.run_calcs(f"CALC: {args.get('expression', '')}", facts)
        if log and log[0]['ok']:
            if created:
                facts.extend(created)
            fact_id, value = log[0]['id'], log[0]['value']
            return f"{log[0]['expression']} = {value}. Cite it as [{fact_id}].", {**call, 'ok': True, 'result': value, 'fact': fact_id}
        error = log[0]['error'] if log else 'write the expression with fact ids'
        return f'Not calculated: {error}.', {**call, 'error': error}
    if data_box is None:
        return f'{name} is not available; use the facts.', {**call, 'error': 'not available'}
    refusal = off_path(request) if off_path else None
    if refusal:
        return refusal, {**call, 'error': refusal}
    done = data_box.run(name, args)
    if not done['ok']:
        return f"Failed: {done['error']}", {**call, 'error': done['error']}
    added = ledger.facts_from(f'tool.{name}', done['result'], specialist='tools', subject=str(args.get('symbol') or ''), source={'tool': name, 'args': args})
    start = max([int(fact['id'][1:]) for fact in facts if re.fullmatch(r'F\d+', fact.get('id', ''))], default=0)
    for offset, fact in enumerate(added, start=1):
        fact['id'] = f'F{start + offset}'
    facts.extend(added)
    return ledger.ledger_text(added[:20]) or 'No figures returned.', {**call, 'ok': True}


def _text(response: Any) -> str:
    content = getattr(response, 'content', response)
    if isinstance(content, list):
        content = ''.join(part.get('text', '') if isinstance(part, dict) else str(part) for part in content)
    return str(content).strip()
