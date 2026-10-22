"""Universe ids, identifier aliases and company-name matching."""
from __future__ import annotations

import re
from typing import Dict, Iterable, List, Optional, Tuple

SCHEMES = ('ticker', 'cik', 'cusip', 'isin', 'lei', 'series', 'class', 'name')


def cik_uid(cik: int | str) -> str:
    return f'cik:{int(cik)}'


def series_uid(series: str) -> str:
    return f'series:{series.strip().upper()}'


def ticker_uid(symbol: str) -> str:
    return f'ticker:{symbol.strip().upper()}'


def lei_uid(lei: str) -> str:
    return f'lei:{lei.strip().upper()}'


def cusip_of_isin(isin: str) -> Optional[str]:
    """US and Canadian ISINs embed the 9-character CUSIP."""
    isin = isin.strip().upper()
    return isin[2:11] if len(isin) == 12 and isin[:2] in ('US', 'CA') else None


def alias(scheme: str, value: str) -> str:
    """Normalized alias key, e.g. ``cusip:037833100``; names are normalized like ``name_key``."""
    if scheme not in SCHEMES:
        raise ValueError(f'unknown identifier scheme {scheme}')
    value = name_key(value) if scheme == 'name' else value.strip().upper()
    if scheme == 'cik':
        value = str(int(value))
    if scheme == 'cusip':
        value = value[:9]
    return f'{scheme}:{value}'


def parse_query(text: str) -> List[str]:
    """Alias keys a free-text query could mean, most specific first (``0000320193`` → cik, ``037833100`` → cusip…)."""
    text = text.strip()
    if ':' in text and text.split(':', 1)[0].lower() in SCHEMES + ('ticker',):
        scheme, value = text.split(':', 1)
        return [alias(scheme.lower(), value)]
    upper = text.upper()
    keys = []
    if text.isdigit():
        keys.append(alias('cik', text))
    if re.fullmatch(r'[0-9A-Z]{8}[0-9]', upper) and not upper.isalpha():
        keys.append(alias('cusip', upper))
    if re.fullmatch(r'[A-Z]{2}[0-9A-Z]{9}[0-9]', upper):
        keys.append(alias('isin', upper))
    if re.fullmatch(r'[0-9A-Z]{18}[0-9]{2}', upper):
        keys.append(alias('lei', upper))
    if re.fullmatch(r'S[0-9]{9}', upper):
        keys.append(alias('series', upper))
    if re.fullmatch(r'C[0-9]{9}', upper):
        keys.append(alias('class', upper))
    if re.fullmatch(r'\^?[A-Z0-9][A-Z0-9.\-]{0,19}(=[XF])?', upper):
        keys.append(alias('ticker', upper))
    if len(text) >= 3:
        keys.append(alias('name', text))
    return keys


# Words that do not distinguish one company from another, and 13F's abbreviations of the ones that do.
SUFFIXES = {'inc', 'incorporated', 'corp', 'corporation', 'co', 'company', 'ltd', 'limited', 'plc', 'llc', 'lp', 'l', 'p', 'sa', 'nv', 'ag', 'se', 'the',
            'holdings', 'holding', 'hldgs', 'hldg', 'group', 'grp', 'com', 'new', 'del', 'de', 'md', 'nj', 'ny', 'cl', 'class', 'a', 'b', 'c', 'shs', 'ord',
            'adr', 'ads', 'sponsored', 'spon', 'reit'}
ABBREVIATIONS = {'finl': 'financial', 'fin': 'financial', 'svcs': 'services', 'svc': 'service', 'intl': 'international', 'int': 'international',
                 'technologies': 'technology', 'tech': 'technology', 'techs': 'technology', 'sys': 'systems', 'mgmt': 'management', 'pptys': 'properties',
                 'ppty': 'property', 'tr': 'trust', 'bancorporation': 'bancorp', 'natl': 'national', 'amer': 'american', 'pharmaceuticals': 'pharmaceutical',
                 'pharmaceutcl': 'pharmaceutical', 'pharma': 'pharmaceutical', 'labs': 'laboratories', 'lab': 'laboratories', 'comm': 'communications',
                 'communication': 'communications', 'commun': 'communications', 'inds': 'industries', 'ind': 'industries', 'ent': 'entertainment',
                 'entmt': 'entertainment', 'hlth': 'health', 'hlthcare': 'healthcare', 'resh': 'research', 'res': 'resources', 'mfg': 'manufacturing',
                 'elec': 'electric', 'energies': 'energy', 'ctls': 'controls', 'semiconductors': 'semiconductor', 'solutions': 'solution', 'brands': 'brand',
                 'airls': 'airlines', 'cos': 'companies', 'co.s': 'companies', 'pac': 'pacific', 'cmnty': 'community', 'utils': 'utilities', 'util': 'utilities', 'bk': 'bank', 'invt': 'investment', 'invts': 'investments', 'stores': 'store', 'motors': 'motor', '&': 'and'}


