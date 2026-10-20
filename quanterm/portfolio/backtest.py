"""Multi-asset portfolio backtests: target weights across a universe, rebalanced on a schedule.

A strategy returns a weights table (sessions × symbols) using data up to each
session. Weights are decided at a rebalance session's close and filled at the
next session's open (sells before buys, integer shares, commission and
slippage), then held (drifting with prices) until the next rebalance. The same
prefix causality check as single-instrument backtests guards the weights.

Prices are total-return adjusted by default (``split`` for price return); the
universe must trade on one exchange time zone so session dates line up.
"""
from __future__ import annotations

import hashlib
import json
import math
from datetime import date, timedelta
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

from quanterm.analytics import drawdown_series, performance_metrics

Progress = Callable[[float, str], None]
BUILTINS = {
    'equal_weight': {'label': 'Equal weight', 'params': {}},
    'momentum': {'label': 'Momentum: top N by trailing return', 'params': {'lookback': 126, 'skip': 21, 'top_n': 5, 'short_bottom': False}},
    'low_volatility': {'label': 'Low volatility: N calmest names', 'params': {'window': 63, 'top_n': 5}},
    'inverse_volatility': {'label': 'Inverse volatility (risk parity)', 'params': {'window': 63}},
}
REBALANCE = ('daily', 'weekly', 'monthly', 'quarterly')
MAX_UNIVERSE = 30


# Validation -----------------------------------------------------------------------------------

def _number(payload: Mapping[str, Any], key: str, default: float, low: float, high: float) -> float:
    value = payload.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not low <= value <= high:
        raise ValueError(f'{key} must be between {low:g} and {high:g}')
    return float(value)


def validate(payload: Any) -> Dict[str, Any]:
    from quanterm.core.instruments import lookup, validate_symbol
    if not isinstance(payload, dict):
        raise ValueError('expected a JSON object')
    universe = payload.get('universe')
    if not isinstance(universe, list) or not 2 <= len(universe) <= MAX_UNIVERSE:
        raise ValueError(f'choose 2–{MAX_UNIVERSE} symbols for the universe')
    symbols = list(dict.fromkeys(validate_symbol(symbol) for symbol in universe))
    if len(symbols) < 2:
        raise ValueError('the universe needs at least two different symbols')
    zones = {lookup(symbol).timezone for symbol in symbols}
    if len(zones) > 1:
        raise ValueError(f'mixing exchange time zones ({", ".join(sorted(zones))}) is not supported yet; use one market per portfolio')
    strategy = payload.get('strategy') or {'kind': 'equal_weight'}
    if not isinstance(strategy, dict):
        raise ValueError('strategy must be an object')
    kind = strategy.get('kind')
    if kind == 'custom':
        from quanterm.sdk import loader
        cls = loader.get(strategy.get('key'))
        if getattr(cls, 'kind', 'single') != 'portfolio':
            raise ValueError(f'{strategy.get("key")} is a single-instrument strategy; portfolio backtests need a PortfolioStrategy module')
        params = strategy.get('params') or {}
        cls.build_params(params)
        strategy = {'kind': 'custom', 'key': strategy['key'], 'params': params}
    elif kind in BUILTINS:
        params = {**BUILTINS[kind]['params'], **(strategy.get('params') or {})}
        unknown = set(params) - set(BUILTINS[kind]['params'])
        if unknown:
            raise ValueError(f'unknown {kind} parameters: {", ".join(sorted(unknown))}')
        for name, value in params.items():
            default = BUILTINS[kind]['params'][name]
            if isinstance(default, bool):
                if not isinstance(value, bool):
                    raise ValueError(f'{name} must be true or false')
            elif type(value) is not int or not 1 <= value <= 1000:
                raise ValueError(f'{name} must be a whole number between 1 and 1000')
        if 'top_n' in params and params['top_n'] > len(symbols):
            raise ValueError('top_n cannot exceed the universe size')
        strategy = {'kind': kind, 'params': params}
    else:
        raise ValueError(f'strategy kind must be one of {", ".join([*BUILTINS, "custom"])}')
    rebalance = payload.get('rebalance', 'monthly')
    if rebalance not in REBALANCE:
        raise ValueError(f'rebalance must be one of {", ".join(REBALANCE)}')
    adjustment = payload.get('adjustment', 'total_return')
    if adjustment not in ('total_return', 'split'):
        raise ValueError('portfolio backtests use total_return or split prices')
    end = payload.get('end') or date.today().isoformat()
    start = payload.get('start') or (date.fromisoformat(end) - timedelta(days=5 * 365)).isoformat()
    if date.fromisoformat(start) >= date.fromisoformat(end):
        raise ValueError('start must be before end')
    allow_short = payload.get('allow_short', False)
    if not isinstance(allow_short, bool):
        raise ValueError('allow_short must be true or false')
    benchmark = payload.get('benchmark')
    return {'universe': symbols, 'strategy': strategy, 'rebalance': rebalance, 'start': start, 'end': end, 'adjustment': adjustment,
            'initial_cash': _number(payload, 'initial_cash', 100000.0, 1000, 1e10), 'commission_bps': _number(payload, 'commission_bps', 5.0, 0, 1000),
            'slippage_bps': _number(payload, 'slippage_bps', 5.0, 0, 1000), 'max_weight': _number(payload, 'max_weight', 1.0, 0.01, 1.0),
            'gross_limit': _number(payload, 'gross_limit', 1.0, 0.1, 2.0), 'allow_short': allow_short,
            'borrow_bps': _number(payload, 'borrow_bps', 0.0, 0, 10000), 'benchmark': validate_symbol(benchmark) if benchmark else None,
            'datasets': payload.get('datasets') if isinstance(payload.get('datasets'), dict) else {}}


