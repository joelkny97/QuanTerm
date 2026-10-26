"""Tools the assistant's specialists may call (gap-filling on the capable profile): an allowlist of deterministic QuanTerm functions, with validated arguments and a budget.

The model may ask for a tool (through the chat model's native tool calling) when the gathered data is missing something;
it never runs code itself. Each call is checked here: the tool must be on the list, arguments are validated (tickers,
periods, dates, metric names, arithmetic through the safe calculator), at most ``MAX_CALLS`` run per message, and the
result is stored as a fact, so the figure check treats it like any other gathered data. Failures come back as text.
"""
from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any, Callable, Dict, List, Optional

from quanterm.core.instruments import validate_symbol

from . import guardrails, market

MAX_CALLS = 4
_SYMBOL = {'type': 'string', 'description': 'Ticker, e.g. AAPL, ^GSPC, EURUSD=X, BTC-USD'}
_DATE = {'type': 'string', 'description': 'YYYY-MM-DD'}

SPECS: List[Dict[str, Any]] = [
    {'name': 'calculate', 'description': 'Exact arithmetic. Use for every calculation instead of doing math yourself. Supports + - * / ** %, parentheses, '
                                         'cagr(start, end, years), pct_change(start, end), sqrt, log, exp, abs, round, min, max.',
     'parameters': {'type': 'object', 'properties': {'expression': {'type': 'string', 'description': 'e.g. pct_change(347.73, 210.96) or (90.01 - 77.67) / 77.67'}},
                    'required': ['expression']}},
    {'name': 'get_price_history', 'description': 'Daily price summary: last close, returns over 1w/1m/3m/6m/YTD/1y, 52-week range, volatility, drawdown, sampled closes.',
     'parameters': {'type': 'object', 'properties': {'symbol': _SYMBOL, 'period': {'type': 'string', 'enum': list(market.PERIODS)}, 'start': _DATE, 'end': _DATE},
                    'required': ['symbol']}},
    {'name': 'get_fundamentals', 'description': 'Reported statement line items from SEC filings, newest period first.',
     'parameters': {'type': 'object', 'properties': {'symbol': _SYMBOL, 'period': {'type': 'string', 'enum': ['Q', 'FY']}, 'periods': {'type': 'integer', 'minimum': 1, 'maximum': 12},
                                                     'metrics': {'type': 'array', 'items': {'type': 'string'}, 'description': 'e.g. ["revenue", "net_income", "eps_diluted"]'}},
                    'required': ['symbol']}},
    {'name': 'get_valuation', 'description': 'Valuation and quality ratios at the latest close: market cap, P/E, P/S, P/B, yields, margins, ROE, debt/equity, growth.',
     'parameters': {'type': 'object', 'properties': {'symbol': _SYMBOL}, 'required': ['symbol']}},
    {'name': 'compare_stocks', 'description': 'Returns, volatility and key ratios for 2-6 tickers side by side.',
     'parameters': {'type': 'object', 'properties': {'symbols': {'type': 'array', 'items': {'type': 'string'}, 'minItems': 2, 'maxItems': 6}}, 'required': ['symbols']}},
    {'name': 'get_events', 'description': 'Earnings dates, SEC filings, dividends and splits between two dates.',
     'parameters': {'type': 'object', 'properties': {'symbol': _SYMBOL, 'start': _DATE, 'end': _DATE}, 'required': ['symbol']}},
    {'name': 'get_news', 'description': 'News and social headlines with sentiment for a ticker over the last 30 days.',
     'parameters': {'type': 'object', 'properties': {'symbol': _SYMBOL}, 'required': ['symbol']}},
    {'name': 'get_options_metrics', 'description': 'Latest captured options metrics: implied volatility, skew, put/call ratios, gamma.',
     'parameters': {'type': 'object', 'properties': {'symbol': _SYMBOL}, 'required': ['symbol']}},
    {'name': 'lookup_entity', 'description': "The company's entry in the entity graph: identity and counts of board, executive, ownership and supply-chain relationships.",
     'parameters': {'type': 'object', 'properties': {'symbol': _SYMBOL}, 'required': ['symbol']}},
]
NAMES = [spec['name'] for spec in SPECS]


