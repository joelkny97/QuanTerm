from datetime import datetime, timezone

import pytest

from quanterm.agents import AgentRequest, LLMRequest, RunLimits


@pytest.mark.parametrize("value", [0, -1, True, 1.5])
@pytest.mark.parametrize("field", ["max_model_calls", "max_tool_calls", "max_output_tokens"])
def test_invalid_call_and_token_limits(field: str, value: object) -> None:
    with pytest.raises(ValueError, match="positive integer"):
        RunLimits(**{field: value})


@pytest.mark.parametrize("value", [0, -1, float("inf"), float("nan")])
def test_invalid_deadline(value: float) -> None:
    with pytest.raises(ValueError, match="finite and positive"):
        RunLimits(timeout_seconds=value)


def test_research_cutoff_must_be_unambiguous() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        AgentRequest("brief", "Research AAPL", datetime(2026, 1, 1))
    request = AgentRequest("brief", "Research AAPL", datetime(2026, 1, 1, tzinfo=timezone.utc))
    assert request.as_of.utcoffset().total_seconds() == 0


@pytest.mark.parametrize("workflow,prompt", [(" ", "Research"), ("brief", "")])
def test_empty_workflow_or_prompt(workflow: str, prompt: str) -> None:
    with pytest.raises(ValueError, match="must not be blank"):
        AgentRequest(workflow, prompt, datetime.now(timezone.utc))


def test_invalid_model_output_limit() -> None:
    with pytest.raises(ValueError, match="positive integer"):
        LLMRequest("Research", max_output_tokens=0)
