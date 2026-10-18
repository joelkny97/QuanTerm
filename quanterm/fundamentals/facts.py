"""Normalize reported financial facts and read them point-in-time.

A fact row is one reported value for one period in one filing::

    {'metric': 'revenue', 'start': '2025-03-30', 'end': '2025-06-28', 'period': 'Q',
     'fy': 2025, 'fp': 'Q3', 'value': 9.4e10, 'unit': 'USD', 'form': '10-Q',
     'filed': '2025-08-01', 'accession': '...', 'concept': 'Revenues', 'derived': False}

The same period appears once per filing that reports it, so restatements are
kept and point-in-time reads use only the versions filed before each date.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

import re

import numpy as np
import pandas as pd


@dataclass(frozen=True)
class Metric:
    key: str
    label: str
    concepts: Tuple[str, ...]  # 'taxonomy:Tag' (us-gaap, ifrs-full, dei) or a bare us-gaap tag, in priority order
    unit: str                  # USD | USD/shares | shares — USD stands for any reporting currency
    kind: str                  # flow (summed over periods) | stock (balance at a date)
    statement: str             # income | balance | cash_flow | per_share | shares


METRICS: Dict[str, Metric] = {m.key: m for m in (
    Metric('revenue', 'Revenue', ('RevenueFromContractWithCustomerExcludingAssessedTax', 'Revenues', 'SalesRevenueNet',
                                  'RevenueFromContractWithCustomerIncludingAssessedTax', 'SalesRevenueGoodsNet', 'ifrs-full:Revenue'), 'USD', 'flow', 'income'),
    Metric('gross_profit', 'Gross profit', ('GrossProfit', 'ifrs-full:GrossProfit'), 'USD', 'flow', 'income'),
    Metric('operating_income', 'Operating income', ('OperatingIncomeLoss', 'ifrs-full:ProfitLossFromOperatingActivities'), 'USD', 'flow', 'income'),
    Metric('net_income', 'Net income', ('NetIncomeLoss', 'ProfitLoss', 'NetIncomeLossAvailableToCommonStockholdersBasic',
                                          'ifrs-full:ProfitLossAttributableToOwnersOfParent', 'ifrs-full:ProfitLoss'), 'USD', 'flow', 'income'),
    Metric('research_development', 'R&D expense', ('ResearchAndDevelopmentExpense', 'ifrs-full:ResearchAndDevelopmentExpense'), 'USD', 'flow', 'income'),
    Metric('eps_diluted', 'EPS (diluted)', ('EarningsPerShareDiluted', 'EarningsPerShareBasicAndDiluted', 'ifrs-full:DilutedEarningsLossPerShare'), 'USD/shares', 'flow', 'per_share'),
    Metric('eps_basic', 'EPS (basic)', ('EarningsPerShareBasic', 'EarningsPerShareBasicAndDiluted', 'ifrs-full:BasicEarningsLossPerShare'), 'USD/shares', 'flow', 'per_share'),
    Metric('dividends_per_share', 'Dividends per share', ('CommonStockDividendsPerShareDeclared', 'CommonStockDividendsPerShareCashPaid'), 'USD/shares', 'flow', 'per_share'),
    Metric('operating_cash_flow', 'Operating cash flow', ('NetCashProvidedByUsedInOperatingActivities', 'NetCashProvidedByUsedInOperatingActivitiesContinuingOperations',
                                                          'ifrs-full:CashFlowsFromUsedInOperatingActivities'), 'USD', 'flow', 'cash_flow'),
    Metric('capex', 'Capital expenditure', ('PaymentsToAcquirePropertyPlantAndEquipment', 'PaymentsToAcquireProductiveAssets',
                                          'ifrs-full:PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities'), 'USD', 'flow', 'cash_flow'),
    Metric('total_assets', 'Total assets', ('Assets', 'ifrs-full:Assets'), 'USD', 'stock', 'balance'),
    Metric('current_assets', 'Current assets', ('AssetsCurrent', 'ifrs-full:CurrentAssets'), 'USD', 'stock', 'balance'),
    Metric('total_liabilities', 'Total liabilities', ('Liabilities', 'ifrs-full:Liabilities'), 'USD', 'stock', 'balance'),
    Metric('current_liabilities', 'Current liabilities', ('LiabilitiesCurrent', 'ifrs-full:CurrentLiabilities'), 'USD', 'stock', 'balance'),
    Metric('long_term_debt', 'Long-term debt', ('LongTermDebtNoncurrent', 'LongTermDebt'), 'USD', 'stock', 'balance'),
    Metric('cash', 'Cash & equivalents', ('CashAndCashEquivalentsAtCarryingValue', 'CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents', 'ifrs-full:CashAndCashEquivalents'), 'USD', 'stock', 'balance'),
    Metric('equity', "Shareholders' equity", ('StockholdersEquity', 'StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest',
                                              'ifrs-full:EquityAttributableToOwnersOfParent', 'ifrs-full:Equity'), 'USD', 'stock', 'balance'),
    Metric('shares_outstanding', 'Shares outstanding', ('dei:EntityCommonStockSharesOutstanding', 'CommonStockSharesOutstanding'), 'shares', 'stock', 'shares'),
    Metric('diluted_shares', 'Diluted weighted shares', ('WeightedAverageNumberOfDilutedSharesOutstanding',), 'shares', 'flow', 'shares'),
)}
PER_SHARE = {key for key, metric in METRICS.items() if metric.unit == 'USD/shares'}
SHARE_COUNTS = {key for key, metric in METRICS.items() if metric.unit == 'shares'}
# Averages are not summed over four quarters: their trailing value is the latest quarter.
AVERAGES = {'diluted_shares'}


def _period(start: Optional[str], end: str) -> Optional[str]:
    if not start:
        return 'I'
    days = (date.fromisoformat(end) - date.fromisoformat(start)).days + 1
    for label, low, high in (('Q', 80, 100), ('6M', 170, 190), ('9M', 260, 285), ('FY', 350, 380)):
        if low <= days <= high:
            return label
    return None


def _matching_units(units: Mapping[str, Any], wanted: str) -> Iterable[Tuple[str, list]]:
    """Units of a concept that fit the metric: any ISO currency for money, '<CCY>/shares' for per-share values."""
    pattern = {'USD': r'[A-Z]{3}', 'USD/shares': r'[A-Z]{3}/shares', 'shares': r'shares'}[wanted]
    return ((name, items) for name, items in units.items() if re.fullmatch(pattern, name))


def _concept(facts: Mapping[str, Any], name: str) -> Optional[Mapping[str, Any]]:
    taxonomy, _, tag = name.rpartition(':')
    return facts.get(taxonomy or 'us-gaap', {}).get(tag)


def normalize_sec(company_facts: Mapping[str, Any], metrics: Optional[Iterable[str]] = None) -> List[Dict[str, Any]]:
    """SEC ``companyfacts`` JSON → fact rows, with Q4 derived for flow metrics (FY minus nine-month YTD)."""
    facts = company_facts.get('facts', {})
    out: List[Dict[str, Any]] = []
    for key in metrics or METRICS:
        metric = METRICS[key]
        by_period: Dict[Tuple[Optional[str], str], Tuple[int, List[Dict[str, Any]]]] = {}
        for priority, name in enumerate(metric.concepts):
            concept = _concept(facts, name)
            if not concept:
                continue
            for unit, item in ((unit, item) for unit, items in _matching_units(concept.get('units', {}), metric.unit) for item in items):
                period = _period(item.get('start'), item['end'])
                if period is None or item.get('val') is None or not item.get('filed'):
                    continue
                row = {'metric': key, 'start': item.get('start'), 'end': item['end'], 'period': period, 'fy': item.get('fy'), 'fp': item.get('fp'),
                       'value': float(item['val']), 'unit': unit, 'form': item.get('form'), 'filed': item['filed'],
                       'accession': item.get('accn'), 'concept': name.rpartition(':')[2], 'derived': False}
                slot = (row['start'], row['end'])
                best = by_period.get(slot)
                if best is None or priority < best[0]:
                    by_period[slot] = (priority, [row])
                elif priority == best[0]:
                    best[1].append(row)
        rows = _dedupe(row for _, group in by_period.values() for row in group)
        if metric.kind == 'flow' and key not in AVERAGES:
            rows.extend(_derive_q4(rows))
        out.extend(row for row in rows if row['period'] in ('Q', 'FY', 'I'))
    return sorted(out, key=lambda row: (row['metric'], row['end'], row['filed']))


def _dedupe(rows: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    seen, out = set(), []
    for row in rows:
        key = (row['start'], row['end'], row['filed'], row['value'])
        if key not in seen:
            seen.add(key)
            out.append(row)
    return out


def _latest_known(rows: Sequence[Dict[str, Any]], start: Optional[str], end: str, filed: str) -> Optional[Dict[str, Any]]:
    known = [row for row in rows if row['start'] == start and row['end'] == end and row['filed'] <= filed]
    return max(known, key=lambda row: row['filed']) if known else None


def _derive_q4(rows: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Q4 = FY − 9M (same fiscal start), or FY − Q1 − Q2 − Q3, using versions known when the FY figure was filed."""
    derived = []
    quarters = {(row['start'], row['end']) for row in rows if row['period'] == 'Q'}
    nine = [row for row in rows if row['period'] == '9M']
    for annual in (row for row in rows if row['period'] == 'FY'):
        fiscal_start, fiscal_end = annual['start'], annual['end']
        if any(end == fiscal_end for _, end in quarters):
            continue  # the company reported Q4 directly
        ytd = next((_latest_known(rows, n['start'], n['end'], annual['filed']) for n in nine if n['start'] == fiscal_start), None)
        if ytd is not None:
            q4_start, value = (date.fromisoformat(ytd['end']) + timedelta(days=1)).isoformat(), annual['value'] - ytd['value']
        else:
            inside = sorted((s, e) for s, e in quarters if s >= fiscal_start and e < fiscal_end)
            if len(inside) != 3:
                continue
            parts = [_latest_known(rows, s, e, annual['filed']) for s, e in inside]
            if any(part is None for part in parts):
                continue
            q4_start, value = (date.fromisoformat(inside[-1][1]) + timedelta(days=1)).isoformat(), annual['value'] - sum(part['value'] for part in parts)
        if _period(q4_start, fiscal_end) != 'Q':
            continue
        derived.append({**annual, 'start': q4_start, 'period': 'Q', 'fp': 'Q4', 'value': value, 'derived': True})
    return _dedupe(derived)


