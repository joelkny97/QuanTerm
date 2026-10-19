"""Corporate-action adjustment, data quality and raw-price accounting."""
from __future__ import annotations

from typing import Any

import pytest

from quanterm.core.market import MarketDataError
from quanterm.feeds import adjustments as adj
from quanterm.feeds.quality import assess, clean, repair_ranges
from quanterm.feeds.research import DailyBarFeed
from quanterm.research import ResearchConfig, research_backtest

DAYS = ('2026-01-05', '2026-01-06', '2026-01-07', '2026-01-08', '2026-01-09', '2026-01-12')
# As traded: a 2-for-1 split on Jan 7 and a $1.00 dividend on Jan 9.
RAW = (100.0, 102.0, 51.0, 52.0, 50.5, 51.0)
SPLIT_FACTOR = (0.5, 0.5, 1, 1, 1, 1)


def bars(closes: Any, **actions: dict) -> list[dict[str, Any]]:
    rows = []
    for day, close in zip(DAYS, closes):
        row = dict(symbol='TEST', timestamp=f'{day}T14:30:00+00:00', open=close, high=close * 1.01, low=close * 0.99, close=close, volume=1000)
        row.update(actions.get(day, {}))
        rows.append(row)
    return rows


def yahoo() -> list[dict[str, Any]]:
    """Yahoo convention: prices and volume split-adjusted, dividends split-adjusted."""
    rows = bars([c * f for c, f in zip(RAW, SPLIT_FACTOR)], **{'2026-01-07': {'split_ratio': 2.0}, '2026-01-09': {'dividend': 1.0}})
    for row, factor in zip(rows, SPLIT_FACTOR):
        row['volume'] = 1000 / factor
    return rows


def alpha() -> list[dict[str, Any]]:
    """Alpha Vantage convention: as-traded prices, raw dividends."""
    return bars(RAW, **{'2026-01-07': {'split_ratio': 2.0}, '2026-01-09': {'dividend': 1.0}})


def closes(rows: list[dict[str, Any]]) -> list[float]:
    return [round(row['close'], 6) for row in rows]


def test_basis_is_inferred_from_the_price_at_each_split() -> None:
    assert adj.detect_basis(yahoo()) == 'split_adjusted'
    assert adj.detect_basis(alpha()) == 'raw'
    assert adj.detect_basis(alpha(), 'yahoo_finance') == 'split_adjusted', 'a known provider wins over inference'


@pytest.mark.parametrize('source', [yahoo, alpha])
def test_every_basis_reaches_the_same_adjusted_series(source) -> None:
    rows = source()
    assert closes(adj.adjust(rows, 'raw')) == closes(bars(RAW))
    assert closes(adj.adjust(rows, 'split')) == [50.0, 51.0, 51.0, 52.0, 50.5, 51.0]
    dividend = 1 - 1.0 / 52.0
    assert closes(adj.adjust(rows, 'total_return')) == [round(c * dividend, 6) for c in (50, 51, 51, 52)] + [50.5, 51.0]


def test_raw_rows_report_dividends_as_paid_and_volume_as_traded() -> None:
    split = dict(dividend=1.0, split_ratio=2.0)
    raw = adj.adjust(yahoo(), 'raw')
    assert [row['volume'] for row in raw] == [1000] * 6
    assert raw[2]['split_ratio'] == split['split_ratio'] and raw[4]['dividend'] == split['dividend']
    assert all(row['adjustment'] == 'raw' and 'adjusted_close' not in row for row in raw)


def test_dividends_are_recovered_from_adjusted_close_when_events_are_missing() -> None:
    reference = adj.adjust(yahoo(), 'total_return')
    rows = bars([c * f for c, f in zip(RAW, SPLIT_FACTOR)])
    for row, adjusted in zip(rows, reference):
        row['adjusted_close'] = adjusted['close']
    inferred = adj.adjust(rows, 'total_return')
    assert inferred[4]['dividend'] == pytest.approx(1.0) and inferred[4]['dividend_source'] == 'inferred'
    assert closes(inferred) == closes(reference)


def test_reconcile_agrees_with_a_consistent_provider_and_flags_a_wrong_one() -> None:
    rows = yahoo()
    for row, adjusted in zip(rows, adj.adjust(rows, 'total_return')):
        row['adjusted_close'] = adjusted['close']
    assert adj.reconcile(rows)['max_error'] < 1e-9
    rows[0]['adjusted_close'] *= 1.05
    report = adj.reconcile(rows)
    assert report['max_error'] == pytest.approx(1 - 1 / 1.05) and report['session'] == DAYS[0]


@pytest.mark.parametrize('change, message', [({'dividend': 60.0}, 'not smaller than the prior close'), ({'split_ratio': -2}, 'invalid corporate action')])
def test_impossible_actions_are_rejected(change, message) -> None:
    rows = bars(RAW, **{'2026-01-08': change})
    with pytest.raises(adj.AdjustmentError, match=message):
        adj.adjust(rows, 'total_return') if 'dividend' in change else adj.extract_actions(rows)


