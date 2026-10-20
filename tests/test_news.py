"""News and social feed: parsing, storage, point-in-time metrics, market headlines and API (offline)."""
from __future__ import annotations

import io
import json
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
import pytest

from quanterm.news import sources
from quanterm.news.parser import analyze, company_names, price_action, sentiment, tickers
from quanterm.news.service import NewsService
from quanterm.storage import ResearchStore

NOW = datetime(2026, 3, 4, 21, 30, tzinfo=timezone.utc)


def test_parser_reads_tickers_sentiment_price_action_and_tags() -> None:
    names = company_names({'NVDA': 'NVIDIA CORP', 'HD': 'HOME DEPOT, INC.', 'WDC': 'WESTERN DIGITAL CORP'})
    assert names == {'nvidia': 'NVDA', 'home depot': 'HD', 'western digital': 'WDC'}
    item = analyze({'title': 'Nvidia jumps 4.5% after earnings beat; $AMD calls light up, breaks out above $200', 'symbols': []}, names=names)
    assert item['tickers'] == ['AMD', 'NVDA'] and item['direction'] == 'bullish' and 'earnings' in item['events'] and 'options_flow' not in item['events']
    assert {'type': 'move', 'percent': 4.5, 'direction': 'up'} in item['price_action']
    assert {'type': 'level', 'level': 200.0, 'verb': 'breaks out above'} in item['price_action']
    assert analyze({'title': 'Shoppers head home early', 'symbols': []}, names=names)['tickers'] == []
    assert sentiment('Results were not weak') > 0 and sentiment('Apple misses and cuts guidance') < 0
    assert price_action('those 335 puts') == [{'type': 'option', 'strike': 335.0, 'right': 'put'}]
    assert tickers('$DOWI $XCN.X $TSLA') == ['TSLA'], 'index and crypto codes from social platforms are dropped'
    assert analyze({'title': 'meh', 'symbols': ['AAPL'], 'provider_sentiment': 'bearish'})['direction'] == 'bearish'


class Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


def test_rss_and_stocktwits_are_normalized() -> None:
    rss = b'''<rss><channel><item><title>Apple beats - CNBC</title><link>https://x/1</link><pubDate>Tue, 03 Mar 2026 14:00:00 GMT</pubDate><source>CNBC</source></item></channel></rss>'''
    news = sources.google_news('AAPL', opener=lambda request, timeout: Response(rss))
    assert news[0]['title'] == 'Apple beats' and news[0]['source'] == 'CNBC' and news[0]['published_at'] == '2026-03-03T14:00:00+00:00'
    stream = {'messages': [{'id': 7, 'body': '$AAPL $NVDA to the moon', 'created_at': '2026-03-03T15:00:00Z', 'entities': {'sentiment': {'basic': 'Bullish'}},
                            'user': {'username': 'trader', 'followers': 10}, 'symbols': [{'symbol': 'AAPL'}, {'symbol': 'NVDA'}, {'symbol': 'XCN.X'}]}]}
    posts = sources.stocktwits('AAPL', opener=lambda request, timeout: Response(json.dumps(stream).encode()))
    assert posts[0]['provider_sentiment'] == 'bullish' and posts[0]['symbols'] == ['AAPL', 'NVDA'] and posts[0]['kind'] == 'social'


def item(i: int, published: datetime, title: str, *, kind: str = 'news', symbols=('ACME',), sentiment_label=None) -> dict:
    return {'id': f'id{i}', 'provider': 'fake', 'source': 'Fake', 'kind': kind, 'title': title, 'summary': '', 'url': f'https://x/{i}',
            'published_at': published.isoformat(), 'author': None, 'symbols': list(symbols), 'provider_sentiment': sentiment_label, 'meta': {}}


class Clock:
    def __init__(self, moment):
        self.moment = moment

    def __call__(self):
        return self.moment


def service(tmp_path, feed, clock=None) -> NewsService:
    return NewsService(ResearchStore(str(tmp_path / 'n.sqlite3')), fetchers={'fake': lambda symbol: feed()}, names=lambda symbol: {'acme': 'ACME'},
                       market=lambda: {'items': [item(99, NOW, 'Acme rallies 3% as Fed holds rates', symbols=())], 'errors': {}}, clock=clock or Clock(NOW))


