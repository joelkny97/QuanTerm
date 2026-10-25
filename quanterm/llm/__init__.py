"""The assistant: one guarded LangGraph flow over QuanTerm's data (see docs/assistant.md).

Code routes the question, gathers the data and does every calculation; the chat model (local or remote Ollama, or
Claude) only writes prose from that data and may call allowlisted tools; code checks every figure before an answer is
shown. Retrieval runs over news embedded into a vector index stored in the research database.
"""
from __future__ import annotations

from .config import LlmConfig
from .service import LlmService
from .vectors import VectorIndex

__all__ = ['LlmConfig', 'LlmService', 'VectorIndex']
