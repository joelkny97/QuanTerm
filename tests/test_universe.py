"""Universe: graph store (Kùzu, and the Neo4j wiring with a fake driver), identifiers, SEC ownership parsers, builder steps and API (offline)."""
from __future__ import annotations

import time
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pandas as pd
import pytest

from quanterm.graph.store import GraphStore
from quanterm.storage import ResearchStore
from quanterm.universe import sources
from quanterm.universe.builder import UniverseBuilder, person_name
from quanterm.universe.ids import NameIndex, alias, name_key, parse_query


def edge(src, dst, kind='CORRELATED', weight=0.8):
    return {'src': src, 'dst': dst, 'type': kind, 'weight': weight}


# Store -------------------------------------------------------------------------------------------
def test_store_merges_nodes_replaces_step_edges_resolves_aliases_and_walks_neighborhoods(tmp_path) -> None:
    graph = GraphStore(str(tmp_path / 'g.kuzu'))
    graph.upsert_nodes([{'id': 'cik:320193', 'type': 'company', 'label': 'Apple Inc.', 'props': {'sector': 'tech'}}])
    graph.upsert_nodes([{'id': 'cik:320193', 'type': None, 'label': None, 'props': {'cik': 320193, 'sector': None}}])
    assert graph.node('cik:320193') | {'updated_at': None} == {'id': 'cik:320193', 'type': 'company', 'label': 'Apple Inc.', 'props': {'sector': 'tech', 'cik': 320193},
                                                               'updated_at': None}, 'later steps add properties and never erase labels, types or values'
    graph.replace_edges('identity', [edge('ticker:AAPL', 'cik:320193', 'ISSUED_BY', 1.0)])
    graph.replace_edges('prices', [edge('ticker:AAPL', 'ticker:MSFT'), edge('ticker:MSFT', 'ticker:NVDA', weight=0.6)])
    graph.replace_edges('prices', [edge('ticker:AAPL', 'ticker:MSFT', weight=0.9)], scope={'ticker:AAPL'})
    found = {(e['src'], e['dst']): e for e in graph.edges_of('ticker:MSFT')}
    assert found[('ticker:AAPL', 'ticker:MSFT')]['weight'] == 0.9 and ('ticker:MSFT', 'ticker:NVDA') in found, 'scoped rebuild leaves other edges alone'
    assert graph.node('ticker:NVDA')['label'] == 'NVDA', 'missing endpoints become bare nodes'

    graph.add_aliases({alias('cusip', '037833100'): 'cik:320193', alias('ticker', 'AAPL'): 'ticker:AAPL'})
    assert graph.resolve(['cusip:037833100', 'ticker:AAPL', 'cik:320193', 'isin:XX']) == {'cusip:037833100': 'cik:320193', 'ticker:AAPL': 'ticker:AAPL',
                                                                                            'cik:320193': 'cik:320193'}
    assert graph.aliases_of('cik:320193') == ['cusip:037833100'] and graph.aliases_with_prefix('cusip:') == {'cusip:037833100': 'cik:320193'}

    two = graph.neighborhood('cik:320193', depth=3, types=['ISSUED_BY', 'CORRELATED'])
    assert {n['id']: n['hop'] for n in two['nodes']} == {'cik:320193': 0, 'ticker:AAPL': 1, 'ticker:MSFT': 2, 'ticker:NVDA': 3}
    assert {n['id'] for n in graph.neighborhood('ticker:AAPL', node_types=['company'])['nodes']} == {'ticker:AAPL', 'cik:320193'}
    stats = graph.stats()
    assert stats['edges'] == {'ISSUED_BY': 1, 'CORRELATED': 2} and stats['engine'] == 'kuzu' and stats['aliases'] == 2
    assert [n['id'] for n in graph.search('apple')] == ['cik:320193']
    assert graph.query('MATCH (n:Node) WHERE n.type = $t RETURN count(*)', {'t': 'company'}) == [[1]]
    with pytest.raises(ValueError):
        graph.query('MATCH (n:Node) DETACH DELETE n')
    graph.set_meta('built:identity', '2026-10-20')
    assert GraphStore(str(tmp_path / 'g.kuzu')).get_meta('built:identity') == '2026-10-20', 'reopening keeps the graph'


