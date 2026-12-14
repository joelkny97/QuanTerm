"""Fundamentals (point-in-time, restatements, splits, Q4 derivation) and corporate events, offline."""
from __future__ import annotations

import io
import json
from datetime import date, datetime, timezone
from typing import Any

import numpy as np
import pandas as pd
import pytest

from quanterm.events import EventsService, event_study, filing_events, price_events, reaction_session, timing
from quanterm.fundamentals import FundamentalsService
from quanterm.fundamentals.facts import normalize_sec, point_in_time, statement_table
from quanterm.fundamentals.sec import SecClient, SecConfigError, user_agent
from quanterm.fundamentals.yahoo import fetch_timeseries


def fact(start: str | None, end: str, val: float, filed: str, form: str = '10-Q', fy: int = 2024, fp: str = 'Q1') -> dict[str, Any]:
    return {k: v for k, v in dict(start=start, end=end, val=val, filed=filed, form=form, fy=fy, fp=fp, accn=f'acc-{filed}').items() if v is not None}


QUARTERS = [('2023-10-01', '2023-12-30', '2024-02-01', 'Q1'), ('2023-12-31', '2024-03-30', '2024-05-02', 'Q2'), ('2024-03-31', '2024-06-29', '2024-08-01', 'Q3')]


def company_facts() -> dict[str, Any]:
    revenue = [fact(s, e, 100.0 + i, f, fp=fp) for i, (s, e, f, fp) in enumerate(QUARTERS)]
    revenue += [fact('2023-10-01', '2024-06-29', 303.0, '2024-08-01', fp='Q3'),            # nine-month YTD
                fact('2023-10-01', '2024-09-28', 420.0, '2024-11-01', form='10-K', fp='FY'),  # fiscal year → Q4 = 117
                fact('2023-12-31', '2024-03-30', 95.0, '2024-11-01', form='10-K', fp='FY')]   # Q2 restated later
    eps = [fact(s, e, 2.0, f, fp=fp) for s, e, f, fp in QUARTERS] + [fact('2024-06-30', '2024-09-28', 2.0, '2024-11-01', form='10-K', fp='FY')]
    return {'facts': {
        'us-gaap': {
            'Revenues': {'units': {'USD': revenue}},
            'EarningsPerShareDiluted': {'units': {'USD/shares': eps}},
            'StockholdersEquity': {'units': {'USD': [fact(None, '2024-06-29', 500.0, '2024-08-01')]}},
        },
        'dei': {'EntityCommonStockSharesOutstanding': {'units': {'shares': [fact(None, '2024-07-20', 10.0, '2024-08-01')]}}},
    }}


def test_q4_is_derived_from_fiscal_year_minus_nine_months() -> None:
    rows = normalize_sec(company_facts())
    q4 = [row for row in rows if row['metric'] == 'revenue' and row['end'] == '2024-09-28' and row['period'] == 'Q']
    assert len(q4) == 1 and q4[0]['value'] == 117.0 and q4[0]['derived'] and q4[0]['filed'] == '2024-11-01'


def test_point_in_time_uses_only_filed_values_and_applies_restatements_from_their_filing_date() -> None:
    rows = normalize_sec(company_facts())
    index = pd.DatetimeIndex(['2024-05-02', '2024-05-03', '2024-08-02', '2024-11-02'], tz='UTC')
    quarter = point_in_time(rows, 'revenue', index, how='quarter')
    assert quarter.tolist() == [100.0, 101.0, 102.0, 117.0], 'Q2 is filed on 05-02 and usable from 05-03'
    ttm = point_in_time(rows, 'revenue', index, how='ttm')
    assert np.isnan(ttm.iloc[2]), 'only three quarters known in August'
    assert ttm.iloc[3] == 420.0, 'after the 10-K the fiscal year is the trailing year'
    restated = point_in_time(rows, 'revenue', pd.DatetimeIndex(['2024-10-01', '2024-11-02'], tz='UTC'), how='quarter')
    table = statement_table(rows, period='Q')
    assert table['metrics']['revenue'][table['ends'].index('2024-03-30')] == 95.0, "today's view shows the restatement"
    assert restated.tolist() == [102.0, 117.0]


