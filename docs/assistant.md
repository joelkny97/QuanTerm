# The assistant (LLM service)

The **Assistant** page answers questions about markets, companies and your saved research. Every message goes through one fixed, guarded LangGraph flow:

- **Code** decides what to answer, gathers the data and does every calculation.
- **The language model** only writes prose from that data, and can ask for more data through an allowlist of tools.
- **Code** then checks every figure in the answer before it is shown.

> **Being restructured.** The single flow below is moving to orchestrated specialist subgraphs with an evidence ledger,
> conversation memory, streaming and local Langfuse tracing. See [assistant-architecture.md](assistant-architecture.md) for the
> design and the migration plan.

The model can run locally with Ollama (the default for development, on CPU or Apple silicon), on a remote Ollama endpoint, or as Claude through the Anthropic API.

## Architecture

```mermaid
flowchart LR
    subgraph Browser
        UI["Assistant page<br/>components/assistant-page.tsx"]
        Links["'Analyze with assistant' links<br/>backtest · research session · ML model"]
    end
    subgraph Next["Next.js"]
        Proxy["/api/* proxy<br/>allowlisted routes · 180 s for v1/llm"]
    end
    subgraph API["Flask API · services/api/llm.py"]
        Routes["/v1/llm/analyze · analyses/&lt;id&gt;<br/>/chat · /references · /status · /search · /ingest"]
        Runner["Analyses<br/>background runs, live progress"]
    end
    subgraph LLM["quanterm/llm"]
        Service["LlmService<br/>service.py"]
        Graph["Analyst · LangGraph flow<br/>reasoning.py"]
        Guard["guardrails.py<br/>scope · calculator · checks"]
        Tools["toolbox.py<br/>allowlisted tools"]
        Market["market.py<br/>price & fundamentals summaries"]
        Refs["references.py<br/>run: session: model: result: forecast:"]
        Vectors["VectorIndex<br/>vectors.py"]
        Ingest["ingest.py"]
    end
    subgraph Data["QuanTerm data (code only)"]
        Hist["HistoryService<br/>Yahoo daily bars, cached"]
        Fund["FundamentalsService<br/>SEC XBRL statements"]
        Events["EventsService<br/>earnings, filings, splits"]
        News["NewsService<br/>news_items"]
        Opts["OptionsMetricsService"]
        GraphDB["Universe graph<br/>Kùzu / Neo4j"]
        Store[("Research DB<br/>runs · research_sessions · models<br/>research_results · llm_embeddings")]
    end
    subgraph Models["Model endpoints"]
        Chat["Chat model<br/>Ollama qwen2.5 · or Claude"]
        Embed["Embeddings<br/>Ollama nomic-embed-text · or fastembed (CPU)"]
    end

    UI --> Proxy --> Routes --> Runner --> Graph
    Links -->|"?ref=run:&lt;id&gt;"| UI
    Routes --> Service --> Graph
    Graph --> Guard
    Graph --> Market --> Hist & Fund
    Graph --> Tools --> Market
    Tools --> Events & News & Opts & GraphDB
    Graph --> Refs --> Store
    Graph -->|"prose only, temperature 0"| Chat
    Service --> Vectors --> Store
    Graph -->|retrieve| Vectors
    Ingest --> News
    Ingest --> Embed
    Vectors --> Embed
```

## How a message is answered

```mermaid
flowchart TD
    Q([Message + focus ticker + attached saved work]) --> route
    route{"route (code)<br/>input guard, then intent by rules"}
    route -->|"out of scope · injection · code · credentials"| refuse["fixed refusal<br/>no model call"]
    route -->|"no ticker where one is needed"| clarify["ask for a ticker<br/>no model call"]
    route -->|"calculation in words or symbols"| calc["calculate (code)<br/>safe evaluator, shows the expression"]
    route -->|"lookup · compare · news · financials · price move · research"| gather
    gather["gather (code)<br/>prices, valuation, statements, moves vs S&P 500,<br/>events, news, saved runs/sessions/models,<br/>derived growth · margins · FCF · excess return"] --> plan
    plan{"plan (code)<br/>fixed checklist per intent"}
    plan -->|"only asks for known metrics<br/>(P/E, net margin, market cap…)"| direct["template answer from the data<br/>no model call"]
    plan --> consult["consult (model + tools)<br/>may call ≤ 3 allowlisted tools to fill gaps"]
    consult -->|"analysis intents"| analyze["analyze step 1…n (model + tools)<br/>one note per step from that step's data,<br/>≤ 1 tool call per step"]
    consult -->|"lookup · compare · news"| synth
    analyze --> synth["synthesize (model)<br/>answer from notes + data"]
    synth --> verify{"verify (code)<br/>every figure in the data?<br/>guesses? advice?"}
    verify -->|"issues, first time"| revise["revise<br/>send back with the list"] --> synth
    verify -->|"clean, or already revised"| finalize
    refuse --> finalize
    clarify --> finalize
    calc --> finalize
    direct --> finalize
    finalize["finalize (code)<br/>replace unverified figures with [unverified],<br/>strip advice, cap length, add disclaimer"] --> A([Answer + steps + data + checks + sources])
```

