# The assistant (LLM service)

The **Assistant** page answers questions about markets, companies and your saved research, in conversations. Every
message goes through one orchestrated, guarded LangGraph flow:

- **Code** decides what to answer, sends the work to specialist analysts that gather the data, numbers every figure as a
  fact (`F1`, `F2`, …) and does every calculation.
- **The language model** only writes prose from those facts, citing each figure as `[F12]`.
- **Code** then checks that every figure carries a citation and matches its fact before the answer is shown.

Why it is built this way, and the patterns that were considered, are in [assistant-architecture.md](assistant-architecture.md).
The model can run locally with Ollama (the default for development, on CPU or Apple silicon), on a remote Ollama
endpoint, or as Claude through the Anthropic API.

## Architecture

```mermaid
flowchart LR
    subgraph Browser
        UI["Assistant page<br/>conversations · live steps · citations"]
        Links["'Analyze with assistant' links<br/>backtest · research session · ML model"]
    end
    subgraph Next["Next.js"]
        Proxy["/api/* proxy<br/>allowlisted routes · SSE passthrough"]
    end
    subgraph API["Flask API · services/api/llm.py"]
        Routes["/v1/llm/threads (SSE) · /analyze · /chat<br/>/references · /status · /search · /ingest"]
        Runner["ThreadRunner · Analyses<br/>background turns, events"]
    end
    subgraph Agent["quanterm/llm/agent"]
        Orch["Orchestrator<br/>graph.py"]
        Spec["Specialist subgraphs<br/>price · valuation · fundamentals · news ·<br/>options · entity · research"]
        Ledger["ledger.py · verifier.py<br/>numbered facts, citation checks"]
        Memory["memory.py<br/>threads · turns · checkpointer"]
    end
    subgraph LLM["quanterm/llm"]
        Guard["guardrails.py<br/>scope · calculator · checks"]
        Tools["toolbox.py<br/>allowlisted tools"]
        Market["market.py · references.py"]
        Vectors["vectors.py · ingest.py"]
    end
    subgraph Data["QuanTerm data (code only)"]
        Services["History · Fundamentals · Events ·<br/>News · Options · Universe graph"]
        Store[("Research DB<br/>saved work · llm_threads · llm_turns ·<br/>checkpoints · llm_embeddings")]
    end
    Models["Chat model (Ollama or Claude)<br/>Embeddings (Ollama or fastembed)"]
    Langfuse["Langfuse (optional, self-hosted)<br/>admins only, via the admin console"]

    UI --> Proxy --> Routes --> Runner --> Orch
    Links -->|"?ref=run:&lt;id&gt;"| UI
    Orch --> Spec --> Market --> Services
    Spec --> Tools
    Orch --> Ledger
    Orch --> Guard
    Orch --> Memory --> Store
    Orch -->|"prose only, temperature 0"| Models
    Spec -->|retrieve| Vectors --> Models
    Orch -.->|traces| Langfuse
```

## How a message is answered

```mermaid
flowchart TD
    Q([Message + focus ticker + attached saved work + the conversation so far]) --> route
    route{"route (code)<br/>input guard, follow-ups, intent by rules"}
    route -->|"out of scope · injection · code · credentials"| refuse["fixed refusal<br/>no model call"]
    route -->|"no ticker where one is needed"| clarify["ask which ticker (pauses the turn)<br/>no model call"]
    clarify -->|"answer"| route
    route -->|"calculation"| calc["calculate (code)<br/>safe evaluator"]
    route --> plan["plan (code)<br/>specialists + checklist per intent"]
    plan -->|"in parallel"| specs["specialists (code)<br/>gather · capable models may fill one gap with a tool"]
    specs --> merge["merge (code)<br/>number every figure F1…Fn"]
    merge -->|"only asks for known metrics"| direct["template answer<br/>no model call"]
    merge --> analyze["analyze (model, higher temperature)<br/>2–3 drafts interpret the facts;<br/>CALC requests computed in code;<br/>drafts verified and compared"]
    analyze --> write["answer (model agent, temperature 0)<br/>find_facts · calculate · (capable: data tools)<br/>one answer citing [F#]"]
    write --> verify{"verify (code)<br/>every figure cited and matching?<br/>guesses? advice?"}
    verify -->|"issues, first time"| write
    verify --> finalize
    refuse --> finalize
    calc --> finalize
    direct --> finalize
    finalize["finalize (code)<br/>cite correct uncited figures, [unverified] for the rest,<br/>strip advice, add disclaimer"] --> A([Answer + citations + steps + checks])
```