def test_neighborhood_keeps_the_strongest_links_of_each_type(tmp_path) -> None:
    graph = GraphStore(str(tmp_path / 'g.kuzu'))
    graph.replace_edges('managers', [edge(f'cik:{i}', 'cik:1', 'HOLDS', i / 100) for i in range(2, 30)])
    graph.replace_edges('insiders', [edge('cik:99', 'cik:1', 'DIRECTOR_OF', 0.0)])
    found = graph.neighborhood('cik:1', per_node=5)
    holders = sorted(int(n['id'].split(':')[1]) for n in found['nodes'] if n['id'] not in ('cik:1', 'cik:99'))
    assert holders == [25, 26, 27, 28, 29] and 'cik:99' in {n['id'] for n in found['nodes']}, 'a heavy type does not crowd out the others'


class FakeSession:
    def __init__(self, log):
        self.log = log

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def run(self, query, params=None):
        self.log.append(('write', query))
        return [{'uid': '2'}] if 'meta:schema' in query and query.startswith('MATCH') else []

    def execute_read(self, work):
        class Tx:
            run = lambda _, query, params=None: (self.log.append(('read', query)), [{'n': 'cik:320193'}])[1]
        return work(Tx())


def test_neo4j_engine_uses_the_server_with_the_same_cypher(tmp_path, monkeypatch) -> None:
    log = []
    class Driver:
        def session(self):
            return FakeSession(log)
    monkeypatch.setenv('QUANTERM_GRAPH_URL', 'bolt://neo4j:7687')
    monkeypatch.setattr(GraphStore, '_neo4j', lambda self: Driver())
    graph = GraphStore()
    assert graph.engine == 'neo4j' and graph.path is None
    assert any('CREATE CONSTRAINT quanterm_alias_key' in query for _, query in log)
    assert not any('DETACH DELETE' in query for _, query in log), 'a current schema version is kept'
    assert graph.query('MATCH (n:Node) RETURN n.id') == [['cik:320193']]
    assert log[-1][0] == 'read', 'exploratory queries run in a read transaction the server enforces'
    assert GraphStore(path=str(tmp_path / 'x.kuzu')).engine == 'kuzu', 'an explicit path still means the embedded engine'


# Identifiers ---------------------------------------------------------------------------------------
def test_names_and_queries_resolve_to_the_same_keys() -> None:
    assert name_key('Apple Inc.') == name_key('APPLE INC') == 'apple'
    assert name_key('UNITED AIRLS HLDGS INC') == name_key('United Airlines Holdings Inc') == 'united airlines'
    assert name_key('ALPHABET INC CAP STK CL A') == 'alphabet' and name_key('Berkshire Hathaway Inc /DE/') == 'berkshire hathaway'
    index = NameIndex([('Sirius XM Holdings Inc.', 'cik:1'), ('Jefferies Financial Group Inc.', 'cik:2'), ('Acme Corp', 'cik:3'), ('ACME CORP /NY/', 'cik:4')])
    assert index.match('SIRIUSXM HOLDINGS INC COMMON STOCK') == 'cik:1', 'spacing differences'
    assert index.match('JEFFERIES FINANCIAL GROUP IN') == 'cik:2', 'names truncated by 13F'
    assert index.match('Acme Corporation') is None, 'two companies with the same name never match'
    assert parse_query('037833100')[:2] == ['cik:37833100', 'cusip:037833100'] and parse_query('S000002839')[0] == 'series:S000002839'
    assert parse_query('cusip:037833100') == ['cusip:037833100'] and alias('cik', '0000320193') == 'cik:320193'
    assert person_name('COOK TIMOTHY D') == 'Timothy D Cook' and person_name('BERKSHIRE HATHAWAY INC') == 'Berkshire Hathaway Inc'


