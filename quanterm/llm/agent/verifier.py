"""Checking an answer in code: every figure cited and matching its fact, no guesses, no advice; then finalizing it."""
from __future__ import annotations

import re
from typing import Any, Dict, List

from .. import guardrails
from .ledger import CITATION, add_citations, check_citations
from .state import Fact


def verify(answer: str, facts: List[Fact], question: str = '') -> Dict[str, Any]:
    """``{'report', 'unsupported': figures to remove if not fixed, 'issues': what a revision must fix}``."""
    report = check_citations(answer, facts, question)
    unsupported = report['uncited'] + [item['figure'] for item in report['mismatched']]
    issues = guardrails.answer_issues(answer, unsupported)
    issues += [f"{item['figure']} does not match {', '.join(item['ids'])}" for item in report['mismatched']]
    issues += [f'citation to a fact that does not exist ({fact_id})' for fact_id in report['unknown']]
    issues = [issue for issue in issues if not issue.startswith('unsupported figure ') or issue[len('unsupported figure '):] in report['uncited']]
    return {'report': report, 'unsupported': list(dict.fromkeys(unsupported)), 'issues': list(dict.fromkeys(issues))}


def finalize(answer: str, facts: List[Fact], question: str = '') -> Dict[str, Any]:
    """The answer as shown: correct uncited figures get their citation, citations to unknown facts are dropped, anything
    still unverified becomes [unverified], advice is removed and the disclaimer added. Returns the text and its status."""
    checked = verify(answer, facts, question)
    report = checked['report']
    text = add_citations(answer or '', report['citable'])
    known = {fact['id'] for fact in facts if fact.get('id')}

    def keep_known(match: 're.Match[str]') -> str:
        ids = [f'F{number}' for number in re.findall(r'F?(\d+)', match.group(0))]
        valid = [fact_id for fact_id in ids if fact_id in known]
        return f"[{', '.join(valid)}]" if valid else ''
    text = re.sub(r'\s*' + CITATION.pattern, lambda match: (' ' + keep_known(match)) if keep_known(match) else '', text)
    final = guardrails.finalize(text, checked['unsupported'], question)
    used = sorted({fact_id for fact_id in re.findall(r'\bF\d+\b', ' '.join(CITATION.findall(final))) if fact_id in known}, key=lambda value: int(value[1:]))
    return {'answer': final, 'unsupported': checked['unsupported'], 'issues': checked['issues'], 'cited': used,
            'status': 'redacted' if checked['unsupported'] or checked['issues'] else 'clean'}


def clean_note(text: str, facts: List[Fact]) -> str:
    """A model-written step note before it reaches the writer: correct figures get their citation, wrong ones are removed."""
    checked = verify(text, facts)
    text = add_citations(text or '', checked['report']['citable'])
    for figure in checked['unsupported']:
        text = re.sub(r'(?<![\w.,\d])' + re.escape(figure) + r'(?![\w]|[.,]\d)', '[unverified]', text)
    return text.strip()