def test_fetch_stores_dedupes_throttles_and_summarizes(tmp_path) -> None:
    calls = []
    def feed():
        calls.append(1)
        return [item(1, NOW - timedelta(hours=2), 'Acme beats earnings; $BETA up 5%'), item(2, NOW - timedelta(hours=1), 'ACME beats earnings; $BETA up 5%'),
                item(3, NOW - timedelta(minutes=30), 'acme to the moon', kind='social', sentiment_label='bullish')]
    clock = Clock(NOW)
    news = service(tmp_path, feed, clock)
    status = news.fetch('acme')
    assert status['fetched'] and status['new'] == 2, 'the syndicated duplicate headline is dropped'
    assert news.fetch('ACME')['fetched'] is False and len(calls) == 1, 'refetches are throttled'
    clock.moment = NOW + timedelta(minutes=11)
    assert news.fetch('ACME')['fetched'] and news.fetch('ACME', force=True)['fetched']
    items = news.items('ACME')
    summary = news.summary('ACME', items)
    assert summary['count'] == 2 and summary['social'] == 1 and summary['co_mentions'] == {'BETA': 1}
    assert summary['events'] == {'earnings': 1} and summary['bullish_share'] == 1.0


def test_daily_metrics_count_only_items_published_before_each_close(tmp_path) -> None:
    day = lambda d, h: datetime(2026, 3, d, h, tzinfo=timezone.utc)
    feed = lambda: [item(i, day(2, 15), f'Acme item {i}') for i in range(2)] + [item(10 + i, day(3, 15), f'Acme rallies {i}') for i in range(6)] \
        + [item(20, day(3, 22), 'Acme after close')]
    news = service(tmp_path, feed)
    news.fetch('ACME')
    closes = pd.DatetimeIndex([day(2, 21), day(3, 21), day(4, 21)])
    frame = news.daily('ACME', closes)
    assert frame['mentions'].tolist() == [2, 6, 1], 'the 22:00 story counts toward the next session'
    assert frame.loc[closes[1], 'buzz'] == pytest.approx(6 / 2) and frame.loc[closes[1], 'sentiment'] > 0
    assert np.isnan(frame.loc[closes[0], 'buzz'])


def test_news_metric_block_and_market_headlines(tmp_path) -> None:
    from quanterm.research.blocks import validate
    from quanterm.research.company import company_frame
    news = service(tmp_path, lambda: [item(1, datetime(2026, 3, 3, 15, tzinfo=timezone.utc), 'Acme beats')])
    news.fetch('ACME')
    index = pd.DatetimeIndex(['2026-03-02', '2026-03-03'], tz='UTC')
    frame = company_frame('ACME', index, {'news': {'mentions'}}, news=news)
    assert frame['nw:mentions'].tolist() == [0, 1]
    validate({'blocks': [{'id': 'b', 'op': 'news_metric', 'params': {'metric': 'sentiment'}}]})
    top = news.top_market()
    assert top['items'][0]['tickers'] == ['ACME'] and top['trending'] == {'ACME': 1} and 'rates_macro' in top['industries']


def test_news_api(tmp_path) -> None:
    from services.api import create_app
    news = service(tmp_path, lambda: [item(1, NOW - timedelta(hours=1), 'Acme beats; shares up 4%')])
    client = create_app(store=news.store, news=news).test_client()
    body = client.get('/v1/news/ACME?days=7').json
    assert body['summary']['count'] == 1 and body['items'][0]['price_action'][0]['percent'] == 4.0
    assert client.get('/v1/news/market').json['trending'] == {'ACME': 1}
    catalog = client.get('/v1/news/catalog').json
    assert {source['key'] for source in catalog['sources']} >= {'google_news', 'stocktwits', 'unusual_whales'}
    assert client.get('/v1/news/ACME/flow').status_code == 503


def test_api_keeps_ranked_mappings_in_order(tmp_path) -> None:
    from services.api import create_app
    news = service(tmp_path, lambda: [])
    news.market = lambda: {'items': [item(1, NOW, '$ZZZ up'), item(2, NOW, '$ZZZ and $AAA'), item(3, NOW, '$ZZZ again')], 'errors': {}}
    body = create_app(store=news.store, news=news).test_client().get('/v1/news/market').get_data(as_text=True)
    assert body.index('"ZZZ"') < body.index('"AAA"'), 'most-mentioned first, not alphabetical'
