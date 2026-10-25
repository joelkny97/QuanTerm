"""Saved user strategy definitions, persisted separately from execution state."""
from uuid import uuid4
from quanterm.strategies.builder import StrategyBuilder
from .research import _pack, _unpack, _now
from quanterm.auth.context import owner


class StrategyStore:
    def __init__(self, store):
        self.store = store
        with store.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS strategy_definitions (id TEXT PRIMARY KEY, name TEXT NOT NULL, created_at TEXT NOT NULL, body BLOB NOT NULL)')
            from quanterm.auth import ownership
            ownership.ensure(store, db, 'strategy_definitions')

    def save(self, name, definition):
        if not isinstance(name,str) or not 1 <= len(name.strip()) <= 80:
            raise ValueError('strategy name must contain 1–80 characters')
        builder = StrategyBuilder.from_definition(definition)
        record = {'id':uuid4().hex,'name':name.strip(),'schema_version':1,'revision':1,'created_at':_now(),
                  'mode':builder.mode,'definition':builder.definition()}
        with self.store.connect() as db:
            db.execute('INSERT INTO strategy_definitions (id, name, created_at, body, owner_id) VALUES (?,?,?,?,?)', (record['id'],record['name'],record['created_at'],_pack(record),owner()))
        return record

    def get(self, key):
        if not isinstance(key,str):
            raise ValueError('strategy ID must be a string')
        with self.store.connect() as db:
            row = db.execute('SELECT body FROM strategy_definitions WHERE id=? AND owner_id=?', (key, owner())).fetchone()
        if row is None:
            raise ValueError('saved strategy not found')
        return _unpack(row[0])

    def list(self):
        with self.store.connect() as db:
            return [_unpack(row[0]) for row in db.execute('SELECT body FROM strategy_definitions WHERE owner_id=? ORDER BY created_at DESC LIMIT 200', (owner(),))]

    def resolve(self, config):
        """Resolve before dispatch, capturing an immutable definition in the job."""
        if not isinstance(config,dict):
            raise ValueError('config must be an object')
        result = dict(config)
        key = result.get('strategy_id')
        if key is not None:
            if 'strategy_definition' in result:
                raise ValueError('provide strategy_id or strategy_definition, not both')
            result['strategy_definition'] = self.get(key)['definition']
        return result
