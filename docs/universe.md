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

## Data model

The model is typed, and `quanterm/universe/schema.py` is its single source of truth. From it:
- the store creates its tables (Kùzu) or constraints (Neo4j);
- every write is validated, so an unknown property or a wrong type is rejected;
- `GET /v1/universe/schema` serves the model to the UI.

When the model changes, the store starts an empty graph and the next build fills it again,
because the graph is derived data.

### Entities

Every entity has a `uid`, a `name` and `updated_at`.

| Entity | uid | Key properties |
|---|---|---|
| Company | `cik:` (SEC filer), `org:` (outside the SEC lists), `sub:<parent>:` (Exhibit 21) | kind (operating, asset_manager, trust, private, subsidiary), legal name, CIK, LEI, EIN, SIC industry and sector, incorporation, country, HQ, website, filer category, fiscal year end, former names, tickers, latest fiscal-year fundamentals, 13F totals for managers |
| Fund | `series:` | series id, LEI, fund type (ETF or mutual), net assets, holdings count, report period, trust |
| Person | `cik:` (Form 4 filer), `person:<company>:` (named only in a proxy or 8-K) | filer name, age |
| Security | `ticker:` | symbol, exchange, type (stock, ETF, mutual fund, index, crypto), share class and series ids |
| Industry, Sector | `industry:`, `sector:` | SIC code |
| Document | `doc:<accession>[#part]` | form, filed, period, URL, issuer, section |
| Article, Social, Event, Options, Book, Strategy | `article:`, `social:`, `event:`, `options:`, `book:`, `strategy:` | news, social, event, options-metrics, book and strategy fields |

### Relationships

Every relationship carries:
- `rid`, a stable id: the same fact gets the same id on every rebuild;
- `weight`, `since`, `until` and `as_of`;
- `confidence`: high for structured filings, medium for rules applied to text;
- `sources`, the Document uids it was read from, and an `excerpt`;
- the build `step` that wrote it.

| Family | Relationship | From → to | Properties |
|---|---|---|---|
| Structure | `ISSUED_BY` | Security → Company or Fund | |
| | `SHARE_CLASS_OF`, `SERIES_OF` | Security → Fund → trust Company | class id |
| | `SUBSIDIARY_OF` | Company → parent Company | jurisdiction |
| | `IN_INDUSTRY`, `IN_SECTOR` | Company → Industry → Sector | |
| Board & management | `BOARD_MEMBER_OF` | Person → Company | role (chair, lead independent, director), independent, committees, since, until; shares held and 12-month trades |
| | `EXECUTIVE_OF` | Person → Company | title, CEO or CFO, since, until, total pay and year; shares and trades |
| | `OWNS_STAKE` | Person, Company or Fund → Company | 10% owner, shares |
| | `INSIDER_OF` | Person or Company → Company | other Section 16 insiders |
| Ownership | `HOLDS` | 13F manager → Company | value, shares, share of portfolio, calls, puts, CUSIPs, period |
| | `FUND_HOLDS` | Fund → Company | value, shares, share of net assets, CUSIPs, period |
| Supply chain | `SUPPLIES` | supplier → customer | role (supplier, foundry, contract manufacturer, licensor, distributor), customer's share of the supplier's revenue or receivables, single source, period |
| Competitors & partners | `COMPETES_WITH`, `PARTNER_OF` | Company ↔ Company | stored once, both directions |
| Market | `CORRELATED`, `COINTEGRATED`, `BETA_TO`, `HAS_OPTIONS` | Security ↔ Security, Security → Options | ρ; p-value, hedge ratio, half-life; β |
| News & events | `MENTIONS`, `CO_MENTIONED`, `HAS_EVENT` | Article or Social → Security, Security ↔ Security, Company → Event | sentiment, co-mention counts |
| Books & strategies | `BOOK_HOLDS`, `TRADES`, `READS` | Book or Strategy → Security | weight, option details |
| References | `FILED`, `DISCLOSES` | Company or Fund → Document → any entity it names | |

A supply chain is the `SUPPLIES` edges walked both ways:
- upstream, suppliers of suppliers, are tiers −1, −2…;
- downstream, customers of customers, are tiers +1, +2….

Listed counterparties found in one build are added to the next build's universe, so the chain
extends one tier per build.

## Sources

| Data | Filing | Confidence |
|---|---|---|
| Directors, officers, 10% owners, holdings, 12-month buys and sells | Forms 3/4/5 | high |
| Board roles, committees, tenure, age, independence; CEO name and total pay; named executive officers | DEF 14A proxy: "Director since" blocks or director tables, independence sentences, pay-versus-performance XBRL | high |
| Appointments, departures, role transitions with effective dates | 8-K Item 5.02 | high |
| Named major customers and their share of revenue or receivables | 10-K XBRL concentration-risk facts; anonymous members such as "Customer A" are counted, not linked | high |
| Subsidiaries and jurisdictions | 10-K Exhibit 21 | high |
| Suppliers, foundries, contract manufacturers, customers, competitors, partners | 10-K Items 1 and 1A sentences, matched to known organisations | medium |
| Institutional and fund holders | 13F-HR, N-PORT | high |

The leadership step merges the three people sources per person and company:
- Form 4 names (LAST FIRST) and proxy names (First Last) match on surname and first initial;
- the 8-K's latest change sets current titles and dates;
- anyone with an executive role is not an independent director.

