"""Universe: typed data model, graph store (Kùzu, and the Neo4j wiring with a fake driver), identifiers, SEC parsers, builder steps and API (offline)."""
from __future__ import annotations

import time
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pandas as pd
import pytest

from quanterm.graph.store import GraphStore
from quanterm.storage import ResearchStore
from quanterm.universe import schema, sources
from quanterm.universe.builder import UniverseBuilder, person_name
from quanterm.universe.ids import NameIndex, alias, name_key, parse_query, person_key


def rel(kind, src, dst, **props):
    return {'type': kind, 'src': src, 'dst': dst, **props}


# Data model --------------------------------------------------------------------------------------
def test_schema_validates_entities_and_relationships() -> None:
    assert schema.validate_node('Company', {'uid': 'cik:1', 'name': 'A', 'tickers': ('X',), 'fundamentals': {'revenue': 1}, 'sector': None}) == {
        'uid': 'cik:1', 'name': 'A', 'tickers': ['X'], 'fundamentals': '{"revenue": 1}'}
    with pytest.raises(ValueError, match='no properties colour'):
        schema.validate_node('Company', {'uid': 'cik:1', 'colour': 'red'})
    with pytest.raises(ValueError, match='must start with'):
        schema.validate_node('Fund', {'uid': 'cik:1'})
    with pytest.raises(ValueError, match='whole number'):
        schema.validate_node('Person', {'uid': 'cik:1', 'age': 'old'})
    a = schema.validate_relation(rel('COMPETES_WITH', 'cik:2', 'cik:1'))
    b = schema.validate_relation(rel('COMPETES_WITH', 'cik:1', 'cik:2'))
    assert (a['src'], a['dst'], a['rid']) == ('cik:1', 'cik:2', b['rid']), 'symmetric relationships are stored once'
    supplies = schema.validate_relation(rel('SUPPLIES', 'cik:1', 'cik:2', revenue_share=0.4, confidence='high'))
    assert supplies['rid'] == schema.rid('SUPPLIES', 'cik:1', 'cik:2') != schema.rid('SUPPLIES', 'cik:2', 'cik:1'), 'direction matters for supply'
    with pytest.raises(ValueError, match='confidence'):
        schema.validate_relation(rel('SUPPLIES', 'cik:1', 'cik:2', confidence='sure'))
    with pytest.raises(ValueError, match='no properties'):
        schema.validate_relation(rel('HOLDS', 'cik:1', 'cik:2', title='CEO'))
    ddl = schema.kuzu_ddl()
    assert any('CREATE REL TABLE IF NOT EXISTS OWNS_STAKE(FROM Person TO Company, FROM Company TO Company, FROM Fund TO Company' in s for s in ddl)
    described = schema.describe()
    supply = next(r for r in described['relationships'] if r['type'] == 'SUPPLIES')
    assert supply['titles'] == {'out': 'Customers (downstream)', 'in': 'Suppliers (upstream)'} and supply['family'] == 'supply_chain'
    assert described['fingerprint'] == schema.fingerprint()


# Store -------------------------------------------------------------------------------------------
def test_typed_store_merges_rejects_and_traces_relationships_to_documents(tmp_path) -> None:
    graph = GraphStore(str(tmp_path / 'g.kuzu'))
    graph.upsert_entities('Company', [{'uid': 'cik:320193', 'name': 'Apple Inc.', 'sector': 'Manufacturing', 'tickers': ['AAPL']}])
    graph.upsert_entities('Company', [{'uid': 'cik:320193', 'industry': 'Electronic Computers'}])
    apple = graph.node('cik:320193')
    assert (apple['entity'], apple['type'], apple['label']) == ('Company', 'company', 'Apple Inc.')
    assert apple['props'] == {'sector': 'Manufacturing', 'tickers': ['AAPL'], 'industry': 'Electronic Computers'}, 'later writes never erase earlier fields'
    assert graph.upsert_entities('Person', [{'uid': 'cik:320193', 'name': 'Not a person'}]) == 0, 'a stored uid keeps its entity type'

    graph.upsert_entities('Document', [{'uid': 'doc:0000772406-26-000018', 'name': 'CRUS 10-K', 'form': '10-K', 'url': 'https://sec/crus'}])
    report = graph.replace_relations('annual', [
        rel('SUPPLIES', 'cik:772406', 'cik:320193', revenue_share=0.91, confidence='high', sources=['doc:0000772406-26-000018'], excerpt='Apple 91%'),
        rel('SUPPLIES', 'org:globalfoundries', 'cik:772406', role='foundry', confidence='medium'),
        rel('HOLDS', 'series:S1', 'cik:320193', value=1.0)])
    assert report == {'written': 2, 'rejected': 1}, 'a fund cannot HOLDS (funds FUND_HOLDS)'
    assert graph.node('org:globalfoundries')['entity'] == 'Company', 'bare endpoints get the type the relationship expects'
    chain = graph.supply_chain('cik:320193', depth=2)
    assert {node['id']: node['tier'] for node in chain['nodes']} == {'cik:320193': 0, 'cik:772406': -1, 'org:globalfoundries': -2}
    edge = next(e for e in graph.edges_of('cik:320193', ['SUPPLIES']))
    evidence = graph.relation(edge['rid'])
    assert evidence['documents'][0]['props']['url'] == 'https://sec/crus' and evidence['props']['excerpt'] == 'Apple 91%' and evidence['family'] == 'supply_chain'

    graph.replace_relations('annual', [rel('SUPPLIES', 'cik:772406', 'cik:320193', revenue_share=0.89)], scope={'cik:320193'})
    supplies = graph.edges_of('cik:772406', ['SUPPLIES'])
    assert {(e['src'], e['props'].get('revenue_share')) for e in supplies} == {('cik:772406', 0.89), ('org:globalfoundries', None)}, 'scoped rebuild leaves other edges alone'

    graph.upsert_entities('Person', [{'uid': 'cik:1214156', 'name': 'Tim Cook'}])
    graph.replace_relations('leadership', [rel('BOARD_MEMBER_OF', 'cik:1214156', 'cik:320193', committees=['Audit'], independent=False, weight=3e6)])
    graph.add_aliases({alias('cusip', '037833100'): 'cik:320193', alias('ticker', 'AAPL'): 'ticker:AAPL'})
    assert graph.resolve(['cusip:037833100', 'cik:320193', 'isin:XX']) == {'cusip:037833100': 'cik:320193', 'cik:320193': 'cik:320193'}
    assert graph.aliases_of('cik:320193') == ['cusip:037833100'] and graph.aliases_with_prefix('cusip:') == {'cusip:037833100': 'cik:320193'}
    near = graph.neighborhood('cik:320193', node_types=['person'])
    assert {n['id'] for n in near['nodes']} == {'cik:320193', 'cik:1214156'} and near['edges'][0]['props']['committees'] == ['Audit']
    stats = graph.stats()
    assert stats['nodes'] == {'Company': 3, 'Document': 1, 'Person': 1} and stats['edges'] == {'SUPPLIES': 2, 'BOARD_MEMBER_OF': 1} and stats['aliases'] == 2
    assert [n['id'] for n in graph.search('apple')] == ['cik:320193']
    assert graph.query('MATCH (p:Person)-[r:BOARD_MEMBER_OF]->(c:Company) RETURN p.name, r.committees') == [['Tim Cook', ['Audit']]]
    with pytest.raises(ValueError):
        graph.query('MATCH (n) DETACH DELETE n')
    graph.set_meta('built:identity', '2026-10-20')
    assert GraphStore(str(tmp_path / 'g.kuzu')).get_meta('built:identity') == '2026-10-20', 'reopening keeps the graph'