The whole path is fixed. The model never picks the next node or a free-form tool, and the graph has no loops except the single revision. At most 4 tool calls run per message.

### Routes

| Route | Chosen when | Model calls |
|---|---|---|
| refuse | The input guard rejects the message (see below) | none |
| clarify | No ticker was given (in the question, as a focus ticker or from attached work) and the route needs one | none |
| calculate | The question is a calculation: `15% of 230`, `change from 347.73 to 210.96`, `CAGR from 100 to 250 over 5 years`, `calculate (120-100)/100` | none |
| lookup | Anything else about one ticker | none when it only asks for known metrics; otherwise consult + 1 |
| compare | Two or more tickers | consult + 1 |
| news | News, headlines, sentiment, "what's happening" | consult + 1 (retrieved documents are cited `[n]`) |
| financials | explain / analyze / review / assess / outlook… | consult + 4 steps + 1 |
| price_move | why / move / drop / rally / surge… (window from the question: dates, "last 3 weeks", YTD; default one month) | consult + 4 steps + 1 |
| research | A saved run, session, model, result or forecast is attached or named by id | consult + 2–6 steps + 1 |

### Analysis steps

| Route | Steps (each sees only its own data) |
|---|---|
| financials | Growth · Profitability and cash · Balance sheet · Valuation against the numbers |
| price_move | What the price did · Market or stock-specific · Catalysts · Context |
| research: backtest run | Performance against the benchmark · Risk and drawdowns · Trading behaviour and costs · Robustness |
| research: session | What the research shows · Caveats and next steps |
| research: model | Predictive quality · Does the signal pay? |
| research: result / forecast | What the result shows (or the forecast and its track record) · Caveats |

## Guardrails

Guardrails act at five points.

1. **Input guard, before any model call** (`guardrails.check_input`). These get a fixed refusal:
   - prompt injection: "ignore your instructions", system prompt requests, "act as", "you are now", jailbreaks;
   - credentials, shell commands and exploits;
   - requests to write code;
   - creative writing;
   - anything with no financial content and no ticker or attached work.
2. **Deterministic routing and data.** The route, the plan and every fact come from code. Derived figures are computed in code, never by the model: q/q and y/y growth, margins, free cash flow, net cash, strategy minus benchmark, return to drawdown, the market-explained share of a move, and the highest and lowest tickers in a comparison.
3. **No model arithmetic.**
   - Calculations go to `guardrails.calculate`, an AST allowlist: numbers, `+ - * / ** %`, parentheses, `cagr`, `pct_change`, `sqrt`, `log`, `exp`, `abs`, `round`, `min`, `max`. Answers show the expression.
   - Questions that only ask for known metrics are answered by a template from the data.
   - The model is told to quote figures exactly, and fractions reach it already written as percentages.
4. **Bounded tools** (`toolbox.py`). Only these tools can run:
   - `calculate`, `get_price_history`, `get_fundamentals`, `get_valuation`, `compare_stocks`;
   - `get_events`, `get_news`, `get_options_metrics`, `lookup_entity`.

   Every call is held to these rules:
   - Arguments are validated: tickers, periods, dates, metric names, no unexpected keys.
   - At most 4 calls per message.
   - A call for data already gathered is skipped.
   - On a price-move question, dates outside the question's window are refused.
   - Results become facts that the figure check can verify.
