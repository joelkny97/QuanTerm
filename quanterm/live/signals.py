"""Armed strategies: evaluate saved strategies on each newly completed bar and record their signals.

Evaluation reuses the backtest engine on recent history (``research_backtest``),
so a live signal is exactly the target position the backtest would act on at the
next open: same price adjustments, cross-instrument context and causality guard.
One signal is stored per armed strategy and completed session, so evaluations
can run as often as convenient without duplicating signals.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional
from uuid import uuid4

from quanterm.auth.context import owner
from quanterm.storage.research import _now, _pack, _unpack

STATUSES = ('active', 'paused')
CONFIG_KEYS = ('adjustment', 'allow_short', 'max_weight', 'exchange_timezone', 'periods_per_year')
WARMUP_DAYS = 3 * 365
ACTIONS = {(0, 1): 'enter long', (0, -1): 'enter short', (1, 0): 'exit long', (-1, 0): 'cover short', (1, -1): 'flip to short',
           (-1, 1): 'flip to long', (1, 1): 'resize long', (-1, -1): 'resize short'}


def action(previous: Optional[float], weight: Optional[float]) -> str:
    sign = lambda value: 0 if not value else (1 if value > 0 else -1)
    if weight is None:
        return 'warming up'
    if previous is not None and abs(previous - weight) < 1e-9:
        return 'hold'
    return ACTIONS.get((sign(previous), sign(weight)), 'hold')


class SignalStore:
    def __init__(self, store: Any) -> None:
        self.store = store
        with store.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS armed_strategies (id TEXT PRIMARY KEY, symbol TEXT NOT NULL, status TEXT NOT NULL, created_at TEXT NOT NULL, body BLOB NOT NULL)')
            db.execute('CREATE TABLE IF NOT EXISTS live_signals (id TEXT PRIMARY KEY, armed_id TEXT NOT NULL, symbol TEXT NOT NULL, session TEXT NOT NULL, created_at TEXT NOT NULL, body BLOB NOT NULL, UNIQUE (armed_id, session))')
            from quanterm.auth import ownership
            ownership.ensure(store, db, 'armed_strategies')
            ownership.ensure(store, db, 'live_signals')

    def save(self, record: Dict[str, Any]) -> Dict[str, Any]:
        record.setdefault('owner_id', owner())  # the scheduler runs each armed strategy as its owner
        with self.store.connect() as db:
            if db.execute('SELECT 1 FROM armed_strategies WHERE id=?', (record['id'],)).fetchone():
                db.execute('UPDATE armed_strategies SET status=?, body=? WHERE id=? AND owner_id=?', (record['status'], _pack(record), record['id'], record['owner_id']))
            else:
                db.execute('INSERT INTO armed_strategies (id, symbol, status, created_at, body, owner_id) VALUES (?,?,?,?,?,?)',
                           (record['id'], record['symbol'], record['status'], record['created_at'], _pack(record), record['owner_id']))
        return record

    def get(self, key: str) -> Dict[str, Any]:
        with self.store.connect() as db:
            row = db.execute('SELECT body FROM armed_strategies WHERE id=? AND owner_id=?', (key, owner())).fetchone()
        if row is None:
            raise ValueError('armed strategy not found')
        return _unpack(row[0])

    def list(self, status: Optional[str] = None, *, all_owners: bool = False) -> List[Dict[str, Any]]:
        """The current user's armed strategies; ``all_owners`` is for the scheduler and shared-data jobs only."""
        where, args = ([] if all_owners else ['owner_id=?']), ([] if all_owners else [owner()])
        if status:
            where.append('status=?')
            args.append(status)
        clause = f' WHERE {" AND ".join(where)}' if where else ''
        with self.store.connect() as db:
            rows = db.execute(f'SELECT body FROM armed_strategies{clause} ORDER BY created_at DESC LIMIT 200', tuple(args)).fetchall()
        return [_unpack(row[0]) for row in rows]

    def delete(self, key: str) -> None:
        with self.store.connect() as db:
            db.execute('DELETE FROM live_signals WHERE armed_id=? AND owner_id=?', (key, owner()))
            db.execute('DELETE FROM armed_strategies WHERE id=? AND owner_id=?', (key, owner()))

    def add_signal(self, signal: Dict[str, Any]) -> bool:
        """Insert unless this armed strategy already has a signal for the session; True when inserted."""
        try:
            with self.store.connect() as db:
                if db.execute('SELECT 1 FROM live_signals WHERE armed_id=? AND session=?', (signal['armed_id'], signal['session'])).fetchone():
                    return False
                db.execute('INSERT INTO live_signals (id, armed_id, symbol, session, created_at, body, owner_id) VALUES (?,?,?,?,?,?,?)',
                           (signal['id'], signal['armed_id'], signal['symbol'], signal['session'], signal['created_at'], _pack(signal), owner()))
            return True
        except Exception as exc:  # a concurrent evaluation inserted the same session first
            if 'unique' in str(exc).lower() or 'duplicate' in str(exc).lower():
                return False
            raise

    def signals(self, *, armed_id: Optional[str] = None, symbol: Optional[str] = None, limit: int = 100) -> List[Dict[str, Any]]:
        where, args = ['owner_id=?'], [owner()]
        for column, value in (('armed_id', armed_id), ('symbol', symbol)):
            if value:
                where.append(f'{column}=?')
                args.append(value)
        clause = f' WHERE {" AND ".join(where)}'
        with self.store.connect() as db:
            rows = db.execute(f'SELECT body FROM live_signals{clause} ORDER BY session DESC, created_at DESC LIMIT ?', (*args, max(1, min(int(limit), 500)))).fetchall()
        return [_unpack(row[0]) for row in rows]

    def latest(self, armed_id: str) -> Optional[Dict[str, Any]]:
        found = self.signals(armed_id=armed_id, limit=1)
        return found[0] if found else None