def test_a_graph_from_an_older_model_is_replaced(tmp_path) -> None:
    import kuzu
    path = str(tmp_path / 'old.kuzu')
    database = kuzu.Database(path)
    connection = kuzu.Connection(database)
    connection.execute('CREATE NODE TABLE Node(id STRING, PRIMARY KEY(id))')
    connection.execute("CREATE (:Node {id: 'stock:AAPL'})")
    connection.close()
    database.close()
    graph = GraphStore(path)
    assert graph.stats()['nodes'] == {} and graph.upsert_entities('Company', [{'uid': 'cik:1', 'name': 'A'}]) == 1


def test_neighborhood_keeps_the_strongest_links_of_each_type(tmp_path) -> None:
    graph = GraphStore(str(tmp_path / 'g.kuzu'))
    graph.replace_relations('managers', [rel('HOLDS', f'cik:{i}', 'cik:1', weight=i / 100) for i in range(2, 30)])
    graph.replace_relations('leadership', [rel('BOARD_MEMBER_OF', 'person:1:x', 'cik:1', weight=0.0)])
    found = graph.neighborhood('cik:1', per_node=5)
    holders = sorted(int(n['id'].split(':')[1]) for n in found['nodes'] if n['id'].startswith('cik:') and n['id'] != 'cik:1')
    assert holders == [25, 26, 27, 28, 29] and 'person:1:x' in {n['id'] for n in found['nodes']}, 'a heavy type does not crowd out the others'


class FakeSession:
    def __init__(self, log):
        self.log = log

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def run(self, query, params=None):
        self.log.append(('write', query))
        return [{'target': schema.fingerprint()}] if 'meta:schema' in query and query.startswith('MATCH') else []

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
    assert not any('DETACH DELETE' in query for _, query in log), 'a graph made with the current model is kept'
    graph.upsert_entities('Company', [{'uid': 'cik:1', 'name': 'A'}])
    assert any('MERGE (n:Entity:Company {uid: row.uid})' in query for _, query in log), 'every entity also carries the Entity label'
    graph.edges_of('cik:1')
    assert any("MATCH (a:Entity)-[r]->(b:Entity) WHERE a.uid = $id RETURN a.uid, type(r), r, b.uid" in query for _, query in log)
    assert graph.query('MATCH (n:Company) RETURN n.uid') == [['cik:320193']] and log[-1][0] == 'read', 'exploratory queries run in a read transaction'
    assert GraphStore(path=str(tmp_path / 'x.kuzu')).engine == 'kuzu', 'an explicit path still means the embedded engine'
    log.clear()
    monkeypatch.setattr(FakeSession, 'run', lambda self, query, params=None: (log.append(('write', query)), [])[1])
    GraphStore()
    assert any('DETACH DELETE' in query for _, query in log) and any('quanterm_entity_uid' in query for _, query in log), 'another model is rebuilt'


# Identifiers ---------------------------------------------------------------------------------------
def test_names_and_people_resolve_to_the_same_keys() -> None:
    assert name_key('Apple Inc.') == name_key('APPLE INC') == 'apple'
    assert name_key('UNITED AIRLS HLDGS INC') == name_key('United Airlines Holdings Inc') == 'united airlines'
    assert name_key('ALPHABET INC CAP STK CL A') == 'alphabet' and name_key('Berkshire Hathaway Inc /DE/') == 'berkshire hathaway'
    assert name_key('Walmart Inc. And Affiliates') == name_key('WALMART INC.') == 'walmart'
    assert name_key('S&P Global Inc.') == 'sp global' != name_key('the Company’s global') and name_key('AT&T Inc.') == 'att'
    index = NameIndex([('Sirius XM Holdings Inc.', 'cik:1'), ('Jefferies Financial Group Inc.', 'cik:2'), ('Acme Corp', 'cik:3'), ('ACME CORP /NY/', 'cik:4')])
    assert index.match('SIRIUSXM HOLDINGS INC COMMON STOCK') == 'cik:1', 'spacing differences'
    assert index.match('JEFFERIES FINANCIAL GROUP IN') == 'cik:2', 'names truncated by 13F'
    assert index.match('Acme Corporation') is None, 'two companies with the same name never match'
    assert parse_query('037833100')[:2] == ['cik:37833100', 'cusip:037833100'] and parse_query('S000002839')[0] == 'series:S000002839'
    assert person_key('COOK TIMOTHY D', filer_order=True) == person_key('Tim Cook') == 'cook:t' and person_key('Mr. Cook') == 'cook:'
    assert person_key("O'BRIEN DEIRDRE", filer_order=True) == person_key('Deirdre O’Brien') == "o'brien:d"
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


