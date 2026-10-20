"""Options metrics feed: captures, point-in-time reads, scheduling, blocks and API."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import numpy as np
import pandas as pd
import pytest

from quanterm.options.service import OptionsMetricsService
from quanterm.storage import ResearchStore
from tests.test_greeks import chain


class Clock:
    def __init__(self, moment: datetime) -> None:
        self.moment = moment

    def __call__(self) -> datetime:
        return self.moment


class History:
    def fetch(self, symbol, start, end, **_):
        days = pd.bdate_range(end=end, periods=40)
        closes = 100 * np.exp(np.cumsum(np.random.default_rng(1).normal(0, 0.01, 40)))
        return {'rows': [dict(symbol=symbol, timestamp=d.date().isoformat(), open=c, high=c, low=c, close=c, volume=1.0) for d, c in zip(days, closes)]}


def service(tmp_path, clock: Clock, vol: float = 0.25) -> OptionsMetricsService:
    def fetch(symbol):
        today = clock().date()
        rows = chain(100, {30: vol, 90: vol + 0.02})
        shift = (today - date(2026, 1, 2)).days  # chain() dates from 2026-01-02; keep them 30/90 days ahead of "today"
        for row in rows:
            row['expiration'] = (date.fromisoformat(row['expiration']) + timedelta(days=shift)).isoformat()
        return {'rows': rows, 'underlying': 100.0, 'quote_time': clock().isoformat(), 'iv30': vol * 100}
    return OptionsMetricsService(ResearchStore(str(tmp_path / 'o.sqlite3')), fetch_contracts=fetch, history=History(), clock=clock)


def test_capture_stores_metrics_with_realized_vol(tmp_path) -> None:
    clock = Clock(datetime(2026, 3, 2, 21, 30, tzinfo=timezone.utc))  # Monday 16:30 New York
    record = service(tmp_path, clock).capture('acme')
    assert record['symbol'] == 'ACME' and record['session'] == '2026-03-02'
    assert record['atm_iv_30'] == pytest.approx(0.25, abs=1e-6) and record['term_slope'] > 0
    assert record['realized_vol_20'] is not None and record['iv_rv_spread'] == pytest.approx(record['atm_iv_30'] - record['realized_vol_20'])


def test_reads_are_point_in_time_by_capture_time(tmp_path) -> None:
    clock = Clock(datetime(2026, 3, 2, 21, 30, tzinfo=timezone.utc))
    feed = service(tmp_path, clock)
    feed.capture('ACME')
    clock.moment = datetime(2026, 3, 3, 21, 30, tzinfo=timezone.utc)
    feed.fetch_contracts = service(tmp_path, clock, vol=0.40).fetch_contracts
    feed.capture('ACME')
    decisions = pd.DatetimeIndex(['2026-03-02 21:00', '2026-03-02 22:00', '2026-03-03 21:00', '2026-03-04 21:00'], tz='UTC')
    iv = feed.daily('ACME', decisions, ['atm_iv_30'])['atm_iv_30'].round(4).tolist()
    assert np.isnan(iv[0]) and iv[1] == 0.25 and iv[2] == 0.25 and iv[3] == 0.40, 'a capture counts only from when it was taken'


def test_capture_due_runs_once_after_the_close(tmp_path) -> None:
    clock = Clock(datetime(2026, 3, 2, 19, 0, tzinfo=timezone.utc))  # 14:00 New York: too early
    feed = service(tmp_path, clock)
    assert feed.capture_due(['ACME']) == []
    clock.moment = datetime(2026, 3, 2, 21, 30, tzinfo=timezone.utc)
    assert len(feed.capture_due(['ACME'])) == 1 and feed.capture_due(['ACME']) == [], 'one post-close capture per session'
    clock.moment = datetime(2026, 3, 7, 21, 30, tzinfo=timezone.utc)  # Saturday
    assert feed.capture_due(['ACME']) == []
    assert 'ACME' in feed.tracked()


def test_options_metric_block_reads_captures(tmp_path) -> None:
    from quanterm.research.blocks import validate
    from quanterm.research.company import company_frame
    clock = Clock(datetime(2026, 3, 2, 21, 30, tzinfo=timezone.utc))
    feed = service(tmp_path, clock)
    feed.capture('ACME')
    index = pd.DatetimeIndex(['2026-02-27', '2026-03-02', '2026-03-03'], tz='UTC')  # research session dates
    frame = company_frame('ACME', index, {'metrics': set(), 'events': set(), 'options': {'atm_iv_30'}}, options=feed)
    values = frame['om:atm_iv_30'].tolist()
    assert np.isnan(values[0]) and np.isnan(values[1]), 'captured at 16:30, after the 16:00 close of its own session'
    assert values[2] == pytest.approx(0.25, abs=1e-6)
    validate({'blocks': [{'id': 'iv', 'op': 'options_metric', 'params': {'metric': 'skew_25d'}}]})


def test_options_metrics_api(tmp_path, monkeypatch) -> None:
    from services.api import create_app
    clock = Clock(datetime(2026, 3, 2, 21, 30, tzinfo=timezone.utc))
    feed = service(tmp_path, clock)
    monkeypatch.setattr('quanterm.options.service.OptionsMetricsService', lambda store: feed)
    client = create_app(store=feed.store).test_client()
    body = client.get('/v1/options/ACME/metrics').json
    assert body['latest']['atm_iv_30'] == pytest.approx(0.25, abs=1e-6) and len(body['history']) == 1
    assert 'skew_25d' in {item['key'] for item in body['metrics']}
