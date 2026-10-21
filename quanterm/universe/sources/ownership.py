"""Insiders from Forms 3/4/5: directors, officers and 10% owners with holdings and open-market trades."""
from __future__ import annotations

import xml.etree.ElementTree as ET
from datetime import date, timedelta
from typing import Any, Dict, List

from quanterm.fundamentals.sec import SecClient, archive_url

from .common import cached, flag, node_text, number, xml

OWNERSHIP_FORMS = ('3', '4', '5', '3/A', '4/A', '5/A')


def parse_ownership(text: str) -> Dict[str, Any]:
    """A Form 3/4/5 ownership document: issuer, reporting owners with their roles, and transactions."""
    root = xml(text)
    issuer = root.find('issuer')
    owners = []
    for owner in root.findall('reportingOwner'):
        relation = owner.find('reportingOwnerRelationship')
        owners.append({'cik': int(node_text(owner, 'reportingOwnerId/rptOwnerCik') or 0), 'name': node_text(owner, 'reportingOwnerId/rptOwnerName'),
                       'director': flag(relation, 'isDirector'), 'officer': flag(relation, 'isOfficer'), 'ten_percent': flag(relation, 'isTenPercentOwner'),
                       'other': flag(relation, 'isOther'), 'title': node_text(relation, 'officerTitle') or node_text(relation, 'otherText')})
    transactions = []
    for table, derivative in (('nonDerivativeTable', False), ('derivativeTable', True)):
        for row in root.findall(f'{table}/*'):
            transactions.append({
                'derivative': derivative, 'holding': row.tag.endswith('Holding'), 'security': node_text(row, 'securityTitle/value'),
                'date': node_text(row, 'transactionDate/value'), 'code': node_text(row, 'transactionCoding/transactionCode'),
                'shares': number(row, 'transactionAmounts/transactionShares/value'), 'price': number(row, 'transactionAmounts/transactionPricePerShare/value'),
                'direction': node_text(row, 'transactionAmounts/transactionAcquiredDisposedCode/value'),
                'owned_after': number(row, 'postTransactionAmounts/sharesOwnedFollowingTransaction/value'),
                'ownership': node_text(row, 'ownershipNature/directOrIndirectOwnership/value')})
    return {'form': node_text(root, 'documentType'), 'period': node_text(root, 'periodOfReport'),
            'issuer': {'cik': int(node_text(issuer, 'issuerCik') or 0), 'name': node_text(issuer, 'issuerName'), 'ticker': node_text(issuer, 'issuerTradingSymbol')},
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
            parsed = cached(sec, f"universe:own:{row['accessionNumber']}", build)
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
                                                      'sold_value': 0.0, 'owned_after': None, 'last_filed': None, 'accessions': []})
            for role in ('director', 'officer', 'ten_percent', 'other'):
                person[role] = person[role] or owner[role]
            person['title'] = owner['title'] or person['title']
            person['filings'] += 1
            person['last_filed'] = filing['filed']
            if filing.get('accession'):
                person['accessions'].append(filing['accession'])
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


