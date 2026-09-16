# QuanTerm agents

Abstract, dependency-injected research-agent services. This package uses the
Python standard library and is included by the existing `quanterm*` packaging.

- `contracts.py`: requests, results, model/tool envelopes and per-run limits.
- `base.py`: abstract model, tool, workflow, runtime and service interfaces.
- `service.py`: workflow dispatch, tool allowlists, call limits, deadlines and
  propagation of tool sources/warnings.

Implement a `BaseLLMProvider`, `BaseToolProvider` and `BaseWorkflow`, then inject
them into `WorkflowAgentService`. Each workflow receives an `AgentRuntime`:

```python
from quanterm.agents import AgentRequest, AgentResult, AgentRuntime, BaseWorkflow, LLMRequest


class MarketBrief(BaseWorkflow):
    async def run(self, request: AgentRequest, runtime: AgentRuntime) -> AgentResult:
        quote = await runtime.call_tool("market.quote", request.inputs)
        response = await runtime.complete(LLMRequest(
            instruction=request.prompt,
            context={"quote": quote.data, "as_of": request.as_of.isoformat()},
        ))
        return AgentResult(summary=response.text, data=quote.data)
```

Register it with `workflows={"market_brief": MarketBrief()}` and
`allowed_tools={"market_brief": ("market.quote",)}`. The host retains tool
sources/warnings even when the workflow omits them from its result. The alias
`market.quote` requires an adapter; it is not an implemented remote connection.