def test_per_share_values_and_share_counts_are_rescaled_for_later_splits() -> None:
    rows = normalize_sec(company_facts())
    index = pd.DatetimeIndex(['2024-08-15', '2024-09-03'], tz='UTC')
    splits = [(date(2024, 9, 2), 4.0)]
    assert point_in_time(rows, 'eps_diluted', index, how='quarter', splits=splits).tolist() == [2.0, 0.5]
    assert point_in_time(rows, 'shares_outstanding', index, splits=splits).tolist() == [10.0, 40.0]
    assert point_in_time(rows, 'equity', index, splits=splits).tolist() == [500.0, 500.0], 'dollar amounts never change'


def test_ifrs_filers_and_other_currencies_are_read() -> None:
    facts = {'facts': {'ifrs-full': {'Revenue': {'units': {'EUR': [fact('2024-01-01', '2024-12-31', 3e10, '2025-03-01', form='20-F', fp='FY')]}}}}}
    rows = normalize_sec(facts)
    assert rows[0]['metric'] == 'revenue' and rows[0]['unit'] == 'EUR' and rows[0]['period'] == 'FY'


class FakeSec:
    def __init__(self) -> None:
        self.calls = 0

    def company(self, symbol: str) -> dict[str, Any]:
        if symbol.upper() not in ('ACME', 'ACM'):
            raise ValueError(f'{symbol} is not an SEC filer')
        return {'symbol': symbol.upper(), 'cik': 42, 'cik10': '0000000042', 'name': 'Acme Corp'}

    def company_facts(self, cik: int) -> dict[str, Any]:
        return company_facts()

    def submissions(self, cik: int, since: str | None = None) -> dict[str, Any]:
        filings = [
            {'form': '8-K', 'filingDate': '2024-07-31', 'acceptanceDateTime': '2024-07-31T20:30:00.000Z', 'items': '2.02,9.01', 'accessionNumber': '0001-24-1', 'primaryDocument': 'pr.htm', 'reportDate': '2024-07-31'},
            {'form': '10-Q', 'filingDate': '2024-08-01', 'acceptanceDateTime': '2024-08-01T10:00:00.000Z', 'items': '', 'accessionNumber': '0001-24-2', 'primaryDocument': 'q.htm', 'reportDate': '2024-06-29'},
            {'form': '8-K', 'filingDate': '2024-08-09', 'acceptanceDateTime': '2024-08-09T12:00:00.000Z', 'items': '5.02', 'accessionNumber': '0001-24-3', 'primaryDocument': 'o.htm', 'reportDate': '2024-08-08'},
            {'form': '4', 'filingDate': '2024-08-12', 'acceptanceDateTime': '2024-08-12T21:00:00.000Z', 'items': '', 'accessionNumber': '0001-24-4', 'primaryDocument': 'f4.xml', 'reportDate': ''},
        ]
        return {'profile': {'name': 'Acme Corp', 'sicDescription': 'Widgets'}, 'filings': filings}


class FakeHistory:
    def fetch(self, symbol: str, start: str, end: str, **_: Any) -> dict[str, Any]:
        days = pd.bdate_range('2024-06-03', '2024-11-29')
        rows = [dict(symbol=symbol, timestamp=f'{day.date()}T13:30:00+00:00', open=100.0, high=101.0, low=99.0, close=100.0 + i * 0.1, volume=10) for i, day in enumerate(days)]
        rows[45]['dividend'] = 0.5
        return {'rows': rows}


def test_timing_and_reaction_session_follow_the_new_york_close() -> None:
    after = datetime(2024, 8, 2, 20, 30, tzinfo=timezone.utc)  # Friday 16:30 New York
    assert timing(after) == 'after_close' and reaction_session(after) == date(2024, 8, 5)
    before = datetime(2024, 8, 2, 12, 0, tzinfo=timezone.utc)
    assert timing(before) == 'before_open' and reaction_session(before) == date(2024, 8, 2)


