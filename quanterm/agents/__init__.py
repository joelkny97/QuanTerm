"""Stack-agnostic agent contracts and a bounded research-workflow service."""

from .base import AgentRuntime, BaseAgentService, BaseLLMProvider, BaseToolProvider, BaseWorkflow
from .contracts import AgentRequest, AgentResult, LLMRequest, LLMResponse, RunLimits, ToolResult
from .service import AgentLimitError, ToolAccessError, WorkflowAgentService

__all__ = [
    "AgentLimitError", "AgentRequest", "AgentResult", "AgentRuntime",
    "BaseAgentService", "BaseLLMProvider", "BaseToolProvider", "BaseWorkflow",
    "LLMRequest", "LLMResponse", "RunLimits", "ToolAccessError", "ToolResult",
    "WorkflowAgentService",
]
