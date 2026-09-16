"""Small dependency-injected workflow host with per-run call limits."""
from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import Any, Mapping, Optional, Tuple

from .base import AgentRuntime, BaseAgentService, BaseLLMProvider, BaseToolProvider, BaseWorkflow
from .contracts import AgentRequest, AgentResult, LLMRequest, LLMResponse, RunLimits, ToolResult


class AgentLimitError(RuntimeError):
    """A workflow exhausted its configured model or tool call budget."""


class ToolAccessError(PermissionError):
    """A workflow requested a tool outside its configured allowlist."""


class _RunRuntime(AgentRuntime):
    def __init__(
        self,
        request: AgentRequest,
        model: BaseLLMProvider,
        tools: BaseToolProvider,
        allowed_tools: Tuple[str, ...],
        limits: RunLimits,
    ) -> None:
        self._request = request
        self._model = model
        self._tools = tools
        self._allowed = frozenset(allowed_tools)
        self._limits = limits
        self._model_calls = 0
        self._tool_calls = 0
        self.sources: list[str] = []
        self.warnings: list[str] = []

    async def complete(self, request: LLMRequest) -> LLMResponse:
        if self._model_calls >= self._limits.max_model_calls:
            raise AgentLimitError("model call budget exhausted")
        self._model_calls += 1
        bounded = replace(
            request,
            max_output_tokens=min(request.max_output_tokens, self._limits.max_output_tokens),
        )
        return await self._model.complete(bounded)

    async def call_tool(self, name: str, arguments: Mapping[str, Any]) -> ToolResult:
        if name not in self._allowed:
            raise ToolAccessError(f"tool is not enabled for this workflow: {name}")
        if self._tool_calls >= self._limits.max_tool_calls:
            raise AgentLimitError("tool call budget exhausted")
        self._tool_calls += 1
        result = await self._tools.call(name, arguments, as_of=self._request.as_of)
        self.sources.extend(result.sources)
        self.warnings.extend(result.warnings)
        return result


class WorkflowAgentService(BaseAgentService):
    """Host trusted workflows with replaceable model and tool adapters.

    No providers are auto-discovered and no network calls occur at construction.
    Missing allowlists grant no tool access. Budgets belong to each run, including
    concurrent runs; failed adapter calls also consume their attempted call.
    """

    def __init__(
        self,
        *,
        model: BaseLLMProvider,
        tools: BaseToolProvider,
        workflows: Mapping[str, BaseWorkflow],
        allowed_tools: Optional[Mapping[str, Tuple[str, ...]]] = None,
        limits: Optional[RunLimits] = None,
    ) -> None:
        self._model = model
        self._tools = tools
        self._workflows = dict(workflows)
        self._allowed_tools = {key: tuple(value) for key, value in (allowed_tools or {}).items()}
        unknown = set(self._allowed_tools) - set(self._workflows)
        if unknown:
            raise ValueError(f"tool policy has unknown workflows: {sorted(unknown)}")
        self._limits = limits or RunLimits()

    async def run(self, request: AgentRequest) -> AgentResult:
        try:
            workflow = self._workflows[request.workflow]
        except KeyError as exc:
            raise ValueError(f"unknown workflow: {request.workflow}") from exc
        runtime = _RunRuntime(
            request, self._model, self._tools,
            self._allowed_tools.get(request.workflow, ()), self._limits,
        )
        result = await asyncio.wait_for(
            workflow.run(request, runtime), timeout=self._limits.timeout_seconds
        )
        if not isinstance(result, AgentResult):
            raise TypeError("workflow must return AgentResult")
        return replace(
            result,
            sources=tuple(dict.fromkeys((*runtime.sources, *result.sources))),
            warnings=tuple(dict.fromkeys((*runtime.warnings, *result.warnings))),
        )
