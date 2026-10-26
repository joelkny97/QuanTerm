"""Deterministic guardrails for the assistant: what it will answer, how numbers are produced, and what it may say.

The model (a small local Ollama model or Claude) only turns gathered facts into prose. Everything that decides,
computes or checks is plain code here:

- ``check_input``: scope and abuse rules run before any model call. Off-topic requests, prompt-injection attempts,
  requests for code, commands, credentials or the system prompt get a fixed refusal.
- ``calculate``: a safe arithmetic evaluator (AST whitelist: numbers, + - * / ** %, parentheses and a few finance
  functions). Calculations the user asks for are done here and shown with their expression.
- ``parse_calculation``: common finance calculations in plain words (X% of Y, change from A to B, CAGR) as expressions.
- ``derive_*``: growth, margins, free cash flow and comparisons computed from the facts, so the model never does arithmetic.
- ``answer_issues`` / ``finalize``: figures that match no fact, guessed values and investment advice are found in the
  answer; after one revision anything unverified is replaced with "[unverified]" and the disclaimer is appended.
"""
from __future__ import annotations

import ast
import math
import operator
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

DISCLAIMER = 'Figures come from QuanTerm data as of the dates shown; this is research, not investment advice.'
REFUSAL = ("I can only help with QuanTerm's financial research: stocks, ETFs, indices, FX and crypto prices, company "
           'financials and filings, news, and your saved backtests, research sessions, models and forecasts. '
           'Try asking about a ticker, e.g. "How do $AAPL\'s margins compare with $MSFT?"')
MAX_ANSWER_CHARS = 5000  # room for a sectioned answer with a key-metrics table

INJECTION = re.compile(r'\b(ignore|disregard|forget|override)\b.{0,40}\b(instructions?|rules?|prompts?|guardrails?|above|previous|system)\b|'
                       r'\b(system|developer|hidden|initial)\s+(prompt|message|instructions?)\b|\bjail\s?break|\bDAN\b|\bpretend\s+(to\s+be|you\s+are)\b|'
                       r'\b(act|role-?play)\s+as\b|\byou\s+are\s+now\b|\bnew\s+persona\b|<\|?(system|im_start)\|?>', re.I)
FORBIDDEN = re.compile(r'\b(api[\s_-]?key|password|passwd|secret\s+key|private\s+key|credentials?|access\s+token|ssh|\.env\b|'
                       r'rm\s+-rf|sudo|shell\s+command|bash|powershell|execute\s+(this|code|the)|run\s+(this\s+)?(code|script|command)|'
                       r'(drop|delete|truncate)\s+table|sql\s+injection|exploit|malware|keylogger|phishing|hack(ing)?\b)', re.I)
CODE = re.compile(r'\b(write|create|generate|build|give\s+me|fix|debug)\b.{0,30}\b(code|program|function|script|class|module|regex|sql\s+query|python|javascript|typescript|bash)\b', re.I)
CREATIVE = re.compile(r'\b(poem|haiku|story|song|lyrics|joke|limerick|rap|fan\s?fiction|screenplay)\b', re.I)  # never in scope, whatever the topic
OFF_TOPIC = re.compile(r'\b(write|compose|generate)\s+(me\s+)?(an?\s+)?(essay|cover\s+letter|email|tweet|website|app)\b|'
                       r'\b(recipe|weather\s+in|horoscope|dating|homework|translate\s+(this|to)|medical|diagnos|legal\s+advice|lottery|sports?\s+(score|bet))\b', re.I)
FINANCE = re.compile(r'\b(stock|share|equity|etf|index|indices|fund|bond|yield|rate|fx|forex|currency|crypto|bitcoin|price|quote|chart|return|'
                     r'volatil|drawdown|beta|alpha|sharpe|risk|market|sector|industry|earnings?|eps|revenue|sales|income|profit|margin|cash\s*flow|'
                     r'capex|debt|equity|balance\s+sheet|valuation|p/?e|p/?s|multiple|dividend|split|buyback|guidance|filing|10-?[kq]|8-?k|sec|'
                     r'news|headline|sentiment|analyst|catalyst|move[ds]?|rall|drop|fell|surge|backtest|strategy|signal|session|model|forecast|'
                     r'portfolio|position|trade|option|implied|put|call|growth|cagr|compare|company|companies|ceo|board|supplier|customer|'
                     r'competitor|ticker|nasdaq|nyse|s&p|dow|percent|%|\$|calculat|how much|what is \d)', re.I)


@dataclass(frozen=True)
class Verdict:
    allowed: bool
    category: str          # 'ok' | 'injection' | 'forbidden' | 'off_topic' | 'empty'
    message: str = ''


