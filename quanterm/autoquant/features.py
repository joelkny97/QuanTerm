"""Stage ``feature_build`` (a gate): compute candidate features, then screen them in-sample.

Features are the ``metrics.PRESETS`` block pipelines evaluated per symbol on the cleaned
frames (company data loaded point in time when a preset needs it). Screening is
deterministic and uses **only the in-sample window** — the first ``in_sample_fraction`` of
each symbol's history — so the out-of-sample window the backtest gate judges is never seen
by feature selection or optimization:

- coverage: at least 80% of in-sample rows have a value;
- variance: not constant;
- signal: the Spearman information coefficient (IC) against the ``feature_horizon``-session
  forward return, pooled across symbols, with a t-statistic on the *effective* sample size
  (observations ÷ horizon, because forward returns overlap); keep ``|t| ≥ feature_min_t``;
- redundancy: greedily drop a feature correlated above 0.9 with a stronger one.

Before evaluating, a run as of today refreshes the live snapshots its palette reads (options
chains, news/social items) through ``freshness.refresh_live``, so today's row is current.

The number of features tried is recorded for the backtest gate's multiple-testing correction.
The gate fails when no feature survives: a research verdict, not an error.
"""
from __future__ import annotations

import math
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

from quanterm.research import blocks

from .artifacts import json_safe
from .data import frame_to_rows, split_point
from .freshness import LIVE_FAMILIES, is_live, refresh_live
from .metrics import catalog
from .stages import FAILED, PASSED, StageContext, StageOutcome

MIN_COVERAGE = 0.8
MAX_REDUNDANCY = 0.9
CompanyLoader = Callable[[str, pd.DatetimeIndex, Mapping[str, set], List[Dict[str, Any]]], pd.DataFrame]


def default_company(symbol: str, index: pd.DatetimeIndex, need: Mapping[str, set], rows: List[Dict[str, Any]]) -> pd.DataFrame:
    from quanterm.research.company import company_frame
    return company_frame(symbol, index, need, price_rows=rows)


def evaluate_presets(presets: Sequence[Dict[str, Any]], frame: pd.DataFrame, symbol: str, company: Optional[CompanyLoader]) -> Tuple[Dict[str, pd.Series], Dict[str, str]]:
    values: Dict[str, pd.Series] = {}
    unavailable: Dict[str, str] = {}
    pipelines = {preset['name']: blocks.validate(preset['pipeline']) for preset in presets}
    need: Dict[str, set] = {'metrics': set(), 'events': set(), 'options': set(), 'news': set()}
    for pipeline in pipelines.values():
        for key, items in blocks.company_needs(pipeline).items():
            need[key] |= items
    panel: Dict[str, pd.DataFrame] = {}
    if any(need.values()):
        try:
            panel[blocks.COMPANY_KEY] = company(symbol, frame.index, need, frame_to_rows(symbol, frame)) if company else None
        except Exception as exc:
            reason = f'company data unavailable ({type(exc).__name__})'
            for name, pipeline in pipelines.items():
                if any(blocks.company_needs(pipeline).values()):
                    unavailable[name] = reason
        if panel.get(blocks.COMPANY_KEY) is None:
            panel.pop(blocks.COMPANY_KEY, None)
    for name, pipeline in pipelines.items():
        if name in unavailable:
            continue
        try:
            series = blocks.evaluate(pipeline, frame, panel)[pipeline['score']].astype(float)
        except (ValueError, KeyError) as exc:
            unavailable[name] = str(exc)[:160]
            continue
        if series.notna().sum() == 0:
            unavailable[name] = 'no values (no history captured yet)'
            continue
        values[name] = series
    return values, unavailable


def information(feature: pd.Series, forward: pd.Series) -> Tuple[Optional[float], int]:
    aligned = pd.concat([feature, forward], axis=1).dropna()
    if len(aligned) < 30 or aligned.iloc[:, 0].nunique() < 3:
        return None, len(aligned)
    ic = aligned.iloc[:, 0].corr(aligned.iloc[:, 1], method='spearman')
    return (float(ic) if np.isfinite(ic) else None), len(aligned)


