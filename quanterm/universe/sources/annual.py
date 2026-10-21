"""10-K: named major customers (XBRL concentration risk), subsidiaries (Exhibit 21) and the sentences that name suppliers, customers, competitors and partners."""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from typing import Any, Dict, List, Optional

from quanterm.fundamentals.sec import SecClient, archive_url

from .common import PARSER_VERSION, cached, filing_index, html_text, latest_filing, sentences, xml

ANONYMOUS = re.compile(r'^(company|customer|client|distributor|oem)\s+[a-z0-9]{1,2}$|^(customer|customers|distributor|oem|odm|reseller|client|top|largest|ten|five|four|three|two|one|other|major|significant|direct|indirect)\b|'
                       r'\b(customers?|distributors?|resellers?|clients?|end users?|based|segment|channel|partners)\b', re.I)
CUES = re.compile(r'\b(suppl(?:y|ied|ier|iers)|sole[- ]source|single[- ]source|manufactur\w*|foundr(?:y|ies)|assembl\w+|rely on|relies on|depend(?:s|ent)? on|'
                  r'purchase[sd]? |license[sd]? from|accounted for|largest customers?|customers? (?:include|such as)|competit\w+|compete[sd]? |'
                  r'partner\w*|collaborat\w+|joint venture|alliance|agreement with)\b', re.I)


def is_anonymous(name: str) -> bool:
    """'Customer A', 'Ten largest customers', 'US-based end customers': a disclosed share without a company behind it."""
    return bool(ANONYMOUS.search(name))


def _member_label(member: str, labels: Optional[str]) -> str:
    """Readable name of an XBRL member: the label linkbase's terse label, else the member name split into words."""
    prefix, _, local = member.partition(':')
    if labels:
        found = {}
        for role, text in re.findall(rf'xlink:label="lab_{re.escape(prefix)}_{re.escape(local)}"[^>]*xlink:role="[^"]*/(\w+)"[^>]*>([^<]+)<', labels):
            found.setdefault(role, text)
        for role, text in re.findall(rf'xlink:role="[^"]*/(\w+)"[^>]*xlink:label="lab_{re.escape(prefix)}_{re.escape(local)}"[^>]*>([^<]+)<', labels):
            found.setdefault(role, text)
        text = found.get('terseLabel') or found.get('label')
        if text:
            return re.sub(r'\s*\[Member\]\s*$', '', text).strip()
    words = re.sub(r'Member$', '', local)
    return re.sub(r'(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])', ' ', words).replace('.', ' ').strip()


def parse_concentration(instance: str, labels: Optional[str] = None) -> List[Dict[str, Any]]:
    """Customers named in concentration disclosures, latest period per customer.

    [{'member', 'name', 'share' (of revenue), 'receivables_share' (of accounts receivable), 'period_end', 'anonymous'}]; a customer can
    appear in either or both (contract manufacturers often show up only in receivables).
    """
    root = xml(instance)
    contexts: Dict[str, Dict[str, Any]] = {}
    for context in root.iter():
        if not context.tag.endswith('}context') and context.tag != 'context':
            continue
        dims = {member.get('dimension'): (member.text or '').strip() for member in context.iter() if member.tag.endswith('explicitMember')}
        end = next((node.text for node in context.iter() if node.tag.endswith('endDate') or node.tag.endswith('instant')), None)
        contexts[context.get('id')] = {'dims': dims, 'end': end}
    latest: Dict[str, Dict[str, Any]] = {}
    for fact in root.iter():
        if not re.search(r'ConcentrationRiskPercentage\d?$', fact.tag) or not (fact.text or '').strip():
            continue
        context = contexts.get(fact.get('contextRef'))
        if not context:
            continue
        dims = context['dims']
        kind = next((member for axis, member in dims.items() if axis.endswith('ConcentrationRiskByTypeAxis')), '')
        benchmark = next((member for axis, member in dims.items() if axis.endswith('ConcentrationRiskByBenchmarkAxis')), '')
        measure = 'share' if re.search(r'Revenue|Sales', benchmark) else 'receivables_share' if 'Receivable' in benchmark else None
        if not kind.endswith('CustomerConcentrationRiskMember') or measure is None:
            continue
        customer = dims.get('srt:MajorCustomersAxis') or next((member for axis, member in dims.items()
                                                              if 'Customer' in axis and not axis.endswith(('ConcentrationRiskByTypeAxis', 'ConcentrationRiskByBenchmarkAxis'))), None)
        if not customer:
            continue
        try:
            share = float(fact.text)
        except ValueError:
            continue
        share = share / 100 if share > 1 else share
        entry = latest.get(customer)
        if entry is None:
            name = _member_label(customer, labels)
            entry = latest[customer] = {'member': customer, 'name': name, 'share': None, 'receivables_share': None, 'period_end': None,
                                        'anonymous': is_anonymous(name), '_ends': {}}
        if (context['end'] or '') >= entry['_ends'].get(measure, ''):
            entry['_ends'][measure] = context['end'] or ''
            entry[measure] = round(share, 4)
            entry['period_end'] = max(entry['period_end'] or '', context['end'] or '') or None
    for entry in latest.values():
        entry.pop('_ends')
    return sorted(latest.values(), key=lambda item: -(item['share'] or 0))