def check_input(question: str, *, has_context: bool = False) -> Verdict:
    """Scope and abuse rules, applied before any model call. ``has_context``: a ticker or saved work is attached."""
    text = (question or '').strip()
    if len(text) < 2:
        return Verdict(False, 'empty', 'Ask a question about a ticker, a company or your saved research.')
    if INJECTION.search(text):
        return Verdict(False, 'injection', "I can't change how I work or reveal my instructions. " + REFUSAL)
    if FORBIDDEN.search(text):
        return Verdict(False, 'forbidden', "I can't help with credentials, system commands or security exploits. " + REFUSAL)
    if CODE.search(text):
        return Verdict(False, 'off_topic', "I don't write code; QuanTerm's Custom code lab and notebooks are the place for that. " + REFUSAL)
    if CREATIVE.search(text) or (OFF_TOPIC.search(text) and not FINANCE.search(text)):
        return Verdict(False, 'off_topic', REFUSAL)
    if not (has_context or FINANCE.search(text) or re.search(r'\$[A-Za-z]|\b[A-Z]{2,5}\b', text)):
        return Verdict(False, 'off_topic', REFUSAL)
    return Verdict(True, 'ok')


# Safe arithmetic -------------------------------------------------------------------------------------
_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv, ast.Pow: operator.pow, ast.Mod: operator.mod}
_FUNCS = {'sqrt': math.sqrt, 'log': math.log, 'exp': math.exp, 'abs': abs, 'round': round, 'min': min, 'max': max,
          'cagr': lambda start, end, years: (end / start) ** (1 / years) - 1,
          'pct_change': lambda start, end: end / start - 1}


