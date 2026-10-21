"""8-K Item 5.02: directors and officers appointed, elected, departing or changing roles, with effective dates."""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional

from quanterm.fundamentals.sec import SecClient, archive_url

from .common import PARSER_VERSION, cached, html_text, sentences

NAME = r"(?P<name>(?:[A-Z][a-zA-Z.'’-]+\s){1,3}[A-Z][a-zA-Z'’-]+)"
TITLE = r"(?P<title>(?:[A-Z][\w&’'-]*|of|and|the|for)(?:[ ,]+(?:[A-Z][\w&’'-]*|of|and|the|for)){0,9})"
MONTH = r'(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2},\s+\d{4}'
PATTERNS = [
    ('transition', re.compile(NAME + r"(?:,\s[^,]{1,120},)?\s+will transition from (?:his|her|their) (?:role|position) as (?P<old>[A-Z][\w ,&’'-]{2,80}?) to " + TITLE)),
    ('board', re.compile(r"(?:appointed|elected|named)\s+" + NAME + r"(?:,\s[^,]{1,120},)?\s+(?:as a (?:member of|director (?:of|on))|to) (?:the|its|our|[A-Z]\w*['’]s) Board")),
    ('appointed', re.compile(r"(?:appointed|named|elected|promoted)\s+" + NAME + r"(?:,\s[^,]{1,140},)?\s+(?:as|to serve as|to the (?:position|role|office) of|to be)\s+(?:the |its |our |[A-Z]\w*['’]s )?"
                             + TITLE)),
    ('role', re.compile(NAME + r",\s[^,]{1,120},\s+will (?:become|serve as|assume the role of)\s+(?:the |its |our )?" + TITLE)),
    ('departed', re.compile(NAME + r"(?:,\s[^,]{1,140},)?\s+(?:notified [^.]{0,120}?(?:of )?(?:his|her|their) (?:decision|intention|intent) to |will |has decided to |"
                            r"informed [^.]{0,100}? (?:he|she|they) (?:will|would) |announced (?:his|her|their) )?(?:resign|retire|step down|depart|leave)")),
]


def _date(text: str) -> Optional[str]:
    try:
        return datetime.strptime(re.sub(r'\s+', ' ', text), '%B %d, %Y').date().isoformat()
    except ValueError:
        return None


def parse_502(text: str, filed: str) -> List[Dict[str, Any]]:
    """[{'action' (appointed, board, transition, role, departed), 'name', 'title', 'old_title', 'date', 'excerpt'}].

    Dates come from 'effective <date>' in the sentence, or a defined term ('the “Transition Date”') set earlier; else the filing date.
    """
    terms = {match.group('term'): _date(match.group('date')) for match in re.finditer(
        rf'effective (?:as of )?(?P<date>{MONTH})\s*\(the [“"](?P<term>[^”"]+)[”"]\)', text)}
    events, seen = [], set()
    for sentence in sentences(text):
        effective = re.search(rf'effective (?:as of |on )?(?P<date>{MONTH})', sentence)
        when = _date(effective.group('date')) if effective else next((value for term, value in terms.items() if term in sentence and value), None)
        for action, pattern in PATTERNS:
            for match in pattern.finditer(sentence):
                name = match.group('name').strip()
                if re.match(r'(?i)^(the|our|its|on|in|as|board|company|apple)\b', name) or len(name.split()) > 4:
                    continue
                title = re.sub(r'[,\s]+(and|of|the|for)$', '', (match.groupdict().get('title') or '').strip(' ,')) or None
                key = (action, name, title)
                if key in seen:
                    continue
                seen.add(key)
                events.append({'action': action, 'name': name, 'title': title, 'old_title': (match.groupdict().get('old') or '').strip() or None,
                               'date': when or filed, 'excerpt': sentence[:500]})
    return events


def section_502(document: str) -> str:
    text = html_text(document)
    start = re.search(r'(?i)item\s*5\.02', text)
    if not start:
        return ''
    end = re.search(r'(?i)\bitem\s*\d\.\d\d\b|\bSIGNATURES?\b', text[start.end() + 50:])
    return text[start.start(): start.end() + 50 + (end.start() if end else 20000)]


def leadership_changes(sec: SecClient, cik: int, *, days: int = 730, limit: int = 12) -> List[Dict[str, Any]]:
    """Parsed Item 5.02 8-Ks from the last ``days`` (newest first): [{'accession', 'filed', 'url', 'events'}]."""
    since = (date.today() - timedelta(days=days)).isoformat()
    rows = [row for row in sec.submissions(cik)['filings'] if row['form'] in ('8-K', '8-K/A') and '5.02' in (row.get('items') or '') and row['filingDate'] >= since][:limit]
    out = []
    for row in rows:
        url = archive_url(cik, row['accessionNumber'], row['primaryDocument'])

        def build(row=row, url=url) -> Dict[str, Any]:
            return {'accession': row['accessionNumber'], 'filed': row['filingDate'], 'url': url, 'events': parse_502(section_502(sec.text(url)), row['filingDate'])}
        try:
            out.append(cached(sec, f"universe:502:v{PARSER_VERSION}:{row['accessionNumber']}", build))
        except (LookupError, ValueError):
            continue
    return out
