# AutoQuant — autonomous research & signal-generation service

> **Status: all 8 phases implemented** (each phase file ends with an *As built* section). This folder began as a phased proposal for a new
> background microservice, **AutoQuant**, that automates research, computation and signal
> generation using an agent workflow. Each `phase-*.md` is a reviewable unit of work; implemented
> phases end with an *As built* section.

AutoQuant is a long-running, always-available service that turns a research idea (or a
scheduled trigger) into a **validated, registered trading signal** by driving QuanTerm's
*existing* deterministic tools through a guarded agent workflow:

```
trigger / request (API, sweep, n8n)
  → data pull                    (history cache + research frame loader, point in time)
  → QC + cleansing gate          (coverage, gaps, jumps, staleness; causal recorded recipe)
  → statistical gate             (research-lab ADF/KPSS/Hurst/half-life/Ljung–Box, in-sample)
  → feature gate                 (19 block-pipeline presets; IC screening in-sample only)
  → hypothesis                   (template strategy; agent may choose, from candidates)
  → solver optimization          (agent-chosen spec from allowlists, validated, run in code, in-sample)
  → backtest gate                (out-of-sample Sharpe, trades, 2× costs, stability, deflated Sharpe)
  → signal generation            (candidate recorded; paper signals via LiveSignals when allowed)
```

