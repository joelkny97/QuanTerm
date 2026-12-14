"""News and social sources for a stock, normalized to one item shape.

Every fetcher returns items like::

    {'id': 'sha1…', 'source': 'Google News · CNBC', 'provider': 'google_news', 'kind': 'news' | 'social',
     'title': '…', 'summary': '…', 'url': '…', 'published_at': '2026-10-20T10:47:18+00:00',
     'author': '…', 'symbols': ['AAPL'], 'provider_sentiment': 'bullish' | 'bearish' | None, 'meta': {...}}

Free sources: Google News, Nasdaq and Seeking Alpha RSS, Reddit (RSS search of finance
subreddits) and StockTwits. Unusual Whales headlines and option-flow alerts are used when
``UW_API_TOKEN`` is set (a paid API; https://api.unusualwhales.com/docs).
"""
from __future__ import annotations

import hashlib
import html
import json
import os
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Callable, Dict, List, Optional

USER_AGENT = 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0 Safari/537.36'
SUBREDDITS = ('stocks', 'wallstreetbets', 'options', 'investing')
ATOM = '{http://www.w3.org/2005/Atom}'
TAGS = re.compile(r'<[^>]+>')
Opener = Callable[..., Any]


def _get(url: str, opener: Optional[Opener], headers: Optional[Dict[str, str]] = None, timeout: float = 15) -> bytes:
    request = urllib.request.Request(url, headers={'User-Agent': USER_AGENT, 'Accept': '*/*', **(headers or {})})
    with (opener or urllib.request.urlopen)(request, timeout=timeout) as response:
        return response.read(5_000_000)


def _text(value: Optional[str], limit: int = 600) -> str:
    cleaned = html.unescape(TAGS.sub(' ', value or ''))
    return re.sub(r'\s+', ' ', cleaned).strip()[:limit]


def _when(value: Optional[str]) -> Optional[str]:
    if not value:
        return None
    try:
        moment = parsedate_to_datetime(value) if not re.match(r'^\d{4}-\d{2}-\d{2}', value) else datetime.fromisoformat(value.replace('Z', '+00:00'))
    except (TypeError, ValueError):
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc).isoformat()


def item_id(*parts: str) -> str:
    return hashlib.sha1('|'.join(part or '' for part in parts).encode()).hexdigest()


def _item(provider: str, source: str, kind: str, title: str, url: str, published: Optional[str], symbol: str, **extra: Any) -> Dict[str, Any]:
    return {'id': item_id(provider, url or title), 'provider': provider, 'source': source, 'kind': kind, 'title': title, 'summary': extra.pop('summary', ''),
            'url': url, 'published_at': published, 'author': extra.pop('author', None), 'symbols': [symbol], 'provider_sentiment': extra.pop('provider_sentiment', None),
            'meta': extra}


def _rss_items(payload: bytes) -> List[ET.Element]:
    return ET.fromstring(payload).findall('.//item')


def google_news(symbol: str, *, query: Optional[str] = None, opener: Optional[Opener] = None) -> List[Dict[str, Any]]:
    q = urllib.parse.quote(query or f'{symbol} stock')
    out = []
    for node in _rss_items(_get(f'https://news.google.com/rss/search?q={q}&hl=en-US&gl=US&ceid=US:en', opener)):
        title = _text(node.findtext('title'))
        outlet = _text(node.findtext('source')) or 'Google News'
        if outlet and title.endswith(f' - {outlet}'):
            title = title[: -len(outlet) - 3]
        out.append(_item('google_news', outlet, 'news', title, node.findtext('link') or '', _when(node.findtext('pubDate')), symbol))
    return out


def nasdaq(symbol: str, *, opener: Optional[Opener] = None) -> List[Dict[str, Any]]:
    out = []
    for node in _rss_items(_get(f'https://www.nasdaq.com/feed/rssoutbound?symbol={urllib.parse.quote(symbol)}', opener)):
        author = node.findtext('{http://purl.org/dc/elements/1.1/}creator')
        out.append(_item('nasdaq', f'Nasdaq · {author}' if author else 'Nasdaq', 'news', _text(node.findtext('title')), node.findtext('link') or '',
                         _when(node.findtext('pubDate')), symbol, summary=_text(node.findtext('description')), author=author))
    return out


