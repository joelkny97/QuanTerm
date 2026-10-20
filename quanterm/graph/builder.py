"""Build the relationship graph from everything QuanTerm already stores or can fetch.

Steps (each replaces only its own edges):

- ``companies``: company names, SEC industry (SIC) and sector; ETFs, indices and crypto typed by instrument
- ``prices``: return correlations (|ρ| ≥ 0.5 over ~1 year), Engle–Granger cointegrated pairs
  (p < 0.05, with hedge ratio and spread half-life) and beta to SPY
- ``news``: recent articles (MENTIONS, weighted by sentiment), a social summary per stock and
  CO_MENTIONED edges between tickers that appear in the same items
- ``events``: earnings releases and material 8-K events (needs QUANTERM_SEC_USER_AGENT)
- ``options``: the latest options-metrics capture (IV, skew, put/call, gamma exposure)
- ``portfolio``: paper books and what they hold (options linked to their underlying)
- ``strategies``: armed strategies, what they trade and which instruments they read

A step that cannot run (no SEC contact, provider down) is skipped and reported; the rest still run.
"""
from __future__ import annotations

import math
import re
from datetime import date, timedelta
from typing import Any, Callable, Dict, List, Optional, Sequence

import numpy as np
import pandas as pd

from .store import GraphStore, node_id

STEPS = ('companies', 'prices', 'news', 'events', 'options', 'portfolio', 'strategies')
MAX_UNIVERSE = 60
BENCHMARK = 'SPY'
SIC_DIVISIONS = [(100, 999, 'Agriculture, forestry & fishing'), (1000, 1499, 'Mining'), (1500, 1799, 'Construction'), (2000, 3999, 'Manufacturing'),
                 (4000, 4999, 'Transportation, communications & utilities'), (5000, 5199, 'Wholesale trade'), (5200, 5999, 'Retail trade'),
                 (6000, 6799, 'Finance, insurance & real estate'), (7000, 8999, 'Services'), (9100, 9729, 'Public administration')]


def slug(text: str) -> str:
    return re.sub(r'[^a-z0-9]+', '-', text.lower()).strip('-')[:60] or 'unknown'


def sector_of(sic: Optional[int]) -> Optional[str]:
    if not sic:
        return None
    return next((name for low, high, name in SIC_DIVISIONS if low <= sic <= high), None)


def instrument_node(symbol: str, label: Optional[str] = None, **props: Any) -> Dict[str, Any]:
    from quanterm.core.instruments import lookup
    try:
        kind = {'equity': 'stock', 'index': 'index', 'crypto': 'crypto', 'fx': 'macro', 'future': 'macro'}.get(lookup(symbol).asset_class, 'stock')
    except ValueError:
        kind = 'stock'
    if symbol in ETFS:
        kind = 'etf'
    return {'id': node_id(kind, symbol), 'type': kind, 'label': label, 'props': {'symbol': symbol, **props}}


ETFS = {'SPY', 'QQQ', 'IWM', 'DIA', 'XLK', 'XLF', 'XLE', 'XLV', 'XLY', 'XLP', 'XLI', 'XLU', 'XLB', 'XLRE', 'XLC', 'SMH', 'SOXX', 'ARKK', 'TLT', 'GLD', 'USO', 'VTI', 'VOO', 'EEM', 'EFA', 'HYG', 'LQD'}


def sid(symbol: str) -> str:
    """Graph id of an instrument symbol (type from the instrument catalog)."""
    return instrument_node(symbol)['id']