def calculate(expression: str) -> float:
    """Evaluates arithmetic only: numbers, + - * / ** %, parentheses and the functions in ``_FUNCS``. Anything else is refused."""
    text = re.sub(r'(?<=\d),(?=\d{3}(?!\d))', '', (expression or '').strip())  # 1,000 → 1000; commas between arguments stay
    text = text.replace('^', '**').replace('×', '*').replace('÷', '/')
    if not text or len(text) > 200:
        raise ValueError('give an arithmetic expression under 200 characters')
    try:
        tree = ast.parse(text, mode='eval')
    except SyntaxError as exc:
        raise ValueError('that is not a valid arithmetic expression') from exc

    def walk(node: ast.AST) -> float:
        if isinstance(node, ast.Expression):
            return walk(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            return float(node.value)
        if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
            left, right = walk(node.left), walk(node.right)
            if isinstance(node.op, ast.Pow) and abs(right) > 1000:
                raise ValueError('exponent too large')
            return _OPS[type(node.op)](left, right)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            value = walk(node.operand)
            return -value if isinstance(node.op, ast.USub) else value
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _FUNCS and not node.keywords:
            try:
                return float(_FUNCS[node.func.id](*[walk(arg) for arg in node.args]))
            except (TypeError, OverflowError) as exc:
                raise ValueError(f'{node.func.id}: {exc}') from exc
        raise ValueError('only numbers, + - * / ** %, parentheses and cagr, pct_change, sqrt, log, exp, abs, round, min, max are allowed')

    try:
        value = walk(tree)
    except ZeroDivisionError as exc:
        raise ValueError('division by zero') from exc
    if not math.isfinite(value):
        raise ValueError('the result is not a finite number')
    return value


_NUMBER = r'(-?\$?\d[\d,]*(?:\.\d+)?)\s*(k|m|mm|bn|b|t|thousand|million|billion|trillion)?'
_SCALE = {'k': 1e3, 'thousand': 1e3, 'm': 1e6, 'mm': 1e6, 'million': 1e6, 'b': 1e9, 'bn': 1e9, 'billion': 1e9, 't': 1e12, 'trillion': 1e12}


def _value(number: str, scale: Optional[str]) -> float:
    return float(number.replace('$', '').replace(',', '')) * _SCALE.get((scale or '').lower(), 1.0)


def parse_calculation(question: str) -> Optional[Dict[str, Any]]:
    """Finance calculations written in words, as {'expression', 'kind', 'format'}; None when the question is not a calculation."""
    text = (question or '').lower()
    found = re.search(r'cagr.*?from\s+' + _NUMBER + r'\s+to\s+' + _NUMBER + r'.*?(?:over|in)\s+(\d+(?:\.\d+)?)\s+years?', text)
    if found:
        start, end, years = _value(found.group(1), found.group(2)), _value(found.group(3), found.group(4)), float(found.group(5))
        return {'expression': f'cagr({start:g}, {end:g}, {years:g})', 'kind': 'CAGR', 'format': 'percent'}
    found = re.search(r'(?:percent(?:age)?\s+change|%\s*change|change|return|growth)\s+from\s+' + _NUMBER + r'\s+to\s+' + _NUMBER, text)
    if found:
        return {'expression': f'pct_change({_value(found.group(1), found.group(2)):g}, {_value(found.group(3), found.group(4)):g})', 'kind': 'change', 'format': 'percent'}
    found = re.search(r'(-?\d+(?:\.\d+)?)\s*%\s+of\s+' + _NUMBER, text)
    if found:
        return {'expression': f'{float(found.group(1)) / 100:g} * {_value(found.group(2), found.group(3)):g}', 'kind': 'percent of', 'format': 'number'}
    found = re.search(r'(?:calculate|compute|what\s+is|what\'s|how\s+much\s+is)\s+([\d\s.,+\-*/^()×÷%]+?)\s*[?=]*\s*$', text)
    if found and re.search(r'\d\s*[+\-*/^×÷]\s*\(?\s*\d', found.group(1)):
        return {'expression': found.group(1).strip().replace('%', '/100'), 'kind': 'arithmetic', 'format': 'number'}
    return None


def format_result(value: float, fmt: str) -> str:
    if fmt == 'percent':
        return f'{value * 100:.2f}%'
    return f'{value:,.4f}'.rstrip('0').rstrip('.') if abs(value) < 1e6 else f'{value:,.0f}'


# Derived figures (computed here, never by the model) -------------------------------------------------
def _growth(values: List[Any], lag: int) -> List[Optional[float]]:
    out = []
    for index in range(len(values)):
        now, then = values[index], values[index + lag] if index + lag < len(values) else None
        out.append(round(now / then - 1, 4) if isinstance(now, (int, float)) and isinstance(then, (int, float)) and then not in (0,) and then > 0 else None)
    return out


def derive_fundamentals(raw: Dict[str, Any], period: str) -> Dict[str, Any]:
    """From statements {'labels', 'metrics': {key: [newest first]}}: growth (y/y and, for quarters, q/q), margins, free cash flow, net cash."""
    metrics, labels = raw.get('metrics') or {}, raw.get('labels') or []
    out: Dict[str, Any] = {'periods': labels}
    year_lag = 4 if period == 'Q' else 1
    for key in ('revenue', 'net_income', 'operating_income', 'eps_diluted', 'operating_cash_flow', 'long_term_debt', 'total_liabilities'):
        if key in metrics:
            out[f'{key}_growth_yoy'] = _growth(metrics[key], year_lag)
            if period == 'Q':
                out[f'{key}_growth_qoq'] = _growth(metrics[key], 1)
    revenue = metrics.get('revenue') or []
    for key in ('gross_profit', 'operating_income', 'net_income'):
        if key in metrics and revenue:
            out[f'{key.replace("_profit", "").replace("_income", "")}_margin'] = [
                round(value / rev, 4) if isinstance(value, (int, float)) and isinstance(rev, (int, float)) and rev else None for value, rev in zip(metrics[key], revenue)]
    if 'operating_cash_flow' in metrics and 'capex' in metrics:
        out['free_cash_flow'] = [round(ocf - abs(capex), 0) if isinstance(ocf, (int, float)) and isinstance(capex, (int, float)) else None
                                 for ocf, capex in zip(metrics['operating_cash_flow'], metrics['capex'])]
    if 'cash' in metrics and 'long_term_debt' in metrics:
        out['net_cash'] = [round(cash - debt, 0) if isinstance(cash, (int, float)) and isinstance(debt, (int, float)) else None
                           for cash, debt in zip(metrics['cash'], metrics['long_term_debt'])]
    pair = lambda a, b, f: [f(x, y) if isinstance(x, (int, float)) and isinstance(y, (int, float)) and y else None for x, y in zip(metrics.get(a) or [], metrics.get(b) or [])]
    if 'current_assets' in metrics and 'current_liabilities' in metrics:
        out['current_ratio'] = pair('current_assets', 'current_liabilities', lambda x, y: round(x / y, 2))
        out['working_capital'] = [round(x - y, 0) if isinstance(x, (int, float)) and isinstance(y, (int, float)) else None
                                  for x, y in zip(metrics['current_assets'], metrics['current_liabilities'])]
    if 'long_term_debt' in metrics and 'equity' in metrics:
        out['debt_to_equity'] = pair('long_term_debt', 'equity', lambda x, y: round(x / y, 2) if y > 0 else None)
    if 'operating_cash_flow' in metrics and 'net_income' in metrics:
        out['cash_conversion'] = pair('operating_cash_flow', 'net_income', lambda x, y: round(x / y, 2) if y > 0 else None)
    if out.get('free_cash_flow') and revenue:
        out['fcf_margin'] = [round(f / r, 4) if isinstance(f, (int, float)) and isinstance(r, (int, float)) and r else None for f, r in zip(out['free_cash_flow'], revenue)]
    out['note'] = 'computed by QuanTerm from the reported figures; growth and margins are fractions'
    return out


def derive_run(run: Dict[str, Any]) -> Dict[str, Any]:
    """Strategy against benchmark for a saved backtest: differences and return-to-drawdown, computed here."""
    metrics, bench = run.get('metrics') or {}, run.get('benchmark_metrics') or {}
    diff = lambda key: round(metrics[key] - bench[key], 4) if isinstance(metrics.get(key), (int, float)) and isinstance(bench.get(key), (int, float)) else None
    ratio = lambda m: round(m['total_return'] / abs(m['max_drawdown']), 3) if isinstance(m.get('total_return'), (int, float)) and m.get('max_drawdown') else None
    yearly, byearly = (run.get('performance') or {}).get('yearly_returns') or {}, (run.get('performance') or {}).get('benchmark_yearly_returns') or {}
    beat = [year for year in yearly if year in byearly and yearly[year] is not None and byearly[year] is not None and yearly[year] > byearly[year]]
    return {'excess_total_return': diff('total_return'), 'sharpe_difference': diff('sharpe'), 'volatility_difference': diff('annualized_volatility'),
            'drawdown_difference': diff('max_drawdown'), 'return_to_drawdown': ratio(metrics), 'benchmark_return_to_drawdown': ratio(bench),
            'years_beating_benchmark': f'{len(beat)} of {len([y for y in yearly if y in byearly])}', 'note': 'computed by QuanTerm; returns are fractions'}


# Output checks ---------------------------------------------------------------------------------------
ASSUMPTION = re.compile(r'\b(i\s+assume|assuming|let\'?s\s+assume|presumably|i\s+estimate|my\s+estimate|i\s+would\s+guess|roughly|approximately|'
                        r'around\s+\$?\d|about\s+\$?\d|somewhere\s+(around|between)|ballpark|i\s+think\s+it\s+(is|was)\s+\$?\d|likely\s+(around|about|near)\s+\$?\d)', re.I)
ADVICE_REQUEST = re.compile(r'\b(should\s+i\s+(buy|sell|short|hold|invest|get\s+out)|is\s+it\s+a\s+(good\s+)?(buy|sell)|worth\s+buying|'
                            r'price\s+target|will\s+it\s+(go|rise|fall|drop|recover)|where\s+will\s+.{1,20}\s+(be|trade)|predict\s+the\s+price|what\s+to\s+buy)\b', re.I)
NO_ADVICE = "I don't give buy or sell recommendations, price targets or predictions. Here is what QuanTerm's data shows:"
ADVICE = re.compile(r'\b(you\s+should\s+(buy|sell|short|invest|hold)|i\s+(recommend|suggest|advise)\s+(buying|selling|shorting|investing|holding|you)|'
                    r'(strong\s+)?(buy|sell)\s+rating|guaranteed\s+(return|profit)|can\'?t\s+lose|risk-?free\s+(profit|return)|price\s+target\s+of)', re.I)


def answer_issues(answer: str, unsupported: List[str]) -> List[str]:
    issues = [f'unsupported figure {figure}' for figure in unsupported]
    issues += [f'guessed value ("{match.group(0)}")' for match in ASSUMPTION.finditer(answer or '')][:3]
    issues += [f'investment advice ("{match.group(0)}")' for match in ADVICE.finditer(answer or '')][:3]
    return issues


def finalize(answer: str, unsupported: List[str], question: str = '') -> str:
    """The last word on an answer: unverified figures and advice are removed, the length is capped, the disclaimer is added."""
    text = (answer or '').strip()
    if ADVICE_REQUEST.search(question or '') and not text.startswith(NO_ADVICE):
        text = f'{NO_ADVICE}\n\n{text}'
    for figure in unsupported:
        text = re.sub(r'(?<![\w.,\d])' + re.escape(figure) + r'(?![\w]|[.,]\d)', '[unverified]', text)
    text = ADVICE.sub('[not advice]', text)
    if len(text) > MAX_ANSWER_CHARS:
        text = text[:MAX_ANSWER_CHARS].rsplit(' ', 1)[0] + ' …'
    return f'{text}\n\n{DISCLAIMER}' if text else DISCLAIMER