# SEC documents ---------------------------------------------------------------------------------------
def form4(owner_cik, owner, *, director=False, officer=False, ten=False, title='', code='S', shares=1000, price=100.0, after=5000, issuer=(320193, 'Apple Inc.', 'AAPL')):
    return f'''<?xml version="1.0"?><ownershipDocument><documentType>4</documentType><periodOfReport>2026-10-15</periodOfReport>
    <issuer><issuerCik>{issuer[0]:010d}</issuerCik><issuerName>{issuer[1]}</issuerName><issuerTradingSymbol>{issuer[2]}</issuerTradingSymbol></issuer>
    <reportingOwner><reportingOwnerId><rptOwnerCik>{owner_cik:010d}</rptOwnerCik><rptOwnerName>{owner}</rptOwnerName></reportingOwnerId>
    <reportingOwnerRelationship><isDirector>{str(director).lower()}</isDirector><isOfficer>{int(officer)}</isOfficer><isTenPercentOwner>{str(ten).lower()}</isTenPercentOwner>
    <officerTitle>{title}</officerTitle></reportingOwnerRelationship></reportingOwner>
    <nonDerivativeTable><nonDerivativeTransaction><securityTitle><value>Common Stock</value></securityTitle><transactionDate><value>2026-10-15</value></transactionDate>
    <transactionCoding><transactionCode>{code}</transactionCode></transactionCoding><transactionAmounts><transactionShares><value>{shares}</value></transactionShares>
    <transactionPricePerShare><value>{price}</value></transactionPricePerShare><transactionAcquiredDisposedCode><value>{'A' if code == 'P' else 'D'}</value></transactionAcquiredDisposedCode></transactionAmounts>
    <postTransactionAmounts><sharesOwnedFollowingTransaction><value>{after}</value></sharesOwnedFollowingTransaction></postTransactionAmounts>
    <ownershipNature><directOrIndirectOwnership><value>D</value></directOrIndirectOwnership></ownershipNature></nonDerivativeTransaction></nonDerivativeTable></ownershipDocument>'''


INFO_TABLE = '''<informationTable xmlns="http://www.sec.gov/edgar/document/thirteenf/informationtable">
<infoTable><nameOfIssuer>APPLE INC</nameOfIssuer><titleOfClass>COM</titleOfClass><cusip>037833100</cusip><value>60000</value><shrsOrPrnAmt><sshPrnamt>300</sshPrnamt><sshPrnamtType>SH</sshPrnamtType></shrsOrPrnAmt></infoTable>
<infoTable><nameOfIssuer>APPLE INC</nameOfIssuer><titleOfClass>COM</titleOfClass><cusip>037833100</cusip><value>20000</value><shrsOrPrnAmt><sshPrnamt>100</sshPrnamt><sshPrnamtType>SH</sshPrnamtType></shrsOrPrnAmt></infoTable>
<infoTable><nameOfIssuer>APPLE INC</nameOfIssuer><titleOfClass>CALL</titleOfClass><cusip>037833100</cusip><value>5000</value><shrsOrPrnAmt><sshPrnamt>10</sshPrnamt><sshPrnamtType>SH</sshPrnamtType></shrsOrPrnAmt><putCall>Call</putCall></infoTable>
<infoTable><nameOfIssuer>COCA COLA CO</nameOfIssuer><titleOfClass>COM</titleOfClass><cusip>191216999</cusip><value>20000</value><shrsOrPrnAmt><sshPrnamt>400</sshPrnamt><sshPrnamtType>SH</sshPrnamtType></shrsOrPrnAmt></infoTable>
<infoTable><nameOfIssuer>UNKNOWN PRIVATE CO</nameOfIssuer><titleOfClass>COM</titleOfClass><cusip>999999999</cusip><value>100</value><shrsOrPrnAmt><sshPrnamt>1</sshPrnamt><sshPrnamtType>SH</sshPrnamtType></shrsOrPrnAmt></infoTable>
</informationTable>'''