def weight_changes(previous: Optional[Dict[str, float]], target: Dict[str, float]) -> List[Dict[str, Any]]:
    """Per-name instructions between two weight sets: buy (new), sell (dropped), resize."""
    previous = previous or {}
    out = []
    for symbol in sorted(set(previous) | set(target)):
        before, after = previous.get(symbol, 0.0), target.get(symbol, 0.0)
        if abs(before - after) < 1e-6:
            continue
        verb = 'buy' if before == 0 else 'sell' if after == 0 else 'increase' if abs(after) > abs(before) else 'reduce'
        out.append({'symbol': symbol, 'action': verb, 'from': before, 'to': after})
    return out


def portfolio_action(targets: Optional[Dict[str, float]], changes: List[Dict[str, Any]], *, fresh: bool) -> str:
    """'warming up' before the first decision; 'rebalance' when a new decision changes holdings; else 'hold'."""
    if targets is None:
        return 'warming up'
    return 'rebalance' if fresh and changes else 'hold'


class LiveSignals:
    def __init__(self, store: Any, *, history: Any = None, publish: Optional[Callable[[Dict[str, Any]], None]] = None,
                 clock: Optional[Callable[[], datetime]] = None, backtest: Optional[Callable[..., Dict[str, Any]]] = None,
                 portfolio: Optional[Callable[[Dict[str, Any]], Dict[str, Any]]] = None) -> None:
        self.store = store
        self.signals = SignalStore(store)
        self._history = history
        self.publish = publish or (lambda event: None)
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        if backtest is None:
            from quanterm.research import research_backtest as backtest
        self.backtest = backtest
        self.portfolio = portfolio

    @property
    def history(self) -> Any:
        if self._history is None:
            from quanterm.feeds.history import HistoryService
            self._history = HistoryService()
        return self._history

    def arm_portfolio(self, payload: Any) -> Dict[str, Any]:
        """Arm a portfolio strategy on a universe; it is re-run after each session like a single-symbol strategy."""
        from quanterm.portfolio.backtest import validate
        if not isinstance(payload, dict) or not isinstance(payload.get('portfolio'), dict):
            raise ValueError('provide the portfolio request (universe, strategy, rebalance, ...)')
        request = validate({**payload['portfolio'], 'start': '2000-01-01', 'end': self.clock().date().isoformat()})
        request = {key: value for key, value in request.items() if key not in ('start', 'end', 'datasets')}
        universe = request['universe']
        name = payload.get('name')
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 80:
            name = f"{request['strategy'].get('key') or request['strategy']['kind']} · {len(universe)} names"
        record = {'id': uuid4().hex, 'kind': 'portfolio', 'name': name.strip(), 'symbol': f'{universe[0]}+{len(universe) - 1}', 'status': 'active',
                  'created_at': _now(), 'portfolio': request, 'config': {}, 'last_run_at': None, 'last_session': None, 'last_error': None}
        self.signals.save(record)
        self.run(record['id'])
        return self.describe(self.signals.get(record['id']))

    def _run_portfolio(self, record: Dict[str, Any], today: date) -> Dict[str, Any]:
        from quanterm.portfolio.backtest import portfolio_backtest
        request = {**record['portfolio'], 'start': (today - timedelta(days=WARMUP_DAYS)).isoformat(), 'end': today.isoformat(), 'datasets': {}}
        report = self.portfolio(request) if self.portfolio else portfolio_backtest(request, fetch=lambda symbol, start, end: self.history.fetch(symbol, start, end))
        decision = report.get('last_rebalance')
        session = report['last_session'][:10]
        previous = self.signals.latest(record['id'])
        previous_targets = previous.get('targets') if previous else None
        targets = decision['weights'] if decision else None
        today_decision = bool(decision and decision['timestamp'][:10] == session)
        changes = weight_changes(previous_targets, targets) if targets is not None else []
        return {'id': uuid4().hex, 'armed_id': record['id'], 'name': record['name'], 'symbol': record['symbol'], 'kind': 'portfolio', 'session': session,
                'decision_time': decision['timestamp'] if decision else None, 'targets': targets, 'previous_targets': previous_targets, 'changes': changes,
                'target_weight': None, 'previous_weight': None,
                'action': portfolio_action(targets, changes, fresh=today_decision or previous is None),
                'changed': bool(changes), 'reason': f"{record['portfolio']['rebalance']} rebalance" + (' decided this session' if today_decision else ''),
                'close': None, 'evaluation': 'batch', 'created_at': _now()}

    def arm(self, payload: Any) -> Dict[str, Any]:
        """Arm a saved strategy (strategy_id) or a definition on a symbol, then evaluate it once."""
        if isinstance(payload, dict) and 'portfolio' in payload:
            return self.arm_portfolio(payload)
        from quanterm.core.instruments import validate_symbol
        from quanterm.research import ResearchConfig
        if not isinstance(payload, dict):
            raise ValueError('expected a JSON object')
        symbol = validate_symbol(payload.get('symbol'))
        definition, strategy_id, name = payload.get('strategy_definition'), payload.get('strategy_id'), payload.get('name')
        if strategy_id is not None:
            from quanterm.storage.strategies import StrategyStore
            saved = StrategyStore(self.store).get(strategy_id)
            definition, name = saved['definition'], name or saved['name']
        if not isinstance(definition, dict):
            raise ValueError('choose a saved strategy (strategy_id) or provide a strategy_definition')
        config = {key: payload[key] for key in CONFIG_KEYS if key in payload}
        resolved = ResearchConfig(symbol, strategy_definition=definition, **config)  # validates the strategy and settings
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 80:
            name = f'{symbol} · {resolved.strategy}'
        record = {'id': uuid4().hex, 'name': name.strip(), 'symbol': symbol, 'status': 'active', 'created_at': _now(),
                  'strategy_id': strategy_id, 'strategy_definition': resolved.strategy_definition, 'config': config,
                  'last_run_at': None, 'last_session': None, 'last_error': None}
        self.signals.save(record)
        self.run(record['id'])
        return self.describe(self.signals.get(record['id']))

    def describe(self, record: Dict[str, Any]) -> Dict[str, Any]:
        return {**record, 'latest': self.signals.latest(record['id'])}

    def set_status(self, key: str, status: str) -> Dict[str, Any]:
        if status not in STATUSES:
            raise ValueError(f'status must be one of {", ".join(STATUSES)}')
        record = self.signals.get(key)
        record['status'] = status
        return self.describe(self.signals.save(record))

    def run(self, key: str) -> Optional[Dict[str, Any]]:
        """Evaluate one armed strategy on the latest completed bars; returns the new signal or None if already recorded."""
        from quanterm.research import ResearchConfig
        record = self.signals.get(key)
        today = self.clock().date()
        record['last_run_at'] = self.clock().isoformat()
        if record.get('kind') == 'portfolio':
            try:
                signal = self._run_portfolio(record, today)
            except Exception as exc:
                record['last_error'] = str(exc)[:300]
                self.signals.save(record)
                raise
            inserted = self.signals.add_signal(signal)
            record.update(last_session=signal['session'], last_error=None)
            self.signals.save(record)
            if inserted:
                self.publish({'type': 'signal', **signal})
                return signal
            return None
        try:
            rows = self.history.fetch(record['symbol'], (today - timedelta(days=WARMUP_DAYS)).isoformat(), today.isoformat())['rows']
            report = self.backtest(rows, ResearchConfig(record['symbol'], strategy_definition=record['strategy_definition'], **record['config']))
        except Exception as exc:
            record['last_error'] = str(exc)[:300]
            self.signals.save(record)
            raise
        session = report['curves']['timestamps'][-1][:10] if report['curves']['timestamps'] else None
        # Some strategies only emit on changes, so the current target is the most recent signal of the replay.
        pending = report['signals'][-1] if report.get('signals') else None
        previous = self.signals.latest(key)
        previous_weight = previous['target_weight'] if previous else None
        weight = pending['target_weight'] if pending else previous_weight
        close = report['inputs'][-1]['close'] if report.get('inputs') else None
        signal = {'id': uuid4().hex, 'armed_id': key, 'name': record['name'], 'symbol': record['symbol'], 'session': session,
                  'decision_time': pending['decision_time'] if pending else None, 'target_weight': weight, 'previous_weight': previous_weight,
                  'action': action(previous_weight, weight), 'changed': weight is not None and weight != previous_weight,
                  'reason': pending['reason'] if pending else 'no signal yet (strategy warming up)', 'close': close,
                  'evaluation': report['manifest'].get('evaluation'), 'created_at': _now()}
        inserted = session is not None and self.signals.add_signal(signal)
        record.update(last_session=session, last_error=None)
        self.signals.save(record)
        if inserted:
            self.publish({'type': 'signal', **signal})
            return signal
        return None

    def run_due(self) -> List[Dict[str, Any]]:
        """Evaluate every active armed strategy; failures are recorded on the strategy and do not stop the others."""
        from quanterm.auth.context import acting_as, as_owner
        created = []
        for record in self.signals.list('active', all_owners=True):
            try:
                with acting_as(as_owner(record.get('owner_id'))):  # each strategy runs as its owner: their models, strategies and data
                    signal = self.run(record['id'])
            except Exception:
                continue
            if signal:
                created.append(signal)
        return created
