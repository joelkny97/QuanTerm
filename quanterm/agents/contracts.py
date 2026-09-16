"""Vendor-neutral request and result contracts for research agents."""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Mapping, Tuple


@dataclass(frozen=True)
class RunLimits:
    """Per-run limits, enforced by the service around cooperative async adapters."""

    max_model_calls: int = 4
    max_tool_calls: int = 8
    max_output_tokens: int = 2048
    timeout_seconds: float = 60.0

    def __post_init__(self) -> None:
        for name in ("max_model_calls", "max_tool_calls", "max_output_tokens"):
            value = getattr(self, name)
            if type(value) is not int or value <= 0:
                raise ValueError(f"{name} must be a positive integer")
        if not math.isfinite(self.timeout_seconds) or self.timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be finite and positive")


@dataclass(frozen=True)
class AgentRequest:
    workflow: str
    prompt: str
    as_of: datetime
    inputs: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.workflow.strip() or not self.prompt.strip():
            raise ValueError("workflow and prompt must not be blank")
        if self.as_of.tzinfo is None or self.as_of.utcoffset() is None:
            raise ValueError("as_of must be timezone-aware")


@dataclass(frozen=True)
class LLMRequest:
    """Adapters translate this envelope into their model's native API."""

    instruction: str
    context: Mapping[str, Any] = field(default_factory=dict)
    max_output_tokens: int = 2048

    def __post_init__(self) -> None:
        if type(self.max_output_tokens) is not int or self.max_output_tokens <= 0:
            raise ValueError("max_output_tokens must be a positive integer")


@dataclass(frozen=True)
class LLMResponse:
    text: str
    model: str


@dataclass(frozen=True)
class ToolResult:
    """JSON-compatible data plus provenance supplied by a tool adapter."""

    data: Mapping[str, Any]
    sources: Tuple[str, ...] = ()
    warnings: Tuple[str, ...] = ()


@dataclass(frozen=True)
class AgentResult:
    summary: str
    data: Mapping[str, Any] = field(default_factory=dict)
    sources: Tuple[str, ...] = ()
    warnings: Tuple[str, ...] = ()
