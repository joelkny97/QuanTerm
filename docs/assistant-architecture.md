# Assistant architecture: orchestrated specialists

This document records which agent architecture the assistant uses and why. It also describes the target design and how
we migrate from the single graph described in [assistant.md](assistant.md). It is written for developers changing the
LLM service.

## Requirements

The assistant is a financial research analyst over QuanTerm's own data. Its requirements set the architecture:

| Requirement | Consequence |
|---|---|
| **Exact numbers.** Every figure must come from data or the calculator, never from the model. | The model writes prose only. Figures are cited and checked in code. |
| **Auditable.** A reader must be able to see how an answer was reached. | The path is deterministic and every step, fact and check is recorded and traced. |
| **Runs on small local models** (Ollama, qwen2.5:3b class). | The model is never asked to route, plan or hand off. Its context per call is narrow. |
| **Stays on the question.** Financial research only. | Input guards run before any model call; tools are allowlisted and bounded. |
| **Follow-ups work.** "And MSFT?", "why that drop?" | Conversation memory per thread, resolved in code. |
| **Missing input is asked for, not guessed.** | Human-in-the-loop interrupts. |

## Patterns considered

The terms follow LangGraph's documentation and Anthropic's "Building effective agents".

| Pattern | What it is | Determinism | Auditability | Small-model fit | Latency | Verdict |
|---|---|---|---|---|---|---|
| Prompt chaining | Fixed sequence of model calls | high | high | good | medium | Used inside specialists (gather → findings) |
| Routing | Classify, then send to a specialised path | high when done in code | high | good (code) / poor (model) | low | **Used, in code** |
| Parallelization (map-reduce) | Independent sub-tasks run at once and are merged | high | high | good | lowers latency | **Used** (`Send` fan-out) |
| Orchestrator-workers | A coordinator splits work across workers | high when the coordinator is code | high | good | medium | **Used** (code orchestrator) |
| Plan-and-execute | Make a plan, then run its steps | high with typed plan templates | high | good with templates | medium | **Used, plans from code templates** |
| Evaluator-optimizer | A checker sends work back for revision | high when the checker is code | high | good | +1 call when revising | **Used** (citation verifier, ≤1 revision) |
| ReAct agent | Model loops: think, call a tool, observe | low | medium | poor (3B models loop or stop early) | variable | Only as a bounded gap-fill step on capable models |
| LLM supervisor | A model routes between agents and decides when done | low | medium | poor | high | **Rejected** |
| Swarm / handoffs | Agents pass control to each other | low | low | poor | high | **Rejected** |
| Hierarchical teams | Supervisors of supervisors | low | low | poor | high | **Rejected** |
| Debate (bull vs bear) | Agents argue opposing cases | medium | medium | weak | high | Not now; drifts toward advice |

**Decision: orchestrated specialists.** A deterministic orchestrator written in code routes the question, makes a
typed plan and fans out to specialist subgraphs in parallel. It then merges their evidence, has the model write a
cited answer, and verifies it in code. The "multi-agent" part is the specialists: each is its own compiled subgraph with
its own state, data, tools and prompt. None of them decides what runs next.

Model-led routing and handoffs were rejected for three reasons. They make the path depend on the model, which a 3B
model gets wrong often. They make answers impossible to reproduce. And they conflict with the guardrail that the model
never picks the path or computes a number.

## Target graph

```mermaid
flowchart TD
  start([message]) --> route[route<br/>guards · intent · follow-up from memory]
  route -->|refuse| finalize
  route -->|calculate| calc[calculate<br/>safe evaluator] --> finalize
  route -->|no ticker| clarify[clarify<br/>interrupt: ask for a ticker]
  clarify -->|resume| route
  route --> plan[plan<br/>typed template per intent]
  plan -->|direct metric answer| finalize
  plan -->|Send| price & fundamentals & valuation & news & research & entity & options
  price & fundamentals & valuation & news & research & entity & options --> merge[merge ledger<br/>reducer, fact ids]
  merge --> write[write<br/>model, cites F#]
  write --> verify[verify<br/>code: every figure cited and matching]
  verify -->|issues, first time| write
  verify --> finalize[finalize<br/>replace unverified, disclaimer]
  finalize --> done([answer])
```

Only `write` and the specialists' optional `findings` and `gap_fill` steps call the model. Everything else is code.

### A specialist subgraph