# Strategies -----------------------------------------------------------------------------------

def builtin_weights(kind: str, params: Mapping[str, Any], close: pd.DataFrame, allow_short: bool) -> pd.DataFrame:
    returns = close.pct_change(fill_method=None)
    available = close.notna()
    if kind == 'equal_weight':
        return available.astype(float).div(available.sum(axis=1).replace(0, np.nan), axis=0)
    if kind == 'momentum':
        score = close.shift(params['skip']) / close.shift(params['lookback']) - 1
        rank = score.rank(axis=1, ascending=False, method='first')
        long = (rank <= params['top_n']).astype(float).where(score.notna(), 0.0)
        weights = long.div(long.sum(axis=1).replace(0, np.nan), axis=0)
        if params['short_bottom'] and allow_short:
            worst = score.rank(axis=1, ascending=True, method='first')
            short = (worst <= params['top_n']).astype(float).where(score.notna(), 0.0)
            weights = 0.5 * weights.fillna(0) - 0.5 * short.div(short.sum(axis=1).replace(0, np.nan), axis=0).fillna(0)
        # Undefined until enough names have a full lookback to rank.
        return weights.mask(score.notna().sum(axis=1) < params['top_n'])
    vol = returns.rolling(params['window']).std()
    if kind == 'low_volatility':
        rank = vol.rank(axis=1, ascending=True, method='first')
        chosen = (rank <= params['top_n']).astype(float).where(vol.notna(), 0.0)
        return chosen.div(chosen.sum(axis=1).replace(0, np.nan), axis=0).mask(vol.notna().sum(axis=1) < params['top_n'])
    inverse = (1 / vol).replace([np.inf, -np.inf], np.nan)
    return inverse.div(inverse.sum(axis=1).replace(0, np.nan), axis=0)


def strategy_weights(spec: Mapping[str, Any], panel_frames: Mapping[str, pd.DataFrame], close: pd.DataFrame, allow_short: bool) -> Tuple[Callable[[int], pd.DataFrame], str]:
    """Return weights(end) → weights for the first ``end`` sessions, and a label."""
    if spec['kind'] == 'custom':
        from quanterm.sdk import Panel, loader
        cls = loader.get(spec['key'])
        primary = close.columns[0]

        def run(end: int) -> pd.DataFrame:
            frames = {symbol: frame.iloc[:end] for symbol, frame in panel_frames.items()}
            result = cls(cls.build_params(spec['params'])).weights(Panel(frames, primary))
            if not isinstance(result, pd.DataFrame):
                raise ValueError('portfolio weights must be a pandas DataFrame (sessions × symbols)')
            return result.reindex(index=close.index[:end], columns=close.columns)
        return run, cls.name or cls.__name__
    return (lambda end: builtin_weights(spec['kind'], spec['params'], close.iloc[:end], allow_short)), BUILTINS[spec['kind']]['label']


def causal_weights(run: Callable[[int], pd.DataFrame], n: int, cuts: Sequence[float] = (0.25, 0.5, 0.75, 0.9)) -> pd.DataFrame:
    full = run(n)
    for fraction in cuts:
        end = int(n * fraction)
        if end < 2:
            continue
        prefix = run(end).to_numpy(dtype=float)
        if not np.allclose(prefix, full.iloc[:end].to_numpy(dtype=float), rtol=1e-9, atol=1e-12, equal_nan=True):
            raise ValueError('the strategy\'s weights for earlier sessions changed when later sessions were added (lookahead); '
                             'weights must use only data up to each session')
    return full


