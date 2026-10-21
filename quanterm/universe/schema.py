"""The universe data model: typed entities and relationships.

This registry is the single source of truth. The graph store creates its tables (Kùzu) or
constraints (Neo4j) from it, validates every write against it, and the API serves it to the UI.

Every entity has a universe id (``uid``) and a ``name``. Every relationship has a stable id
(``rid``), validity (``since``, ``until``, ``as_of``), a ``confidence``, the ``sources`` it was
read from (``doc:<accession>`` Document uids) with an ``excerpt``, and the build ``step`` that
wrote it. Documents link back to what they disclose, so any fact can be traced to its filing.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

# Property types: str, float, int, bool, list (of strings) and json (any value, stored as text).
KUZU_TYPES = {'str': 'STRING', 'float': 'DOUBLE', 'int': 'INT64', 'bool': 'BOOLEAN', 'list': 'STRING[]', 'json': 'STRING'}


@dataclass(frozen=True)
class NodeType:
    label: str
    title: str
    prefixes: Tuple[str, ...]
    properties: Dict[str, str] = field(default_factory=dict)
    description: str = ''


@dataclass(frozen=True)
class RelType:
    name: str
    family: str
    pairs: Tuple[Tuple[str, str], ...]
    properties: Dict[str, str] = field(default_factory=dict)
    titles: Tuple[str, str] = ('', '')  # (from the source's side, from the target's side)
    symmetric: bool = False
    description: str = ''


NODE_COMMON = {'uid': 'str', 'name': 'str', 'updated_at': 'str'}
REL_COMMON = {'rid': 'str', 'weight': 'float', 'since': 'str', 'until': 'str', 'as_of': 'str', 'confidence': 'str', 'sources': 'list',
              'excerpt': 'str', 'step': 'str', 'updated_at': 'str'}
INSIDER = {'owned_shares': 'float', 'bought_shares_12m': 'float', 'sold_shares_12m': 'float', 'bought_value_12m': 'float', 'sold_value_12m': 'float',
           'filings_12m': 'int', 'last_filed': 'str'}

NODES: Dict[str, NodeType] = {node.label: node for node in (
    NodeType('Company', 'Company', ('cik', 'org', 'sub', 'lei'), {
        'kind': 'str', 'legal_name': 'str', 'cik': 'int', 'lei': 'str', 'ein': 'str', 'sic': 'int', 'industry': 'str', 'sector': 'str',
        'incorporation': 'str', 'country': 'str', 'hq_city': 'str', 'website': 'str', 'phone': 'str', 'filer_category': 'str', 'entity_type': 'str',
        'fiscal_year_end': 'str', 'former_names': 'list', 'tickers': 'list', 'exchanges': 'list', 'fundamentals': 'json', 'manager': 'bool',
        'reported_value_13f': 'float', 'positions_13f': 'int', 'period_13f': 'str', 'filed_13f': 'str', 'anonymous_customers': 'int'},
        'A legal entity: an operating company, asset manager, fund trust, subsidiary or private supplier'),
    NodeType('Fund', 'Fund', ('series',), {
        'series_id': 'str', 'lei': 'str', 'fund_type': 'str', 'net_assets': 'float', 'holdings_count': 'int', 'period': 'str', 'filed': 'str', 'trust': 'str'},
        'A fund portfolio (one series of a registered trust)'),
    NodeType('Person', 'Person', ('cik', 'person'), {'cik': 'int', 'filer_name': 'str', 'age': 'int'},
             'A director, officer or individual owner'),
    NodeType('Security', 'Security', ('ticker',), {
        'symbol': 'str', 'exchange': 'str', 'security_type': 'str', 'issuer': 'str', 'class_id': 'str', 'series_id': 'str'},
        'A tradable instrument: share class, ETF, mutual fund class, index or crypto pair'),
    NodeType('Industry', 'Industry', ('industry',), {'sic': 'int'}),
    NodeType('Sector', 'Sector', ('sector',), {}),
    NodeType('Document', 'Document', ('doc',), {
        'form': 'str', 'filed': 'str', 'period': 'str', 'url': 'str', 'issuer_uid': 'str', 'accession': 'str', 'section': 'str'},
        'A filing (or part of one) that facts and relationships are read from'),
    NodeType('Article', 'Article', ('article',), {'url': 'str', 'source': 'str', 'published_at': 'str', 'sentiment': 'float', 'direction': 'str', 'events': 'list'}),
    NodeType('Social', 'Social', ('social',), {'posts': 'int', 'sentiment': 'float', 'bullish_share': 'float'}),
    NodeType('Event', 'Event', ('event',), {'kind': 'str', 'session': 'str', 'timing': 'str', 'url': 'str', 'eps': 'float'}),
    NodeType('Options', 'Options', ('options',), {
        'session': 'str', 'atm_iv_30': 'float', 'term_slope': 'float', 'skew_25d': 'float', 'put_call_volume': 'float', 'gamma_exposure': 'float',
        'iv_rv_spread': 'float'}),
    NodeType('Book', 'Paper book', ('book',), {'equity': 'float', 'cash': 'float'}),
    NodeType('Strategy', 'Strategy', ('strategy',), {'status': 'str', 'kind': 'str', 'last_action': 'str'}),
)}

C, F, P, S = 'Company', 'Fund', 'Person', 'Security'
RELATIONS: Dict[str, RelType] = {rel.name: rel for rel in (
    # Structure
    RelType('ISSUED_BY', 'structure', ((S, C), (S, F)), {}, ('Issuer', 'Listed securities')),
    RelType('SHARE_CLASS_OF', 'structure', ((S, F),), {'class_id': 'str'}, ('Fund', 'Share classes')),
    RelType('SERIES_OF', 'structure', ((F, C),), {}, ('Trust', 'Fund series')),
    RelType('SUBSIDIARY_OF', 'structure', ((C, C),), {'jurisdiction': 'str', 'ownership_pct': 'float'}, ('Parent', 'Subsidiaries')),
    RelType('IN_INDUSTRY', 'structure', ((C, 'Industry'),), {}, ('Industry', 'Companies')),
    RelType('IN_SECTOR', 'structure', (('Industry', 'Sector'),), {}, ('Sector', 'Industries')),
    # Leadership
    RelType('BOARD_MEMBER_OF', 'leadership', ((P, C),), {'role': 'str', 'independent': 'bool', 'committees': 'list', 'title': 'str', **INSIDER},
            ('Board seats', 'Board of directors')),
    RelType('EXECUTIVE_OF', 'leadership', ((P, C),), {'title': 'str', 'is_ceo': 'bool', 'is_cfo': 'bool', 'total_comp': 'float', 'comp_year': 'int', **INSIDER},
            ('Executive roles', 'Executives')),
    RelType('OWNS_STAKE', 'leadership', ((P, C), (C, C), (F, C)), {'kind': 'str', 'shares': 'float', 'pct': 'float', 'title': 'str', **INSIDER},
            ('Major stakes', 'Major owners (10%+)')),
    RelType('INSIDER_OF', 'leadership', ((P, C), (C, C)), {'title': 'str', **INSIDER}, ('Insider at', 'Other insiders')),
    # Ownership
    RelType('HOLDS', 'ownership', ((C, C),), {'value': 'float', 'shares': 'float', 'call_value': 'float', 'put_value': 'float', 'cusips': 'list', 'period': 'str'},
            ('13F holdings', 'Institutional holders (13F)')),
    RelType('FUND_HOLDS', 'ownership', ((F, C),), {'value': 'float', 'shares': 'float', 'cusips': 'list', 'period': 'str'}, ('Fund holdings', 'Held by funds')),
    # Supply chain (always stored supplier → customer)
    RelType('SUPPLIES', 'supply_chain', ((C, C),), {'role': 'str', 'input': 'str', 'revenue_share': 'float', 'receivables_share': 'float', 'single_source': 'bool', 'period': 'str'},
            ('Customers (downstream)', 'Suppliers (upstream)'), description='Supplier → customer. revenue_share / receivables_share: the customer\'s share of the supplier\'s revenue / receivables.'),
    RelType('COMPETES_WITH', 'peers', ((C, C),), {}, ('Competitors', 'Competitors'), symmetric=True),
    RelType('PARTNER_OF', 'peers', ((C, C),), {'kind': 'str'}, ('Partners', 'Partners'), symmetric=True),
    # Market
    RelType('CORRELATED', 'market', ((S, S),), {'window': 'str'}, ('Correlated with', 'Correlated with'), symmetric=True),
    RelType('COINTEGRATED', 'market', ((S, S),), {'p_value': 'float', 'hedge_ratio': 'float', 'half_life_days': 'float'},
            ('Cointegrated with', 'Cointegrated with'), symmetric=True),
    RelType('BETA_TO', 'market', ((S, S),), {'correlation': 'float'}, ('Beta to', 'Benchmark for')),
    RelType('HAS_OPTIONS', 'market', ((S, 'Options'),), {}, ('Options', 'Options of')),
    # News and events
    RelType('MENTIONS', 'media', (('Article', S), ('Social', S)), {}, ('Mentions', 'In the news')),
    RelType('CO_MENTIONED', 'media', ((S, S),), {'items': 'int', 'window_days': 'int'}, ('Mentioned with', 'Mentioned with'), symmetric=True),
    RelType('HAS_EVENT', 'media', ((C, 'Event'),), {'kind': 'str'}, ('Events', 'Event of')),
    # Paper books and strategies
    RelType('BOOK_HOLDS', 'portfolio', (('Book', S),), {'instrument': 'str', 'kind': 'str', 'quantity': 'str', 'right': 'str', 'strike': 'float', 'expiry': 'str'},
            ('Positions', 'In paper books')),
    RelType('TRADES', 'portfolio', (('Strategy', S),), {}, ('Trades', 'Traded by strategies')),
    RelType('READS', 'portfolio', (('Strategy', S),), {}, ('Reads', 'Read by strategies')),
    # References
    RelType('FILED', 'references', ((C, 'Document'), (F, 'Document')), {}, ('Filings', 'Filed by')),
    RelType('DISCLOSES', 'references', (('Document', C), ('Document', P), ('Document', F), ('Document', S)), {}, ('Discloses', 'Disclosed in')),
)}

FAMILIES = {'structure': 'Structure', 'leadership': 'Board & management', 'ownership': 'Ownership', 'supply_chain': 'Supply chain', 'peers': 'Competitors & partners',
            'market': 'Market', 'media': 'News & events', 'portfolio': 'Books & strategies', 'references': 'References'}
CONFIDENCE = ('high', 'medium', 'low')


def rid(kind: str, src: str, dst: str, qualifier: str = '') -> str:
    """Stable relationship id: the same fact gets the same id on every rebuild."""
    if RELATIONS[kind].symmetric and dst < src:
        src, dst = dst, src
    return hashlib.sha1(f'{kind}|{src}|{dst}|{qualifier}'.encode()).hexdigest()[:16]


def _check(value: Any, kind: str, where: str) -> Any:
    if value is None:
        return None
    if kind == 'json':
        return json.dumps(value, default=str, sort_keys=True)
    if kind == 'list':
        if not isinstance(value, (list, tuple, set)):
            raise ValueError(f'{where} must be a list')
        return [str(item) for item in value]
    if kind == 'bool':
        if not isinstance(value, bool):
            raise ValueError(f'{where} must be true or false')
        return value
    if kind == 'int':
        if isinstance(value, bool) or not isinstance(value, (int, float)) or (isinstance(value, float) and not value.is_integer()):
            raise ValueError(f'{where} must be a whole number')
        return int(value)
    if kind == 'float':
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f'{where} must be a number')
        return float(value)
    return str(value)


def validate_node(label: str, row: Mapping[str, Any]) -> Dict[str, Any]:
    """A storable row for ``label``: known properties only, converted to their types; None values dropped."""
    node = NODES.get(label)
    if node is None:
        raise ValueError(f'unknown entity type {label}')
    if not row.get('uid'):
        raise ValueError(f'{label} needs a uid')
    if row['uid'].split(':', 1)[0] not in node.prefixes:
        raise ValueError(f"{label} uid {row['uid']} must start with one of {', '.join(node.prefixes)}")
    allowed = {**NODE_COMMON, **node.properties}
    unknown = set(row) - set(allowed)
    if unknown:
        raise ValueError(f'{label} has no properties {", ".join(sorted(unknown))}')
    return {key: checked for key, value in row.items() if (checked := _check(value, allowed[key], f'{label}.{key}')) is not None}


def validate_relation(row: Mapping[str, Any]) -> Dict[str, Any]:
    """A storable relationship: {'type', 'src', 'dst', ...typed properties}, with its rid filled in."""
    kind = row.get('type')
    rel = RELATIONS.get(kind)
    if rel is None:
        raise ValueError(f'unknown relationship type {kind}')
    if not row.get('src') or not row.get('dst'):
        raise ValueError(f'{kind} needs src and dst')
    allowed = {**REL_COMMON, **rel.properties}
    unknown = set(row) - set(allowed) - {'type', 'src', 'dst', 'qualifier'}
    if unknown:
        raise ValueError(f'{kind} has no properties {", ".join(sorted(unknown))}')
    if row.get('confidence') is not None and row['confidence'] not in CONFIDENCE:
        raise ValueError(f'confidence must be one of {", ".join(CONFIDENCE)}')
    src, dst = row['src'], row['dst']
    if rel.symmetric and dst < src:
        src, dst = dst, src
    out = {key: checked for key, value in row.items() if key in allowed and (checked := _check(value, allowed[key], f'{kind}.{key}')) is not None}
    out.update(type=kind, src=src, dst=dst, rid=row.get('rid') or rid(kind, src, dst, row.get('qualifier') or ''))
    return out


def endpoint_labels(kind: str) -> Tuple[set, set]:
    rel = RELATIONS[kind]
    return {pair[0] for pair in rel.pairs}, {pair[1] for pair in rel.pairs}


def default_label(uid: str, allowed: Iterable[str]) -> Optional[str]:
    """The entity type a bare endpoint gets when a relationship creates it."""
    prefix = uid.split(':', 1)[0]
    for label in allowed:
        if prefix in NODES[label].prefixes:
            return label
    return None


def kuzu_ddl() -> List[str]:
    statements = []
    for node in NODES.values():
        columns = ', '.join(f'{name} {KUZU_TYPES[kind]}' for name, kind in {**NODE_COMMON, **node.properties}.items())
        statements.append(f'CREATE NODE TABLE IF NOT EXISTS {node.label}({columns}, PRIMARY KEY(uid))')
    statements.append('CREATE NODE TABLE IF NOT EXISTS Alias(key STRING, target STRING, PRIMARY KEY(key))')
    for rel in RELATIONS.values():
        pairs = ', '.join(f'FROM {a} TO {b}' for a, b in rel.pairs)
        columns = ', '.join(f'{name} {KUZU_TYPES[kind]}' for name, kind in {**REL_COMMON, **rel.properties}.items())
        statements.append(f'CREATE REL TABLE IF NOT EXISTS {rel.name}({pairs}, {columns})')
    return statements


def neo4j_ddl() -> List[str]:
    statements = ['CREATE CONSTRAINT quanterm_entity_uid IF NOT EXISTS FOR (n:Entity) REQUIRE n.uid IS UNIQUE',
                  'CREATE CONSTRAINT quanterm_alias_key IF NOT EXISTS FOR (a:Alias) REQUIRE a.key IS UNIQUE']
    statements += [f'CREATE INDEX quanterm_{rel.name.lower()}_rid IF NOT EXISTS FOR ()-[r:{rel.name}]-() ON (r.rid)' for rel in RELATIONS.values()]
    return statements


def fingerprint() -> str:
    """Changes whenever the model does; the store rebuilds a graph made with another model."""
    return hashlib.sha1('\n'.join(kuzu_ddl()).encode()).hexdigest()[:12]


def describe() -> Dict[str, Any]:
    """The model as JSON for the API and UI."""
    return {
        'entities': [{'label': node.label, 'title': node.title, 'uid_prefixes': list(node.prefixes), 'description': node.description,
                      'properties': {**NODE_COMMON, **node.properties}} for node in NODES.values()],
        'relationships': [{'type': rel.name, 'family': rel.family, 'family_title': FAMILIES[rel.family], 'pairs': [list(pair) for pair in rel.pairs],
                           'titles': {'out': rel.titles[0], 'in': rel.titles[1]}, 'symmetric': rel.symmetric, 'description': rel.description,
                           'properties': {**REL_COMMON, **rel.properties}} for rel in RELATIONS.values()],
        'families': FAMILIES, 'confidence': list(CONFIDENCE), 'fingerprint': fingerprint(),
    }


def display_type(label: str, props: Mapping[str, Any]) -> str:
    """The UI's finer type: an asset manager or trust among companies, an ETF among securities."""
    if label == 'Company':
        return {'asset_manager': 'manager', 'trust': 'trust', 'private': 'private', 'subsidiary': 'private'}.get(str(props.get('kind') or ''), 'company')
    if label == 'Security':
        return str(props.get('security_type') or 'stock')
    return label.lower()


def labels_for_types(types: Sequence[str]) -> List[str]:
    """UI types back to entity labels, for filters."""
    out = set()
    for kind in types:
        out.add({'company': 'Company', 'manager': 'Company', 'trust': 'Company', 'private': 'Company', 'stock': 'Security', 'etf': 'Security',
                 'mutual_fund': 'Security', 'index': 'Security', 'crypto': 'Security', 'macro': 'Security'}.get(kind, kind.capitalize()))
    return sorted(label for label in out if label in NODES)
