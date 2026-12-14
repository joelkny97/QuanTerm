"""Routing rules, saved-work references, figure checks, tools and the one-shot background runner, plus the fakes other assistant tests share."""
from __future__ import annotations

import time
from datetime import date

import numpy as np
import pandas as pd
import pytest
from flask import Flask

pytest.importorskip('langgraph')

from quanterm.llm import guardrails, references
from quanterm.llm.agent.analyses import Analyses
from quanterm.llm.agent.graph import Orchestrator
from quanterm.llm.agent.router import choose_intent, find_symbol, find_symbols, find_window
from quanterm.llm.figures import humanize, unsupported_figures
from quanterm.storage import ResearchStore
from services.api.llm import llm_routes
from test_llm_market import FakeFundamentals, FakeHistory


class ScriptedLLM:
    """Notes cite real figures; the first answer invents one and guesses, so verify sends it back once. ``stubborn`` never fixes it.
    ``tools`` are tool calls the model asks for when consulted ({'name', 'args'}); ``step_tool`` is one it asks for in the first analysis step."""
    def __init__(self, stubborn=False, tools=(), step_tool=None):
        self.prompts, self.stubborn, self.tools, self.step_tool = [], stubborn, list(tools), step_tool

    def bind_tools(self, specs):
        assert 'calculate' in {spec['function']['name'] for spec in specs}
        outer = self

        class Bound:
            def invoke(self, messages):
                last = messages[-1]
                prompt = last[1] if isinstance(last, tuple) else last.content
                messages = [('human', prompt)]
                outer.prompts.append(prompt)
                reply = type('Reply', (), {})()
                if 'single word DONE' in prompt:
                    reply.content, reply.tool_calls = ('' if outer.tools else 'DONE'), [{'name': c['name'], 'args': c['args'], 'id': str(i)} for i, c in enumerate(outer.tools)]
                elif outer.step_tool and 'Analysis step: Growth' in prompt:
                    reply.content, reply.tool_calls = '', [{'name': outer.step_tool['name'], 'args': outer.step_tool['args'], 'id': 's'}]
                else:
                    reply = outer.invoke(messages, record=False)
                    reply.tool_calls = []
                return reply
        return Bound()

    def invoke(self, messages, record=True):
        prompt = messages[-1][1]
        if record:
            self.prompts.append(prompt)
        reply = type('Reply', (), {})()
        if 'Analysis step' in prompt:
            reply.content = 'Step note: P/E 39.9 and revenue grew 99.9%.'  # notes are never evidence for the answer
        elif 'previous answer broke the rules' in prompt and not self.stubborn:
            reply.content = [{'type': 'text', 'text': 'P/E is 39.9 and net margin 27.6% as of 2026-10-23.'}]
        else:
            reply.content = [{'type': 'text', 'text': 'P/E is 39.9 and revenue grew roughly 99.9%.'}]
        return reply


class FakeEvents:
    def events(self, symbol, start, end, include_prices=False):
        return {'events': [{'session': '2026-10-20', 'type': 'earnings', 'label': 'Q3 earnings', 'timing': 'amc'}]}


class FakeNews:
    def fetch(self, symbol):
        raise RuntimeError('offline')

    def items(self, symbol, days=30):
        return [{'published_at': '2026-10-21T12:00:00Z', 'title': 'Example beats estimates', 'source': 'wire', 'sentiment': 0.6},
                {'published_at': '2020-01-01T00:00:00Z', 'title': 'Old news', 'source': 'wire', 'sentiment': 0}]


def saved_run(store, key='a' * 32):
    days = pd.bdate_range('2022-01-03', periods=500)
    equity = 10000 * np.cumprod(np.r_[1.0, np.where(np.arange(499) % 50 < 40, 1.002, 0.99)])
    bench = 10000 * np.cumprod(np.full(500, 1.0005))
    config = {'symbol': 'AMD', 'strategy': 'sma_cross', 'commission_bps': 5, 'slippage_bps': 5, 'initial_cash': 10000, 'adjustment': 'total_return', 'allow_short': False}
    report = {'manifest': {'config': config, 'bar_count': 500, 'source': 'test', 'assumptions': ['next-open fills']}, 'metrics': {'total_return': 0.42, 'sharpe': 0.9, 'max_drawdown': 0.12},
              'benchmark_metrics': {'total_return': 0.28, 'sharpe': 0.8}, 'curves': {'timestamps': [d.isoformat() for d in days], 'equity': equity.tolist(), 'benchmark_equity': bench.tolist()},
              'snapshots': [{'equity': 1}], 'fills': [{}] * 30, 'signals': [{}] * 40, 'pending_signal': None, 'exposure': {'average_net': 0.6, 'net_series': [1] * 500},
              'signal_analysis': {'summary': {'hit_rate': 0.55}}}
    store.save_run(key, report)
    return key


@pytest.fixture
def store(tmp_path):
    return ResearchStore(str(tmp_path / 'reasoning.sqlite3'))


def analyst(store, llm):
    return Orchestrator(store, lambda: llm, history=FakeHistory(), fundamentals=FakeFundamentals(), events=FakeEvents(), news=FakeNews(), today=date(2026, 10, 23))