def xbrl(contexts, facts):
    """A minimal XBRL instance: contexts = {id: (end, {axis: member})}, facts = [(concept, context, value)]."""
    blocks = ''.join(f'''<context id="{key}"><entity><identifier scheme="http://www.sec.gov/CIK">1</identifier><segment>{''.join(
        f'<xbrldi:explicitMember dimension="{axis}">{member}</xbrldi:explicitMember>' for axis, member in dims.items())}</segment></entity>
        <period><startDate>2025-01-01</startDate><endDate>{end}</endDate></period></context>''' for key, (end, dims) in contexts.items())
    values = ''.join(f'<{concept} contextRef="{key}" unitRef="number">{value}</{concept}>' for concept, key, value in facts)
    return f'''<xbrl xmlns="http://www.xbrl.org/2003/instance" xmlns:xbrldi="http://xbrl.org/2006/xbrldi" xmlns:us-gaap="http://fasb.org/us-gaap/2025"
        xmlns:ecd="http://xbrl.sec.gov/ecd/2025">{blocks}{values}</xbrl>'''


def concentration(member, benchmark, end='2026-03-28'):
    return (end, {'srt:MajorCustomersAxis': member, 'us-gaap:ConcentrationRiskByBenchmarkAxis': benchmark,
                  'us-gaap:ConcentrationRiskByTypeAxis': 'us-gaap:CustomerConcentrationRiskMember'})


CRUS_INSTANCE = xbrl({'c1': concentration('crus:AppleIncMember', 'us-gaap:SalesRevenueNetMember'), 'c0': concentration('crus:AppleIncMember', 'us-gaap:SalesRevenueNetMember', '2025-03-29'),
                      'c2': concentration('crus:FoxconnMember', 'us-gaap:AccountsReceivableMember'), 'c3': concentration('crus:TenLargestCustomersMember', 'us-gaap:SalesRevenueNetMember')},
                     [('us-gaap:ConcentrationRiskPercentage1', 'c1', 0.91), ('us-gaap:ConcentrationRiskPercentage1', 'c0', 0.89),
                      ('us-gaap:ConcentrationRiskPercentage1', 'c2', 0.39), ('us-gaap:ConcentrationRiskPercentage1', 'c3', 0.96)])
CRUS_LABELS = '''<link:linkbase xmlns:link="http://www.xbrl.org/2003/linkbase" xmlns:xlink="http://www.w3.org/1999/xlink"><link:labelLink>
<link:label id="x1" xlink:label="lab_crus_AppleIncMember" xlink:role="http://www.xbrl.org/2003/role/terseLabel" xlink:type="resource">Apple, Inc.</link:label>
<link:label id="x2" xlink:label="lab_crus_AppleIncMember" xlink:role="http://www.xbrl.org/2003/role/label" xlink:type="resource">Apple Inc [Member]</link:label>
</link:labelLink></link:linkbase>'''
PG_INSTANCE = xbrl({'w': concentration('pg:WalmartInc.AndAffiliatesMember', 'us-gaap:SalesRevenueNetMember', '2026-06-30')},
                   [('us-gaap:ConcentrationRiskPercentage1', 'w', 16)])
CRUS_10K = '''<html><p>Table of contents: Item 1. Business 3 Item 2. Properties 20</p><p>Item 1. Business</p>
<p>We rely on GLOBALFOUNDRIES Inc. and TSMC to manufacture our wafers, and our foundries are located in Asia.</p>
<p>Our competitors include Qualcomm Incorporated and Analog Devices, Inc.</p>
<p>In addition, the Company’s global supply chain is large and complex.</p>
<p>We entered into a strategic partnership with Acme Widgets Co., Ltd. to develop sensors.</p>
<p>Item 2. Properties</p><p>We lease offices.</p></html>'''
EXHIBIT21 = '<table><tr><td>Name</td><td>Jurisdiction of Entity</td></tr><tr><td>Cirrus Logic International Ltd.</td><td>United Kingdom</td></tr></table>'
PROXY = '''<html><p>Art Levinson</p><p>Chair of the Board</p><p>Director since 2000</p><p>People and Compensation Committee</p><p>Key Skills and Qualifications</p>
<p>Dr. Levinson, 75, has served as Chief Executive Officer of Calico since 2013.</p>
<p>Tim Cook</p><p>Chief Executive Officer</p><p>Director since 2011</p><p>Key Skills and Qualifications</p><p>Mr. Cook, 65, has served as Apple’s CEO.</p>
<p>Wanda Austin</p><p>Director since 2024</p><p>Audit and Finance Committee</p><p>Key Skills</p><p>Dr. Austin, 71, is a former CEO.</p>
<p>The Board has determined that each director other than Tim Cook is independent.</p></html>'''
PROXY_PAY = xbrl({'p25': ('2025-09-27', {'ecd:ExecutiveCategoryAxis': 'ecd:PeoMember', 'ecd:IndividualAxis': 'aapl:CookMember'}),
                  'n25': ('2025-09-27', {'ecd:ExecutiveCategoryAxis': 'ecd:NonPeoNeoMember', 'ecd:IndividualAxis': 'aapl:ParekhMember'}),
                  't25': ('2025-09-27', {}), 't24': ('2024-09-28', {})},
                 [('ecd:PeoName', 'p25', 'Mr. Cook'), ('ecd:PeoName', 'n25', 'Kevan Parekh'), ('ecd:PeoTotalCompAmt', 't25', 74294811), ('ecd:PeoTotalCompAmt', 't24', 74609802)])