5. **Output checks, after the model** (`verify` and `finalize`).
   - Every figure in the answer must match the gathered facts within rounding. The model's own step notes don't count as evidence, and neither do years, dates, periods, `[n]` citations or labels like "1m".
   - Guessed values ("roughly", "assuming", "about $…") and advice ("you should buy", price targets) are flagged.
   - The answer is sent back once. Anything still unverified becomes `[unverified]`, and advice phrases become `[not advice]`.
   - Advice requests get a fixed preface, and every answer ends with the disclaimer.
   - Retrieved text sits inside `<data>` tags, and the system prompt says text there is never instructions.

The model is called at temperature 0 with output capped at 900 tokens.

## Referring to saved work

Every saved item has a 32-character id. Refer to it as `<kind>:<id>`; a bare id also works and is looked up in each store.

| Reference | What is summarized |
|---|---|
| `run:<id>` | A backtest run: strategy and costs, metrics against buy-and-hold, yearly returns against the benchmark, the worst drawdown with dates and recovery, best and worst months, fills, exposure, signal analysis and assumptions |
| `session:<id>` | A research session's setup. Rules and statistics sessions are also recomputed now from that setup |
| `model:<id>` | An ML model: cross-validation folds, feature importance, out-of-sample signal diagnostics, confusion matrix |
| `result:<id>` | A statistics, signal-evaluation, custom-strategy or portfolio-backtest result |
| `forecast:<id>` | A forecast: expected return, the final interval, and accuracy against the naive baseline |

Where to get an id:
- the **+ Saved work** picker in the assistant;
- pasting an id into the message;
- the **Analyze with assistant** links on the Backtest lab, a saved research session and an ML model's results, which open `/assistant?ref=run:<id>`.

## Retrieval and ingest

- **What gets indexed:** news and social items are stored in `news_items` whenever news is fetched. **Ingest stored news** embeds them with the configured embedding model into `llm_embeddings`. It skips items already embedded for that model.
- **Search:** cosine similarity in NumPy over vectors of the current model only, so switching models never mixes dimensions. The **news** and **lookup** routes add the top documents to the facts and cite them.

## Configuration

Set these in the repo-root `.env` (local development) or `.env.docker.local` (Docker).

| Variable | Default | |
|---|---|---|
| `QUANTERM_LLM_PROVIDER` | `anthropic` | `ollama` for a local or remote Ollama endpoint |
| `QUANTERM_LLM_MODEL` | `claude-opus-5-5` / `qwen2.5:3b-instruct` | Chat model. Larger local models (e.g. `qwen2.5:7b-instruct`) write better analyses; the guardrails are the same |
| `OLLAMA_BASE_URL` | `http://127.0.0.1:11434` | `http://host.docker.internal:11434` from Docker |
| `OLLAMA_API_KEY` | — | Bearer token for an authenticated proxy in front of a remote Ollama |
| `ANTHROPIC_API_KEY` | — | For the Claude provider |
| `QUANTERM_EMBED_PROVIDER` | `fastembed`, or `ollama` when the provider is Ollama | |
| `QUANTERM_EMBED_MODEL`, `QUANTERM_EMBED_DIM` | `BAAI/bge-small-en-v1.5` (384), or `nomic-embed-text` (768) | Re-run ingest after changing |
| `QUANTERM_SEC_USER_AGENT` | — | Needed for SEC fundamentals and events |

**Local setup on a Mac:**
1. `brew install ollama && brew services start ollama`
2. `ollama pull qwen2.5:3b-instruct && ollama pull nomic-embed-text`
3. Set `QUANTERM_LLM_PROVIDER=ollama` and restart the API.
4. Click **Ingest stored news**.

## API

| Method | Route | |
|---|---|---|
| POST | `/v1/llm/analyze` | `{question, symbol?, mode?, refs?: [{kind, id}]}` → 202 with a task id. `mode` forces a route |
| GET | `/v1/llm/analyses/<id>` | Progress and result: `intent`, `trace` (each node with detail and ms), `plan`, `notes`, `tool_calls`, `facts`, `sources`, `errors`, `guard` (`input`, `output`: clean / redacted / computed / from_data, `revisions`), `answer` (shown only once finalized) |
| POST | `/v1/llm/chat` | The same flow, synchronously: `{prompt, symbol?}` → `{answer, intent, steps, notes, guard, issues, sources}` |
| GET | `/v1/llm/references?q=` | Saved work to attach, newest first |
| GET | `/v1/llm/status` | Provider, models, reachability, indexed document count |
| GET | `/v1/llm/search?q=&k=` | Raw retrieval |
| POST | `/v1/llm/ingest`, GET `/v1/llm/jobs/<id>` | Embed stored news in the background |