def seeking_alpha(symbol: str, *, opener: Optional[Opener] = None) -> List[Dict[str, Any]]:
    out = []
    for node in _rss_items(_get(f'https://seekingalpha.com/api/sa/combined/{urllib.parse.quote(symbol)}.xml', opener)):
        guid = node.findtext('guid') or ''
        link = guid if guid.startswith('http') and '/MarketCurrent' not in guid else node.findtext('link') or guid
        out.append(_item('seeking_alpha', 'Seeking Alpha', 'news', _text(node.findtext('title')), link, _when(node.findtext('pubDate')), symbol,
                         author=node.findtext('{https://seekingalpha.com/api/1.0}author_name')))
    return out


def reddit(symbol: str, *, subreddits: tuple = SUBREDDITS, opener: Optional[Opener] = None) -> List[Dict[str, Any]]:
    out = []
    for sub in subreddits:
        url = f'https://www.reddit.com/r/{sub}/search.rss?q={urllib.parse.quote(symbol)}&restrict_sr=1&sort=new&t=month'
        try:
            root = ET.fromstring(_get(url, opener))
        except Exception:
            continue  # one subreddit failing does not drop the others
        for entry in root.findall(f'{ATOM}entry'):
            link = entry.find(f'{ATOM}link')
            author = entry.findtext(f'{ATOM}author/{ATOM}name')
            out.append(_item('reddit', f'Reddit · r/{sub}', 'social', _text(entry.findtext(f'{ATOM}title')), link.get('href') if link is not None else '',
                             _when(entry.findtext(f'{ATOM}published') or entry.findtext(f'{ATOM}updated')), symbol,
                             summary=_text(entry.findtext(f'{ATOM}content')), author=author, subreddit=sub))
    return out


def stocktwits(symbol: str, *, opener: Optional[Opener] = None) -> List[Dict[str, Any]]:
    payload = json.loads(_get(f'https://api.stocktwits.com/api/2/streams/symbol/{urllib.parse.quote(symbol)}.json', opener))
    out = []
    for message in payload.get('messages') or []:
        sentiment = ((message.get('entities') or {}).get('sentiment') or {}).get('basic')
        user = message.get('user') or {}
        item = _item('stocktwits', 'StockTwits', 'social', _text(message.get('body'), 1000), f"https://stocktwits.com/message/{message.get('id')}",
                     _when(message.get('created_at')), symbol, author=user.get('username'),
                     provider_sentiment=sentiment.lower() if sentiment else None, followers=user.get('followers'), likes=(message.get('likes') or {}).get('total'))
        others = [entry['symbol'] for entry in message.get('symbols') or [] if entry.get('symbol') and not entry['symbol'].endswith('.X') and entry['symbol'] not in ('DOWI', 'IUXX', 'SPX')]
        item['symbols'] = sorted({symbol, *others})
        out.append(item)
    return out


def _uw(path: str, params: Dict[str, Any], opener: Optional[Opener]) -> Any:
    from quanterm.datasources.settings import credential
    token = credential('UW_API_TOKEN')
    if not token:
        raise LookupError('add an Unusual Whales token in Settings → Data sources')
    return json.loads(_get(f'https://api.unusualwhales.com{path}?{urllib.parse.urlencode(params)}', opener, headers={'Authorization': f'Bearer {token}', 'Accept': 'application/json'}))


def unusual_whales_news(symbol: str, *, opener: Optional[Opener] = None) -> List[Dict[str, Any]]:
    payload = _uw('/api/news/headlines', {'ticker': symbol, 'limit': 100}, opener)
    rows = payload.get('data', payload) if isinstance(payload, dict) else payload
    out = []
    for row in rows if isinstance(rows, list) else []:
        sentiment = str(row.get('sentiment') or '').lower() or None
        item = _item('unusual_whales', f"Unusual Whales · {row.get('source') or 'news'}", 'news', _text(row.get('headline')), '',
                     _when(row.get('created_at')), symbol, provider_sentiment=sentiment if sentiment in ('bullish', 'bearish') else None,
                     is_major=row.get('is_major'), tags=row.get('tags'))
        item['id'] = item_id('unusual_whales', row.get('headline') or '', row.get('created_at') or '')
        item['symbols'] = sorted({symbol, *[str(t).upper() for t in row.get('tickers') or []]})
        out.append(item)
    return out


