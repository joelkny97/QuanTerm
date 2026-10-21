"""DEF 14A proxy statements: directors (tenure, age, roles, committees, independence) and CEO pay.

Proxies have no standard layout. Two common ones are read:
- bio blocks with a 'Director since YYYY' line under the name, roles above it and committees below;
- director tables with Name / Age / Director Since columns.

CEO name and total pay come from the pay-versus-performance XBRL (``ecd:PeoName``,
``ecd:PeoTotalCompAmt``) where the proxy is tagged.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from typing import Any, Dict, List, Optional

from quanterm.fundamentals.sec import SecClient, archive_url

from .common import PARSER_VERSION, cached, filing_index, html_text, latest_filing, sentences, xml

ROLE_WORDS = re.compile(r'\b(Chair|Chairman|Chairwoman|Chairperson|Lead|Independent|Director|Officer|President|Executive|Founder|Vice|Board|Committee|Member|Nominee)\b', re.I)
NOT_NAME = re.compile(r'\b(Committee|Board|Officer|Chair|Director|Skills|Qualifications|Career|Highlights|Age|Since|Proxy|Statement|Table|Contents|Company|Inc|Corporation|Page)\b', re.I)
STOP = re.compile(r'(?i)^(key skills|skills|qualifications|career|biography|experience|other public|age\b|professional)')


def _looks_like_name(line: str) -> bool:
    words = line.replace(',', ' ').split()
    return 2 <= len(words) <= 5 and not NOT_NAME.search(line) and not re.search(r'\d', line) and \
        all(word[0].isupper() or word in ('de', 'van', 'von', 'da', 'del', 'la') for word in words) and len(line) <= 48


def _committees(lines: List[str]) -> List[str]:
    out = []
    for line in lines:
        for part in re.split(r'\s*[|••;]\s*|,\s*(?=[A-Z])', line):
            part = re.sub(r'\s*\((?:Chair|Chairman|Chairwoman|Chairperson)\)\s*', '', part.strip())
            if part.endswith('Committee') and 3 < len(part) < 80:
                out.append(re.sub(r'^(Member of the |Member, |Chair of the |Chair, )', '', part))
    return list(dict.fromkeys(out))


def parse_directors(text: str) -> List[Dict[str, Any]]:
    lines = [line.strip(' |') for line in text.split('\n')]
    lines = [line for line in lines if line]
    directors: Dict[str, Dict[str, Any]] = {}
    for index, line in enumerate(lines):
        since = re.search(r'Director [Ss]ince:?\s*(\d{4})', line)
        if not since:
            continue
        name, roles = None, []
        before = re.split(r'Director [Ss]ince', line)[0].strip(' |,')
        if before and _looks_like_name(before):
            name = before
        for back in range(index - 1, max(index - 6, -1), -1):
            if name:
                break
            candidate = lines[back]
            if _looks_like_name(candidate):
                name = candidate
                roles = [item for item in lines[back + 1:index] if ROLE_WORDS.search(item) and len(item) < 80]
        if not name:
            continue
        after = []
        for following in lines[index + 1:index + 6]:
            if STOP.search(following) or _looks_like_name(following):
                break
            after.append(following)
        window = ' '.join(lines[index:index + 8])
        age = re.search(r'\bAge:?\s*(\d{2})\b', window)
        found = directors.setdefault(name, {'name': name, 'since': int(since.group(1)), 'age': int(age.group(1)) if age else None, 'roles': [], 'committees': []})
        found['roles'] = list(dict.fromkeys(found['roles'] + [role for role in roles + [item for item in after if ROLE_WORDS.search(item) and 'Committee' not in item]
                                                             if len(role) < 60]))
        found['committees'] = list(dict.fromkeys(found['committees'] + _committees(after + [part for part in roles if 'Committee' in part])))
    # Director tables: a header row with Name, Age and Director Since columns.
    for index, line in enumerate(lines):
        cells = [cell.strip() for cell in line.split('|') if cell.strip()]
        lowered = [cell.lower() for cell in cells]
        if not any('director since' in cell for cell in lowered) or not any(cell.startswith('name') for cell in lowered):
            continue
        column = {key: next((i for i, cell in enumerate(lowered) if key in cell), None) for key in ('name', 'age', 'director since', 'independent', 'committee')}
        for row in lines[index + 1:index + 40]:
            values = [cell.strip() for cell in row.split('|') if cell.strip()]
            if len(values) < 3 or not _looks_like_name(values[column['name'] or 0]):
                continue
            name = values[column['name'] or 0]
            pick = lambda key: values[column[key]] if column[key] is not None and column[key] < len(values) else ''
            found = directors.setdefault(name, {'name': name, 'since': None, 'age': None, 'roles': [], 'committees': []})
            if re.fullmatch(r'\d{4}', pick('director since')):
                found['since'] = int(pick('director since'))
            if re.fullmatch(r'\d{2}', pick('age')):
                found['age'] = int(pick('age'))
            if pick('independent').lower() in ('yes', 'y', '✓', 'x', '●'):
                found['independent'] = True
            found['committees'] = list(dict.fromkeys(found['committees'] + _committees([pick('committee')])))
    for director in directors.values():
        roles = ' '.join(director['roles']).lower()
        director['chair'] = bool(re.search(r'\b(chair|chairman|chairwoman|chairperson) of the board\b|^chair$|executive chair', roles))
        director['lead_independent'] = 'lead independent' in roles
        if director['age'] is None:
            last = director['name'].split()[-1]
            match = re.search(rf'\b(?:Mr|Ms|Mrs|Dr)\.?\s+{re.escape(last)},\s+(\d{{2}}),', text)
            director['age'] = int(match.group(1)) if match else None
    return list(directors.values())[:30]


def independence_exceptions(text: str) -> Optional[List[str]]:
    """Directors named as not independent ('all directors other than Mr. Cook are independent'); None when the proxy has no such sentence."""
    for sentence in sentences(text):
        if re.search(r'(?i)determined that', sentence) and re.search(r'(?i)\bindependent\b', sentence):
            match = re.search(r'(?i)(?:other than|except(?: for)?|with the exception of)\s+(?P<names>[^.]{3,200}?)\s*(?:,|\bis\b|\bare\b|\bwho\b|\beach\b|\bqualif)', sentence)
            if match:
                return [name.strip() for name in re.split(r',\s*|\s+and\s+', match.group('names')) if name.strip()]
            if re.search(r'(?i)\b(all|each) (?:of (?:our|the) )?(?:director|nominee)', sentence):
                return []
    return None


def parse_pay(instance: str) -> Optional[Dict[str, Any]]:
    """Pay-versus-performance XBRL: the latest year's principal executive officer (PEO) with total pay, and the other named executive officers.

    Names are tagged per individual; ``ecd:ExecutiveCategoryAxis`` tells the PEO (PeoMember) from the others (NonPeoNeoMember).
    """
    root = xml(instance)
    contexts = {}
    for context in root.iter():
        if context.tag.endswith('}context') or context.tag == 'context':
            dims = {member.get('dimension'): (member.text or '').strip() for member in context.iter() if member.tag.endswith('explicitMember')}
            end = next((node.text for node in context.iter() if node.tag.endswith('endDate') or node.tag.endswith('instant')), None)
            contexts[context.get('id')] = (end, dims)
    peo: Dict[str, str] = {}
    others: Dict[str, List[str]] = {}
    pay: Dict[str, float] = {}
    for fact in root.iter():
        end, dims = contexts.get(fact.get('contextRef'), (None, {}))
        local = fact.tag.split('}')[-1]
        if end is None or not (fact.text or '').strip():
            continue
        category = dims.get('ecd:ExecutiveCategoryAxis', '')
        if local == 'PeoName':
            name = re.sub(r'\s+', ' ', fact.text.strip())
            if category.endswith('NonPeoNeoMember'):
                others.setdefault(end, []).append(name)
            else:
                peo[end] = name
        elif local == 'PeoTotalCompAmt' and not dims:
            pay[end] = float(fact.text)
    if not pay and not peo:
        return None
    latest = max(pay or peo)
    return {'name': peo.get(latest) or (peo[max(peo)] if peo else None), 'total_comp': pay.get(latest), 'year': int(latest[:4]),
            'named_executives': sorted(set(others.get(latest, [])))}


def latest_proxy(sec: SecClient, cik: int) -> Optional[Dict[str, Any]]:
    """The latest DEF 14A, parsed: directors, independence exceptions and CEO pay. None when the company files none."""
    filing = latest_filing(sec, cik, ('DEF 14A',))
    if filing is None:
        return None

    def build() -> Dict[str, Any]:
        url = archive_url(cik, filing['accessionNumber'], filing['primaryDocument'])
        text = html_text(sec.text(url))
        instance = next((item['name'] for item in filing_index(sec, cik, filing['accessionNumber']) if item['name'].endswith('_htm.xml')), None)
        try:
            pay = parse_pay(sec.text(archive_url(cik, filing['accessionNumber'], instance))) if instance else None
        except (ET.ParseError, ValueError):
            pay = None
        return {'accession': filing['accessionNumber'], 'filed': filing['filingDate'], 'url': url, 'directors': parse_directors(text),
                'independence_exceptions': independence_exceptions(text), 'ceo': pay}
    return cached(sec, f"universe:proxy:v{PARSER_VERSION}:{filing['accessionNumber']}", build)