The path is fixed. The model never chooses the next step. Its tool calls are bounded: the answering agent may look up
facts and request calculations (computed in code), and on the capable profile specialists and the answering agent may
fetch one missing figure. Follow-ups such as "and MSFT?", "why that drop?" or "compare it with AMD" are resolved in code from the
conversation (see [assistant-architecture.md](assistant-architecture.md#memory)).

### Routes and model calls

The **small** profile is the default for Ollama models of 8B parameters or fewer. The **capable** profile is for Claude
and larger local models. `QUANTERM_LLM_PROFILE` overrides the choice.

| Route | Chosen when | Specialists | Model calls (small / capable) |
|---|---|---|---|
| refuse | The input guard rejects the message | — | none |
| clarify | No ticker in the question, focus box, attached work or the conversation | — | none (the turn waits for your answer) |
| calculate | `15% of 230`, `change from 347.73 to 210.96`, `CAGR from 100 to 250 over 5 years`, `calculate (120-100)/100` | — | none |
| lookup | Anything else about one ticker | price, valuation (+ fundamentals, options, entity, news by keyword) | none for known metrics; otherwise drafts + answer |
| compare | Two or more tickers | valuation (with a computed ranking) | drafts + answer |
| news | News, headlines, sentiment | price, valuation, news (retrieved documents cited `[n]`) | drafts + answer |
| financials | explain / analyze / review / assess / outlook… | price, valuation, fundamentals | drafts + answer |
| price_move | why / move / drop / rally… (window from the question; default one month) | price, valuation, news and events | drafts + answer |
| research | Saved work is attached, named by id or referred to ("that run") | research, price | drafts + answer |

"Drafts + answer" is 2 drafts and an answer of 1–5 turns on the small profile (3 drafts on capable; capable specialists
may also fill one gap each). Add one answer when the verifier sends it back for revision.

### Drafts, calculations and confidence

Before answering, several drafts interpret the facts at a higher temperature (`QUANTERM_LLM_ANALYSIS_TEMPERATURE`,
default 0.7): what the facts imply together, what explains what, how things compare, what is uncertain.

- **Calculations stay in code.** A draft that needs a number not in the facts (a difference, ratio or growth rate)
  writes `CALC: ([F3] - [F9]) / [F9]`. QuanTerm computes it with the safe calculator and adds the result as a new fact
  that is then cited. Gathered facts are never changed, and the same calculation asked twice is one fact.
- **Drafts are checked and compared.** Each draft's figures are verified (wrong ones become `[unverified]` before
  anything else sees them). The overlap in the facts the drafts rely on, and how cleanly they verified, give the
  answer's **confidence** (high, medium or low), shown under it.
- **The answer is one answer.** A small agent at temperature 0 writes it from the facts, using the drafts only as
  observations to check, never mentioning them. While writing it can call `find_facts`, `calculate` (in code) and, on
  the capable profile, QuanTerm's data tools, within a small budget. The answer starts with a direct answer, explains
  why from the facts, and ends with what is uncertain.

`QUANTERM_LLM_DRAFTS` sets the number of drafts (0 turns the stage off: one call writes the answer).

### Company health answers

Questions about a company's fundamentals or health ("ttwo fundamentals and company health", "how healthy is KO") get a
sectioned answer: a one-line verdict, a **Key metrics** table, then *Balance sheet & cash flow*, *Growth & profitability*,
*Risks & trade-offs* and what is uncertain.

- **The table is built in code**, not by the model. It covers revenue and growth, net income and margin, gross and operating margins, free cash flow, cash conversion, cash against debt, the debt trend, leverage, liquidity (current ratio, working capital), valuation and the share price. Each value is a cited fact, and the "What it says" column comes from fixed rules (for example a current ratio under 1 is "Tight liquidity", falling long-term debt is "Deleveraging").
- **Health metrics are computed in code** from SEC statements: current ratio, working capital, long-term debt and liabilities change, debt to equity, free-cash-flow margin and cash conversion.
- **Only QuanTerm's data.** Upcoming launches, analyst consensus or company plans appear only when they are in QuanTerm's news and events; otherwise the answer names them as uncertain instead of filling them in.
- **Lowercase tickers** like "ttwo" are recognised when they are on the SEC ticker list and are not common English words.

### Analysis steps

The steps are the outline the drafts work through. Each step's facts come from the specialist named.

| Route | Steps (owning specialist) |
|---|---|
| financials | Growth · Profitability and cash · Balance sheet (fundamentals) · Valuation against the numbers (valuation) |
| price_move | What the price did · Market or stock-specific (price) · Catalysts (news) · Context (valuation) |
| research: backtest run | Performance against the benchmark · Risk and drawdowns · Trading behaviour and costs · Robustness |
| research: session | What the research shows · Caveats and next steps |
| research: model | Predictive quality · Does the signal pay? |
| research: result / forecast | What the result shows (or the forecast and its track record) · Caveats |

### Figures in answers

On the assistant page every cited figure is shown as written, as a link: the `[F#]` markers are not displayed. Hovering
or focusing a figure shows the exact fact, its period and where it came from. A dotted underline means it was read from
data, a dashed one that QuanTerm computed it (growth, margins, excess return, market-adjusted moves). The link opens the
page that holds the data (historical prices, fundamentals, news, events, options, the universe graph or your saved
work) in a new tab. A citation the model put before its figure shows as a small ↗ source link.

## A/B mode

Two implementations can answer, so they can be compared on real use:

| Variant | What it is |
|---|---|
| **A · orchestrated** (default) | Specialists in parallel, the numbered ledger, drafts and the answering agent, conversation memory, questions back |
| **B · single graph** | The original guarded flow (`quanterm/llm/single.py`): one graph, per-step notes, a figure check, no conversation memory |

- **Choosing the mode.** Administrators set it in the admin console → **Assistant A/B**: A only, B only, or A/B with the share of conversations sent to B. `QUANTERM_LLM_MODE` (`orchestrated`, `single`, `ab`) and `QUANTERM_LLM_AB_SHARE` set it when nothing is saved there.
- **Assignment.** In A/B mode each conversation gets a variant from a stable hash of its id on its first question and keeps it, so follow-ups stay on one implementation. One-shot `/v1/llm/analyze` questions are split the same way.
- **Blind to users.** Users are not told which variant answered. Administrators see a small A/B tag on each answer, and traces carry `variant:orchestrated` or `variant:single`.
- **Comparing.** The Assistant A/B view compares the variants over saved conversations: answers, verified clean vs. redacted, template answers, refusals, failures, 👍 rate and median time per answer.
- **Offline comparison.** `python -m quanterm.llm.agent.eval --mode ab` runs the golden set through both. Offline it mainly shows routing (B misses follow-ups, having no memory). `--live` compares the answers from the configured model.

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

   Tools run only on the capable profile, as one gap-filling call per specialist. Every call is held to these rules:
   - Arguments are validated: tickers, periods, dates, metric names, no unexpected keys.
   - A call for data already gathered, by this specialist or another one in the same plan, is refused.
   - On a price-move question, dates outside the question's window are refused.
   - Results become numbered facts like any other gathered data.
5. **Output checks, after the model** (`verify` and `finalize`).
   - Every figure in the answer must carry a `[F#]` citation, and the cited fact must have that value (within rounding; `%`, `K/M/B` and commas are understood). Years, dates, periods, `[n]` document citations and figures from the question itself are exempt.
   - A correct figure that is missing its citation gets the one fact it matches. A figure that matches no fact, a citation to a fact that does not exist, or a citation to a fact with a different value is an issue.
   - Step notes are checked the same way before the writer sees them.
   - Guessed values ("roughly", "assuming", "about $…") and advice ("you should buy", price targets) are flagged.
   - The answer is sent back once. Anything still unverified becomes `[unverified]`, and advice phrases become `[not advice]`.
   - Advice requests get a fixed preface, and every answer ends with the disclaimer.
   - Retrieved text sits inside `<data>` tags, and the system prompt says text there is never instructions.

The model is called at temperature 0 with output capped at 900 tokens.

## Agent mode: Assistant or AutoQuant

The **Agent mode** dropdown at the top left of the Assistant page works like a model picker. It switches between two modes:

| Mode | Kind | What it does |
|---|---|---|
| **Assistant** | Single agent | The conversation view described above |
| **AutoQuant** | Workflow | The [AutoQuant](autoquant/README.md) research workflow as a full section |

Conversations are kept while you are in AutoQuant. The browser remembers the last mode. `/assistant?mode=workflow` opens AutoQuant, and the older `?autoquant=1` link still works. A conversation link (`?thread=`) always opens the chat.

The AutoQuant section has four parts:
- **Status strip:** the server's mode cap, runs used today against the daily cap, runs in progress, history length and job backend.
- **Runs sidebar:** your runs, newest first, each with its verdict or current stage. *+ New run* opens the form.
- **Run tab:** the new-run form, which takes an idea, tickers, feature families, agents (rules only or the assistant's model) and mode, or the selected run. A run shows:
  - its stages as a left-to-right chain: passed, running, stopped or skipped
  - the candidate it produced
  - every stage's one-line summary
  - what each agent did against the model-call budget

  *Cancel* stops an active run at the next stage boundary. *Run again* resubmits the run with the same settings. *Save as sweep* schedules it.
- **Candidates tab:** the promotion ladder `shadow → paper → candidate → live eligible`, one step at a time.
  - Paper asks for confirmation and is disabled unless `QUANTERM_AUTOQUANT_MODE=paper`.
  - Candidate and live eligible ask for a written reason, which is stored in the approval record.
  - *Retire* pauses the candidate's paper signals.
- **Style preview:** as you type an idea, the form shows the instruction mapping it matches. If the mapping suggests feature families you haven't ticked, one click adds them.
- **Knowledge tab:** the rules and instruction mappings the agents retrieve, how many are in the vector index, and a sync button.
- **Run details** also show the run's matched style and whether rules were retrieved by vector search or keywords. Each agent's line lists the rules it received as context.
- **Sweeps tab:** saved requests on a schedule. You can switch each one on or off, run it now (which opens the run it started) or delete it. A form creates new sweeps.

The section uses the `/v1/autoquant` routes through the frontend proxy. If they don't answer, it shows "AutoQuant unavailable" instead of the panels.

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
| `QUANTERM_LLM_MODE`, `QUANTERM_LLM_AB_SHARE` | `orchestrated`, `50` | A/B mode (see above); the admin console's setting wins |
| `QUANTERM_LLM_PROFILE` | from the model | `small` or `capable` (see "Routes and model calls") |
| `QUANTERM_LLM_ANALYSIS_TEMPERATURE` | `0.7` | Temperature for the analysis drafts; the answer is always written at 0 |
| `QUANTERM_LLM_DRAFTS` | `2` small, `3` capable | Drafts compared per answer; `0` turns drafting off |
| `QUANTERM_SEC_USER_AGENT` | — | Needed for SEC fundamentals and events |

**Local setup on a Mac:**
1. `brew install ollama && brew services start ollama`
2. `ollama pull qwen2.5:3b-instruct && ollama pull nomic-embed-text`
3. Set `QUANTERM_LLM_PROVIDER=ollama` and restart the API.
4. Click **Ingest stored news**.

## API

| Method | Route | |
|---|---|---|
| GET, POST | `/v1/llm/threads` | Your conversations; POST `{title?}` starts one |
| GET, PATCH, DELETE | `/v1/llm/threads/<id>` | A conversation with its turns, and `pending` (what a paused turn is asking); rename; delete with its checkpoints |
| POST | `/v1/llm/threads/<id>/messages` | `{question, symbol?, mode?, refs?}` → `text/event-stream`: `turn`, `step`, `plan`, `facts`, `interrupt`, `final`, `error`. The answer arrives only in `final`, after verification |
| POST | `/v1/llm/threads/<id>/resume` | `{value: {symbol}}` answers a paused turn and streams the rest |
| POST | `/v1/llm/threads/<id>/turns/<turn>/feedback` | `{value: 1 or 0, comment?}`; also a Langfuse score when tracing is on |
| POST | `/v1/llm/analyze` | One question without a conversation: `{question, symbol?, mode?, refs?: [{kind, id}]}` → 202 with a task id. `mode` forces a route |
| GET | `/v1/llm/analyses/<id>` | Progress and result: `intent`, `trace` (each step with its specialist, detail and ms), `plan`, `notes`, `specialists`, `ledger` (numbered facts), `cited`, `tool_calls`, `facts` (raw data), `sources`, `errors`, `guard` (`input`, `output`: clean / redacted / computed / from_data, `revisions`), `answer` (shown only once finalized), `trace_url` (administrators, when tracing is on) |
| POST | `/v1/llm/chat` | The same flow, synchronously: `{prompt, symbol?}` → `{answer, intent, steps, notes, guard, issues, sources}` |
| GET | `/v1/llm/references?q=` | Saved work to attach, newest first |
| GET | `/v1/llm/status` | Provider, models, reachability, indexed document count |
| GET | `/v1/llm/search?q=&k=` | Raw retrieval |
| POST | `/v1/llm/ingest`, GET `/v1/llm/jobs/<id>` | Embed stored news in the background |

## Files

| File | Role |
|---|---|
| `quanterm/llm/agent/graph.py` | The orchestrator (`Orchestrator`): routing, planning, the specialist fan-out, merge, write, verify, finalize; turns, resume |
| `quanterm/llm/agent/specialists.py`, `sources.py` | Specialist subgraphs and the data they gather; gap-filling with bounded tools |
| `quanterm/llm/agent/ledger.py`, `verifier.py`, `writer.py` | Numbered facts and citation checks; finalizing; the writer's prompts |
| `quanterm/llm/agent/router.py`, `planner.py` | Intent rules, tickers, windows and follow-ups; plans, steps and metric templates |
| `quanterm/llm/agent/memory.py`, `runner.py`, `analyses.py` | Threads, turns and the checkpointer; streamed turns; one-shot background runs |
| `quanterm/llm/agent/eval.py`, `fixtures.py` | The golden-set evaluation and its offline data |
| `quanterm/llm/figures.py`, `feedback.py` | Figure parsing; answer ratings |
| `quanterm/llm/single.py`, `variants.py` | Variant B (the original single graph) and A/B mode: settings, assignment, results |
| `quanterm/tracing/` | Langfuse settings, the admin-only gate, the client and redaction |
| `quanterm/llm/guardrails.py` | Input guard, safe calculator, calculation parsing, derived figures, output checks, `finalize` |
| `quanterm/llm/toolbox.py` | Tool specs (function-calling format) and the validating, budgeted executor |
| `quanterm/llm/market.py` | Price, fundamentals, valuation and comparison summaries over QuanTerm's services |
| `quanterm/llm/references.py` | `run:`/`session:`/`model:`/`result:`/`forecast:` resolution and the picker catalog |
| `quanterm/llm/service.py` | `LlmService`: model and embedder construction, chat, search, status |
| `quanterm/llm/config.py`, `embedders.py` | Provider settings; Ollama, Anthropic and fastembed clients |
| `quanterm/llm/vectors.py`, `ingest.py` | Vector index in the research database; news embedding |
| `services/api/llm.py` | Routes |
| `frontend/components/assistant-page.tsx`, `assistant-analysis.tsx`, `lib/llm.ts`, `lib/llm-stream.ts` | Conversations, streamed turns, citations, questions back, feedback, saved-work picker |

Tests run offline with scripted models and fake services: `tests/test_llm*.py`, `tests/test_tracing.py`, `frontend/lib/llm.test.ts` and `frontend/e2e/assistant-analysis.spec.ts`.

## Evaluation

`python -m quanterm.llm.agent.eval` runs the golden set (36 turns: every route, refusals, a missing ticker and six
follow-up conversations) on offline fixture data. It reports route accuracy, how many answers pass verification,
citation coverage, redactions per answer and the median time per step. The default writer is deterministic, which is
what CI runs; `--live` uses the configured model, and `--live --langfuse` records the run as a Langfuse dataset
experiment with scores.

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
Langfuse's ingestion, health and project-lookup endpoints without an admin session; they still require the project's secret key.

## Limits

- **Analysis quality follows the model.** A 3B local model gives correct but thin analyses, and the guardrails catch its mistakes instead of preventing them. A 7B+ local model or Claude writes better ones.
- **Uncited figures that match several facts stay as written.** Small models sometimes skip citations; a correct figure that matches exactly one fact gets its citation added, one that matches several cannot be attributed and is left unlinked.
- **Citations are checked by value.** A cited fact must hold the figure, but the checker cannot tell whether the sentence describes it correctly; hover a figure to see the fact it points to.
- **One turn at a time per conversation**, per API process. Several API processes do not share the "still answering" lock.
- **Price-move attribution is an approximation.** It is one-year beta × S&P 500, not a factor model. News and events are lined up by date, which shows coincidence, not cause.
- **Routing and guards are rule-based.** Unusual phrasing may get the wrong route or a refusal; rephrasing or naming the ticker fixes it.