NPORT = '''<edgarSubmission xmlns="http://www.sec.gov/edgar/nport"><formData><genInfo><regName>VANGUARD INDEX FUNDS</regName><regCik>0000036405</regCik>
<regLei>TRUSTLEI0000000000001</regLei><seriesName>VANGUARD 500 INDEX FUND</seriesName><seriesId>S000002839</seriesId><seriesLei>12WZ1W76P8QD4VJ6OB47</seriesLei>
<repPdDate>2026-06-30</repPdDate></genInfo><fundInfo><netAssets>1000000</netAssets></fundInfo><invstOrSecs>
<invstOrSec><name>Apple Inc</name><lei>HWUPKR0MPOU8FGXBT394</lei><title>APPLE INC</title><cusip>037833100</cusip><identifiers><isin value="US0378331005"/></identifiers>
<balance>1000</balance><units>NS</units><valUSD>70000</valUSD><pctVal>7.0</pctVal><payoffProfile>Long</payoffProfile><assetCat>EC</assetCat><issuerCat>CORP</issuerCat><invCountry>US</invCountry></invstOrSec>
<invstOrSec><name>The Coca-Cola Co</name><lei>UWJKFUJFZ02DKWI3RY53</lei><title>COCA COLA</title><cusip>191216100</cusip><identifiers><isin value="US1912161007"/></identifiers>
<balance>500</balance><units>NS</units><valUSD>30000</valUSD><pctVal>3.0</pctVal><payoffProfile>Long</payoffProfile><assetCat>EC</assetCat><issuerCat>CORP</issuerCat><invCountry>US</invCountry></invstOrSec>
<invstOrSec><name>US Treasury Bill</name><cusip>912797AB1</cusip><balance>1</balance><units>PA</units><valUSD>5000</valUSD><pctVal>0.5</pctVal><payoffProfile>Long</payoffProfile><assetCat>DBT</assetCat></invstOrSec>
</invstOrSecs></formData></edgarSubmission>'''


def test_ownership_13f_and_nport_documents_parse() -> None:
    parsed = sources.parse_ownership(form4(1214156, 'COOK TIMOTHY D', director=True, officer=True, title='Executive Chair'))
    assert parsed['issuer'] == {'cik': 320193, 'name': 'Apple Inc.', 'ticker': 'AAPL'}
    assert parsed['owners'][0] | {} == {'cik': 1214156, 'name': 'COOK TIMOTHY D', 'director': True, 'officer': True, 'ten_percent': False, 'other': False, 'title': 'Executive Chair'}
    assert parsed['transactions'][0].items() >= {'code': 'S', 'shares': 1000.0, 'price': 100.0, 'owned_after': 5000.0, 'derivative': False}.items()
    filings = [{**sources.parse_ownership(form4(1, 'DOE JANE', officer=True, title='CFO', code='P', shares=10, price=50, after=110)), 'filed': '2026-10-01'},
               {**sources.parse_ownership(form4(1, 'DOE JANE', officer=True, title='CFO', code='S', shares=30, price=60, after=80)), 'filed': '2026-10-02'}]
    jane = sources.insider_roles(filings, 320193)[1]
    assert (jane['bought_value'], jane['sold_value'], jane['owned_after'], jane['filings']) == (500.0, 1800.0, 80.0, 2)
    with pytest.raises(ValueError):
        sources.parse_ownership('<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "b">]><x/>')

    positions = sources.parse_13f(INFO_TABLE)
    apple = next(p for p in positions if p['cusip'] == '037833100' and not p['put_call'])
    assert (apple['value'], apple['shares']) == (80000.0, 400.0), 'rows for the same security add up'
    assert any(p['put_call'] == 'Call' and p['value'] == 5000 for p in positions)

    fund = sources.parse_nport(NPORT)
    assert (fund['series'], fund['trust_cik'], fund['series_name'], fund['net_assets']) == ('S000002839', 36405, 'VANGUARD 500 INDEX FUND', 1000000.0)
    assert fund['holdings'][0].items() >= {'cusip': '037833100', 'isin': 'US0378331005', 'pct': 7.0, 'asset_cat': 'EC'}.items()
    assert [h['name'] for h in fund['holdings']] == ['Apple Inc', 'The Coca-Cola Co', 'US Treasury Bill']


