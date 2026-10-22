"""Symbol lists for bulk data pulls: index, sector and industry members, SEC industries (SIC) and the watchlist.

Index, sector and industry members are the latest holdings of a fund that tracks them, read from the
fund's public SEC N-PORT report (``quanterm.universe.sources.latest_nport``): the S&P 500 from
Vanguard's 500 fund, the Nasdaq-100 from QQQ, sectors from the Select Sector SPDRs and so on. Holdings
are matched to listed tickers by issuer name. N-PORT reports are quarterly with a 60-day lag, so
members are as of that report date, which every basket states.

SIC industries list every exchange-listed company EDGAR files under that code.
"""
from __future__ import annotations

import re
import time
from typing import Any, Dict, List, Optional

from quanterm.fundamentals.sec import DAY, SecClient

# key: (group, label, fund ticker, N-PORT series id)
FUNDS: Dict[str, tuple] = {
    'sp500': ('Indices', 'S&P 500', 'VOO', 'S000002839'), 'nasdaq100': ('Indices', 'Nasdaq-100', 'QQQ', 'S000101292'),
    'sp100': ('Indices', 'S&P 100', 'OEF', None), 'midcap400': ('Indices', 'S&P MidCap 400', 'IJH', None), 'smallcap600': ('Indices', 'S&P SmallCap 600', 'IJR', 'S000004313'),
    'russell2000': ('Indices', 'Russell 2000', 'IWM', 'S000004344'), 'total_market': ('Indices', 'US total market', 'VTI', 'S000002848'),
    'tech': ('Sectors', 'Technology', 'XLK', 'S000006415'), 'financials': ('Sectors', 'Financials', 'XLF', 'S000006411'),
    'health_care': ('Sectors', 'Health care', 'XLV', 'S000006412'), 'energy': ('Sectors', 'Energy', 'XLE', 'S000006410'),
    'consumer_discretionary': ('Sectors', 'Consumer discretionary', 'XLY', 'S000006408'), 'consumer_staples': ('Sectors', 'Consumer staples', 'XLP', 'S000006409'),
    'industrials': ('Sectors', 'Industrials', 'XLI', 'S000006413'), 'utilities': ('Sectors', 'Utilities', 'XLU', 'S000006416'),
    'materials': ('Sectors', 'Materials', 'XLB', 'S000006414'), 'real_estate': ('Sectors', 'Real estate', 'XLRE', 'S000051152'),
    'communication': ('Sectors', 'Communication services', 'XLC', 'S000062095'),
    'semiconductors': ('Industries', 'Semiconductors', 'SMH', 'S000034411'), 'software': ('Industries', 'Software', 'IGV', 'S000004355'),
    'biotech': ('Industries', 'Biotechnology', 'XBI', 'S000010018'), 'regional_banks': ('Industries', 'Regional banks', 'KRE', 'S000012325'),
    'insurance': ('Industries', 'Insurance', 'KIE', 'S000006979'), 'oil_gas': ('Industries', 'Oil & gas exploration', 'XOP', 'S000012319'),
    'retail': ('Industries', 'Retail', 'XRT', 'S000012322'), 'homebuilders': ('Industries', 'Homebuilders', 'ITB', 'S000009415'),
    'aerospace_defense': ('Industries', 'Aerospace & defense', 'ITA', 'S000009423'), 'airlines': ('Industries', 'Airlines', 'JETS', 'S000048544'),
    'metals_mining': ('Industries', 'Metals & mining', 'XME', 'S000012333'), 'cybersecurity': ('Industries', 'Cybersecurity', 'CIBR', 'S000050385'),
    'solar': ('Industries', 'Solar', 'TAN', 'S000060822'), 'reits': ('Industries', 'REITs', 'VNQ', 'S000002924'),
}
SIC_LIST_URL = 'https://www.sec.gov/search-filings/standard-industrial-classification-sic-code-list'
SIC_FEED = 'https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&SIC={sic}&type=10-K&dateb=&owner=include&count=100&start={start}&output=atom'
MAX_SYMBOLS = 600
MAJOR_EXCHANGES = {'NYSE', 'Nasdaq', 'NYSE American', 'NYSE Arca', 'CBOE', 'BATS'}