EIGHT_K = '''<html><p>Item 5.02 Departure of Directors or Certain Officers</p>
<p>On April 20, 2026, Apple Inc. (“Apple”) announced that Tim Cook will transition from his role as Chief Executive Officer to Executive Chair of the Board,
effective September 1, 2026 (the “Transition Date”). On April 17, 2026, the Board appointed John Ternus as Chief Executive Officer and a member of the Board,
in each case effective on the Transition Date. Jeff Williams notified the Board of his decision to retire, effective December 31, 2025.</p>
<p>Item 9.01 Financial Statements and Exhibits</p></html>'''


def test_ownership_13f_and_nport_documents_parse() -> None:
    parsed = sources.parse_ownership(form4(1214156, 'COOK TIMOTHY D', director=True, officer=True, title='Executive Chair'))
    assert parsed['issuer'] == {'cik': 320193, 'name': 'Apple Inc.', 'ticker': 'AAPL'}
    assert parsed['owners'][0] == {'cik': 1214156, 'name': 'COOK TIMOTHY D', 'director': True, 'officer': True, 'ten_percent': False, 'other': False, 'title': 'Executive Chair'}
    assert parsed['transactions'][0].items() >= {'code': 'S', 'shares': 1000.0, 'price': 100.0, 'owned_after': 5000.0, 'derivative': False}.items()
    filings = [{**sources.parse_ownership(form4(1, 'DOE JANE', officer=True, title='CFO', code='P', shares=10, price=50, after=110)), 'filed': '2026-10-01', 'accession': 'a1'},
               {**sources.parse_ownership(form4(1, 'DOE JANE', officer=True, title='CFO', code='S', shares=30, price=60, after=80)), 'filed': '2026-10-02', 'accession': 'a2'}]
    jane = sources.insider_roles(filings, 320193)[1]
    assert (jane['bought_value'], jane['sold_value'], jane['owned_after'], jane['filings'], jane['accessions']) == (500.0, 1800.0, 80.0, 2, ['a1', 'a2'])
    with pytest.raises(ValueError):
        sources.parse_ownership('<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "b">]><x/>')
    positions = sources.parse_13f(INFO_TABLE)
    apple = next(p for p in positions if p['cusip'] == '037833100' and not p['put_call'])
    assert (apple['value'], apple['shares']) == (80000.0, 400.0), 'rows for the same security add up'
    fund = sources.parse_nport(NPORT)
    assert (fund['series'], fund['trust_cik'], fund['series_name'], fund['net_assets']) == ('S000002839', 36405, 'VANGUARD 500 INDEX FUND', 1000000.0)
    assert fund['holdings'][0].items() >= {'cusip': '037833100', 'isin': 'US0378331005', 'pct': 7.0, 'asset_cat': 'EC'}.items()


def test_annual_report_customers_subsidiaries_and_text_rules() -> None:
    customers = sources.parse_concentration(CRUS_INSTANCE, CRUS_LABELS)
    assert [(c['name'], c['share'], c['receivables_share'], c['anonymous']) for c in customers] == [
        ('Ten Largest Customers', 0.96, None, True), ('Apple, Inc.', 0.91, None, False), ('Foxconn', None, 0.39, False)], 'latest period; receivables kept apart'
    assert sources.parse_concentration(PG_INSTANCE)[0]['share'] == 0.16, 'percentages given as 16 are read as 16%'
    assert sources.parse_exhibit21(EXHIBIT21) == [{'name': 'Cirrus Logic International Ltd', 'jurisdiction': 'United Kingdom'}]
    from quanterm.universe.sources.annual import business_text, candidate_sentences
    sentences = candidate_sentences(business_text(CRUS_10K))
    assert not any('Table of contents' in s for s in sentences) and len(sentences) == 3, "'Inc.' never ends a sentence, so the last two run together"
    matcher = sources.OrgMatcher({'taiwan semiconductor manufacturing': 'cik:1046179', 'sp global': 'cik:64040', 'analog devices': 'cik:6281'},
                                 {'TSMC': ('Taiwan Semiconductor Manufacturing', 'cik:1046179'), 'GLOBALFOUNDRIES': ('GlobalFoundries', None)})
    found = {(r['kind'], r['name'], r['uid']): r for r in sources.extract(sentences, matcher, self_uid='cik:772406')}
    assert set(found) == {('supplier', 'GlobalFoundries', None), ('supplier', 'Taiwan Semiconductor Manufacturing', 'cik:1046179'),
                          ('competitor', 'Qualcomm Incorporated', None), ('competitor', 'Analog Devices, Inc', 'cik:6281'), ('partner', 'Acme Widgets Co., Ltd', None)}, \
        "'the Company’s global' is not S&P Global"
    assert found[('supplier', 'GlobalFoundries', None)]['role'] == 'foundry' and 'GLOBALFOUNDRIES' in found[('supplier', 'GlobalFoundries', None)]['excerpt']
    long_way = ('Apple, through sales to multiple distributors and contract manufacturers for applications including smartphones, tablets, desktop and notebook computers, '
                'wearables and other consumer electronics sold around the world under its own brands, accounted for approximately 67% of our net revenue.')
    assert [(r['kind'], r['name'], r['revenue_share']) for r in sources.extract([long_way], sources.OrgMatcher({}, {'Apple': ('Apple', 'cik:320193')}), self_uid='cik:4127')] == \
        [('customer', 'Apple', 0.67)], 'a customer reached through contract manufacturers is still a customer'
    assert sources.extract(['Apple sells through contract manufacturers to end customers.'], sources.OrgMatcher({}, {'Apple': ('Apple', 'cik:320193')}), self_uid='cik:4127') == []
    from quanterm.universe.sources.annual import is_anonymous
    assert [is_anonymous(n) for n in ('Company A', 'Customer 1', 'Ten Largest Customers', 'United States Based End Customers', 'Apple, Inc.', 'Foxconn')] == [True] * 4 + [False] * 2
    customer = sources.extract(['Sales to Walmart Inc. accounted for approximately 16% of our net sales.'], sources.OrgMatcher({'walmart': 'cik:104169'}), self_uid='cik:80424')
    assert customer == [{'kind': 'customer', 'name': 'Walmart Inc', 'uid': 'cik:104169', 'revenue_share': 0.16,
                         'excerpt': 'Sales to Walmart Inc. accounted for approximately 16% of our net sales.'}]