# Builder --------------------------------------------------------------------------------------------
LISTED = [(320193, 'Apple Inc.', 'AAPL', 'Nasdaq'), (21344, 'COCA COLA CO', 'KO', 'NYSE'), (1067983, 'BERKSHIRE HATHAWAY INC', 'BRK-B', 'NYSE'),
          (1067983, 'BERKSHIRE HATHAWAY INC', 'BRK-A', 'NYSE'), (77476, 'PEPSICO INC', 'PEP', 'Nasdaq'), (884394, 'SPDR S&P 500 ETF TRUST', 'SPY', 'NYSE'),
          (36405, 'VANGUARD INDEX FUNDS', 'VOO', 'NYSE')]
PROFILES = {320193: ('Apple Inc.', '3571', 'ELECTRONIC COMPUTERS'), 21344: ('COCA COLA CO', '2080', 'BEVERAGES'), 1067983: ('BERKSHIRE HATHAWAY INC', '6331', 'FIRE, MARINE & CASUALTY INSURANCE')}


class FakeSec:
    cache = None

    def __init__(self):
        self.documents = {
            'aapl1.xml': form4(1214156, 'COOK TIMOTHY D', director=True, officer=True, title='Executive Chair', after=3_000_000),
            'ko1.xml': form4(1067983, 'BERKSHIRE HATHAWAY INC', ten=True, code='J', after=400_000_000, issuer=(21344, 'COCA COLA CO', 'KO')),
            'ko2.xml': form4(1214156, 'COOK TIMOTHY D', director=True, code='P', shares=100, price=60, after=100, issuer=(21344, 'COCA COLA CO', 'KO')),
            'info.xml': INFO_TABLE, 'primary_doc.xml': '<edgarSubmission><periodOfReport>06-30-2026</periodOfReport></edgarSubmission>', 'nport.xml': NPORT,
        }
        self.filings = {
            320193: [{'form': '4', 'filingDate': date.today().isoformat(), 'accessionNumber': '0000000001-26-000001', 'primaryDocument': 'xslF345X06/aapl1.xml'}],
            21344: [{'form': '4', 'filingDate': date.today().isoformat(), 'accessionNumber': '0000000001-26-000002', 'primaryDocument': 'xslF345X06/ko1.xml'},
                    {'form': '4', 'filingDate': date.today().isoformat(), 'accessionNumber': '0000000001-26-000003', 'primaryDocument': 'ko2.xml'}],
            1067983: [{'form': '13F-HR', 'filingDate': '2026-08-14', 'accessionNumber': '0001193125-26-352200', 'primaryDocument': 'primary_doc.xml'}],
        }

    def get(self, url, max_age):
        if url == sources.EXCHANGE_URL:
            return {'fields': ['cik', 'name', 'ticker', 'exchange'], 'data': [list(row) for row in LISTED]}
        if url == sources.FUNDS_URL:
            return {'fields': ['cik', 'seriesId', 'classId', 'symbol'], 'data': [[36405, 'S000002839', 'C000092055', 'VOO'], [36405, 'S000002839', 'C000007773', 'VFIAX']]}
        if 'submissions' in url:
            cik = int(url.split('CIK')[1][:10])
            name, sic, description = PROFILES[cik]
            return {'name': name, 'sic': sic, 'sicDescription': description, 'entityType': 'operating', 'stateOfIncorporation': 'CA', 'ein': f'{cik:09d}',
                    'tickers': [row[2] for row in LISTED if row[0] == cik], 'formerNames': [{'name': 'APPLE COMPUTER INC'}] if cik == 320193 else []}
        if url.endswith('index.json'):
            return {'directory': {'item': [{'name': 'primary_doc.xml', 'size': '10'}, {'name': 'info.xml', 'size': '900'}]}}
        raise LookupError(url)

    def submissions(self, cik, since=None):
        return {'profile': {}, 'filings': self.filings.get(cik, [])}

    def text(self, url):
        if 'browse-edgar' in url:
            return '<feed><filing-href>https://www.sec.gov/Archives/edgar/data/36405/000003640526000473/0000036405-26-000473-index.htm</filing-href><filing-date>2026-08-28</filing-date></feed>'
        name = url.rsplit('/', 1)[1]
        return self.documents['nport.xml' if '000003640526000473' in url else name]


