"""Multi-asset portfolio backtests: execution, rebalancing, attribution, causality and the API."""
from __future__ import annotations

import textwrap
from time import monotonic, sleep

import numpy as np
import pandas as pd
import pytest

from quanterm.portfolio.backtest import constrain, portfolio_backtest, rebalance_mask, validate


def rows(symbol: str, closes, opens=None, start: str = '2024-01-01') -> list[dict]:
    days = pd.bdate_range(start, periods=len(closes))
    opens = opens if opens is not None else closes
    return [dict(symbol=symbol, timestamp=d.date().isoformat(), open=float(o), high=float(max(o, c)) * 1.01, low=float(min(o, c)) * 0.99, close=float(c), volume=1000.0)
            for d, o, c in zip(days, opens, closes)]


def walk(symbol: str, seed: int, drift: float, n: int = 400) -> list[dict]:
    rng = np.random.default_rng(seed)
    close = 100 * np.exp(np.cumsum(rng.normal(drift, 0.014, n)))
    return rows(symbol, close, close * (1 + rng.normal(0, 0.003, n)))


def request(data: dict, **extra) -> dict:
    return validate({'universe': list(data), 'start': '2024-01-01', 'end': '2026-12-31', 'commission_bps': 0, 'slippage_bps': 0, **extra})


def run(data: dict, **extra) -> dict:
    return portfolio_backtest(request(data, **extra), fetch=lambda symbol, start, end: {'rows': data[symbol], 'source': 'test'})


def test_decisions_fill_at_the_next_open_with_sells_before_buys() -> None:
    data = {'AAA': rows('AAA', [100, 100, 100, 100], [100, 100, 50, 50]), 'BBB': rows('BBB', [100, 100, 200, 200], [100, 100, 100, 100])}
    report = run(data, rebalance='daily', initial_cash=10000)
    first = [fill for fill in report['fills'] if fill['timestamp'][:10] == '2024-01-02']
    assert {fill['symbol']: fill['quantity'] for fill in first} == {'AAA': 50, 'BBB': 50}, 'decided at the first close, bought at the next open'
    rebalance = [fill for fill in report['fills'] if fill['timestamp'][:10] == '2024-01-03']
    # AAA opened at 50 while BBB held 100: equity 7,500 at the open → 75 AAA / 37 BBB, selling BBB first.
    assert [(fill['symbol'], fill['quantity']) for fill in rebalance] == [('BBB', -13), ('AAA', 25)]


def test_attribution_reconciles_with_equity_including_shorts_and_costs() -> None:
    data = {f'S{i}': walk(f'S{i}', i, 0.0004 * (i - 2)) for i in range(5)}
    report = run(data, strategy={'kind': 'momentum', 'params': {'lookback': 60, 'skip': 5, 'top_n': 2, 'short_bottom': True}},
                 allow_short=True, borrow_bps=300, commission_bps=5, slippage_bps=5, rebalance='weekly')
    change = report['curves']['equity'][-1] - report['manifest']['request']['initial_cash']
    assert sum(item['pnl'] for item in report['contributions']) - report['metrics']['borrow_paid'] == pytest.approx(change, abs=1e-6)
    assert any(weight < 0 for weight in report['latest_weights'].values()) and report['metrics']['borrow_paid'] > 0


def test_long_only_clips_shorts_and_caps_exposure() -> None:
    weights = pd.DataFrame({'A': [0.9, -0.5], 'B': [0.9, 0.2]})
    capped = constrain(weights, max_weight=0.6, gross_limit=1.0, allow_short=False)
    assert capped.loc[0].tolist() == pytest.approx([0.5, 0.5]) and capped.loc[1].tolist() == pytest.approx([0.0, 0.2])
    hedged = constrain(weights, max_weight=1.0, gross_limit=1.0, allow_short=True)
    assert hedged.abs().sum(axis=1).max() == pytest.approx(1.0)


def test_rebalance_schedules_mark_the_last_session_of_each_period() -> None:
    index = pd.bdate_range('2024-01-25', '2024-03-05')
    monthly = rebalance_mask(index, 'monthly')
    assert [day.date().isoformat() for day in index[monthly]] == ['2024-01-31', '2024-02-29', '2024-03-05']
    assert rebalance_mask(index, 'daily').all()


def test_builtins_run_and_hold_between_rebalances() -> None:
    data = {f'S{i}': walk(f'S{i}', i + 10, 0.0003) for i in range(6)}
    monthly = run(data, strategy={'kind': 'low_volatility', 'params': {'window': 40, 'top_n': 3}}, rebalance='monthly')
    daily = run(data, strategy={'kind': 'low_volatility', 'params': {'window': 40, 'top_n': 3}}, rebalance='daily')
    assert monthly['metrics']['rebalances'] < daily['metrics']['rebalances'] and monthly['fill_count'] < daily['fill_count']
    assert len(monthly['latest_weights']) == 3 and sum(monthly['latest_weights'].values()) == pytest.approx(1.0, abs=1e-5)
    assert monthly['manifest']['benchmark'] == 'equal-weight buy and hold'


