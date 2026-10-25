"""Roles and permissions. The database tables are seeded from these definitions on start; edit here to change the matrix.

| Permission        | admin | developer | researcher | analyst |
|-------------------|:-----:|:---------:|:----------:|:-------:|
| market.read       |   ✓   |     ✓     |     ✓      |    ✓    |
| data.fetch        |   ✓   |     ✓     |     ✓      |    ✓    |
| data.import       |   ✓   |     ✓     |     ✓      |         |
| research.run      |   ✓   |     ✓     |     ✓      |    ✓    |
| backtest.run      |   ✓   |     ✓     |     ✓      |    ✓    |
| work.save         |   ✓   |     ✓     |     ✓      |    ✓    |
| portfolio.manage  |   ✓   |     ✓     |     ✓      |    ✓    |
| assistant.use     |   ✓   |     ✓     |     ✓      |    ✓    |
| signals.arm       |   ✓   |     ✓     |     ✓      |         |
| code.run          |   ✓   |     ✓     |            |         |
| universe.build    |   ✓   |     ✓     |            |         |
| shared.delete     |   ✓   |           |            |         |
| sources.manage    |   ✓   |           |            |         |
| users.manage      |   ✓   |           |            |         |
"""
from __future__ import annotations

from typing import Dict, List

PERMISSIONS: Dict[str, str] = {
    'market.read': 'View markets, quotes, instruments, fundamentals, events and news',
    'data.fetch': 'Fetch price history, quotes and option chains; bulk downloads',
    'data.import': 'Import files, URLs, FRED series and crypto candles through connectors',
    'research.run': 'Run research evaluations, statistics, ML training, forecasts and event studies',
    'backtest.run': 'Run backtests and paper backtests',
    'work.save': 'Save, edit and delete your own sessions, strategies, datasets, runs, models and notebooks',
    'portfolio.manage': 'Manage your portfolio books, balance sheets and ledger imports',
    'assistant.use': 'Use the assistant',
    'signals.arm': 'Arm strategies for live paper signals and start live sessions',
    'code.run': 'Run custom SDK code and notebooks, and connect notebook runtimes',
    'universe.build': 'Build the shared universe graph and embed shared news',
    'shared.delete': 'Clear shared caches and market data',
    'sources.manage': 'Configure data sources: provider keys, which providers are on and the default sources',
    'users.manage': "Create, edit and delete users and delete any user's data",
}

_BASE = ['market.read', 'data.fetch', 'research.run', 'backtest.run', 'work.save', 'portfolio.manage', 'assistant.use']
ROLES: Dict[str, Dict[str, object]] = {
    'admin': {'description': 'Full access, including user management and deleting any data', 'permissions': list(PERMISSIONS)},
    'developer': {'description': 'Research plus custom code, notebooks, connectors and shared-data builds',
                  'permissions': _BASE + ['data.import', 'signals.arm', 'code.run', 'universe.build']},
    'researcher': {'description': 'Research, backtests, models, forecasts, portfolios, imports and live paper signals',
                   'permissions': _BASE + ['data.import', 'signals.arm']},
    'analyst': {'description': 'Research, backtests, portfolios and the assistant; no code, imports or live signals',
                'permissions': list(_BASE)},
}
ROLE_ORDER: List[str] = ['admin', 'developer', 'researcher', 'analyst']
# Roles people may pick when they create their own account; admin is only ever granted by an administrator.
SELF_SERVICE_ROLES: List[str] = ['analyst', 'researcher', 'developer']