class FakeFundamentals:
    def statements(self, symbol, period, limit, source):
        if symbol != 'AAPL':
            raise ValueError('no facts')
        return {'ends': ['2026-09-27'], 'labels': ['FY 2026'], 'filed': ['2026-10-31'], 'currency': 'USD', 'metrics': {'revenue': [416e9], 'net_income': [112e9], 'gross_profit': [1.0]}}


def builder(tmp_path, graph):
    built = UniverseBuilder(graph, ResearchStore(str(tmp_path / 'r.sqlite3')), sec=FakeSec(), fundamentals=FakeFundamentals(),
                            managers={1067983: 'Berkshire Hathaway'}, funds={'S000002839': 'Vanguard 500'})
    built.universe = lambda seeds=(): ['AAPL', 'KO', 'VOO']
    return built


def test_builder_links_companies_people_funds_and_managers_under_one_id(tmp_path) -> None:
    graph = GraphStore(str(tmp_path / 'g.kuzu'))
    report = builder(tmp_path, graph).build(['AAPL'], steps=['identity', 'profiles', 'fundamentals', 'insiders', 'funds', 'managers'])
    assert all('skipped' not in result for result in report['steps'].values()), report['steps']
    assert report['steps']['fundamentals'] == {'companies': 1, 'errors': ['KO: no facts']}, 'funds (VOO) are not treated as companies'

    apple = graph.node('cik:320193')
    assert apple['type'] == 'company' and apple['props']['industry'] == 'ELECTRONIC COMPUTERS' and apple['props']['fundamentals']['revenue'] == 416e9
    assert graph.node('ticker:BRK-B')['type'] == 'stock' and graph.node('ticker:SPY')['type'] == 'etf' and graph.node('cik:884394')['type'] == 'trust'
    assert graph.resolve(['ticker:BRK.B', 'name:apple computer', 'ein:000320193', 'name:pepsico']) == {
        'ticker:BRK.B': 'ticker:BRK-B', 'name:apple computer': 'cik:320193', 'ein:000320193': 'cik:320193', 'name:pepsico': 'cik:77476'}

    cook = graph.node('cik:1214156')
    assert cook['type'] == 'person' and cook['label'] == 'Timothy D Cook'
    roles = {(e['type'], e['dst']) for e in graph.edges_of('cik:1214156')}
    assert roles == {('DIRECTOR_OF', 'cik:320193'), ('OFFICER_OF', 'cik:320193'), ('DIRECTOR_OF', 'cik:21344')}, 'one person, two boards'
    officer = next(e for e in graph.edges_of('cik:1214156') if e['type'] == 'OFFICER_OF')
    assert officer['props']['title'] == 'Executive Chair' and officer['weight'] == 3_000_000

    berkshire = graph.node('cik:1067983')
    assert berkshire['type'] == 'company' and berkshire['label'] == 'BERKSHIRE HATHAWAY INC' and berkshire['props']['manager'] is True
    links = {(e['type'], e['src'], e['dst']) for e in graph.edges_of('cik:1067983')}
    assert {('ISSUED_BY', 'ticker:BRK-B', 'cik:1067983'), ('OWNS_10PCT', 'cik:1067983', 'cik:21344'), ('HOLDS', 'cik:1067983', 'cik:320193')} <= links, \
        'Berkshire the issuer, the 10% owner and the 13F manager are one node'

    fund = graph.node('series:S000002839')
    assert fund['label'] == 'Vanguard 500 Index Fund' and graph.node('ticker:VFIAX')['type'] == 'mutual_fund' and graph.node('ticker:VOO')['type'] == 'etf'
    fund_links = {(e['type'], e['src'], e['dst']): e for e in graph.edges_of('series:S000002839')}
    assert fund_links[('FUND_HOLDS', 'series:S000002839', 'cik:320193')]['weight'] == 0.07 and ('SERIES_OF', 'series:S000002839', 'cik:36405') in fund_links
    assert ('SHARE_CLASS_OF', 'ticker:VOO', 'series:S000002839') in fund_links
    assert graph.resolve(['cusip:037833100', 'lei:HWUPKR0MPOU8FGXBT394', 'isin:US1912161007', 'class:C000007773']) == {
        'cusip:037833100': 'cik:320193', 'lei:HWUPKR0MPOU8FGXBT394': 'cik:320193', 'isin:US1912161007': 'cik:21344', 'class:C000007773': 'ticker:VFIAX'}

    holds = {e['dst']: e for e in graph.edges_of('cik:1067983', ['HOLDS'])}
    assert holds['cik:320193']['props']['value'] == 80000 and holds['cik:320193']['props']['call_value'] == 5000
    assert holds['cik:320193']['weight'] == pytest.approx(80000 / 100100)
    assert 'cik:21344' in holds, "13F CUSIP 191216999 resolves to Coca-Cola through the issuer prefix of the fund's CUSIP 191216100"
    assert report['steps']['managers']['managers']['Berkshire Hathaway'] == {'positions': 4, 'matched_issuers': 2, 'period': '2026-06-30'}

    again = builder(tmp_path, graph).build(['AAPL'], steps=['identity', 'managers'])
    assert again['steps']['identity'] == {'skipped': 'built within 7 days (use refresh to rebuild)'}, 'global steps are not refetched every build'
    assert sum(1 for e in graph.edges_of('cik:320193') if e['type'] == 'HOLDS') == 1, 'rebuilding a step replaces its edges'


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


