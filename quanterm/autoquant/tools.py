"""Allowlisted, read-only tools agents may call through ``WorkflowAgentService``.

Each agent gets the narrowest allowlist it needs (``AgentGateway`` passes it to the host,
which refuses anything else and counts every call against ``max_tool_calls``). Tools return
broker-filtered summaries only — never frames, never raw values beyond summary statistics.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Mapping

from quanterm.agents.base import BaseToolProvider
from quanterm.agents.contracts import ToolResult

from .context import ContextBroker

TOOLS = ('stage_output', 'artifact_summary')


class AutoQuantToolProvider(BaseToolProvider):
    def __init__(self, context: Any, *, budget_tokens: int) -> None:
        self.context = context
        self.budget_tokens = budget_tokens

    async def call(self, name: str, arguments: Mapping[str, Any], *, as_of: datetime) -> ToolResult:
        if name == 'stage_output':
            stage = str(arguments.get('stage', ''))
            if stage not in self.context.outputs:
                raise ValueError(f'no output from stage {stage!r} yet')
            broker = ContextBroker(budget_tokens=self.budget_tokens, artifacts=self.context.artifacts, sample_rows=0, max_list_items=8, max_string_chars=400)
            built = broker.build({'stage': stage, 'output': self.context.outputs[stage]})
            return ToolResult(data=built.context, sources=(f'autoquant:{self.context.run_id}:{stage}',), warnings=tuple(built.dropped))
        if name == 'artifact_summary':
            handle = self.context.artifacts.get(str(arguments.get('artifact', '')))
            return ToolResult(data=handle.summary(), sources=(handle.id,))
        raise ValueError(f'unknown tool {name!r}')
