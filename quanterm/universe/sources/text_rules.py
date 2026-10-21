"""Rule-based relationship extraction from 10-K sentences: suppliers, customers, competitors and partners.

A relationship is recorded only when a phrase in a cue sentence resolves to an organisation:
an SEC-listed company (multi-word name or a corporate suffix, so 'Target customers' never
matches Target), a well-known short form (TSMC, Foxconn…), or an unknown name that ends in a
corporate suffix ('Acme Widgets Co., Ltd.'). Each result keeps its sentence as evidence.
"""
from __future__ import annotations

import re
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from ..ids import name_key

# Short forms filings use for frequent supply-chain names: display name and US ticker (None when not SEC-listed).
KNOWN_ORGS: Dict[str, Tuple[str, Optional[str]]] = {
    'TSMC': ('Taiwan Semiconductor Manufacturing', 'TSM'), 'Samsung': ('Samsung Electronics', None), 'Samsung Electronics': ('Samsung Electronics', None),
    'Foxconn': ('Hon Hai Precision Industry (Foxconn)', None), 'Hon Hai': ('Hon Hai Precision Industry (Foxconn)', None), 'SK hynix': ('SK hynix', None),
    'SK Hynix': ('SK hynix', None), 'Luxshare': ('Luxshare Precision', None), 'Pegatron': ('Pegatron', None), 'Quanta': ('Quanta Computer', None),
    'Wistron': ('Wistron', None), 'Compal': ('Compal Electronics', None), 'Inventec': ('Inventec', None), 'BYD': ('BYD', None),
    'CATL': ('Contemporary Amperex Technology (CATL)', None), 'LG Energy Solution': ('LG Energy Solution', None), 'Panasonic': ('Panasonic', None),
    'Sony': ('Sony Group', 'SONY'), 'ASE': ('ASE Technology', 'ASX'), 'Amkor': ('Amkor Technology', 'AMKR'), 'GlobalFoundries': ('GlobalFoundries', 'GFS'),
    'GLOBALFOUNDRIES': ('GlobalFoundries', 'GFS'), 'UMC': ('United Microelectronics', 'UMC'), 'SMIC': ('Semiconductor Manufacturing International (SMIC)', None),
    'Intel': ('Intel', 'INTC'), 'AMD': ('Advanced Micro Devices', 'AMD'), 'NVIDIA': ('NVIDIA', 'NVDA'), 'Nvidia': ('NVIDIA', 'NVDA'), 'Qualcomm': ('Qualcomm', 'QCOM'),
    'Broadcom': ('Broadcom', 'AVGO'), 'Micron': ('Micron Technology', 'MU'), 'Apple': ('Apple', 'AAPL'), 'Microsoft': ('Microsoft', 'MSFT'),
    'Amazon': ('Amazon', 'AMZN'), 'AWS': ('Amazon', 'AMZN'), 'Google': ('Alphabet', 'GOOGL'), 'Alphabet': ('Alphabet', 'GOOGL'), 'Meta': ('Meta Platforms', 'META'),
    'Oracle': ('Oracle', 'ORCL'), 'Dell': ('Dell Technologies', 'DELL'), 'HP': ('HP', 'HPQ'), 'HPE': ('Hewlett Packard Enterprise', 'HPE'),
    'Lenovo': ('Lenovo', None), 'Cisco': ('Cisco Systems', 'CSCO'), 'IBM': ('IBM', 'IBM'), 'Walmart': ('Walmart', 'WMT'), 'Costco': ('Costco', 'COST'),
    'Home Depot': ('Home Depot', 'HD'), "Lowe's": ("Lowe's", 'LOW'), 'Best Buy': ('Best Buy', 'BBY'), 'Kroger': ('Kroger', 'KR'), 'McKesson': ('McKesson', 'MCK'),
    'Cencora': ('Cencora', 'COR'), 'AmerisourceBergen': ('Cencora', 'COR'), 'Cardinal Health': ('Cardinal Health', 'CAH'), 'CVS': ('CVS Health', 'CVS'),
    'Tesla': ('Tesla', 'TSLA'), 'Boeing': ('Boeing', 'BA'), 'Airbus': ('Airbus', None), 'General Motors': ('General Motors', 'GM'), 'Stellantis': ('Stellantis', 'STLA'),
    'Toyota': ('Toyota Motor', 'TM'), 'Jabil': ('Jabil', 'JBL'), 'Celestica': ('Celestica', 'CLS'), 'Sanmina': ('Sanmina', 'SANM'), 'ASML': ('ASML', 'ASML'),
    'Applied Materials': ('Applied Materials', 'AMAT'), 'Lam Research': ('Lam Research', 'LRCX'), 'KLA': ('KLA', 'KLAC'), 'Tokyo Electron': ('Tokyo Electron', None),
    'Arm': ('Arm Holdings', 'ARM'), 'Corning': ('Corning', 'GLW'), 'Texas Instruments': ('Texas Instruments', 'TXN'), 'Analog Devices': ('Analog Devices', 'ADI'),
    'Murata': ('Murata Manufacturing', None), 'Kioxia': ('Kioxia', None), 'Western Digital': ('Western Digital', 'WDC'), 'Seagate': ('Seagate Technology', 'STX'),
    'Supermicro': ('Super Micro Computer', 'SMCI'), 'Super Micro': ('Super Micro Computer', 'SMCI'), 'OpenAI': ('OpenAI', None), 'Huawei': ('Huawei', None),
    'Infineon': ('Infineon Technologies', None), 'STMicroelectronics': ('STMicroelectronics', 'STM'), 'NXP': ('NXP Semiconductors', 'NXPI'),
}
SUFFIX = re.compile(r"\b(Inc|Incorporated|Corp|Corporation|Co|Company|Ltd|Limited|plc|PLC|LLC|L\.P|LP|N\.V|S\.A|AG|SE|GmbH|Holdings|Group)\b\.?,?$")
SUFFIX_WORD = re.compile(r"(Inc|Incorporated|Corp|Corporation|Co|Ltd|Limited|plc|PLC|LLC|L\.P|LP|N\.V|S\.A|AG|SE|GmbH)\b")
GENERIC = {'company', 'companys', 'the', 'our', 'we', 'its', 'this', 'these', 'such', 'each', 'other', 'certain', 'in', 'as', 'if', 'for', 'on', 'any', 'all', 'some'}
GENERIC_START = re.compile(r"['’]s$|[^a-z]")
IGNORE = {'ernst young', 'pricewaterhousecoopers', 'kpmg', 'deloitte touche', 'deloitte', 'nasdaq', 'new york stock exchange', 'securities exchange commission',
          'internal revenue service', 'u s', 'united states', 'european union'}