class BrokenEvents:
    def events(self, *args, **kwargs):
        raise RuntimeError('SEC unavailable')


def news_service(store):
    from quanterm.news.service import NewsService
    now = datetime.now(timezone.utc)
    def item(i, title, kind='news', symbols=('KO',)):
        return {'id': f'id{i}', 'provider': 'fake', 'source': 'Fake', 'kind': kind, 'title': title, 'summary': '', 'url': f'https://x/{i}',
                'published_at': (now - timedelta(hours=i)).isoformat(), 'author': None, 'symbols': list(symbols), 'provider_sentiment': None, 'meta': {}}
    feed = [item(1, 'Coca-Cola and $PEP rally as soda demand beats'), item(2, '$KO vs $PEP: which beverage giant wins'), item(3, '$KO to the moon', kind='social')]
    news = NewsService(store, fetchers={'fake': lambda symbol: feed}, names=lambda symbol: {}, clock=lambda: datetime.now(timezone.utc))
    news.fetch('KO')
    return news


def test_market_steps_link_instruments_and_skip_failing_sources(tmp_path) -> None:
    store = ResearchStore(str(tmp_path / 'r.sqlite3'))
    graph = GraphStore(str(tmp_path / 'g.kuzu'))
    built = UniverseBuilder(graph, store, history=FakeHistory(), sec=FakeSec(), events=BrokenEvents(), news=news_service(store))
    built.universe = lambda seeds=(): ['KO', 'PEP', 'XOM']
    report = built.build(['KO'], steps=['prices', 'news', 'events'])
    assert report['steps']['events'] == {'nodes': 0, 'edges': 0, 'errors': ['KO: SEC unavailable', 'PEP: SEC unavailable']}
    ko = {(e['type'], e['dst'] if e['src'] == 'ticker:KO' else e['src']): e for e in graph.edges_of('ticker:KO')}
    assert ko[('CORRELATED', 'ticker:PEP')]['weight'] > 0.7
    coint = ko[('COINTEGRATED', 'ticker:PEP')]['props']
    assert coint['p_value'] < 0.05 and coint['hedge_ratio'] == pytest.approx(0.8, abs=0.1) and 0 < coint['half_life_days'] < 10
    assert ('CORRELATED', 'ticker:XOM') not in ko, 'unrelated names are not linked'
    assert ko[('BETA_TO', 'ticker:SPY')]['weight'] == pytest.approx(0.72, abs=0.15) and graph.node('ticker:SPY')['type'] == 'etf'
    assert ko[('CO_MENTIONED', 'ticker:PEP')]['weight'] == 2.0 and ko[('MENTIONS', 'social:KO')]['weight'] == 1.0
    articles = [e for e in graph.edges_of('ticker:PEP', ['MENTIONS']) if e['src'].startswith('article:')]
    assert len(articles) == 2 and graph.node(articles[0]['src'])['props']['url'].startswith('https://x/')
    built.build(['KO'], steps=['prices'])
    assert sum(1 for e in graph.edges_of('ticker:KO') if e['type'] == 'CORRELATED') == 1, 'rebuilding a step replaces its edges instead of duplicating them'