class GraphBuilder:
    def __init__(self, graph: GraphStore, store: Any, *, history: Any = None, sec: Any = None, events: Any = None, news: Any = None,
                 options: Any = None, progress: Callable[[float, str], None] = lambda *_: None) -> None:
        self.graph, self.store = graph, store
        self._history, self._sec, self._events, self._news, self._options = history, sec, events, news, options
        self.progress = progress
        self.seeds: List[str] = []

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

    def build(self, seeds: Sequence[str] = (), steps: Sequence[str] = STEPS) -> Dict[str, Any]:
        unknown = set(steps) - set(STEPS)
        if unknown:
            raise ValueError(f'unknown steps: {", ".join(sorted(unknown))}')
        self.seeds = [s.upper() for s in seeds]
        symbols = self.universe(seeds)
        if not symbols:
            raise ValueError('nothing to build: give a symbol or add symbols to the watchlist')
        report: Dict[str, Any] = {'universe': symbols, 'steps': {}}
        for index, step in enumerate(steps):
            self.progress(0.05 + 0.9 * index / len(steps), f'graph: {step}')
            try:
                report['steps'][step] = getattr(self, f'step_{step}')(symbols)
            except Exception as exc:  # one failing source must not stop the rest
                report['steps'][step] = {'skipped': f'{type(exc).__name__}: {exc}'[:300]}
        report['stats'] = self.graph.stats()
        return report

    # Steps -------------------------------------------------------------------------------------
    def step_companies(self, symbols: List[str]) -> Dict[str, Any]:
        nodes, edges, skipped = [], [], []
        for symbol in symbols:
            node = instrument_node(symbol)
            if node['type'] == 'stock':
                try:
                    company = self.sec.company(symbol)
                    profile = self.sec.submissions(company['cik'])['profile']
                    sic = int(profile['sic']) if profile.get('sic') else None
                    node.update(label=company['name'], props={**node['props'], 'cik': company['cik'], 'sic': sic, 'exchanges': profile.get('exchanges'),
                                                              'website': profile.get('website'), 'fiscal_year_end': profile.get('fiscalYearEnd')})
                    if profile.get('sicDescription'):
                        industry = node_id('industry', slug(profile['sicDescription']))
                        nodes.append({'id': industry, 'type': 'industry', 'label': profile['sicDescription'].title(), 'props': {'sic': sic}})
                        edges.append({'src': node['id'], 'dst': industry, 'type': 'IN_INDUSTRY', 'weight': 1.0})
                        sector = sector_of(sic)
                        if sector:
                            nodes.append({'id': node_id('sector', slug(sector)), 'type': 'sector', 'label': sector, 'props': {}})
                            edges.append({'src': industry, 'dst': node_id('sector', slug(sector)), 'type': 'IN_SECTOR', 'weight': 1.0})
                except Exception as exc:
                    skipped.append(f'{symbol}: {exc}'[:120])
            nodes.append(node)
        self.graph.upsert_nodes(nodes)
        self.graph.replace_edges('companies', edges, scope={sid(s) for s in symbols})
        return {'nodes': len(nodes), 'edges': len(edges), 'not_found': skipped[:10]}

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
                edges.append({'src': sid(a), 'dst': sid(b), 'type': 'CORRELATED', 'weight': round(float(rho), 4), 'props': {'window': 'about 1 year of daily returns'}})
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
                            edges.append({'src': sid(a), 'dst': sid(b), 'type': 'COINTEGRATED', 'weight': round(1 - float(p_value), 4),
                                          'props': {'p_value': round(float(p_value), 5), 'hedge_ratio': round(hedge, 4), 'half_life_days': round(half_life, 1) if half_life else None}})
        if BENCHMARK in closes:
            market = returns[BENCHMARK]
            for symbol in symbols:
                if symbol == BENCHMARK or symbol not in returns:
                    continue
                pair = pd.concat([returns[symbol], market], axis=1).dropna()
                if len(pair) > 120 and pair.iloc[:, 1].var() > 0:
                    beta = float(pair.cov().iloc[0, 1] / pair.iloc[:, 1].var())
                    edges.append({'src': sid(symbol), 'dst': sid(BENCHMARK), 'type': 'BETA_TO', 'weight': round(beta, 4),
                                  'props': {'correlation': round(float(pair.corr().iloc[0, 1]), 4)}})
        self.graph.upsert_nodes([instrument_node(s) for s in closes.columns])
        self.graph.replace_edges('prices', edges, scope={sid(s) for s in symbols})
        return {'edges': len(edges), 'correlated': sum(e['type'] == 'CORRELATED' for e in edges), 'cointegrated': sum(e['type'] == 'COINTEGRATED' for e in edges)}

    def step_news(self, symbols: List[str]) -> Dict[str, Any]:
        nodes, edges = [], []
        co: Dict[tuple, int] = {}
        counted: set = set()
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
                edges.append({'src': node, 'dst': sid(symbol), 'type': 'MENTIONS', 'weight': float(len(social))})
            for item in [i for i in items if i['kind'] == 'news'][:15]:
                article = node_id('article', item['id'][:16])
                nodes.append({'id': article, 'type': 'article', 'label': item['title'][:120], 'props': {
                    'url': item['url'], 'source': item['source'], 'published_at': item.get('published_at'), 'sentiment': item['sentiment'],
                    'events': item.get('events'), 'direction': item['direction']}})
                for ticker in item['tickers']:
                    edges.append({'src': article, 'dst': sid(ticker), 'type': 'MENTIONS', 'weight': item['sentiment']})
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
                edges.append({'src': sid(a), 'dst': sid(b), 'type': 'CO_MENTIONED', 'weight': float(count), 'props': {'items': count, 'window_days': 30}})
        self.graph.upsert_nodes(nodes + [instrument_node(t) for pair in co for t in pair if co[pair] >= 2])
        self.graph.replace_edges('news', edges)
        return {'nodes': len(nodes), 'edges': len(edges), 'co_mentioned': sum(e['type'] == 'CO_MENTIONED' for e in edges)}

    def step_events(self, symbols: List[str]) -> Dict[str, Any]:
        from quanterm.events import EventsService
        service = self._events or EventsService(self.sec, history=self.history)
        start, end = (date.today() - timedelta(days=365)).isoformat(), date.today().isoformat()
        nodes, edges, skipped = [], [], []
        for symbol in symbols:
            if instrument_node(symbol)['type'] != 'stock':
                continue
            try:
                found = service.events(symbol, start, end, types=['earnings', 'acquisition', 'management_change', 'restatement', 'material_agreement', 'bankruptcy'],
                                       include_prices=False)['events']
            except Exception as exc:
                skipped.append(f'{symbol}: {exc}'[:120])
                continue
            for event in found[:40]:
                key = node_id('event', slug(f"{event.get('accession') or event['session']}-{event['type']}"))
                nodes.append({'id': key, 'type': 'event', 'label': f"{event['session']} · {event['label']}", 'props': {
                    'kind': event['type'], 'session': event['session'], 'timing': event.get('timing'), 'url': event.get('url'), 'eps': event.get('eps_reported')}})
                edges.append({'src': sid(symbol), 'dst': key, 'type': 'HAS_EVENT', 'weight': 1.0, 'props': {'kind': event['type']}})
        self.graph.upsert_nodes(nodes)
        self.graph.replace_edges('events', edges, scope={sid(s) for s in symbols})
        return {'nodes': len(nodes), 'edges': len(edges), 'skipped': skipped[:5]}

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
            edges.append({'src': sid(symbol), 'dst': key, 'type': 'HAS_OPTIONS', 'weight': latest.get('atm_iv_30')})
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
                target = sid(item.get('underlying') or item['symbol']) if item['kind'] == 'option' else sid(item['symbol'])
                edges.append({'src': key, 'dst': target, 'type': 'HOLDS', 'weight': weight,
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
                    edges.append({'src': key, 'dst': sid(symbol), 'type': 'TRADES', 'weight': weights.get(symbol, 0.0)})
                continue
            edges.append({'src': key, 'dst': sid(record['symbol']), 'type': 'TRADES', 'weight': (latest or {}).get('target_weight')})
            definition = record.get('strategy_definition') or {}
            if definition.get('kind') == 'pipeline':
                for other in blocks.cross_symbols(definition):
                    edges.append({'src': key, 'dst': sid(other), 'type': 'READS', 'weight': 1.0})
        self.graph.upsert_nodes(nodes)
        self.graph.replace_edges('strategies', edges)
        return {'nodes': len(nodes), 'edges': len(edges)}