Each `→` with "gate" is a **hard gate**: it must pass before the next stage runs. A failed gate
stops the run and reports why. The LLM never produces numbers and never sees raw datasets —
only filtered summaries (see [Context-filtering rules](#context-filtering-rules)).

## Boundaries (what AutoQuant is and is not)

- **It orchestrates; it does not compute.** Every number — indicators, stats, backtests,
  optimization, sizing — comes from existing deterministic Python (`quanterm/*`). Agents
  choose *what* to run and explain *results*; they never replace a calculator. This extends the
  rule already set in [`docs/agentic-integration-plan.md`](../agentic-integration-plan.md) and
  [`docs/assistant-architecture.md`](../assistant-architecture.md).
- **It reuses the assistant's agents.** The specialists in `quanterm/llm/agent/` and the bounded
  host in `quanterm/agents/` are reused as-is. AutoQuant adds *workflows*, not a new agent stack.
- **It is additive.** A new package `quanterm/autoquant/`, a new service `services/autoquant/`,
  and a new Celery queue. It does not modify core research/backtest/risk modules (see
  [Guardrails](#guardrails)).
- **It respects the 80/15/5 effort split.** AutoQuant is service-tier work and must not block or
  rewrite core quant modules.

## Architecture: three frameworks, one guarded boundary

The request named LangChain, agno and n8n. They map to three distinct layers, all sitting
**behind** the existing `WorkflowAgentService` guardrail boundary so budgets and tool allowlists
always hold:

| Layer | Framework | Responsibility | Why here |
|---|---|---|---|
| **Control plane** | **n8n** | *When & whether* a run happens: schedules, webhooks, fan-out over a universe, human-in-the-loop approval gates, notifications. Calls the AutoQuant API / enqueues jobs. | Operator-visible automation without baking triggers into code. Heavy compute never runs in n8n. |
| **Workflow / state** | **LangGraph** (LangChain) | *The gated DAG itself*: stage nodes, state passing, conditional edges, interrupts for approvals. Deterministic code nodes for all numerics; LLM nodes only for hypothesis/explanation. | Already the assistant's engine (`quanterm/llm/agent/graph.py`); deterministic, auditable, small-model friendly. |
| **Agent definitions** | **agno** | Individual research agents (feature-scout, stat-test, solver-author, explainer) as lightweight, typed, tool-using units invoked *from* LangGraph nodes. | Keeps agent definitions declarative and swappable; LangGraph owns orchestration, agno owns the agent. |
| **Guardrail host** | `quanterm/agents/WorkflowAgentService` *(existing)* | Enforces per-run `RunLimits` (model/tool/token/time budgets) and tool allowlists around every agent call. | The single choke point where all context-filtering and budget rules are enforced. |
| **Compute** | Celery + Jupyter *(existing)* | Long-running computation, feature builds, backtests on the `autoquant`/`ml` queues; isolated kernels for exploratory/long jobs. | Already proven (`quanterm/tasks/`, `quanterm/notebook/`). |
| **Observability** | Langfuse *(existing in compose)* | Traces every run, gate, model call and cost. | Already wired; AutoQuant runs become first-class traces. |

> **Framework pragmatism.** LangGraph + the existing host are the backbone and must ship first
> (Phases 1–4). agno and n8n are **adapters at the edges** — adopt them only where they earn
> their keep (Phase 3 for agno, Phase 7 for n8n). If either proves heavy, the fallbacks are
> "plain typed agents" and "Celery beat + API", both already in the repo. The plan is written so
> neither is load-bearing for correctness.

## Component reuse map (the heart of the guardrails)

AutoQuant **calls** these; it does **not** modify them:

| Need | Reuse (existing) | Notes |
|---|---|---|
| Long-running compute, scheduling, job state | `quanterm/tasks/` (Celery app, `JobKind`, `JobStore`, `EventPublisher`), compose `worker`/`beat` | Add an `autoquant` queue + worker + a new `JobKind`. |
| Bounded agent runtime | `quanterm/agents/` (`WorkflowAgentService`, `RunLimits`, allowlists) | The guardrail engine. New workflows implement `BaseWorkflow`. |
| Existing research specialists | `quanterm/llm/agent/` (graph, specialists, verifier, memory) | Reused for hypothesis framing & explanation. |
| Sandbox / research space | `quanterm/notebook/` (`JupyterClient`, local + remote runtimes, secrets), compose `notebook` service + `notebook-work` volume | Per-run isolated kernel + workdir. |
| Feature extraction & metrics | `quanterm/research/blocks.py` (technical, fundamental, options, news/social blocks), `quanterm/research/company.py` | Features are block pipelines — already causal & point-in-time. |
| Factor/metric universes | `quanterm/fundamentals/`, `quanterm/options/`, `quanterm/news/`, `quanterm/universe/` | Technical + fundamental + social universes already feed blocks. |
| ML feature sets / training | `quanterm/ml/` (train, registry, validation) | Feature sets persist the same way training sets do. |
| Backtest checks | `quanterm/backtest/`, `quanterm/strategies/` (builder, pipeline, causal_batch) | Causality, OOS, cost already enforced. |
| Optimization / sizing | `quanterm/risk/` (`minimum_variance_weights`, `portfolio_risk`, `volatility_target`, `binary_kelly`) | The solver the workflow emits is validated then run through these. |
| Signal persistence | `quanterm/live/signals.py` (`SignalStore`, `LiveSignals`) | Generated signals register here, paper-first. |
| Tracing | Langfuse (compose) | Per-run traces. |

## Guardrails

These are hard constraints the user set, encoded into the plan:

1. **Minimal surface change / maximum reuse.** AutoQuant is a new package + service + queue. The
   **do-not-touch list** (core research/backtest/risk/strategy/options modules) is restated in
   every phase. Any change to a core module must be a *pure addition* (a new function/param with
   a default), never a behavioral edit, and must be called out in that phase's review.
2. **No large/unfiltered context to models.** Enforced structurally — see below.
3. **Determinism & auditability.** All numerics in code; every gate, decision and model call is
   traced; runs are reproducible from their recorded inputs + `as_of`.
4. **Paper-first.** Generated signals are never promoted to live automatically; promotion is a
   human-in-the-loop gate (Phase 7).

### Context-filtering rules

No agent call may receive raw or large data. The guardrail host + a **context broker** enforce:

- **Data by handle, never by value.** Datasets, feature matrices and backtest frames live as
  artifacts in the sandbox/`notebook-work` volume and are referenced by an ID. Agents receive
  **schema + shape + summary statistics + a small deterministic sample**, never the frame.
- **Token budgets.** `RunLimits.max_output_tokens` and a new `max_context_tokens` cap every
  `LLMRequest`; the broker truncates/summarizes to fit and records what it dropped.
- **Relevance filter.** Long reference text goes through retrieval (`quanterm/llm/vectors.py`)
  and only top-k filtered snippets are passed. Prompts assemble from typed templates, not
  free-form dumps (mirrors the assistant's existing discipline).
- **Stage isolation.** Each DAG node receives only the prior stage's typed output it needs, not
  the whole run state.
- **Fail closed.** If filtered context would still exceed budget, the node degrades to a
  code-only path or asks for a narrower scope — it never silently sends the overflow.

## Phases

| Phase | File | Outcome |
|---|---|---|
| 1 ✅ | [`phase-1-service-foundation.md`](phase-1-service-foundation.md) | **Implemented.** AutoQuant service, queue, job kind, API — a durable, observable run harness (no intelligence yet). |
| 2 ✅ | [`phase-2-sandbox-research-space.md`](phase-2-sandbox-research-space.md) | **Implemented.** Per-run sandbox on the Jupyter runtimes; artifact handles; the context broker and model guard. |
| 3 ✅ | [`phase-3-workflow-and-agents.md`](phase-3-workflow-and-agents.md) | **Implemented.** The gated LangGraph DAG + agno agents behind the guardrail host. |
| 4 ✅ | [`phase-4-data-qc-and-stat-gates.md`](phase-4-data-qc-and-stat-gates.md) | **Implemented.** Data cleansing + statistical-test gates that must pass before features. |
| 5 ✅ | [`phase-5-feature-and-metric-extraction.md`](phase-5-feature-and-metric-extraction.md) | **Implemented.** Feature/metric extraction across technical, fundamental & social universes. |
| 6 ✅ | [`phase-6-hypothesis-backtest-solver.md`](phase-6-hypothesis-backtest-solver.md) | **Implemented.** Signal hypotheses, backtest-check gates, and workflow-generated solver optimization. |
| 7 ✅ | [`phase-7-signal-generation-and-operations.md`](phase-7-signal-generation-and-operations.md) | **Implemented.** Signal generation/registration, n8n control plane, always-on operation. |
| 8 ✅ | [`phase-8-hardening-and-rollout.md`](phase-8-hardening-and-rollout.md) | **Implemented.** Eval harness, cost/limit tuning, security, feature-flag rollout. |

**Since the phases:**
- **Fresh data.** Stale or lagging history is refetched with the cache bypassed. Data still behind after that fails the symbol. Options and news are refreshed before features read them.
- **Knowledge base.** Rules and instruction mappings in `quanterm/autoquant/knowledge.json` are embedded into the vector index and retrieved for each agent. Each entry is also an evaluation case.

See [runbook.md](runbook.md#fresh-data) for both.

Operating it: [runbook.md](runbook.md) · n8n templates: [n8n-workflows/](n8n-workflows/README.md).

**Recommended delivery order:** Phases 1→4 are the load-bearing backbone and should ship before
any agent "intelligence" is trusted. Phases 5–6 add the research value. Phase 7 makes it
autonomous. Phase 8 hardens. agno (Phase 3) and n8n (Phase 7) are the only new external
dependencies and are isolated so they can be deferred or swapped.
