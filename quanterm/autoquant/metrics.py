"""The vetted factor palette: common quant metrics as research-block pipeline presets.

Every preset is a validated ``quanterm.research.blocks`` pipeline with a ``score`` block, so
a feature AutoQuant finds is immediately usable in the rules builder, ML lab and backtester —
no new feature engine. Technical presets need only prices; fundamental, options and social
presets read point-in-time company data (filings count from the day after filing, option
metrics from their capture time, news from before each session close).
"""
from __future__ import annotations

from typing import Any, Dict, List, Sequence

from quanterm.research import blocks


def _single(op: str, params: Dict[str, Any], *, takes_input: bool = True) -> Dict[str, Any]:
    block = {'id': 'score', 'op': op, 'params': params}
    if takes_input:
        block['input'] = 'close'
    return {'blocks': [block], 'score': 'score'}


def _company(op: str, metric: str) -> Dict[str, Any]:
    return {'blocks': [{'id': 'score', 'op': op, 'params': {'metric': metric}}], 'score': 'score'}


PRESETS: List[Dict[str, Any]] = [
    # Technical: trend, mean reversion, volatility, breakout
    {'name': 'momentum_20', 'universe': 'technical', 'label': '20-session momentum', 'pipeline': _single('momentum', {'window': 20})},
    {'name': 'momentum_60', 'universe': 'technical', 'label': '60-session momentum', 'pipeline': _single('momentum', {'window': 60})},
    {'name': 'zscore_20', 'universe': 'technical', 'label': 'Price z-score vs 20-session mean', 'pipeline': _single('zscore', {'window': 20})},
    {'name': 'rsi_14', 'universe': 'technical', 'label': 'RSI(14)', 'pipeline': _single('rsi', {'window': 14})},
    {'name': 'pctb_20', 'universe': 'technical', 'label': 'Bollinger %B(20, 2σ)', 'pipeline': _single('pctb', {'window': 20, 'k': 2.0})},
    {'name': 'volatility_20', 'universe': 'technical', 'label': '20-session realized volatility', 'pipeline': _single('volatility', {'window': 20, 'periods_per_year': 252})},
    {'name': 'breakout_55', 'universe': 'technical', 'label': 'Close ÷ 55-session high',
     'pipeline': {'blocks': [{'id': 'peak', 'op': 'rolling_max', 'input': 'close', 'params': {'window': 55}},
                             {'id': 'score', 'op': 'div', 'input': 'close', 'params': {'other': 'peak'}}], 'score': 'score'}},
    # Fundamental: value, quality, growth (point in time)
    {'name': 'earnings_yield', 'universe': 'fundamental', 'label': 'Earnings yield', 'pipeline': _company('fundamental', 'earnings_yield')},
    {'name': 'fcf_yield', 'universe': 'fundamental', 'label': 'Free-cash-flow yield', 'pipeline': _company('fundamental', 'fcf_yield')},
    {'name': 'roe', 'universe': 'fundamental', 'label': 'Return on equity', 'pipeline': _company('fundamental', 'roe')},
    {'name': 'gross_margin', 'universe': 'fundamental', 'label': 'Gross margin', 'pipeline': _company('fundamental', 'gross_margin')},
    {'name': 'revenue_growth_yoy', 'universe': 'fundamental', 'label': 'Revenue growth (YoY)', 'pipeline': _company('fundamental', 'revenue_growth_yoy')},
    # Options-implied (from daily chain captures)
    {'name': 'iv_rv_spread', 'universe': 'options', 'label': 'ATM IV 30 − realized vol 20', 'pipeline': _company('options_metric', 'iv_rv_spread')},
    {'name': 'skew_25d', 'universe': 'options', 'label': '25-delta skew', 'pipeline': _company('options_metric', 'skew_25d')},
    {'name': 'dealer_gamma_norm', 'universe': 'options', 'label': 'Dealer gamma tilt', 'pipeline': _company('options_metric', 'dealer_gamma_norm')},
    {'name': 'spot_vs_flip', 'universe': 'options', 'label': 'Spot vs gamma flip', 'pipeline': _company('options_metric', 'spot_vs_flip')},
    # Social / news
    {'name': 'sentiment', 'universe': 'social', 'label': 'News & social sentiment', 'pipeline': _company('news_metric', 'sentiment')},
    {'name': 'buzz', 'universe': 'social', 'label': 'Buzz (mention volume vs normal)', 'pipeline': _company('news_metric', 'buzz')},
    {'name': 'bullish_share', 'universe': 'social', 'label': 'Bullish share of posts', 'pipeline': _company('news_metric', 'bullish_share')},
]
BY_NAME = {preset['name']: preset for preset in PRESETS}

# Every preset must be a valid pipeline; fail at import, not mid-run.
for _preset in PRESETS:
    blocks.validate(_preset['pipeline'])


def catalog(universes: Sequence[str]) -> List[Dict[str, Any]]:
    """Presets in the enabled universes, in palette order."""
    return [preset for preset in PRESETS if preset['universe'] in set(universes)]
