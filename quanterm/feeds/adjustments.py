"""Corporate-action adjustment for daily bars: raw, split-adjusted and total-return prices.

Providers deliver prices on different bases. Yahoo's ``close`` is already
split-adjusted (and so are its dividend amounts); Alpha Vantage's
``TIME_SERIES_DAILY_ADJUSTED`` close is as traded. This module derives every
adjustment from the actions themselves, so the result does not depend on how a
provider computed its ``adjusted_close``. The provider's series is used only to
reconcile.

Conventions:
- ``split_ratio`` is new shares per old share on its ex-date (4.0 for a 4-for-1 split).
- ``dividend`` is the cash per share on its ex-date, in the same basis as that row's prices.
- Dividend factor on ex-date t: ``1 - dividend_t / close_{t-1}`` (the CRSP/Yahoo method).
- Factors are back-adjustments: the last row is unchanged and earlier rows are scaled.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone
from math import isfinite, log
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence

MODES = ('raw', 'split', 'total_return')
BASES = ('split_adjusted', 'raw')
PRICE_FIELDS = ('open', 'high', 'low', 'close')
DIVIDEND_KEYS = ('dividend', 'dividends')
SPLIT_KEYS = ('split_ratio', 'split', 'stock_splits')
ADJUSTED_KEYS = ('adjusted_close', 'adj_close')
# Provider price basis, by provider/source name. Unknown sources are inferred from the data.
PROVIDER_BASIS = {'yahoo_finance': 'split_adjusted', 'yahoo_daily': 'split_adjusted', 'Yahoo Finance': 'split_adjusted',
                  'alpha_vantage': 'raw', 'alpha_history': 'raw', 'Alpha Vantage': 'raw'}


class AdjustmentError(ValueError):
    """Corporate actions cannot be applied consistently to these rows."""


@dataclass(frozen=True)
class Action:
    session: date
    dividend: float = 0.0
    split_ratio: float = 1.0

    def as_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {'session': self.session.isoformat()}
        if self.dividend:
            out['dividend'] = self.dividend
        if self.split_ratio != 1.0:
            out['split_ratio'] = self.split_ratio
        return out


@dataclass(frozen=True)
class Factors:
    """Per-row multipliers, aligned with the sorted rows they were computed from."""
    sessions: tuple
    basis: str
    to_split: tuple      # provided prices → split-adjusted prices
    split_after: tuple   # product of split ratios with ex-date after the row
    dividend_after: tuple  # product of dividend factors with ex-date after the row
    actions: tuple

    def price_multiplier(self, index: int, mode: str) -> float:
        """Multiplier from the provided prices to ``mode`` prices for row ``index``."""
        if mode == 'split':
            return self.to_split[index]
        if mode == 'total_return':
            return self.to_split[index] * self.dividend_after[index]
        if mode == 'raw':
            return self.to_split[index] * self.split_after[index]
        raise AdjustmentError(f'adjustment must be one of {", ".join(MODES)}')

    def volume_multiplier(self, index: int, mode: str) -> float:
        # Dividends do not change share counts; only splits rescale volume.
        split_only = self.to_split[index] * (self.split_after[index] if mode == 'raw' else 1.0)
        return 1.0 / split_only


def _number(value: Any) -> Optional[float]:
    if value is None or value == '':
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if isfinite(result) else None


def session_of(row: Mapping[str, Any]) -> date:
    """Session date the same way DailyBarFeed labels it (UTC date of the stamp, or an explicit date)."""
    stamp = row.get('session_date') or row.get('timestamp') or row.get('date') or row.get('close_time')
    if isinstance(stamp, date) and not isinstance(stamp, datetime):
        return stamp
    if isinstance(stamp, datetime):
        moment = stamp
    else:
        text = str(stamp or '').strip()
        if len(text) == 10:
            return date.fromisoformat(text)
        try:
            moment = datetime.fromisoformat(text.replace('Z', '+00:00'))
        except ValueError as exc:
            raise AdjustmentError(f'row has no usable timestamp: {stamp!r}') from exc
    return (moment if moment.tzinfo is None else moment.astimezone(timezone.utc)).date()


def dividend_of(row: Mapping[str, Any]) -> float:
    for key in DIVIDEND_KEYS:
        value = _number(row.get(key))
        if value:
            return value
    return 0.0


def split_of(row: Mapping[str, Any]) -> float:
    for key in SPLIT_KEYS:
        value = _number(row.get(key))
        # 0 is how several providers write "no split".
        if value and value != 1.0:
            return value
    return 1.0


def has_actions(rows: Iterable[Mapping[str, Any]]) -> bool:
    return any(dividend_of(row) or split_of(row) != 1.0 for row in rows)


def sort_rows(rows: Iterable[Mapping[str, Any]], *, strict: bool = False) -> List[Dict[str, Any]]:
    """Rows sorted by session with lower-cased keys, one symbol. Duplicates: last wins, or an error when strict."""
    by_session: Dict[date, Dict[str, Any]] = {}
    symbols = set()
    for raw in rows:
        row = {str(key).lower(): value for key, value in raw.items()}
        if row.get('symbol'):
            symbols.add(str(row['symbol']).strip().upper())
        session = session_of(row)
        if strict and session in by_session:
            raise AdjustmentError(f'duplicate session {session.isoformat()}')
        by_session[session] = row
    if len(symbols) > 1:
        raise AdjustmentError(f'adjust one symbol at a time (got {", ".join(sorted(symbols))})')
    return [by_session[key] for key in sorted(by_session)]


def infer_dividends(rows: Sequence[Mapping[str, Any]], *, tolerance: float = 1e-5) -> List[Dict[str, Any]]:
    """Recover dividends from steps in adjusted_close/close when the provider's events were not captured.

    Applies only when no row carries a dividend field and some rows carry adjusted_close.
    On an ex-date t the factor steps by ``1 - D/close_{t-1}``, so ``D = close_{t-1} * (1 - f_{t-1}/f_t)``.
    Inferred rows are marked ``dividend_source='inferred'``.
    """
    out = [dict(row) for row in rows]
    if any(key in row for row in out for key in DIVIDEND_KEYS) or not any(_number(row.get('adjusted_close', row.get('adj_close'))) for row in out):
        return out
    def factor(row: Mapping[str, Any]) -> Optional[float]:
        adjusted, close = _number(row.get('adjusted_close', row.get('adj_close'))), _number(row.get('close'))
        return adjusted / close if adjusted and close and adjusted > 0 and close > 0 else None
    for previous, row in zip(out, out[1:]):
        before, after = factor(previous), factor(row)
        if before is None or after is None or after <= before * (1 + tolerance):
            continue
        dividend = _number(previous['close']) * (1 - before / after)
        if dividend > 0:
            row['dividend'], row['dividend_source'] = dividend, 'inferred'
    return out


def extract_actions(rows: Iterable[Mapping[str, Any]]) -> List[Action]:
    out = []
    for row in rows:
        dividend, ratio = dividend_of(row), split_of(row)
        if dividend < 0 or ratio <= 0:
            raise AdjustmentError(f'invalid corporate action on {session_of(row)}')
        if dividend or ratio != 1.0:
            out.append(Action(session_of(row), dividend, ratio))
    return sorted(out, key=lambda action: action.session)


def detect_basis(rows: Sequence[Mapping[str, Any]], hint: Optional[str] = None) -> str:
    """'split_adjusted' or 'raw'. Uses the provider hint when known, otherwise the price jump at each split."""
    if hint in BASES:
        return hint
    if hint in PROVIDER_BASIS:
        return PROVIDER_BASIS[hint]
    raw_votes = adjusted_votes = 0
    for previous, row in zip(rows, rows[1:]):
        ratio = split_of(row)
        before, after = _number(previous.get('close')), _number(row.get('close'))
        if ratio == 1.0 or not before or not after or before <= 0 or after <= 0:
            continue
        jump = log(after / before)
        # As traded, a 4-for-1 split shows a ~75% drop; split-adjusted shows no jump.
        if abs(jump + log(ratio)) < abs(jump):
            raw_votes += 1
        else:
            adjusted_votes += 1
    return 'raw' if raw_votes > adjusted_votes else 'split_adjusted'


def compute_factors(rows: Sequence[Mapping[str, Any]], basis: str) -> Factors:
    """Adjustment factors for rows already sorted by session (see ``sort_rows``)."""
    if basis not in BASES:
        raise AdjustmentError(f'price basis must be one of {", ".join(BASES)}')
    n = len(rows)
    splits = [split_of(row) for row in rows]
    if any(ratio <= 0 for ratio in splits):
        raise AdjustmentError('split ratios must be positive')
    # split_after[i]: splits strictly after row i (ex-date j > i rescales rows < j).
    split_after = [1.0] * n
    for i in range(n - 2, -1, -1):
        split_after[i] = split_after[i + 1] * splits[i + 1]
    to_split = [1.0 / split_after[i] if basis == 'raw' else 1.0 for i in range(n)]
    dividend_after = [1.0] * n
    for i in range(n - 2, -1, -1):
        j = i + 1
        dividend = dividend_of(rows[j])
        factor = 1.0
        if dividend:
            if dividend < 0:
                raise AdjustmentError(f'negative dividend on {session_of(rows[j])}')
            prior = _number(rows[i].get('close'))
            if not prior or prior <= 0:
                raise AdjustmentError(f'dividend on {session_of(rows[j])} has no prior close to adjust against')
            # Dividend and prior close in the same (split-adjusted) basis.
            factor = 1.0 - (dividend * to_split[j]) / (prior * to_split[i])
            if not 0 < factor < 1:
                raise AdjustmentError(f'dividend on {session_of(rows[j])} is not smaller than the prior close')
        dividend_after[i] = dividend_after[j] * factor
    return Factors(tuple(session_of(row) for row in rows), basis, tuple(to_split), tuple(split_after), tuple(dividend_after), tuple(extract_actions(rows)))


def adjust(rows: Iterable[Mapping[str, Any]], mode: str = 'total_return', *, basis: Optional[str] = None,
           provider: Optional[str] = None) -> List[Dict[str, Any]]:
    """Return new rows with OHLC and volume on the requested basis.

    Each output row records ``adjustment`` (the mode) and ``price_factor`` (the multiplier
    applied). Provider ``adjusted_close`` is dropped because the output replaces it. Action
    fields are kept and expressed in the output basis: per-share dividends are as paid in
    ``raw`` mode and split-adjusted otherwise.
    """
    if mode not in MODES:
        raise AdjustmentError(f'adjustment must be one of {", ".join(MODES)}')
    ordered = infer_dividends(sort_rows(rows, strict=True))
    if not ordered:
        return []
    factors = compute_factors(ordered, detect_basis(ordered, basis or provider))
    out = []
    for index, row in enumerate(ordered):
        price, volume = factors.price_multiplier(index, mode), factors.volume_multiplier(index, mode)
        item = {key: value for key, value in row.items() if key not in ADJUSTED_KEYS and key not in DIVIDEND_KEYS and key not in SPLIT_KEYS and key != 'dividend_source'}
        for key in PRICE_FIELDS:
            value = _number(row.get(key))
            item[key] = value * price if value is not None else None
        value = _number(row.get('volume'))
        item['volume'] = value * volume if value is not None else row.get('volume')
        dividend, ratio = dividend_of(row), split_of(row)
        if dividend:
            # Amount per share in the output basis: split-adjusted × (raw: undo later splits).
            item['dividend'] = dividend * factors.to_split[index] * (factors.split_after[index] if mode == 'raw' else 1.0)
            if row.get('dividend_source'):
                item['dividend_source'] = row['dividend_source']
        if ratio != 1.0:
            item['split_ratio'] = ratio
        item['adjustment'] = mode
        item['price_factor'] = price
        out.append(item)
    return out


def reconcile(rows: Iterable[Mapping[str, Any]], *, basis: Optional[str] = None, provider: Optional[str] = None) -> Dict[str, Any]:
    """Compare computed total-return factors with the provider's adjusted_close, both normalized to the last row."""
    ordered = sort_rows(rows)
    paired = [(i, _number(row.get('adjusted_close', row.get('adj_close'))), _number(row.get('close'))) for i, row in enumerate(ordered)]
    paired = [(i, adjusted, close) for i, adjusted, close in paired if adjusted and close and adjusted > 0 and close > 0]
    if len(paired) < 2:
        return {'checked': 0, 'max_error': None, 'session': None}
    factors = compute_factors(ordered, detect_basis(ordered, basis or provider))
    last_i, last_adjusted, last_close = paired[-1]
    reference = factors.price_multiplier(last_i, 'total_return')
    worst, worst_at = 0.0, None
    for i, adjusted, close in paired:
        theirs = (adjusted / close) / (last_adjusted / last_close)
        ours = factors.price_multiplier(i, 'total_return') / reference
        error = abs(ours / theirs - 1)
        if error > worst:
            worst, worst_at = error, factors.sessions[i]
    return {'checked': len(paired), 'max_error': worst, 'session': worst_at.isoformat() if worst_at else None}


