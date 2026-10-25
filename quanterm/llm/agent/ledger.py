"""The evidence ledger: every gathered figure becomes a numbered fact the writer cites as [F#], and code checks the citations.

Specialists hand over plain data (the dicts QuanTerm's services return). ``facts_from`` flattens it into facts with a
path key, a readable label, the value as the writer sees it and the period it is for. ``number_facts`` gives them
stable ids once the ledger is merged, ``ledger_text`` renders the list the writer reads, and ``check_citations``
verifies an answer: every figure must carry a citation to a fact whose value it matches.
"""
from __future__ import annotations

import math
import re
from typing import Any, Dict, Iterable, List, Optional, Tuple

from ..figures import PERCENT_KEYS, _FIGURE, _parse
from .state import Fact

MAX_FACTS = 160
MAX_LIST = 12
PERIOD_KEYS = ('period', 'as_of', 'date', 'end', 'fiscal_period', 'last_date', 'quarter')
SKIP_KEYS = {'id', 'url', 'link', 'note', 'cik', 'uid', 'run_id', 'book_id', 'kind', 'schema_version'}
ORDER = ('price', 'valuation', 'fundamentals', 'events', 'news', 'options', 'entity', 'research', 'tools', 'calculate')
CITATION = re.compile(r'\[\s*F\d+(?:\s*[,;]\s*F?\d+)*\s*\]')
_CITED_ID = re.compile(r'F?(\d+)')
# Spans that are not figures to check: dates, quarters, periods like 1m or 52-week, retrieved-document refs [n].
_NOT_FIGURES = re.compile(r'\b\d{4}-\d{2}-\d{2}\b|\b\d{4}-\d{2}\b|\b(?:Q[1-4]|FY)\s?\d{4}\b|\[\d+\]|\b\d{1,2}[dwmy]\b|'
                          r'\b\d{1,3}[\s-](?:day|week|month|year|bar|session)s?\b', re.I)


def _words(path: List[str]) -> str:
    return ' · '.join(part.replace('_', ' ') for part in path[-3:] if part)


def _display(value: Any, key: str) -> Tuple[Any, Optional[float], str]:
    """(what the writer sees, the comparable number, unit). Percent-like fractions become '12.9%' as in ``humanize``."""
    if isinstance(value, float) and math.isfinite(value) and PERCENT_KEYS.search(key) and 'sharpe' not in key:
        shown = round(value * 100, 1)
        return f'{shown}%', shown, '%'
    if isinstance(value, (int, float)):
        number = float(value)
        return (round(value, 4) if isinstance(value, float) else value), number, ''
    parsed = [match.group(0) for match in _FIGURE.finditer(value)]
    number = _parse(parsed[0])[0] if parsed and _parse(parsed[0]) else None
    return value, number, '%' if value.strip().endswith('%') else ''


def _figure_like(text: str) -> bool:
    return len(text) <= 40 and bool(re.search(r'\d', text)) and not re.fullmatch(r'\d{4}-\d{2}(-\d{2})?(T.*)?', text.strip())


def facts_from(name: str, data: Any, *, specialist: str, subject: str = '', source: Optional[Dict[str, Any]] = None) -> List[Fact]:
    """Flatten gathered data into facts. ``name`` prefixes every key; ``subject`` (a ticker or saved item) prefixes labels."""
    out: List[Fact] = []

    def walk(value: Any, path: List[str], period: Optional[str]) -> None:
        if len(out) >= MAX_FACTS:
            return
        if isinstance(value, dict):
            here = next((str(value[key])[:20] for key in PERIOD_KEYS if isinstance(value.get(key), (str, int)) and value.get(key) not in ('', None)), period)
            for key, item in value.items():
                if key in SKIP_KEYS or key in PERIOD_KEYS:
                    continue
                walk(item, path + [str(key)], here)
            return
        if isinstance(value, (list, tuple)):
            for index, item in enumerate(list(value)[:MAX_LIST]):
                tag = next((str(item[key])[:20] for key in PERIOD_KEYS if isinstance(item, dict) and item.get(key)), None)
                walk(item, path if tag else path + [str(index)], tag or period)
            return
        if isinstance(value, bool) or value is None:
            return
        if isinstance(value, float) and not math.isfinite(value):
            return
        if isinstance(value, str) and not _figure_like(value):
            return
        key = '.'.join([name] + path)
        shown, number, unit = _display(value, path[-1] if path else name)
        label = ' '.join(part for part in (subject, _words(path) or name.replace('_', ' ')) if part)
        out.append({'key': key, 'label': label, 'value': shown, 'number': number, 'unit': unit, 'period': period,
                    'specialist': specialist, 'source': source or {'tool': name, 'args': {}}})

    walk(data, [], None)
    return out