class Baskets:
    def __init__(self, store: Any = None, sec: Optional[SecClient] = None) -> None:
        self.store = store
        self._sec = sec

    @property
    def sec(self) -> SecClient:
        if self._sec is None:
            self._sec = SecClient()
        return self._sec

    def _cached(self, key: str, max_age: float, build):
        cache = getattr(self.sec, 'cache', None)
        if cache is not None:
            found = cache.get(f'baskets:{key}', max_age)
            if found is not None:
                return found
        value = build()
        if cache is not None:
            cache.put(f'baskets:{key}', value)
        return value

    def catalog(self) -> Dict[str, Any]:
        groups: Dict[str, List[Dict[str, str]]] = {}
        for key, (group, label, ticker, _) in FUNDS.items():
            groups.setdefault(group, []).append({'key': key, 'label': label, 'via': ticker})
        return {'groups': [{'name': name, 'baskets': items} for name, items in groups.items()],
                'custom': [{'key': 'watchlist', 'label': 'Your watchlist'}], 'sic': 'Search SEC industries (SIC codes) with /v1/data/baskets/sic?q='}

    def sic_codes(self, query: str = '') -> List[Dict[str, str]]:
        """SEC's SIC code list, filtered by code or words."""
        def build():
            from quanterm.universe.sources.common import html_text  # noqa: F401  (keeps one HTML helper)
            import html
            page = self.sec.text(SIC_LIST_URL)
            return [{'code': code, 'office': html.unescape(office).strip(), 'industry': html.unescape(name).strip().title()}
                    for code, office, name in re.findall(r'<td[^>]*>\s*(\d{3,4})\s*</td>\s*<td[^>]*>([^<]+)</td>\s*<td[^>]*>([^<]+)</td>', page)]
        codes = self._cached('sic-codes', 30 * DAY, build)
        words = query.lower().split()
        return [row for row in codes if all(word in f"{row['code']} {row['industry']}".lower() for word in words)][:50]

    def _listing(self) -> Dict[str, Any]:
        from quanterm.universe.sources import listed_companies
        companies = listed_companies(self.sec)
        tickers: Dict[int, List[str]] = {}
        names: Dict[int, str] = {}
        major: Dict[int, List[str]] = {}
        for row in companies:
            tickers.setdefault(int(row['cik']), []).append(row['ticker'].upper())
            names.setdefault(int(row['cik']), row['name'])
            if row.get('exchange') in MAJOR_EXCHANGES:
                major.setdefault(int(row['cik']), []).append(row['ticker'].upper())
        return {'tickers': tickers, 'names': names, 'major': major}

    @staticmethod
    def _primary(tickers: List[str]) -> str:
        """The main share class: plain tickers before class or preferred suffixes (GOOGL before GOOG-style duplicates keep both via holdings)."""
        return sorted(tickers, key=lambda t: (('-' in t) or ('.' in t), len(t), t))[0]

    def fund(self, key: str) -> Dict[str, Any]:
        group, label, ticker, series = FUNDS[key]

        def build() -> Dict[str, Any]:
            from quanterm.universe.ids import NameIndex
            from quanterm.universe.sources import fund_classes, latest_nport
            found_series = series or next((row['series'] for row in fund_classes(self.sec) if row['ticker'].upper() == ticker), None)
            if not found_series:
                raise ValueError(f'{ticker} has no SEC fund series')
            report = latest_nport(self.sec, found_series)
            if not report:
                raise ValueError(f'{ticker} has no public N-PORT holdings report')
            listing = self._listing()
            # NYSE/Nasdaq names first (an OTC 'Target Group' must not hide Target), then SEC's full ticker file for names the exchange file lacks.
            index = NameIndex((name, str(cik)) for cik, name in listing['names'].items() if cik in listing['major'])
            fallback = NameIndex((row['name'], f"{row['cik']}:{ticker}") for ticker, row in self.sec.tickers().items())
            symbols, weights, unmatched = [], {}, []
            for holding in report['holdings']:
                if holding.get('asset_cat') != 'EC' or holding.get('payoff') == 'Short':
                    continue
                ticker_hint = (holding.get('ticker') or '').upper()
                cik = index.match(holding.get('name') or '') or index.match(holding.get('title') or '')
                symbol = ticker_hint or (self._primary(listing['major'].get(int(cik)) or listing['tickers'][int(cik)]) if cik else None)
                if symbol is None:
                    other = fallback.match(holding.get('name') or '') or fallback.match(holding.get('title') or '')
                    symbol = other.split(':', 1)[1] if other else None
                if not symbol:
                    unmatched.append(holding.get('name'))
                    continue
                if symbol not in weights:
                    symbols.append(symbol)
                weights[symbol] = round(weights.get(symbol, 0.0) + (holding.get('pct') or 0.0), 4)
            return {'key': key, 'label': label, 'group': group, 'symbols': symbols, 'weights': weights, 'as_of': report['period'],
                    'source': f"{ticker} holdings (SEC N-PORT {report['accession']})", 'unmatched': len(unmatched), 'unmatched_examples': unmatched[:8]}
        return self._cached(f'fund:{key}', DAY, build)

    def sic(self, code: str) -> Dict[str, Any]:
        if not re.fullmatch(r'\d{3,4}', code):
            raise ValueError('SIC codes are 3–4 digits')

        def build() -> Dict[str, Any]:
            listing = self._listing()
            ciks: List[int] = []
            for start in range(0, 1000, 100):
                page = self.sec.text(SIC_FEED.format(sic=code, start=start))
                found = [int(value) for value in re.findall(r'<cik>(\d+)</cik>', page)]
                ciks += found
                if len(found) < 100:
                    break
                time.sleep(0.1)
            listed = [cik for cik in dict.fromkeys(ciks) if cik in listing['major']]  # OTC-only issuers are left out
            name = next((row['industry'] for row in self.sic_codes(code) if row['code'] == code), f'SIC {code}')
            return {'key': f'sic:{code}', 'label': f'{name} (SIC {code})', 'group': 'SEC industries', 'symbols': [self._primary(listing['major'][cik]) for cik in listed],
                    'as_of': None, 'source': f'SEC EDGAR companies filed under SIC {code} that trade on NYSE or Nasdaq', 'unmatched': len(set(ciks)) - len(listed)}
        return self._cached(f'sic:{code}', 7 * DAY, build)

    def watchlist(self) -> Dict[str, Any]:
        symbols = list(dict.fromkeys(item['symbol'] for item in (self.store.tickers() if self.store else [])))
        return {'key': 'watchlist', 'label': 'Your watchlist', 'group': 'Custom', 'symbols': symbols, 'as_of': None, 'source': 'watchlist', 'unmatched': 0}

    def get(self, key: str) -> Dict[str, Any]:
        if key == 'watchlist':
            return self.watchlist()
        if key.startswith('sic:'):
            return self.sic(key[4:])
        if key in FUNDS:
            return self.fund(key)
        raise KeyError(key)
