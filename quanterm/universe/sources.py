"""SEC sources for the universe: listed companies and funds, insiders (Forms 3/4/5), 13F holdings and N-PORT fund holdings.

All are free EDGAR documents (``QUANTERM_SEC_USER_AGENT`` is required). Filings never change once
published, so what is parsed from them is cached by accession number.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from datetime import date, timedelta
from typing import Any, Dict, List, Optional

from quanterm.fundamentals.sec import DAY, SecClient, archive_url

EXCHANGE_URL = 'https://www.sec.gov/files/company_tickers_exchange.json'
FUNDS_URL = 'https://www.sec.gov/files/company_tickers_mf.json'
INDEX_URL = 'https://www.sec.gov/Archives/edgar/data/{cik}/{accession}/index.json'
SERIES_FEED = 'https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={series}&type=NPORT-P&dateb=&owner=include&count=5&output=atom'
OWNERSHIP_FORMS = ('3', '4', '5', '3/A', '4/A', '5/A')

# Large 13F filers (CIKs checked against EDGAR, October 2026). Add others with QUANTERM_UNIVERSE_MANAGERS="cik,cik".
MANAGERS = {
    2012383: 'BlackRock', 102909: 'Vanguard Group', 93751: 'State Street', 315066: 'Fidelity (FMR)', 1214717: 'Geode Capital Management',
    80255: 'T. Rowe Price', 1422849: 'Capital World Investors', 1422848: 'Capital Research Global Investors', 902219: 'Wellington Management',
    19617: 'JPMorgan Chase', 895421: 'Morgan Stanley', 886982: 'Goldman Sachs', 70858: 'Bank of America', 73124: 'Northern Trust',
    914208: 'Invesco', 884546: 'Charles Schwab Investment Management', 354204: 'Dimensional Fund Advisors', 861177: 'UBS Asset Management',
    1374170: 'Norges Bank', 1067983: 'Berkshire Hathaway', 1350694: 'Bridgewater Associates', 1037389: 'Renaissance Technologies',
    1423053: 'Citadel Advisors', 1179392: 'Two Sigma Investments', 1273087: 'Millennium Management', 1167557: 'AQR Capital Management',
    1336528: 'Pershing Square', 1697748: 'ARK Investment Management',
}
# Broad index funds whose holdings (with clean issuer names, CUSIPs and LEIs) seed the identifier crosswalk.
FUNDS = {'S000002848': 'Vanguard Total Stock Market Index Fund', 'S000002839': 'Vanguard 500 Index Fund', 'S000004310': 'iShares Core S&P 500 ETF',
         'S000101292': 'Invesco QQQ'}


def _xml(text: str) -> ET.Element:
    if '<!DOCTYPE' in text[:2000] or '<!ENTITY' in text[:2000]:
        raise ValueError('refusing an XML document with a DTD')
    return ET.fromstring(text.encode('utf-8') if text.lstrip().startswith('<?xml') else text)


def _text(node: Optional[ET.Element], path: str) -> Optional[str]:
    found = node.find(path) if node is not None else None
    value = found.text.strip() if found is not None and found.text else None
    return value or None


def _number(node: Optional[ET.Element], path: str) -> Optional[float]:
    value = _text(node, path)
    try:
        return float(value) if value is not None else None
    except ValueError:
        return None


def _flag(node: Optional[ET.Element], path: str) -> bool:
    return (_text(node, path) or '').lower() in ('1', 'true', 'y')


def _cached(sec: SecClient, key: str, build):
    if sec.cache is not None:
        found = sec.cache.get(key, float('inf'))
        if found is not None:
            return found
    value = build()
    if sec.cache is not None:
        sec.cache.put(key, value)
    return value


# Listings --------------------------------------------------------------------------------------
def listed_companies(sec: SecClient) -> List[Dict[str, Any]]:
    """Every exchange-listed SEC registrant: {'cik', 'name', 'ticker', 'exchange'}."""
    table = sec.get(EXCHANGE_URL, 7 * DAY)
    return [dict(zip(table['fields'], row)) for row in table['data'] if row[2]]


def fund_classes(sec: SecClient) -> List[Dict[str, Any]]:
    """Every fund share class with a ticker: {'cik' (trust), 'series', 'class', 'ticker'}."""
    table = sec.get(FUNDS_URL, 7 * DAY)
    return [{'cik': row[0], 'series': row[1], 'class': row[2], 'ticker': row[3]} for row in table['data'] if row[3]]


# Insiders -------------------------------------------------------------------------------------
def parse_ownership(text: str) -> Dict[str, Any]:
    """A Form 3/4/5 ownership document: issuer, reporting owners with their roles, and transactions."""
    root = _xml(text)
    issuer = root.find('issuer')
    owners = []
    for owner in root.findall('reportingOwner'):
        relation = owner.find('reportingOwnerRelationship')
        owners.append({'cik': int(_text(owner, 'reportingOwnerId/rptOwnerCik') or 0), 'name': _text(owner, 'reportingOwnerId/rptOwnerName'),
                       'director': _flag(relation, 'isDirector'), 'officer': _flag(relation, 'isOfficer'), 'ten_percent': _flag(relation, 'isTenPercentOwner'),
                       'other': _flag(relation, 'isOther'), 'title': _text(relation, 'officerTitle') or _text(relation, 'otherText')})
    transactions = []
    for table, derivative in (('nonDerivativeTable', False), ('derivativeTable', True)):
        for row in root.findall(f'{table}/*'):
            transactions.append({
                'derivative': derivative, 'holding': row.tag.endswith('Holding'), 'security': _text(row, 'securityTitle/value'),
                'date': _text(row, 'transactionDate/value'), 'code': _text(row, 'transactionCoding/transactionCode'),
                'shares': _number(row, 'transactionAmounts/transactionShares/value'), 'price': _number(row, 'transactionAmounts/transactionPricePerShare/value'),
                'direction': _text(row, 'transactionAmounts/transactionAcquiredDisposedCode/value'),
                'owned_after': _number(row, 'postTransactionAmounts/sharesOwnedFollowingTransaction/value'),
                'ownership': _text(row, 'ownershipNature/directOrIndirectOwnership/value')})
    return {'form': _text(root, 'documentType'), 'period': _text(root, 'periodOfReport'),
            'issuer': {'cik': int(_text(issuer, 'issuerCik') or 0), 'name': _text(issuer, 'issuerName'), 'ticker': _text(issuer, 'issuerTradingSymbol')},
            'owners': owners, 'transactions': transactions}


def insider_filings(sec: SecClient, cik: int, *, days: int = 365, limit: int = 60) -> List[Dict[str, Any]]:
    """Recent Forms 3/4/5 filed about a company (newest first), parsed."""
    since = (date.today() - timedelta(days=days)).isoformat()
    filings = [row for row in sec.submissions(cik)['filings'] if row['form'] in OWNERSHIP_FORMS and row['filingDate'] >= since][:limit]
    out = []
    for row in filings:
        document = row['primaryDocument'].split('/', 1)[1] if row['primaryDocument'].startswith('xsl') else row['primaryDocument']
        if not document.endswith('.xml'):
            continue

        def build(row=row, document=document):
            return parse_ownership(sec.text(archive_url(cik, row['accessionNumber'], document)))
        try:
            parsed = _cached(sec, f"universe:own:{row['accessionNumber']}", build)
        except (ET.ParseError, ValueError, LookupError):
            continue
        out.append({**parsed, 'accession': row['accessionNumber'], 'filed': row['filingDate']})
    return out


def insider_roles(filings: List[Dict[str, Any]], issuer_cik: int) -> Dict[int, Dict[str, Any]]:
    """Per reporting owner: name, roles, title, latest holdings and 12-month open-market buys and sells (codes P and S)."""
    people: Dict[int, Dict[str, Any]] = {}
    for filing in sorted(filings, key=lambda item: item['filed']):
        if filing['issuer']['cik'] != issuer_cik:
            continue
        common = [row for row in filing['transactions'] if not row['derivative']]
        for owner in filing['owners']:
            if not owner['cik']:
                continue
            person = people.setdefault(owner['cik'], {'name': owner['name'], 'director': False, 'officer': False, 'ten_percent': False, 'other': False,
                                                      'title': None, 'filings': 0, 'bought_shares': 0.0, 'sold_shares': 0.0, 'bought_value': 0.0,
                                                      'sold_value': 0.0, 'owned_after': None, 'last_filed': None})
            for role in ('director', 'officer', 'ten_percent', 'other'):
                person[role] = person[role] or owner[role]
            person['title'] = owner['title'] or person['title']
            person['filings'] += 1
            person['last_filed'] = filing['filed']
            if len(filing['owners']) == 1:  # joint filings report one combined position
                for row in common:
                    shares, price = row['shares'] or 0.0, row['price'] or 0.0
                    if row['code'] == 'P':
                        person['bought_shares'] += shares
                        person['bought_value'] += shares * price
                    elif row['code'] == 'S':
                        person['sold_shares'] += shares
                        person['sold_value'] += shares * price
                direct = [row['owned_after'] for row in common if row['owned_after'] is not None and row['ownership'] != 'I']
                if direct:
                    person['owned_after'] = direct[-1]
    return people


# 13F ------------------------------------------------------------------------------------------
def parse_13f(text: str) -> List[Dict[str, Any]]:
    """Information-table rows aggregated by (CUSIP, put/call): value in dollars and shares."""
    root = _xml(text)
    positions: Dict[tuple, Dict[str, Any]] = {}
    for row in root.iter():
        if not row.tag.endswith('infoTable'):
            continue
        cusip = (_text(row, '{*}cusip') or '').upper()
        if not cusip:
            continue
        put_call = _text(row, '{*}putCall')
        key = (cusip, put_call)
        found = positions.setdefault(key, {'cusip': cusip, 'name': _text(row, '{*}nameOfIssuer'), 'title': _text(row, '{*}titleOfClass'),
                                           'put_call': put_call, 'value': 0.0, 'shares': 0.0, 'unit': _text(row, '{*}shrsOrPrnAmt/{*}sshPrnamtType')})
        found['value'] += _number(row, '{*}value') or 0.0
        found['shares'] += _number(row, '{*}shrsOrPrnAmt/{*}sshPrnamt') or 0.0
    return sorted(positions.values(), key=lambda item: -item['value'])


def latest_13f(sec: SecClient, cik: int) -> Optional[Dict[str, Any]]:
    """The manager's latest 13F-HR: period, totals and positions (values in dollars). None when it files none."""
    filing = next((row for row in sec.submissions(cik)['filings'] if row['form'] == '13F-HR'), None)
    if filing is None:
        return None

    def build():
        accession = filing['accessionNumber'].replace('-', '')
        items = sec.get(INDEX_URL.format(cik=cik, accession=accession), float('inf'))['directory']['item']
        tables = [item for item in items if item['name'].lower().endswith('.xml') and item['name'] != 'primary_doc.xml']
        if not tables:
            raise ValueError('13F filing has no XML information table')
        table = max(tables, key=lambda item: int(item.get('size') or 0))
        positions = parse_13f(sec.text(archive_url(cik, filing['accessionNumber'], table['name'])))
        cover = sec.text(archive_url(cik, filing['accessionNumber'], 'primary_doc.xml'))
        period = re.search(r'<(?:\w+:)?periodOfReport>([^<]+)<', cover)
        month, day, year = (period.group(1).split('-') + ['', '', ''])[:3] if period else ('', '', '')
        return {'accession': filing['accessionNumber'], 'filed': filing['filingDate'], 'period': f'{year}-{month}-{day}' if year else None,
                'total_value': sum(item['value'] for item in positions if not item['put_call']), 'positions': positions}
    return _cached(sec, f"universe:13f:{filing['accessionNumber']}", build)


