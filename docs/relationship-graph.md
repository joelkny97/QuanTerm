# Relationship graph

The code lives in `quanterm/graph/` (`store.py`, `builder.py`), with API routes in
`services/api/graph.py`. The UI is under **Data › Relationships** (`GRAPH KO`).

## Engines

The data is stored in a graph database, not in Postgres or SQLite. Both engines run the same Cypher:

| Engine | When | Configuration |
|---|---|---|
| Neo4j 5 (community) | Docker Compose, or whenever several processes share the graph | `QUANTERM_GRAPH_URL=bolt://neo4j:7687`, `QUANTERM_GRAPH_USER`, `QUANTERM_GRAPH_PASSWORD` |
| Kùzu (embedded) | local development and tests, when no URL is set | `QUANTERM_GRAPH_PATH` (default `artifacts/graph.kuzu`) |

To run Compose, set `NEO4J_PASSWORD` in `.env.docker.local`. The api, workers, beat and stream
services connect to the `neo4j` service. The Neo4j Browser is at http://127.0.0.1:7474, and
Bolt is on 127.0.0.1:7687. Kùzu allows one writing process at a time, so each operation opens
and closes the database and waits briefly if another process holds it.

To use Neo4j outside Docker:

```bash
docker run -d --name quanterm-neo4j -p 7474:7474 -p 7687:7687 -e NEO4J_AUTH=neo4j/<password> neo4j:5-community
export QUANTERM_GRAPH_URL=bolt://127.0.0.1:7687 QUANTERM_GRAPH_PASSWORD=<password>
```

## Model

Nodes have the label `Node` with `id` (`type:key`), `type`, `label`, `props` (JSON) and
`updated_at`. Edges have the label `Rel` with `type`, `weight`, `props` (JSON), `step` and
`updated_at`. Each build step replaces only its own edges. Node properties are merged, so a
later step never erases what an earlier one added.

| Edge | From → to | Weight | Built from |
|---|---|---|---|
| `IN_INDUSTRY`, `IN_SECTOR` | stock → industry → sector | 1 | SEC SIC code and description (sector = SIC division) |
| `CORRELATED` | instrument ↔ instrument | ρ of daily log returns, about 1 year, \|ρ\| ≥ 0.5 | price history |
| `COINTEGRATED` | instrument ↔ instrument | 1 − p (Engle–Granger p < 0.05, ρ ≥ 0.7); props: hedge ratio, spread half-life | price history |
| `BETA_TO` | instrument → SPY | β | price history |
| `MENTIONS` | article/social → stock | sentiment (articles), post count (social) | stored news and social items, 30 days |
| `CO_MENTIONED` | stock ↔ stock | items mentioning both (≥ 2) | stored news and social items, 30 days |
| `HAS_EVENT` | stock → event | 1 | earnings and material 8-Ks, 1 year (needs `QUANTERM_SEC_USER_AGENT`) |
| `HAS_OPTIONS` | stock → options | ATM IV 30d | latest options-metrics capture |
| `HOLDS` | book → instrument (an option links to its underlying) | share of book equity | paper books |
| `TRADES`, `READS` | strategy → instrument | target weight / 1 | armed strategies and their cross-instrument blocks |

## Building

`POST /v1/graph/build {"symbols": ["KO"], "steps": [...]}` runs as a background job (the
Celery `data` queue, or the local pool). Poll it with `GET /v1/graph/jobs/<id>`.

The universe is the given symbols, then the watchlist, holdings, armed strategies, each seed's
top co-mentioned tickers and the tracked news symbols, up to 60 in all. A step that fails (for
example, SEC without a contact) is reported as skipped, and the other steps still run.

## API

- `GET /v1/graph/<symbol>?depth=1..3&types=CORRELATED,...&node_types=...&per_node=` returns the ego graph.
  At each node it keeps the strongest links by |weight|, plus all links among the included nodes.
- `GET /v1/graph/node/<type:key>` returns the same for any node (an industry, an article, a book…).
- `GET /v1/graph/search?q=`, `GET /v1/graph/stats` and `GET /v1/graph/catalog`.
- `POST /v1/graph/query {"cypher": "...", "params": {}}` runs read-only Cypher, at most 500 rows.
  Writes are rejected, and on Neo4j the query runs in a read transaction.

Example: cointegrated pairs in an industry.

```cypher
MATCH (i:Node {id: 'industry:beverages'})<-[:Rel {type: 'IN_INDUSTRY'}]-(a:Node)-[r:Rel {type: 'COINTEGRATED'}]-(b:Node)
RETURN a.id, b.id, r.props
```

Correlation and co-mention describe co-movement and attention, not cause. Price links use
data available today, so they are for exploration and are not point-in-time inputs to
backtests.
