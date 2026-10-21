"""Build the universe graph from SEC filings and everything QuanTerm already stores or can fetch.

Global steps (every listed company, the curated managers and funds; skipped when built in the last
week unless ``refresh``):

- ``identity``: every exchange-listed SEC registrant and its tickers (company ← ISSUED_BY ← ticker), with
  ticker, CIK and name aliases
- ``funds``: N-PORT holdings of broad index funds and of fund tickers in the universe
  (series → FUND_HOLDS → company; share classes and trusts). Fund holdings carry clean names, CUSIPs,
  ISINs and LEIs, so this step also seeds the identifier crosswalk.
- ``managers``: the latest 13F of large asset managers (manager → HOLDS → company)

Per-symbol steps (the given symbols, watchlist, holdings, armed strategies and co-mentions):

- ``profiles``: SEC profile (state, EIN, filer category, address, former names), industry and sector
- ``fundamentals``: latest fiscal-year statement figures
- ``insiders``: directors, officers and 10% owners from Forms 3/4/5 with holdings and 12-month buys/sells
- ``prices``: return correlations, cointegrated pairs and beta to SPY
- ``news``: articles, social summaries and co-mentions
- ``events``: earnings and material 8-K events
- ``options``: the latest options-metrics capture
- ``portfolio`` / ``strategies``: paper books and armed strategies

A step that cannot run is skipped and reported; the rest still run.
"""
from __future__ import annotations

import math
import os
import re
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Sequence, Set

import numpy as np
import pandas as pd

from quanterm.graph.store import GraphStore, node_id

from . import sources
from .ids import NameIndex, alias, cik_uid, cusip_of_isin, series_uid, ticker_uid

GLOBAL_STEPS = ('identity', 'funds', 'managers')
STEPS = ('identity', 'profiles', 'fundamentals', 'insiders', 'funds', 'managers', 'prices', 'news', 'events', 'options', 'portfolio', 'strategies')
MAX_UNIVERSE = 60
BENCHMARK = 'SPY'
FRESH_DAYS = 7
SIC_DIVISIONS = [(100, 999, 'Agriculture, forestry & fishing'), (1000, 1499, 'Mining'), (1500, 1799, 'Construction'), (2000, 3999, 'Manufacturing'),
                 (4000, 4999, 'Transportation, communications & utilities'), (5000, 5199, 'Wholesale trade'), (5200, 5999, 'Retail trade'),
                 (6000, 6799, 'Finance, insurance & real estate'), (7000, 8999, 'Services'), (9100, 9729, 'Public administration')]
ETFS = {'SPY', 'QQQ', 'IWM', 'DIA', 'XLK', 'XLF', 'XLE', 'XLV', 'XLY', 'XLP', 'XLI', 'XLU', 'XLB', 'XLRE', 'XLC', 'SMH', 'SOXX', 'ARKK', 'TLT', 'GLD', 'USO',
        'VTI', 'VOO', 'EEM', 'EFA', 'HYG', 'LQD', 'IVV', 'AGG', 'BND', 'VEA', 'VWO', 'GDX', 'SLV', 'IEMG', 'IEFA'}
ENTITY_WORDS = re.compile(r'\b(LLC|L\.?P\.?|INC|CORP|CORPORATION|TRUST|FUND|CAPITAL|PARTNERS|HOLDINGS|MANAGEMENT|GROUP|LTD|BANK|ADVISORS|FOUNDATION|CO)\b\.?', re.I)
STATEMENT_FIELDS = ('revenue', 'net_income', 'operating_income', 'eps_diluted', 'operating_cash_flow', 'total_assets', 'total_liabilities', 'equity', 'cash',
                    'long_term_debt', 'shares_outstanding')


def slug(text: str) -> str:
    return re.sub(r'[^a-z0-9]+', '-', text.lower()).strip('-')[:60] or 'unknown'


def sector_of(sic: Optional[int]) -> Optional[str]:
    if not sic:
        return None
    return next((name for low, high, name in SIC_DIVISIONS if low <= sic <= high), None)


def person_name(name: str) -> str:
    """Form 4 lists individuals as 'LAST FIRST MIDDLE'; show 'First Middle Last'."""
    words = name.split()
    if len(words) < 2 or ENTITY_WORDS.search(name):
        return name if not name.isupper() else name.title()
    return ' '.join(words[1:] + words[:1]).title() if name.isupper() or len(words) > 1 else name


def instrument_type(symbol: str, *, fund: bool = False, listed: bool = True, name: str = '') -> str:
    from quanterm.core.instruments import lookup
    try:
        kind = {'equity': 'stock', 'index': 'index', 'crypto': 'crypto', 'fx': 'macro', 'future': 'macro'}.get(lookup(symbol).asset_class, 'stock')
    except ValueError:
        kind = 'stock'
    if kind == 'stock' and (symbol in ETFS or fund or ' ETF' in name.upper()):
        kind = 'etf' if listed else 'mutual_fund'
    return kind


