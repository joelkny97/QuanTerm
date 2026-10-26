"""Routing in code: tickers, the analysis window and the intent are read from the question by rules, never by the model."""
from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any, Dict, List, Optional

from quanterm.core.instruments import validate_symbol

from .. import guardrails

INTENTS = ('lookup', 'compare', 'news', 'calculate', 'financials', 'price_move', 'research')
MAX_SYMBOLS = 6

MOVE_WORDS = re.compile(r'\b(why|move[sd]?|moving|drop(?:ped|s)?|fell|fall(?:ing|s)?|plunge[sd]?|crash(?:ed)?|sell-?off|rall(?:y|ied|ies)|jump(?:ed|s)?|'
                        r'surge[sd]?|soar(?:ed|s)?|spike[sd]?|tank(?:ed|s)?|slump(?:ed|s)?|price action)\b', re.I)
ANALYSIS_WORDS = re.compile(r'\b(explain|analy[sz]e|analysis|review|assess|evaluate|break\s*down|deep\s*dive|how\s+healthy|any\s+good|strengths?|'
                            r'health|healthy|fundamentals|fundamental\s+analysis|solvency|liquidity|financial\s+(?:position|strength|condition|standing)|'
                            r'weakness(es)?|outlook|what\s+drove|story|step\s+by\s+step|thorough)\b', re.I)
NEWS_WORDS = re.compile(r'\b(news|headlines?|sentiment|latest|what(\'s|\s+is)\s+happening|announce[ds]?|rumou?rs?|social|reddit|stocktwits|press)\b', re.I)
FUND_WORDS = re.compile(r'\b(revenue|sales|earnings|eps|income|profit|margins?|cash\s*flow|capex|debt|balance\s+sheet|financials?|fundamentals?|'
                        r'guidance|dividends?|growth|book\s+value|assets|liabilities|shares\s+outstanding)\b', re.I)
OPTIONS_WORDS = re.compile(r'\b(options?|implied\s+vol(atility)?|iv\b|skew|put[/\s-]call|gamma|open\s+interest)\b', re.I)
GRAPH_WORDS = re.compile(r'\b(suppliers?|customers?|board|directors?|ceo|cfo|executives?|management|subsidiar(y|ies)|holders?|owns?|ownership|'
                         r'competitors?|peers?|supply\s+chain|parent)\b', re.I)
EVENT_WORDS = re.compile(r'\b(earnings\s+date|next\s+earnings|events?|filings?|8-?k|10-?[kq]|split|ex-?dividend)\b', re.I)
STOPWORDS = {'I', 'A', 'AN', 'THE', 'AND', 'OR', 'OF', 'IN', 'ON', 'TO', 'FOR', 'WHY', 'HOW', 'WHAT', 'IS', 'ARE', 'DID', 'DO', 'EPS', 'PE', 'P', 'E', 'YTD', 'YOY',
             'QOQ', 'TTM', 'CEO', 'CFO', 'USD', 'ETF', 'IPO', 'SEC', 'AI', 'GDP', 'CPI', 'FED', 'Q1', 'Q2', 'Q3', 'Q4', 'FY', 'EBIT', 'EBITDA', 'ROE', 'ROA',
             'FCF', 'US', 'EU', 'UK', 'VS', 'IV', 'CAGR', 'API', 'OK', 'IT', 'MY', 'ME', 'AM', 'PM', 'S', 'NYSE', 'ATH', 'YES', 'NO'}


def find_symbols(question: str) -> List[str]:
    found: List[str] = re.findall(r'\$([A-Za-z][A-Za-z.\-]{0,9})', question or '')
    found += [token for token in re.findall(r'(?<![A-Za-z0-9$])([A-Z]{1,5}(?:\.[A-Z])?|\^[A-Z]{2,6}|[A-Z]{6}=X|[A-Z]{2,5}-USD)(?![A-Za-z0-9])', question or '')
              if token not in STOPWORDS]
    out: List[str] = []
    for token in found:
        try:
            symbol = validate_symbol(token)
        except ValueError:
            continue
        if symbol not in out:
            out.append(symbol)
    return out[:MAX_SYMBOLS] or lowercase_symbols(question)


