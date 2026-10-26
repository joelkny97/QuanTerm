"""The key-metrics table for company-health answers, built in code from the ledger.

Every value is a cited fact (so it is exact, verified and linked on the page), and the "What it says" column comes from
fixed rules over those numbers, not from the model. The answering agent writes the verdict and the sections around it.
"""
from __future__ import annotations

from typing import Callable, Dict, List, Optional, Tuple

from .state import Fact

Insight = Callable[[Dict[str, Fact]], str]


def _num(found: Dict[str, Fact], key: str) -> Optional[float]:
    fact = found.get(key)
    return fact.get('number') if fact else None


def _band(value: Optional[float], bands: List[Tuple[float, str]], otherwise: str) -> str:
    if value is None:
        return ''
    for limit, label in bands:
        if value < limit:
            return label
    return otherwise


# (row label, [(fact key, short label)], insight rule). Annual figures for the year; the latest quarter for the balance sheet.
ROWS: List[Tuple[str, List[Tuple[str, str]], Insight]] = [
    ('Revenue', [('annual.metrics.Revenue', ''), ('derived_annual.revenue_growth_yoy', 'y/y')],
     lambda f: _band(_num(f, 'derived_annual.revenue_growth_yoy'), [(0, 'Shrinking'), (5, 'Growing slowly'), (15, 'Growing')], 'Growing fast')),
    ('Net income', [('annual.metrics.Net income', ''), ('derived_annual.net_margin', 'margin')],
     lambda f: _band(_num(f, 'derived_annual.net_margin'), [(0, 'Loss-making'), (5, 'Thin margin'), (15, 'Profitable')], 'Highly profitable')),
    ('Margins', [('derived_annual.gross_margin', 'gross'), ('derived_annual.operating_margin', 'operating')],
     lambda f: _band(_num(f, 'derived_annual.operating_margin'), [(0, 'Operating at a loss'), (10, 'Modest'), (25, 'Solid')], 'Strong')),
    ('Free cash flow', [('derived_annual.free_cash_flow', ''), ('derived_annual.fcf_margin', 'margin')],
     lambda f: _band(_num(f, 'derived_annual.free_cash_flow'), [(0, 'Burning cash')], 'Self-funding')),
    ('Cash conversion', [('derived_annual.cash_conversion', 'OCF / net income')],
     lambda f: _band(_num(f, 'derived_annual.cash_conversion'), [(0.8, 'Profits not turning into cash'), (1.2, 'Cash in line with profits')], 'Cash ahead of profits')),
    ('Cash vs. debt', [('quarterly.metrics.Cash & equivalents', 'cash'), ('quarterly.metrics.Long-term debt', 'long-term debt'), ('derived_quarterly.net_cash', 'net')],
     lambda f: _band(_num(f, 'derived_quarterly.net_cash'), [(0, 'Net debt')], 'Net cash')),
    ('Debt trend', [('derived_quarterly.long_term_debt_growth_yoy', 'long-term debt y/y'), ('derived_quarterly.total_liabilities_growth_yoy', 'liabilities y/y')],
     lambda f: _band(_num(f, 'derived_quarterly.long_term_debt_growth_yoy'), [(-5, 'Deleveraging'), (5, 'Stable debt')], 'Borrowing more')),
    ('Leverage', [('derived_quarterly.debt_to_equity', 'long-term debt / equity')],
     lambda f: _band(_num(f, 'derived_quarterly.debt_to_equity'), [(0.5, 'Low leverage'), (1.5, 'Moderate leverage')], 'High leverage')),
    ('Liquidity', [('derived_quarterly.current_ratio', 'current ratio'), ('derived_quarterly.working_capital', 'working capital')],
     lambda f: _band(_num(f, 'derived_quarterly.current_ratio'), [(1, 'Tight liquidity'), (1.5, 'Adequate liquidity')], 'Comfortable liquidity')),
    ('Valuation', [('valuation.ratios.pe_ttm', 'P/E'), ('valuation.ratios.ps_ttm', 'P/S'), ('valuation.ratios.pb', 'P/B')],
     lambda f: 'P/E not meaningful (losses)' if 'valuation.ratios.pe_ttm' not in f or (_num(f, 'valuation.ratios.pe_ttm') or 0) <= 0
     else _band(_num(f, 'valuation.ratios.pe_ttm'), [(15, 'Inexpensive'), (30, 'Market-like')], 'Rich valuation')),
    ('Share price', [('prices.returns.1y', '1 year'), ('prices.returns.ytd', 'YTD')],
     lambda f: _band(_num(f, 'prices.returns.1y'), [(-10, 'Weak'), (10, 'Flat to modest')], 'Strong')),
]


def latest(facts: List[Fact], symbol: str) -> Dict[str, Fact]:
    """The first (newest) fact per key, with the ticker taken out of the key: 'annual.TTWO.metrics.Revenue' → 'annual.metrics.Revenue'."""
    out: Dict[str, Fact] = {}
    marker = f'.{symbol}.'
    for fact in facts:
        key = fact.get('key', '')
        if marker in key and fact.get('id'):
            out.setdefault(key.replace(marker, '.', 1), fact)
    return out


def health_table(facts: List[Fact], symbol: str) -> Optional[str]:
    """Markdown table of the company's key metrics (None when too little is known to make one)."""
    found = latest(facts, symbol)
    lines = []
    for label, keys, rule in ROWS:
        present = [(key, short) for key, short in keys if key in found]
        cells = [(f'{short} ' if short else '') + f"{found[key]['value']} [{found[key]['id']}]" for key, short in present]
        if present and found[present[0][0]].get('period'):
            cells[0] += f" ({found[present[0][0]]['period']})"
        if not cells:
            continue
        lines.append(f"| {label} | {' · '.join(cells)} | {rule(found) or '—'} |")
    if len(lines) < 3:
        return None
    return '| Metric | Value | What it says |\n|---|---|---|\n' + '\n'.join(lines)


def insert_after_verdict(answer: str, table: str) -> str:
    """Put the table after the answer's first paragraph (the verdict), skipping a heading the model may open with."""
    blocks = (answer or '').strip().split('\n\n')
    at = next((index for index, block in enumerate(blocks) if not block.lstrip().startswith('#')), 0)
    return '\n\n'.join(blocks[:at + 1] + ['### Key metrics', table] + blocks[at + 1:])
