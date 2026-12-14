# quanterm/llm — the assistant

An orchestrated LangGraph assistant. Code routes the question, plans, sends the work to specialist subgraphs in
parallel, numbers every gathered figure as a fact, and checks the answer; the model only writes prose that cites those
facts as `[F#]`. Conversations keep their context in a checkpointer, stream over SSE, and can pause to ask for a ticker.

```
route ─┬─ refuse / calculate ───────────────────────────────────────────────────────→ finalize
       ├─ clarify (asks, then routes again)
       └─ plan ─Send→ specialists (parallel) → merge ─┬─ metric template ──────────→ finalize
                                                      └─ [notes] → write → verify ⇄ revise → finalize
```

| Module | |
|---|---|
| `agent/graph.py` | The orchestrator: nodes, the graph, turns, resume, tracing hook |
| `agent/specialists.py`, `agent/sources.py` | Specialist subgraphs (price, valuation, fundamentals, news, options, entity, research) and their data |
| `agent/ledger.py`, `agent/verifier.py`, `agent/writer.py` | Numbered facts, citation checks, finalizing, prompts |
| `agent/router.py`, `agent/planner.py` | Intents, tickers, windows, follow-ups; plans and metric templates |
| `agent/memory.py`, `agent/runner.py`, `agent/analyses.py` | Threads and checkpoints; streamed turns; one-shot background runs |
| `agent/eval.py`, `agent/fixtures.py` | Golden-set evaluation on offline data (`python -m quanterm.llm.agent.eval`) |
| `guardrails.py`, `figures.py` | Input guard, safe calculator, derived figures, output checks; figure parsing |
| `toolbox.py` | Allowlisted tools with validated arguments (gap-filling on capable models) |
| `market.py`, `references.py` | Price, fundamentals, valuation and comparison summaries; saved work by id |
| `service.py`, `config.py`, `embedders.py`, `vectors.py`, `ingest.py`, `feedback.py` | Models and profiles, retrieval, news embedding, answer ratings |

Design and the patterns considered: [docs/assistant-architecture.md](../../docs/assistant-architecture.md). Guide with
diagrams, guardrails, configuration, API and tracing: [docs/assistant.md](../../docs/assistant.md).
