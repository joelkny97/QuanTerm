# Universe

The universe holds every company, person, asset manager, fund and instrument QuanTerm knows
about, each under one id, along with the relationships between them. Open it from **Universe**
in the left rail, or with the `UNI AAPL` / `GRAPH AAPL` command.

The code:
- `quanterm/universe/`: ids and name matching (`ids.py`), SEC sources (`sources.py`) and the builder (`builder.py`)
- `quanterm/graph/store.py`: the graph database
- `services/api/universe.py`: the API

## One id per entity

Every entity has one **universe id (uid)**. Every dataset (fundamentals, filings, insiders,
13F, fund holdings, prices, news, events, options, books) attaches to that uid.

| uid | What it is |
|---|---|
| `cik:<n>` | Any SEC filer: a company, an insider (director, officer, 10% owner), an asset manager (13F filer) or a fund trust |
| `series:S…` | A fund portfolio (one series of a trust), e.g. Vanguard 500 Index Fund |
| `ticker:<SYM>` | A tradable instrument: a share class, ETF, mutual fund class, index or crypto pair |
| `industry:…`, `sector:…`, `article:…`, `social:…`, `event:…`, `options:…`, `book:…`, `strategy:…` | Derived nodes |

The SEC assigns CIKs to people and managers as well as to companies, so one node can play
several roles. Berkshire Hathaway, for example, is the issuer of BRK-A and BRK-B, a 13F
manager, and a 10% owner of Coca-Cola in Form 4 filings, all on `cik:1067983`.

Other identifiers are **aliases** that resolve to the uid. A search or an API call accepts any of them:

| Scheme | Source |
|---|---|
| `ticker` | SEC exchange listings and fund classes; BRK.B and BRK-B both resolve |
| `cik` | SEC |
| `cusip`, `isin`, `lei` | N-PORT fund holdings |
| `series`, `class` | SEC fund lists and N-PORT |
| `ein` | SEC company profiles |
| `name` | Normalized company names, including former names |

**CUSIP crosswalk.** 13F holdings carry CUSIPs and abbreviated names ("ALLY FINL INC"); N-PORT
holdings carry CUSIPs, ISINs, LEIs and clean names. The `funds` step runs first and learns
CUSIP → company from the funds' holdings. The first six CUSIP characters identify the issuer,
so one known security resolves that issuer's other share classes too.

Name matching is the fallback. It ignores corporate suffixes, share-class words and spacing,
and expands 13F abbreviations. A name truncated by 13F matches only when exactly one company
starts with it, and a name shared by two companies never matches.

## What is linked

| Edge | From → to | Weight / properties | Source |
|---|---|---|---|
| `ISSUED_BY` | ticker → company | | SEC exchange listings |
| `SHARE_CLASS_OF`, `SERIES_OF` | fund ticker → series → trust | | SEC fund lists, N-PORT |
| `IN_INDUSTRY`, `IN_SECTOR` | company → industry → sector | | SEC SIC code |
| `DIRECTOR_OF`, `OFFICER_OF`, `OWNS_10PCT`, `INSIDER_OF` | person or entity → company | shares held; title, 12-month open-market buys and sells | Forms 3/4/5, last 12 months |
| `HOLDS` | 13F manager → company | share of the 13F portfolio; value, shares, call and put value, CUSIPs, period | Latest 13F-HR |
| `FUND_HOLDS` | fund series → company | share of net assets; value, shares, CUSIPs, period (share classes summed) | Latest public N-PORT |
| `CORRELATED`, `COINTEGRATED`, `BETA_TO` | ticker ↔ ticker | ρ; p-value, hedge ratio, half-life; β to SPY | 1 year of prices |
| `MENTIONS`, `CO_MENTIONED` | article/social → ticker, ticker ↔ ticker | sentiment, post count, items mentioning both | Stored news and social, 30 days |
| `HAS_EVENT` | company → event | | Earnings and material 8-Ks, 1 year |
| `HAS_OPTIONS` | ticker → options | ATM IV 30d | Latest options-metrics capture |
| `BOOK_HOLDS`, `TRADES`, `READS` | book or strategy → ticker | weight | Paper books, armed strategies |

Company nodes also carry their SEC profile (state of incorporation, EIN, filer category,
address, website, former names) and the latest fiscal-year figures (revenue, net income,
operating income, EPS, cash flow, assets, liabilities, equity, cash, debt, shares).

Asset managers tracked by default:
- **Index and fund firms:** BlackRock, Vanguard, State Street, Fidelity, Geode, T. Rowe Price, both Capital Group entities, Wellington, Invesco, Schwab, Dimensional, UBS AM.
- **Banks and sovereign funds:** JPMorgan, Morgan Stanley, Goldman Sachs, Bank of America, Northern Trust, Norges Bank.
- **Other managers:** Berkshire, Bridgewater, Renaissance, Citadel, Two Sigma, Millennium, AQR, Pershing Square, ARK.

Add more with `QUANTERM_UNIVERSE_MANAGERS="cik,cik"`.

Funds tracked by default: Vanguard Total Stock Market, Vanguard 500, iShares Core S&P 500 and
Invesco QQQ. Any fund ticker in the universe (watchlist, holdings) is added.

## Building

