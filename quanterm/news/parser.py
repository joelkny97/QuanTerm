"""Read a headline or post like a trader: tickers, sentiment, price action, events and industries.

Rules, not a language model: transparent and fast, good enough to aggregate thousands
of items. Sentiment uses a finance lexicon (earnings, analyst and trading slang) with
negation (``not``, ``no``, ``never`` … flip the next three words) and returns a score in
[-1, 1]. Provider labels (StockTwits bullish/bearish) override the lexicon when present.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional, Set

POSITIVE = {
    'beat', 'beats', 'surge', 'surges', 'soar', 'soars', 'rally', 'rallies', 'jump', 'jumps', 'gain', 'gains', 'rise', 'rises', 'record', 'upgrade',
    'upgrades', 'upgraded', 'outperform', 'buy', 'strong', 'growth', 'profit', 'bullish', 'breakout', 'moon', 'mooning', 'rip', 'ripping', 'calls',
    'raises', 'raised', 'boost', 'boosts', 'lift', 'lifts', 'hopes', 'tops', 'exceeds', 'expands', 'approval', 'approved', 'wins', 'win', 'squeeze', 'higher', 'up', 'green',
    'undervalued', 'accumulate', 'overweight', 'buyback', 'dividend', 'partnership', 'launch', 'launches', 'optimistic', 'rebound', 'recovers',
    'jumped', 'rose', 'surged', 'soared', 'rallied', 'gained', 'climbed', 'climbs', 'beating', 'topped', 'rebounds', 'rebounded',
}
NEGATIVE = {
    'miss', 'misses', 'missed', 'plunge', 'plunges', 'drop', 'drops', 'fall', 'falls', 'sink', 'sinks', 'slump', 'slumps', 'tumble', 'tumbles', 'crash',
    'downgrade', 'downgrades', 'downgraded', 'underperform', 'sell', 'weak', 'loss', 'losses', 'bearish', 'puts', 'dump', 'dumping', 'cuts', 'cut',
    'lawsuit', 'probe', 'investigation', 'recall', 'fraud', 'warning', 'warns', 'lower', 'lowers', 'down', 'red', 'overvalued', 'underweight', 'bankruptcy',
    'layoffs', 'fine', 'fined', 'delay', 'delayed', 'halt', 'halted', 'slowdown', 'concerns', 'fears', 'risk', 'decline', 'declines', 'pessimistic', 'short',
    'fell', 'dropped', 'plunged', 'slid', 'sank', 'tumbled', 'warned', 'declined', 'missing', 'slashed', 'slashes', 'sued', 'selloff', 'sell-off',
}
NEGATIONS = {'not', 'no', 'never', "n't", 'without', 'hardly'}
EVENTS = {
    'earnings': r'\b(earnings|eps|quarterly results|q[1-4] results|revenue (?:beat|miss)|guidance)\b',
    'analyst': r'\b(upgrade[sd]?|downgrade[sd]?|price target|initiat(?:es|ed) coverage|overweight|underweight|outperform|underperform)\b',
    'merger': r'\b(merger|acquisition|acquire[sd]?|buyout|takeover|deal to buy)\b',
    'legal': r'\b(lawsuit|sued|probe|investigation|antitrust|sec charges|settlement|fined)\b',
    'product': r'\b(launch(?:es|ed)?|unveil[s]?|new product|release[sd]?|recall[s]?)\b',
    'capital': r'\b(buyback|repurchase|dividend|offering|stock split|share sale)\b',
    'regulatory': r'\b(fda|approval|approved|clearance|regulator[sy]?|tariff[s]?|sanction[s]?)\b',
    'management': r'\b(ceo|cfo|steps down|resign[s]?|appoint[s]?|hires?)\b',
    'options_flow': r'\b(unusual (?:options|activity)|sweep[s]?|call buying|put buying|open interest|flow)\b',
}
INDUSTRIES = {
    'semiconductors': r'\b(chip[s]?|semiconductor[s]?|gpu[s]?|foundry|wafer[s]?)\b',
    'ai': r'\b(ai|artificial intelligence|llm[s]?|machine learning|data cent(?:er|re)s?)\b',
    'banks': r'\b(bank[s]?|lender[s]?|deposits|net interest)\b',
    'energy': r'\b(oil|crude|natural gas|opec|refin(?:er|ing)|drilling)\b',
    'autos_ev': r'\b(ev[s]?|electric vehicle[s]?|automaker[s]?|deliveries)\b',
    'biotech_pharma': r'\b(biotech|pharma|drug|trial[s]?|fda)\b',
    'retail': r'\b(retail(?:er[s]?)?|consumer spending|same-store sales)\b',
    'software_cloud': r'\b(cloud|saas|software|subscription[s]?)\b',
    'crypto': r'\b(bitcoin|crypto(?:currency)?|ethereum|blockchain)\b',
    'rates_macro': r'\b(fed|federal reserve|rate cut[s]?|rate hike[s]?|inflation|cpi|treasury yields?|jobs report)\b',
}
STOPWORDS = {'A', 'I', 'AI', 'IT', 'ALL', 'ARE', 'FOR', 'NEW', 'NOW', 'ONE', 'BIG', 'CEO', 'CFO', 'EPS', 'IPO', 'ETF', 'USA', 'US', 'UK', 'EU', 'GDP', 'CPI',
             'FDA', 'SEC', 'FED', 'DD', 'YOLO', 'ATH', 'IMO', 'OTM', 'ITM', 'EV', 'Q1', 'Q2', 'Q3', 'Q4', 'TV', 'PM', 'AM', 'ON', 'OR', 'SO', 'BE', 'GO', 'AT', 'BY'}
INDEX_CODES = {'DOWI', 'IUXX', 'SPX', 'NDX', 'RUT', 'VIX', 'DJI', 'COMP'}
CASHTAG = re.compile(r'\$([A-Za-z]{1,6}(?:\.[A-Za-z])?)\b')
WORD = re.compile(r"[a-z']+|n't")
PERCENT = re.compile(r'(?P<verb>up|down|rises?|rose|falls?|fell|gains?|gained|loses|lost|jumps?|jumped|drops?|dropped|surges?|surged|plunges?|plunged|'
                     r'climbs?|climbed|slides?|slid|rall(?:y|ies|ied)|tumbles?|tumbled|soars?|soared|sinks?|sank|\+|-|−)?\s*(?P<value>\d+(?:\.\d+)?)\s?%', re.I)
OPTION = re.compile(r'\$?(?P<strike>\d{1,5}(?:\.\d+)?)\s?(?P<right>c|p|calls?|puts?)\b', re.I)
LEVEL = re.compile(r'\b(?P<verb>breaks?(?: out)?(?: above)?|breaks? below|reclaims?|holds?|tests?|rejected at|support at|resistance at)\s+\$?(?P<level>\d{1,5}(?:\.\d+)?)\b', re.I)
UP_VERBS = {'up', '+'} | {f'{stem}{end}' for stem in ('rise', 'gain', 'jump', 'surge', 'climb', 'soar') for end in ('', 's', 'd', 'ed')} | {'rose', 'rally', 'rallies', 'rallied'}
DOWN_VERBS = {'down', '-', '−', 'fell', 'lost', 'loses', 'slid', 'sank'} | {f'{stem}{end}' for stem in ('fall', 'drop', 'plunge', 'slide', 'tumble', 'sink') for end in ('', 's', 'd', 'ed', 'ped')}


def tickers(text: str, known: Optional[Set[str]] = None, names: Optional[Dict[str, str]] = None) -> List[str]:
    """Cashtags always; bare uppercase words when they are known symbols (not common acronyms); company names when given."""
    found = {match.upper() for match in CASHTAG.findall(text)}
    for name, symbol in (names or {}).items():
        # Proper nouns only: "Target" the company, not "the target"; "Apple", not "apple pie".
        for match in re.finditer(rf'\b{re.escape(name)}\b', text, re.I):
            if match.group(0)[0].isupper():
                found.add(symbol)
                break
    if known:
        for word in re.findall(r'\b[A-Z]{2,5}\b', text):
            if word in known and word not in STOPWORDS:
                found.add(word)
    # Index and crypto codes from social platforms (DOWI, XCN.X) are not company tickers.
    found = {symbol for symbol in found if not symbol.endswith('.X') and symbol not in INDEX_CODES}
    return sorted(found - STOPWORDS) if not known else sorted(found)


def sentiment(text: str) -> float:
    words = WORD.findall(text.lower())
    score, hits, flip = 0, 0, 0
    for word in words:
        if word in NEGATIONS:
            flip = 3
            continue
        polarity = (word in POSITIVE) - (word in NEGATIVE)
        if polarity:
            score += -polarity if flip else polarity
            hits += 1
        flip = max(0, flip - 1)
    return 0.0 if not hits else max(-1.0, min(1.0, score / (hits + 1)))


def price_action(text: str) -> List[Dict[str, Any]]:
    """Percent moves, option strikes and price levels mentioned in the text."""
    out: List[Dict[str, Any]] = []
    for match in PERCENT.finditer(text):
        verb = (match.group('verb') or '').lower()
        direction = 'up' if verb in UP_VERBS else 'down' if verb in DOWN_VERBS else None
        out.append({'type': 'move', 'percent': float(match.group('value')), 'direction': direction})
    for match in OPTION.finditer(text):
        right = match.group('right').lower()
        out.append({'type': 'option', 'strike': float(match.group('strike')), 'right': 'call' if right.startswith('c') else 'put'})
    for match in LEVEL.finditer(text):
        out.append({'type': 'level', 'level': float(match.group('level')), 'verb': match.group('verb').lower()})
    return out[:10]


def matches(patterns: Dict[str, str], text: str) -> List[str]:
    return [name for name, pattern in patterns.items() if re.search(pattern, text, re.I)]


def company_names(titles: Dict[str, str]) -> Dict[str, str]:
    """{'NVDA': 'NVIDIA CORP'} → {'nvidia': 'NVDA'}: the leading name word(s) without legal suffixes (needs ≥ 4 letters)."""
    suffixes = r'\b(inc|corp|corporation|co|company|ltd|plc|holdings?|group|class [a-z]|the|n\.?v|s\.?a|ag|se|/de|/new)\b\.?'
    out = {}
    for symbol, title in titles.items():
        cleaned = re.sub(r'[^a-z0-9& ]', ' ', re.sub(suffixes, ' ', title.lower())).split()
        if not cleaned or len(cleaned[0]) < 4:
            continue
        if cleaned[0] not in GENERIC or len(cleaned) == 1:
            if cleaned[0] not in GENERIC:
                out[cleaned[0]] = symbol
            continue
        # Generic first word: require the fuller name ("home depot", "bank of montreal").
        words = cleaned[:3] if len(cleaned) > 2 and cleaned[1] in ('of', '&', 'and') else cleaned[:2]
        out[' '.join(words)] = symbol
    return out


GENERIC = {
    'american', 'america', 'general', 'united', 'first', 'national', 'international', 'global', 'north', 'south', 'west', 'east', 'western', 'eastern',
    'northern', 'southern', 'central', 'great', 'royal', 'home', 'bank', 'canadian', 'morgan', 'pacific', 'atlantic', 'energy', 'health', 'capital',
    'financial', 'digital', 'public', 'texas', 'marathon', 'simon', 'williams', 'johnson', 'target', 'block', 'match', 'ball', 'gold', 'micron', 'state',
    'street', 'trust', 'union', 'electric', 'power', 'life', 'data', 'service', 'services', 'world', 'industries', 'systems', 'technologies', 'brands',
    'church', 'progressive', 'travelers', 'regions', 'citizens', 'fifth', 'arch', 'chubb', 'aflac', 'prudential', 'principal', 'equity', 'realty', 'public',
}


def analyze(item: Dict[str, Any], known: Optional[Set[str]] = None, names: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """Return the item with ``tickers``, ``sentiment``, ``direction``, ``price_action``, ``events`` and ``industries``."""
    text = f"{item.get('title', '')}. {item.get('summary', '')}"
    score = sentiment(text)
    label = item.get('provider_sentiment')
    if label in ('bullish', 'bearish'):
        score = 0.6 if label == 'bullish' else -0.6
    mentioned = sorted(set(item.get('symbols') or []) | set(tickers(text, known, names)))
    return {**item, 'tickers': mentioned, 'sentiment': round(score, 3),
            'direction': 'bullish' if score > 0.15 else 'bearish' if score < -0.15 else 'neutral',
            'price_action': price_action(text), 'events': matches(EVENTS, text), 'industries': matches(INDUSTRIES, text)}


def analyze_all(items: Iterable[Dict[str, Any]], known: Optional[Set[str]] = None, names: Optional[Dict[str, str]] = None) -> List[Dict[str, Any]]:
    return [analyze(item, known, names) for item in items]