The text rules record a relationship only when a phrase resolves to an organisation:
- an SEC-listed company, matched on a multi-word name or a corporate suffix;
- a well-known short form (TSMC, Foxconn, SK hynix…);
- an unknown name ending in a corporate suffix.

A sentence with customer cues ("sales to…", "customers") is never read as naming suppliers.

## Building

`POST /v1/universe/build {"symbols": ["AAPL"], "steps": [...], "refresh": false}` runs as a
background job (the Celery `data` queue, or the local pool). Poll it with
`GET /v1/universe/jobs/<id>`. The page's **Build / refresh** button does the same.

- **Global steps:** `identity` (about 8,000 companies and 10,400 listed tickers), `funds` and
  `managers` cover the whole market. After their first run they are skipped for 7 days unless
  `refresh` is set.
- **Per-company steps:** `profiles`, `fundamentals`, `leadership`, `annual`, `prices`, `news`,
  `events`, `options`, `portfolio` and `strategies` run for the given symbols plus the watchlist,
  holdings, armed strategies and co-mentions (up to 60).
- **Incremental:** a rebuild only runs each per-company step for symbols it hasn't built recently.
  SEC steps (profiles, fundamentals, leadership, annual, events) stay fresh for 7 days; prices,
  news and options for 1 day.
  - New symbols' price correlations and co-mentions are still computed against the symbols
    already in the graph, and only their own links are replaced.
  - A symbol whose step failed is retried on the next build.
  - **Refresh** ("Rebuild everything") ignores freshness. The page reports what a build did:
    "Built 1 symbol (KO) · 5 already up to date".
- **Caching:** filings never change, so parsed Form 4s, 10-Ks, proxies, 8-Ks, 13Fs and N-PORTs
  are cached by accession number (and parser version) in the document cache. Repeat builds only
  fetch new filings.
- **Timing:** the first full build downloads every tracked manager's 13F, a few minutes in
  total. Leadership and 10-K steps take about 10 seconds per company the first time, because of
  SEC rate limits. A live build of six companies plus the full listing took about 33 seconds.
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
- **Everything linked:** relationships grouped into Overview, Leadership, Supply chain, Ownership,
  Structure, Market, News & events, References, and Books & strategies, strongest first. Any name
  opens that entity.
  - **Leadership** has a board table (role, independence, committees, since, shares) and an
    executives table (title, since, pay, shares, 12-month sales and buys).
  - **Supply chain** draws a Sankey from upstream tiers through the company to downstream tiers,
    with competitors and partners below.
  - Every row shows its confidence and a **source** popover with the excerpt and the filings it
    came from.

## Engines

| Engine | When | Configuration |
|---|---|---|
| Neo4j 5 (community) | Docker Compose, or whenever several processes share the graph | `QUANTERM_GRAPH_URL=bolt://neo4j:7687`, `QUANTERM_GRAPH_USER`, `QUANTERM_GRAPH_PASSWORD` |
| Kùzu (embedded) | Local development and tests, when no URL is set | `QUANTERM_GRAPH_PATH` (default `artifacts/graph.kuzu`) |

Both run the same Cypher on the typed model:
- Entities use their label (`:Company`, `:Person`…). In Neo4j every entity also carries
  `:Entity`, so one unique index covers all uids.
- Relationships use their type (`:SUPPLIES`…).
- Aliases are `(:Alias {key, target})`.

Kùzu 0.11 returns wrong rows when a label-less pattern filtered by a list parameter runs more
than once on a connection. The store spells out labels for those queries, one table pair at a
time.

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
- `GET /v1/universe/supply-chain/<uid>?direction=up|down|both&depth=1..3` returns suppliers and
  customers by tier.
- `GET /v1/universe/relationship/<rid>` returns one relationship with both entities, its
  properties and the documents it cites.
- `GET /v1/universe/schema`, `GET /v1/universe/stats`, `GET /v1/universe/catalog`.
- `POST /v1/universe/build`, `GET /v1/universe/jobs/<id>`.
- `POST /v1/universe/query {"cypher": "...", "params": {}}` runs read-only Cypher, at most 500
  rows. On Neo4j it runs in a read transaction.

Example queries:

```cypher
// People on more than one tracked board
MATCH (p:Person)-[:BOARD_MEMBER_OF]->(c:Company)
WITH p, collect(c.name) AS boards WHERE size(boards) > 1
RETURN p.name, boards

// Second-tier suppliers of Apple and the filing behind each link
MATCH (s:Company)-[a:SUPPLIES]->(m:Company)-[b:SUPPLIES]->(c:Company {uid: 'cik:320193'})
RETURN s.name, m.name, a.sources, b.sources
```

## Caveats

- **Correlation and co-mention** describe co-movement and attention, not cause.
- **Not point-in-time.** Ownership reflects the latest filings (13F up to 45 days after quarter
  end, N-PORT 60 days after), and price links use data available today. The universe is for
  exploration, not a source of point-in-time backtest inputs.
- **Coverage limits.** 13F covers US-listed equity positions of managers above $100M. N-PORT
  covers registered funds only. Insiders are those who filed in the last 12 months.
- **Supply-chain gaps.** Rules applied to 10-K text find part of a supply chain, at medium
  confidence. Many companies keep their customers anonymous ("Customer A"). Foreign suppliers
  without SEC filings are `org:` companies with only a name.
- **Proxy layouts vary.** When the director layout isn't recognised, board roles fall back to
  Form 4 director flags, without committees.
