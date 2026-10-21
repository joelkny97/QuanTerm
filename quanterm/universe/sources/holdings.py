"""Holdings: the latest 13F of large asset managers and N-PORT reports of funds."""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from typing import Any, Dict, List, Optional

from quanterm.fundamentals.sec import SecClient, archive_url

from .common import INDEX_URL, cached, node_text, number, xml

SERIES_FEED = 'https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={series}&type=NPORT-P&dateb=&owner=include&count=5&output=atom'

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



# 13F ------------------------------------------------------------------------------------------
def parse_13f(text: str) -> List[Dict[str, Any]]:
    """Information-table rows aggregated by (CUSIP, put/call): value in dollars and shares."""
    root = xml(text)
    positions: Dict[tuple, Dict[str, Any]] = {}
    for row in root.iter():
        if not row.tag.endswith('infoTable'):
            continue
        cusip = (node_text(row, '{*}cusip') or '').upper()
        if not cusip:
            continue
        put_call = node_text(row, '{*}putCall')
        key = (cusip, put_call)
        found = positions.setdefault(key, {'cusip': cusip, 'name': node_text(row, '{*}nameOfIssuer'), 'title': node_text(row, '{*}titleOfClass'),
                                           'put_call': put_call, 'value': 0.0, 'shares': 0.0, 'unit': node_text(row, '{*}shrsOrPrnAmt/{*}sshPrnamtType')})
        found['value'] += number(row, '{*}value') or 0.0
        found['shares'] += number(row, '{*}shrsOrPrnAmt/{*}sshPrnamt') or 0.0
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
    return cached(sec, f"universe:13f:{filing['accessionNumber']}", build)


# N-PORT ---------------------------------------------------------------------------------------
def parse_nport(text: str) -> Dict[str, Any]:
    root = xml(text)
    info = next((node for node in root.iter() if node.tag.endswith('genInfo')), None)
    fund = next((node for node in root.iter() if node.tag.endswith('fundInfo')), None)
    holdings = []
    for row in root.iter():
        if not row.tag.endswith('invstOrSec'):
            continue
        identifiers = row.find('{*}identifiers')
        isin = identifiers.find('{*}isin') if identifiers is not None else None
        ticker = identifiers.find('{*}ticker') if identifiers is not None else None
        holdings.append({'name': node_text(row, '{*}name'), 'lei': node_text(row, '{*}lei'), 'title': node_text(row, '{*}title'),
                         'cusip': (node_text(row, '{*}cusip') or '').upper() or None, 'isin': isin.get('value') if isin is not None else None,
                         'ticker': ticker.get('value') if ticker is not None else None, 'balance': number(row, '{*}balance'), 'units': node_text(row, '{*}units'),
                         'value': number(row, '{*}valUSD') or 0.0, 'pct': number(row, '{*}pctVal'), 'asset_cat': node_text(row, '{*}assetCat'),
                         'issuer_cat': node_text(row, '{*}issuerCat'), 'country': node_text(row, '{*}invCountry'), 'payoff': node_text(row, '{*}payoffProfile')})
    return {'trust_name': node_text(info, '{*}regName'), 'trust_cik': int(node_text(info, '{*}regCik') or 0), 'trust_lei': node_text(info, '{*}regLei'),
            'series_name': node_text(info, '{*}seriesName'), 'series': node_text(info, '{*}seriesId'), 'series_lei': node_text(info, '{*}seriesLei'),
            'period': node_text(info, '{*}repPdDate'), 'net_assets': number(fund, '{*}netAssets'),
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
    return cached(sec, f'universe:nport:{accession}', build)
