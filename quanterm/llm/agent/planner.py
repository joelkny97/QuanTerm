"""Plans in code: which analysis steps an intent covers, and metric questions answered straight from the data by a template."""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from .router import ANALYSIS_WORDS, MOVE_WORDS

PLANS: Dict[str, List[Dict[str, Any]]] = {
    'financials': [
        {'title': 'Growth', 'facts': ['quarterly', 'annual', 'derived_quarterly', 'derived_annual'], 'ask': 'How fast are revenue, earnings and EPS growing, and is growth speeding up or slowing?'},
        {'title': 'Profitability and cash', 'facts': ['derived_quarterly', 'valuation', 'quarterly'], 'ask': 'How profitable is the business (margins, ROE) and how much free cash flow does it produce?'},
        {'title': 'Balance sheet', 'facts': ['quarterly', 'derived_quarterly', 'valuation'], 'ask': 'How strong is the balance sheet: cash, net cash or net debt, liabilities against equity, share count?'},
        {'title': 'Valuation against the numbers', 'facts': ['valuation', 'prices', 'derived_annual'], 'ask': 'What does the market price imply (P/E, P/S, yields) given the growth and margins, and how has the stock done?'},
    ],
    'price_move': [
        {'title': 'What the price did', 'facts': ['moves', 'prices'], 'ask': 'Describe the move over the window: total return, the largest days and how unusual they were in daily standard deviations.'},
        {'title': 'Market or stock-specific', 'facts': ['moves'], 'ask': 'How much of the move is explained by the overall market and how much is specific to the stock? Which large days were stock-specific?'},
        {'title': 'Catalysts', 'facts': ['events', 'news', 'moves'], 'ask': 'Which events and news headlines line up with the large stock-specific days? Separate what the data shows from what is only plausible.'},
        {'title': 'Context', 'facts': ['valuation', 'prices'], 'ask': 'Put the move in context: 52-week range, trend, volatility and valuation after the move.'},
    ],
}
RESEARCH_STEPS = {
    'run': [('Performance against the benchmark', 'Compare total return, Sharpe, volatility and drawdown with the buy-and-hold benchmark, using the computed differences and yearly returns.'),
            ('Risk and drawdowns', 'Describe the worst drawdown (depth, dates, recovery), the best and worst months, and return to drawdown against the benchmark.'),
            ('Trading behaviour and costs', 'How much does the strategy trade (fills, turnover), what did costs take, and what do the exposure and signal analysis show?'),
            ('Robustness', 'What could make these results misleading: costs, sample length, regime dependence, the listed assumptions? What would you test next?')],
    'session': [('What the research shows', 'Explain the setup and what the recomputed results say, in plain terms.'),
                ('Caveats and next steps', 'What are the limits of this test or signal and what should be checked next?')],
    'model': [('Predictive quality', 'Judge the cross-validated metrics fold by fold against chance (AUC 0.5 or rank IC 0). Are they stable?'),
              ('Does the signal pay?', 'What do the out-of-sample signal return, hit rate and exposure say, and which features matter most?')],
    'result': [('What the result shows', 'Explain the result and its key numbers in plain terms.'),
               ('Caveats and next steps', 'What are the limits of this result and what should be checked next?')],
    'forecast': [('Forecast and its track record', 'Explain the forecast (expected return, interval) and how accurate the method has been against the naive baseline.')],
}
# Specific metrics a question can ask for, answered straight from the gathered data: (pattern, path in facts, label, format).
METRICS = [
    (r'\bp\s?/\s?e\b|\bpe\s+ratio\b|price[\s-]to[\s-]earnings', ('valuation', 'ratios', 'pe_ttm'), 'P/E (trailing twelve months)', 'ratio'),
    (r'\bp\s?/\s?s\b|price[\s-]to[\s-]sales', ('valuation', 'ratios', 'ps_ttm'), 'P/S (trailing twelve months)', 'ratio'),
    (r'\bp\s?/\s?b\b|price[\s-]to[\s-]book', ('valuation', 'ratios', 'pb'), 'P/B', 'ratio'),
    (r'market\s+cap', ('valuation', 'ratios', 'market_cap'), 'Market cap', 'text'),
    (r'net\s+margin', ('valuation', 'ratios', 'net_margin'), 'Net margin (TTM)', 'percent'),
    (r'gross\s+margin', ('valuation', 'ratios', 'gross_margin'), 'Gross margin (TTM)', 'percent'),
    (r'operating\s+margin', ('valuation', 'ratios', 'operating_margin'), 'Operating margin (TTM)', 'percent'),
    (r'\broe\b|return\s+on\s+equity', ('valuation', 'ratios', 'roe'), 'Return on equity', 'percent'),
    (r'debt[\s-]to[\s-]equity|debt\s*/\s*equity', ('valuation', 'ratios', 'debt_to_equity'), 'Debt to equity', 'ratio'),
    (r'revenue\s+growth', ('valuation', 'ratios', 'revenue_growth_yoy'), 'Revenue growth (year over year)', 'percent'),
    (r'eps\s+growth|earnings\s+growth', ('valuation', 'ratios', 'eps_growth_yoy'), 'EPS growth (year over year)', 'percent'),
    (r'earnings\s+yield', ('valuation', 'ratios', 'earnings_yield'), 'Earnings yield', 'percent'),
    (r'free\s+cash\s+flow\s+yield|fcf\s+yield', ('valuation', 'ratios', 'fcf_yield'), 'Free cash flow yield', 'percent'),
    (r'\b(price|last\s+close|trading\s+at|share\s+price|stock\s+price)\b', ('prices', 'last_close'), 'Last close', 'number'),
    (r'52[\s-]week\s+high', ('prices', 'high_52w'), '52-week high', 'number'),
    (r'52[\s-]week\s+low', ('prices', 'low_52w'), '52-week low', 'number'),
    (r'\bytd\b|year[\s-]to[\s-]date', ('prices', 'returns', 'ytd'), 'Return year to date', 'percent'),
    (r'(1|one)[\s-]year\s+return|return\s+over\s+(the\s+)?(past|last)\s+year', ('prices', 'returns', '1y'), 'Return over one year', 'percent'),
    (r'volatility', ('prices', 'volatility_1y'), 'Volatility (one year, annualized)', 'percent'),
]


