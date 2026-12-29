"""The model behind AutoQuant's agents: the assistant's own configured chat model, adapted.

``default_provider`` reuses ``quanterm.llm.config`` (Claude via langchain-anthropic, or an
Ollama endpoint — whatever ``QUANTERM_LLM_PROVIDER`` selects), at temperature 0 and with the
run's output-token cap. It returns ``None`` when ``config.model`` is ``off`` or no model can be
built, and every agent then falls back to its deterministic rule. The provider is always
wrapped in ``GuardedLLMProvider`` by the gateway, so it only ever sees filtered contexts.
"""
from __future__ import annotations

import logging
from dataclasses import replace
from typing import Any, Mapping, Optional

from quanterm.agents.base import BaseLLMProvider
from quanterm.agents.contracts import LLMRequest, LLMResponse

from .context import dumps

log = logging.getLogger(__name__)


def _text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):  # Anthropic content blocks
        return ''.join(block.get('text', '') if isinstance(block, dict) else str(block) for block in content)
    return str(content)


class LangChainProvider(BaseLLMProvider):
    def __init__(self, model: Any, name: str = '') -> None:
        self.model = model
        self.name = name or type(model).__name__

    async def complete(self, request: LLMRequest) -> LLMResponse:
        from langchain_core.messages import HumanMessage, SystemMessage
        reply = await self.model.ainvoke([SystemMessage(content=request.instruction), HumanMessage(content=dumps(dict(request.context)))])
        return LLMResponse(text=_text(reply.content), model=self.name)


def default_provider(config: Mapping[str, Any]) -> Optional[BaseLLMProvider]:
    if config.get('model', 'auto') == 'off':
        return None
    try:
        from quanterm.llm.config import LlmConfig, chat_model
        settings = replace(LlmConfig.from_env(), max_tokens=int(config.get('max_output_tokens', 2048)))
        extra = {'temperature': 0, **({'num_predict': settings.max_tokens} if settings.provider == 'ollama' else {})}
        return LangChainProvider(chat_model(settings, **extra), name=f'{settings.provider}:{settings.chat_model}')
    except Exception:
        log.warning('AutoQuant could not build the configured chat model; agents use deterministic rules', exc_info=True)
        return None