```mermaid
flowchart LR
  in([assignment: symbols, window, checklist]) --> gather[gather<br/>deterministic data calls]
  gather --> gap{capable profile<br/>and gaps?}
  gap -->|yes| fill[gap_fill<br/>≤1 allowlisted tool call]
  gap -->|no| findings
  fill --> findings[findings<br/>template, or short cited note]
  findings --> out([facts + findings])
```

| Specialist | Owns | Reuses |
|---|---|---|
| price | returns, ranges, volatility, largest moves vs the benchmark | `market.price_summary`, `price_moves` |
| fundamentals | statements and derived growth, margins, free cash flow | `market.fundamentals_table`, `guardrails.derive_fundamentals` |
| valuation | ratios and peer comparison, rankings | `market.valuation`, `market.compare`, `_ranking` |
| news | news summary, headlines on large-move days, retrieval | `_news`, `_news_summary`, the vector index |
| research | saved runs, sessions, models, forecasts by id | `references.resolve`, `guardrails.derive_run` |
| entity | board, executives, ownership, supply chain | `_entity` (the universe graph) |
| options | implied volatility, skew, put/call | `_options` |
| events | earnings dates, filings, dividends, splits | `_events` |

## State and the evidence ledger

Every gathered figure becomes a **fact** with a short id:

```text
Fact { id: "F12", key: "valuation.pe_ttm", label: "AAPL P/E (TTM)", value: 34.2, unit: "x",
       period: "2026-10-24", specialist: "valuation", source: { tool: "get_valuation", args: { symbol: "AAPL" } } }
```

- **Building the ledger.** Specialists return facts. A reducer merges them, removes duplicates by key and period, and
  assigns ids in order.
- **What the writer sees.** A numbered list, for example `[F12] AAPL P/E (TTM, 2026-10-24): 34.2x`. Copying a value next
  to its id is easy even for small models.
- **The citation rule.** Every figure in the answer must be followed by its citation, `34.2x [F12]`.
- **What the verifier checks.** Every number has a nearby citation. The citation exists. The number matches that fact
  within formatting tolerance (rounding, %, K/M/B, commas).
  - Uncited figures and unknown ids are flagged. The answer gets one revision, then `finalize` replaces anything still
    unverified.
  - Numbers that appear in the question count as given.
- **What the reader sees.** Citations become chips in the UI. Hovering one shows the fact's value, period and source.

The orchestrator state holds: question, thread context, intent, symbols, window, refs, plan, `ledger` (reducer),
`findings` (reducer), `errors`, `answer`, `issues`, `revisions`, `guard`, `trace` (reducer) and `turn_id`. Specialist
states hold only their assignment and output.

## Analysis drafts and the answering agent

Reciting facts is not analysis, and a single temperature-0 call on a small model tends to list facts. So the model gets
two jobs with different settings:

1. **Interpret (higher temperature, several drafts).** Self-consistency: two or three drafts read the same facts and
   say what they imply. Numbers they need are requested as `CALC:` lines and computed in code as new facts. Each draft is
   verified, and the drafts are compared: points several drafts reach from the same facts are more trustworthy. The
   comparison gives the answer a confidence level.
2. **Answer (temperature 0, a small agent).** A bounded tool-calling loop writes one answer from the facts, using the
   drafts as observations to check. Its tools are `find_facts`, `calculate` (in code) and, on capable models, the data
   tools. Its output is verified like any answer.

The source facts are never changed: every derived number is a new, cited fact with its expression and inputs.

## Model profiles

| Profile | Chosen when | Model calls per answer |
|---|---|---|
| `small` | Ollama models of 8B parameters or fewer (the default) | One `write` call, plus one revision if needed. Findings come from templates; no model tool calls. |
| `capable` | Claude, or larger Ollama models | Per-specialist `findings` notes, plus up to 4 bounded `gap_fill` tool calls, then `write` |

The profile comes from the configured provider and model. `QUANTERM_LLM_PROFILE` overrides it.

## Memory

- **Storage.** A LangGraph checkpointer stores each conversation (thread): `SqliteSaver` on the research database path,
  or `PostgresSaver` when `DATABASE_URL` is set.
- **Ownership.** An `llm_threads(id, owner_id, title, created_at, updated_at)` table makes threads private to their owner.
  Deleting a user's data deletes their threads and checkpoints.
- **Context, not transcript.** The state carries a compact `context`: last symbols, intent, window and the ids of the
  facts used. The model never sees the full transcript.
- **Follow-ups are resolved in code.** For example:
  - "and MSFT?" keeps the intent and changes the symbol;
  - "why that drop?" becomes a price move for the last symbol and window;
  - "compare it with AMD" becomes a comparison.
