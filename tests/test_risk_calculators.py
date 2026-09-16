import pytest
from quanterm.risk import historical_tail_risk, stop_position_size, volatility_target, portfolio_risk, minimum_variance_weights


def test_tail_empirical_partial_mass():
    risk = historical_tail_risk([-0.1, -0.04, 0.02, 0.03], confidence=0.625)
    assert risk['value_at_risk'] == pytest.approx(0.04)
    assert risk['expected_shortfall'] == pytest.approx(0.08)


def test_sizing_and_volatility():
    assert stop_position_size(10000, 100, 95)['shares'] == 20
    assert stop_position_size(10000, 100, 99, 1)['shares'] == 100
    assert volatility_target(0.2, 0.1)['weight'] == 0.5
    with pytest.raises(ValueError): volatility_target(0, 0.1)
    with pytest.raises(ValueError): stop_position_size(10000, 100, 101)


def test_covariance_optimizer_and_risk_contributions():
    cov = [[0.04, 0], [0, 0.01]]
    result = minimum_variance_weights(cov)
    assert result['weights'] == pytest.approx([0.2, 0.8])
    assert sum(result['component_volatility']) == pytest.approx(result['volatility'])
    assert portfolio_risk([0, 0], cov)['volatility'] == 0
    for bad in ([[1, 1], [1, 1]], [[1, 2], [2, 1]], [[1, 0], [1, 1]]):
        with pytest.raises(ValueError): minimum_variance_weights(bad)


def test_risk_api_dispatch_and_validation(tmp_path):
    from services.api import create_app
    from quanterm.storage.research import ResearchStore
    client = create_app(store=ResearchStore(tmp_path / 'risk.sqlite3')).test_client()
    response = client.post('/v1/risk/position-size', json={'equity':10000,'entry_price':100,'stop_price':95})
    assert response.status_code == 200
    assert response.json['shares'] == 20
    assert client.post('/v1/risk/minimum-variance', json={'covariance':[[1,1],[1,1]]}).status_code == 400
    assert client.post('/v1/risk/tail-risk', json={'returns':[0.1]}).status_code == 400
    assert client.post('/v1/risk/missing', json={}).status_code == 404
