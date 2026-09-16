from typing import Type

import pytest

from quanterm.agents import (
    AgentRuntime, BaseAgentService, BaseLLMProvider, BaseToolProvider, BaseWorkflow,
)


@pytest.mark.parametrize("interface", [
    AgentRuntime, BaseAgentService, BaseLLMProvider, BaseToolProvider, BaseWorkflow,
])
def test_abstract_interfaces_require_an_implementation(interface: Type[object]) -> None:
    with pytest.raises(TypeError, match="abstract"):
        interface()
