"""The assistant as orchestrated specialists (see docs/assistant-architecture.md).

A deterministic orchestrator routes the question, plans in code, fans out to specialist subgraphs, merges their
evidence into a ledger of numbered facts, has the model write an answer that cites those facts, and verifies every
cited figure in code before anything is shown.
"""