def name_key(name: str) -> str:
    """Company name reduced to the words that identify it: 'Apple Inc.' and 'APPLE INC' → 'apple'."""
    text = re.sub(r'/[a-z]{2,3}/?$', ' ', name.lower())  # EDGAR state tags such as /DE/
    text = re.sub(r'(?<=[a-z0-9])&(?=[a-z0-9])', '', text.replace('’', "'"))  # S&P → sp, AT&T → att
    text = text.replace('&', ' and ').replace("'", '')
    text = re.sub(r'\b(and|&) (its |their )?(affiliates|subsidiaries|consolidated subsidiaries)\b', ' ', text)
    text = re.sub(r'\b(n\.\s?v|s\.\s?a|a\.\s?g|s\.\s?e|p\.\s?l\.\s?c|l\.\s?p)\.?(?=\s|$)', ' ', text)  # N.V., S.A., A.G., P.L.C.
    text = re.sub(r'\bpublic (limited )?(company|co)\b|\bpublic ltd\b', ' ', text)
    text = re.sub(r'\b(cap(ital)? stk|capital stock|common stock|com stk|com new|ord shs|sub vtg|non vtg|unit ben int|sh ben int)\b', ' ', text)
    words = [ABBREVIATIONS.get(word, word) for word in re.findall(r'[a-z0-9]+', text)]
    core = [word for word in words if word not in SUFFIXES and word != 'and']
    return ' '.join(core or words)


class NameIndex:
    """Matches on normalized names: exact, then ignoring spaces, then a unique prefix (13F truncates names).

    Names shared by several entities are ambiguous and never match.
    """

    def __init__(self, entries: Iterable[Tuple[str, str]] = ()) -> None:
        self.found: Dict[str, Optional[str]] = {}
        self.compact: Dict[str, Optional[str]] = {}
        for name, uid in entries:
            self.add(name, uid)
        self._sorted: Optional[List[str]] = None

    @staticmethod
    def _put(table: Dict[str, Optional[str]], key: str, uid: str) -> None:
        table[key] = None if key in table and table[key] != uid else uid

    def add(self, name: str, uid: str) -> None:
        key = name_key(name)
        if not key:
            return
        self._put(self.found, key, uid)
        self._put(self.compact, key.replace(' ', ''), uid)
        self._sorted = None

    def match(self, name: str) -> Optional[str]:
        key = name_key(name)
        if not key:
            return None
        if key in self.found:
            return self.found[key]
        if key.replace(' ', '') in self.compact:
            return self.compact[key.replace(' ', '')]
        words = key.split()
        if len(words) >= 2 and len(key) >= 12:
            # Truncated names: drop a cut-off last word and accept the one company whose name starts with the rest.
            stem = ' '.join(words[:-1]) if len(words[-1]) <= 3 else key
            if self._sorted is None:
                self._sorted = sorted(self.found)
            from bisect import bisect_left
            start = bisect_left(self._sorted, stem)
            hits = set()
            for candidate in self._sorted[start:start + 6]:
                if not candidate.startswith(stem):
                    break
                hits.add(self.found[candidate])
            if len(hits) == 1:
                return hits.pop()
        return None


PERSON_NOISE = {'mr', 'ms', 'mrs', 'dr', 'jr', 'sr', 'ii', 'iii', 'iv', 'phd', 'md', 'esq', 'cpa'}


def person_key(name: str, *, filer_order: bool = False) -> str:
    """'last:first-initial', so 'COOK TIMOTHY D' (Form 4 order, ``filer_order``) and 'Tim Cook' or 'Mr. Cook' (proxy order) can be matched.

    The initial is empty when only a surname is known ('Mr. Cook' → 'cook:').
    """
    tokens = [token for token in re.findall(r"[a-z][a-z'-]*", name.lower().replace('’', "'")) if token not in PERSON_NOISE and len(token) > 1]
    if not tokens:
        return ''
    last, first = (tokens[0], tokens[1] if len(tokens) > 1 else '') if filer_order else (tokens[-1], tokens[0] if len(tokens) > 1 else '')
    return f'{last}:{first[:1]}'