# Common English words that are also tickers: never read as a ticker when written in lowercase.
COMMON = set("""a i am an and are as at be big by can car cat do dog eat for fun go good has he how if in is it its key low lot man me
my new no not now of off oil on one or our out own pay run see she so sun the to too two up us was way we who why win yes you all any
app art bit box buy cash city cost day dear deep easy edge else ever fast fit flow free gain gold grow hold home hope huge idea info
item just keep kind last life like live long love main make many meet more most move much must name near need next nice note okay
once only open over part past peak plan play plus post rare real rest rich ride rise safe sale same save sell send ship shop show
sign site size slow soon star stay step stop sure take talk tech tell term than that them then they this time tool tree true turn
type unit used very view wait want well what when will wish with word work year your about above after again also back been best
both call came come could each even find from give good have here high into know look made make most much only other over said should
some such than their there these thing think those under very want were which while would company stock stocks shares price health
fundamentals financial financials""".split())
_known: Optional[set] = None


def known_tickers() -> set:
    """US tickers from the SEC list (cached for a week); empty when SEC is not configured or unreachable."""
    global _known
    if _known is None:
        try:
            from quanterm.fundamentals.sec import SecClient
            _known = set(SecClient().tickers())
        except Exception:
            _known = set()
    return _known


def lowercase_symbols(question: str) -> List[str]:
    """Tickers typed in lowercase ("ttwo fundamentals"), only when they are real US tickers and not common words."""
    words = [word for word in re.findall(r'(?<![\w$])[a-z]{2,5}(?![\w])', question or '') if word not in COMMON]
    if not words:
        return []
    known = known_tickers()
    return [word.upper() for word in words if word.upper() in known][:1]


def find_symbol(question: str) -> Optional[str]:
    symbols = find_symbols(question)
    return symbols[0] if symbols else None


def find_window(question: str, today: Optional[date] = None) -> Dict[str, str]:
    """Analysis window from the question: ISO dates, 'last N days/weeks/months', today/this week/month/quarter/year, YTD; default one month."""
    today = today or date.today()
    text = (question or '').lower()
    dates = re.findall(r'\b(\d{4}-\d{2}-\d{2})\b', text)
    if len(dates) >= 2:
        start, end = sorted(dates[:2])
        return {'start': start, 'end': end, 'label': f'{start} to {end}'}
    if len(dates) == 1:
        day = date.fromisoformat(dates[0])
        return {'start': (day - timedelta(days=5)).isoformat(), 'end': min(today, day + timedelta(days=5)).isoformat(), 'label': f'around {dates[0]}'}
    found = re.search(r'\b(?:last|past)\s+(\d{1,3})\s+(day|week|month|year)s?\b', text)
    if found:
        size = {'day': 1, 'week': 7, 'month': 30, 'year': 365}[found.group(2)] * int(found.group(1))
        return {'start': (today - timedelta(days=size)).isoformat(), 'end': today.isoformat(), 'label': found.group(0)}
    for words, days, label in ((('today', 'yesterday'), 5, 'the last few sessions'), (('this week', 'last week', 'past week'), 10, 'the last two weeks'),
                               (('this quarter', 'last quarter', 'past quarter', '3 months', 'three months'), 92, 'the last three months'),
                               (('this year', 'last year', 'past year', '12 months', 'twelve months'), 365, 'the last year')):
        if any(word in text for word in words):
            return {'start': (today - timedelta(days=days)).isoformat(), 'end': today.isoformat(), 'label': label}
    if 'ytd' in text or 'year to date' in text:
        return {'start': date(today.year, 1, 1).isoformat(), 'end': today.isoformat(), 'label': 'year to date'}
    return {'start': (today - timedelta(days=31)).isoformat(), 'end': today.isoformat(), 'label': 'the last month'}