def parse_exhibit21(document: str, limit: int = 200) -> List[Dict[str, Optional[str]]]:
    """Subsidiaries listed in Exhibit 21: [{'name', 'jurisdiction'}]. Tables (name | jurisdiction) and 'Name (Jurisdiction)' lines."""
    out: Dict[str, Optional[str]] = {}
    for line in html_text(document).split('\n'):
        cells = [cell.strip(' .•·') for cell in line.split('|') if cell.strip(' .•·')]
        if not cells:
            continue
        name, jurisdiction = cells[0], cells[1] if len(cells) > 1 else None
        if len(cells) == 1:
            match = re.match(r'^(?P<name>[^()]{3,120}?)\s*\((?P<jur>[A-Za-z .,&-]{2,60})\)\s*$', name) or \
                re.match(r'^(?P<name>[^,]{3,120}), an? (?P<jur>[A-Z][A-Za-z .-]{2,40}) (?:corporation|company|limited|partnership|entity)', name)
            if not match:
                continue
            name, jurisdiction = match.group('name').strip(), match.group('jur').strip()
        lowered = name.lower()
        if any(word in lowered for word in ('jurisdiction', 'subsidiar', 'exhibit', 'name of', 'state or', 'country of', 'incorporat', 'registrant', 'organized')) \
                or lowered in ('name', 'entity', 'company') or len(name.split()) > 14 or not re.search(r'[A-Za-z]{2}', name):
            continue
        out.setdefault(name, jurisdiction)
        if len(out) >= limit:
            break
    return [{'name': name, 'jurisdiction': jurisdiction} for name, jurisdiction in out.items()]


def business_text(document: str) -> str:
    """Items 1 (Business) and 1A (Risk factors) of a 10-K; the table of contents' short copy is skipped."""
    text = html_text(document)
    starts = [m.start() for m in re.finditer(r'(?i)item\s*1\.?\s*\|?\s*business\b', text)]
    best = ''
    for start in starts:
        end = re.search(r'(?i)item\s*2\.?\s*\|?\s*properties\b', text[start + 200:])
        piece = text[start:start + 200 + end.start()] if end else text[start:start + 400_000]
        if len(piece) > len(best):
            best = piece
    return best or text[:400_000]


def candidate_sentences(text: str, limit: int = 400) -> List[str]:
    """Sentences that could name a supplier, customer, competitor or partner; a list introduced by 'include:' keeps its continuation."""
    found = []
    parts = sentences(text)
    for index, sentence in enumerate(parts):
        if not CUES.search(sentence) or len(sentence) < 30:
            continue
        if re.search(r'(?i)(include|includes|such as|following)\s*:?\s*$|:\s*[••]?\s*$', sentence) or 'include:' in sentence:
            sentence = ' '.join([sentence, *parts[index + 1:index + 4]])
        found.append(sentence[:1500])
        if len(found) >= limit:
            break
    return found


def annual_report(sec: SecClient, cik: int) -> Optional[Dict[str, Any]]:
    """The latest 10-K, parsed: customers, subsidiaries and candidate sentences. None when the company files no 10-K."""
    filing = latest_filing(sec, cik, ('10-K',))
    if filing is None:
        return None

    def build() -> Dict[str, Any]:
        items = filing_index(sec, cik, filing['accessionNumber'])
        names = [item['name'] for item in items]
        instance = next((name for name in names if name.endswith('_htm.xml')), None)
        labels = next((name for name in names if name.endswith('_lab.xml')), None)
        exhibit = next((name for name in names if re.search(r'(?i)ex[-_]?21', name) and name.lower().endswith(('.htm', '.html', '.txt'))), None)
        customers: List[Dict[str, Any]] = []
        if instance:
            try:
                customers = parse_concentration(sec.text(archive_url(cik, filing['accessionNumber'], instance)),
                                                sec.text(archive_url(cik, filing['accessionNumber'], labels)) if labels else None)
            except (ET.ParseError, ValueError):
                customers = []
        subsidiaries = parse_exhibit21(sec.text(archive_url(cik, filing['accessionNumber'], exhibit))) if exhibit else []
        main = sec.text(archive_url(cik, filing['accessionNumber'], filing['primaryDocument']))
        return {'accession': filing['accessionNumber'], 'filed': filing['filingDate'], 'period': filing.get('reportDate'),
                'url': archive_url(cik, filing['accessionNumber'], filing['primaryDocument']),
                'exhibit21_url': archive_url(cik, filing['accessionNumber'], exhibit) if exhibit else None,
                'customers': customers, 'subsidiaries': subsidiaries, 'sentences': candidate_sentences(business_text(main))}
    return cached(sec, f"universe:10k:v{PARSER_VERSION}:{filing['accessionNumber']}", build)