# API ---------------------------------------------------------------------------------------------------
def test_universe_api(tmp_path, monkeypatch) -> None:
    from services.api import create_app
    from quanterm.universe import builder as module
    graph = GraphStore(str(tmp_path / 'g.kuzu'))
    builder(tmp_path, graph).build(['AAPL'], steps=['identity', 'profiles', 'insiders', 'funds', 'managers'])
    client = create_app(store=ResearchStore(str(tmp_path / 'r.sqlite3')), graph=lambda: graph).test_client()

    assert client.get('/v1/universe/resolve?q=037833100').json['uid'] == 'cik:320193', 'a CUSIP resolves to the company'
    assert client.get('/v1/universe/resolve?q=AAPL').json['uid'] == 'ticker:AAPL'
    assert client.get('/v1/universe/resolve?q=nothing-here').json['uid'] is None
    search = client.get('/v1/universe/search?q=coca').json
    assert search['results'][0]['id'] == 'cik:21344'

    body = client.get('/v1/universe/entity/cik:320193').json
    assert body['node']['label'] == 'Apple Inc.' and body['identifiers']['cusip'] == ['037833100'] and 'lei' in body['identifiers']
    groups = {(group['type'], group['direction']): group for group in body['relations']}
    assert groups[('ISSUED_BY', 'in')]['items'][0]['node']['id'] == 'ticker:AAPL'
    assert groups[('DIRECTOR_OF', 'in')]['items'][0]['node']['label'] == 'Timothy D Cook'
    assert groups[('HOLDS', 'in')]['items'][0]['node']['id'] == 'cik:1067983' and groups[('FUND_HOLDS', 'in')]['count'] == 1
    assert client.get('/v1/universe/entity/AAPL').json['uid'] == 'ticker:AAPL', 'a ticker opens its instrument'
    assert client.get('/v1/universe/entity/cik:999').status_code == 404

    graph_body = client.get('/v1/universe/graph/cik:320193?depth=2&types=DIRECTOR_OF,OFFICER_OF').json
    assert {n['id'] for n in graph_body['nodes']} == {'cik:320193', 'cik:1214156', 'cik:21344'}, 'two hops reach the other board'
    assert client.get('/v1/universe/graph/cik:320193?types=FRIENDS').status_code == 400
    assert client.get('/v1/universe/stats').json['aliases'] > 10
    assert client.post('/v1/universe/query', json={'cypher': "MATCH (p:Node {type: 'person'}) RETURN count(*)"}).json['rows'] == [[1]]
    assert client.post('/v1/universe/query', json={'cypher': 'MATCH (n) SET n.label = "x"'}).status_code == 400
    assert client.post('/v1/universe/query', json={'cypher': 'MATCH (n RETURN'}).status_code == 400
    assert client.post('/v1/universe/build', json={'steps': ['astrology']}).status_code == 400

    monkeypatch.setattr(module.UniverseBuilder, 'build', lambda self, seeds, steps, refresh=False: {'universe': seeds, 'steps': {step: {} for step in steps}, 'refresh': refresh})
    job = client.post('/v1/universe/build', json={'symbols': ['ko'], 'steps': ['news'], 'refresh': True}).json
    for _ in range(50):
        state = client.get(f"/v1/universe/jobs/{job['id']}").json
        if state['status'] in ('succeeded', 'failed'):
            break
        time.sleep(0.05)
    assert state['status'] == 'succeeded' and state['result']['universe'] == ['KO'] and state['result']['refresh'] is True, state
    assert client.get('/v1/universe/jobs/nope').status_code == 404
