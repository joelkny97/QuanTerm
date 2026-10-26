"""Graph state: the orchestrator's, each specialist's, and the evidence ledger's facts."""
from __future__ import annotations

import operator
from typing import Annotated, Any, Dict, List, Optional, TypedDict


class Fact(TypedDict, total=False):
    id: str                 # "F12", assigned once the ledger is merged
    key: str                # stable path, e.g. "valuation.AAPL.pe_ttm"
    label: str              # what the writer reads, e.g. "AAPL P/E (TTM)"
    value: Any              # as shown to the writer (percent-like fractions already as "12.9%")
    number: Optional[float]  # the comparable number, in the unit shown (12.9 for "12.9%")
    unit: str               # "%", "x", "$" or ""
    period: Optional[str]   # date or period the figure is for
    specialist: str
    source: Dict[str, Any]  # {"tool": ..., "args": {...}}


# Per-turn channels reset when a new turn passes None: with a checkpointer, a thread's earlier turn is still in the state,
# and values passed in go through these reducers like any node update.
def merge_facts(left: Optional[List[Fact]], right: Optional[List[Fact]]) -> List[Fact]:
    """Ledger reducer: specialists append facts; a figure already present for the same key and period is kept once."""
    if right is None:
        return []
    left = left or []
    seen = {(fact['key'], fact.get('period')) for fact in left}
    out = list(left)
    for fact in right or []:
        marker = (fact['key'], fact.get('period'))
        if marker not in seen:
            seen.add(marker)
            out.append(fact)
    return out


def merge_dict(left: Optional[Dict[str, Any]], right: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    return {} if right is None else {**(left or {}), **right}


def add(left: Optional[List[Any]], right: Optional[List[Any]]) -> List[Any]:
    return [] if right is None else (left or []) + list(right)


class Assignment(TypedDict, total=False):
    specialist: str
    question: str
    symbols: List[str]
    window: Dict[str, str]
    refs: List[Dict[str, Any]]
    checklist: List[Dict[str, Any]]
    intent: str
    team: List[str]                 # every specialist in this plan


class SpecialistState(TypedDict, total=False):
    assignment: Assignment
    data: Dict[str, Any]
    facts: List[Fact]
    findings: List[Dict[str, Any]]
    errors: Dict[str, str]
    sources: List[Dict[str, Any]]
    tool_calls: Annotated[List[Dict[str, Any]], operator.add]
    trace: Annotated[List[Dict[str, Any]], operator.add]


class OrchestratorState(TypedDict, total=False):
    question: str
    turn_id: str
    symbol: Optional[str]           # focus ticker from the page, if any
    mode: Optional[str]
    context: Dict[str, Any]         # carried between turns of a thread: last symbols, intent, window, refs
    intent: str
    symbols: List[str]
    window: Dict[str, str]
    refs: List[Dict[str, Any]]
    plan: List[Dict[str, Any]]      # [{specialist, checklist: [{title, ask}]}]
    direct: bool
    steps: List[Dict[str, Any]]     # analysis checklist: [{title, ask, specialist}]
    facts: List[Fact]               # the merged ledger with ids, what the writer cites and verify checks
    cited: List[str]
    drafts: List[Dict[str, Any]]    # interpretations at a higher temperature, checked and compared (drafts.py)
    calculations: List[Dict[str, Any]]
    confidence: Optional[Dict[str, Any]]
    ledger: Annotated[List[Fact], merge_facts]
    data: Annotated[Dict[str, Any], merge_dict]    # raw gathered data by name (kept for the UI and templates)
    findings: Annotated[List[Dict[str, Any]], add]
    sources: Annotated[List[Dict[str, Any]], add]
    errors: Annotated[Dict[str, str], merge_dict]
    tool_calls: Annotated[List[Dict[str, Any]], add]
    answer: str
    unsupported: List[str]
    issues: List[str]
    revisions: int
    guard: Dict[str, Any]
    trace: Annotated[List[Dict[str, Any]], add]
