"""Graph database behind the universe: entities, instruments and everything related to them.

Nodes carry a universe id (see ``quanterm.universe``: ``cik:320193``, ``series:S000002839``,
``ticker:AAPL``, ``industry:…``, ``article:…``…), a type, a label and JSON properties. Edges are
typed (``ISSUED_BY``, ``OFFICER_OF``, ``DIRECTOR_OF``, ``HOLDS``, ``CORRELATED``, ``MENTIONS``…) with
a weight, properties and the build step that produced them, so one step can be rebuilt without
touching the others. ``Alias`` records map every other identifier (ticker, CIK, CUSIP, ISIN, LEI,
fund series and class, names) to a node's universe id.

Two engines run the same Cypher:

- **Neo4j** when ``QUANTERM_GRAPH_URL`` is set (``bolt://neo4j:7687`` in Docker Compose, with
  ``QUANTERM_GRAPH_USER``/``QUANTERM_GRAPH_PASSWORD``). Use it whenever several processes
  (API, workers, stream) share the graph.
- **Kùzu**, embedded, otherwise: files at ``QUANTERM_GRAPH_PATH`` (default
  ``artifacts/graph.kuzu``). Kùzu allows one writing process at a time, so each operation opens
  the database, does its work and closes it, retrying briefly while another process holds it.
"""
from __future__ import annotations

import json
import os
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, List, Mapping, Optional, Sequence, Set

from quanterm.storage.research import _now

NODE_TYPES = ('company', 'person', 'manager', 'trust', 'fund', 'stock', 'etf', 'mutual_fund', 'index', 'crypto', 'macro', 'industry', 'sector',
              'article', 'social', 'event', 'options', 'book', 'strategy', 'entity')
EDGE_TYPES = ('ISSUED_BY', 'SHARE_CLASS_OF', 'SERIES_OF', 'IN_INDUSTRY', 'IN_SECTOR', 'DIRECTOR_OF', 'OFFICER_OF', 'OWNS_10PCT', 'INSIDER_OF',
              'HOLDS', 'FUND_HOLDS', 'CORRELATED', 'COINTEGRATED', 'BETA_TO', 'MENTIONS', 'CO_MENTIONED', 'HAS_EVENT', 'HAS_OPTIONS',
              'BOOK_HOLDS', 'TRADES', 'READS')
SCHEMA_VERSION = '2'
DEFAULT_PATH = Path(__file__).resolve().parents[2] / 'artifacts/graph.kuzu'
KUZU_SCHEMA = ('CREATE NODE TABLE IF NOT EXISTS Node(id STRING, type STRING, label STRING, props STRING, updated_at STRING, PRIMARY KEY(id))',
               'CREATE REL TABLE IF NOT EXISTS Rel(FROM Node TO Node, type STRING, weight DOUBLE, props STRING, step STRING, updated_at STRING)',
               'CREATE NODE TABLE IF NOT EXISTS Alias(key STRING, uid STRING, PRIMARY KEY(key))')
NEO4J_SCHEMA = ('CREATE CONSTRAINT quanterm_node_id IF NOT EXISTS FOR (n:Node) REQUIRE n.id IS UNIQUE',
                'CREATE CONSTRAINT quanterm_alias_key IF NOT EXISTS FOR (a:Alias) REQUIRE a.key IS UNIQUE',
                'CREATE INDEX quanterm_rel_step IF NOT EXISTS FOR ()-[r:Rel]-() ON (r.step)')
CHUNK = 5000
_LOCK = threading.Lock()


def node_id(kind: str, key: str) -> str:
    return f'{kind}:{key}'


def graph_path() -> str:
    return os.environ.get('QUANTERM_GRAPH_PATH', str(DEFAULT_PATH))


def _chunks(rows: List[Any], size: int = CHUNK) -> Iterator[List[Any]]:
    for start in range(0, len(rows), size):
        yield rows[start:start + size]


class _Session:
    """Runs Cypher and returns rows as lists, whichever engine is underneath."""

    def __init__(self, run) -> None:
        self.run = run

    def execute(self, query: str, params: Optional[Dict[str, Any]] = None) -> List[List[Any]]:
        return self.run(query, params or {})


