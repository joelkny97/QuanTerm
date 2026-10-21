"""Graph database behind the universe, with the typed model from ``quanterm.universe.schema``.

Entities are stored under their label (Company, Fund, Person, Security, Document…) keyed by
universe id (``uid``); relationships under their type (SUPPLIES, BOARD_MEMBER_OF, HOLDS…) with a
stable ``rid``, validity, confidence and the documents they were read from. ``Alias`` records map
every other identifier (ticker, CIK, CUSIP, ISIN, LEI, fund series and class, names) to a uid.

Two engines run the same Cypher, apart from how labels are read (``Dialect``):

- **Neo4j** when ``QUANTERM_GRAPH_URL`` is set (``bolt://neo4j:7687`` in Docker Compose, with
  ``QUANTERM_GRAPH_USER``/``QUANTERM_GRAPH_PASSWORD``). Every entity also carries the ``Entity``
  label so one unique index covers all uids.
- **Kùzu**, embedded, otherwise: files at ``QUANTERM_GRAPH_PATH`` (default ``artifacts/graph.kuzu``).
  Kùzu allows one writing process at a time, so each operation opens the database, does its
  work and closes it, retrying briefly while another process holds it.

The graph is derived data: when the model changes (``schema.fingerprint``) the store starts an
empty graph and the next build fills it again.
"""
from __future__ import annotations

import json
import os
import shutil
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, List, Mapping, Optional, Sequence, Set, Tuple

from quanterm.storage.research import _now
from quanterm.universe import schema

NODE_TYPES = tuple(schema.NODES)
EDGE_TYPES = tuple(schema.RELATIONS)
DEFAULT_PATH = Path(__file__).resolve().parents[2] / 'artifacts/graph.kuzu'
CHUNK = 5000
_LOCK = threading.Lock()


def node_id(kind: str, key: str) -> str:
    return f'{kind}:{key}'


def graph_path() -> str:
    return os.environ.get('QUANTERM_GRAPH_PATH', str(DEFAULT_PATH))


def _chunks(rows: List[Any], size: int = CHUNK) -> Iterator[List[Any]]:
    for start in range(0, len(rows), size):
        yield rows[start:start + size]


class Dialect:
    """The few places Kùzu and Neo4j Cypher differ."""

    def __init__(self, engine: str) -> None:
        self.neo4j = engine == 'neo4j'
        self.any = ':Entity' if self.neo4j else ''

    def node_label(self, var: str) -> str:
        return f"[l IN labels({var}) WHERE l <> 'Entity'][0]" if self.neo4j else f'label({var})'

    def rel_type(self, var: str) -> str:
        return f'type({var})' if self.neo4j else f'label({var})'

    def labels(self, label: str) -> str:
        return f'Entity:{label}' if self.neo4j else label


class _Session:
    """Runs Cypher and returns rows as lists, whichever engine is underneath."""

    def __init__(self, run) -> None:
        self.run = run

    def execute(self, query: str, params: Optional[Dict[str, Any]] = None) -> List[List[Any]]:
        return self.run(query, params or {})


def _plain(value: Any) -> Any:
    """A Kùzu dict or Neo4j node/relationship as a plain dict without engine bookkeeping."""
    if value is None:
        return None
    data = dict(value.items()) if hasattr(value, 'items') and not isinstance(value, dict) else dict(value)
    return {key: item for key, item in data.items() if not key.startswith('_')}


def _node(uid: str, label: str, data: Mapping[str, Any]) -> Dict[str, Any]:
    kinds = {**schema.NODE_COMMON, **schema.NODES[label].properties} if label in schema.NODES else {}
    props = {}
    for key, value in data.items():
        if key in ('uid', 'name', 'updated_at') or value is None or value == []:
            continue
        props[key] = json.loads(value) if kinds.get(key) == 'json' and isinstance(value, str) else value
    return {'id': uid, 'entity': label, 'type': schema.display_type(label, props), 'label': data.get('name') or uid.split(':', 1)[-1],
            'props': props, 'updated_at': data.get('updated_at')}


