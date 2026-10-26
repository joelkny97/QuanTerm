"""Evidence ledger and citation checks for the orchestrated assistant (no model involved)."""
from __future__ import annotations

from quanterm.llm.agent import ledger, verifier, writer
from quanterm.llm.agent.state import merge_facts


def sample():
    valuation = facts = ledger.facts_from('valuation', {'as_of': '2026-10-24', 'pe_ttm': 34.2, 'net_margin': 0.243, 'market_cap': 3.5e12, 'note': 'ignored'},
                                         specialist='valuation', subject='AAPL', source={'tool': 'get_valuation', 'args': {'symbol': 'AAPL'}})
    prices = ledger.facts_from('prices', {'returns': {'1m': -0.052, 'ytd': 0.118}, 'last': {'date': '2026-10-24', 'close': 227.5}},
                               specialist='price', subject='AAPL')
    quarterly = ledger.facts_from('quarterly', {'rows': [{'period': '2026-Q3', 'revenue': 94.9e9}, {'period': '2026-Q2', 'revenue': 85.8e9}]},
                                  specialist='fundamentals', subject='AAPL')
    return ledger.number_facts(merge_facts(merge_facts(valuation, prices), quarterly))


def test_facts_are_flattened_with_periods_labels_and_percentages():
    facts = sample()
    by_key = {fact['key']: fact for fact in facts}
    assert by_key['valuation.AAPL.pe_ttm']['value'] == 34.2 and by_key['valuation.AAPL.pe_ttm']['period'] == '2026-10-24'
    assert by_key['valuation.AAPL.net_margin']['value'] == '24.3%' and by_key['valuation.AAPL.net_margin']['number'] == 24.3
    assert by_key['prices.AAPL.returns.1m']['value'] == '-5.2%'
    assert {fact['period'] for fact in facts if fact['key'] == 'quarterly.AAPL.rows.revenue'} == {'2026-Q3', '2026-Q2'}
    assert not any('note' in fact['key'] for fact in facts)
    # ids follow the fixed specialist order: price first, then valuation, then fundamentals
    assert facts[0]['specialist'] == 'price' and [fact['id'] for fact in facts] == [f'F{n}' for n in range(1, len(facts) + 1)]
    text = ledger.ledger_text(facts)
    assert '[F' in text and 'AAPL pe ttm (2026-10-24): 34.2' in text


def test_period_aligned_tables_tag_each_value_with_its_period():
    table = {'periods': ['2026-Q3', '2026-Q2'], 'metrics': {'Revenue': ['94.9B', '85.8B']}, 'revenue_growth_yoy': [0.061, 0.052], 'period_ends': ['2026-09-27', '2026-06-28']}
    facts = ledger.facts_from('quarterly', table, specialist='fundamentals', subject='AAPL')
    assert [(fact['key'], fact['period'], fact['value']) for fact in facts] == [
        ('quarterly.AAPL.metrics.Revenue', '2026-Q3', '94.9B'), ('quarterly.AAPL.metrics.Revenue', '2026-Q2', '85.8B'),
        ('quarterly.AAPL.revenue_growth_yoy', '2026-Q3', '6.1%'), ('quarterly.AAPL.revenue_growth_yoy', '2026-Q2', '5.2%')]
    assert facts[0]['number'] == 94.9e9


def test_merging_keeps_one_fact_per_key_and_period():
    one = ledger.facts_from('valuation', {'pe_ttm': 34.2}, specialist='valuation')
    assert len(merge_facts(one, one)) == 1


def ids(facts):
    return {fact['key']: fact['id'] for fact in facts}


def test_cited_figures_must_match_their_fact():
    facts = sample()
    pe, margin, month = ids(facts)['valuation.AAPL.pe_ttm'], ids(facts)['valuation.AAPL.net_margin'], ids(facts)['prices.AAPL.returns.1m']
    good = f'Apple trades at 34.2 [{pe}] times earnings with a 24.3% [{margin}] net margin; it fell 5.2% [{month}] over the past month.'
    report = ledger.check_citations(good, facts)
    assert report['cited'] == [pe, margin, month] and not report['uncited'] and not report['mismatched'] and not report['unknown']
    wrong = f'Apple trades at 41.0 [{pe}] times earnings [F99].'
    report = ledger.check_citations(wrong + ' Revenue was 12.7B.', facts)
    assert report['mismatched'] == [{'figure': '41.0', 'ids': [pe]}] and report['uncited'] == ['12.7B']