`POST /v1/universe/build {"symbols": ["AAPL"], "steps": [...], "refresh": false}` runs as a
background job (the Celery `data` queue, or the local pool). Poll it with
`GET /v1/universe/jobs/<id>`. The page's **Build / refresh** button does the same.

- **Global steps:** `identity` (about 8,000 companies and 10,400 listed tickers), `funds` and
  `managers` cover the whole market. After their first run they are skipped for 7 days unless
  `refresh` is set.
- **Per-symbol steps:** `profiles`, `fundamentals`, `insiders`, `prices`, `news`, `events`,
  `options`, `portfolio` and `strategies` run for the given symbols plus the watchlist,
  holdings, armed strategies and co-mentions (up to 60).
- **Caching:** filings never change, so parsed Form 4s, 13Fs and N-PORTs are cached by
  accession number in the document cache. Repeat builds only fetch new filings.
- **Timing:** the first full build downloads every tracked manager's 13F, a few minutes in
  total. Insiders take about 10 seconds per company the first time, because of SEC rate limits.
- **Failures:** a step that fails is reported and the others still run. Without SEC access
  (`QUANTERM_SEC_USER_AGENT`), only the market and news steps work.

## Viewer

- **Search:** any ticker, company, person, fund or manager name, CIK, CUSIP, ISIN, LEI or
  fund series and class. Results show each entity's type and uid.
- **Header:** the entity's identifiers, links to its prices, fundamentals, events, news,
  options and SEC filings, and summary tiles. Companies show sector, revenue, insiders and
  holders; managers show 13F value and positions; funds show net assets and holdings.
- **Graph controls:**
  - Scroll, pinch or use + and − to zoom (around the cursor), and drag the background to pan.
  - **Fit** frames everything, **Center** brings the selected node to the middle, and **Labels** switches between auto, all and none.
  - **Re-layout** unpins every node and lays the graph out again, and **Full screen** fills the screen.
  - Keyboard: + and − zoom, 0 fits, and the arrow keys pan.
- **Working with nodes:**
  - Hover a node to highlight its links and see how it relates to its neighbours.
  - Click a node to select it, and drag a node to pin it in place.
  - Double-click a node (or use **Expand**) to load its links into the current picture.
  - The legend chips hide or show kinds of node: companies, people, managers and funds, instruments, industries, news.
- **Everything linked:** relationships grouped into Overview, People, Ownership, Structure,
  Market, News & events, and Books & strategies, strongest first. Any name opens that entity.

## Engines

| Engine | When | Configuration |
|---|---|---|
| Neo4j 5 (community) | Docker Compose, or whenever several processes share the graph | `QUANTERM_GRAPH_URL=bolt://neo4j:7687`, `QUANTERM_GRAPH_USER`, `QUANTERM_GRAPH_PASSWORD` |
| Kùzu (embedded) | Local development and tests, when no URL is set | `QUANTERM_GRAPH_PATH` (default `artifacts/graph.kuzu`) |

Both run the same Cypher:
- Nodes are `(:Node {id, type, label, props, updated_at})`.
- Edges are `-[:Rel {type, weight, props, step, updated_at}]->`.
- Aliases are `(:Alias {key, uid})`.

A graph built before universe ids (schema version 1) is cleared on open and rebuilt.

For Compose, set `NEO4J_PASSWORD` in `.env.docker.local`. The Neo4j Browser is at
http://127.0.0.1:7474. To run Neo4j alone:

```bash
docker run -d --name quanterm-neo4j -p 7474:7474 -p 7687:7687 -e NEO4J_AUTH=neo4j/<password> neo4j:5-community
export QUANTERM_GRAPH_URL=bolt://127.0.0.1:7687 QUANTERM_GRAPH_PASSWORD=<password>
```

## API

- `GET /v1/universe/resolve?q=037833100` returns `{uid: "cik:320193", node}`.
- `GET /v1/universe/search?q=&limit=` returns matching entities; an exact identifier match comes first.
- `GET /v1/universe/entity/<uid or identifier>` returns the node, all its identifiers and
  relationship groups (type × direction, with counts and the 60 strongest of each).
- `GET /v1/universe/graph/<uid or identifier>?depth=1..3&types=…&node_types=…&per_node=`
  returns an ego graph. At each node it keeps the strongest links of each type, plus the links
  among the included nodes.
- `GET /v1/universe/stats`, `GET /v1/universe/catalog`.
- `POST /v1/universe/build`, `GET /v1/universe/jobs/<id>`.
- `POST /v1/universe/query {"cypher": "...", "params": {}}` runs read-only Cypher, at most 500
  rows. On Neo4j it runs in a read transaction.

Example query: people who sit on more than one tracked board.

```cypher
MATCH (p:Node {type: 'person'})-[r:Rel]->(c:Node)
WHERE r.type = 'DIRECTOR_OF'
WITH p, collect(c.label) AS boards WHERE size(boards) > 1
RETURN p.label, boards
```

## Caveats

- **Correlation and co-mention** describe co-movement and attention, not cause.
- **Not point-in-time.** Ownership reflects the latest filings (13F up to 45 days after quarter
  end, N-PORT 60 days after), and price links use data available today. The universe is for
  exploration, not a source of point-in-time backtest inputs.
- **Coverage limits.** 13F covers US-listed equity positions of managers above $100M. N-PORT
  covers registered funds only. Insiders are those who filed in the last 12 months.