def unusual_whales_flow(symbol: str, *, opener: Optional[Opener] = None) -> List[Dict[str, Any]]:
    """Unusual options-flow alerts (last 7 days by default): premium, sweep/floor flags, greeks."""
    payload = _uw('/api/option-trades/flow-alerts', {'ticker_symbol': symbol, 'limit': 100}, opener)
    rows = payload.get('data', payload) if isinstance(payload, dict) else payload
    keys = ('alert_rule', 'ticker', 'option_chain', 'type', 'strike', 'expiry', 'price', 'underlying_price', 'total_premium', 'total_ask_side_prem',
            'total_bid_side_prem', 'total_size', 'volume', 'open_interest', 'volume_oi_ratio', 'has_sweep', 'has_floor', 'iv', 'delta', 'created_at')
    return [{key: row.get(key) for key in keys} for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


SOURCES: Dict[str, Dict[str, Any]] = {
    'google_news': {'label': 'Google News', 'kind': 'news', 'fetch': google_news, 'requires': None},
    'nasdaq': {'label': 'Nasdaq', 'kind': 'news', 'fetch': nasdaq, 'requires': None},
    'seeking_alpha': {'label': 'Seeking Alpha', 'kind': 'news', 'fetch': seeking_alpha, 'requires': None},
    'reddit': {'label': 'Reddit', 'kind': 'social', 'fetch': reddit, 'requires': None},
    'stocktwits': {'label': 'StockTwits', 'kind': 'social', 'fetch': stocktwits, 'requires': None},
    'unusual_whales': {'label': 'Unusual Whales', 'kind': 'news', 'fetch': unusual_whales_news, 'requires': 'UW_API_TOKEN'},
}



def _credential(name: str) -> Optional[str]:
    from quanterm.datasources.settings import credential
    return credential(name)

def catalog() -> List[Dict[str, Any]]:
    return [{'key': key, 'label': spec['label'], 'kind': spec['kind'], 'requires': spec['requires'],
             'configured': not spec['requires'] or bool(_credential(spec['requires']))} for key, spec in SOURCES.items()]


MARKET_FEEDS = {
    'cnbc_top': ('CNBC', 'https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=100003114'),
    'cnbc_markets': ('CNBC Markets', 'https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=20910258'),
    'marketwatch': ('MarketWatch', 'https://feeds.content.dowjones.io/public/rss/mw_topstories'),
    'nasdaq_markets': ('Nasdaq', 'https://www.nasdaq.com/feed/rssoutbound?category=Markets'),
    'seeking_alpha_currents': ('Seeking Alpha', 'https://seekingalpha.com/market_currents.xml'),
    'google_business': ('Google News', 'https://news.google.com/rss/topics/CAAqJggKIiBDQkFTRWdvSUwyMHZNRGx6TVdZU0FtVnVHZ0pWVXlnQVAB?hl=en-US&gl=US&ceid=US:en'),
}


def market_headlines(*, feeds: Optional[Dict[str, tuple]] = None, opener: Optional[Opener] = None) -> Dict[str, Any]:
    """Market-wide headlines from business/markets RSS feeds: {'items', 'errors'} (a failing feed is skipped)."""
    items, errors = [], {}
    for key, (label, url) in (feeds or MARKET_FEEDS).items():
        try:
            nodes = _rss_items(_get(url, opener))
        except Exception as exc:
            errors[key] = str(exc)[:120]
            continue
        for node in nodes:
            title = _text(node.findtext('title'))
            outlet = _text(node.findtext('source')) or label
            if title.endswith(f' - {outlet}'):
                title = title[: -len(outlet) - 3]
            item = _item(key, outlet if key == 'google_business' else label, 'news', title, node.findtext('link') or '', _when(node.findtext('pubDate')), '',
                         summary=_text(node.findtext('description')))
            item['symbols'] = []
            items.append(item)
    return {'items': items, 'errors': errors}


def catalog_configured(key: str) -> bool:
    requirement = SOURCES[key]['requires']
    return not requirement or bool(os.environ.get(requirement))