SUPPLIER = re.compile(r'\b(supplied by|suppliers?|sole[- ]source\w*|single[- ]source\w*|manufactured by|manufactur\w+ (?:\w+ )?for us|foundr(?:y|ies)|'
                      r'contract manufactur\w*|assembl(?:ed|y|ers?) (?:by|partners?)|(?:rely|relies|depend|depends) (?:primarily |heavily |substantially |solely )?on|'
                      r'purchase[sd]? (?:\w+ ){0,5}from|licens(?:e|es|ed) (?:\w+ ){0,3}from)\b', re.I)
CUSTOMER = re.compile(r'(?P<names>[^;]{0,600}?)\baccounted for (?:approximately |about |over |more than |less than )?(?P<pct>\d{1,2}(?:\.\d+)?)\s*%\s+of (?:our |its |the Company.s )?'
                      r'(?:total |net |consolidated |worldwide )*(?:net )?(?:revenue|revenues|sales)', re.I)
CUSTOMER_HINT = re.compile(r'\b(sales to|sold to|revenue from|customers?|end markets?)\b', re.I)
CUSTOMER_LIST = re.compile(r'\b(?:our (?:largest|major|significant) customers?|customers? (?:include|includes|such as))\b', re.I)
COMPETITOR = re.compile(r'\b(competitors? (?:include|includes|such as|are)|compete[sd]? (?:primarily |directly |principally )?with|competition from)\b', re.I)
PARTNER = re.compile(r'\b(partner(?:ship|ed|s)? with|strategic (?:alliance|partnership|collaboration) with|collaborat\w+ with|joint venture with)\b', re.I)


