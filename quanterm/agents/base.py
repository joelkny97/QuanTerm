"""Abstract agent services; no model SDK, MCP client, or web framework required."""
from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime
from typing import Any, Mapping

from .contracts import AgentRequest, AgentResult, LLMRequest, LLMResponse, ToolResult


class BaseLLMProvider(ABC):
    @abstractmethod
    async def complete(self, request: LLMRequest) -> LLMResponse:
        """Generate a response; honor the output cap and propagate cancellation."""
        raise NotImplementedError


class BaseToolProvider(ABC):
    @abstractmethod
    async def call(
        self, name: str, arguments: Mapping[str, Any], *, as_of: datetime
    ) -> ToolResult:
        """Validate arguments and availability, then call a local, REST, or MCP tool.

        Adapters own schemas, authentication, entitlement checks, timeouts and
        provenance. Reject unsupported historical cutoffs rather than silently
        serving current data. Do not block the event loop.
        """
        raise NotImplementedError


class AgentRuntime(ABC):
    """Only the run-scoped runtime is exposed to registered workflows."""

    @abstractmethod
    async def complete(self, request: LLMRequest) -> LLMResponse:
        raise NotImplementedError

    @abstractmethod
    async def call_tool(self, name: str, arguments: Mapping[str, Any]) -> ToolResult:
        raise NotImplementedError


class BaseWorkflow(ABC):
    @abstractmethod
    async def run(self, request: AgentRequest, runtime: AgentRuntime) -> AgentResult:
        """Orchestrate research tools and synthesis through the bounded runtime."""
        raise NotImplementedError


class BaseAgentService(ABC):
    @abstractmethod
    async def run(self, request: AgentRequest) -> AgentResult:
        """Run a registered workflow from a CLI, worker, or HTTP adapter."""
        raise NotImplementedError