def latest_versions(rows: Iterable[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    """The most recently filed value for each (metric, period): today's view of history."""
    best: Dict[Tuple[str, Optional[str], str], Dict[str, Any]] = {}
    for row in rows:
        key = (row['metric'], row['start'], row['end'])
        if key not in best or row['filed'] >= best[key]['filed']:
            best[key] = dict(row)
    return sorted(best.values(), key=lambda row: (row['metric'], row['end']))


def _ttm(latest: Dict[Tuple[Optional[str], str], Tuple[str, float]], average: bool) -> Optional[float]:
    quarters = sorted(((date.fromisoformat(end), date.fromisoformat(start), value) for (start, end), (_, value) in latest.items()
                       if start and _period(start, end) == 'Q'), reverse=True)
    if not quarters:
        return None
    if average:
        return quarters[0][2]
    chosen = [quarters[0]]
    for end, start, value in quarters[1:]:
        if len(chosen) == 4:
            break
        gap = (chosen[-1][1] - end).days
        if 0 <= gap <= 7:
            chosen.append((end, start, value))
    return sum(value for _, _, value in chosen) if len(chosen) == 4 else None


def point_in_time(rows: Iterable[Mapping[str, Any]], metric: str, index: pd.DatetimeIndex, *, how: str = 'auto',
                  lag_days: int = 1, splits: Sequence[Tuple[date, float]] = (), estimated_lag: Optional[Mapping[str, int]] = None) -> pd.Series:
    """Value of ``metric`` known at each date of ``index`` (UTC session dates).

    how: 'quarter' (latest quarter), 'annual' (latest fiscal year), 'ttm' (sum of the four latest
    consecutive quarters, falling back to the fiscal year when it is the latest period), 'instant'
    (latest balance), or 'auto' (ttm for flows, instant for stocks).

    A value filed on day D is usable from D + ``lag_days``. Per-share values and share counts are
    rescaled for splits after their filing date, so they stay comparable with as-traded prices.
    """
    spec = METRICS[metric]
    if how == 'auto':
        how = 'instant' if spec.kind == 'stock' else 'ttm'
    wanted = {'quarter': ('Q',), 'annual': ('FY',), 'ttm': ('Q', 'FY'), 'instant': ('I',)}[how]
    candidates = sorted((row for row in rows if row['metric'] == metric and row['period'] in wanted), key=lambda row: row['filed'])
    if index.tz is None:
        index = index.tz_localize('UTC')
    if not candidates:
        return pd.Series(np.nan, index=index, name=metric)
    def available(row: Mapping[str, Any]) -> date:
        return date.fromisoformat(row['filed']) + timedelta(days=lag_days)
    split_days = sorted((day, ratio) for day, ratio in splits if ratio != 1.0)
    moments = sorted({available(row) for row in candidates} | {day for day, _ in split_days})
    values, at = [], []
    pointer, latest = 0, {}
    for moment in moments:
        while pointer < len(candidates) and available(candidates[pointer]) <= moment:
            row = candidates[pointer]
            latest[(row['start'], row['end'])] = (row['filed'], row['value'])
            pointer += 1
        if not latest:
            continue
        scaled = {key: (filed, _split_scale(value, filed, moment, split_days, metric)) for key, (filed, value) in latest.items()}
        if how == 'ttm':
            value = _ttm(scaled, metric in AVERAGES)
            annual = max(((end, v) for (start, end), (_, v) in scaled.items() if start and _period(start, end) == 'FY'), default=None)
            quarter_end = max((end for (start, end) in scaled if start and _period(start, end) == 'Q'), default='')
            if annual and annual[0] >= quarter_end:
                value = annual[1]  # the fiscal year is the most recent complete trailing year
        else:
            value = scaled[max(scaled, key=lambda key: key[1])][1]
        at.append(pd.Timestamp(moment, tz='UTC'))
        values.append(np.nan if value is None else value)
    series = pd.Series(values, index=pd.DatetimeIndex(at), name=metric)
    series = series[~series.index.duplicated(keep='last')]
    return series.reindex(series.index.union(index)).ffill().reindex(index)


def _split_scale(value: float, filed: str, moment: date, splits: Sequence[Tuple[date, float]], metric: str) -> float:
    if metric not in PER_SHARE and metric not in SHARE_COUNTS:
        return value
    factor = 1.0
    reported = date.fromisoformat(filed)
    for day, ratio in splits:
        if reported < day <= moment:
            factor *= ratio
    return value / factor if metric in PER_SHARE else value * factor


def statement_table(rows: Iterable[Mapping[str, Any]], *, period: str = 'Q', limit: int = 12) -> Dict[str, Any]:
    """Today's values by fiscal period (restated where revised); ``filed`` is when each period was first published."""
    rows = list(rows)
    current = latest_versions(rows)
    wanted = ('I',) if period == 'I' else (period, 'I')
    ends = sorted({row['end'] for row in current if row['period'] == period}, reverse=True)[:limit]
    table: Dict[str, List[Optional[float]]] = {}
    derived: Dict[str, List[bool]] = {}
    for key, metric in METRICS.items():
        kind = 'I' if metric.kind == 'stock' else period
        if kind not in wanted:
            continue
        by_end = {row['end']: row for row in current if row['metric'] == key and row['period'] == kind}
        # Balances are reported at each period end; match them to the flow period ends.
        values = [by_end.get(end) for end in ends]
        if not any(values):
            continue
        table[key] = [row['value'] if row else None for row in values]
        derived[key] = [bool(row and row.get('derived')) for row in values]
    # fy/fp describe the filing; a period's own label comes from the filing that first reported it.
    fiscal: Dict[str, Tuple[str, str]] = {}
    for row in rows:
        if row['period'] == period and (row['end'] not in fiscal or row['filed'] < fiscal[row['end']][0]):
            fiscal[row['end']] = (row['filed'], f"{row.get('fp') or ''} {row.get('fy') or ''}".strip())
    filed = {end: first for end, (first, _) in fiscal.items()}
    fiscal = {end: label for end, (_, label) in fiscal.items()}
    return {'period': period, 'ends': ends, 'labels': [fiscal.get(end, end) for end in ends], 'filed': [filed.get(end) for end in ends],
            'metrics': table, 'derived': derived}