def _edge(src: str, kind: str, data: Mapping[str, Any], dst: str) -> Dict[str, Any]:
    props = {key: value for key, value in data.items() if key not in ('rid', 'weight', 'step', 'updated_at') and value is not None and value != []}
    rel = schema.RELATIONS.get(kind)
    return {'rid': data.get('rid'), 'src': src, 'dst': dst, 'type': kind, 'family': rel.family if rel else None, 'weight': data.get('weight'),
            'props': props, 'step': data.get('step'), 'updated_at': data.get('updated_at')}


class GraphStore:
    def __init__(self, path: Optional[str] = None, *, url: Optional[str] = None, wait_seconds: float = 10.0) -> None:
        self.url = url if url is not None else (None if path else os.environ.get('QUANTERM_GRAPH_URL') or None)
        self.engine = 'neo4j' if self.url else 'kuzu'
        self.dialect = Dialect(self.engine)
        self.path = None if self.url else str(path or graph_path())
        self.wait_seconds = wait_seconds
        self._driver = None
        if self.engine == 'kuzu':
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._prepare()

    # Engine plumbing --------------------------------------------------------------------------
    def _prepare(self) -> None:
        """Create the model's tables, starting an empty graph when the stored one was made with another model."""
        wanted = schema.fingerprint()
        with self._connect() as conn:
            try:
                found = conn.execute("MATCH (a:Alias {key: 'meta:schema'}) RETURN a.target")
                current = found[0][0] if found else None
            except Exception:  # an empty database, or one from before the typed model
                current = None
            if current == wanted:
                return
            empty = self.engine == 'kuzu' and not conn.execute('CALL show_tables() RETURN name')
            if self.engine == 'neo4j':
                conn.execute('MATCH (n) DETACH DELETE n')
        if self.engine == 'kuzu' and not empty:
            self._wipe_files()
        with self._connect() as conn:
            for statement in (schema.neo4j_ddl() if self.engine == 'neo4j' else schema.kuzu_ddl()):
                conn.execute(statement)
            conn.execute("MERGE (a:Alias {key: 'meta:schema'}) SET a.target = $fingerprint", {'fingerprint': wanted})

    def _wipe_files(self) -> None:
        target = Path(self.path)
        if target.is_dir():
            shutil.rmtree(target)
        for found in [target, *target.parent.glob(target.name + '.*')]:
            if found.is_file():
                found.unlink()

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

    def _find(self, conn: _Session, uids: Sequence[str], *, whole: bool = False) -> List[List[Any]]:
        """[uid, label(, node)] for each stored uid.

        Kùzu 0.11 returns wrong rows when a label-less ``MATCH (n) WHERE n.uid IN $ids`` runs more than once on a connection,
        so it is asked one entity table at a time; Neo4j uses the shared Entity index.
        """
        ids = list(dict.fromkeys(uids))
        if not ids:
            return []
        returns = ', n' if whole else ''
        if self.dialect.neo4j:
            return [row for batch in _chunks(ids) for row in conn.execute(
                f'MATCH (n:Entity) WHERE n.uid IN $ids RETURN n.uid, {self.dialect.node_label("n")}{returns}', {'ids': batch})]
        return [row for label in schema.NODES for batch in _chunks(ids) for row in conn.execute(
            f"MATCH (n:{label}) WHERE n.uid IN $ids RETURN n.uid, '{label}'{returns}", {'ids': batch})]

    def _labels_of(self, conn: _Session, uids: Sequence[str]) -> Dict[str, str]:
        return {row[0]: row[1] for row in self._find(conn, uids)}

    # Writes -----------------------------------------------------------------------------------
    def upsert_entities(self, label: str, rows: Iterable[Mapping[str, Any]]) -> int:
        """Create or update entities of one type. Only the fields a row sets are written, so a later step never erases an earlier one's.

        A uid already stored under another entity type keeps that type (the row is skipped).
        """
        merged: Dict[str, Dict[str, Any]] = {}
        for row in rows:
            clean = schema.validate_node(label, row)
            merged[clean['uid']] = {**merged.get(clean['uid'], {}), **clean}
        if not merged:
            return 0
        now = _now()
        written = 0
        with self._connect() as conn:
            existing = self._labels_of(conn, list(merged))
            groups: Dict[Tuple[str, ...], List[Dict[str, Any]]] = {}
            for uid, row in merged.items():
                if existing.get(uid, label) != label:
                    continue
                row = {**row, 'updated_at': now}
                if uid not in existing and 'name' not in row:
                    row['name'] = uid.split(':', 1)[-1]
                # Rows are grouped by the fields they set: Kùzu must never be sent a null list.
                groups.setdefault(tuple(sorted(row)), []).append(row)
            for keys, group in groups.items():
                assignments = ', '.join(f'n.{key} = row.{key}' for key in keys if key != 'uid')
                for batch in _chunks(group):
                    conn.execute(f'UNWIND $rows AS row MERGE (n:{self.dialect.labels(label)} {{uid: row.uid}}) SET {assignments}', {'rows': batch})
                written += len(group)
        return written

    def replace_relations(self, step: str, relations: Iterable[Mapping[str, Any]], *, scope: Optional[Set[str]] = None) -> Dict[str, int]:
        """Replace one build step's relationships (only those touching ``scope`` entities when given).

        Missing endpoints are created as bare entities of the type the relationship expects; a
        relationship whose endpoint is stored as a type it cannot connect is rejected and counted.
        """
        rows = {}
        for relation in relations:
            clean = schema.validate_relation({**relation, 'step': step})
            rows[clean['rid']] = clean
        now = _now()
        d = self.dialect
        report = {'written': 0, 'rejected': 0}
        with self._connect() as conn:
            if scope is None:
                conn.execute(f'MATCH (a{d.any})-[r]->(b{d.any}) WHERE r.step = $step DELETE r', {'step': step})
            else:
                for batch in _chunks(sorted(scope)):
                    self._relations(conn, 'r.step = $step AND (a.uid IN $ids OR b.uid IN $ids)', {'step': step, 'ids': batch}, delete=True)
            if not rows:
                return report
            labels = self._labels_of(conn, [uid for row in rows.values() for uid in (row['src'], row['dst'])])
            bare: Dict[str, Dict[str, str]] = {}
            for row in rows.values():
                sources, targets = schema.endpoint_labels(row['type'])
                for uid, allowed in ((row['src'], sources), (row['dst'], targets)):
                    if uid not in labels:
                        label = schema.default_label(uid, sorted(allowed))
                        if label:
                            labels[uid] = label
                            bare.setdefault(label, {})[uid] = uid.split(':', 1)[-1]
            for label, found in bare.items():
                for batch in _chunks([{'uid': uid, 'name': name, 'updated_at': now} for uid, name in found.items()]):
                    conn.execute(f'UNWIND $rows AS row MERGE (n:{d.labels(label)} {{uid: row.uid}}) SET n.name = row.name, n.updated_at = row.updated_at', {'rows': batch})
            groups: Dict[Tuple[str, str, str, Tuple[str, ...]], List[Dict[str, Any]]] = {}
            for row in rows.values():
                pair = (labels.get(row['src']), labels.get(row['dst']))
                if pair not in schema.RELATIONS[row['type']].pairs:
                    report['rejected'] += 1
                    continue
                values = {key: value for key, value in row.items() if key not in ('type', 'src', 'dst')}
                values['updated_at'] = now
                groups.setdefault((row['type'], *pair, tuple(sorted(values))), []).append({'src': row['src'], 'dst': row['dst'], **values})
            for (kind, source, target, keys), group in groups.items():
                assignments = ', '.join(f'{key}: row.{key}' for key in keys)
                for batch in _chunks(group):
                    conn.execute(f'MATCH ()-[r:{kind}]->() WHERE r.rid IN $rids DELETE r', {'rids': [item['rid'] for item in batch]})
                    conn.execute(f'UNWIND $rows AS row MATCH (a:{source} {{uid: row.src}}), (b:{target} {{uid: row.dst}}) CREATE (a)-[:{kind} {{{assignments}}}]->(b)',
                                 {'rows': batch})
                report['written'] += len(group)
        return report

    def add_aliases(self, aliases: Mapping[str, str]) -> int:
        """Point identifier keys (``ticker:AAPL``, ``cusip:037833100``…) at universe ids. A key moves when it is re-pointed."""
        rows = [{'key': key, 'target': uid} for key, uid in aliases.items() if key and uid and not key.startswith('meta:')]
        with self._connect() as conn:
            for batch in _chunks(rows):
                conn.execute('UNWIND $rows AS row MERGE (a:Alias {key: row.key}) SET a.target = row.target', {'rows': batch})
        return len(rows)

    def set_meta(self, key: str, value: str) -> None:
        with self._connect() as conn:
            conn.execute('MERGE (a:Alias {key: $key}) SET a.target = $value', {'key': f'meta:{key}', 'value': value})

    def set_metas(self, values: Mapping[str, str]) -> None:
        rows = [{'key': f'meta:{key}', 'target': value} for key, value in values.items()]
        with self._connect() as conn:
            for batch in _chunks(rows):
                conn.execute('UNWIND $rows AS row MERGE (a:Alias {key: row.key}) SET a.target = row.target', {'rows': batch})

    def get_meta(self, key: str) -> Optional[str]:
        with self._connect() as conn:
            rows = conn.execute('MATCH (a:Alias {key: $key}) RETURN a.target', {'key': f'meta:{key}'})
        return rows[0][0] if rows else None

    # Reads ------------------------------------------------------------------------------------
    def resolve(self, keys: Sequence[str]) -> Dict[str, str]:
        """Universe ids for identifier keys; a key that is itself a uid resolves to itself."""
        keys = list(dict.fromkeys(keys))
        if not keys:
            return {}
        with self._connect() as conn:
            found = {row[0]: row[1] for batch in _chunks(keys) for row in conn.execute('MATCH (a:Alias) WHERE a.key IN $keys RETURN a.key, a.target', {'keys': batch})}
            nodes = set(self._labels_of(conn, keys))
        return {key: key if key in nodes else found[key] for key in keys if key in nodes or (key in found and not key.startswith('meta:'))}

    def aliases_with_prefix(self, prefix: str) -> Dict[str, str]:
        with self._connect() as conn:
            return {row[0]: row[1] for row in conn.execute('MATCH (a:Alias) WHERE a.key STARTS WITH $prefix RETURN a.key, a.target', {'prefix': prefix})}

    def aliases_of(self, uid: str) -> List[str]:
        with self._connect() as conn:
            return sorted(row[0] for row in conn.execute('MATCH (a:Alias) WHERE a.target = $uid RETURN a.key', {'uid': uid}) if not row[0].startswith('meta:'))

    def node(self, uid: str) -> Optional[Dict[str, Any]]:
        return self.nodes([uid]).get(uid)

    def nodes(self, uids: Sequence[str]) -> Dict[str, Dict[str, Any]]:
        with self._connect() as conn:
            return {row[0]: _node(row[0], row[1], _plain(row[2])) for row in self._find(conn, uids, whole=True)}

    def _relations(self, conn: _Session, where: str, params: Dict[str, Any], types: Optional[Sequence[str]] = None, *, delete: bool = False) -> List[List[Any]]:
        """Run ``MATCH (a)-[r]->(b) WHERE <where>`` and return [src uid, type, r, dst uid] rows (or delete the matches).

        Kùzu 0.11 returns wrong rows for label-less patterns filtered by list parameters, so there, unless the filter is
        scalar and untyped, each relationship table pair is matched with its labels spelled out.
        """
        d = self.dialect
        tail = ' DELETE r' if delete else f' RETURN a.uid, {d.rel_type("r")}, r, b.uid'
        lists = any(isinstance(value, (list, tuple, set)) for value in params.values())
        if d.neo4j or (not types and not lists):
            typed = f' AND {d.rel_type("r")} IN $types' if types else ''
            return conn.execute(f'MATCH (a{d.any})-[r]->(b{d.any}) WHERE {where}{typed}{tail}', {**params, **({'types': list(types)} if types else {})})
        rows = []
        for kind in types or schema.RELATIONS:
            for source, target in schema.RELATIONS[kind].pairs:
                found = conn.execute(f'MATCH (a:{source})-[r:{kind}]->(b:{target}) WHERE {where}' + (' DELETE r' if delete else f" RETURN a.uid, '{kind}', r, b.uid"), params)
                rows += found or []
        return rows

    def _edges_of(self, conn: _Session, uid: str, types: Optional[Sequence[str]] = None) -> List[Dict[str, Any]]:
        rows = self._relations(conn, 'a.uid = $id', {'id': uid}, types) + self._relations(conn, 'b.uid = $id', {'id': uid}, types)
        return [_edge(row[0], row[1], _plain(row[2]), row[3]) for row in rows]

    def edges_of(self, uid: str, types: Optional[Sequence[str]] = None) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            return self._edges_of(conn, uid, types)

    def relation(self, rid: str) -> Optional[Dict[str, Any]]:
        """One relationship with its endpoints and the documents it cites."""
        d = self.dialect
        with self._connect() as conn:
            rows = conn.execute(f'MATCH (a{d.any})-[r]->(b{d.any}) WHERE r.rid = $rid RETURN a.uid, {d.rel_type("r")}, r, b.uid', {'rid': rid})
        if not rows:
            return None
        edge = _edge(rows[0][0], rows[0][1], _plain(rows[0][2]), rows[0][3])
        found = self.nodes([edge['src'], edge['dst'], *edge['props'].get('sources', [])])
        return {**edge, 'source_node': found.get(edge['src']), 'target_node': found.get(edge['dst']),
                'documents': [found[uid] for uid in edge['props'].get('sources', []) if uid in found]}

    def neighborhood(self, center: str, *, depth: int = 1, types: Optional[Sequence[str]] = None, node_types: Optional[Sequence[str]] = None,
                     per_node: int = 40, max_nodes: int = 250) -> Dict[str, Any]:
        """Breadth-first ego graph: at each node keep the ``per_node`` strongest edges of each type (by |weight|).

        ``node_types`` are entity labels (Company, Person…) or UI types (company, manager, etf…).
        """
        wanted = set(schema.labels_for_types(node_types)) | set(node_types) if node_types else None
        seen: Dict[str, int] = {center: 0}
        edges: Dict[str, Dict[str, Any]] = {}
        d = self.dialect
        with self._connect() as conn:
            frontier = [center]
            for hop in range(1, depth + 1):
                candidates: List[Tuple[str, Dict[str, Any]]] = []
                for current in frontier:
                    by_type: Dict[str, List[Dict[str, Any]]] = {}
                    for edge in self._edges_of(conn, current, types):
                        by_type.setdefault(edge['type'], []).append(edge)
                    for linked in by_type.values():
                        linked.sort(key=lambda edge: -abs(edge['weight'] if edge['weight'] is not None else 1.0))
                        candidates += [(current, edge) for edge in linked[:per_node]]
                kinds = self._labels_of(conn, [edge['dst'] if edge['src'] == current else edge['src'] for current, edge in candidates]) if wanted else {}
                following = []
                for current, edge in candidates:
                    other = edge['dst'] if edge['src'] == current else edge['src']
                    if other not in seen:
                        if wanted and kinds.get(other) not in wanted:
                            continue
                        if len(seen) >= max_nodes:
                            continue
                        seen[other] = hop
                        following.append(other)
                    edges[edge['rid']] = edge
                frontier = following
            ids = list(seen)
            # Edges among included nodes complete the picture (e.g. peers correlated with each other).
            for row in self._relations(conn, 'a.uid IN $ids AND b.uid IN $ids', {'ids': ids}, types):
                edge = _edge(row[0], row[1], _plain(row[2]), row[3])
                edges.setdefault(edge['rid'], edge)
        edges = {key: edge for key, edge in edges.items() if edge['src'] in seen and edge['dst'] in seen}
        nodes = self.nodes(ids)
        out = []
        for uid in ids:
            found = nodes.get(uid) or {'id': uid, 'entity': None, 'type': uid.split(':', 1)[0], 'label': uid.split(':', 1)[-1], 'props': {}, 'updated_at': None}
            out.append({**found, 'hop': seen[uid], 'degree': sum(1 for edge in edges.values() if uid in (edge['src'], edge['dst']))})
        return {'center': center, 'nodes': out, 'edges': list(edges.values())}

    def supply_chain(self, center: str, *, direction: str = 'both', depth: int = 2, per_node: int = 25) -> Dict[str, Any]:
        """Tiers of suppliers (upstream: tier −1, −2…) and customers (downstream: +1, +2…) along SUPPLIES edges."""
        if direction not in ('up', 'down', 'both'):
            raise ValueError('direction must be up, down or both')
        tiers: Dict[str, int] = {center: 0}
        edges: Dict[str, Dict[str, Any]] = {}
        with self._connect() as conn:
            for way, sign in (('up', -1), ('down', 1)):
                if direction not in (way, 'both'):
                    continue
                frontier = [center]
                for level in range(1, depth + 1):
                    following = []
                    for current in frontier:
                        linked = [edge for edge in self._edges_of(conn, current, ['SUPPLIES']) if (edge['dst'] if way == 'up' else edge['src']) == current]
                        linked.sort(key=lambda edge: -(edge['props'].get('revenue_share') or 0))
                        for edge in linked[:per_node]:
                            other = edge['src'] if way == 'up' else edge['dst']
                            if other in tiers and tiers[other] * sign <= 0 and other != center:
                                continue  # already on the other side of the chain
                            edges[edge['rid']] = edge
                            if other not in tiers:
                                tiers[other] = sign * level
                                following.append(other)
                    frontier = following
        nodes = self.nodes(list(tiers))
        return {'center': center, 'nodes': [{**(nodes.get(uid) or {'id': uid, 'label': uid, 'type': 'company', 'props': {}}), 'tier': tier} for uid, tier in tiers.items()],
                'edges': list(edges.values())}

    def query(self, cypher: str, params: Optional[Dict[str, Any]] = None, *, limit: int = 500) -> List[List[Any]]:
        """Read-only Cypher for exploration (writes are rejected)."""
        if any(word in cypher.upper() for word in ('CREATE', 'MERGE', 'DELETE', 'SET ', 'DROP', 'COPY', 'ALTER', 'LOAD', 'INSTALL', 'ATTACH', 'DETACH')):
            raise ValueError('only read queries are allowed')
        with self._connect(read_only=True) as conn:
            rows = conn.execute(cypher, params)[:limit]
        return [[_plain(value) if hasattr(value, 'items') else value for value in row] for row in rows]

    def stats(self) -> Dict[str, Any]:
        d = self.dialect
        with self._connect() as conn:
            nodes = {row[0]: row[1] for row in conn.execute(f'MATCH (n{d.any}) RETURN {d.node_label("n")}, count(*)')}
            edges = {row[0]: row[1] for row in conn.execute(f'MATCH (a{d.any})-[r]->(b{d.any}) RETURN {d.rel_type("r")}, count(*)')}
            aliases = conn.execute("MATCH (a:Alias) WHERE NOT a.key STARTS WITH 'meta:' RETURN count(*)")
            updated = conn.execute(f'MATCH (a{d.any})-[r]->(b{d.any}) RETURN max(r.updated_at)')
        return {'nodes': {k: v for k, v in nodes.items() if k != 'Alias'}, 'edges': edges, 'aliases': aliases[0][0] if aliases else 0,
                'updated_at': updated[0][0] if updated else None, 'engine': self.engine, 'location': self.url or self.path, 'schema': schema.fingerprint()}

    def search(self, text: str, limit: int = 20) -> List[Dict[str, Any]]:
        """Entities whose uid or name contains the text: exact names first, then prefixes, then shortest."""
        d = self.dialect
        with self._connect() as conn:
            rows = conn.execute(f'MATCH (n{d.any}) WHERE lower(n.uid) CONTAINS $q OR lower(n.name) CONTAINS $q RETURN n.uid, {d.node_label("n")}, n LIMIT $limit',
                                {'q': text.lower(), 'limit': limit * 10})
        found = [_node(row[0], row[1], _plain(row[2])) for row in rows if row[1] != 'Alias']
        q = text.lower()
        found.sort(key=lambda node: (node['label'].lower() != q, not node['label'].lower().startswith(q), node['entity'] in ('Article', 'Event', 'Social', 'Document'), len(node['label'])))
        return found[:limit]