def choose_intent(question: str, *, refs: List[Any], symbols: List[str], requested: Optional[str] = None) -> str:
    """The route, by rules: an explicit request, a calculation, saved work, comparisons, price moves, analyses, news, then quick lookups."""
    if requested in INTENTS:
        return requested
    if guardrails.parse_calculation(question):
        return 'calculate'
    if refs:
        return 'research'
    if len(symbols) >= 2:
        return 'compare'
    if MOVE_WORDS.search(question):
        return 'price_move'
    if ANALYSIS_WORDS.search(question):
        return 'financials'
    if NEWS_WORDS.search(question):
        return 'news'
    return 'lookup'


LABELS = {'lookup': 'quick answer', 'compare': 'comparison', 'news': 'news', 'calculate': 'calculation', 'financials': 'financial analysis',
          'price_move': 'price move', 'research': 'saved research review', 'refuse': 'out of scope', 'clarify': 'needs a ticker'}


# Follow-ups within a conversation (code, not the model) ----------------------------------------------------------------
FOLLOW_UP = re.compile(r'^\s*(and|what\s+about|how\s+about|same\s+for|now|also|then)\b', re.I)
PRONOUN = re.compile(r"\b(it|its|it's|that|this|them|they|their|those|these|the\s+stock|the\s+company|the\s+same|both)\b", re.I)
REF_PRONOUN = re.compile(r'\b(the|that|this|my)\s+(run|backtest|session|model|forecast|result|strategy)\b', re.I)
COMPARE_WORDS = re.compile(r'\b(compare[ds]?|versus|vs\.?|against)\b', re.I)
REPEATABLE = ('lookup', 'financials', 'price_move', 'news')


def resolve_followup(question: str, context: Dict[str, Any], *, symbol: Optional[str] = None) -> Dict[str, Any]:
    """Tickers, intent, window and saved work for a question, using the thread's previous turn when the question refers back.

    - "and MSFT?" / "what about MSFT" (short): the previous intent (and window) for the new ticker.
    - No ticker but "it", "its", "them"…, or a short follow-up: the previous tickers (and window for "why that drop?").
    - "compare it with AMD": the previous ticker plus the new one.
    - "that run" / "the backtest": the saved work attached before.
    The page's focus ticker wins over the conversation; tickers in the question win over both.
    """
    found = find_symbols(question)
    out: Dict[str, Any] = {'symbols': found or ([symbol] if symbol else []), 'intent': None, 'window': None, 'refs': [], 'note': ''}
    if not context:
        return out
    previous = [item for item in context.get('symbols') or [] if item]
    explicit_window = find_window(question)['label'] != 'the last month' or 'month' in question.lower()
    from .. import references
    if REF_PRONOUN.search(question) and context.get('refs') and not references.find(question):
        out['refs'] = [{'kind': ref['kind'], 'id': ref['id']} for ref in context['refs']]
        out['note'] = 'saved work from earlier: ' + ', '.join(ref.get('title') or ref['id'][:8] for ref in context['refs'])
    if found:
        if COMPARE_WORDS.search(question) and PRONOUN.search(question) and previous:
            out['symbols'] = list(dict.fromkeys(previous + found))[:MAX_SYMBOLS]
            out['note'] = f"compared with {', '.join(previous)} from earlier"
        elif FOLLOW_UP.search(question) and len(question.split()) <= 6 and context.get('intent') in REPEATABLE:
            out['intent'] = context['intent']
            if context['intent'] == 'price_move' and not explicit_window:
                out['window'] = context.get('window')
            out['note'] = f"follow-up: the same {LABELS[context['intent']]} for {', '.join(found)}"
        return out
    if symbol or not previous:
        return out
    short = len(question.split()) <= 6
    if PRONOUN.search(question) or FOLLOW_UP.search(question) or short:
        out['symbols'] = previous if context.get('intent') == 'compare' else previous[:1]
        if MOVE_WORDS.search(question) and context.get('window') and not explicit_window:
            out['window'] = context['window']
        out['note'] = (out['note'] + '; ' if out['note'] else '') + f"{', '.join(out['symbols'])} from the earlier question"
    return out