def test_question_parsing():
    assert find_symbol('Why did EPS jump for NVDA?') == 'NVDA' and find_symbol('how is $brk.b doing') == 'BRK.B' and find_symbol('what is the CPI') is None
    assert find_symbols('Compare AAPL vs MSFT and $nvda') == ['NVDA', 'AAPL', 'MSFT']
    assert find_window('from 2026-01-02 to 2026-03-31')['start'] == '2026-01-02'
    assert find_window('why down last 3 weeks', date(2026, 10, 23)) == {'start': '2026-10-02', 'end': '2026-10-23', 'label': 'last 3 weeks'}
    assert find_window('ytd', date(2026, 10, 23))['start'] == '2026-01-01' and find_window('hello', date(2026, 10, 23))['label'] == 'the last month'
    route = lambda q, refs=(), symbols=('AAPL',), mode=None: choose_intent(q, refs=list(refs), symbols=list(symbols), requested=mode)
    assert route('why did it drop') == 'price_move' and route('explain the financials') == 'financials' and route('margins?', refs=[{}]) == 'research'
    assert route('latest news') == 'news' and route('P/E?') == 'lookup' and route('compare them', symbols=('AAPL', 'MSFT')) == 'compare'
    assert route('what is 15% of 230') == 'calculate' and route('anything', mode='financials') == 'financials'


def test_figures_are_checked_against_the_facts():
    facts = [{'growth': 0.1424, 'revenue': '109.42B', 'sharpe': 0.4083, 'when': '2026-10-23'}]
    assert unsupported_figures('Revenue rose 14.2% to $109.4B by 2026, over 3 quarters; Sharpe 0.41', facts) == []
    assert unsupported_figures('Margin of 55% and P/E 12.5x', facts) == ['55%', '12.5x']
    assert unsupported_figures('as you asked about 7.5%', facts, question='is 7.5% fair?') == []
    assert humanize({'metrics': {'total_return': 1.2946, 'sharpe': 0.41}, 'returns': {'ytd': 0.28}}) == {'metrics': {'total_return': '129.5%', 'sharpe': 0.41}, 'returns': {'ytd': '28.0%'}}


def test_references_resolve_saved_runs_and_list_them(store):
    key = saved_run(store)
    assert references.find(f'compare run:{key} and {"b" * 32}') == [{'kind': 'run', 'id': key}, {'kind': None, 'id': 'b' * 32}]
    run = references.resolve(store, key)
    assert run['kind'] == 'run' and run['symbol'] == 'AMD' and run['trading']['fills'] == 30 and 'net_series' not in run['exposure']
    assert run['performance']['worst_drawdown']['depth'] < 0 and set(run['performance']['yearly_returns']) == {'2022', '2023'}
    assert run['performance']['benchmark_yearly_returns']['2022'] > 0
    with pytest.raises(KeyError):
        references.resolve(store, 'c' * 32)
    with pytest.raises(ValueError):
        references.resolve(store, 'not-an-id')
    assert [item['ref'] for item in references.catalog(store, 'amd')] == [f'run:{key}']


def test_routes_run_analyses_in_the_background(store):
    llm = ScriptedLLM()
    runner = Analyses(lambda: analyst(store, llm))
    app = Flask(__name__)
    app.register_blueprint(llm_routes(store, service=object(), jobs=object(), analyses=runner))
    client = app.test_client()
    assert client.post('/v1/llm/analyze', json={'question': 'x'}).status_code == 400
    assert client.post('/v1/llm/analyze', json={'question': 'margins?', 'mode': 'poetry'}).status_code == 400
    assert client.post('/v1/llm/analyze', json={'question': 'margins?', 'refs': [{'kind': 'run', 'id': 'nope'}]}).status_code == 400
    started = client.post('/v1/llm/analyze', json={'question': 'Analyze how profitable it is', 'symbol': 'aapl'})
    assert started.status_code == 202 and started.get_json()['symbol'] == 'AAPL'
    for _ in range(200):
        found = client.get(f"/v1/llm/analyses/{started.get_json()['id']}").get_json()
        if found['status'] != 'running':
            break
        time.sleep(0.02)
    assert found['status'] == 'succeeded' and found['answer'] and found['plan'][0]['title'] == 'Growth' and found['ledger'] and found['specialists']
    assert client.get('/v1/llm/analyses/' + 'e' * 32).status_code == 404
    saved_run(store)
    assert client.get('/v1/llm/references?q=amd').get_json()['references'][0]['kind'] == 'run'


def test_tool_results_count_as_evidence(store):
    from quanterm.llm.toolbox import Toolbox
    box = Toolbox(store, history=FakeHistory(), fundamentals=FakeFundamentals(), budget=2)
    assert box.run('get_fundamentals', {'symbol': 'AAPL', 'periods': 99})['error'] == 'periods must be an integer from 1 to 12'
    assert box.run('get_valuation', {'symbol': 'AAPL', 'extra': 1})['error'] == 'unexpected arguments: extra'
    assert box.run('get_valuation', {'symbol': 'AAPL'})['error'].startswith('tool budget used up')
    assert unsupported_figures('It fell 0.1%.', [{'tool1:calculate': {'result': -0.001}}]) == []