def test_prepare_rows_passes_matching_adjustments_through_and_refuses_to_mix() -> None:
    adjusted = adj.adjust(yahoo(), 'split')
    assert adj.prepare_rows(adjusted, 'test', 'split') == adj.sort_rows(adjusted)
    with pytest.raises(adj.AdjustmentError, match='already split-adjusted'):
        adj.prepare_rows(adjusted, 'TEST', 'raw')
    with pytest.raises(adj.AdjustmentError, match='duplicate session'):
        adj.prepare_rows(yahoo() + yahoo()[:1], 'TEST', 'raw')


def test_bar_feed_requires_actions_to_be_handled() -> None:
    with pytest.raises(MarketDataError, match='corporate actions need an adjustment'):
        list(DailyBarFeed(yahoo(), symbol='TEST'))
    assert len(list(DailyBarFeed(adj.adjust(yahoo(), 'total_return'), symbol='TEST'))) == 6
    raw = adj.adjust(yahoo(), 'raw')
    with pytest.raises(MarketDataError, match='corporate actions'):
        list(DailyBarFeed(raw, symbol='TEST'))
    assert len(list(DailyBarFeed(raw, symbol='TEST', accept_actions=True))) == 6


def test_raw_backtest_splits_shares_and_pays_dividends_in_cash() -> None:
    report = research_backtest(yahoo(), ResearchConfig('TEST', strategy='buy_and_hold', adjustment='raw', initial_cash=10_000))
    held = [snapshot['quantity'] for snapshot in report['snapshots']]
    assert held[1] == 98 and held[2] == 196, 'bought at the Jan 6 open, doubled on the split'
    assert report['metrics']['dividends_received'] == pytest.approx(196.0)
    assert report['snapshots'][4]['dividends'] == pytest.approx(196.0)
    equity = [snapshot['equity'] for snapshot in report['snapshots']]
    assert abs(equity[2] / equity[1] - 51 / 51) < 0.02, 'no fake loss at the split'
    assert report['manifest']['adjustment'] == 'raw'
    assert {action['session'] for action in report['manifest']['corporate_actions']} == {'2026-01-07', '2026-01-09'}


def test_total_return_and_raw_accounting_agree_on_performance() -> None:
    results = {mode: research_backtest(yahoo(), ResearchConfig('TEST', strategy='buy_and_hold', adjustment=mode, initial_cash=1_000_000))
               for mode in ('total_return', 'raw', 'split')}
    tr, raw, split = (results[mode]['metrics']['total_return'] for mode in ('total_return', 'raw', 'split'))
    assert raw == pytest.approx(tr, abs=1e-3), 'cash dividends vs reinvested differ only by the last bar'
    assert split < tr, 'price-only returns ignore the dividend'


def test_strategy_sees_continuous_prices_when_trading_raw() -> None:
    report = research_backtest(alpha(), ResearchConfig('TEST', fast=1, slow=2, adjustment='raw'))
    assert max(report['features']['returns'][1:]) > -0.1, 'the 2-for-1 split must not look like a 50% drop'


def test_quality_reports_gaps_stale_prices_and_unrecorded_splits() -> None:
    rows = bars(RAW)  # as traded, but the split is missing
    report = assess(rows)
    assert report['passed'] and [issue['code'] for issue in report['issues']] == ['possible_unrecorded_split']
    gap = bars(RAW[:2])
    gap[1]['timestamp'] = '2026-01-20T14:30:00+00:00'
    assert assess(gap)['issues'][0]['code'] == 'gap'
    stale = bars([10.0] * 6)
    assert 'stale_price' in [issue['code'] for issue in assess(stale)['issues']]
    broken = bars(RAW)
    broken[3]['close'] = None
    report = assess(broken)
    assert not report['passed'] and report['issues'][0]['sessions'] == [DAYS[3]]


def test_cleaning_drops_unpriced_rows_and_repairs_only_small_range_errors() -> None:
    rows = bars([10.0] * 6)
    rows[1]['close'] = None
    rows[2]['close'], rows[3]['close'] = rows[2]['high'] * 1.001, rows[3]['high'] * 1.05
    kept, dropped = clean(rows)
    assert dropped == [DAYS[1]] and len(kept) == 5
    repaired, sessions = repair_ranges(kept)
    assert sessions == [DAYS[2]] and repaired[1]['high'] == repaired[1]['close']
    assert not assess(repaired)['passed'], 'a 5% range violation is left for a human'


def test_backtest_names_the_symbols_in_mismatched_data(daily_rows) -> None:
    with pytest.raises(ValueError, match='no bars for MSFT; it contains TEST'):
        research_backtest(daily_rows, ResearchConfig('MSFT', strategy='buy_and_hold'))
