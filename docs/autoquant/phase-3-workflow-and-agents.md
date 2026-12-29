# Phase 3 — Workflow engine (LangGraph) & agents (agno) behind the guardrail host

> **Status: implemented.** See [As built](#as-built) at the end for what shipped, where it
> deviates from the plan below, and verification. The plan text is kept for review history.

**Goal:** replace Phase 1's stub orchestrator with the real **gated DAG** as a LangGraph graph,
and introduce **agno** agents for the few steps that need a model — all wrapped by the existing
`WorkflowAgentService` so budgets and allowlists always hold.

## Scope

**In:** the LangGraph graph (nodes = stages, conditional edges = gates, interrupts = approvals);
agno agent definitions; the `BaseWorkflow` adapter that runs the graph under the guardrail host;
the tool provider exposing QuanTerm calculators as allowlisted tools.
**Out:** the gate logic internals (Phase 4), feature/metric content (Phase 5), solver (Phase 6).
Here the nodes call Phase 4–6 stubs through typed contracts.

## Reuse

- `quanterm/agents/` — `WorkflowAgentService`, `RunLimits`, `BaseWorkflow`, `BaseToolProvider`,
  `BaseLLMProvider`, `AgentRequest/Result`. **This is the boundary**; every model/tool call goes
  through `_RunRuntime` which already enforces call budgets, token caps and allowlists.
- `quanterm/llm/agent/` — the assistant's LangGraph patterns (`graph.py`, `specialists.py`,
  `verifier.py`, `memory.py`) and its determinism discipline. Reuse the specialists for
  hypothesis framing and explanation rather than writing new prose agents.
- `quanterm/llm/toolbox.py`, `quanterm/llm/guardrails.py` — existing tool wiring and input guards.
- LangGraph (already a dependency — `langgraph` is in the venv/compose).

## Add

```
quanterm/autoquant/
  workflow.py     # ResearchWorkflow(BaseWorkflow): builds + runs the LangGraph graph; returns AgentResult
  graph.py        # the StateGraph: nodes per stage, conditional edges per gate, interrupt nodes
  agents.py       # agno agent definitions (feature_scout, stat_analyst, solver_author, explainer)
  tools.py        # AutoQuantToolProvider(BaseToolProvider): allowlisted calculator tools + handles
```

### Graph shape (LangGraph `StateGraph`)

State = the `AutoQuantRun` (typed). Nodes are the stages from the overview; edges are gates:

```
data_pull → qc_gate ─(fail)→ END(report)
             │(pass)
             ↓
        stat_gate ─(fail)→ END(report)
             │(pass)
             ↓
       feature_build → hypothesis(LLM) → backtest_gate ─(fail)→ revise/END
                                              │(pass)
                                              ↓
                                        optimize(solver) → signal_gen → END
```

- **Code nodes** (qc, stat, feature, backtest, optimize, signal_gen): pure Python, no model.
- **LLM nodes** (hypothesis, explanation, feature-scout, solver-author): call agno agents through
  the guardrail host with **broker-filtered context only**.
- **Interrupt nodes** (approval before live promotion): LangGraph `interrupt` → human-in-the-loop,
  surfaced via the API / n8n (Phase 7).

### agno agents

Each agno agent is a thin, typed unit (role, tool allowlist, output schema) invoked from a
LangGraph node. It never holds state across the run — LangGraph owns state. Agents:
- `feature_scout` — proposes candidate features/metrics (names only; computation is code).
- `stat_analyst` — interprets test outputs into a pass/fail rationale (numbers from code).
- `solver_author` — emits a **solver spec** (typed, validated), not executable code (Phase 6).
- `explainer` — reuse the assistant's writer/verifier specialists.

> If agno adds friction, agents can be plain typed Python classes implementing the same
> interface — the LangGraph nodes and the guardrail boundary don't change. agno is an
> implementation detail of `agents.py`, deliberately isolated.

## Guardrails touchpoints

- **Single choke point:** no node calls a model except through `runtime.complete`, which applies
  the `ContextBroker` (Phase 2) and `RunLimits`. Add a lint/test that fails if a node imports an
  LLM client directly.
- **Allowlists per node:** `AutoQuantToolProvider` exposes only calculator tools; each workflow
  node gets the narrowest allowlist it needs (`allowed_tools` map on the service).
- **Determinism:** LLM output is restricted to choices/prose that are validated against typed
  schemas before use; any numeric from a model is rejected.

## Acceptance criteria

- The graph runs end-to-end on stubs, honoring gates (a forced qc fail ends the run with a report).
- A node attempting a model call with raw data or over budget raises (guardrail test).
- Removing agno (swapping to plain agents) requires no change outside `agents.py`.
- Traces show each node, gate decision, and model/tool call with token counts.

## Risks / notes

- Keep the graph **small and explicit** — the assistant doc warns against model-driven routing;
  gates are code conditionals, not model decisions.
- Version the graph definition so reruns are reproducible.

## As built

| File | Role |
|---|---|
| `quanterm/autoquant/graph.py` | The pipeline as a LangGraph `StateGraph`: one node per stage, conditional edges to `END` when a run stops |
| `quanterm/autoquant/agents.py` | Four typed agents (`feature_scout`, `hypothesis`, `solver_author`, `explainer`) and `AgentGateway` |
| `quanterm/autoquant/tools.py` | `AutoQuantToolProvider`: allowlisted, read-only `stage_output` and `artifact_summary` |
| `quanterm/autoquant/llm.py` | `LangChainProvider` plus `default_provider`, which reuses the assistant's `quanterm.llm.config.chat_model` at temperature 0 |
| `quanterm/autoquant/control.py` | Cooperative cancellation (`CancelRegistry`), the daily quota and the deployment mode cap |

**How a model call is bounded.** Every call goes through the same chain:

`AgentGateway` → `ContextBroker` (filtered JSON) → `WorkflowAgentService` (the existing host: `RunLimits`, tool allowlist, timeout) → `GuardedLLMProvider` (rejects raw data or anything over budget) → the model.

The model and tool budgets cover the whole run, not each call. The model is resolved on first use, so runs that never need it never build one. Every decision is a choice from an allowlist that is validated in code. Each agent has a deterministic fallback, used when:
- there is no model, or `model: off`
- the run's budget is spent
- the reply doesn't validate
- the model fails

After a model failure, the gateway stops calling that model for the rest of the run (checked end to end with an unreachable Ollama: one failed call, then rules, and the run still passes). `record.agents` logs what happened for each agent; `record.budget` logs the calls used against the limits.

**The explainer can't invent numbers.** Any number in its prose that doesn't appear in its evidence voids the prose, and the code-written summary is used instead.

**Cancellation.** The API binds a server-generated `cancel_key` to each job. The orchestrator checks it before every stage and stops with status `cancelled`. This works on both backends; before, the local thread pool couldn't cancel a running job at all.

### Deviations

- **agno is not a dependency.** It isn't installed, and adding unverified code against its changing API would break the "verified" bar this work holds to. Agents implement one small `Agent` interface (a `BaseWorkflow`). An agno-backed agent would slot in there without touching anything else. LangGraph (already a dependency) owns orchestration, as planned.
- **No LangGraph interrupts.** Promotion is an audited API transition (Phase 7). A paused graph would hold a worker slot for the hours a human review takes.

**Tests** (`tests/test_autoquant_pipeline.py`):
- graph routing and cooperative cancel
- allowlist enforcement, budget exhaustion, the broken-model cutoff, the explainer's number check and its counted tool call
- the LangChain adapter