def test_filings_become_typed_events_with_links() -> None:
    events = filing_events(FakeSec().submissions(42)['filings'], symbol='ACME', cik=42)
    kinds = {event['type'] for event in events}
    assert kinds == {'earnings', 'quarterly_report', 'management_change', 'insider_trade'}, '9.01 exhibits are not events'
    earnings = next(event for event in events if event['type'] == 'earnings')
    assert earnings['session'] == '2024-08-01' and earnings['timing'] == 'after_close'
    assert earnings['url'] == 'https://www.sec.gov/Archives/edgar/data/42/0001241/pr.htm'


def test_events_service_merges_filings_prices_and_reported_eps() -> None:
    sec = FakeSec()
    service = EventsService(sec, fundamentals=FundamentalsService(sec, cache=None, yahoo=lambda _: []), history=FakeHistory(), alpha=None)
    result = service.events('ACME', '2024-07-01', '2024-10-31')
    types = [event['type'] for event in result['events']]
    assert 'insider_trade' not in types, 'insider trades only when asked for'
    assert {'earnings', 'dividend', 'management_change', 'quarterly_report'} <= set(types)
    earnings = next(event for event in result['events'] if event['type'] == 'earnings')
    assert earnings['fiscal_period_end'] == '2024-06-29' and earnings['eps_reported'] == 2.0 and earnings['revenue_reported'] == 102.0
    only = service.events('ACME', '2024-07-01', '2024-10-31', types=['insider_trade'])
    assert [event['type'] for event in only['events']] == ['insider_trade']
    with pytest.raises(ValueError, match='unknown event types'):
        service.events('ACME', '2024-07-01', '2024-10-31', types=['rumour'])


def test_price_events_report_dividends_as_paid() -> None:
    events = price_events(FakeHistory().fetch('ACME', '', '')['rows'], symbol='ACME')
    assert [(event['type'], event['dividend']) for event in events] == [('dividend', 0.5)]


def test_event_study_anchors_car_at_the_prior_close() -> None:
    index = pd.bdate_range('2024-01-01', periods=60, tz='UTC')
    close = pd.Series(100.0, index=index)
    close.iloc[30:] = 110.0  # +10% on session 30
    study = event_study(close, [index[30].date().isoformat(), index[2].date().isoformat()], window=(-3, 5))
    assert study['count'] == 1 and study['skipped'] == [index[2].date().isoformat()]
    zero = study['offsets'].index(0)
    assert study['mean_car'][zero - 1] == 0 and study['mean_car'][zero] == pytest.approx(0.1)
    assert study['day0_mean'] == pytest.approx(0.1) and study['post_drift'] == pytest.approx(0.0)
    market = close.copy()
    assert event_study(close, [index[30].date().isoformat()], benchmark=market, window=(-3, 5))['day0_mean'] == pytest.approx(0.0)


def test_fundamentals_fall_back_to_yahoo_outside_the_sec() -> None:
    yahoo_rows = [{'metric': 'revenue', 'start': '2024-04-01', 'end': '2024-06-30', 'period': 'Q', 'fy': 2024, 'fp': None, 'value': 5.0,
                   'unit': 'JPY', 'form': 'yahoo', 'filed': '2024-08-14', 'accession': None, 'concept': 'quarterlyTotalRevenue', 'derived': False, 'filed_estimated': True}]
    service = FundamentalsService(FakeSec(), cache=None, yahoo=lambda symbol: yahoo_rows)
    data = service.statements('7203.T')
    assert data['source'] == 'yahoo' and data['currency'] == 'JPY' and any('not an SEC filer' in note for note in data['notes'])
    assert service.statements('ACME', period='FY')['source'] == 'sec'


