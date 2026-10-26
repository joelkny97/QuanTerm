"""The golden-set evaluation runs offline in CI: every question routed as expected, every answer verified and cited."""
from __future__ import annotations

import pytest

pytest.importorskip('langgraph.checkpoint.sqlite')

from quanterm.llm.agent import eval as evaluation


def test_the_golden_set_routes_and_verifies_with_fixture_data():
    lines = []
    result = evaluation.run(out=lines.append)
    summary = result['summary']
    assert summary['cases'] == sum(len(case['turns']) for case in evaluation.GOLDEN) >= 30
    assert summary['route_accuracy'] == 1.0, [row['question'] for row in result['rows'] if not row['route_ok']]
    assert summary['verification_pass_rate'] == 1.0 and summary['citation_coverage'] == 1.0 and summary['redactions_per_answer'] == 0
    follow_ups = [row for row in result['rows'] if row['turn'] == 1]
    assert len(follow_ups) == 6 and all(row['route_ok'] for row in follow_ups)
    assert all(row['model_calls'] == 0 for row in result['rows'] if row['intent'] in ('refuse', 'clarify', 'calculate')), 'guarded routes never call the model'