def test_proxy_and_leadership_changes_parse() -> None:
    from quanterm.universe.sources.common import html_text
    from quanterm.universe.sources.changes import section_502
    from quanterm.universe.sources.proxy import independence_exceptions
    directors = {d['name']: d for d in sources.parse_directors(html_text(PROXY))}
    assert set(directors) == {'Art Levinson', 'Tim Cook', 'Wanda Austin'}
    assert (directors['Art Levinson']['since'], directors['Art Levinson']['age'], directors['Art Levinson']['chair'], directors['Art Levinson']['committees']) == \
        (2000, 75, True, ['People and Compensation Committee'])
    assert (directors['Wanda Austin']['committees'], directors['Tim Cook']['roles']) == (['Audit and Finance Committee'], ['Chief Executive Officer'])
    assert independence_exceptions(html_text(PROXY)) == ['Tim Cook']
    assert sources.parse_pay(PROXY_PAY) == {'name': 'Mr. Cook', 'total_comp': 74294811.0, 'year': 2025, 'named_executives': ['Kevan Parekh']}
    events = [(e['action'], e['name'], e['title'], e['old_title'], e['date']) for e in sources.parse_502(section_502(EIGHT_K), '2026-04-20')]
    assert events == [('transition', 'Tim Cook', 'Executive Chair of the Board', 'Chief Executive Officer', '2026-09-01'),
                      ('appointed', 'John Ternus', 'Chief Executive Officer', None, '2026-09-01'),
                      ('departed', 'Jeff Williams', None, None, '2025-12-31')]


# Builder --------------------------------------------------------------------------------------------
LISTED = [(320193, 'Apple Inc.', 'AAPL', 'Nasdaq'), (21344, 'COCA COLA CO', 'KO', 'NYSE'), (1067983, 'BERKSHIRE HATHAWAY INC', 'BRK-B', 'NYSE'),
          (1067983, 'BERKSHIRE HATHAWAY INC', 'BRK-A', 'NYSE'), (77476, 'PEPSICO INC', 'PEP', 'Nasdaq'), (884394, 'SPDR S&P 500 ETF TRUST', 'SPY', 'NYSE'),
          (36405, 'VANGUARD INDEX FUNDS', 'VOO', 'NYSE'), (772406, 'CIRRUS LOGIC, INC.', 'CRUS', 'Nasdaq'), (80424, 'PROCTER & GAMBLE Co', 'PG', 'NYSE'),
          (104169, 'Walmart Inc.', 'WMT', 'NYSE'), (1046179, 'TAIWAN SEMICONDUCTOR MANUFACTURING CO LTD', 'TSM', 'NYSE')]
PROFILES = {320193: ('Apple Inc.', '3571', 'ELECTRONIC COMPUTERS'), 21344: ('COCA COLA CO', '2080', 'BEVERAGES'), 1067983: ('BERKSHIRE HATHAWAY INC', '6331', 'FIRE, MARINE & CASUALTY INSURANCE'),
            772406: ('CIRRUS LOGIC, INC.', '3674', 'SEMICONDUCTORS & RELATED DEVICES'), 80424: ('PROCTER & GAMBLE Co', '2840', 'SOAP, DETERGENTS')}
TODAY = date.today().isoformat()


