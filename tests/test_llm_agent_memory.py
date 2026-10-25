"""Conversation memory: threads and turns per user, the checkpointer between turns, follow-ups resolved in code."""
from __future__ import annotations

from datetime import date

import pytest

pytest.importorskip('langgraph.checkpoint.sqlite')

from quanterm.auth import ownership
from quanterm.auth.context import acting_as, as_owner
from quanterm.llm.agent import memory
from quanterm.llm.agent.graph import Orchestrator
from quanterm.llm.agent.router import resolve_followup
from quanterm.storage import ResearchStore
from test_llm_agent_graph import CitingLLM
from test_llm_market import FakeFundamentals, FakeHistory
from test_llm_reasoning import FakeEvents, FakeNews, saved_run


@pytest.fixture
def store(tmp_path):
    return ResearchStore(str(tmp_path / 'memory.sqlite3'))


def orchestrator(store, llm=None):
    llm = llm or CitingLLM()
    return Orchestrator(store, lambda: llm, history=FakeHistory(), fundamentals=FakeFundamentals(), events=FakeEvents(), news=FakeNews(),
                        today=date(2026, 10, 23), checkpointer=memory.checkpointer(store))


def test_follow_ups_reuse_the_previous_turn(store):
    agent = orchestrator(store)
    first = agent.run('Why did AAPL drop last week?', thread_id='t1')
    assert first['intent'] == 'price_move' and first['symbols'] == ['AAPL']
    second = agent.run('and MSFT?', thread_id='t1')
    assert second['intent'] == 'price_move' and second['symbols'] == ['MSFT'] and second['window'] == first['window']
    assert 'follow-up: the same price move for MSFT' in second['trace'][0]['detail']
    assert all('AAPL' not in fact['key'] for fact in second['ledger']), 'each turn starts with an empty ledger'
    assert [step['node'] for step in second['trace']].count('route') == 1, 'and with a fresh trace'
    third = agent.run('how are its margins?', thread_id='t1')
    assert third['symbols'] == ['MSFT'] and third['intent'] != 'clarify'
    assert agent.run('how are its margins?')['intent'] == 'clarify', 'without a thread there is nothing to refer back to'
    assert agent.run('how are its margins?', thread_id='t2')['intent'] == 'clarify', 'threads do not share context'


def test_resolving_follow_ups_in_code():
    context = {'symbols': ['AAPL'], 'intent': 'financials', 'window': {'start': '2026-10-01', 'end': '2026-10-23', 'label': 'x'},
               'refs': [{'kind': 'run', 'id': 'a' * 32, 'title': 'Backtest AMD'}]}
    assert resolve_followup('compare it with AMD', context)['symbols'] == ['AAPL', 'AMD']
    assert resolve_followup('what about NVDA', context)['intent'] == 'financials'
    assert resolve_followup('Explain the financials of NVDA in depth please, thoroughly', context)['intent'] is None, 'a full new question is not a follow-up'
    assert resolve_followup('is that run any good?', context)['refs'] == [{'kind': 'run', 'id': 'a' * 32}]
    assert resolve_followup('what is its P/E?', context, symbol='TSLA')['symbols'] == ['TSLA'], 'the focus ticker wins over the conversation'
    assert resolve_followup('why did it drop?', {**context, 'intent': 'price_move'})['window'] == context['window']


def test_threads_are_private_and_deleting_removes_checkpoints(store):
    agent = orchestrator(store)
    threads = memory.Threads(store)
    with acting_as(as_owner('alice')):
        mine = threads.create()
        turn = agent.run('Why did AAPL drop last week?', thread_id=mine['id'])
        threads.save_turn(mine['id'], turn, 'succeeded')
        listed = threads.list()
        assert listed[0]['title'] == 'Why did AAPL drop last week?' and listed[0]['turns'] == 1
        assert threads.get(mine['id'])['turns'][0]['answer'] == turn['answer']
        assert threads.rename(mine['id'], '  AAPL   drop ')['title'] == 'AAPL drop'
    with acting_as(as_owner('bob')):
        assert threads.list() == []
        with pytest.raises(KeyError):
            threads.get(mine['id'])
    with store.connect() as db:
        assert db.execute('SELECT COUNT(*) FROM checkpoints WHERE thread_id=?', (mine['id'],)).fetchone()[0] > 0
    with acting_as(as_owner('alice')):
        threads.delete(mine['id'])
        assert threads.list() == []
    with store.connect() as db:
        assert db.execute('SELECT COUNT(*) FROM checkpoints WHERE thread_id=?', (mine['id'],)).fetchone()[0] == 0


def test_user_data_deletion_and_pruning_cover_conversations(store):
    agent = orchestrator(store)
    threads = memory.Threads(store)
    with acting_as(as_owner('carol')):
        thread = threads.create('Research')
        for question in ('Why did AAPL drop last week?', 'and MSFT?', 'and NVDA?'):
            threads.save_turn(thread['id'], agent.run(question, thread_id=thread['id']), 'succeeded')
    memory.prune(store, thread['id'], keep=5)
    with store.connect() as db:
        assert db.execute('SELECT COUNT(*) FROM checkpoints WHERE thread_id=?', (thread['id'],)).fetchone()[0] == 5
    with acting_as(as_owner('carol')):
        assert agent.run('and AMD?', thread_id=thread['id'])['symbols'] == ['AMD'], 'pruned threads still continue from the latest checkpoint'
    assert ownership.counts(store, 'carol')['llm_turns'] == 3
    deleted = ownership.delete_owned(store, 'carol')
    assert deleted['llm_threads'] == 1 and deleted['llm_turns'] == 3
    with store.connect() as db:
        assert db.execute('SELECT COUNT(*) FROM checkpoints WHERE thread_id=?', (thread['id'],)).fetchone()[0] == 0
