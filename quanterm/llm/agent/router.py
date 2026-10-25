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
    return out[:MAX_SYMBOLS]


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
