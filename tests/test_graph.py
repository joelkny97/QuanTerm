"""Relationship graph: store (Kùzu, and the Neo4j wiring with a fake driver), builder steps on synthetic data and API (offline)."""
from __future__ import annotations

import time
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pandas as pd
import pytest

from quanterm.graph.builder import GraphBuilder, sid
from quanterm.graph.store import GraphStore
from quanterm.storage import ResearchStore


def edge(src, dst, kind='CORRELATED', weight=0.8):
    return {'src': src, 'dst': dst, 'type': kind, 'weight': weight}


def test_store_merges_nodes_replaces_step_edges_and_walks_neighborhoods(tmp_path) -> None:
    graph = GraphStore(str(tmp_path / 'g.kuzu'))
    graph.upsert_nodes([{'id': 'stock:AAPL', 'type': 'stock', 'label': 'Apple', 'props': {'sector': 'tech'}}])
    graph.upsert_nodes([{'id': 'stock:AAPL', 'type': 'stock', 'label': 'Apple Inc.', 'props': {'cik': 320193, 'sector': None}}])
    assert graph.node('stock:AAPL')['props'] == {'sector': 'tech', 'cik': 320193}, 'later steps add properties and never erase them'
    graph.replace_edges('prices', [edge('stock:AAPL', 'stock:MSFT'), edge('stock:MSFT', 'stock:NVDA', weight=0.6)])
    graph.replace_edges('companies', [edge('stock:AAPL', 'industry:computers', 'IN_INDUSTRY', 1.0)])
    graph.replace_edges('prices', [edge('stock:AAPL', 'stock:MSFT', weight=0.9)], scope={'stock:AAPL'})
    found = {(e['src'], e['dst']): e for e in graph.edges_of('stock:MSFT')}
    assert found[('stock:AAPL', 'stock:MSFT')]['weight'] == 0.9 and ('stock:MSFT', 'stock:NVDA') in found, 'scoped rebuild leaves other edges alone'
    assert graph.node('stock:NVDA')['label'] == 'NVDA', 'missing endpoints become bare nodes'

    one = graph.neighborhood('stock:AAPL')
    assert {n['id'] for n in one['nodes']} == {'stock:AAPL', 'stock:MSFT', 'industry:computers'}
    two = graph.neighborhood('stock:AAPL', depth=2, types=['CORRELATED'])
    assert {n['id']: n['hop'] for n in two['nodes']} == {'stock:AAPL': 0, 'stock:MSFT': 1, 'stock:NVDA': 2}
    assert graph.stats()['edges'] == {'CORRELATED': 2, 'IN_INDUSTRY': 1} and graph.stats()['engine'] == 'kuzu'
    assert [n['id'] for n in graph.search('apple')] == ['stock:AAPL']
    assert graph.query('MATCH (n:Node) WHERE n.type = $t RETURN count(*)', {'t': 'stock'}) == [[3]]
    with pytest.raises(ValueError):
        graph.query('MATCH (n:Node) DETACH DELETE n')


class FakeSession:
    def __init__(self, log):
        self.log = log

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def run(self, query, params=None):
        self.log.append(('write', query))
        return [{'value': 1}] if query.startswith('RETURN') else []

    def execute_read(self, work):
        class Tx:
            run = lambda _, query, params=None: (self.log.append(('read', query)), [{'n': 'stock:AAPL'}])[1]
        return work(Tx())


class FakeRecord(dict):
    def values(self):
        return list(super().values())


def test_neo4j_engine_uses_the_server_with_the_same_cypher(tmp_path, monkeypatch) -> None:
    log = []
    class Driver:
        def session(self):
            return FakeSession(log)
        def close(self):
            log.append(('close', None))
    monkeypatch.setenv('QUANTERM_GRAPH_URL', 'bolt://neo4j:7687')
    monkeypatch.setattr(GraphStore, '_neo4j', lambda self: Driver())
    graph = GraphStore()
    assert graph.engine == 'neo4j' and graph.path is None
    assert any('CREATE CONSTRAINT quanterm_node_id' in query for _, query in log)
    assert graph.query('MATCH (n:Node) RETURN n.id') == [['stock:AAPL']]
    assert log[-1][0] == 'read', 'exploratory queries run in a read transaction the server enforces'
    assert GraphStore(path=str(tmp_path / 'x.kuzu')).engine == 'kuzu', 'an explicit path still means the embedded engine'