def screen(values: Dict[str, Dict[str, pd.Series]], forward: Dict[str, pd.Series], splits: Dict[str, pd.Timestamp], *,
           horizon: int, min_t: float, max_selected: int) -> Tuple[List[Dict[str, Any]], Dict[str, Dict[str, Any]]]:
    tested: Dict[str, Dict[str, Any]] = {}
    pooled: Dict[str, pd.Series] = {}
    for name, by_symbol in values.items():
        weighted, total, coverage, pieces = 0.0, 0, [], {}
        for symbol, series in by_symbol.items():
            in_sample = series[series.index < splits[symbol]]
            coverage.append(float(in_sample.notna().mean()) if len(in_sample) else 0.0)
            ic, n = information(in_sample, forward[symbol][forward[symbol].index < splits[symbol]])
            if ic is not None:
                weighted, total = weighted + ic * n, total + n
            pieces[symbol] = in_sample
        ic = weighted / total if total else None
        effective = total / horizon
        t = ic * math.sqrt(max(effective - 2, 1)) / math.sqrt(max(1 - ic * ic, 1e-9)) if ic is not None else None
        pooled[name] = pd.concat(pieces)  # (symbol, date) index, so redundancy compares the same rows
        reasons = []
        cover = float(np.mean(coverage)) if coverage else 0.0
        if cover < MIN_COVERAGE:
            reasons.append(f'covers {cover:.0%} of in-sample rows')
        if not pooled[name].std(skipna=True) > 0:
            reasons.append('constant')
        if t is None:
            reasons.append('too few observations for an IC')
        elif abs(t) < min_t:
            reasons.append(f'|t| {abs(t):.2f} < {min_t:g}')
        tested[name] = json_safe({'ic': ic, 't': t, 'observations': total, 'coverage': cover, 'reasons': reasons})
    candidates = sorted((name for name, item in tested.items() if not item['reasons']), key=lambda name: -abs(tested[name]['t']))
    selected: List[str] = []
    for name in candidates:
        redundant = next((kept for kept in selected if abs(pooled[name].corr(pooled[kept])) > MAX_REDUNDANCY), None)
        if redundant:
            tested[name]['reasons'] = [f'redundant with {redundant} (|corr| > {MAX_REDUNDANCY})']
            continue
        selected.append(name)
        if len(selected) >= max_selected:
            break
    return [{'name': name, **tested[name]} for name in selected], tested


def feature_build(company: Optional[CompanyLoader] = default_company,
                  refresher: Optional[Callable[[Any], Any]] = None) -> Callable[[StageContext], StageOutcome]:
    """``refresher(store)`` returns the live-snapshot refresher (``freshness.default_refresher``); None skips refreshing."""
    def run(context: StageContext) -> StageOutcome:
        config = context.config
        usable = context.outputs['stat_gate']['usable']
        clean = context.outputs['qc_gate']['passed']
        palette = catalog(config['feature_universes'])
        if context.agents is not None:
            palette = context.agents.choose_features(palette, context)
        live = {}
        families = [preset['universe'] for preset in palette]
        if refresher is not None and config.get('refresh_live_data', True) and is_live(context.as_of) and set(families) & set(LIVE_FAMILIES):
            live = refresh_live(usable, families, refresher(context.store))
        horizon = int(config['feature_horizon'])
        frames = {symbol: context.artifacts.open(clean[symbol]['artifact']) for symbol in usable}
        splits = {symbol: split_point(frame, float(config['in_sample_fraction'])) for symbol, frame in frames.items()}
        forward = {symbol: frame['close'].shift(-horizon) / frame['close'] - 1 for symbol, frame in frames.items()}
        values: Dict[str, Dict[str, pd.Series]] = {}
        unavailable: Dict[str, Dict[str, str]] = {}
        for symbol, frame in frames.items():
            found, missing = evaluate_presets(palette, frame, symbol, company)
            for name, series in found.items():
                values.setdefault(name, {})[symbol] = series
            for name, reason in missing.items():
                unavailable.setdefault(name, {})[symbol] = reason
        selected, tested = screen(values, forward, splits, horizon=horizon, min_t=float(config['feature_min_t']), max_selected=int(config['feature_max_selected']))
        matrix = pd.concat([pd.DataFrame({'symbol': symbol, **{name: values[name][symbol] for name in values if symbol in values[name]},
                                          'forward_return': forward[symbol]}) for symbol in frames])
        handle = context.artifacts.put(matrix, 'features')
        by_name = {preset['name']: preset for preset in palette}
        output = {'artifact': handle.id, 'tried': len(values), 'palette': [preset['name'] for preset in palette], 'tested': tested, 'live_refresh': live,
                  'unavailable': unavailable, 'splits': {symbol: split.date().isoformat() for symbol, split in splits.items()}, 'horizon': horizon,
                  'selected': [{**item, 'universe': by_name[item['name']]['universe'], 'label': by_name[item['name']]['label'],
                                'pipeline': by_name[item['name']]['pipeline']} for item in selected]}
        if not selected:
            best = sorted(((name, item) for name, item in tested.items() if item.get('t') is not None), key=lambda pair: -abs(pair[1]['t']))[:1]
            detail = f"; strongest was {best[0][0]} (t = {best[0][1]['t']:.2f})" if best else ''
            return StageOutcome(FAILED, f'no feature carried in-sample signal among {len(values)} tried{detail}', output=output, artifacts=(handle.id,))
        names = ', '.join(f"{item['name']} (IC {item['ic']:+.3f}, t {item['t']:+.1f})" for item in selected)
        return StageOutcome(PASSED, f'selected {len(selected)} of {len(values)} feature(s): {names}', output=output, artifacts=(handle.id,))
    return run