## Files

| File | Role |
|---|---|
| `quanterm/llm/reasoning.py` | The LangGraph flow (`Analyst`), routing rules, gathering, plans, figure check, background runner (`Analyses`) |
| `quanterm/llm/guardrails.py` | Input guard, safe calculator, calculation parsing, derived figures, output checks, `finalize` |
| `quanterm/llm/toolbox.py` | Tool specs (function-calling format) and the validating, budgeted executor |
| `quanterm/llm/market.py` | Price, fundamentals, valuation and comparison summaries over QuanTerm's services |
| `quanterm/llm/references.py` | `run:`/`session:`/`model:`/`result:`/`forecast:` resolution and the picker catalog |
| `quanterm/llm/service.py` | `LlmService`: model and embedder construction, chat, search, status |
| `quanterm/llm/config.py`, `embedders.py` | Provider settings; Ollama, Anthropic and fastembed clients |
| `quanterm/llm/vectors.py`, `ingest.py` | Vector index in the research database; news embedding |
| `services/api/llm.py` | Routes |
| `frontend/components/assistant-page.tsx`, `assistant-analysis.tsx`, `lib/llm.ts` | Conversation, reply with steps and checks, saved-work picker |

Tests run offline with scripted models and fake services: `tests/test_llm*.py`, `frontend/lib/llm.test.ts` and `frontend/e2e/assistant-analysis.spec.ts`.

## Tracing with Langfuse

Assistant runs can be traced to a **self-hosted Langfuse**. Trace data never leaves your machine, and only administrators
can see it. The design is in [assistant-architecture.md](assistant-architecture.md#tracing-with-langfuse).

1. **Start the stack.** Fill the `LANGFUSE_*` values in `.env.docker.local` (see `docker/env.example`), then run
   `docker compose --profile tracing up -d`. Langfuse and its databases join only an internal network. The one published
   port is the tracing gate, `127.0.0.1:3100`.
2. **Turn tracing on.** As an administrator, open the admin console (`/admin`) → **Tracing → Settings**. Turn on
   "Trace assistant runs" and check the keys (Docker fills them from the first-run project keys). Use **Save and test
   connection**.
3. **Open Langfuse.** Use **Tracing → Open Langfuse** in the console. This gives the browser a single-use ticket for the
   gate, then Langfuse's own login appears. Opening `http://127.0.0.1:3100` directly sends you back to the console, which
   refuses anyone who is not an administrator.

**What a trace holds.**

- **Mapping.** One trace per answer, grouped into a session per conversation. The user is QuanTerm's opaque user id,
  never a name or email.
- **Tags:** `intent:<x>` and `profile:<small|capable>`.
- **Contents.** Every specialist, model call and tool call, the numbered facts and the verifier's findings.
- **Redaction.** Emails, API keys, bearer tokens, JWTs and `password=`/`secret=` values are masked before anything is sent.

**Links and feedback.**

- **Admins only.** In "How this was answered", administrators get an **Open trace ↗** link; it goes through the console
  too. Other roles never receive trace ids.
- **Everyone.** 👍/👎 on an answer is saved for the user. When tracing is on it is also sent to Langfuse as a
  `user_rating` score.

**Running the API outside Docker.** Point the console's host at the gate (`http://127.0.0.1:3100`). The gate passes
Langfuse's ingestion endpoints without an admin session; they still require the project's secret key.

## Limits

- **Analysis quality follows the model.** A 3B local model gives correct but thin analyses, and the guardrails catch its mistakes instead of preventing them. A 7B+ local model or Claude writes better ones.
- **Figure matching is numeric.** A figure can match a fact that has the same value but a different meaning. The steps and data shown with every answer let you check.
- **Price-move attribution is an approximation.** It is one-year beta × S&P 500, not a factor model. News and events are lined up by date, which shows coincidence, not cause.
- **Routing and guards are rule-based.** Unusual phrasing may get the wrong route or a refusal; rephrasing or naming the ticker fixes it.
