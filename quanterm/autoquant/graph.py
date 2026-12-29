"""The gated pipeline as a LangGraph ``StateGraph`` (the same engine as the assistant's graph).

One node per stage, in ``PIPELINE`` order. After each node a conditional edge goes to the next
stage, or to ``END`` when the step reports the run stopped (a gate rejected, a work stage
failed, a stage raised, or the run was cancelled). Routing is code, never a model decision.

Approval to promote a candidate is deliberately *not* a graph interrupt: runs execute as
background jobs, and a paused graph would hold a worker slot for hours. Promotion is an
explicit, audited API transition instead (``promote.py``).
"""
from __future__ import annotations

from typing import Callable, Sequence, TypedDict


class FlowState(TypedDict, total=False):
    stopped: bool
    completed: int


def build(names: Sequence[str], step: Callable[[int], bool]):
    """Compile the graph; ``step(i)`` runs stage ``i`` and returns True when the run must stop."""
    from langgraph.graph import END, START, StateGraph
    if not names:
        raise ValueError('a pipeline needs at least one stage')
    graph = StateGraph(FlowState)
    for index, name in enumerate(names):
        def node(state: FlowState, index: int = index) -> FlowState:
            stopped = step(index)
            return {'stopped': stopped, 'completed': index + 1}
        graph.add_node(name, node)
    graph.add_edge(START, names[0])
    for index, name in enumerate(names):
        following = names[index + 1] if index + 1 < len(names) else END
        graph.add_conditional_edges(name, lambda state, following=following: END if state.get('stopped') else following,
                                    [END] if following == END else [following, END])
    return graph.compile()


def run(names: Sequence[str], step: Callable[[int], bool]) -> FlowState:
    return build(names, step).invoke({'stopped': False, 'completed': 0}, {'recursion_limit': 2 * len(names) + 5})