def test_daily_fundamentals_compute_split_safe_ratios() -> None:
    sec = FakeSec()
    rows = FakeHistory().fetch('ACME', '', '')['rows']
    index = pd.DatetimeIndex([pd.Timestamp(row['timestamp'][:10], tz='UTC') for row in rows])
    frame = FundamentalsService(sec, cache=None, yahoo=lambda _: []).daily('ACME', index, price_rows=rows)
    assert frame.attrs['source'] == 'sec'
    assert np.isnan(frame.loc['2024-11-01', 'pe_ttm']) and not np.isnan(frame.loc['2024-11-04', 'pe_ttm']), '10-K filed 11-01, usable next session'
    last = frame.iloc[-1]
    assert last['market_cap'] == pytest.approx(last['close_as_traded'] * 10.0)
    assert last['pe_ttm'] == pytest.approx(last['close_as_traded'] / 8.0)
    assert last['ps_ttm'] == pytest.approx(last['market_cap'] / 420.0)
    assert np.isnan(frame.loc['2024-07-01', 'pe_ttm']), 'no trailing year known yet'


def test_yahoo_timeseries_rows_estimate_filing_dates() -> None:
    payload = {'timeseries': {'result': [
        {'meta': {'type': ['quarterlyTotalRevenue']}, 'quarterlyTotalRevenue': [{'asOfDate': '2025-06-30', 'currencyCode': 'JPY', 'reportedValue': {'raw': 7.0}}]},
        {'meta': {'type': ['annualCapitalExpenditure']}, 'annualCapitalExpenditure': [{'asOfDate': '2025-03-31', 'currencyCode': 'JPY', 'reportedValue': {'raw': -3.0}}]},
    ]}}
    rows = fetch_timeseries('7203.T', opener=lambda request, timeout: io.BytesIO(json.dumps(payload).encode()))
    revenue, capex = sorted(rows, key=lambda row: row['metric'], reverse=True)
    assert revenue['filed'] == '2025-08-14' and revenue['filed_estimated'] and revenue['unit'] == 'JPY'
    assert capex['value'] == 3.0 and capex['period'] == 'FY' and capex['filed'] == '2025-06-14'


def test_sec_requires_a_declared_contact(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv('QUANTERM_SEC_USER_AGENT', raising=False)
    with pytest.raises(SecConfigError, match='SEC EDGAR requires a contact'):
        user_agent()
    monkeypatch.setenv('QUANTERM_SEC_USER_AGENT', 'Jane Doe jane@example.com')
    seen = {}

    class Response(io.BytesIO):
        headers: dict = {}

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

    def opener(request, timeout):
        seen['agent'] = request.get_header('User-agent')
        return Response(json.dumps({'0': {'cik_str': 42, 'ticker': 'BRK-B', 'title': 'Berkshire'}}).encode())

    client = SecClient(cache=None, opener=opener, min_interval=0)
    assert client.company('brk.b')['cik10'] == '0000000042' and seen['agent'] == 'Jane Doe jane@example.com'
    with pytest.raises(ValueError, match='not an SEC filer'):
        client.company('7203.T')


@pytest.fixture
def client(tmp_path, monkeypatch):
    from quanterm.storage import ResearchStore
    from services.api import create_app
    sec = FakeSec()
    fundamentals = FundamentalsService(sec, cache=None, yahoo=lambda _: [])
    events = EventsService(sec, fundamentals=fundamentals, history=FakeHistory(), alpha=None)
    app = create_app(store=ResearchStore(str(tmp_path / 'api.sqlite3')), fundamentals=fundamentals, events=events)
    return app.test_client()


def test_api_serves_statements_events_and_studies(client) -> None:
    statements = client.get('/v1/fundamentals/ACME?period=Q').get_json()
    assert statements['source'] == 'sec' and statements['metrics']['revenue'][0] == 117.0
    events = client.get('/v1/events/ACME?start=2024-07-01&end=2024-10-31&types=earnings').get_json()
    assert [event['type'] for event in events['events']] == ['earnings']
    assert client.get('/v1/fundamentals/NOPE').status_code == 400
    assert client.get('/v1/events/ACME?start=2024-07-01&end=2024-10-31&types=rumour').status_code == 400
    catalog = client.get('/v1/fundamentals/catalog').get_json()
    assert 'pe_ttm' in [ratio['key'] for ratio in catalog['ratios']] and 'earnings' in catalog['event_types']