def instrument(symbol: str, **props: Any) -> Dict[str, Any]:
    return {'id': ticker_uid(symbol), 'type': instrument_type(symbol), 'label': None, 'props': {'symbol': symbol.upper(), **props}}


def tid(symbol: str) -> str:
    return ticker_uid(symbol)


class UniverseBuilder:
    def __init__(self, graph: GraphStore, store: Any, *, history: Any = None, sec: Any = None, events: Any = None, news: Any = None,
                 options: Any = None, fundamentals: Any = None, managers: Optional[Dict[int, str]] = None, funds: Optional[Dict[str, str]] = None,
                 progress: Callable[[float, str], None] = lambda *_: None) -> None:
        self.graph, self.store = graph, store
        self._history, self._sec, self._events, self._news, self._options, self._fundamentals = history, sec, events, news, options, fundamentals
        extra = {int(value): f'CIK {value}' for value in os.environ.get('QUANTERM_UNIVERSE_MANAGERS', '').split(',') if value.strip().isdigit()}
        self.managers = managers if managers is not None else {**sources.MANAGERS, **extra}
        self.funds = funds if funds is not None else dict(sources.FUNDS)
        self.progress = progress
        self.seeds: List[str] = []
        self.refresh = False
        self._listing: Optional[Dict[str, Any]] = None

    # Lazily built services so tests can inject fakes and unused steps cost nothing.
    @property
    def history(self):
        if self._history is None:
            from quanterm.feeds.history import HistoryService
            self._history = HistoryService()
        return self._history

    @property
    def sec(self):
        if self._sec is None:
            from quanterm.fundamentals.sec import SecClient
            self._sec = SecClient()
        return self._sec

    @property
    def news(self):
        if self._news is None:
            from quanterm.news.service import NewsService
            self._news = NewsService(self.store)
        return self._news

    @property
    def fundamentals(self):
        if self._fundamentals is None:
            from quanterm.fundamentals import FundamentalsService
            self._fundamentals = FundamentalsService(self.sec)
        return self._fundamentals

    def listing(self) -> Dict[str, Any]:
        """SEC's listed companies and fund classes, indexed by ticker and CIK."""
        if self._listing is None:
            companies = sources.listed_companies(self.sec)
            classes = sources.fund_classes(self.sec)
            by_ticker = {row['ticker'].upper(): row for row in companies}
            names: Dict[int, str] = {}
            tickers: Dict[int, List[str]] = {}
            for row in companies:
                names.setdefault(row['cik'], row['name'])
                tickers.setdefault(row['cik'], []).append(row['ticker'].upper())
            self._listing = {'by_ticker': by_ticker, 'names': names, 'tickers': tickers,
                             'funds': {row['ticker'].upper(): row for row in classes},
                             'series': {}}
            for row in classes:
                self._listing['series'].setdefault(row['series'], []).append(row)
        return self._listing

    def issuer_of(self, symbol: str) -> Optional[int]:
        row = self.listing()['by_ticker'].get(symbol.upper().replace('.', '-'))
        return int(row['cik']) if row else None

    def universe(self, seeds: Sequence[str] = ()) -> List[str]:
        """Seeds first, then the watchlist, held and armed symbols, tracked news symbols and the seeds' top co-mentions."""
        symbols: List[str] = [s.upper() for s in seeds]
        try:
            symbols += [item['symbol'] for item in self.store.tickers()]
        except Exception:
            pass
        try:
            from quanterm.live.signals import SignalStore
            for record in SignalStore(self.store).list():
                symbols += record.get('portfolio', {}).get('universe', []) if record.get('kind') == 'portfolio' else [record['symbol']]
        except Exception:
            pass
        try:
            from quanterm.storage.multi import MultiBookStore
            for book in MultiBookStore(self.store).all():
                symbols += [item.get('underlying') or item['symbol'] for item in book.get('instruments', []) if item['kind'] in ('stock', 'etf', 'option')]
        except Exception:
            pass
        for seed in seeds:
            try:
                co = self.news.summary(seed, self.news.items(seed, days=30))['co_mentions']
                symbols += list(co)[:5]
            except Exception:
                pass
        try:
            symbols += self.news.tracked()
        except Exception:
            pass
        return list(dict.fromkeys(s.upper() for s in symbols if s))[:MAX_UNIVERSE]

    def build(self, seeds: Sequence[str] = (), steps: Sequence[str] = STEPS, *, refresh: bool = False) -> Dict[str, Any]:
        unknown = set(steps) - set(STEPS)
        if unknown:
            raise ValueError(f'unknown steps: {", ".join(sorted(unknown))}')
        self.seeds, self.refresh = [s.upper() for s in seeds], refresh
        symbols = self.universe(seeds)
        if not symbols and set(steps) - set(GLOBAL_STEPS):
            raise ValueError('nothing to build: give a symbol or add symbols to the watchlist')
        report: Dict[str, Any] = {'universe': symbols, 'steps': {}}
        ordered = [step for step in STEPS if step in steps]
        for index, step in enumerate(ordered):
            self.progress(0.05 + 0.9 * index / len(ordered), f'universe: {step}')
            if step in GLOBAL_STEPS and not refresh and self._fresh(step):
                report['steps'][step] = {'skipped': f'built within {FRESH_DAYS} days (use refresh to rebuild)'}
                continue
            try:
                report['steps'][step] = getattr(self, f'step_{step}')(symbols)
                if step in GLOBAL_STEPS:
                    self.graph.set_meta(f'built:{step}', datetime.now(timezone.utc).isoformat())
            except Exception as exc:  # one failing source must not stop the rest
                report['steps'][step] = {'skipped': f'{type(exc).__name__}: {exc}'[:300]}
        report['stats'] = self.graph.stats()
        return report

    def _fresh(self, step: str) -> bool:
        stamp = self.graph.get_meta(f'built:{step}')
        return bool(stamp) and datetime.now(timezone.utc) - datetime.fromisoformat(stamp) < timedelta(days=FRESH_DAYS)

    # Identity ----------------------------------------------------------------------------------
    def step_identity(self, symbols: List[str]) -> Dict[str, Any]:
        listing = self.listing()
        funds = listing['funds']
        nodes, edges, aliases = [], [], {}
        names = NameIndex()
        for cik, name in listing['names'].items():
            tickers = listing['tickers'][cik]
            trust = any(t in funds or t in ETFS for t in tickers) or ' ETF' in name.upper()
            uid = cik_uid(cik)
            nodes.append({'id': uid, 'type': 'trust' if trust else 'company', 'label': name, 'props': {'cik': cik, 'tickers': tickers}})
            aliases[alias('cik', str(cik))] = uid
            names.add(name, uid)
        for ticker, row in listing['by_ticker'].items():
            uid = ticker_uid(ticker)
            nodes.append({'id': uid, 'type': instrument_type(ticker, fund=ticker in funds, name=row['name']), 'label': ticker,
                          'props': {'symbol': ticker, 'exchange': row.get('exchange'), 'issuer': row['name']}})
            edges.append({'src': uid, 'dst': cik_uid(row['cik']), 'type': 'ISSUED_BY', 'weight': 1.0})
            aliases[alias('ticker', ticker)] = uid
            if '-' in ticker:
                aliases[alias('ticker', ticker.replace('-', '.'))] = uid
        for key, uid in names.found.items():
            if uid:  # names shared by several companies stay unresolved
                aliases[f'name:{key}'] = uid
        self.graph.upsert_nodes(nodes)
        self.graph.add_aliases(aliases)
        self.graph.replace_edges('identity', edges)
        return {'companies': len(listing['names']), 'instruments': len(listing['by_ticker']), 'aliases': len(aliases)}

    # Per-company SEC data ------------------------------------------------------------------------
    def _companies(self, symbols: List[str]) -> Dict[str, int]:
        """Universe symbols that are SEC-listed, mapped to their issuer CIK (one entry per company)."""
        out: Dict[str, int] = {}
        funds = self.listing()['funds']
        for symbol in symbols:
            if symbol in funds or symbol in ETFS:  # funds come from N-PORT, not company filings
                continue
            cik = self.issuer_of(symbol)
            if cik and cik not in out.values():
                out[symbol] = cik
        return out

    def step_profiles(self, symbols: List[str]) -> Dict[str, Any]:
        nodes, edges, aliases, errors = [], [], {}, []
        companies = self._companies(symbols)
        for symbol, cik in companies.items():
            try:
                document = self.sec.get(f'https://data.sec.gov/submissions/CIK{cik:010d}.json', 0.25 * 86400)
            except Exception as exc:
                errors.append(f'{symbol}: {exc}'[:120])
                continue
            sic = int(document['sic']) if str(document.get('sic') or '').isdigit() else None
            address = (document.get('addresses') or {}).get('business') or {}
            former = [item['name'] for item in document.get('formerNames') or []]
            uid = cik_uid(cik)
            nodes.append({'id': uid, 'type': 'trust' if document.get('entityType') not in (None, 'operating') and symbol in ETFS | set(self.listing()['funds']) else 'company',
                          'label': document.get('name'), 'props': {
                              'cik': cik, 'tickers': document.get('tickers'), 'exchanges': document.get('exchanges'), 'sic': sic, 'industry': document.get('sicDescription'),
                              'sector': sector_of(sic), 'entity_type': document.get('entityType'), 'filer_category': document.get('category'),
                              'state_of_incorporation': document.get('stateOfIncorporation'), 'ein': document.get('ein'), 'fiscal_year_end': document.get('fiscalYearEnd'),
                              'website': document.get('website') or None, 'phone': document.get('phone'),
                              'city': ', '.join(part for part in (address.get('city'), address.get('stateOrCountry')) if part) or None,
                              'former_names': former or None, 'description': document.get('description') or None}})
            for name in former:
                aliases[alias('name', name)] = uid
            if document.get('ein'):
                aliases[f"ein:{document['ein']}"] = uid
            if document.get('sicDescription'):
                industry = node_id('industry', slug(document['sicDescription']))
                nodes.append({'id': industry, 'type': 'industry', 'label': document['sicDescription'].title(), 'props': {'sic': sic}})
                edges.append({'src': uid, 'dst': industry, 'type': 'IN_INDUSTRY', 'weight': 1.0})
                sector = sector_of(sic)
                if sector:
                    nodes.append({'id': node_id('sector', slug(sector)), 'type': 'sector', 'label': sector, 'props': {}})
                    edges.append({'src': industry, 'dst': node_id('sector', slug(sector)), 'type': 'IN_SECTOR', 'weight': 1.0})
            nodes.append({**instrument(symbol), 'props': {'symbol': symbol}})
            edges.append({'src': tid(symbol), 'dst': uid, 'type': 'ISSUED_BY', 'weight': 1.0})
            aliases[alias('cik', str(cik))] = uid
            aliases[alias('ticker', symbol)] = tid(symbol)
        self.graph.upsert_nodes(nodes)
        self.graph.add_aliases(aliases)
        self.graph.replace_edges('profiles', edges, scope={cik_uid(cik) for cik in companies.values()})
        return {'companies': len(companies), 'edges': len(edges), 'errors': errors[:10]}

    def step_fundamentals(self, symbols: List[str]) -> Dict[str, Any]:
        nodes, errors = [], []
        for symbol, cik in self._companies(symbols).items():
            try:
                table = self.fundamentals.statements(symbol, period='FY', limit=1, source='sec')
            except Exception as exc:
                errors.append(f'{symbol}: {exc}'[:120])
                continue
            if not table['ends']:
                continue
            figures = {key: values[0] for key, values in table['metrics'].items() if key in STATEMENT_FIELDS and values and values[0] is not None}
            nodes.append({'id': cik_uid(cik), 'type': None, 'label': None, 'props': {
                'fundamentals': {'period': table['labels'][0], 'period_end': table['ends'][0], 'filed': table['filed'][0], 'currency': table['currency'], **figures}}})
        self.graph.upsert_nodes(nodes)
        return {'companies': len(nodes), 'errors': errors[:10]}

    def _entity_type(self, cik: int, name: str) -> str:
        if cik in self.listing()['names']:
            return 'company'
        return 'entity' if ENTITY_WORDS.search(name or '') else 'person'

    def step_insiders(self, symbols: List[str]) -> Dict[str, Any]:
        nodes, edges, aliases, errors = [], [], {}, []
        companies = self._companies(symbols)
        for symbol, cik in companies.items():
            try:
                filings = sources.insider_filings(self.sec, cik)
            except Exception as exc:
                errors.append(f'{symbol}: {exc}'[:120])
                continue
            company = cik_uid(cik)
            for owner_cik, person in sources.insider_roles(filings, cik).items():
                kind = self._entity_type(owner_cik, person['name'])
                uid = cik_uid(owner_cik)
                if kind != 'company':  # a listed company keeps its own node and label
                    nodes.append({'id': uid, 'type': kind, 'label': person_name(person['name']) if kind == 'person' else person['name'], 'props': {'cik': owner_cik}})
                aliases[alias('cik', str(owner_cik))] = uid
                props = {'title': person['title'], 'owned_shares': person['owned_after'], 'bought_shares_12m': person['bought_shares'] or None,
                         'sold_shares_12m': person['sold_shares'] or None, 'bought_value_12m': round(person['bought_value']) or None,
                         'sold_value_12m': round(person['sold_value']) or None, 'filings_12m': person['filings'], 'last_filed': person['last_filed']}
                roles = [('DIRECTOR_OF', person['director']), ('OFFICER_OF', person['officer']), ('OWNS_10PCT', person['ten_percent'])]
                if not any(flag for _, flag in roles):
                    roles = [('INSIDER_OF', True)]
                for kind_of, flag in roles:
                    if flag:
                        edges.append({'src': uid, 'dst': company, 'type': kind_of, 'weight': person['owned_after'], 'props': props})
        self.graph.upsert_nodes(nodes)
        self.graph.add_aliases(aliases)
        self.graph.replace_edges('insiders', edges, scope={cik_uid(cik) for cik in companies.values()})
        return {'companies': len(companies), 'people': len({edge['src'] for edge in edges}), 'edges': len(edges), 'errors': errors[:10]}

    # Holdings -----------------------------------------------------------------------------------
    def _resolver(self):
        """Holding → company uid via the alias crosswalk (LEI, CUSIP, ISIN, ticker), then the normalized name."""
        listing = self.listing()
        names = NameIndex((name, cik_uid(cik)) for cik, name in listing['names'].items())
        learned: Dict[str, str] = {}
        # The first six CUSIP characters identify the issuer, so one known security resolves its siblings.
        issuers: Dict[str, Optional[str]] = {}
        for key, uid in self.graph.aliases_with_prefix('cusip:').items():
            stem = key[6:12]
            issuers[stem] = uid if issuers.get(stem, uid) == uid else None

        def resolve(rows: List[Dict[str, Any]]) -> List[Optional[str]]:
            keys = []
            for row in rows:
                keys += [k for k in (row.get('lei') and alias('lei', row['lei']), row.get('cusip') and alias('cusip', row['cusip']),
                                     row.get('isin') and alias('isin', row['isin'])) if k]
            known = {**self.graph.resolve(keys), **learned}
            out = []
            for row in rows:
                uid = next((known[k] for k in (row.get('lei') and alias('lei', row['lei']), row.get('cusip') and alias('cusip', row['cusip']),
                                               row.get('isin') and alias('isin', row['isin'])) if k and k in known), None)
                cusip = row.get('cusip') or (row.get('isin') and cusip_of_isin(row['isin']))
                if uid is None and cusip and issuers.get(cusip[:6]):
                    uid = issuers[cusip[:6]]
                if uid is None and row.get('ticker'):
                    cik = self.issuer_of(row['ticker'])
                    uid = cik_uid(cik) if cik else None
                if uid is None and row.get('name'):
                    uid = names.match(row['name'])
                if uid is not None and uid.startswith('ticker:'):
                    cik = self.issuer_of(uid.split(':', 1)[1])
                    uid = cik_uid(cik) if cik else None
                if uid is not None:
                    if cusip:
                        issuers.setdefault(cusip[:6], uid)
                    for key in (row.get('lei') and alias('lei', row['lei']), row.get('cusip') and alias('cusip', row['cusip']),
                                row.get('isin') and alias('isin', row['isin']), row.get('isin') and cusip_of_isin(row['isin']) and alias('cusip', cusip_of_isin(row['isin']))):
                        if key and key not in known:
                            learned[key] = uid
                out.append(uid)
            return out
        return resolve, learned

    def step_funds(self, symbols: List[str]) -> Dict[str, Any]:
        listing = self.listing()
        wanted = dict(self.funds)
        for symbol in symbols:
            row = listing['funds'].get(symbol)
            if row:
                wanted.setdefault(row['series'], symbol)
        resolve, learned = self._resolver()
        nodes, edges, aliases, report = [], [], {}, {}
        for series, label in wanted.items():
            try:
                found = sources.latest_nport(self.sec, series)
            except Exception as exc:
                report[series] = f'skipped: {exc}'[:120]
                continue
            if not found:
                report[series] = 'no N-PORT filings'
                continue
            uid, trust = series_uid(series), cik_uid(found['trust_cik'])
            equity = [row for row in found['holdings'] if row.get('asset_cat') == 'EC' and row.get('payoff') != 'Short']
            nodes.append({'id': uid, 'type': 'fund', 'label': (found['series_name'] or label).title(), 'props': {
                'series': series, 'net_assets': found['net_assets'], 'holdings_count': len(found['holdings']), 'period': found['period'],
                'filed': found['filed'], 'lei': found['series_lei'], 'trust': found['trust_name'], 'source': f"N-PORT {found['accession']}"}})
            if found['trust_cik']:
                if found['trust_cik'] not in listing['names']:
                    nodes.append({'id': trust, 'type': 'trust', 'label': (found['trust_name'] or '').title() or None, 'props': {'cik': found['trust_cik'], 'lei': found['trust_lei']}})
                edges.append({'src': uid, 'dst': trust, 'type': 'SERIES_OF', 'weight': 1.0})
                aliases[alias('cik', str(found['trust_cik']))] = trust
            aliases[alias('series', series)] = uid
            if found['series_lei']:
                aliases[alias('lei', found['series_lei'])] = uid
            for share in listing['series'].get(series, []):
                ticker = share['ticker'].upper()
                exchange_listed = ticker in listing['by_ticker']
                nodes.append({'id': tid(ticker), 'type': 'etf' if exchange_listed or ticker in ETFS else 'mutual_fund', 'label': ticker,
                              'props': {'symbol': ticker, 'class': share['class'], 'series': series}})
                edges.append({'src': tid(ticker), 'dst': uid, 'type': 'SHARE_CLASS_OF', 'weight': 1.0})
                aliases[alias('ticker', ticker)] = tid(ticker)
                aliases[alias('class', share['class'])] = tid(ticker)
            by_issuer: Dict[str, Dict[str, Any]] = {}
            for row, holder in zip(equity, resolve(equity)):
                if holder is None:
                    continue
                entry = by_issuer.setdefault(holder, {'pct': 0.0, 'value': 0.0, 'shares': 0.0, 'cusips': set()})  # share classes add up
                entry['pct'] += row['pct'] or 0.0
                entry['value'] += row['value']
                entry['shares'] += row['balance'] or 0.0
                entry['cusips'].add(row['cusip'])
            for holder, entry in by_issuer.items():
                edges.append({'src': uid, 'dst': holder, 'type': 'FUND_HOLDS', 'weight': round(entry['pct'] / 100, 6),
                              'props': {'value': round(entry['value']), 'shares': entry['shares'], 'cusips': sorted(c for c in entry['cusips'] if c), 'period': found['period']}})
            report[series] = {'holdings': len(equity), 'matched_issuers': len(by_issuer)}
        self.graph.upsert_nodes(nodes)
        self.graph.add_aliases({**learned, **aliases})
        self.graph.replace_edges('funds', edges)
        return {'funds': report, 'edges': len(edges), 'identifiers_learned': len(learned)}

    def step_managers(self, symbols: List[str]) -> Dict[str, Any]:
        resolve, learned = self._resolver()
        nodes, edges, report = [], [], {}
        listing = self.listing()
        for cik, label in self.managers.items():
            try:
                found = sources.latest_13f(self.sec, cik)
            except Exception as exc:
                report[label] = f'skipped: {exc}'[:120]
                continue
            if not found:
                report[label] = 'no 13F filings'
                continue
            uid = cik_uid(cik)
            listed = cik in listing['names']
            nodes.append({'id': uid, 'type': 'company' if listed else 'manager', 'label': None if listed else label, 'props': {
                'cik': cik, 'manager': True, 'reported_value_13f': found['total_value'], 'positions_13f': len(found['positions']),
                'period_13f': found['period'], 'filed_13f': found['filed'], 'source_13f': f"13F-HR {found['accession']}"}})
            positions = found['positions']
            by_issuer: Dict[str, Dict[str, Any]] = {}
            for row, issuer in zip(positions, resolve([{'cusip': row['cusip'], 'name': row['name']} for row in positions])):
                if issuer is None:
                    continue
                entry = by_issuer.setdefault(issuer, {'value': 0.0, 'shares': 0.0, 'calls': 0.0, 'puts': 0.0, 'cusips': set(), 'title': row['title']})
                if row['put_call'] == 'Call':
                    entry['calls'] += row['value']
                elif row['put_call'] == 'Put':
                    entry['puts'] += row['value']
                else:
                    entry['value'] += row['value']
                    entry['shares'] += row['shares']
                entry['cusips'].add(row['cusip'])
            total = found['total_value'] or 1.0
            for issuer, entry in by_issuer.items():
                edges.append({'src': uid, 'dst': issuer, 'type': 'HOLDS', 'weight': round(entry['value'] / total, 6), 'props': {
                    'value': round(entry['value']), 'shares': entry['shares'], 'call_value': round(entry['calls']) or None, 'put_value': round(entry['puts']) or None,
                    'cusips': sorted(entry['cusips']), 'period': found['period']}})
            report[label] = {'positions': len(positions), 'matched_issuers': len(by_issuer), 'period': found['period']}
        self.graph.upsert_nodes(nodes)
        self.graph.add_aliases(learned)
        self.graph.replace_edges('managers', edges)
        return {'managers': report, 'edges': len(edges), 'identifiers_learned': len(learned)}

    # Market data --------------------------------------------------------------------------------
    def _closes(self, symbols: List[str], days: int = 400) -> pd.DataFrame:
        end = date.today()
        start = (end - timedelta(days=days)).isoformat()
        series = {}
        for symbol in symbols:
            try:
                rows = self.history.fetch(symbol, start, end.isoformat())['rows']
            except Exception:
                continue
            from quanterm.research.frame import frame_from_rows
            series[symbol] = frame_from_rows(rows)['close']
        return pd.DataFrame(series)

    def step_prices(self, symbols: List[str]) -> Dict[str, Any]:
        from statsmodels.tsa.stattools import coint
        closes = self._closes(list(dict.fromkeys([*symbols, BENCHMARK])))
        if closes.shape[1] < 2:
            return {'skipped': 'not enough price history'}
        returns = np.log(closes).diff()
        edges = []
        names = [s for s in closes.columns if s != BENCHMARK or BENCHMARK in symbols]
        corr = returns[names].corr(min_periods=120)
        for i, a in enumerate(names):
            for b in names[i + 1:]:
                rho = corr.loc[a, b]
                if not np.isfinite(rho) or abs(rho) < 0.5:
                    continue
                edges.append({'src': tid(a), 'dst': tid(b), 'type': 'CORRELATED', 'weight': round(float(rho), 4), 'props': {'window': 'about 1 year of daily returns'}})
                if rho >= 0.7:
                    pair = np.log(closes[[a, b]]).dropna()
                    if len(pair) >= 200:
                        _, p_value, _ = coint(pair[a], pair[b])
                        if p_value < 0.05:
                            hedge = float(np.polyfit(pair[b], pair[a], 1)[0])
                            spread = pair[a] - hedge * pair[b]
                            lagged = spread.shift(1).dropna()
                            phi = float(np.polyfit(lagged, spread.diff().dropna(), 1)[0])
                            half_life = -math.log(2) / phi if phi < 0 else None
                            edges.append({'src': tid(a), 'dst': tid(b), 'type': 'COINTEGRATED', 'weight': round(1 - float(p_value), 4),
                                          'props': {'p_value': round(float(p_value), 5), 'hedge_ratio': round(hedge, 4), 'half_life_days': round(half_life, 1) if half_life else None}})
        if BENCHMARK in closes:
            market = returns[BENCHMARK]
            for symbol in symbols:
                if symbol == BENCHMARK or symbol not in returns:
                    continue
                pair = pd.concat([returns[symbol], market], axis=1).dropna()
                if len(pair) > 120 and pair.iloc[:, 1].var() > 0:
                    beta = float(pair.cov().iloc[0, 1] / pair.iloc[:, 1].var())
                    edges.append({'src': tid(symbol), 'dst': tid(BENCHMARK), 'type': 'BETA_TO', 'weight': round(beta, 4),
                                  'props': {'correlation': round(float(pair.corr().iloc[0, 1]), 4)}})
        self.graph.upsert_nodes([instrument(s) for s in closes.columns])
        self.graph.replace_edges('prices', edges, scope={tid(s) for s in symbols})
        return {'edges': len(edges), 'correlated': sum(e['type'] == 'CORRELATED' for e in edges), 'cointegrated': sum(e['type'] == 'COINTEGRATED' for e in edges)}

    def step_news(self, symbols: List[str]) -> Dict[str, Any]:
        nodes, edges = [], []
        co: Dict[tuple, int] = {}
        counted: Set[str] = set()
        for symbol in self.seeds[:5]:  # refresh the seeds' feeds (throttled); the rest use what is stored
            try:
                self.news.fetch(symbol)
            except Exception:
                pass
        for symbol in symbols:
            items = self.news.items(symbol, days=30)
            if not items:
                continue
            social = [item for item in items if item['kind'] == 'social']
            if social:
                node = node_id('social', symbol)
                nodes.append({'id': node, 'type': 'social', 'label': f'{symbol} social', 'props': {
                    'posts': len(social), 'sentiment': round(float(np.mean([i['sentiment'] for i in social])), 3),
                    'bullish_share': round(sum(i['direction'] == 'bullish' for i in social) / len(social), 3)}})
                edges.append({'src': node, 'dst': tid(symbol), 'type': 'MENTIONS', 'weight': float(len(social))})
            for item in [i for i in items if i['kind'] == 'news'][:15]:
                article = node_id('article', item['id'][:16])
                nodes.append({'id': article, 'type': 'article', 'label': item['title'][:120], 'props': {
                    'url': item['url'], 'source': item['source'], 'published_at': item.get('published_at'), 'sentiment': item['sentiment'],
                    'events': item.get('events'), 'direction': item['direction']}})
                for ticker in item['tickers']:
                    edges.append({'src': article, 'dst': tid(ticker), 'type': 'MENTIONS', 'weight': item['sentiment']})
            for item in items:
                if item['id'] in counted:  # an item mentioning two universe names is returned for both
                    continue
                counted.add(item['id'])
                tickers = sorted(set(item['tickers']))
                for i, a in enumerate(tickers):
                    for b in tickers[i + 1:]:
                        co[(a, b)] = co.get((a, b), 0) + 1
        for (a, b), count in co.items():
            if count >= 2:
                edges.append({'src': tid(a), 'dst': tid(b), 'type': 'CO_MENTIONED', 'weight': float(count), 'props': {'items': count, 'window_days': 30}})
        self.graph.upsert_nodes(nodes + [instrument(t) for pair in co for t in pair if co[pair] >= 2])
        self.graph.replace_edges('news', edges)
        return {'nodes': len(nodes), 'edges': len(edges), 'co_mentioned': sum(e['type'] == 'CO_MENTIONED' for e in edges)}

    def step_events(self, symbols: List[str]) -> Dict[str, Any]:
        from quanterm.events import EventsService
        service = self._events or EventsService(self.sec, history=self.history)
        start, end = (date.today() - timedelta(days=365)).isoformat(), date.today().isoformat()
        nodes, edges, errors = [], [], []
        companies = self._companies(symbols)
        for symbol, cik in companies.items():
            try:
                found = service.events(symbol, start, end, types=['earnings', 'acquisition', 'management_change', 'restatement', 'material_agreement', 'bankruptcy'],
                                       include_prices=False)['events']
            except Exception as exc:
                errors.append(f'{symbol}: {exc}'[:120])
                continue
            for event in found[:40]:
                key = node_id('event', slug(f"{event.get('accession') or event['session']}-{event['type']}"))
                nodes.append({'id': key, 'type': 'event', 'label': f"{event['session']} · {event['label']}", 'props': {
                    'kind': event['type'], 'session': event['session'], 'timing': event.get('timing'), 'url': event.get('url'), 'eps': event.get('eps_reported')}})
                edges.append({'src': cik_uid(cik), 'dst': key, 'type': 'HAS_EVENT', 'weight': 1.0, 'props': {'kind': event['type']}})
        self.graph.upsert_nodes(nodes)
        self.graph.replace_edges('events', edges, scope={cik_uid(cik) for cik in companies.values()})
        return {'nodes': len(nodes), 'edges': len(edges), 'errors': errors[:5]}

    def step_options(self, symbols: List[str]) -> Dict[str, Any]:
        from quanterm.options.service import OptionsMetricsService
        service = self._options or OptionsMetricsService(self.store)
        nodes, edges = [], []
        for symbol in symbols:
            records = service.records(symbol, limit=1)
            if not records:
                continue
            latest = records[-1]
            key = node_id('options', symbol)
            nodes.append({'id': key, 'type': 'options', 'label': f'{symbol} options', 'props': {k: latest.get(k) for k in (
                'session', 'atm_iv_30', 'term_slope', 'skew_25d', 'put_call_volume', 'gamma_exposure', 'iv_rv_spread')}})
            edges.append({'src': tid(symbol), 'dst': key, 'type': 'HAS_OPTIONS', 'weight': latest.get('atm_iv_30')})
        self.graph.upsert_nodes(nodes)
        self.graph.replace_edges('options', edges)
        return {'nodes': len(nodes), 'edges': len(edges)}

    def step_portfolio(self, symbols: List[str]) -> Dict[str, Any]:
        from quanterm.storage.multi import MultiBookStore
        from quanterm.portfolio.multi import value_book
        nodes, edges = [], []
        for book in MultiBookStore(self.store).all():
            valued = value_book(book)
            equity = float(valued['equity']) or 1.0
            key = node_id('book', book['id'])
            nodes.append({'id': key, 'type': 'book', 'label': book['name'], 'props': {'equity': float(valued['equity']), 'cash': float(valued['cash'])}})
            for item in valued['instruments']:
                if float(item['quantity']) == 0:
                    continue
                weight = round(float(item['market_value']) / equity, 4)
                target = tid(item.get('underlying') or item['symbol']) if item['kind'] == 'option' else tid(item['symbol'])
                edges.append({'src': key, 'dst': target, 'type': 'BOOK_HOLDS', 'weight': weight,
                              'props': {'instrument': item['symbol'], 'kind': item['kind'], 'quantity': item['quantity'],
                                        **({'right': item.get('right'), 'strike': item.get('strike'), 'expiry': item.get('expiry')} if item['kind'] == 'option' else {})}})
        self.graph.upsert_nodes(nodes)
        self.graph.replace_edges('portfolio', edges)
        return {'nodes': len(nodes), 'edges': len(edges)}

    def step_strategies(self, symbols: List[str]) -> Dict[str, Any]:
        from quanterm.live.signals import SignalStore
        from quanterm.research import blocks
        nodes, edges = [], []
        for record in SignalStore(self.store).list():
            key = node_id('strategy', record['id'])
            latest = SignalStore(self.store).latest(record['id'])
            nodes.append({'id': key, 'type': 'strategy', 'label': record['name'], 'props': {'status': record['status'], 'kind': record.get('kind', 'single'),
                                                                                              'last_action': latest.get('action') if latest else None}})
            if record.get('kind') == 'portfolio':
                weights = (latest or {}).get('targets') or {}
                for symbol in record['portfolio']['universe']:
                    edges.append({'src': key, 'dst': tid(symbol), 'type': 'TRADES', 'weight': weights.get(symbol, 0.0)})
                continue
            edges.append({'src': key, 'dst': tid(record['symbol']), 'type': 'TRADES', 'weight': (latest or {}).get('target_weight')})
            definition = record.get('strategy_definition') or {}
            if definition.get('kind') == 'pipeline':
                for other in blocks.cross_symbols(definition):
                    edges.append({'src': key, 'dst': tid(other), 'type': 'READS', 'weight': 1.0})
        self.graph.upsert_nodes(nodes)
        self.graph.replace_edges('strategies', edges)
        return {'nodes': len(nodes), 'edges': len(edges)}
