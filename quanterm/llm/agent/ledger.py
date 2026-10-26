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

MAX_FACTS = 400
MAX_LIST = 12
MAX_PERIODS = 5   # per series: the latest periods are what an answer needs
PERIOD_KEYS = ('period', 'as_of', 'date', 'end', 'fiscal_period', 'last_date', 'quarter')
SKIP_KEYS = {'id', 'url', 'link', 'note', 'notes', 'cik', 'uid', 'run_id', 'book_id', 'kind', 'schema_version', 'periods', 'period_ends', 'filed', 'method'}
ORDER = ('price', 'valuation', 'fundamentals', 'events', 'news', 'options', 'entity', 'research', 'tools', 'calculate')
# A figure as a whole token: "-298" must not match inside "-298.20M" or "1,298".
WHOLE = r'(?<![\w.,\d]){}(?![\w]|[.,]\d)'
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
        if abs(number) >= 1e6 and not re.search(r'(ratio|_to_|count|shares|volume|sessions)', key):
            return _short(number), number, ''   # amounts read like the statements: 461.50M
        return (round(value, 4) if isinstance(value, float) else value), number, ''
    parsed = [match.group(0) for match in _FIGURE.finditer(value)]
    number = _parse(parsed[0])[0] if parsed and _parse(parsed[0]) else None
    return value, number, '%' if value.strip().endswith('%') else ''


def _short(number: float) -> str:
    for scale, suffix in ((1e12, 'T'), (1e9, 'B'), (1e6, 'M')):
        if abs(number) >= scale:
            return f'{number / scale:.2f}{suffix}'
    return f'{number:.2f}'


def _figure_like(text: str) -> bool:
    return len(text) <= 40 and bool(re.search(r'\d', text)) and not re.fullmatch(r'\d{4}-\d{2}(-\d{2})?(T.*)?', text.strip())


def facts_from(name: str, data: Any, *, specialist: str, subject: str = '', source: Optional[Dict[str, Any]] = None) -> List[Fact]:
    """Flatten gathered data into facts. ``name`` prefixes every key; ``subject`` (a ticker or saved item) prefixes labels."""
    out: List[Fact] = []

    def walk(value: Any, path: List[str], period: Optional[str], aligned: List[str]) -> None:
        if len(out) >= MAX_FACTS:
            return
        if isinstance(value, dict):
            here = next((str(value[key])[:20] for key in PERIOD_KEYS if isinstance(value.get(key), (str, int)) and value.get(key) not in ('', None)), period)
            labels = value.get('periods')
            # Tables like {'periods': [...], 'revenue': [newest first]}: each list value belongs to the period at its position.
            lined = [str(label) for label in labels] if isinstance(labels, list) and labels and all(isinstance(label, str) for label in labels) else aligned
            for key, item in value.items():
                if key in SKIP_KEYS or key in PERIOD_KEYS:
                    continue
                walk(item, path + [str(key)], here, lined)
            return
        if isinstance(value, (list, tuple)):
            items = list(value)
            by_period = bool(aligned) and len(items) == len(aligned) and not any(isinstance(item, (dict, list)) for item in items)
            for index, item in enumerate(items[:MAX_PERIODS if by_period else MAX_LIST]):
                if by_period:
                    walk(item, path, aligned[index], [])
                    continue
                tag = next((str(item[key])[:20] for key in PERIOD_KEYS if isinstance(item, dict) and item.get(key)), None)
                walk(item, path if tag else path + [str(index)], tag or period, aligned)
            return
        if isinstance(value, bool) or value is None:
            return
        if isinstance(value, float) and not math.isfinite(value):
            return
        if isinstance(value, str) and not _figure_like(value):
            return
        key = '.'.join([name] + ([subject] if subject else []) + path)
        shown, number, unit = _display(value, path[-1] if path else name)
        label = ' '.join(part for part in (subject, _words(path) or name.replace('_', ' ')) if part)
        out.append({'key': key, 'label': label, 'value': shown, 'number': number, 'unit': unit, 'period': period,
                    'specialist': specialist, 'source': source or {'tool': name, 'args': {}}})

    walk(data, [], None, [])
    return out


def text_facts(name: str, items: List[Dict[str, Any]], *, specialist: str, subject: str = '', fields: Tuple[str, ...] = ('title',),
               period_key: str = 'date', source: Optional[Dict[str, Any]] = None, limit: int = MAX_LIST) -> List[Fact]:
    """Text the writer may cite (headlines, events, related entities). Any numbers inside the text count as evidence."""
    out: List[Fact] = []
    for index, item in enumerate(items[:limit]):
        text = ' · '.join(str(item[field]) for field in fields if item.get(field) not in (None, ''))
        if not text:
            continue
        out.append({'key': '.'.join([name] + ([subject] if subject else []) + [str(index)]), 'label': ' '.join(part for part in (subject, name.replace('_', ' ')) if part),
                    'value': text[:240], 'number': None, 'unit': '', 'period': str(item.get(period_key) or '')[:20] or None, 'specialist': specialist,
                    'source': source or {'tool': name, 'args': {}}})
    return out


def numbers_of(fact: Fact) -> List[float]:
    """Every comparable number a fact supports: its value, plus figures written inside text values."""
    out = [fact['number']] if fact.get('number') is not None else []
    if isinstance(fact.get('value'), str):
        out += _known_numbers(fact['value'])
    return out


def number_facts(facts: Iterable[Fact]) -> List[Fact]:
    """Stable ids: grouped by specialist in a fixed order, then in the order gathered."""
    rank = {name: index for index, name in enumerate(ORDER)}
    ordered = sorted(enumerate(facts), key=lambda pair: (rank.get(pair[1].get('specialist', ''), len(ORDER)), pair[0]))
    return [{**fact, 'id': f'F{index + 1}'} for index, (_, fact) in enumerate(ordered[:MAX_FACTS])]


def select(facts: List[Fact], limit: int) -> List[Fact]:
    """At most ``limit`` facts for the writer, shared fairly between specialists so no domain crowds out the others."""
    if len(facts) <= limit:
        return list(facts)
    groups: Dict[str, List[Fact]] = {}
    seen: Dict[str, int] = {}
    for fact in facts:
        seen[fact['key']] = seen.get(fact['key'], -1) + 1
        groups.setdefault(fact.get('specialist', ''), []).append({**fact, '_age': seen[fact['key']]})
    for name in groups:  # newest period of every series first, older periods after
        groups[name] = [{k: v for k, v in fact.items() if k != '_age'} for fact in sorted(groups[name], key=lambda fact: fact['_age'])]
    chosen: List[Fact] = []
    while len(chosen) < limit and any(groups.values()):
        for name in list(groups):
            if groups[name] and len(chosen) < limit:
                chosen.append(groups[name].pop(0))
    order = {fact['id']: index for index, fact in enumerate(facts)}
    return sorted(chosen, key=lambda fact: order.get(fact.get('id'), 0))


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
            numbers = [number for cid in known for number in numbers_of(by_id[cid])]
            if known:
                if not _matches(values, numbers, percent):
                    report['mismatched'].append({'figure': token, 'ids': known})
                continue
            # Only unknown ids: checked as if it were uncited.
        if given and _matches(values, given, percent):
            continue
        matching = [fact['id'] for fact in facts if _matches(values, numbers_of(fact), percent)]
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
        answer = re.sub(WHOLE.format(re.escape(figure)) + r'(?!\s*\[F)', f'{figure} [{fact_id}]', answer, count=1)
    return answer
