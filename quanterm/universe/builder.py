"""Build the universe graph (typed model in ``schema.py``) from SEC filings and everything QuanTerm already stores or can fetch.

Global steps (every listed company, the tracked managers and funds; skipped when built in the last
week unless ``refresh``):

- ``identity``: every exchange-listed SEC registrant (Company) and its tickers (Security ISSUED_BY Company),
  with ticker, CIK and name aliases
- ``funds``: N-PORT holdings of broad index funds and fund tickers in the universe (Fund FUND_HOLDS Company,
  share classes, trusts). Fund holdings carry clean names, CUSIPs, ISINs and LEIs, so this step also
  seeds the identifier crosswalk.
- ``managers``: the latest 13F of large asset managers (Company HOLDS Company)

Per-company steps (the given symbols, watchlist, holdings, armed strategies, co-mentions and
supply-chain counterparties found by earlier builds):

- ``profiles``: SEC profile (state, EIN, filer category, address, former names), industry and sector
- ``fundamentals``: latest fiscal-year statement figures
- ``leadership``: board and executives, merged from Forms 3/4/5, the DEF 14A proxy (tenure, age,
  committees, independence, CEO pay) and 8-K Item 5.02 (appointments, departures, effective dates)
- ``annual``: the 10-K's named customers (XBRL), subsidiaries (Exhibit 21) and the suppliers,
  customers, competitors and partners its text names
- ``prices``, ``news``, ``events``, ``options``, ``portfolio``, ``strategies``: market relationships,
  news and social, earnings and 8-K events, options metrics, paper books and armed strategies

Every relationship read from a filing cites it: a Document entity (``doc:<accession>``) that the
company FILED and that DISCLOSES the entities it names. A step that cannot run is skipped and
reported; the rest still run.
"""
from __future__ import annotations

import json
import math
import os
import re
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Sequence, Set

import numpy as np
import pandas as pd

from quanterm.fundamentals.sec import archive_url
from quanterm.graph.store import GraphStore, node_id

from . import sources
from .ids import NameIndex, alias, cik_uid, cusip_of_isin, name_key, person_key, series_uid, ticker_uid

GLOBAL_STEPS = ('identity', 'funds', 'managers')
STEPS = ('identity', 'profiles', 'fundamentals', 'leadership', 'annual', 'funds', 'managers', 'prices', 'news', 'events', 'options', 'portfolio', 'strategies')
MAX_UNIVERSE = 60
FRONTIER = 15
BENCHMARK = 'SPY'
FRESH_DAYS = 7
# Per-symbol steps and how long a symbol's result stays fresh (days): a rebuild only runs a step for symbols it has not built
# recently, so symbols already in the graph are not fetched and written again.
PRIVATE_STEPS = ('portfolio', 'strategies')  # user-owned data: only built in single-user (local) mode
SYMBOL_STEPS = {'profiles': 7, 'fundamentals': 7, 'leadership': 7, 'annual': 7, 'events': 7, 'prices': 1, 'news': 1, 'options': 1}
SIC_DIVISIONS = [(100, 999, 'Agriculture, forestry & fishing'), (1000, 1499, 'Mining'), (1500, 1799, 'Construction'), (2000, 3999, 'Manufacturing'),
                 (4000, 4999, 'Transportation, communications & utilities'), (5000, 5199, 'Wholesale trade'), (5200, 5999, 'Retail trade'),
                 (6000, 6799, 'Finance, insurance & real estate'), (7000, 8999, 'Services'), (9100, 9729, 'Public administration')]
ETFS = {'SPY', 'QQQ', 'IWM', 'DIA', 'XLK', 'XLF', 'XLE', 'XLV', 'XLY', 'XLP', 'XLI', 'XLU', 'XLB', 'XLRE', 'XLC', 'SMH', 'SOXX', 'ARKK', 'TLT', 'GLD', 'USO',
        'VTI', 'VOO', 'EEM', 'EFA', 'HYG', 'LQD', 'IVV', 'AGG', 'BND', 'VEA', 'VWO', 'GDX', 'SLV', 'IEMG', 'IEFA'}
ENTITY_WORDS = re.compile(r'\b(LLC|L\.?P\.?|INC|CORP|CORPORATION|TRUST|FUND|CAPITAL|PARTNERS|HOLDINGS|MANAGEMENT|GROUP|LTD|BANK|ADVISORS|FOUNDATION|CO)\b\.?', re.I)
STATEMENT_FIELDS = ('revenue', 'net_income', 'operating_income', 'eps_diluted', 'operating_cash_flow', 'total_assets', 'total_liabilities', 'equity', 'cash',
                    'long_term_debt', 'shares_outstanding')


def _recent(stamp: Optional[str], days: float, now: datetime) -> bool:
    try:
        return bool(stamp) and now - datetime.fromisoformat(stamp) < timedelta(days=days)
    except ValueError:
        return False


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


def security(symbol: str, **props: Any) -> Dict[str, Any]:
    return {'uid': ticker_uid(symbol), 'name': symbol.upper(), 'symbol': symbol.upper(), 'security_type': instrument_type(symbol), **props}


def tid(symbol: str) -> str:
    return ticker_uid(symbol)


def doc_uid(accession: str, part: str = '') -> str:
    return f'doc:{accession}' + (f'#{part}' if part else '')


