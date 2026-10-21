"""Dates, amounts and sign conventions as banks and brokers write them."""
from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Iterable, List, Optional

DATE_FORMATS = ('%Y-%m-%d', '%Y/%m/%d', '%m/%d/%Y', '%m/%d/%y', '%d/%m/%Y', '%d/%m/%y', '%m-%d-%Y', '%d-%m-%Y', '%d.%m.%Y', '%b %d, %Y', '%d %b %Y',
                '%B %d, %Y', '%d-%b-%Y', '%d-%b-%y', '%Y%m%d', '%m/%d', '%b %d')


def plain(number: Decimal) -> str:
    text = format(number.normalize(), 'f')
    return '0' if text in ('-0', '0.0') else text


def parse_amount(value: object) -> Optional[Decimal]:
    """'$1,234.56', '(12.00)', '-12', '12.00 CR', '45.10 DR', '1.234,56 €' (European), '' → None."""
    if value is None:
        return None
    text = str(value).strip()
    if not text or text in ('-', '--', '—', 'N/A', 'n/a'):
        return None
    negative = text.startswith('(') and text.endswith(')') or text.startswith('-') or text.endswith('-') or re.search(r'\bDR\b|\bdebit\b', text, re.I) is not None
    positive_tag = re.search(r'\bCR\b|\bcredit\b', text, re.I) is not None
    digits = re.sub(r'[^\d,.\-]', '', text).strip('-')
    if not digits or not any(c.isdigit() for c in digits):
        return None
    if ',' in digits and '.' in digits:
        digits = digits.replace('.', '').replace(',', '.') if digits.rfind(',') > digits.rfind('.') else digits.replace(',', '')
    elif ',' in digits and re.search(r',\d{2}$', digits) and digits.count(',') == 1 and len(digits.split(',')[0].replace('.', '')) <= 4 and '.' not in digits:
        digits = digits.replace(',', '.')  # 12,50 (decimal comma)
    else:
        digits = digits.replace(',', '')
    try:
        number = Decimal(digits)
    except InvalidOperation:
        return None
    if negative and not positive_tag:
        number = -number
    return number


def date_order(values: Iterable[str]) -> str:
    """'mdy' or 'dmy' for slash dates: any first part above 12 means day-first."""
    firsts, seconds = [], []
    for value in values:
        match = re.match(r'\s*(\d{1,2})[/.\-](\d{1,2})[/.\-]\d{2,4}', value or '')
        if match:
            firsts.append(int(match.group(1)))
            seconds.append(int(match.group(2)))
    if any(first > 12 for first in firsts) and not any(second > 12 for second in seconds):
        return 'dmy'
    return 'mdy'


def parse_date(value: object, order: str = 'mdy', year: Optional[int] = None) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if re.match(r'\d{4}-\d{2}-\d{2}', text):
        return text[:10]
    text = re.sub(r'\s+', ' ', text.split('T')[0])
    formats = [f for f in DATE_FORMATS if not (order == 'mdy' and f.startswith('%d/')) and not (order == 'dmy' and f.startswith('%m/'))]
    for fmt in formats:
        try:
            parsed = datetime.strptime(text, fmt)
        except ValueError:
            continue
        if '%Y' not in fmt and '%y' not in fmt:
            parsed = parsed.replace(year=year or date.today().year)
        return parsed.date().isoformat()
    return None


def months_between(start: str, end: str) -> float:
    """Calendar months covered from start to end, at least one."""
    first, last = date.fromisoformat(start), date.fromisoformat(end)
    return max(1.0, (last - first).days / 30.4375)


def money(values: List[Decimal]) -> str:
    return plain(sum(values, Decimal(0)))