def openai_tools(names: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    """The specs in the function-calling format ``bind_tools`` accepts (Ollama and Anthropic chat models)."""
    return [{'type': 'function', 'function': spec} for spec in SPECS if names is None or spec['name'] in names]


def _date(value: Any, default: date) -> str:
    if value in (None, ''):
        return default.isoformat()
    return date.fromisoformat(str(value)[:10]).isoformat()


class Toolbox:
    """Runs allowlisted tool calls with validated arguments, counting them against the per-message budget."""

    def __init__(self, store: Any, *, history: Any = None, fundamentals: Any = None, events: Any = None, news: Any = None,
                 today: Optional[date] = None, budget: int = MAX_CALLS) -> None:
        self.store, self.history, self.fundamentals, self.events, self.news = store, history, fundamentals, events, news
        self.today = today or date.today()
        self.budget = budget

    def run(self, name: str, args: Any) -> Dict[str, Any]:
        """{'tool', 'args', 'ok', 'result' | 'error'}; never raises."""
        if name not in NAMES:
            return {'tool': name, 'args': args, 'ok': False, 'error': f'unknown tool; available: {", ".join(NAMES)}'}
        if self.budget <= 0:
            return {'tool': name, 'args': args, 'ok': False, 'error': f'tool budget used up ({MAX_CALLS} calls per message)'}
        self.budget -= 1
        if not isinstance(args, dict):
            return {'tool': name, 'args': args, 'ok': False, 'error': 'arguments must be an object'}
        try:
            return {'tool': name, 'args': args, 'ok': True, 'result': self._call(name, args)}
        except Exception as exc:  # validation and data errors go back to the model as text
            return {'tool': name, 'args': args, 'ok': False, 'error': str(exc)[:300]}

    def _call(self, name: str, args: Dict[str, Any]) -> Any:
        from .agent.sources import _entity, _events, _news_summary, _options
        unknown = set(args) - set(next(spec for spec in SPECS if spec['name'] == name)['parameters']['properties'])
        if unknown:
            raise ValueError(f'unexpected arguments: {", ".join(sorted(unknown))}')
        if name == 'calculate':
            expression = str(args.get('expression', ''))
            value = guardrails.calculate(expression)
            return {'expression': expression, 'result': value}
        if name == 'compare_stocks':
            symbols = args.get('symbols')
            if not isinstance(symbols, list):
                raise ValueError('symbols must be a list of tickers')
            return market.compare([validate_symbol(symbol) for symbol in symbols], history=self.history, fundamentals=self.fundamentals)
        symbol = validate_symbol(args.get('symbol'))
        if name == 'get_price_history':
            period = args.get('period') or '1y'
            if args.get('start'):
                return market.price_summary(symbol, start=_date(args['start'], self.today), end=_date(args.get('end'), self.today), history=self.history)
            return market.price_summary(symbol, period=period, history=self.history)
        if name == 'get_fundamentals':
            metrics = args.get('metrics')
            if metrics is not None and (not isinstance(metrics, list) or not all(isinstance(m, str) and re.fullmatch(r'[a-z_]{2,40}', m) for m in metrics)):
                raise ValueError('metrics must be a list of metric keys like revenue or net_income')
            periods = args.get('periods', 4)
            if not isinstance(periods, int) or not 1 <= periods <= 12:
                raise ValueError('periods must be an integer from 1 to 12')
            return market.fundamentals_table(symbol, period=str(args.get('period') or 'Q'), periods=periods, metrics=metrics, fundamentals=self.fundamentals)
        if name == 'get_valuation':
            return market.valuation(symbol, history=self.history, fundamentals=self.fundamentals)
        if name == 'get_events':
            end = _date(args.get('end'), self.today)
            start = _date(args.get('start'), date.fromisoformat(end) - timedelta(days=180))
            if start > end or (date.fromisoformat(end) - date.fromisoformat(start)).days > 3700:
                raise ValueError('start must be before end, within ten years')
            return _events(symbol, start, end, self.events)
        if name == 'get_news':
            return _news_summary(self.store, symbol, self.news)
        if name == 'get_options_metrics':
            return _options(self.store, symbol)
        if name == 'lookup_entity':
            return _entity(symbol)
        raise ValueError(f'{name} is not available')


def tool_calls(response: Any) -> List[Dict[str, Any]]:
    """Tool calls from a chat model reply (LangChain AIMessage.tool_calls), as [{'name', 'args'}]."""
    calls = getattr(response, 'tool_calls', None) or []
    return [{'name': call.get('name'), 'args': call.get('args') or {}} for call in calls if isinstance(call, dict)]