- **Pruning.** Checkpoints are kept to the last 20 per thread.

## Streaming and interrupts

- **One request per turn.** `POST /v1/llm/threads/<id>/messages` streams Server-Sent Events from the same request:
  `step`, `specialist`, `fact`, `interrupt`, `final` and `error`.
  - The answer's tokens are never streamed. Only the verified, finalized answer is shown, so an unverified figure can
    never flash on screen.
- **Asking instead of guessing.** When a question needs a ticker and none can be found, `clarify` calls `interrupt()`.
  The client shows a prompt and continues with `POST /v1/llm/threads/<id>/resume`.
- **Deployment.** Under gunicorn, SSE needs `gthread` workers and a timeout of at least 180 seconds. The Next.js proxy
  already streams responses through.

## Tracing with Langfuse

Runs are traced to a **self-hosted Langfuse**, so trace data stays on the machine. LangSmith was not used because
self-hosting it requires an Enterprise license, and its free tier is hosted only.

### Access: only through the admin console

```mermaid
flowchart LR
  admin([admin browser]) -->|Tracing → Langfuse| open["/admin/tracing/open<br/>(app origin, users.manage)"]
  open -->|single-use 60 s ticket| gate["tracing-gate (nginx)<br/>127.0.0.1:3100"]
  gate -->|auth_request each request| api["API /v1/tracing/auth"]
  gate -->|admin gate session| lf["Langfuse web<br/>(internal network only)"]
  other([anyone else]) -->|no gate session| gate
  gate -.->|401 → redirect| open
```

- **Nothing else is reachable.** Langfuse and its databases run only on an internal Docker network. The nginx gate is
  the one published port.
- **Every request is checked.** For each request the gate asks the API whether the browser holds a valid gate session
  for an active user with `users.manage`. If not, it redirects to `/admin/tracing/open`, which refuses non-admins.
- **How admins get in.** The ticket hand-off creates the gate session, which lasts at most 8 hours.
  - Deactivating the user, changing their role, signing them out everywhere or revoking the session ends access at the
    next request.
  - Langfuse's own login still applies, with sign-up turned off.
- **The one exception: ingestion.** Langfuse's ingestion, health and project-lookup endpoints skip the admin check, so an API running outside Docker
  can send traces. They still require the Langfuse project's secret key.

### What is traced

- **Every turn is traced** when tracing is on. Configuration is in the admin console's Tracing view and is off by default.
- **Metadata.**
  - Session = thread id.
  - User = the opaque owner id, never the username or email.
  - Tags: `assistant`, `intent:<x>` and `profile:<p>`, plus the turn id, provider and model.
- **Nesting.** Specialists, model calls and tool calls appear as nested observations. The ledger and verifier results are
  attached to the verify step.
- **Redaction.** Emails, tokens and API keys are masked before anything is sent.
- **Links and feedback.** Admins see an "Open trace" link on each answer. 👍/👎 from any user is stored as a score.

## Evaluation

First live run (fixture data, local `qwen2.5:3b-instruct`, small profile): route accuracy 100%, citation coverage 99.5%,
half of the answers verified untouched, 1.4 figures redacted per answer, about 14 s per writing call on a laptop CPU.
The redactions were miscited facts and wrong unit conversions (a $3.06T market cap written as $306B), which the verifier
removed as designed; a larger model or the capable profile should reduce them.

- **The test set.** About 30 golden questions, covering every intent, follow-ups, refusals and missing tickers.
  `quanterm/llm/agent/eval.py` runs them against fixture data.
- **Modes.** CI uses a fake model. `--live` uses the configured Ollama model. `--langfuse` records the run as a Langfuse
  dataset experiment.
- **Metrics.** Route accuracy, verification pass rate, citation coverage, redactions per answer and latency per step. The
  new graph has to match or beat the current one on the same set before the old code is removed.

## Migration

All phases are done; the single graph and `quanterm/llm/reasoning.py` were removed once the new graph matched it on the
golden set (route accuracy 100%).

1. This document.
2. Ledger, verifier and writer prompts (`quanterm/llm/agent/`).
3. Specialists and the orchestrator; tracing stack and instrumentation. Parity with every current intent.
4. Memory: checkpointer, threads, follow-ups.
5. Streaming and interrupts: thread routes over SSE.
6. Frontend: conversations, live steps, interrupt prompts, citation chips, feedback, admin trace links.
7. Remove the old graph code; update [assistant.md](assistant.md).