def walk(seed, n, scale=0.012):
    return np.random.default_rng(seed).normal(0, scale, n)


class FakeHistory:
    def __init__(self):
        days = pd.bdate_range(end=date.today(), periods=300)
        market = walk(1, 300)
        pep = 0.9 * market + walk(2, 300, 0.008)
        noise = np.zeros(300)
        for i in range(1, 300):  # stationary spread, so KO and PEP are cointegrated
            noise[i] = 0.7 * noise[i - 1] + walk(3, 300, 0.003)[i]
        log_pep = np.log(50) + np.cumsum(pep)
        series = {'SPY': np.exp(np.log(500) + np.cumsum(market)), 'PEP': np.exp(log_pep), 'KO': np.exp(0.2 + 0.8 * log_pep + noise),
                  'XOM': np.exp(np.log(100) + np.cumsum(walk(4, 300, 0.02)))}
        self.rows = {symbol: [{'timestamp': day.date().isoformat(), 'open': c, 'high': c, 'low': c, 'close': c, 'volume': 1} for day, c in zip(days, closes)]
                     for symbol, closes in series.items()}

    def fetch(self, symbol, start, end):
        if symbol not in self.rows:
            raise ValueError('no bars')
        return {'rows': self.rows[symbol]}


class FakeSec:
    PROFILES = {'KO': (21344, 'COCA COLA CO', 2080, 'BEVERAGES'), 'PEP': (77476, 'PEPSICO INC', 2080, 'BEVERAGES')}

    def company(self, symbol):
        if symbol not in self.PROFILES:
            raise ValueError('not an SEC registrant')
        cik, name, _, _ = self.PROFILES[symbol]
        return {'cik': cik, 'name': name}

    def submissions(self, cik):
        _, _, sic, description = next(p for p in self.PROFILES.values() if p[0] == cik)
        return {'profile': {'sic': str(sic), 'sicDescription': description}}


class BrokenEvents:
    def events(self, *args, **kwargs):
        raise RuntimeError('SEC unavailable')


def news_service(store):
    from quanterm.news.service import NewsService
    now = datetime.now(timezone.utc)
    def item(i, title, kind='news', symbols=('KO',)):
        return {'id': f'id{i}', 'provider': 'fake', 'source': 'Fake', 'kind': kind, 'title': title, 'summary': '', 'url': f'https://x/{i}',
                'published_at': (now - timedelta(hours=i)).isoformat(), 'author': None, 'symbols': list(symbols), 'provider_sentiment': None, 'meta': {}}
    feed = [item(1, 'Coca-Cola and $PEP rally as soda demand beats'), item(2, '$KO vs $PEP: which beverage giant wins'),
            item(3, '$KO to the moon', kind='social')]
    news = NewsService(store, fetchers={'fake': lambda symbol: feed}, names=lambda symbol: {}, clock=lambda: datetime.now(timezone.utc))
    news.fetch('KO')
    return news