def direct_answer(question: str, facts: Dict[str, Any]) -> Optional[str]:
    """When the question only asks for specific metrics and all of them are in the data, the answer is a template, not generated text."""
    if ANALYSIS_WORDS.search(question) or MOVE_WORDS.search(question) or re.search(r'\b(compare|versus|vs\.?|news|how\s+come)\b', question, re.I):
        return None
    lines = []
    for pattern, path, label, fmt in METRICS:
        if not re.search(pattern, question, re.I):
            continue
        value: Any = facts
        for key in path:
            value = value.get(key) if isinstance(value, dict) else None
        if value is None:
            return None  # something asked for is missing: the full flow says so
        shown = f'{value * 100:.1f}%' if fmt == 'percent' else f'{value:.2f}' if fmt == 'ratio' else str(value)
        when = facts[path[0]].get('as_of') or ''
        lines.append(f'- {label}: {shown}' + (f' (as of {when})' if when else ''))
    if not lines:
        return None
    symbol = (facts.get('valuation') or facts.get('prices') or {}).get('symbol', '')
    return f'{symbol}\n' + '\n'.join(lines)


# Which specialist owns each analysis step (its facts are what the step is about).
STEP_OWNER = {'Growth': 'fundamentals', 'Profitability and cash': 'fundamentals', 'Balance sheet': 'fundamentals', 'Valuation against the numbers': 'valuation',
              'What the price did': 'price', 'Market or stock-specific': 'price', 'Catalysts': 'news', 'Context': 'valuation'}


def checklist(intent: str, refs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The analysis steps for an intent, each with its owning specialist: [{'title', 'ask', 'specialist'}]."""
    if intent == 'research':
        steps = []
        for ref in refs:
            for title, ask in RESEARCH_STEPS.get(ref['kind'], RESEARCH_STEPS['result']):
                steps.append({'title': f"{title} · {ref['title']}" if len(refs) > 1 else title, 'ask': ask, 'specialist': 'research'})
        return steps[:6]
    return [{'title': step['title'], 'ask': step['ask'], 'specialist': STEP_OWNER[step['title']]} for step in PLANS.get(intent, [])]
