"""Relationship graph of instruments and everything related to them, in a graph database.

Nodes are ``type:key`` (``stock:AAPL``, ``industry:semiconductors-and-related-devices``,
``article:<id>``, ``event:<accession>``, ``book:<id>``, ``strategy:<id>``…) with a label and
JSON properties. Edges are typed (``IN_INDUSTRY``, ``CORRELATED``, ``COINTEGRATED``, ``BETA_TO``,
``MENTIONS``, ``CO_MENTIONED``, ``HAS_EVENT``, ``HAS_OPTIONS``, ``HOLDS``, ``TRADES``, ``READS``,
``OPTION_ON``) with a weight, properties and the build step that produced them, so one step can
be rebuilt without touching the others.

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
from typing import Any, Dict, Iterable, Iterator, List, Optional, Sequence, Set

from quanterm.storage.research import _now

NODE_TYPES = ('stock', 'etf', 'index', 'industry', 'sector', 'article', 'social', 'event', 'options', 'book', 'strategy', 'crypto', 'macro')
EDGE_TYPES = ('IN_INDUSTRY', 'IN_SECTOR', 'CORRELATED', 'COINTEGRATED', 'BETA_TO', 'MENTIONS', 'CO_MENTIONED', 'HAS_EVENT', 'HAS_OPTIONS',
              'HOLDS', 'TRADES', 'READS', 'OPTION_ON')
DEFAULT_PATH = Path(__file__).resolve().parents[2] / 'artifacts/graph.kuzu'
KUZU_SCHEMA = ('CREATE NODE TABLE IF NOT EXISTS Node(id STRING, type STRING, label STRING, props STRING, updated_at STRING, PRIMARY KEY(id))',
          'CREATE REL TABLE IF NOT EXISTS Rel(FROM Node TO Node, type STRING, weight DOUBLE, props STRING, step STRING, updated_at STRING)')
NEO4J_SCHEMA = ('CREATE CONSTRAINT quanterm_node_id IF NOT EXISTS FOR (n:Node) REQUIRE n.id IS UNIQUE',
                'CREATE INDEX quanterm_rel_step IF NOT EXISTS FOR ()-[r:Rel]-() ON (r.step)')
_LOCK = threading.Lock()


def node_id(kind: str, key: str) -> str:
    return f'{kind}:{key}'


def graph_path() -> str:
    return os.environ.get('QUANTERM_GRAPH_PATH', str(DEFAULT_PATH))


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
        """Create or update nodes, merging properties and keeping the label when none is given (a later step never erases what an earlier one added)."""
        merged: Dict[str, Dict[str, Any]] = {}
        for node in nodes:  # one row per id: Kùzu misapplies SET when a batch repeats a MERGE key
            before = merged.get(node['id'], {})
            merged[node['id']] = {**before, **node, 'label': node.get('label') or before.get('label'),
                                  'props': {**(before.get('props') or {}), **(node.get('props') or {})}}
        nodes = list(merged.values())
        if not nodes:
            return 0
        now = _now()
        with self._connect() as conn:
            existing = {row[0]: (row[1], json.loads(row[2] or '{}')) for row in self._rows(
                conn, 'MATCH (n:Node) WHERE n.id IN $ids RETURN n.id, n.label, n.props', {'ids': [node['id'] for node in nodes]})}
            rows = []
            for node in nodes:
                label, props = existing.get(node['id'], (None, {}))
                rows.append({'id': node['id'], 'type': node['type'], 'updated_at': now,
                             'label': node.get('label') or label or node['id'].split(':', 1)[-1],  # no label given: keep the one already there
                             'props': json.dumps({**props, **{k: v for k, v in (node.get('props') or {}).items() if v is not None}}, default=str)})
            conn.execute('UNWIND $rows AS row MERGE (n:Node {id: row.id}) SET n.type = row.type, n.label = row.label, n.props = row.props, n.updated_at = row.updated_at',
                         {'rows': rows})
        return len(rows)

    def replace_edges(self, step: str, edges: Iterable[Dict[str, Any]], *, scope: Optional[Set[str]] = None) -> int:
        """Replace one build step's edges (only those touching ``scope`` nodes when given). Missing endpoints become bare nodes."""
        edges = list({(edge['src'], edge['dst'], edge['type']): edge for edge in edges}.values())
        now = _now()
        with self._connect() as conn:
            if scope is None:
                conn.execute('MATCH (:Node)-[r:Rel]->(:Node) WHERE r.step = $step DELETE r', {'step': step})
            elif scope:
                conn.execute('MATCH (a:Node)-[r:Rel]->(b:Node) WHERE r.step = $step AND (a.id IN $ids OR b.id IN $ids) DELETE r', {'step': step, 'ids': sorted(scope)})
            if not edges:
                return 0
            endpoints = sorted({edge['src'] for edge in edges} | {edge['dst'] for edge in edges})
            known = {row[0] for row in self._rows(conn, 'MATCH (n:Node) WHERE n.id IN $ids RETURN n.id', {'ids': endpoints})}
            missing = [{'id': key, 'type': key.split(':', 1)[0], 'label': key.split(':', 1)[-1]} for key in endpoints if key not in known]
            if missing:
                conn.execute('UNWIND $rows AS row CREATE (n:Node {id: row.id, type: row.type, label: row.label, props: "{}", updated_at: $now})', {'rows': missing, 'now': now})
            # One edge per (src, dst, type): drop any older copy from another step first.
            keys = [{'src': edge['src'], 'dst': edge['dst'], 'type': edge['type']} for edge in edges]
            conn.execute('UNWIND $rows AS row MATCH (a:Node {id: row.src})-[r:Rel]->(b:Node {id: row.dst}) WHERE r.type = row.type DELETE r', {'rows': keys})
            rows = [{'src': edge['src'], 'dst': edge['dst'], 'type': edge['type'], 'weight': float(edge['weight']) if edge.get('weight') is not None else None,
                     'props': json.dumps(edge.get('props') or {}, default=str)} for edge in edges]
            conn.execute('UNWIND $rows AS row MATCH (a:Node {id: row.src}), (b:Node {id: row.dst}) '
                         'CREATE (a)-[:Rel {type: row.type, weight: row.weight, props: row.props, step: $step, updated_at: $now}]->(b)',
                         {'rows': rows, 'step': step, 'now': now})
        return len(rows)

    # Reads ------------------------------------------------------------------------------------
    def node(self, key: str) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            rows = self._rows(conn, 'MATCH (n:Node {id: $id}) RETURN n.id, n.type, n.label, n.props, n.updated_at', {'id': key})
        return _node(rows[0]) if rows else None

    def edges_of(self, key: str, types: Optional[Sequence[str]] = None) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            return self._edges_of(conn, key, types)

    def _edges_of(self, conn: Any, key: str, types: Optional[Sequence[str]] = None) -> List[Dict[str, Any]]:
        query = 'MATCH (a:Node)-[r:Rel]->(b:Node) WHERE (a.id = $id OR b.id = $id)' + (' AND r.type IN $types' if types else '') + \
                ' RETURN a.id, b.id, r.type, r.weight, r.props, r.step, r.updated_at'
        return [_edge(row) for row in self._rows(conn, query, {'id': key, **({'types': list(types)} if types else {})})]

    def neighborhood(self, center: str, *, depth: int = 1, types: Optional[Sequence[str]] = None, node_types: Optional[Sequence[str]] = None,
                     per_node: int = 40, max_nodes: int = 250) -> Dict[str, Any]:
        """Breadth-first ego graph: at each node keep the ``per_node`` strongest edges (by |weight|)."""
        seen: Dict[str, int] = {center: 0}
        edges: Dict[tuple, Dict[str, Any]] = {}
        with self._connect() as conn:
            frontier = [center]
            for hop in range(1, depth + 1):
                following = []
                for current in frontier:
                    linked = self._edges_of(conn, current, types)
                    linked.sort(key=lambda edge: -abs(edge['weight'] if edge['weight'] is not None else 1.0))
                    for edge in linked[:per_node]:
                        other = edge['dst'] if edge['src'] == current else edge['src']
                        if node_types and other.split(':', 1)[0] not in node_types:
                            continue
                        if other not in seen:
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
        for key, hop in seen.items():
            found = nodes.get(key) or {'id': key, 'type': key.split(':', 1)[0], 'label': key.split(':', 1)[-1], 'props': {}, 'updated_at': None}
            out.append({**found, 'hop': hop, 'degree': sum(1 for edge in edges.values() if key in (edge['src'], edge['dst']))})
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
            updated = self._rows(conn, 'MATCH ()-[r:Rel]->() RETURN max(r.updated_at)')
        return {'nodes': nodes, 'edges': edges, 'updated_at': updated[0][0] if updated else None, 'engine': self.engine, 'location': self.url or self.path}

    def search(self, text: str, limit: int = 20) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = self._rows(conn, 'MATCH (n:Node) WHERE lower(n.id) CONTAINS $q OR lower(n.label) CONTAINS $q RETURN n.id, n.type, n.label, n.props, n.updated_at LIMIT $limit',
                              {'q': text.lower(), 'limit': limit})
        return [_node(row) for row in rows]


def _node(row: Sequence[Any]) -> Dict[str, Any]:
    return {'id': row[0], 'type': row[1], 'label': row[2], 'props': json.loads(row[3] or '{}'), 'updated_at': row[4]}


def _edge(row: Sequence[Any]) -> Dict[str, Any]:
    return {'src': row[0], 'dst': row[1], 'type': row[2], 'weight': row[3], 'props': json.loads(row[4] or '{}'), 'step': row[5], 'updated_at': row[6]}