def number_facts(facts: Iterable[Fact]) -> List[Fact]:
    """Stable ids: grouped by specialist in a fixed order, then in the order gathered."""
    rank = {name: index for index, name in enumerate(ORDER)}
    ordered = sorted(enumerate(facts), key=lambda pair: (rank.get(pair[1].get('specialist', ''), len(ORDER)), pair[0]))
    return [{**fact, 'id': f'F{index + 1}'} for index, (_, fact) in enumerate(ordered[:MAX_FACTS])]


def ledger_text(facts: Iterable[Fact]) -> str:
    """One line per fact: ``[F12] AAPL valuation · pe ttm (2026-10-24): 34.2``."""
    return '\n'.join(f"[{fact['id']}] {fact['label']}" + (f" ({fact['period']})" if fact.get('period') else '') + f": {fact['value']}"
                     for fact in facts if fact.get('id'))


def _blank(match: 're.Match[str]') -> str:
    return ' ' * len(match.group(0))


def _matches(candidates: List[float], numbers: List[float], percent: bool) -> bool:
    for target in numbers:
        tolerance = max(abs(target) * 0.015, 0.051 if percent else 0.006)
        # Magnitudes are compared: answers say "fell 0.1%" for a change of -0.1%.
        if any(abs(abs(target) - abs(candidate)) <= tolerance for candidate in candidates):
            return True
    return False


def _known_numbers(text: str) -> List[float]:
    out: List[float] = []
    for match in _FIGURE.finditer(text or ''):
        out.extend(_parse(match.group(0)))
    return out


def check_citations(answer: str, facts: List[Fact], question: str = '') -> Dict[str, Any]:
    """Check every figure in the answer against the facts it cites.

    Returns ``{'cited': ids used, 'uncited': figures with no citation that match no fact, 'citable': {figure: id} for
    uncited figures that match exactly one fact (finalize adds the citation), 'mismatched': figures whose citation
    points at a different value, 'unknown': cited ids not in the ledger}``. Numbers taken from the question count as given.
    """
    by_id = {fact['id']: fact for fact in facts if fact.get('id')}
    given = _known_numbers(question)
    text = _NOT_FIGURES.sub(_blank, answer or '')
    citations = [(match.start(), match.end(), ['F' + found for found in _CITED_ID.findall(match.group(0))]) for match in CITATION.finditer(text)]
    text = CITATION.sub(_blank, text)
    figures = list(_FIGURE.finditer(text))
    report: Dict[str, Any] = {'cited': [], 'uncited': [], 'citable': {}, 'mismatched': [], 'unknown': []}
    for index, match in enumerate(figures):
        token = match.group(0).strip()
        values = _parse(token)
        if not values:
            continue
        plain = token.replace(',', '').lstrip('+-−$')
        if re.fullmatch(r'\d{4}', plain) and 1900 <= values[0] <= 2100:   # years
            continue
        if re.fullmatch(r'\d{1,2}', plain) and abs(values[0]) <= 31:      # counts, days
            continue
        # A citation belongs to the figure before it, up to the next figure or the end of the sentence.
        stop = figures[index + 1].start() if index + 1 < len(figures) else len(text)
        sentence = re.search(r'[.!?](\s|$)|\n', text[match.end():])
        if sentence:
            stop = min(stop, match.end() + sentence.start() + 1)
        ids = [cid for start, end, found in citations if match.end() <= start < stop for cid in found]
        percent = token.endswith('%')
        if ids:
            unknown = [cid for cid in ids if cid not in by_id]
            report['unknown'] += unknown
            known = [cid for cid in ids if cid in by_id]
            report['cited'] += known
            numbers = [by_id[cid]['number'] for cid in known if by_id[cid].get('number') is not None]
            if known:
                if not _matches(values, numbers, percent):
                    report['mismatched'].append({'figure': token, 'ids': known})
                continue
            # Only unknown ids: checked as if it were uncited.
        if given and _matches(values, given, percent):
            continue
        matching = [fact['id'] for fact in facts if fact.get('number') is not None and _matches(values, [fact['number']], percent)]
        if len(matching) == 1:
            report['citable'][token] = matching[0]
        elif not matching:
            report['uncited'].append(token)
        # Matching several facts: the value is real but which fact is ambiguous; it is left as written.
    for key in ('cited', 'uncited', 'unknown'):
        report[key] = list(dict.fromkeys(report[key]))
    return report


def add_citations(answer: str, citable: Dict[str, str]) -> str:
    """Attach the one fact a correct but uncited figure matches: ``34.2x`` becomes ``34.2x [F12]``."""
    for figure, fact_id in citable.items():
        answer = re.sub(r'(?<![\w.])' + re.escape(figure) + r'(?![\w])(?!\s*\[F)', f'{figure} [{fact_id}]', answer, count=1)
    return answer
