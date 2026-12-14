"""Reading and checking figures: how numbers in answers are parsed and matched against data (no model involved)."""
from __future__ import annotations

import math
import re
from typing import Any, List

import numpy as np

PERCENT_KEYS = re.compile(r'(return|margin|yield|growth|drawdown|volatility|depth|explained|specific|exposure|time_long|time_short|hit_rate|'
                          r'weight|^roe$|_sd_1y|^change_1d$|^off_52w_high$|^1[dwmy]$|^[36]m$|^ytd$|^\d{4}$|coverage|mape|directional_accuracy|difference)', re.I)


def humanize(value: Any, key: str = '') -> Any:
    """Fractions under percentage-like keys become '12.9%' strings, so small models quote them correctly."""
    if isinstance(value, dict):
        return {k: humanize(v, str(k)) for k, v in value.items()}
    if isinstance(value, list):
        return [humanize(item, key) for item in value]
    if isinstance(value, float) and math.isfinite(value) and PERCENT_KEYS.search(key) and 'sharpe' not in key:
        return f'{value * 100:.1f}%'
    return value


_FIGURE = re.compile(r'(?<![\w.\[])[-+−]?\$?\d[\d,]*(?:\.\d+)?(?:\s?(?:%|[KMBT]\b|bps\b|x\b)|\s(?:thousand|million|billion|trillion|bn|mn)\b)?', re.I)
_WORDS = {'thousand': 'k', 'million': 'm', 'mn': 'm', 'billion': 'b', 'bn': 'b', 'trillion': 't'}


def _known(values: Any, out: List[float]) -> None:
    if isinstance(values, bool) or values is None:
        return
    if isinstance(values, (int, float)):
        if math.isfinite(values):
            out.extend([float(values), float(values) * 100])
    elif isinstance(values, str):
        for match in _FIGURE.finditer(values):
            out.extend(_parse(match.group(0)))
    elif isinstance(values, dict):
        for value in values.values():
            _known(value, out)
    elif isinstance(values, (list, tuple)):
        for value in values:
            _known(value, out)


def _parse(token: str) -> List[float]:
    text = token.replace(',', '').replace('$', '').replace('−', '-').strip().lower()
    words = re.match(r'^(.*?)\s+(thousand|million|billion|trillion|bn|mn)$', text)
    if words:  # "2.00 million" reads like 2.00M
        text = words.group(1) + _WORDS[words.group(2)]
    scale = {'k': 1e3, 'm': 1e6, 'b': 1e9, 't': 1e12}
    unit = text[-1] if text and text[-1] in 'kmbt%x' else ''
    if text.endswith('bps'):
        unit, text = 'bps', text[:-3]
    number = text.rstrip('kmbt%x').strip()
    try:
        value = float(number)
    except ValueError:
        return []
    if unit in scale:
        return [value * scale[unit], value]
    if unit == 'bps':
        return [value, value / 10000]
    return [value]


def unsupported_figures(answer: str, facts: Any, question: str = '') -> List[str]:
    """Figures in the answer that match nothing in the facts (within rounding). Years, small counts, dates, periods and [n] citations are ignored."""
    known: List[float] = []
    _known(facts, known)
    _known(question, known)
    pool = np.array(known) if known else np.array([0.0])
    text = re.sub(r'\b\d{4}-\d{2}-\d{2}\b|\b\d{4}-\d{2}\b|\b(?:Q[1-4]|FY)\s?\d{4}\b|\[\d+\]|\b\d{1,2}[dwmy]\b|\b\d{1,3}[\s-](?:day|week|month|year|bar|session)s?\b',
                  ' ', answer or '')  # dates, periods, [n] citations and labels like 1m or 52-week
    issues = []
    for match in _FIGURE.finditer(text):
        token = match.group(0).strip()
        values = _parse(token)
        if not values:
            continue
        value = values[0]
        plain = token.replace(',', '').lstrip('+-−$')
        if re.fullmatch(r'\d{4}', plain) and 1900 <= value <= 2100:   # years
            continue
        if re.fullmatch(r'\d{1,2}', plain) and abs(value) <= 31:      # counts, days, periods
            continue
        tolerance = np.maximum(np.abs(pool) * 0.015, 0.051 if token.endswith('%') else 0.006)
        # Magnitudes are compared: answers say 'fell 0.1%' for a change of -0.001.
        if not any(np.any(np.abs(np.abs(pool) - abs(candidate)) <= tolerance) for candidate in values):
            issues.append(token)
    return list(dict.fromkeys(issues))[:8]