class Batch:
    """Entities, relationships and aliases one step writes together."""

    def __init__(self, graph: GraphStore) -> None:
        self.graph = graph
        self.entities: Dict[str, Dict[str, Dict[str, Any]]] = {}
        self.relations: List[Dict[str, Any]] = []
        self.aliases: Dict[str, str] = {}

    def entity(self, label: str, row: Dict[str, Any]) -> str:
        found = self.entities.setdefault(label, {})
        found[row['uid']] = {**found.get(row['uid'], {}), **{key: value for key, value in row.items() if value is not None}}
        return row['uid']

    def relate(self, rel_type: str, src: str, dst: str, **props: Any) -> None:
        self.relations.append({'type': rel_type, 'src': src, 'dst': dst, **{key: value for key, value in props.items() if value is not None}})

    def document(self, owner: str, accession: str, *, form: str, filed: Optional[str], url: Optional[str], name: str, period: Optional[str] = None,
                 part: str = '', section: Optional[str] = None) -> str:
        uid = doc_uid(accession, part)
        self.entity('Document', {'uid': uid, 'name': name, 'form': form, 'filed': filed, 'url': url, 'period': period, 'issuer_uid': owner,
                                 'accession': accession, 'section': section})
        self.relate('FILED', owner, uid, as_of=filed, confidence='high')
        return uid

    def write(self, step: str, scope: Optional[Set[str]] = None) -> Dict[str, Any]:
        written = {label: self.graph.upsert_entities(label, rows.values()) for label, rows in self.entities.items()}
        if self.aliases:
            self.graph.add_aliases(self.aliases)
        report = self.graph.replace_relations(step, self.relations, scope=scope)
        return {'entities': {label: count for label, count in written.items() if count}, 'relations': report['written'],
                **({'rejected': report['rejected']} if report['rejected'] else {}), **({'aliases': len(self.aliases)} if self.aliases else {})}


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
        self.everyone: List[str] = []  # the whole universe, for steps that compare new symbols with the ones already built
        self.refresh = False
        self._listing: Optional[Dict[str, Any]] = None
        self._matcher: Optional[sources.OrgMatcher] = None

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
            self._listing = {'by_ticker': by_ticker, 'names': names, 'tickers': tickers, 'funds': {row['ticker'].upper(): row for row in classes}, 'series': {}}
            for row in classes:
                self._listing['series'].setdefault(row['series'], []).append(row)
        return self._listing

    def issuer_of(self, symbol: str) -> Optional[int]:
        row = self.listing()['by_ticker'].get(symbol.upper().replace('.', '-'))
        return int(row['cik']) if row else None

    def matcher(self) -> sources.OrgMatcher:
        """Organisation matcher for 10-K text: SEC-listed names plus the well-known short forms."""
        if self._matcher is None:
            listing = self.listing()
            names = NameIndex((name, cik_uid(cik)) for cik, name in listing['names'].items())
            short = {}
            for form, (display, ticker) in sources.KNOWN_ORGS.items():
                cik = self.issuer_of(ticker) if ticker else None
                short[form] = (display, cik_uid(cik) if cik else None)
            self._matcher = sources.OrgMatcher(names.found, short)
        return self._matcher

    def org_uid(self, name: str) -> str:
        """A stable id for an organisation outside the SEC lists; 'Huawei Technologies Co. Ltd' and 'Huawei' share one."""
        key = name_key(name)
        for display, _ in sources.KNOWN_ORGS.values():
            known = name_key(display)
            if key == known or key.startswith(known + ' ') or known.startswith(key + ' '):
                return f'org:{slug(known)}'
        return f'org:{slug(key or name)}'

    def universe(self, seeds: Sequence[str] = ()) -> List[str]:
        """Seeds first, then the watchlist, held and armed symbols, tracked news symbols, the seeds' co-mentions and supply-chain counterparties."""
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
        try:
            symbols += json.loads(self.graph.get_meta('frontier') or '[]')[:FRONTIER]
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
        self.everyone = symbols
        report: Dict[str, Any] = {'universe': symbols, 'steps': {}, 'built': {}}
        built = {key[len('meta:built:'):]: stamp for key, stamp in self.graph.aliases_with_prefix('meta:built:').items()}
        now = datetime.now(timezone.utc)
        ordered = [step for step in STEPS if step in steps]
        from quanterm.auth.context import LOCAL_USER, owner
        private = [step for step in ordered if step in PRIVATE_STEPS]
        if private and owner() != LOCAL_USER:
            # The graph is shared by every user: books and armed strategies are private, so they stay out of it.
            ordered = [step for step in ordered if step not in PRIVATE_STEPS]
        for index, step in enumerate(ordered):
            self.progress(0.05 + 0.9 * index / len(ordered), f'universe: {step}')
            if step in GLOBAL_STEPS and not refresh and self._fresh(step):
                report['steps'][step] = {'skipped': f'built within {FRESH_DAYS} days (use refresh to rebuild)'}
                continue
            todo = symbols
            if step in SYMBOL_STEPS and not refresh:
                todo = [s for s in symbols if not _recent(built.get(f'{step}:{s}'), SYMBOL_STEPS[step], now)]
                if not todo:
                    report['steps'][step] = {'skipped': f'all {len(symbols)} symbols built within {SYMBOL_STEPS[step]} day(s) (use refresh to rebuild)'}
                    continue
            try:
                result = getattr(self, f'step_{step}')(todo)
                if step in GLOBAL_STEPS:
                    self.graph.set_meta(f'built:{step}', now.isoformat())
                elif step in SYMBOL_STEPS:
                    failed = {re.split(r'[: ]', error, 1)[0] for error in result.get('errors') or []}
                    done = [s for s in todo if s not in failed]
                    self.graph.set_metas({f'built:{step}:{s}': now.isoformat() for s in done})
                    result = {**result, 'symbols': len(todo), 'up_to_date': len(symbols) - len(todo)}
                    for s in done:
                        report['built'].setdefault(s, []).append(step)
                report['steps'][step] = result
            except Exception as exc:  # one failing source must not stop the rest
                report['steps'][step] = {'skipped': f'{type(exc).__name__}: {exc}'[:300]}
        report['stats'] = self.graph.stats()
        return report

    def _fresh(self, step: str) -> bool:
        stamp = self.graph.get_meta(f'built:{step}')
        return bool(stamp) and datetime.now(timezone.utc) - datetime.fromisoformat(stamp) < timedelta(days=FRESH_DAYS)

    def _companies(self, symbols: List[str]) -> Dict[str, int]:
        """Universe symbols that are SEC-listed operating companies, mapped to their issuer CIK (one entry per company)."""
        out: Dict[str, int] = {}
        funds = self.listing()['funds']
        for symbol in symbols:
            if symbol in funds or symbol in ETFS:  # funds come from N-PORT, not company filings
                continue
            cik = self.issuer_of(symbol)
            if cik and cik not in out.values():
                out[symbol] = cik
        return out

    # Identity ----------------------------------------------------------------------------------
    def step_identity(self, symbols: List[str]) -> Dict[str, Any]:
        listing = self.listing()
        funds = listing['funds']
        batch = Batch(self.graph)
        names = NameIndex()
        for cik, name in listing['names'].items():
            tickers = listing['tickers'][cik]
            trust = any(t in funds or t in ETFS for t in tickers) or ' ETF' in name.upper()
            uid = batch.entity('Company', {'uid': cik_uid(cik), 'name': name, 'cik': cik, 'tickers': tickers, 'kind': 'trust' if trust else 'operating'})
            batch.aliases[alias('cik', str(cik))] = uid
            names.add(name, uid)
        for ticker, row in listing['by_ticker'].items():
            uid = batch.entity('Security', {'uid': ticker_uid(ticker), 'name': ticker, 'symbol': ticker, 'exchange': row.get('exchange'), 'issuer': row['name'],
                                            'security_type': instrument_type(ticker, fund=ticker in funds, name=row['name'])})
            batch.relate('ISSUED_BY', uid, cik_uid(row['cik']), confidence='high')
            batch.aliases[alias('ticker', ticker)] = uid
            if '-' in ticker:
                batch.aliases[alias('ticker', ticker.replace('-', '.'))] = uid
        for key, uid in names.found.items():
            if uid:  # names shared by several companies stay unresolved
                batch.aliases[f'name:{key}'] = uid
        return batch.write('identity')

    # Per-company SEC data ------------------------------------------------------------------------
    def step_profiles(self, symbols: List[str]) -> Dict[str, Any]:
        batch, errors = Batch(self.graph), []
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
            uid = batch.entity('Company', {
                'uid': cik_uid(cik), 'name': document.get('name'), 'legal_name': document.get('name'), 'cik': cik, 'tickers': document.get('tickers'),
                'exchanges': document.get('exchanges'), 'sic': sic, 'industry': (document.get('sicDescription') or '').title() or None, 'sector': sector_of(sic),
                'entity_type': document.get('entityType'), 'filer_category': document.get('category'), 'incorporation': document.get('stateOfIncorporation') or None,
                'ein': document.get('ein'), 'fiscal_year_end': document.get('fiscalYearEnd'), 'website': document.get('website') or None, 'phone': document.get('phone'),
                'country': address.get('stateOrCountryDescription') if address.get('isForeignLocation') else 'United States',
                'hq_city': ', '.join(part for part in (address.get('city'), address.get('stateOrCountry')) if part) or None, 'former_names': former or None})
            for name in former:
                batch.aliases[alias('name', name)] = uid
            if document.get('ein'):
                batch.aliases[f"ein:{document['ein']}"] = uid
            if document.get('sicDescription'):
                industry = batch.entity('Industry', {'uid': node_id('industry', slug(document['sicDescription'])), 'name': document['sicDescription'].title(), 'sic': sic})
                batch.relate('IN_INDUSTRY', uid, industry, confidence='high')
                sector = sector_of(sic)
                if sector:
                    batch.relate('IN_SECTOR', industry, batch.entity('Sector', {'uid': node_id('sector', slug(sector)), 'name': sector}), confidence='high')
            batch.relate('ISSUED_BY', batch.entity('Security', security(symbol)), uid, confidence='high')
            batch.aliases[alias('cik', str(cik))] = uid
            batch.aliases[alias('ticker', symbol)] = tid(symbol)
        return {**batch.write('profiles', scope={cik_uid(cik) for cik in companies.values()}), 'companies': len(companies), 'errors': errors[:10]}

    def step_fundamentals(self, symbols: List[str]) -> Dict[str, Any]:
        rows, errors = [], []
        for symbol, cik in self._companies(symbols).items():
            try:
                table = self.fundamentals.statements(symbol, period='FY', limit=1, source='sec')
            except Exception as exc:
                errors.append(f'{symbol}: {exc}'[:120])
                continue
            if not table['ends']:
                continue
            figures = {key: values[0] for key, values in table['metrics'].items() if key in STATEMENT_FIELDS and values and values[0] is not None}
            rows.append({'uid': cik_uid(cik), 'fundamentals': {'period': table['labels'][0], 'period_end': table['ends'][0], 'filed': table['filed'][0],
                                                               'currency': table['currency'], **figures}})
        return {'companies': self.graph.upsert_entities('Company', rows), 'errors': errors[:10]}

    def _owner_label(self, cik: int, name: str) -> str:
        if cik in self.listing()['names'] or ENTITY_WORDS.search(name or ''):
            return 'Company'
        return 'Person'

    def step_leadership(self, symbols: List[str]) -> Dict[str, Any]:
        """Board and executives per company, merged from Forms 3/4/5, the proxy and 8-K Item 5.02."""
        batch, errors, counts = Batch(self.graph), [], {'people': 0, 'board': 0, 'executives': 0, 'changes': 0}
        companies = self._companies(symbols)
        listed = self.listing()['names']
        for symbol, cik in companies.items():
            company = cik_uid(cik)
            people: Dict[str, Dict[str, Any]] = {}  # person_key (or cik:… for entities) → merged record

            def person(key: str, uid: str, name: str, label: str = 'Person') -> Dict[str, Any]:
                if key not in people:
                    people[key] = {'uid': uid, 'name': name, 'label': label, 'board': {}, 'executive': {}, 'stake': {}, 'other': {}, 'insider': {}, 'sources': [], 'excerpts': []}
                return people[key]

            try:
                filings = sources.insider_filings(self.sec, cik)
            except Exception as exc:
                errors.append(f'{symbol} insiders: {exc}'[:120])
                filings = []
            for owner_cik, info in sources.insider_roles(filings, cik).items():
                label = self._owner_label(owner_cik, info['name'])
                display = person_name(info['name']) if label == 'Person' else info['name']
                record = person(person_key(info['name'], filer_order=True) if label == 'Person' else f'cik:{owner_cik}', cik_uid(owner_cik), display, label)
                record.update(uid=cik_uid(owner_cik), label=label, name=display, filer_name=info['name'], cik=owner_cik)
                record['insider'] = {'owned_shares': info['owned_after'], 'bought_shares_12m': info['bought_shares'] or None, 'sold_shares_12m': info['sold_shares'] or None,
                                     'bought_value_12m': round(info['bought_value']) or None, 'sold_value_12m': round(info['sold_value']) or None,
                                     'filings_12m': info['filings'], 'last_filed': info['last_filed']}
                if info['director']:
                    record['board'].setdefault('role', 'director')
                if info['officer']:
                    record['executive']['title'] = info['title'] or 'Officer'
                if info['ten_percent']:
                    record['stake'] = {'kind': '10pct', 'shares': info['owned_after']}
                if info['other'] and not (info['director'] or info['officer'] or info['ten_percent']):
                    record['other'] = {'title': info['title']}
                for accession in info.get('accessions', [])[-2:]:
                    record['sources'].append(batch.document(company, accession, form='4', filed=info['last_filed'], name=f'Form 4 · {display}',
                                                            url=f'https://www.sec.gov/Archives/edgar/data/{cik}/{accession.replace("-", "")}/'))
            try:
                proxy = sources.latest_proxy(self.sec, cik)
            except Exception as exc:
                errors.append(f'{symbol} proxy: {exc}'[:120])
                proxy = None
            if proxy:
                proxy_doc = batch.document(company, proxy['accession'], form='DEF 14A', filed=proxy['filed'], url=proxy['url'], name=f'{symbol} proxy statement {proxy["filed"][:4]}')
                exceptions = proxy.get('independence_exceptions')
                excepted = {person_key(name) for name in exceptions or []}
                for director in proxy['directors']:
                    key = person_key(director['name'])
                    record = person(key, f'person:{cik}:{slug(director["name"])}', director['name'])
                    record['name'], record['spoken'] = director['name'], True  # the proxy spells names the way people use them
                    roles = '; '.join(director['roles'])
                    record['board'].update({k: v for k, v in {
                        'role': 'chair' if director.get('chair') else 'lead_independent' if director.get('lead_independent') else 'director',
                        'title': roles or None, 'committees': director['committees'] or None, 'since': f"{director['since']}-01-01" if director.get('since') else None,
                        'independent': (key not in excepted) if exceptions is not None else director.get('independent'), 'age': director.get('age')}.items() if v is not None})
                    if re.search(r'(?i)chief executive|president', roles):
                        record['executive'].setdefault('title', director['roles'][0])
                    record['sources'].append(proxy_doc)
                ceo = proxy.get('ceo') or {}
                if ceo.get('name'):
                    surname = person_key(ceo['name']).split(':')[0]
                    matches = [record for key, record in people.items() if key.split(':')[0] == surname]
                    if len(matches) == 1:
                        matches[0]['executive'].update({'is_ceo': True, 'total_comp': ceo.get('total_comp'), 'comp_year': ceo.get('year')})
                        matches[0]['executive'].setdefault('title', 'Chief Executive Officer')
                        matches[0]['sources'].append(proxy_doc)
                for name in ceo.get('named_executives') or []:
                    record = person(person_key(name), f'person:{cik}:{slug(name)}', name)
                    record['executive'].setdefault('title', 'Named executive officer')
                    record['executive'].setdefault('comp_year', ceo.get('year'))
                    record['sources'].append(proxy_doc)
            try:
                changes = sources.leadership_changes(self.sec, cik)
            except Exception as exc:
                errors.append(f'{symbol} 8-K: {exc}'[:120])
                changes = []
            for filing in reversed(changes):  # oldest first, so the latest change wins
                doc = batch.document(company, filing['accession'], form='8-K', filed=filing['filed'], url=filing['url'], name=f'{symbol} 8-K {filing["filed"]} (Item 5.02)',
                                     section='5.02')
                event = batch.entity('Event', {'uid': node_id('event', slug(f"{filing['accession']}-502")), 'name': f"{filing['filed']} · Leadership change",
                                               'kind': 'leadership_change', 'session': filing['filed'], 'url': filing['url']})
                batch.relate('HAS_EVENT', company, event, kind='leadership_change', as_of=filing['filed'], confidence='high', sources=[doc])
                for change in filing['events']:
                    record = person(person_key(change['name']), f'person:{cik}:{slug(change["name"])}', change['name'])
                    title = change.get('title') or ''
                    if change['action'] == 'departed':
                        for role in ('board', 'executive'):
                            if record[role]:
                                record[role]['until'] = change['date']
                    elif change['action'] == 'board' or (re.search(r'(?i)\b(board|director|chair)\b', title) and 'executive chair' not in title.lower()):
                        record['board'].update({'since': record['board'].get('since') or change['date'], 'title': title or record['board'].get('title'),
                                                'role': 'lead_independent' if 'lead independent' in title.lower() else 'chair' if 'chair' in title.lower() else 'director'})
                    else:
                        ceo_now = bool(re.search(r'(?i)chief executive', title))
                        record['executive'].update({'title': title or record['executive'].get('title'), 'since': change['date'],
                                                    'is_ceo': True if ceo_now else (False if change['action'] == 'transition' else record['executive'].get('is_ceo'))})
                        if 'executive chair' in title.lower():
                            record['board'].update({'role': 'chair', 'title': title})
                    record['excerpts'].append(change['excerpt'])
                    record['sources'].append(doc)
                    counts['changes'] += 1
            for record in people.values():
                if record['label'] == 'Person':
                    named = record.get('spoken') or record['uid'] not in batch.entities.get('Person', {})  # a proxy spelling from another company stays
                    batch.entity('Person', {'uid': record['uid'], 'name': record['name'] if named else None, 'cik': record.get('cik'), 'filer_name': record.get('filer_name'),
                                            'age': record['board'].get('age')})
                elif record.get('cik') and record['cik'] not in listed:
                    batch.entity('Company', {'uid': record['uid'], 'name': record['name'], 'kind': 'private', 'cik': record['cik']})
                if record['uid'].startswith('cik:'):
                    batch.aliases[record['uid']] = record['uid']
                common = {**{k: v for k, v in record['insider'].items() if v is not None}, 'sources': list(dict.fromkeys(record['sources'])) or None,
                          'excerpt': record['excerpts'][-1] if record['excerpts'] else None}
                weight = record['insider'].get('owned_shares')
                if record['board']:
                    board = {k: v for k, v in record['board'].items() if k != 'age'}
                    if record['executive'] and not record['executive'].get('until'):
                        board['independent'] = False  # an executive of the company is never an independent director
                    batch.relate('BOARD_MEMBER_OF', record['uid'], company, weight=weight, confidence='high', **board, **common)
                    counts['board'] += 1
                if record['executive']:
                    title = record['executive'].get('title') or ''
                    batch.relate('EXECUTIVE_OF', record['uid'], company, weight=weight, confidence='high',
                                 is_cfo=True if re.search(r'(?i)financial officer|\bcfo\b', title) else None, **record['executive'], **common)
                    counts['executives'] += 1
                if record['stake']:
                    batch.relate('OWNS_STAKE', record['uid'], company, weight=weight, confidence='high', **record['stake'], **common)
                if record['other'] and not (record['board'] or record['executive'] or record['stake']):
                    batch.relate('INSIDER_OF', record['uid'], company, weight=weight, confidence='high', **record['other'], **common)
                for source in set(record['sources']):
                    batch.relate('DISCLOSES', source, record['uid'], confidence='high')
                counts['people'] += 1
        return {**batch.write('leadership', scope={cik_uid(cik) for cik in companies.values()}), **counts, 'errors': errors[:10]}

    def step_annual(self, symbols: List[str]) -> Dict[str, Any]:
        """10-K: named customers (XBRL), subsidiaries (Exhibit 21) and the suppliers, customers, competitors and partners the text names."""
        batch, errors = Batch(self.graph), []
        counts = {'customers': 0, 'suppliers': 0, 'competitors': 0, 'partners': 0, 'subsidiaries': 0}
        listing, frontier = self.listing(), []
        names = NameIndex((name, cik_uid(cik)) for cik, name in listing['names'].items())
        companies = self._companies(symbols)

        def counterpart(name: str, uid: Optional[str]) -> str:
            uid = uid or names.match(name)
            if uid is None:
                # A short form ('Foxconn') or a listed name inside it; the canonical display keeps one organisation per company.
                hit = next(iter(self.matcher().find(name)), None)
                if hit:
                    uid, name = hit['uid'], hit['name'] if hit['uid'] is None else name
            if uid is None:
                uid = batch.entity('Company', {'uid': self.org_uid(name), 'name': name, 'kind': 'private'})
            elif uid.startswith('cik:'):
                frontier.extend(listing['tickers'].get(int(uid.split(':')[1]), [])[:1])
            return uid

        for symbol, cik in companies.items():
            company = cik_uid(cik)
            try:
                report = sources.annual_report(self.sec, cik)
            except Exception as exc:
                errors.append(f'{symbol}: {exc}'[:120])
                continue
            if not report:
                continue
            doc = batch.document(company, report['accession'], form='10-K', filed=report['filed'], url=report['url'], period=report.get('period'),
                                 name=f'{symbol} 10-K {report.get("period") or report["filed"]}')
            anonymous = [customer for customer in report['customers'] if sources.annual.is_anonymous(customer['name'])]
            batch.entity('Company', {'uid': company, 'anonymous_customers': len(anonymous)})
            structured = set()
            for customer in report['customers']:
                if customer in anonymous:
                    continue
                uid = counterpart(customer['name'], None)
                structured.add(uid)
                shares = ', '.join(f'{label} {value:.0%}' for label, value in (('revenue', customer['share']), ('receivables', customer['receivables_share'])) if value)
                batch.relate('SUPPLIES', company, uid, revenue_share=customer['share'], receivables_share=customer['receivables_share'], period=customer['period_end'],
                             as_of=customer['period_end'], confidence='high', sources=[doc], weight=customer['share'] or customer['receivables_share'],
                             excerpt=f"{customer['name']}: {shares} (10-K customer concentration, XBRL)")
                batch.relate('DISCLOSES', doc, uid, confidence='high')
                counts['customers'] += 1
            if report['subsidiaries']:
                exhibit = batch.document(company, report['accession'], part='ex21', form='EX-21', filed=report['filed'], url=report.get('exhibit21_url'),
                                         name=f'{symbol} subsidiaries (Exhibit 21)', section='Exhibit 21')
                for subsidiary in report['subsidiaries']:
                    uid = names.match(subsidiary['name']) or batch.entity('Company', {'uid': f"sub:{cik}:{slug(subsidiary['name'])}", 'name': subsidiary['name'],
                                                                                       'kind': 'subsidiary', 'incorporation': subsidiary['jurisdiction']})
                    if uid == company:
                        continue
                    batch.relate('SUBSIDIARY_OF', uid, company, jurisdiction=subsidiary['jurisdiction'], confidence='high', sources=[exhibit], as_of=report['filed'])
                    counts['subsidiaries'] += 1
            for found in sources.extract(report['sentences'], self.matcher(), self_uid=company, self_names=[listing['names'].get(cik, '')]):
                uid = counterpart(found['name'], found['uid'])
                if uid == company:
                    continue
                common = {'confidence': 'medium', 'sources': [doc], 'excerpt': found['excerpt'], 'as_of': report['filed']}
                if found['kind'] == 'supplier' and uid not in structured:  # a disclosed customer named near 'contract manufacturers' is not a supplier
                    batch.relate('SUPPLIES', uid, company, role=found.get('role'), single_source=found.get('single_source') or None, **common)
                elif found['kind'] == 'customer' and uid not in structured:
                    batch.relate('SUPPLIES', company, uid, revenue_share=found.get('revenue_share'), weight=found.get('revenue_share'), **common)
                elif found['kind'] == 'competitor':
                    batch.relate('COMPETES_WITH', company, uid, **common)
                elif found['kind'] == 'partner':
                    batch.relate('PARTNER_OF', company, uid, **common)
                else:
                    continue
                counts[{'supplier': 'suppliers', 'customer': 'customers', 'competitor': 'competitors', 'partner': 'partners'}[found['kind']]] += 1
                batch.relate('DISCLOSES', doc, uid, confidence='medium')
        earlier = json.loads(self.graph.get_meta('frontier') or '[]')  # counterparties found by earlier builds stay queued
        self.graph.set_meta('frontier', json.dumps([t for t in dict.fromkeys([*frontier, *earlier]) if t not in companies and t not in self.everyone][:FRONTIER * 2]))
        return {**batch.write('annual', scope={cik_uid(cik) for cik in companies.values()}), **counts, 'errors': errors[:10]}

    # Holdings -----------------------------------------------------------------------------------
    def _resolver(self):
        """Holding → company uid via the alias crosswalk (LEI, CUSIP, ISIN, ticker), the CUSIP issuer prefix, then the normalized name."""
        listing = self.listing()
        names = NameIndex((name, cik_uid(cik)) for cik, name in listing['names'].items())
        learned: Dict[str, str] = {}
        # The first six CUSIP characters identify the issuer, so one known security resolves its siblings.
        issuers: Dict[str, Optional[str]] = {}
        for key, uid in self.graph.aliases_with_prefix('cusip:').items():
            stem = key[6:12]
            issuers[stem] = uid if issuers.get(stem, uid) == uid else None

        def keys_of(row: Dict[str, Any]) -> List[str]:
            return [k for k in (row.get('lei') and alias('lei', row['lei']), row.get('cusip') and alias('cusip', row['cusip']),
                                row.get('isin') and alias('isin', row['isin'])) if k]

        def resolve(rows: List[Dict[str, Any]]) -> List[Optional[str]]:
            known = {**self.graph.resolve([k for row in rows for k in keys_of(row)]), **learned}
            out = []
            for row in rows:
                uid = next((known[k] for k in keys_of(row) if k in known), None)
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
                    for key in [*keys_of(row), *([alias('cusip', cusip)] if cusip else [])]:
                        if key not in known:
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
        batch, report = Batch(self.graph), {}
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
            name = (found['series_name'] or label).title()
            classes = listing['series'].get(series, [])
            equity = [row for row in found['holdings'] if row.get('asset_cat') == 'EC' and row.get('payoff') != 'Short']
            batch.entity('Fund', {'uid': uid, 'name': name, 'series_id': series, 'net_assets': found['net_assets'], 'holdings_count': len(found['holdings']),
                                  'period': found['period'], 'filed': found['filed'], 'lei': found['series_lei'], 'trust': found['trust_name'],
                                  'fund_type': 'etf' if any(share['ticker'].upper() in listing['by_ticker'] for share in classes) else 'mutual'})
            doc = batch.document(uid, found['accession'], form='NPORT-P', filed=found['filed'], period=found['period'], name=f"{name} N-PORT {found['period']}",
                                 url=archive_url(found['trust_cik'], found['accession'], 'primary_doc.xml'))
            if found['trust_cik']:
                if found['trust_cik'] not in listing['names']:
                    batch.entity('Company', {'uid': trust, 'name': (found['trust_name'] or '').title() or None, 'cik': found['trust_cik'], 'lei': found['trust_lei'], 'kind': 'trust'})
                batch.relate('SERIES_OF', uid, trust, confidence='high', sources=[doc])
                batch.aliases[alias('cik', str(found['trust_cik']))] = trust
            batch.aliases[alias('series', series)] = uid
            if found['series_lei']:
                batch.aliases[alias('lei', found['series_lei'])] = uid
            for share in classes:
                ticker = share['ticker'].upper()
                batch.entity('Security', {'uid': tid(ticker), 'name': ticker, 'symbol': ticker, 'class_id': share['class'], 'series_id': series,
                                          'security_type': 'etf' if ticker in listing['by_ticker'] or ticker in ETFS else 'mutual_fund'})
                batch.relate('SHARE_CLASS_OF', tid(ticker), uid, class_id=share['class'], confidence='high')
                batch.aliases[alias('ticker', ticker)] = tid(ticker)
                batch.aliases[alias('class', share['class'])] = tid(ticker)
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
                batch.relate('FUND_HOLDS', uid, holder, weight=round(entry['pct'] / 100, 6), value=round(entry['value']), shares=entry['shares'],
                             cusips=sorted(c for c in entry['cusips'] if c), period=found['period'], as_of=found['period'], confidence='high', sources=[doc])
            report[series] = {'holdings': len(equity), 'matched_issuers': len(by_issuer)}
        batch.aliases = {**learned, **batch.aliases}
        return {**batch.write('funds'), 'funds': report, 'identifiers_learned': len(learned)}

    def step_managers(self, symbols: List[str]) -> Dict[str, Any]:
        resolve, learned = self._resolver()
        batch, report = Batch(self.graph), {}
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
            batch.entity('Company', {'uid': uid, 'name': None if listed else label, 'cik': cik, 'kind': None if listed else 'asset_manager', 'manager': True,
                                     'reported_value_13f': found['total_value'], 'positions_13f': len(found['positions']), 'period_13f': found['period'], 'filed_13f': found['filed']})
            doc = batch.document(uid, found['accession'], form='13F-HR', filed=found['filed'], period=found['period'], name=f'{label} 13F {found["period"]}',
                                 url=f"https://www.sec.gov/Archives/edgar/data/{cik}/{found['accession'].replace('-', '')}/")
            positions = found['positions']
            by_issuer: Dict[str, Dict[str, Any]] = {}
            for row, issuer in zip(positions, resolve([{'cusip': row['cusip'], 'name': row['name']} for row in positions])):
                if issuer is None or issuer == uid:
                    continue
                entry = by_issuer.setdefault(issuer, {'value': 0.0, 'shares': 0.0, 'calls': 0.0, 'puts': 0.0, 'cusips': set()})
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
                batch.relate('HOLDS', uid, issuer, weight=round(entry['value'] / total, 6), value=round(entry['value']), shares=entry['shares'],
                             call_value=round(entry['calls']) or None, put_value=round(entry['puts']) or None, cusips=sorted(entry['cusips']),
                             period=found['period'], as_of=found['period'], confidence='high', sources=[doc])
            report[label] = {'positions': len(positions), 'matched_issuers': len(by_issuer), 'period': found['period']}
        batch.aliases = learned
        return {**batch.write('managers'), 'managers': report, 'identifiers_learned': len(learned)}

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
        everyone = list(dict.fromkeys([*symbols, *self.everyone]))
        closes = self._closes(list(dict.fromkeys([*everyone, BENCHMARK])))
        if closes.shape[1] < 2:
            return {'skipped': 'not enough price history'}
        returns = np.log(closes).diff()
        batch = Batch(self.graph)
        names = [s for s in closes.columns if s != BENCHMARK or BENCHMARK in everyone]
        corr = returns[names].corr(min_periods=120)
        as_of = closes.index[-1].date().isoformat()
        new = set(symbols)
        for i, a in enumerate(names):
            for b in names[i + 1:]:
                if a not in new and b not in new:  # pairs of symbols built earlier keep their links
                    continue
                rho = corr.loc[a, b]
                if not np.isfinite(rho) or abs(rho) < 0.5:
                    continue
                batch.relate('CORRELATED', tid(a), tid(b), weight=round(float(rho), 4), window='about 1 year of daily returns', as_of=as_of, confidence='high')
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
                            batch.relate('COINTEGRATED', tid(a), tid(b), weight=round(1 - float(p_value), 4), p_value=round(float(p_value), 5), hedge_ratio=round(hedge, 4),
                                         half_life_days=round(half_life, 1) if half_life else None, as_of=as_of, confidence='high')
        if BENCHMARK in closes:
            market = returns[BENCHMARK]
            for symbol in symbols:
                if symbol == BENCHMARK or symbol not in returns:
                    continue
                pair = pd.concat([returns[symbol], market], axis=1).dropna()
                if len(pair) > 120 and pair.iloc[:, 1].var() > 0:
                    beta = float(pair.cov().iloc[0, 1] / pair.iloc[:, 1].var())
                    batch.relate('BETA_TO', tid(symbol), tid(BENCHMARK), weight=round(beta, 4), correlation=round(float(pair.corr().iloc[0, 1]), 4), as_of=as_of, confidence='high')
        for symbol in closes.columns:
            batch.entity('Security', security(symbol))
        result = batch.write('prices', scope={tid(s) for s in symbols})
        return {**result, 'correlated': sum(r['type'] == 'CORRELATED' for r in batch.relations), 'cointegrated': sum(r['type'] == 'COINTEGRATED' for r in batch.relations)}

    def step_news(self, symbols: List[str]) -> Dict[str, Any]:
        batch = Batch(self.graph)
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
                node = batch.entity('Social', {'uid': node_id('social', symbol), 'name': f'{symbol} social', 'posts': len(social),
                                               'sentiment': round(float(np.mean([i['sentiment'] for i in social])), 3),
                                               'bullish_share': round(sum(i['direction'] == 'bullish' for i in social) / len(social), 3)})
                batch.entity('Security', security(symbol))
                batch.relate('MENTIONS', node, tid(symbol), weight=float(len(social)), confidence='medium')
            for item in [i for i in items if i['kind'] == 'news'][:15]:
                article = batch.entity('Article', {'uid': node_id('article', item['id'][:16]), 'name': item['title'][:120], 'url': item['url'], 'source': item['source'],
                                                   'published_at': item.get('published_at'), 'sentiment': item['sentiment'], 'events': item.get('events'),
                                                   'direction': item['direction']})
                for ticker in item['tickers']:
                    batch.entity('Security', security(ticker))
                    batch.relate('MENTIONS', article, tid(ticker), weight=item['sentiment'], as_of=item.get('published_at'), confidence='medium')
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
                batch.entity('Security', security(a))
                batch.entity('Security', security(b))
                batch.relate('CO_MENTIONED', tid(a), tid(b), weight=float(count), items=count, window_days=30, confidence='medium')
        return {**batch.write('news', scope={tid(s) for s in symbols}), 'co_mentioned': sum(r['type'] == 'CO_MENTIONED' for r in batch.relations)}

    def step_events(self, symbols: List[str]) -> Dict[str, Any]:
        from quanterm.events import EventsService
        service = self._events or EventsService(self.sec, history=self.history)
        start, end = (date.today() - timedelta(days=365)).isoformat(), date.today().isoformat()
        batch, errors = Batch(self.graph), []
        companies = self._companies(symbols)
        for symbol, cik in companies.items():
            try:
                found = service.events(symbol, start, end, types=['earnings', 'acquisition', 'management_change', 'restatement', 'material_agreement', 'bankruptcy'],
                                       include_prices=False)['events']
            except Exception as exc:
                errors.append(f'{symbol}: {exc}'[:120])
                continue
            for event in found[:40]:
                key = batch.entity('Event', {'uid': node_id('event', slug(f"{event.get('accession') or event['session']}-{event['type']}")), 'name': f"{event['session']} · {event['label']}",
                                             'kind': event['type'], 'session': event['session'], 'timing': event.get('timing'), 'url': event.get('url'), 'eps': event.get('eps_reported')})
                batch.relate('HAS_EVENT', cik_uid(cik), key, kind=event['type'], as_of=event['session'], confidence='high')
        return {**batch.write('events', scope={cik_uid(cik) for cik in companies.values()}), 'errors': errors[:5]}

    def step_options(self, symbols: List[str]) -> Dict[str, Any]:
        from quanterm.options.service import OptionsMetricsService
        service = self._options or OptionsMetricsService(self.store)
        batch = Batch(self.graph)
        for symbol in symbols:
            records = service.records(symbol, limit=1)
            if not records:
                continue
            latest = records[-1]
            key = batch.entity('Options', {'uid': node_id('options', symbol), 'name': f'{symbol} options', **{k: latest.get(k) for k in (
                'session', 'atm_iv_30', 'term_slope', 'skew_25d', 'put_call_volume', 'gamma_exposure', 'iv_rv_spread')}})
            batch.entity('Security', security(symbol))
            batch.relate('HAS_OPTIONS', tid(symbol), key, weight=latest.get('atm_iv_30'), as_of=latest.get('session'), confidence='high')
        return batch.write('options', scope={tid(s) for s in symbols})

    def step_portfolio(self, symbols: List[str]) -> Dict[str, Any]:
        from quanterm.storage.multi import MultiBookStore
        from quanterm.portfolio.multi import value_book
        batch = Batch(self.graph)
        for book in MultiBookStore(self.store).all():
            valued = value_book(book)
            equity = float(valued['equity']) or 1.0
            key = batch.entity('Book', {'uid': node_id('book', book['id']), 'name': book['name'], 'equity': float(valued['equity']), 'cash': float(valued['cash'])})
            for item in valued['instruments']:
                if float(item['quantity']) == 0:
                    continue
                symbol = (item.get('underlying') or item['symbol']) if item['kind'] == 'option' else item['symbol']
                batch.entity('Security', security(symbol))
                option = {'right': item.get('right'), 'strike': float(item['strike']) if item.get('strike') is not None else None, 'expiry': item.get('expiry')} \
                    if item['kind'] == 'option' else {}
                batch.relate('BOOK_HOLDS', key, tid(symbol), weight=round(float(item['market_value']) / equity, 4), instrument=item['symbol'], kind=item['kind'],
                             quantity=str(item['quantity']), **option)
        return batch.write('portfolio')

    def step_strategies(self, symbols: List[str]) -> Dict[str, Any]:
        from quanterm.live.signals import SignalStore
        from quanterm.research import blocks
        batch = Batch(self.graph)
        for record in SignalStore(self.store).list():
            latest = SignalStore(self.store).latest(record['id'])
            key = batch.entity('Strategy', {'uid': node_id('strategy', record['id']), 'name': record['name'], 'status': record['status'], 'kind': record.get('kind', 'single'),
                                            'last_action': latest.get('action') if latest else None})
            if record.get('kind') == 'portfolio':
                weights = (latest or {}).get('targets') or {}
                for symbol in record['portfolio']['universe']:
                    batch.entity('Security', security(symbol))
                    batch.relate('TRADES', key, tid(symbol), weight=weights.get(symbol, 0.0))
                continue
            batch.entity('Security', security(record['symbol']))
            batch.relate('TRADES', key, tid(record['symbol']), weight=(latest or {}).get('target_weight'))
            definition = record.get('strategy_definition') or {}
            if definition.get('kind') == 'pipeline':
                for other in blocks.cross_symbols(definition):
                    batch.entity('Security', security(other))
                    batch.relate('READS', key, tid(other), weight=1.0)
        return batch.write('strategies')