class OrgMatcher:
    """Finds organisations in text: SEC-listed names (``known``: name key → uid), KNOWN_ORGS short forms and suffixed unknown names."""

    def __init__(self, known: Dict[str, Optional[str]], short: Optional[Dict[str, Tuple[str, Optional[str]]]] = None) -> None:
        self.known = {key: uid for key, uid in known.items() if uid}
        self.short = short or {}
        # 'GLOBALFOUNDRIES Inc.' or 'Samsung Electronics Co., Ltd.' is the short form spelled out: keep the canonical name.
        self.canonical = {name_key(text): value for form, value in self.short.items() for text in (form, value[0]) if name_key(text)}
        self.longest = 7

    def find(self, sentence: str) -> List[Dict[str, Any]]:
        """[{'name', 'uid' (None for an organisation outside the SEC lists), 'start'}], longest match first at each position."""
        tokens = [(m.start(), m.end(), m.group(0)) for m in re.finditer(r"[A-Za-z0-9&][A-Za-z0-9&'’.\-]*,?", sentence)]
        found, index = [], 0
        while index < len(tokens):
            start, _, word = tokens[index]
            hit = None
            if (word[0].isupper() or word[0].isdigit()) and not word.rstrip(',.').isdigit() and GENERIC_START.sub('', word.lower()) not in GENERIC:
                for size in range(min(self.longest, len(tokens) - index), 0, -1):
                    window = [token[2] for token in tokens[index:index + size]]
                    # A list comma ends a name unless a corporate suffix follows it ('Samsung Electronics Co., Ltd.').
                    if any(part.endswith(',') and not SUFFIX_WORD.match(window[i + 1]) for i, part in enumerate(window[:-1])):
                        continue
                    if window[-1].rstrip(',.').lower() in ('and', 'or', 'of', 'the', '&', 'with', 'to', 'for', 'in'):
                        continue
                    raw = sentence[start:tokens[index + size - 1][1]].rstrip(',')
                    bare = raw.rstrip('.')
                    if bare in self.short:
                        name, uid = self.short[bare]
                        hit = (size, {'name': name, 'uid': uid, 'start': start})
                        break
                    key = name_key(raw)
                    if not key or key in IGNORE:
                        continue
                    suffixed = bool(SUFFIX.search(raw))
                    if suffixed and key in self.canonical:
                        name, uid = self.canonical[key]
                        hit = (size, {'name': name, 'uid': uid or self.known.get(key), 'start': start})
                        break
                    if key in self.known and (len(key.split()) >= 2 or suffixed):
                        hit = (size, {'name': raw.rstrip('.,'), 'uid': self.known[key], 'start': start})
                        break
                    words = raw.split()
                    if suffixed and 2 <= len(words) <= 6 and all(w[0].isupper() or w[0].isdigit() or w in ('&', 'of', 'de') for w in words) \
                            and not words[0].lower() in ('the', 'our', 'we', 'this', 'such', 'each', 'other', 'certain', 'these', 'its'):
                        hit = (size, {'name': raw.rstrip('.,'), 'uid': None, 'start': start})
                        break
            if hit:
                found.append(hit[1])
                index += hit[0]
            else:
                index += 1
        return found


def _role(sentence: str) -> str:
    lowered = sentence.lower()
    if 'foundr' in lowered:
        return 'foundry'
    if re.search(r'contract manufactur|assembl', lowered):
        return 'contract_manufacturer'
    if re.search(r'licens', lowered):
        return 'licensor'
    if 'distribut' in lowered:
        return 'distributor'
    return 'supplier'


def extract(sentences: Iterable[str], matcher: OrgMatcher, *, self_uid: str, self_names: Iterable[str] = ()) -> List[Dict[str, Any]]:
    """Relationships named in 10-K sentences: [{'kind' (supplier, customer, competitor, partner), 'name', 'uid', 'role', 'single_source', 'revenue_share', 'excerpt'}].

    One result per (kind, organisation): the first sentence that names it.
    """
    own = {name_key(name) for name in self_names}
    out: Dict[Tuple[str, str], Dict[str, Any]] = {}

    def add(kind: str, org: Dict[str, Any], sentence: str, **extra: Any) -> None:
        if org['uid'] == self_uid or name_key(org['name']) in own:
            return
        key = (kind, org['uid'] or name_key(org['name']))
        out.setdefault(key, {'kind': kind, 'name': org['name'], 'uid': org['uid'], 'excerpt': sentence[:600], **extra})

    for sentence in sentences:
        customer = CUSTOMER.search(sentence)
        if customer:
            for org in matcher.find(customer.group('names')):
                add('customer', org, sentence, revenue_share=round(float(customer.group('pct')) / 100, 4))
            continue
        orgs = matcher.find(sentence)
        if not orgs:
            continue
        if COMPETITOR.search(sentence):
            after = COMPETITOR.search(sentence).start()
            for org in orgs:
                if org['start'] >= after:
                    add('competitor', org, sentence)
        elif SUPPLIER.search(sentence) and not CUSTOMER_HINT.search(sentence):  # 'sales to … contract manufacturers' describes customers
            single = bool(re.search(r'\b(sole|single)[- ]source', sentence, re.I))
            for org in orgs:
                add('supplier', org, sentence, role=_role(sentence), single_source=single)
        elif CUSTOMER_LIST.search(sentence):
            after = CUSTOMER_LIST.search(sentence).start()
            for org in orgs:
                if org['start'] >= after:
                    add('customer', org, sentence)
        elif PARTNER.search(sentence):
            for org in orgs:
                add('partner', org, sentence)
    return list(out.values())
