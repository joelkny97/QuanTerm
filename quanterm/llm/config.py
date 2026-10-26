"""Provider and model settings for the assistant, read from the environment.

Two chat providers are supported: ``anthropic`` (Claude, via the official SDK through
langchain-anthropic — no GPU, runs anywhere) and ``ollama`` (a local or remote Ollama
endpoint). Anthropic has no embeddings API, so embeddings come from either ``fastembed``
(a local CPU/ONNX model, the default when chatting with Claude) or ``ollama``.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Any, Dict, Optional

DEFAULT_BASE_URL = 'http://127.0.0.1:11434'
DEFAULT_ANTHROPIC_MODEL = 'claude-opus-5-5'
DEFAULT_OLLAMA_CHAT_MODEL = 'qwen2.5:3b-instruct'
DEFAULT_FASTEMBED_MODEL = 'BAAI/bge-small-en-v1.5'
DEFAULT_OLLAMA_EMBED_MODEL = 'nomic-embed-text'
MAX_TOKENS = 4096

# Known embedding dimensions so the vector table is sized correctly without a probe.
EMBED_DIMS = {'BAAI/bge-small-en-v1.5': 384, 'BAAI/bge-base-en-v1.5': 768, 'nomic-embed-text': 768, 'mxbai-embed-large': 1024}


@dataclass(frozen=True)
class LlmConfig:
    provider: str = 'anthropic'          # chat provider: 'anthropic' | 'ollama'
    embed_provider: str = 'fastembed'    # 'fastembed' | 'ollama'
    chat_model: str = DEFAULT_ANTHROPIC_MODEL
    embed_model: str = DEFAULT_FASTEMBED_MODEL
    embed_dim: int = EMBED_DIMS[DEFAULT_FASTEMBED_MODEL]
    base_url: str = DEFAULT_BASE_URL     # Ollama only
    api_key: Optional[str] = None        # Ollama reverse-proxy bearer token
    max_tokens: int = MAX_TOKENS
    profile_override: Optional[str] = None  # QUANTERM_LLM_PROFILE: 'small' | 'capable'
    analysis_temperature: float = 0.7      # QUANTERM_LLM_ANALYSIS_TEMPERATURE: drafts that interpret the facts
    drafts: Optional[int] = None           # QUANTERM_LLM_DRAFTS: drafts compared per answer (default 2 small, 3 capable)

    @property
    def profile(self) -> str:
        """How much the orchestrated assistant asks of the model (docs/assistant-architecture.md, "Model profiles").
        'small' (Ollama models of 8B parameters or fewer, or of unknown size): one writing call, no model tool calls.
        'capable' (Claude, or larger local models): per-step findings and bounded gap-filling tool calls."""
        if self.profile_override in ('small', 'capable'):
            return self.profile_override
        if self.provider == 'anthropic':
            return 'capable'
        size = re.search(r'(\d+(?:\.\d+)?)b\b', self.chat_model.lower())
        return 'capable' if size and float(size.group(1)) > 8 else 'small'

    @classmethod
    def from_env(cls) -> 'LlmConfig':
        provider = (os.environ.get('QUANTERM_LLM_PROVIDER') or 'anthropic').lower()
        embed_provider = (os.environ.get('QUANTERM_EMBED_PROVIDER') or ('ollama' if provider == 'ollama' else 'fastembed')).lower()
        chat_model = os.environ.get('QUANTERM_LLM_MODEL') or (DEFAULT_OLLAMA_CHAT_MODEL if provider == 'ollama' else DEFAULT_ANTHROPIC_MODEL)
        embed_model = os.environ.get('QUANTERM_EMBED_MODEL') or (DEFAULT_OLLAMA_EMBED_MODEL if embed_provider == 'ollama' else DEFAULT_FASTEMBED_MODEL)
        try:
            dim = int(os.environ['QUANTERM_EMBED_DIM']) if os.environ.get('QUANTERM_EMBED_DIM') else EMBED_DIMS.get(embed_model, 768)
        except ValueError:
            dim = EMBED_DIMS.get(embed_model, 768)
        return cls(
            provider=provider, embed_provider=embed_provider, chat_model=chat_model, embed_model=embed_model, embed_dim=max(1, dim),
            base_url=os.environ.get('OLLAMA_BASE_URL', DEFAULT_BASE_URL).rstrip('/'),
            api_key=os.environ.get('OLLAMA_API_KEY') or None,
            profile_override=(os.environ.get('QUANTERM_LLM_PROFILE') or '').strip().lower() or None,
            analysis_temperature=_number(os.environ.get('QUANTERM_LLM_ANALYSIS_TEMPERATURE'), 0.7, 0.0, 1.5),
            drafts=int(_number(os.environ.get('QUANTERM_LLM_DRAFTS'), 0, 0, 5)) or None,
        )

    def headers(self) -> Dict[str, str]:
        return {'Authorization': f'Bearer {self.api_key}'} if self.api_key else {}

    def client_kwargs(self) -> Dict[str, Any]:
        headers = self.headers()
        return {'headers': headers} if headers else {}


def _number(value: Optional[str], default: float, low: float, high: float) -> float:
    try:
        return min(max(float(value), low), high) if value not in (None, '') else default
    except ValueError:
        return default


def chat_model(config: LlmConfig, **kwargs: Any) -> Any:
    if config.provider == 'anthropic':
        from langchain_anthropic import ChatAnthropic
        # Credentials resolve from ANTHROPIC_API_KEY / ANTHROPIC_AUTH_TOKEN / an `ant` profile.
        return ChatAnthropic(model=config.chat_model, max_tokens=config.max_tokens, **kwargs)
    from langchain_ollama import ChatOllama
    return ChatOllama(model=config.chat_model, base_url=config.base_url, client_kwargs=config.client_kwargs(), **kwargs)


def embeddings(config: LlmConfig) -> Any:
    if config.embed_provider == 'fastembed':
        from .embedders import FastEmbedEmbedder
        return FastEmbedEmbedder(config.embed_model)
    from langchain_ollama import OllamaEmbeddings
    return OllamaEmbeddings(model=config.embed_model, base_url=config.base_url, client_kwargs=config.client_kwargs())