def test_correct_uncited_figures_get_their_citation_and_wrong_ones_are_removed():
    facts = sample()
    pe = ids(facts)['valuation.AAPL.pe_ttm']
    checked = verifier.verify('The P/E is 34.2 and the margin is 31.5%.', facts)
    assert checked['report']['citable'] == {'34.2': pe} and checked['unsupported'] == ['31.5%']
    final = verifier.finalize('The P/E is 34.2 and the margin is 31.5% [F99]. You should buy it.', facts, 'what is the P/E of AAPL')
    assert f'34.2 [{pe}]' in final['answer'] and '[unverified]' in final['answer'] and '[F99]' not in final['answer']
    assert '[not advice]' in final['answer'] and final['status'] == 'redacted' and final['cited'] == [pe]


def test_numbers_from_the_question_dates_years_and_periods_are_not_flagged():
    facts = sample()
    report = ledger.check_citations('Since 2024, over the 52-week range and in Q3 2026 (2026-10-24), the 15% you mentioned stands; 3 filings.', facts,
                                    question='did it grow 15%?')
    assert not report['uncited'] and not report['citable']


def test_writer_prompts_list_the_facts_and_require_citations():
    facts = sample()
    small = writer.write_prompt('What is AAPL P/E?', facts, profile='small', missing={'news': 'no headlines'})
    assert '[F1]' in small and 'square brackets' in small and 'news: no headlines' in small and 'at most 5 short sentences' in small
    capable = writer.write_prompt('Analyze AAPL', facts, profile='capable', findings=[{'title': 'Valuation', 'text': 'P/E 34.2 [F4].'}],
                                  issues=['41.0 does not match F4'])
    assert 'bullets' in capable and '## Valuation' in capable and 'previous answer broke the rules: 41.0 does not match F4' in capable


def test_scale_words_read_like_suffixes():
    facts = ledger.number_facts(ledger.facts_from('prices', {'avg_volume_20d': '2.00M', 'market_cap': '3.06T'}, specialist='price', subject='NVDA'))
    volume, cap = facts[0]['id'], facts[1]['id']
    report = ledger.check_citations(f'Average volume was 2.00 million [{volume}] and the market cap 3.06 trillion [{cap}], not 306.0 billion [{cap}].', facts)
    assert report['cited'] == [volume, cap] and report['mismatched'] == [{'figure': '306.0 billion', 'ids': [cap]}]


def test_calc_requests_are_computed_in_code_inline_or_on_their_own_line():
    from quanterm.llm.agent import drafts
    facts = sample()
    pe = ids(facts)['valuation.AAPL.pe_ttm']
    text, created, log = drafts.run_calcs(f'Rich. [CALC: [{pe}] / 2] and\nCALC: [{pe}] * 2\nCALC: [F999] + 1\nCALC: __import__("os")', facts)
    assert [fact['value'] for fact in created] == [17.1, 68.4] and created[0]['id'] == f"F{len(facts) + 1}" and created[0]['source']['args']['inputs'] == [pe]
    assert f'[{pe}] / 2 = 17.1 [{created[0]["id"]}]' in text and 'CALC' not in text
    assert [item['ok'] for item in log] == [True, True, False, False], 'unknown facts and code are refused'
    again, more, _ = drafts.run_calcs(f'CALC: [{pe}] / 2', facts + created)
    assert more == [] and created[0]['id'] in again, 'the same calculation is one fact'


def test_citations_and_redactions_touch_whole_figures_only():
    from quanterm.llm import guardrails
    facts = ledger.number_facts(ledger.facts_from('annual', {'net_income': -298.2e6, 'loss': -298.0}, specialist='fundamentals', subject='TTWO'))
    income, loss = facts[0]['id'], facts[1]['id']
    table = f'| Net income | -298.20M [{income}] |'
    assert ledger.add_citations(f'{table}\nThe loss was -298.', {'-298': loss}) == f'{table}\nThe loss was -298 [{loss}].'
    assert guardrails.finalize(f'{table} and 1,298 units, 7.5', ['298', '7.5']).startswith(f'{table} and 1,298 units, [unverified]')
