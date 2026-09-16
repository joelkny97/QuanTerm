import asyncio
from datetime import datetime, timezone
from typing import Any, Iterator, Mapping, Optional

import pytest

from quanterm.agents import (
    AgentLimitError, AgentRequest, AgentResult, AgentRuntime, BaseLLMProvider,
    BaseToolProvider, BaseWorkflow, LLMRequest, LLMResponse, RunLimits,
    ToolAccessError, ToolResult, WorkflowAgentService,
)


@pytest.fixture(autouse=True)
def isolated_loop_policy() -> Iterator[None]:
    """Keep asyncio.run's loop cleanup local to these tests."""
    previous = asyncio.get_event_loop_policy()
    asyncio.set_event_loop_policy(asyncio.DefaultEventLoopPolicy())
    try:
        yield
    finally:
        asyncio.set_event_loop_policy(previous)


class FakeModel(BaseLLMProvider):
    def __init__(self) -> None:
        self.requests: list[LLMRequest] = []

    async def complete(self, request: LLMRequest) -> LLMResponse:
        self.requests.append(request)
        await asyncio.sleep(0)
        return LLMResponse(text="Fixture market summary", model="fake")


class FakeTools(BaseToolProvider):
    def __init__(self) -> None:
        self.calls: list[tuple[str, Mapping[str, Any], datetime]] = []

    async def call(
        self, name: str, arguments: Mapping[str, Any], *, as_of: datetime
    ) -> ToolResult:
        self.calls.append((name, arguments, as_of))
        await asyncio.sleep(0)
        return ToolResult(
            data={"symbol": arguments["symbol"], "price": 100},
            sources=("fixture://quote",), warnings=("synthetic observation",),
        )


class BriefWorkflow(BaseWorkflow):
    def __init__(self, tool_calls: int = 1, model_calls: int = 1) -> None:
        self.tool_calls = tool_calls
        self.model_calls = model_calls

    async def run(self, request: AgentRequest, runtime: AgentRuntime) -> AgentResult:
        for _ in range(self.tool_calls):
            quote = await runtime.call_tool("market.quote", request.inputs)
        for _ in range(self.model_calls):
            response = await runtime.complete(LLMRequest(
                instruction=request.prompt, context=quote.data, max_output_tokens=4000,
            ))
        return AgentResult(summary=response.text, data=quote.data)


def request(workflow: str = "brief") -> AgentRequest:
    return AgentRequest(
        workflow, "Summarize AAPL", datetime(2026, 1, 2, tzinfo=timezone.utc),
        inputs={"symbol": "AAPL"},
    )


def service(
    workflow: Optional[BaseWorkflow] = None, limits: Optional[RunLimits] = None,
    *, allow_tools: bool = True,
) -> tuple[WorkflowAgentService, FakeModel, FakeTools]:
    model, tools = FakeModel(), FakeTools()
    host = WorkflowAgentService(
        model=model, tools=tools, workflows={"brief": workflow or BriefWorkflow()},
        allowed_tools={"brief": ("market.quote",)} if allow_tools else None,
        limits=limits,
    )
    return host, model, tools


def test_workflow_preserves_evidence_cutoff_and_caps_output() -> None:
    host, model, tools = service(limits=RunLimits(max_output_tokens=100))
    result = asyncio.run(host.run(request()))
    assert result.summary == "Fixture market summary"
    assert result.data == {"symbol": "AAPL", "price": 100}
    assert result.sources == ("fixture://quote",)
    assert result.warnings == ("synthetic observation",)
    assert tools.calls[0][2] == request().as_of
    assert model.requests[0].max_output_tokens == 100


def test_missing_tool_allowlist_denies_before_provider_call() -> None:
    host, model, tools = service(allow_tools=False)
    with pytest.raises(ToolAccessError):
        asyncio.run(host.run(request()))
    assert not tools.calls and not model.requests


@pytest.mark.parametrize("tool_calls,model_calls,budget", [
    (2, 1, "tool"), (1, 2, "model"),
])
def test_budget_exhaustion_stops_extra_calls(
    tool_calls: int, model_calls: int, budget: str,
) -> None:
    host, model, tools = service(
        BriefWorkflow(tool_calls, model_calls), RunLimits(max_tool_calls=1, max_model_calls=1),
    )
    with pytest.raises(AgentLimitError, match=budget):
        asyncio.run(host.run(request()))
    assert len(tools.calls) == 1
    assert len(model.requests) <= 1


def test_concurrent_runs_have_independent_budgets() -> None:
    host, model, tools = service(limits=RunLimits(max_tool_calls=1, max_model_calls=1))

    async def run_both() -> list[AgentResult]:
        return await asyncio.gather(host.run(request()), host.run(request()))

    results = asyncio.run(run_both())
    assert len(results) == len(model.requests) == len(tools.calls) == 2


def test_unknown_workflow_cannot_reach_providers() -> None:
    host, model, tools = service()
    with pytest.raises(ValueError, match="unknown workflow"):
        asyncio.run(host.run(request("missing")))
    assert not model.requests and not tools.calls


def test_tool_policy_typo_is_rejected() -> None:
    with pytest.raises(ValueError, match="unknown workflows"):
        WorkflowAgentService(
            model=FakeModel(), tools=FakeTools(), workflows={"brief": BriefWorkflow()},
            allowed_tools={"typo": ("market.quote",)},
        )


def test_deadline_cancels_workflow() -> None:
    class WaitingWorkflow(BaseWorkflow):
        cancelled = False

        async def run(self, request: AgentRequest, runtime: AgentRuntime) -> AgentResult:
            try:
                await asyncio.Event().wait()
            finally:
                self.cancelled = True
            return AgentResult("unreachable")

    workflow = WaitingWorkflow()
    host, _, _ = service(workflow, RunLimits(timeout_seconds=0.01))
    with pytest.raises(asyncio.TimeoutError):
        asyncio.run(host.run(request()))
    assert workflow.cancelled


def test_failed_tool_attempt_still_consumes_budget() -> None:
    class FailingTools(FakeTools):
        async def call(
            self, name: str, arguments: Mapping[str, Any], *, as_of: datetime
        ) -> ToolResult:
            self.calls.append((name, arguments, as_of))
            raise ConnectionError("fixture outage")

    class RetryWorkflow(BaseWorkflow):
        async def run(self, request: AgentRequest, runtime: AgentRuntime) -> AgentResult:
            try:
                await runtime.call_tool("market.quote", request.inputs)
            except ConnectionError:
                await runtime.call_tool("market.quote", request.inputs)
            return AgentResult("unreachable")

    tools = FailingTools()
    host = WorkflowAgentService(
        model=FakeModel(), tools=tools, workflows={"brief": RetryWorkflow()},
        allowed_tools={"brief": ("market.quote",)}, limits=RunLimits(max_tool_calls=1),
    )
    with pytest.raises(AgentLimitError, match="tool"):
        asyncio.run(host.run(request()))
    assert len(tools.calls) == 1


def test_caller_cancellation_reaches_workflow() -> None:
    async def run_and_cancel() -> None:
        started, cancelled = asyncio.Event(), asyncio.Event()

        class WaitingWorkflow(BaseWorkflow):
            async def run(self, request: AgentRequest, runtime: AgentRuntime) -> AgentResult:
                started.set()
                try:
                    await asyncio.Event().wait()
                finally:
                    cancelled.set()
                return AgentResult("unreachable")

        host, _, _ = service(WaitingWorkflow())
        task = asyncio.create_task(host.run(request()))
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert cancelled.is_set()

    asyncio.run(run_and_cancel())