def prepare_rows(rows: Iterable[Mapping[str, Any]], symbol: str, mode: str, *, provider: Optional[str] = None) -> List[Dict[str, Any]]:
    """One symbol's rows on the requested basis. Rows already adjusted to ``mode`` pass through unchanged."""
    if mode not in MODES:
        raise AdjustmentError(f'adjustment must be one of {", ".join(MODES)}')
    symbol = symbol.strip().upper()
    mine = []
    for raw in rows:
        row = {str(key).lower(): value for key, value in raw.items()}
        if str(row.get('symbol', symbol)).strip().upper() == symbol:
            mine.append(row)
    marked = {row.get('adjustment') or None for row in mine}
    if marked == {mode}:
        return sort_rows(mine, strict=True)
    if marked - {None}:
        raise AdjustmentError(f'rows are already {", ".join(sorted(m for m in marked if m))}-adjusted; use the provider dataset to change the adjustment')
    return adjust(mine, mode, provider=provider)


@dataclass(frozen=True)
class AccountingPlan:
    """What the engine needs to trade raw prices: actions by session, and the scale to the strategy's adjusted view."""
    actions: Dict[date, Action]
    signal_scale: Dict[date, float]
    volume_scale: Dict[date, float]


def accounting_plan(raw_rows: Iterable[Mapping[str, Any]]) -> AccountingPlan:
    """Plan for rows produced by ``adjust(..., 'raw')``: dividends as paid, total-return view for signals."""
    ordered = sort_rows(raw_rows)
    if any(row.get('adjustment') not in (None, 'raw') for row in ordered):
        raise AdjustmentError('accounting needs raw (as-traded) rows')
    factors = compute_factors(ordered, 'raw')
    actions = {action.session: action for action in factors.actions}
    scale = {session: factors.price_multiplier(i, 'total_return') for i, session in enumerate(factors.sessions)}
    volume = {session: factors.volume_multiplier(i, 'split') for i, session in enumerate(factors.sessions)}
    return AccountingPlan(actions, scale, volume)


def summarize(rows: Iterable[Mapping[str, Any]], *, provider: Optional[str] = None) -> Dict[str, Any]:
    """Actions, detected basis and reconciliation for a dataset, for display and provenance."""
    recorded = sort_rows(rows)
    if not recorded:
        return {'basis': None, 'actions': [], 'dividends': 0, 'splits': 0, 'reconciliation': None, 'dividends_inferred': False}
    ordered = infer_dividends(recorded)
    basis = detect_basis(ordered, provider)
    actions = extract_actions(ordered)
    return {
        'basis': basis,
        'actions': [action.as_dict() for action in actions],
        'dividends': sum(1 for action in actions if action.dividend),
        'splits': sum(1 for action in actions if action.split_ratio != 1.0),
        'reconciliation': reconcile(recorded, basis=basis),
        'dividends_inferred': any(row.get('dividend_source') == 'inferred' for row in ordered),
    }
