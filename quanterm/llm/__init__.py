"""Local/remote LLM assistant: retrieval-augmented chat grounded in QuanTerm's data.

The chat and embedding models run on a separate Ollama endpoint (``OLLAMA_BASE_URL``);
nothing is served from this process. Text (news, filings, articles) is embedded into a
vector index stored in the research database, and a tool-calling agent combines that
retrieval with structured reads of the fundamentals, events, options and graph services.
"""
from __future__ import annotations

from .config import LlmConfig
from .service import LlmService
from .vectors import VectorIndex

__all__ = ['LlmConfig', 'LlmService', 'VectorIndex']
