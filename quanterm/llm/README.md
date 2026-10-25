# quanterm/llm — the assistant

One guarded LangGraph flow answers every assistant message. Code decides, gathers and calculates; the model only writes
prose from the gathered data (and may call allowlisted tools); code checks every figure before an answer is shown.

```
route ─┬─ refuse / clarify / calculate ───────────────────────────────────────────→ finalize
       └─ gather → plan ─┬─ metric lookup (template) ─────────────────────────────→ finalize
                         └─ consult → analyze × n → synthesize → verify ⇄ revise → finalize
```

| Module | |
|---|---|
| `reasoning.py` | The graph (`Analyst`), routing rules, gathering, plans, figure check, background runs (`Analyses`) |
| `guardrails.py` | Input guard, safe calculator, derived figures, output checks and `finalize` |
| `toolbox.py` | Allowlisted tools with validated arguments and a 4-call budget |
| `market.py` | Price, fundamentals, valuation and comparison summaries |
| `references.py` | Saved work by id: `run:`, `session:`, `model:`, `result:`, `forecast:` |
| `service.py` | `LlmService`: models, chat, retrieval, status |
| `config.py`, `embedders.py`, `vectors.py`, `ingest.py` | Providers (Ollama, Claude, fastembed), vector index, news embedding |

Full guide with architecture and flow diagrams, guardrails, configuration and API: [docs/assistant.md](../../docs/assistant.md).