def test_builder_links_companies_prices_news_and_skips_failing_steps(tmp_path) -> None:
    store = ResearchStore(str(tmp_path / 'r.sqlite3'))
    graph = GraphStore(str(tmp_path / 'g.kuzu'))
    builder = GraphBuilder(graph, store, history=FakeHistory(), sec=FakeSec(), events=BrokenEvents(), news=news_service(store))
    builder.universe = lambda seeds=(): ['KO', 'PEP', 'XOM']  # keep the default watchlist out of it
    report = builder.build(['KO'], steps=['companies', 'prices', 'news', 'events'])
    assert report['steps']['events'] == {'nodes': 0, 'edges': 0, 'skipped': ['KO: SEC unavailable', 'PEP: SEC unavailable', 'XOM: SEC unavailable']}

    assert graph.node(sid('KO'))['label'] == 'COCA COLA CO' and graph.node(sid('KO'))['props']['cik'] == 21344
    ko = {(e['type'], e['dst'] if e['src'] == sid('KO') else e['src']): e for e in graph.edges_of(sid('KO'))}
    assert ('IN_INDUSTRY', 'industry:beverages') in ko and graph.edges_of('industry:beverages', ['IN_SECTOR'])[0]['dst'] == 'sector:manufacturing'
    assert ko[('CORRELATED', sid('PEP'))]['weight'] > 0.7
    coint = ko[('COINTEGRATED', sid('PEP'))]['props']
    assert coint['p_value'] < 0.05 and coint['hedge_ratio'] == pytest.approx(0.8, abs=0.1) and 0 < coint['half_life_days'] < 10
    assert ('CORRELATED', sid('XOM')) not in ko, 'unrelated names are not linked'
    assert ko[('BETA_TO', sid('SPY'))]['weight'] == pytest.approx(0.72, abs=0.15)
    assert ko[('CO_MENTIONED', sid('PEP'))]['weight'] == 2.0
    assert ko[('MENTIONS', 'social:KO')]['weight'] == 1.0
    articles = [e for e in graph.edges_of(sid('PEP'), ['MENTIONS']) if e['src'].startswith('article:')]
    assert len(articles) == 2 and graph.node(articles[0]['src'])['props']['url'].startswith('https://x/')
    assert set(report['stats']['nodes']) >= {'stock', 'etf', 'industry', 'sector', 'article', 'social'}

    report = builder.build(['KO'], steps=['prices'])
    assert sum(1 for e in graph.edges_of(sid('KO')) if e['type'] == 'CORRELATED') == 1, 'rebuilding a step replaces its edges instead of duplicating them'


def test_graph_api(tmp_path, monkeypatch) -> None:
    from services.api import create_app
    from quanterm.graph import builder
    graph = GraphStore(str(tmp_path / 'g.kuzu'))
    graph.upsert_nodes([{'id': 'stock:KO', 'type': 'stock', 'label': 'Coca-Cola', 'props': {}}])
    graph.replace_edges('prices', [edge('stock:KO', 'stock:PEP'), edge('stock:PEP', 'etf:SPY', 'BETA_TO', 0.6)])
    client = create_app(store=ResearchStore(str(tmp_path / 'r.sqlite3')), graph=lambda: graph).test_client()
    body = client.get('/v1/graph/KO?depth=2').json
    assert body['node']['label'] == 'Coca-Cola' and {n['id'] for n in body['nodes']} == {'stock:KO', 'stock:PEP', 'etf:SPY'}
    assert {n['id'] for n in client.get('/v1/graph/KO?types=BETA_TO').json['nodes']} == {'stock:KO'}
    assert client.get('/v1/graph/node/etf:SPY').json['edges'][0]['type'] == 'BETA_TO'
    assert client.get('/v1/graph/KO?types=FRIENDS').status_code == 400
    assert client.get('/v1/graph/stats').json['edges'] == {'CORRELATED': 1, 'BETA_TO': 1}
    assert client.get('/v1/graph/search?q=coca').json['results'][0]['id'] == 'stock:KO'
    assert client.post('/v1/graph/query', json={'cypher': 'MATCH (n:Node) RETURN count(*)'}).json['rows'] == [[3]]
    assert client.post('/v1/graph/query', json={'cypher': 'MATCH (n) SET n.label = "x"'}).status_code == 400
    assert client.post('/v1/graph/query', json={'cypher': 'MATCH (n RETURN'}).status_code == 400
    assert client.post('/v1/graph/build', json={'steps': ['astrology']}).status_code == 400

    monkeypatch.setattr(builder.GraphBuilder, 'build', lambda self, seeds, steps: {'universe': seeds, 'steps': {step: {} for step in steps}})
    job = client.post('/v1/graph/build', json={'symbols': ['ko'], 'steps': ['news']}).json
    for _ in range(50):
        state = client.get(f"/v1/graph/jobs/{job['id']}").json
        if state['status'] in ('succeeded', 'failed'):
            break
        time.sleep(0.05)
    assert state['status'] == 'succeeded' and state['result']['universe'] == ['KO'], state
    assert client.get('/v1/graph/jobs/nope').status_code == 404