class FakeSec:
    cache = None

    def __init__(self):
        self.documents = {
            'aapl1.xml': form4(1214156, 'COOK TIMOTHY D', director=True, officer=True, title='Chief Executive Officer', after=3_000_000),
            'ko1.xml': form4(1067983, 'BERKSHIRE HATHAWAY INC', ten=True, code='J', after=400_000_000, issuer=(21344, 'COCA COLA CO', 'KO')),
            'ko2.xml': form4(1214156, 'COOK TIMOTHY D', director=True, code='P', shares=100, price=60, after=100, issuer=(21344, 'COCA COLA CO', 'KO')),
            'info.xml': INFO_TABLE, 'primary_doc.xml': '<edgarSubmission><periodOfReport>06-30-2026</periodOfReport></edgarSubmission>', 'nport.xml': NPORT,
            'crus-10k.htm': CRUS_10K, 'crus_htm.xml': CRUS_INSTANCE, 'crus_lab.xml': CRUS_LABELS, 'crusex21.htm': EXHIBIT21,
            'pg-10k.htm': '<p>Item 1. Business</p><p>We sell soap.</p><p>Item 2. Properties</p>', 'pg_htm.xml': PG_INSTANCE,
            'aapl-def14a.htm': PROXY, 'aapl-def14a_htm.xml': PROXY_PAY, 'aapl-8k.htm': EIGHT_K,
        }
        self.index = {'000077240626000018': ['crus-10k.htm', 'crus_htm.xml', 'crus_lab.xml', 'crusex21.htm'], '000008042426000050': ['pg-10k.htm', 'pg_htm.xml'],
                      '000130817926000008': ['aapl-def14a.htm', 'aapl-def14a_htm.xml'], '000119312526352200': ['primary_doc.xml', 'info.xml']}
        filing = lambda form, accession, doc, **extra: {'form': form, 'filingDate': extra.pop('filed', TODAY), 'accessionNumber': accession, 'primaryDocument': doc, **extra}
        self.filings = {
            320193: [filing('4', '0000000001-26-000001', 'xslF345X06/aapl1.xml'), filing('DEF 14A', '0001308179-26-000008', 'aapl-def14a.htm', filed='2026-01-08'),
                     filing('8-K', '0001140361-26-015711', 'aapl-8k.htm', filed='2026-04-20', items='5.02')],
            21344: [filing('4', '0000000001-26-000002', 'xslF345X06/ko1.xml'), filing('4', '0000000001-26-000003', 'ko2.xml')],
            772406: [filing('10-K', '0000772406-26-000018', 'crus-10k.htm', filed='2026-05-21', reportDate='2026-03-28')],
            80424: [filing('10-K', '0000080424-26-000050', 'pg-10k.htm', filed='2026-08-04', reportDate='2026-06-30')],
            1067983: [filing('13F-HR', '0001193125-26-352200', 'primary_doc.xml', filed='2026-08-14')],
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
            folder = url.rsplit('/', 2)[-2]
            return {'directory': {'item': [{'name': name, 'size': str(100 * (i + 1))} for i, name in enumerate(self.index[folder])]}}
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


SEC_STEPS = ['identity', 'profiles', 'fundamentals', 'leadership', 'annual', 'funds', 'managers']


def builder(tmp_path, graph, universe=('AAPL', 'KO', 'CRUS', 'PG', 'VOO')):
    built = UniverseBuilder(graph, ResearchStore(str(tmp_path / 'r.sqlite3')), sec=FakeSec(), fundamentals=FakeFundamentals(),
                            managers={1067983: 'Berkshire Hathaway'}, funds={'S000002839': 'Vanguard 500'})
    built.universe = lambda seeds=(): list(universe)
    return built


def edges(graph, uid, *types):
    return {(e['type'], e['src'], e['dst']): e for e in graph.edges_of(uid, list(types) or None)}


def test_builder_links_companies_people_supply_chains_funds_and_managers(tmp_path) -> None:
    graph = GraphStore(str(tmp_path / 'g.kuzu'))
    report = builder(tmp_path, graph).build(['AAPL'], steps=SEC_STEPS)
    assert all('skipped' not in result for result in report['steps'].values()), report['steps']
    assert report['steps']['fundamentals'] == {'companies': 1, 'errors': ['KO: no facts', 'CRUS: no facts', 'PG: no facts'], 'symbols': 5, 'up_to_date': 0}, \
        'funds (VOO) are not companies'
    assert set(report['built']['AAPL']) == {'profiles', 'fundamentals', 'leadership', 'annual'} and 'fundamentals' not in report['built']['KO'], 'failed symbols retry next build'

    apple = graph.node('cik:320193')
    assert apple['props']['industry'] == 'Electronic Computers' and apple['props']['fundamentals']['revenue'] == 416e9
    assert graph.node('ticker:BRK-B')['type'] == 'stock' and graph.node('ticker:SPY')['type'] == 'etf' and graph.node('cik:884394')['type'] == 'trust'
    assert graph.resolve(['ticker:BRK.B', 'name:apple computer', 'ein:000320193', 'name:pepsico']) == {
        'ticker:BRK.B': 'ticker:BRK-B', 'name:apple computer': 'cik:320193', 'ein:000320193': 'cik:320193', 'name:pepsico': 'cik:77476'}

    # Supply chain: XBRL customers (high confidence), text suppliers and peers (medium), all citing the 10-K.
    crus = edges(graph, 'cik:772406', 'SUPPLIES', 'COMPETES_WITH', 'PARTNER_OF', 'SUBSIDIARY_OF')
    apple_link = crus[('SUPPLIES', 'cik:772406', 'cik:320193')]
    assert (apple_link['props']['revenue_share'], apple_link['props']['confidence'], apple_link['props']['sources']) == (0.91, 'high', ['doc:0000772406-26-000018'])
    assert crus[('SUPPLIES', 'cik:772406', 'org:hon-hai-precision-industry-foxconn')]['props']['receivables_share'] == 0.39, 'Foxconn joins its short form'
    assert (crus[('SUPPLIES', 'cik:1046179', 'cik:772406')]['props']['role'], crus[('SUPPLIES', 'org:globalfoundries', 'cik:772406')]['props']['confidence']) == ('foundry', 'medium')
    assert ('COMPETES_WITH', 'cik:772406', 'org:qualcomm') in crus and ('PARTNER_OF', 'cik:772406', 'org:acme-widgets') in crus
    assert ('SUBSIDIARY_OF', 'sub:772406:cirrus-logic-international-ltd', 'cik:772406') in crus
    assert graph.node('cik:772406')['props']['anonymous_customers'] == 1
    assert edges(graph, 'cik:80424', 'SUPPLIES')[('SUPPLIES', 'cik:80424', 'cik:104169')]['props']['revenue_share'] == 0.16, 'P&G → Walmart'
    chain = graph.supply_chain('cik:320193', depth=2)
    assert {node['id']: node['tier'] for node in chain['nodes']} == {'cik:320193': 0, 'cik:772406': -1, 'cik:1046179': -2, 'org:globalfoundries': -2}
    assert sorted(__import__('json').loads(graph.get_meta('frontier'))) == ['TSM', 'WMT'], 'listed counterparties outside the universe are built next time'
    doc = graph.node('doc:0000772406-26-000018')
    assert doc['props']['form'] == '10-K' and ('DISCLOSES', 'doc:0000772406-26-000018', 'cik:320193') in edges(graph, 'doc:0000772406-26-000018')

    # Leadership: Form 4 + proxy + 8-K merged per person.
    cook = edges(graph, 'cik:1214156', 'EXECUTIVE_OF', 'BOARD_MEMBER_OF')
    executive = cook[('EXECUTIVE_OF', 'cik:1214156', 'cik:320193')]['props']
    assert (executive['title'], executive['since'], executive['is_ceo'], executive['total_comp'], executive['comp_year']) == \
        ('Executive Chair of the Board', '2026-09-01', False, 74294811.0, 2025), 'the 8-K transition updates the proxy CEO'
    board = cook[('BOARD_MEMBER_OF', 'cik:1214156', 'cik:320193')]['props']
    assert (board['role'], board['independent'], board['since']) == ('chair', False, '2011-01-01')
    assert set(executive['sources']) == {'doc:0000000001-26-000001', 'doc:0001308179-26-000008', 'doc:0001140361-26-015711'}
    assert ('BOARD_MEMBER_OF', 'cik:1214156', 'cik:21344') in cook, 'one person, two boards'
    assert graph.node('cik:1214156')['label'] == 'Tim Cook', 'the proxy spelling wins'
    levinson = edges(graph, 'person:320193:art-levinson', 'BOARD_MEMBER_OF')[('BOARD_MEMBER_OF', 'person:320193:art-levinson', 'cik:320193')]['props']
    assert (levinson['role'], levinson['independent'], levinson['committees']) == ('chair', True, ['People and Compensation Committee'])
    assert graph.node('person:320193:art-levinson')['props']['age'] == 75
    ternus = edges(graph, 'person:320193:john-ternus', 'EXECUTIVE_OF')[('EXECUTIVE_OF', 'person:320193:john-ternus', 'cik:320193')]['props']
    assert (ternus['title'], ternus['since'], ternus['is_ceo']) == ('Chief Executive Officer', '2026-09-01', True)
    assert edges(graph, 'person:320193:kevan-parekh', 'EXECUTIVE_OF')[('EXECUTIVE_OF', 'person:320193:kevan-parekh', 'cik:320193')]['props']['title'] == 'Named executive officer'
    assert ('HAS_EVENT', 'cik:320193', 'event:0001140361-26-015711-502') in edges(graph, 'cik:320193', 'HAS_EVENT')

    # One id across datasets: Berkshire the issuer, the 10% owner and the 13F manager.
    berkshire = graph.node('cik:1067983')
    assert berkshire['type'] == 'company' and berkshire['props']['manager'] is True
    links = edges(graph, 'cik:1067983')
    assert {('ISSUED_BY', 'ticker:BRK-B', 'cik:1067983'), ('OWNS_STAKE', 'cik:1067983', 'cik:21344'), ('HOLDS', 'cik:1067983', 'cik:320193')} <= set(links)
    holds = {e['dst']: e for e in graph.edges_of('cik:1067983', ['HOLDS'])}
    assert holds['cik:320193']['props']['value'] == 80000 and holds['cik:320193']['props']['call_value'] == 5000
    assert 'cik:21344' in holds, "13F CUSIP 191216999 resolves to Coca-Cola through the issuer prefix of the fund's CUSIP 191216100"

    fund = graph.node('series:S000002839')
    assert (fund['entity'], fund['label'], fund['props']['fund_type']) == ('Fund', 'Vanguard 500 Index Fund', 'etf')
    assert graph.node('ticker:VFIAX')['type'] == 'mutual_fund' and graph.node('ticker:VOO')['type'] == 'etf'
    fund_links = edges(graph, 'series:S000002839')
    assert fund_links[('FUND_HOLDS', 'series:S000002839', 'cik:320193')]['weight'] == 0.07 and ('SERIES_OF', 'series:S000002839', 'cik:36405') in fund_links
    assert graph.resolve(['cusip:037833100', 'lei:HWUPKR0MPOU8FGXBT394', 'class:C000007773']) == {
        'cusip:037833100': 'cik:320193', 'lei:HWUPKR0MPOU8FGXBT394': 'cik:320193', 'class:C000007773': 'ticker:VFIAX'}

    again = builder(tmp_path, graph).build(['AAPL'], steps=['identity', 'annual'])
    assert again['steps']['identity'] == {'skipped': 'built within 7 days (use refresh to rebuild)'}, 'global steps are not refetched every build'
    assert len([e for e in graph.edges_of('cik:772406', ['SUPPLIES']) if e['dst'] == 'cik:320193']) == 1, 'rebuilding replaces, never duplicates'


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


def test_market_steps_link_securities_and_skip_failing_sources(tmp_path) -> None:
    store = ResearchStore(str(tmp_path / 'r.sqlite3'))
    graph = GraphStore(str(tmp_path / 'g.kuzu'))
    built = UniverseBuilder(graph, store, history=FakeHistory(), sec=FakeSec(), events=BrokenEvents(), news=news_service(store))
    built.universe = lambda seeds=(): ['KO', 'PEP', 'XOM']
    report = built.build(['KO'], steps=['prices', 'news', 'events'])
    assert report['steps']['events']['errors'] == ['KO: SEC unavailable', 'PEP: SEC unavailable']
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
    builder(tmp_path, graph).build(['AAPL'], steps=SEC_STEPS)
    client = create_app(store=ResearchStore(str(tmp_path / 'r.sqlite3')), graph=lambda: graph).test_client()

    model = client.get('/v1/universe/schema').json
    assert {'Company', 'Fund', 'Person', 'Security', 'Document'} <= {e['label'] for e in model['entities']} and 'supply_chain' in model['families']
    assert client.get('/v1/universe/resolve?q=037833100').json['uid'] == 'cik:320193', 'a CUSIP resolves to the company'
    assert client.get('/v1/universe/resolve?q=AAPL').json['uid'] == 'ticker:AAPL'
    assert client.get('/v1/universe/search?q=cirrus').json['results'][0]['id'] == 'cik:772406'

    body = client.get('/v1/universe/entity/cik:320193').json
    assert body['node']['label'] == 'Apple Inc.' and body['identifiers']['cusip'] == ['037833100']
    groups = {(group['type'], group['direction']): group for group in body['relations']}
    assert groups[('SUPPLIES', 'in')]['title'] == 'Suppliers (upstream)' and groups[('SUPPLIES', 'in')]['items'][0]['node']['id'] == 'cik:772406'
    assert groups[('BOARD_MEMBER_OF', 'in')]['title'] == 'Board of directors' and groups[('BOARD_MEMBER_OF', 'in')]['family'] == 'leadership'
    assert groups[('HOLDS', 'in')]['items'][0]['node']['id'] == 'cik:1067983' and groups[('FUND_HOLDS', 'in')]['count'] == 1
    peers = client.get('/v1/universe/entity/cik:772406').json
    assert {(g['type'], g['direction']) for g in peers['relations']} >= {('COMPETES_WITH', 'out'), ('SUPPLIES', 'out'), ('SUPPLIES', 'in'), ('SUBSIDIARY_OF', 'in')}

    chain = client.get('/v1/universe/supply-chain/AAPL?depth=2').json
    assert chain == client.get('/v1/universe/supply-chain/ticker:AAPL?depth=2').json and chain['center'] == 'ticker:AAPL'
    chain = client.get('/v1/universe/supply-chain/cik:320193?depth=2&direction=up').json
    assert {n['id']: n['tier'] for n in chain['nodes']}['cik:1046179'] == -2
    assert client.get('/v1/universe/supply-chain/cik:320193?direction=sideways').status_code == 400
    rid = groups[('SUPPLIES', 'in')]['items'][0]['rid']
    evidence = client.get(f'/v1/universe/relationship/{rid}').json
    assert evidence['documents'][0]['props']['form'] == '10-K' and evidence['source_node']['id'] == 'cik:772406'
    assert client.get('/v1/universe/relationship/ffffffffffffffff').status_code == 404
    assert client.get('/v1/universe/relationship/../x').status_code in (400, 404)

    graph_body = client.get('/v1/universe/graph/cik:320193?depth=2&types=BOARD_MEMBER_OF').json
    assert {n['id'] for n in graph_body['nodes']} >= {'cik:320193', 'cik:1214156', 'cik:21344'}, 'two hops reach the other board'
    assert client.get('/v1/universe/graph/cik:320193?types=FRIENDS').status_code == 400
    assert client.get('/v1/universe/graph/cik:320193?node_types=person').status_code == 200
    assert client.get('/v1/universe/entity/cik:999').status_code == 404
    assert client.post('/v1/universe/query', json={'cypher': 'MATCH (p:Person) RETURN count(*)'}).json['rows'][0][0] >= 3
    assert client.post('/v1/universe/query', json={'cypher': 'MATCH (n) SET n.name = "x"'}).status_code == 400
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


def test_rebuilds_only_build_symbols_not_already_in_the_graph(tmp_path) -> None:
    graph = GraphStore(str(tmp_path / 'g.kuzu'))
    sec = FakeSec()
    fetched = []
    original = sec.get
    sec.get = lambda url, max_age: (fetched.append(url) if 'submissions' in url else None, original(url, max_age))[1]
    history = FakeHistory()
    store = ResearchStore(str(tmp_path / 'r.sqlite3'))
    universe = ['AAPL', 'KO']

    def build(**kwargs):
        built = UniverseBuilder(graph, store, sec=sec, history=history, fundamentals=FakeFundamentals(), managers={}, funds={})
        built.universe = lambda seeds=(): list(universe)
        return built.build(['AAPL'], steps=['identity', 'profiles', 'prices'], **kwargs)

    first = build()
    assert first['steps']['profiles']['symbols'] == 2 and len(fetched) == 2 and first['built'] == {'AAPL': ['profiles', 'prices'], 'KO': ['profiles', 'prices']}

    fetched.clear()
    second = build()
    assert second['steps']['profiles'] == {'skipped': 'all 2 symbols built within 7 day(s) (use refresh to rebuild)'} and fetched == []
    assert second['steps']['prices']['skipped'].startswith('all 2 symbols') and second['built'] == {}

    universe[:] = ['AAPL', 'KO', 'PEP', 'XOM']
    third = build()
    assert (third['steps']['profiles']['symbols'], third['steps']['profiles']['up_to_date']) == (2, 2), 'only the new symbols are fetched'
    assert fetched == ['https://data.sec.gov/submissions/CIK0000077476.json'], 'PEP is new (XOM is not an SEC-listed company here)'
    ko = {e['dst'] if e['src'] == 'ticker:KO' else e['src'] for e in graph.edges_of('ticker:KO', ['CORRELATED'])}
    assert 'ticker:PEP' in ko, 'a new symbol is compared with the symbols already in the graph'

    fetched.clear()
    forced = build(refresh=True)
    assert forced['steps']['profiles']['symbols'] == 4 and len(fetched) == 3, 'refresh rebuilds everything'