def constrain(weights: pd.DataFrame, *, max_weight: float, gross_limit: float, allow_short: bool) -> pd.DataFrame:
    w = weights.astype(float)
    if not allow_short:
        w = w.clip(lower=0)
    w = w.clip(lower=-max_weight, upper=max_weight)
    gross = w.abs().sum(axis=1)
    scale = (gross_limit / gross).where(gross > gross_limit, 1.0)
    return w.mul(scale, axis=0)


def rebalance_mask(index: pd.DatetimeIndex, rule: str) -> np.ndarray:
    """True on the last session of each period (decide at that close, trade at the next open)."""
    if rule == 'daily':
        return np.ones(len(index), dtype=bool)
    keys = {'weekly': lambda d: (d.isocalendar()[0], d.isocalendar()[1]), 'monthly': lambda d: (d.year, d.month),
            'quarterly': lambda d: (d.year, (d.month - 1) // 3)}[rule]
    periods = [keys(day) for day in index]
    return np.array([i == len(periods) - 1 or periods[i] != periods[i + 1] for i in range(len(periods))])


# Simulation ------------------------------------------------------------------------------------

def simulate(weights: pd.DataFrame, opens: pd.DataFrame, closes: pd.DataFrame, mask: np.ndarray, config: Mapping[str, Any]) -> Dict[str, Any]:
    symbols = list(closes.columns)
    cash = config['initial_cash']
    shares = {symbol: 0 for symbol in symbols}
    marks = closes.ffill()
    commission, slippage = config['commission_bps'] / 10000, config['slippage_bps'] / 10000
    borrow = config['borrow_bps'] / 10000 / 252
    equity_curve, holdings, fills = [], [], []
    net_curve, gross_curve = [], []
    pnl = {symbol: 0.0 for symbol in symbols}
    fees = borrow_paid = 0.0
    pending: Optional[pd.Series] = None
    previous_marks = None
    for i, day in enumerate(closes.index):
        open_row, mark_row = opens.iloc[i], marks.iloc[i]
        if pending is not None:
            reference = {symbol: open_row[symbol] if np.isfinite(open_row[symbol]) else mark_row[symbol] for symbol in symbols}
            equity = cash + sum(shares[s] * reference[s] for s in symbols if np.isfinite(reference[s]))
            targets = {}
            for symbol in symbols:
                price = open_row[symbol]
                if not np.isfinite(price) or price <= 0:
                    continue  # no session for this name today: keep the position
                weight = pending.get(symbol, 0.0)
                weight = 0.0 if not np.isfinite(weight) else weight
                target = math.floor(abs(weight) * equity / price) * (1 if weight >= 0 else -1)
                if target != shares[symbol]:
                    targets[symbol] = target
            # Sells (and short sales) first so their proceeds fund the buys.
            for symbol in sorted(targets, key=lambda s: targets[s] - shares[s]):
                delta = targets[symbol] - shares[symbol]
                price = open_row[symbol] * (1 + slippage if delta > 0 else 1 - slippage)
                if delta > 0:
                    affordable = math.floor(cash / (price * (1 + commission)))
                    delta = min(delta, affordable)
                    if delta <= 0:
                        continue
                fee = abs(delta) * price * commission
                cash -= delta * price + fee
                fees += fee
                # Daily marking below credits held shares with (close − previous close); shares traded
                # today are corrected to their fill price here, so attribution sums to the equity change.
                reference_mark = previous_marks[symbol] if previous_marks is not None and np.isfinite(previous_marks[symbol]) else price
                pnl[symbol] += delta * (reference_mark - price) - fee
                shares[symbol] += delta
                fills.append({'timestamp': day.isoformat(), 'symbol': symbol, 'quantity': int(delta), 'price': float(price), 'fee': float(fee), 'position_after': int(shares[symbol])})
            pending = None
        # Mark to market and attribute P&L by name.
        if previous_marks is not None:
            for symbol in symbols:
                if shares[symbol] and np.isfinite(mark_row[symbol]) and np.isfinite(previous_marks[symbol]):
                    pnl[symbol] += shares[symbol] * (mark_row[symbol] - previous_marks[symbol])
        short_value = sum(-shares[s] * mark_row[s] for s in symbols if shares[s] < 0 and np.isfinite(mark_row[s]))
        if short_value > 0 and borrow:
            charge = short_value * borrow
            cash -= charge
            borrow_paid += charge
        values = {symbol: shares[symbol] * mark_row[symbol] if np.isfinite(mark_row[symbol]) else 0.0 for symbol in symbols}
        equity = cash + sum(values.values())
        equity_curve.append(equity)
        net_curve.append(sum(values.values()) / equity if equity else float('nan'))
        gross_curve.append(sum(abs(value) for value in values.values()) / equity if equity else float('nan'))
        if mask[i]:
            target = weights.iloc[i]
            if target.notna().any():
                pending = target.fillna(0.0)
            holdings.append({'timestamp': day.isoformat(), 'weights': {symbol: round(values[symbol] / equity, 6) for symbol in symbols if values[symbol]},
                             'cash': round(cash / equity, 6)})
        previous_marks = mark_row
    last_marks = marks.iloc[-1]
    dollar_delta = {symbol: float(shares[symbol] * last_marks[symbol]) for symbol in symbols if shares[symbol] and np.isfinite(last_marks[symbol])}
    return {'equity': equity_curve, 'net': net_curve, 'gross': gross_curve, 'dollar_delta': dollar_delta, 'holdings': holdings, 'fills': fills, 'pnl': pnl, 'fees': fees, 'borrow_paid': borrow_paid,
            'final': {symbol: shares[symbol] for symbol in symbols if shares[symbol]}, 'cash': cash}


# Entry point ------------------------------------------------------------------------------------

def _frames(request: Mapping[str, Any], *, store: Any, fetch: Optional[Callable[[str, str, str], Mapping[str, Any]]], progress: Progress) -> Tuple[Dict[str, pd.DataFrame], List[Dict[str, Any]]]:
    from quanterm.feeds.adjustments import prepare_rows
    from quanterm.research.frame import frame_from_rows
    frames, provenance = {}, []
    symbols = list(request['universe']) + ([request['benchmark']] if request['benchmark'] and request['benchmark'] not in request['universe'] else [])
    for index, symbol in enumerate(symbols):
        progress(0.05 + 0.4 * index / len(symbols), f'loading {symbol}')
        dataset_id = request['datasets'].get(symbol)
        if dataset_id and store is not None:
            dataset = store.dataset(dataset_id)
            if dataset is None:
                raise ValueError(f'saved dataset for {symbol} was not found')
            rows, source = dataset['rows'], 'dataset'
        else:
            if fetch is None:
                from quanterm.feeds.history import HistoryService
                fetch = lambda sym, first, last: HistoryService().fetch(sym, first, last)
            dataset = fetch(symbol, request['start'], request['end'])
            rows, source = dataset['rows'], dataset.get('source', 'provider')
        prepared = prepare_rows(rows, symbol, request['adjustment'])
        if not prepared:
            raise ValueError(f'no bars for {symbol}')
        frame = frame_from_rows(prepared, request['adjustment'])
        frame = frame[(frame.index >= pd.Timestamp(request['start'], tz='UTC')) & (frame.index <= pd.Timestamp(request['end'], tz='UTC'))]
        frames[symbol] = frame
        provenance.append({'symbol': symbol, 'source': source, 'bars': len(frame),
                           'sha256': hashlib.sha256(json.dumps(prepared, sort_keys=True, default=str).encode()).hexdigest()})
    return frames, provenance


def portfolio_backtest(request: Mapping[str, Any], *, store: Any = None, fetch: Optional[Callable[[str, str, str], Mapping[str, Any]]] = None,
                       progress: Progress = lambda *_: None) -> Dict[str, Any]:
    frames, provenance = _frames(request, store=store, fetch=fetch, progress=progress)
    universe = request['universe']
    calendar = sorted(set().union(*(frames[symbol].index for symbol in universe)))
    index = pd.DatetimeIndex(calendar)
    if len(index) < 3:
        raise ValueError('not enough sessions in the selected range')
    closes = pd.DataFrame({symbol: frames[symbol]['close'] for symbol in universe}).reindex(index)
    opens = pd.DataFrame({symbol: frames[symbol]['open'] for symbol in universe}).reindex(index)
    progress(0.5, 'computing weights')
    panel_frames = {symbol: frames[symbol].reindex(index) for symbol in universe}
    run, label = strategy_weights(request['strategy'], panel_frames, closes, request['allow_short'])
    raw = causal_weights(run, len(index))
    weights = constrain(raw, max_weight=request['max_weight'], gross_limit=request['gross_limit'], allow_short=request['allow_short'])
    mask = rebalance_mask(index, request['rebalance'])
    progress(0.7, 'simulating')
    result = simulate(weights, opens, closes, mask, request)
    if request['benchmark']:
        bench_close = frames[request['benchmark']]['close'].reindex(index).ffill()
        benchmark = list(request['initial_cash'] * bench_close / bench_close.dropna().iloc[0])
        bench_label = f'{request["benchmark"]} buy and hold'
    else:
        equal = pd.DataFrame(1.0 / len(universe), index=index, columns=universe)
        benchmark = simulate(equal, opens, closes, np.arange(len(index)) == 0, {**request, 'allow_short': False})['equity']
        bench_label = 'equal-weight buy and hold'
    benchmark = [float(value) if np.isfinite(value) else None for value in benchmark]
    equity = np.array(result['equity'], dtype=float)
    metrics = performance_metrics(np.concatenate([[request['initial_cash']], equity]))
    turnover = sum(abs(fill['quantity']) * fill['price'] for fill in result['fills']) / request['initial_cash']
    metrics.update(fees_paid=result['fees'], borrow_paid=result['borrow_paid'], turnover=turnover,
                   rebalances=int(mask.sum()), average_names=float(np.mean([len(h['weights']) for h in result['holdings']])) if result['holdings'] else 0.0)
    bench_values = np.array([value if value is not None else np.nan for value in benchmark])
    bench_metrics = performance_metrics(np.concatenate([[request['initial_cash']], pd.Series(bench_values).ffill().bfill().to_numpy()]))
    # Per-name P&L (price moves, fills, fees) sums with borrow cost to the change in equity.
    from quanterm.analytics.exposure import exposure as exposure_profile, returns_of
    profile = exposure_profile(result['net'], result['gross'], result['equity'], returns_of(result['equity']), returns_of(benchmark),
                               dollar_delta=sum(result['dollar_delta'].values()), reference=bench_label)
    profile['dollar_delta_by_name'] = dict(sorted(result['dollar_delta'].items(), key=lambda pair: -abs(pair[1])))
    contributions = sorted(({'symbol': symbol, 'pnl': float(value)} for symbol, value in result['pnl'].items()), key=lambda item: -item['pnl'])
    latest = weights.dropna(how='all')
    decided = [i for i in np.flatnonzero(mask) if weights.iloc[i].notna().any()]
    last_decision = ({'timestamp': index[decided[-1]].isoformat(),
                      'weights': {symbol: round(float(value), 6) for symbol, value in weights.iloc[decided[-1]].items() if np.isfinite(value) and value}}
                     if decided else None)
    from quanterm.research.workflow import _json_value
    return _json_value({
        'kind': 'portfolio',
        'manifest': {'request': {key: value for key, value in request.items() if key != 'datasets'}, 'strategy_label': label, 'benchmark': bench_label,
                     'data': provenance, 'sessions': len(index), 'evaluation': 'batch',
                     'assumptions': [
                         f'{request["adjustment"].replace("_", "-")} prices; decisions at the close of each {request["rebalance"]} rebalance session fill at the next open',
                         'sells execute before buys; integer shares; commission and slippage on every fill; positions drift between rebalances',
                         'weights verified causal: re-running on history prefixes reproduces earlier weights exactly',
                         ('shorting enabled: short proceeds stay in cash, borrow cost accrues daily' if request['allow_short'] else 'long-only: negative weights are treated as flat'),
                         f'per-name weight cap {request["max_weight"]:.0%}, gross exposure cap {request["gross_limit"]:.0%}',
                         'one exchange time zone; a name without a session on a day keeps its position and its last close',
                         'the universe is fixed for the whole run: if it was picked with hindsight (e.g. today\'s largest companies), '
                         'results carry survivorship bias; delisted and newly listed names are not handled',
                     ]},
        'metrics': metrics, 'benchmark_metrics': bench_metrics,
        'curves': {'timestamps': [day.isoformat() for day in index], 'equity': [float(value) for value in equity], 'benchmark_equity': benchmark,
                   'drawdown': drawdown_series([request['initial_cash'], *equity])[1:]},
        'holdings': result['holdings'], 'fills': result['fills'][-2000:], 'fill_count': len(result['fills']), 'contributions': contributions,
        'latest_weights': {symbol: round(float(value), 6) for symbol, value in latest.iloc[-1].items() if np.isfinite(value) and value} if len(latest) else {},
        'final_positions': result['final'],
        'exposure': profile,
        'last_session': index[-1].isoformat(),
        'last_rebalance': last_decision,
    })