# N-PORT ---------------------------------------------------------------------------------------
def parse_nport(text: str) -> Dict[str, Any]:
    root = _xml(text)
    info = next((node for node in root.iter() if node.tag.endswith('genInfo')), None)
    fund = next((node for node in root.iter() if node.tag.endswith('fundInfo')), None)
    holdings = []
    for row in root.iter():
        if not row.tag.endswith('invstOrSec'):
            continue
        identifiers = row.find('{*}identifiers')
        isin = identifiers.find('{*}isin') if identifiers is not None else None
        ticker = identifiers.find('{*}ticker') if identifiers is not None else None
        holdings.append({'name': _text(row, '{*}name'), 'lei': _text(row, '{*}lei'), 'title': _text(row, '{*}title'),
                         'cusip': (_text(row, '{*}cusip') or '').upper() or None, 'isin': isin.get('value') if isin is not None else None,
                         'ticker': ticker.get('value') if ticker is not None else None, 'balance': _number(row, '{*}balance'), 'units': _text(row, '{*}units'),
                         'value': _number(row, '{*}valUSD') or 0.0, 'pct': _number(row, '{*}pctVal'), 'asset_cat': _text(row, '{*}assetCat'),
                         'issuer_cat': _text(row, '{*}issuerCat'), 'country': _text(row, '{*}invCountry'), 'payoff': _text(row, '{*}payoffProfile')})
    return {'trust_name': _text(info, '{*}regName'), 'trust_cik': int(_text(info, '{*}regCik') or 0), 'trust_lei': _text(info, '{*}regLei'),
            'series_name': _text(info, '{*}seriesName'), 'series': _text(info, '{*}seriesId'), 'series_lei': _text(info, '{*}seriesLei'),
            'period': _text(info, '{*}repPdDate'), 'net_assets': _number(fund, '{*}netAssets'),
            'holdings': sorted(holdings, key=lambda item: -item['value'])}


def latest_nport(sec: SecClient, series: str) -> Optional[Dict[str, Any]]:
    """A fund series' latest public N-PORT holdings report. None when it files none."""
    feed = sec.text(SERIES_FEED.format(series=series))
    links = re.findall(r'<filing-href>([^<]+)</filing-href>', feed)
    dates = re.findall(r'<filing-date>([^<]+)</filing-date>', feed)
    if not links:
        return None
    match = re.search(r'/data/(\d+)/(\d{18})/', links[0])
    if not match:
        return None
    cik, folder = int(match.group(1)), match.group(2)
    accession = f'{folder[:10]}-{folder[10:12]}-{folder[12:]}'

    def build():
        return {**parse_nport(sec.text(archive_url(cik, accession, 'primary_doc.xml'))), 'accession': accession, 'filed': dates[0] if dates else None}
    return _cached(sec, f'universe:nport:{accession}', build)