class GraphStore:
    def __init__(self, path: Optional[str] = None, *, url: Optional[str] = None, wait_seconds: float = 10.0) -> None:
        self.url = url if url is not None else (None if path else os.environ.get('QUANTERM_GRAPH_URL') or None)
        self.engine = 'neo4j' if self.url else 'kuzu'
        self.path = None if self.url else str(path or graph_path())
        self.wait_seconds = wait_seconds
        self._driver = None
        if self.engine == 'kuzu':
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            for statement in (NEO4J_SCHEMA if self.engine == 'neo4j' else KUZU_SCHEMA):
                conn.execute(statement)
            version = conn.execute("MATCH (a:Alias {key: 'meta:schema'}) RETURN a.uid")
            if not version or version[0][0] != SCHEMA_VERSION:
                # Graphs from before universe ids (stock:AAPL…) are rebuilt rather than migrated.
                conn.execute('MATCH (n:Node) DETACH DELETE n')
                conn.execute('MATCH (a:Alias) DELETE a')
                conn.execute("CREATE (a:Alias {key: 'meta:schema', uid: $version})", {'version': SCHEMA_VERSION})

    @contextmanager
    def _connect(self, *, read_only: bool = False) -> Iterator[_Session]:
        if self.engine == 'neo4j':
            with self._neo4j().session() as session:
                if read_only:  # the server itself rejects writes in a read transaction
                    yield _Session(lambda query, params: session.execute_read(lambda tx: [list(record.values()) for record in tx.run(query, params)]))
                else:
                    yield _Session(lambda query, params: [list(record.values()) for record in session.run(query, params)])
            return
        import kuzu
        deadline = time.monotonic() + self.wait_seconds
        with _LOCK:  # one open handle per process at a time
            while True:
                try:
                    database = kuzu.Database(self.path)
                    break
                except RuntimeError as exc:
                    # Another process holds the write lock; wait for it rather than failing.
                    if 'lock' not in str(exc).lower() or time.monotonic() > deadline:
                        raise
                    time.sleep(0.2)
            connection = kuzu.Connection(database)

            def run(query: str, params: Dict[str, Any]) -> List[List[Any]]:
                result = connection.execute(query, params)
                rows = []
                while result.has_next():
                    rows.append(result.get_next())
                return rows
            try:
                yield _Session(run)
            finally:
                connection.close()
                database.close()

    def _neo4j(self):
        if self._driver is None:
            from neo4j import GraphDatabase
            auth = (os.environ.get('QUANTERM_GRAPH_USER', 'neo4j'), os.environ['QUANTERM_GRAPH_PASSWORD']) if os.environ.get('QUANTERM_GRAPH_PASSWORD') else None
            self._driver = GraphDatabase.driver(self.url, auth=auth)
        return self._driver

    def close(self) -> None:
        if self._driver is not None:
            self._driver.close()
            self._driver = None

    def _rows(self, conn: _Session, query: str, params: Optional[Dict[str, Any]] = None) -> List[List[Any]]:
        return conn.execute(query, params)

    # Writes -----------------------------------------------------------------------------------
    def upsert_nodes(self, nodes: Iterable[Dict[str, Any]]) -> int:
        """Create or update nodes, merging properties and keeping the label and type when none is given (a later step never erases what an earlier one added)."""
        merged: Dict[str, Dict[str, Any]] = {}
        for node in nodes:  # one row per id: Kùzu misapplies SET when a batch repeats a MERGE key
            before = merged.get(node['id'], {})
            merged[node['id']] = {**before, **node, 'label': node.get('label') or before.get('label'), 'type': node.get('type') or before.get('type'),
                                  'props': {**(before.get('props') or {}), **(node.get('props') or {})}}
        if not merged:
            return 0
        now = _now()
        with self._connect() as conn:
            for batch in _chunks(list(merged.values())):
                existing = {row[0]: (row[1], json.loads(row[2] or '{}'), row[3]) for row in self._rows(
                    conn, 'MATCH (n:Node) WHERE n.id IN $ids RETURN n.id, n.label, n.props, n.type', {'ids': [node['id'] for node in batch]})}
                rows = []
                for node in batch:
                    label, props, kind = existing.get(node['id'], (None, {}, None))
                    rows.append({'id': node['id'], 'type': node.get('type') or kind or node['id'].split(':', 1)[0], 'updated_at': now,
                                 'label': node.get('label') or label or node['id'].split(':', 1)[-1],  # no label given: keep the one already there
                                 'props': json.dumps({**props, **{k: v for k, v in (node.get('props') or {}).items() if v is not None}}, default=str)})
                conn.execute('UNWIND $rows AS row MERGE (n:Node {id: row.id}) SET n.type = row.type, n.label = row.label, n.props = row.props, n.updated_at = row.updated_at',
                             {'rows': rows})
        return len(merged)

    def replace_edges(self, step: str, edges: Iterable[Dict[str, Any]], *, scope: Optional[Set[str]] = None) -> int:
        """Replace one build step's edges (only those touching ``scope`` nodes when given). Missing endpoints become bare nodes."""
        edges = list({(edge['src'], edge['dst'], edge['type']): edge for edge in edges}.values())
        now = _now()
        with self._connect() as conn:
            if scope is None:
                conn.execute('MATCH (:Node)-[r:Rel]->(:Node) WHERE r.step = $step DELETE r', {'step': step})
            else:
                for batch in _chunks(sorted(scope)):
                    conn.execute('MATCH (a:Node)-[r:Rel]->(b:Node) WHERE r.step = $step AND (a.id IN $ids OR b.id IN $ids) DELETE r', {'step': step, 'ids': batch})
            if not edges:
                return 0
            endpoints = sorted({edge['src'] for edge in edges} | {edge['dst'] for edge in edges})
            known: Set[str] = set()
            for batch in _chunks(endpoints):
                known |= {row[0] for row in self._rows(conn, 'MATCH (n:Node) WHERE n.id IN $ids RETURN n.id', {'ids': batch})}
            missing = [{'id': key, 'type': key.split(':', 1)[0], 'label': key.split(':', 1)[-1]} for key in endpoints if key not in known]
            for batch in _chunks(missing):
                conn.execute('UNWIND $rows AS row CREATE (n:Node {id: row.id, type: row.type, label: row.label, props: "{}", updated_at: $now})', {'rows': batch, 'now': now})
            rows = [{'src': edge['src'], 'dst': edge['dst'], 'type': edge['type'], 'weight': float(edge['weight']) if edge.get('weight') is not None else None,
                     'props': json.dumps(edge.get('props') or {}, default=str)} for edge in edges]
            for batch in _chunks(rows):
                # One edge per (src, dst, type): drop any older copy from another step first.
                conn.execute('UNWIND $rows AS row MATCH (a:Node {id: row.src})-[r:Rel]->(b:Node {id: row.dst}) WHERE r.type = row.type DELETE r', {'rows': batch})
                conn.execute('UNWIND $rows AS row MATCH (a:Node {id: row.src}), (b:Node {id: row.dst}) '
                             'CREATE (a)-[:Rel {type: row.type, weight: row.weight, props: row.props, step: $step, updated_at: $now}]->(b)',
                             {'rows': batch, 'step': step, 'now': now})
        return len(rows)

    def add_aliases(self, aliases: Mapping[str, str]) -> int:
        """Point identifier keys (``ticker:AAPL``, ``cusip:037833100``…) at universe ids. A key moves when it is re-pointed."""
        rows = [{'key': key, 'uid': uid} for key, uid in aliases.items() if key and uid and not key.startswith('meta:')]
        with self._connect() as conn:
            for batch in _chunks(rows):
                conn.execute('UNWIND $rows AS row MERGE (a:Alias {key: row.key}) SET a.uid = row.uid', {'rows': batch})
        return len(rows)

    def set_meta(self, key: str, value: str) -> None:
        with self._connect() as conn:
            conn.execute('MERGE (a:Alias {key: $key}) SET a.uid = $value', {'key': f'meta:{key}', 'value': value})

    def get_meta(self, key: str) -> Optional[str]:
        with self._connect() as conn:
            rows = self._rows(conn, 'MATCH (a:Alias {key: $key}) RETURN a.uid', {'key': f'meta:{key}'})
        return rows[0][0] if rows else None

    # Reads ------------------------------------------------------------------------------------
    def resolve(self, keys: Sequence[str]) -> Dict[str, str]:
        """Universe ids for identifier keys; a key that is itself a node id resolves to itself."""
        keys = list(dict.fromkeys(keys))
        if not keys:
            return {}
        with self._connect() as conn:
            found = {row[0]: row[1] for batch in _chunks(keys) for row in self._rows(conn, 'MATCH (a:Alias) WHERE a.key IN $keys RETURN a.key, a.uid', {'keys': batch})}
            nodes = {row[0] for batch in _chunks(keys) for row in self._rows(conn, 'MATCH (n:Node) WHERE n.id IN $keys RETURN n.id', {'keys': batch})}
        return {key: key if key in nodes else found[key] for key in keys if key in nodes or key in found}

    def aliases_with_prefix(self, prefix: str) -> Dict[str, str]:
        with self._connect() as conn:
            return {row[0]: row[1] for row in self._rows(conn, 'MATCH (a:Alias) WHERE a.key STARTS WITH $prefix RETURN a.key, a.uid', {'prefix': prefix})}

    def aliases_of(self, uid: str) -> List[str]:
        with self._connect() as conn:
            return sorted(row[0] for row in self._rows(conn, 'MATCH (a:Alias) WHERE a.uid = $uid RETURN a.key', {'uid': uid}))

    def node(self, key: str) -> Optional[Dict[str, Any]]:
        found = self.nodes([key])
        return found.get(key)

    def nodes(self, keys: Sequence[str]) -> Dict[str, Dict[str, Any]]:
        with self._connect() as conn:
            return {row[0]: _node(row) for batch in _chunks(list(keys)) for row in self._rows(
                conn, 'MATCH (n:Node) WHERE n.id IN $ids RETURN n.id, n.type, n.label, n.props, n.updated_at', {'ids': batch})}

    def edges_of(self, key: str, types: Optional[Sequence[str]] = None) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            return self._edges_of(conn, key, types)

    def _edges_of(self, conn: Any, key: str, types: Optional[Sequence[str]] = None) -> List[Dict[str, Any]]:
        params = {'id': key, **({'types': list(types)} if types else {})}
        where = ' AND r.type IN $types' if types else ''
        # Two directed matches use the primary-key index on each side; an OR over both ends would scan.
        out = self._rows(conn, f'MATCH (a:Node {{id: $id}})-[r:Rel]->(b:Node) WHERE true{where} RETURN a.id, b.id, r.type, r.weight, r.props, r.step, r.updated_at', params)
        into = self._rows(conn, f'MATCH (a:Node)-[r:Rel]->(b:Node {{id: $id}}) WHERE true{where} RETURN a.id, b.id, r.type, r.weight, r.props, r.step, r.updated_at', params)
        return [_edge(row) for row in out + into]

    def neighborhood(self, center: str, *, depth: int = 1, types: Optional[Sequence[str]] = None, node_types: Optional[Sequence[str]] = None,
                     per_node: int = 40, max_nodes: int = 250) -> Dict[str, Any]:
        """Breadth-first ego graph: at each node keep the ``per_node`` strongest edges of each type (by |weight|)."""
        seen: Dict[str, int] = {center: 0}
        edges: Dict[tuple, Dict[str, Any]] = {}
        with self._connect() as conn:
            frontier = [center]
            for hop in range(1, depth + 1):
                candidates: List[tuple] = []
                for current in frontier:
                    by_type: Dict[str, List[Dict[str, Any]]] = {}
                    for edge in self._edges_of(conn, current, types):
                        by_type.setdefault(edge['type'], []).append(edge)
                    for linked in by_type.values():
                        linked.sort(key=lambda edge: -abs(edge['weight'] if edge['weight'] is not None else 1.0))
                        candidates += [(current, edge) for edge in linked[:per_node]]
                if node_types:  # ids do not carry types (cik:… is a company, person or manager), so look them up
                    new = list({edge['dst'] if edge['src'] == current else edge['src'] for current, edge in candidates} - set(seen))
                    kinds = {row[0]: row[1] for row in self._rows(conn, 'MATCH (n:Node) WHERE n.id IN $ids RETURN n.id, n.type', {'ids': new})}
                following = []
                for current, edge in candidates:
                    other = edge['dst'] if edge['src'] == current else edge['src']
                    if other not in seen:
                        if node_types and kinds.get(other, other.split(':', 1)[0]) not in node_types:
                            continue
                        if len(seen) >= max_nodes:
                            continue
                        seen[other] = hop
                        following.append(other)
                    edges[(edge['src'], edge['dst'], edge['type'])] = edge
                frontier = following
            ids = list(seen)
            # Edges among included nodes complete the picture (e.g. peers correlated with each other).
            query = 'MATCH (a:Node)-[r:Rel]->(b:Node) WHERE a.id IN $ids AND b.id IN $ids' + (' AND r.type IN $types' if types else '') + \
                    ' RETURN a.id, b.id, r.type, r.weight, r.props, r.step, r.updated_at'
            for row in self._rows(conn, query, {'ids': ids, **({'types': list(types)} if types else {})}):
                edges.setdefault((row[0], row[1], row[2]), _edge(row))
            nodes = {row[0]: _node(row) for row in self._rows(conn, 'MATCH (n:Node) WHERE n.id IN $ids RETURN n.id, n.type, n.label, n.props, n.updated_at', {'ids': ids})}
        out = []
        for key in ids:
            found = nodes.get(key) or {'id': key, 'type': key.split(':', 1)[0], 'label': key.split(':', 1)[-1], 'props': {}, 'updated_at': None}
            out.append({**found, 'hop': seen[key], 'degree': sum(1 for edge in edges.values() if key in (edge['src'], edge['dst']))})
        return {'center': center, 'nodes': out, 'edges': list(edges.values())}

    def query(self, cypher: str, params: Optional[Dict[str, Any]] = None, *, limit: int = 500) -> List[List[Any]]:
        """Read-only Cypher for exploration (writes are rejected)."""
        if any(word in cypher.upper() for word in ('CREATE', 'MERGE', 'DELETE', 'SET ', 'DROP', 'COPY', 'ALTER', 'LOAD', 'INSTALL', 'ATTACH')):
            raise ValueError('only read queries are allowed')
        with self._connect(read_only=True) as conn:
            return self._rows(conn, cypher, params)[:limit]

    def stats(self) -> Dict[str, Any]:
        with self._connect() as conn:
            nodes = {row[0]: row[1] for row in self._rows(conn, 'MATCH (n:Node) RETURN n.type, count(*)')}
            edges = {row[0]: row[1] for row in self._rows(conn, 'MATCH ()-[r:Rel]->() RETURN r.type, count(*)')}
            aliases = self._rows(conn, 'MATCH (a:Alias) RETURN count(*)')
            updated = self._rows(conn, 'MATCH ()-[r:Rel]->() RETURN max(r.updated_at)')
        return {'nodes': nodes, 'edges': edges, 'aliases': max(0, (aliases[0][0] if aliases else 0) - 1), 'updated_at': updated[0][0] if updated else None,
                'engine': self.engine, 'location': self.url or self.path}

    def search(self, text: str, limit: int = 20) -> List[Dict[str, Any]]:
        """Nodes whose id or label contains the text, exact label matches first, then the most connected."""
        with self._connect() as conn:
            rows = self._rows(conn, 'MATCH (n:Node) WHERE lower(n.id) CONTAINS $q OR lower(n.label) CONTAINS $q '
                                    'RETURN n.id, n.type, n.label, n.props, n.updated_at LIMIT $limit', {'q': text.lower(), 'limit': limit * 10})
        found = [_node(row) for row in rows]
        q = text.lower()
        found.sort(key=lambda node: (node['label'].lower() != q, not node['label'].lower().startswith(q), node['type'] in ('article', 'event', 'social'), len(node['label'])))
        return found[:limit]


def _node(row: Sequence[Any]) -> Dict[str, Any]:
    return {'id': row[0], 'type': row[1], 'label': row[2], 'props': json.loads(row[3] or '{}'), 'updated_at': row[4]}


def _edge(row: Sequence[Any]) -> Dict[str, Any]:
    return {'src': row[0], 'dst': row[1], 'type': row[2], 'weight': row[3], 'props': json.loads(row[4] or '{}'), 'step': row[5], 'updated_at': row[6]}
