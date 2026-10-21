"""Shared helpers for SEC sources: safe XML parsing, HTML to text, sentence splitting and per-filing caching."""
from __future__ import annotations

import html
import re
import xml.etree.ElementTree as ET
from typing import Any, Callable, List, Optional

from quanterm.fundamentals.sec import SecClient

INDEX_URL = 'https://www.sec.gov/Archives/edgar/data/{cik}/{accession}/index.json'
# Part of every parsed-filing cache key: bump it when a parser changes so cached results are parsed again.
PARSER_VERSION = 3


def xml(text: str) -> ET.Element:
    if '<!DOCTYPE' in text[:2000] or '<!ENTITY' in text[:2000]:
        raise ValueError('refusing an XML document with a DTD')
    return ET.fromstring(text.encode('utf-8') if text.lstrip().startswith('<?xml') else text)


def node_text(node: Optional[ET.Element], path: str) -> Optional[str]:
    found = node.find(path) if node is not None else None
    value = found.text.strip() if found is not None and found.text else None
    return value or None


def number(node: Optional[ET.Element], path: str) -> Optional[float]:
    value = node_text(node, path)
    try:
        return float(value) if value is not None else None
    except ValueError:
        return None


def flag(node: Optional[ET.Element], path: str) -> bool:
    return (node_text(node, path) or '').lower() in ('1', 'true', 'y')


def cached(sec: SecClient, key: str, build):
    if sec.cache is not None:
        found = sec.cache.get(key, float('inf'))
        if found is not None:
            return found
    value = build()
    if sec.cache is not None:
        sec.cache.put(key, value)
    return value




def html_text(document: str) -> str:
    """Readable text from filing HTML: table cells separated by ' | ', rows and blocks by newlines."""
    document = re.sub(r'(?is)<(script|style).*?</\1>', ' ', document)
    document = re.sub(r'(?i)<br\s*/?>|</(p|div|li|h\d)>', '\n', document)
    document = re.sub(r'(?i)</tr>', ' ||\n', document)
    document = re.sub(r'(?i)</t[dh]>', ' | ', document)
    document = html.unescape(re.sub(r'<[^>]+>', ' ', document))
    document = re.sub(r'[ \t\xa0\u200b]+', ' ', document)
    document = re.sub(r'(\| *){2,}', '| ', document)
    return re.sub(r'\n\s*\n+', '\n', document)


ABBREVIATIONS = ('Inc', 'Co', 'Corp', 'Ltd', 'Mr', 'Ms', 'Mrs', 'Dr', 'No', 'Jr', 'Sr', 'St', 'U.S', 'N.V', 'S.A', 'L.P', 'vs', 'e.g', 'i.e', 'Jan', 'Feb', 'Aug', 'Sept', 'Oct', 'Nov', 'Dec')


def sentences(text: str) -> List[str]:
    """Split prose into sentences without breaking on abbreviations such as 'Co.' or 'Inc.'."""
    flat = re.sub(r'\s+', ' ', text)
    protected = re.sub(r'\b(' + '|'.join(re.escape(a) for a in ABBREVIATIONS) + r')\.', lambda m: m.group(1) + '\u2024', flat)
    return [part.replace('\u2024', '.').strip() for part in re.split(r'(?<=[.!?])\s+(?=[A-Z\u2022•(])', protected) if part.strip()]


def filing_index(sec: SecClient, cik: int, accession: str) -> List[dict]:
    """The files in one filing (name, size)."""
    return sec.get(INDEX_URL.format(cik=cik, accession=accession.replace('-', '')), float('inf'))['directory']['item']


def latest_filing(sec: SecClient, cik: int, forms: tuple) -> Optional[dict]:
    return next((row for row in sec.submissions(cik)['filings'] if row['form'] in forms), None)