def test_validation_rejects_unsupported_requests() -> None:
    data = {'AAA': [], 'BBB': []}
    with pytest.raises(ValueError, match='time zones'):
        validate({'universe': ['AAPL', '7203.T']})
    with pytest.raises(ValueError, match='top_n cannot exceed'):
        validate({'universe': ['AAA', 'BBB'], 'strategy': {'kind': 'momentum', 'params': {'top_n': 5}}})
    with pytest.raises(ValueError, match='2–30 symbols'):
        validate({'universe': ['AAA']})
    with pytest.raises(ValueError, match='strategy kind'):
        validate({'universe': list(data), 'strategy': {'kind': 'magic'}})


@pytest.fixture
def modules(tmp_path, monkeypatch):
    from quanterm.sdk import loader
    folder = tmp_path / 'strategies'
    folder.mkdir()
    (folder / 'tilt.py').write_text(textwrap.dedent('''
        import pandas as pd
        from quanterm.sdk import Panel, PortfolioStrategy, Strategy

        class Trend(PortfolioStrategy):
            name = "Trend tilt"
            def weights(self, panel: Panel):
                closes = pd.DataFrame({s: panel.close(s) for s in panel.symbols})
                up = (closes > closes.rolling(20).mean()).astype(float).where(closes.rolling(20).mean().notna())
                return up.div(up.sum(axis=1).where(lambda total: total > 0), axis=0)

        class Peek(PortfolioStrategy):
            name = "Peek"
            def weights(self, panel: Panel):
                closes = pd.DataFrame({s: panel.close(s) for s in panel.symbols})
                best = closes.shift(-5).div(closes).rank(axis=1)
                return (best == best.max(axis=1).values[:, None]).astype(float)

        class Single(Strategy):
            name = "Single"
            def signals(self, panel: Panel):
                return panel.close() * 0 + 1.0
    '''))
    monkeypatch.setenv('QUANTERM_STRATEGY_PATH', str(folder))
    loader.discover(reload=True)
    return folder


def test_sdk_portfolio_modules_run_and_lookahead_is_refused(modules) -> None:
    from quanterm.sdk import loader
    from quanterm.sdk.check import check
    data = {f'S{i}': walk(f'S{i}', i + 20, 0.0002) for i in range(4)}
    report = run(data, strategy={'kind': 'custom', 'key': 'tilt:Trend'}, rebalance='weekly')
    assert report['manifest']['strategy_label'] == 'Trend tilt' and report['fill_count'] > 0
    with pytest.raises(ValueError, match='lookahead'):
        run(data, strategy={'kind': 'custom', 'key': 'tilt:Peek'})
    with pytest.raises(ValueError, match='single-instrument strategy'):
        validate({'universe': list(data), 'strategy': {'kind': 'custom', 'key': 'tilt:Single'}})
    assert check(loader.get('tilt:Trend'))['passed']
    peek = {item['name']: item for item in check(loader.get('tilt:Peek'))['checks']}
    assert not peek['no lookahead']['passed']
    from quanterm.research import ResearchConfig
    with pytest.raises(ValueError, match='portfolio strategy'):
        ResearchConfig('S0', strategy_definition={'kind': 'custom', 'key': 'tilt:Trend'})


def test_portfolio_api_runs_a_job_from_saved_datasets(tmp_path) -> None:
    from services.api import create_app
    from quanterm.storage import ResearchStore
    store = ResearchStore(str(tmp_path / 'api.sqlite3'))
    data = {f'S{i}': walk(f'S{i}', i + 30, 0.0003) for i in range(3)}
    ids = {symbol: store.save_dataset({'symbol': symbol, 'interval': '1d', 'rows': values}, source='test', kind='history') for symbol, values in data.items()}
    client = create_app(store=store).test_client()
    catalog = client.get('/v1/research/portfolio/catalog').json
    assert {item['kind'] for item in catalog['builtins']} >= {'equal_weight', 'momentum'} and 'monthly' in catalog['rebalance']
    job = client.post('/v1/research/portfolio', json={'universe': list(data), 'datasets': ids, 'start': '2024-01-01', 'end': '2026-12-31'})
    assert job.status_code == 202
    deadline = monotonic() + 30
    while monotonic() < deadline:
        state = client.get(f"/v1/research/jobs/{job.json['id']}").json
        if state['status'] in ('succeeded', 'failed'):
            break
        sleep(0.05)
    assert state['status'] == 'succeeded', state.get('error')
    assert state['result']['kind'] == 'portfolio' and state['result']['manifest']['data'][0]['source'] == 'dataset'
    assert client.post('/v1/research/portfolio', json={'universe': ['S0']}).status_code == 400


def test_portfolio_exposure_matches_final_positions() -> None:
    data = {f'S{i}': walk(f'S{i}', i + 40, 0.0003) for i in range(4)}
    report = run(data, strategy={'kind': 'equal_weight'}, rebalance='monthly')
    exposure = report['exposure']
    assert exposure['dollar_delta'] == pytest.approx(sum(exposure['dollar_delta_by_name'].values()))
    assert 0.9 < exposure['average_gross'] <= 1.0 and exposure['reference'] == 'equal-weight buy and hold'
    assert exposure['beta'] == pytest.approx(1.0, abs=0.15)
