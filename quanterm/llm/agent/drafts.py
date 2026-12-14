"""Analysis drafts: interpretations of the facts written at a higher temperature, then checked and compared in code.

Several drafts look at the same numbered facts and say what they imply. When a draft needs a number that is not a
fact (a difference, ratio or growth rate) it asks for it with a ``CALC:`` line instead of computing it, and QuanTerm
evaluates the expression with the safe calculator and adds the result as a new fact; gathered facts are never changed.
Each draft's figures are verified like an answer's, and the drafts are compared: points several drafts reach from the
same facts are more trustworthy than a point only one of them makes. The final answer (temperature 0) is written from
the drafts as their critic, and the confidence shown with it comes from this comparison.
"""
from __future__ import annotations

import re
from itertools import combinations
from typing import Any, Dict, List, Tuple

from .. import guardrails
from . import ledger, verifier
from .state import Fact

# A CALC request on its own line, or inline in brackets: "[CALC: ([F3] - [F9]) / [F9]]".
CALC_LINE = re.compile(r'^[\s\-*]*CALC:\s*(.+?)\s*$|\[CALC:\s*((?:[^\[\]]|\[F\d+\])+?)\s*\]', re.M | re.I)
FACT_REF = re.compile(r'\[\s*(F\d+)\s*\]')
MAX_CALCS = 6


def run_calcs(text: str, facts: List[Fact]) -> Tuple[str, List[Fact], List[Dict[str, Any]]]:
    """Evaluate a draft's ``CALC:`` lines in code. Each becomes a new fact (next free id) that the line now cites.
    Returns (text with results in place, new facts, calculation log)."""
    by_id = {fact['id']: fact for fact in facts}
    used = [int(fact['id'][1:]) for fact in facts if re.fullmatch(r'F\d+', fact.get('id', ''))]
    next_id = max(used, default=0) + 1
    created: List[Fact] = []
    log: List[Dict[str, Any]] = []

    def replace(match: 're.Match[str]') -> str:
        nonlocal next_id
        expression = (match.group(1) or match.group(2) or '').strip().rstrip('.')
        if len(created) >= MAX_CALCS:
            return ''
        inputs = FACT_REF.findall(expression)
        missing = [fid for fid in inputs if fid not in by_id or by_id[fid].get('number') is None]
        if missing:
            log.append({'expression': expression, 'ok': False, 'error': f"no number for {', '.join(missing)}"})
            return ''
        concrete = FACT_REF.sub(lambda ref: repr(by_id[ref.group(1)]['number']), expression)
        same = next((fact for fact in by_id.values() if fact.get('source', {}).get('tool') == 'calculate'
                     and fact['source'].get('args', {}).get('expression') == concrete and fact['key'].startswith('calc.')), None)
        if same is not None:  # another draft asked for the same calculation: one fact, so agreement is visible
            log.append({'expression': expression, 'ok': True, 'value': same['value'], 'id': same['id'], 'reused': True})
            return f"{expression} = {same['value']} [{same['id']}]"
        try:
            value = guardrails.calculate(concrete)
        except ValueError as exc:
            log.append({'expression': expression, 'ok': False, 'error': str(exc)[:120]})
            return ''
        fact_id = f'F{next_id}'
        next_id += 1
        shown = round(value, 4)
        fact: Fact = {'id': fact_id, 'key': f'calc.{fact_id}', 'label': f'calculated: {expression}', 'value': shown, 'number': float(shown), 'unit': '',
                      'period': None, 'specialist': 'calculate', 'source': {'tool': 'calculate', 'args': {'expression': concrete, 'inputs': inputs}}}
        created.append(fact)
        by_id[fact_id] = fact
        log.append({'expression': expression, 'ok': True, 'value': shown, 'id': fact_id})
        return f'{expression} = {shown} [{fact_id}]'

    return CALC_LINE.sub(replace, text or ''), created, log


def check(text: str, facts: List[Fact]) -> Dict[str, Any]:
    """A draft after verification: wrong figures replaced, and how well it held up."""
    checked = verifier.verify(text, facts)
    report = checked['report']
    figures = len(report['cited']) + len(report['citable']) + len(report['uncited']) + len(report['mismatched'])
    cited = set(report['cited']) | set(report['citable'].values())
    return {'text': verifier.clean_note(text, facts), 'cited': sorted(cited, key=lambda value: int(value[1:])), 'figures': figures,
            'wrong': len(report['uncited']) + len(report['mismatched']), 'issues': checked['issues'],
            'score': round((figures - len(report['uncited']) - len(report['mismatched'])) / figures, 3) if figures else 1.0}


def agreement(drafts: List[Dict[str, Any]]) -> float:
    """How much the drafts rely on the same facts: mean Jaccard overlap of the facts they cite (1.0 with one draft)."""
    sets = [set(draft['cited']) for draft in drafts if draft['cited']]
    if len(sets) < 2:
        return 1.0 if sets else 0.0
    pairs = [len(a & b) / len(a | b) for a, b in combinations(sets, 2)]
    return round(sum(pairs) / len(pairs), 3)


def confidence(drafts: List[Dict[str, Any]], answer_status: str = 'clean') -> Dict[str, Any]:
    """'high' when the drafts agree and verify cleanly, 'low' when they disagree or carried wrong figures."""
    overlap = agreement(drafts)
    accuracy = min((draft['score'] for draft in drafts), default=1.0)
    level = 'high' if overlap >= 0.5 and accuracy >= 0.9 and answer_status == 'clean' else 'medium' if overlap >= 0.25 and accuracy >= 0.6 else 'low'
    shared = set.intersection(*(set(draft['cited']) for draft in drafts)) if drafts else set()
    return {'level': level, 'agreement': overlap, 'draft_accuracy': accuracy, 'drafts': len(drafts), 'shared_facts': sorted(shared, key=lambda value: int(value[1:]))}


def facts_text(facts: List[Fact], limit: int) -> str:
    return ledger.ledger_text(ledger.select(facts, limit))
