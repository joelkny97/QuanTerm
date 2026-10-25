"""Corporate events feed: earnings releases, material 8-K events, periodic filings, dividends and splits.

Every event carries the exact time it became public (SEC acceptance time, UTC)
and the first trading session whose price could react to it: an event after the
16:00 New York close affects the next weekday. Exchange holidays are not modeled,
so a reaction session can fall on a holiday; event studies roll forward to the
next available bar.
"""
from __future__ import annotations

import os
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional, Sequence
from zoneinfo import ZoneInfo

from quanterm.fundamentals.sec import SecClient, SecConfigError, SecUnavailable, archive_url

from .study import event_study

__all__ = ['EVENT_TYPES', 'EventsService', 'event_study', 'SecConfigError', 'SecUnavailable']

NEW_YORK = ZoneInfo('America/New_York')
# 8-K item → (event type, label). Item 2.02 is the earnings release.
ITEMS = {
    '1.01': ('material_agreement', 'Entered a material agreement'),
    '1.02': ('material_agreement', 'Terminated a material agreement'),
    '1.03': ('bankruptcy', 'Bankruptcy or receivership'),
    '1.05': ('cybersecurity', 'Material cybersecurity incident'),
    '2.01': ('acquisition', 'Completed an acquisition or disposition'),
    '2.02': ('earnings', 'Results of operations (earnings release)'),
    '2.03': ('financing', 'New direct financial obligation'),
    '2.04': ('financing', 'Triggering event on an obligation'),
    '2.05': ('restructuring', 'Exit or restructuring costs'),
    '2.06': ('impairment', 'Material impairment'),
    '3.01': ('listing', 'Delisting or listing-rule notice'),
    '3.02': ('equity_issuance', 'Unregistered sale of equity'),
    '3.03': ('shareholder_rights', 'Change to shareholder rights'),
    '4.01': ('auditor_change', 'Change of auditor'),
    '4.02': ('restatement', 'Prior financials can no longer be relied on'),
    '5.01': ('control_change', 'Change in control'),
    '5.02': ('management_change', 'Director or officer change'),
    '5.03': ('governance', 'Charter or bylaw amendment'),
    '5.07': ('shareholder_vote', 'Shareholder vote results'),
    '7.01': ('disclosure', 'Regulation FD disclosure'),
    '8.01': ('other', 'Other material event'),
}
FORMS = {
    '10-K': ('annual_report', 'Annual report'), '10-K/A': ('annual_report', 'Annual report (amended)'),
    '10-Q': ('quarterly_report', 'Quarterly report'), '10-Q/A': ('quarterly_report', 'Quarterly report (amended)'),
    '20-F': ('annual_report', 'Annual report (foreign issuer)'), '40-F': ('annual_report', 'Annual report (Canadian issuer)'),
    '6-K': ('foreign_report', 'Foreign issuer report'),
    'DEF 14A': ('proxy', 'Proxy statement'), 'S-1': ('offering', 'Registration statement'), 'S-3': ('offering', 'Shelf registration'),
    '424B2': ('offering', 'Prospectus'), '424B5': ('offering', 'Prospectus'), 'SC 13D': ('ownership', 'Activist stake (13D)'),
    'SC 13G': ('ownership', 'Passive stake (13G)'), '4': ('insider_trade', 'Insider transaction (Form 4)'),
    # Form 25 removes one class of securities (often maturing notes), not necessarily the stock.
    '25-NSE': ('listing', 'Security removed from listing (Form 25)'), '15-12B': ('listing', 'Deregistration of a security class'),
}
EVENT_TYPES = sorted({kind for kind, _ in ITEMS.values()} | {kind for kind, _ in FORMS.values()} | {'dividend', 'split'})
# Insider trades are numerous; they are included only when asked for.
DEFAULT_EXCLUDED = {'insider_trade'}


def timing(moment: datetime) -> str:
    local = moment.astimezone(NEW_YORK).time()
    if local < time(9, 30):
        return 'before_open'
    if local < time(16, 0):
        return 'market_hours'
    return 'after_close'


def reaction_session(moment: datetime) -> date:
    """First session whose close reflects the event (weekdays; holidays not modeled)."""
    local = moment.astimezone(NEW_YORK)
    day = local.date() + timedelta(days=1 if local.time() >= time(16, 0) else 0)
    while day.weekday() >= 5:
        day += timedelta(days=1)
    return day


def _accepted(filing: Dict[str, Any]) -> datetime:
    stamp = filing.get('acceptanceDateTime')
    if stamp:
        return datetime.fromisoformat(stamp.replace('Z', '+00:00'))
    # Older filings without a time: treat as after the close of the filing date (conservative).
    return datetime.combine(date.fromisoformat(filing['filingDate']), time(16, 30), NEW_YORK).astimezone(timezone.utc)


def filing_events(filings: Iterable[Dict[str, Any]], *, symbol: str, cik: int) -> List[Dict[str, Any]]:
    out = []
    for filing in filings:
        form = filing.get('form', '')
        moment = _accepted(filing)
        base = {'symbol': symbol, 'timestamp': moment.isoformat(), 'filed': filing.get('filingDate'), 'timing': timing(moment),
                'session': reaction_session(moment).isoformat(), 'form': form, 'accession': filing.get('accessionNumber'),
                'report_date': filing.get('reportDate') or None, 'source': 'sec',
                'url': archive_url(cik, filing['accessionNumber'], filing.get('primaryDocument') or '') if filing.get('accessionNumber') else None}
        if form in ('8-K', '8-K/A'):
            items = [item.strip() for item in (filing.get('items') or '').split(',') if item.strip()]
            for item in items:
                if item in ITEMS:
                    kind, label = ITEMS[item]
                    out.append({**base, 'type': kind, 'label': label + (' (amended)' if form.endswith('/A') else ''), 'items': items})
        elif form in FORMS:
            kind, label = FORMS[form]
            out.append({**base, 'type': kind, 'label': label, 'items': []})
    return out


def price_events(rows: Iterable[Dict[str, Any]], *, symbol: str) -> List[Dict[str, Any]]:
    """Dividends and splits from a price dataset (ex-dates; amounts as paid)."""
    from quanterm.feeds.adjustments import adjust, extract_actions
    out = []
    for action in extract_actions(adjust(list(rows), 'raw')):
        stamp = datetime.combine(action.session, time(9, 30), NEW_YORK).astimezone(timezone.utc).isoformat()
        common = {'symbol': symbol, 'timestamp': stamp, 'filed': None, 'timing': 'before_open', 'session': action.session.isoformat(),
                  'form': None, 'accession': None, 'report_date': None, 'source': 'prices', 'url': None, 'items': []}
        if action.split_ratio != 1.0:
            out.append({**common, 'type': 'split', 'label': f'{action.split_ratio:g}-for-1 split', 'split_ratio': action.split_ratio})
        if action.dividend:
            out.append({**common, 'type': 'dividend', 'label': f'Dividend {action.dividend:.4f} per share (ex-date)', 'dividend': action.dividend})
    return out


class EventsService:
    def __init__(self, sec: Optional[SecClient] = None, *, fundamentals: Any = None, history: Any = None, alpha: Any = 'env') -> None:
        self.sec = sec or SecClient()
        self._fundamentals, self._history = fundamentals, history
        self.alpha = _alpha_earnings if alpha == 'env' else alpha

    @property
    def fundamentals(self) -> Any:
        if self._fundamentals is None:
            from quanterm.fundamentals import FundamentalsService
            self._fundamentals = FundamentalsService(self.sec)
        return self._fundamentals

    @property
    def history(self) -> Any:
        if self._history is None:
            from quanterm.feeds.history import HistoryService
            self._history = HistoryService()
        return self._history

    def events(self, symbol: str, start: str, end: str, *, types: Optional[Sequence[str]] = None, include_prices: bool = True) -> Dict[str, Any]:
        """Events with ``start <= session <= end``, newest first, plus the company profile."""
        first, last = date.fromisoformat(start), date.fromisoformat(end)
        if first > last:
            raise ValueError('start must be on or before end')
        wanted = set(types) if types else set(EVENT_TYPES) - DEFAULT_EXCLUDED
        unknown = wanted - set(EVENT_TYPES)
        if unknown:
            raise ValueError(f'unknown event types: {", ".join(sorted(unknown))}')
        company = self.sec.company(symbol)
        submissions = self.sec.submissions(company['cik'], since=start)
        found = [event for event in filing_events(submissions['filings'], symbol=company['symbol'], cik=company['cik']) if event['type'] in wanted]
        notes = ['times are SEC acceptance times; the reaction session is the first session after the event (holidays not modeled)']
        if include_prices and wanted & {'dividend', 'split'}:
            try:
                prices = self.history.fetch(company['symbol'], start, end)
                found.extend(event for event in price_events(prices['rows'], symbol=company['symbol']) if event['type'] in wanted)
            except Exception as exc:  # price history is optional enrichment
                notes.append(f'dividends and splits unavailable: {exc}')
        if 'earnings' in wanted:
            notes.extend(self._enrich_earnings(company['symbol'], [event for event in found if event['type'] == 'earnings']))
        found = [event for event in found if first <= date.fromisoformat(event['session']) <= last]
        found.sort(key=lambda event: (event['timestamp'], event['type']), reverse=True)
        return {'symbol': company['symbol'], 'name': company['name'], 'cik': company['cik'], 'profile': submissions['profile'],
                'start': start, 'end': end, 'types': sorted(wanted), 'events': found, 'count': len(found),
                'upcoming': self._upcoming(company['symbol']), 'notes': notes}

    def _enrich_earnings(self, symbol: str, releases: List[Dict[str, Any]]) -> List[str]:
        """Attach the reported quarter and EPS (SEC) and, with an Alpha Vantage key, the estimate and surprise."""
        notes = []
        try:
            rows = self.fundamentals.facts(symbol, 'sec')['rows']
        except Exception as exc:
            rows = []
            notes.append(f'reported EPS unavailable: {exc}')
        quarters = sorted({(row['end'], row['start']) for row in rows if row['metric'] == 'eps_diluted' and row['period'] == 'Q'}, reverse=True)
        for event in releases:
            released = event['session']
            # The quarter being reported ended within ~100 days before the release.
            match = next(((end, begin) for end, begin in quarters if end < released and (date.fromisoformat(released) - date.fromisoformat(end)).days <= 100), None)
            if not match:
                continue
            versions = [row for row in rows if row['metric'] == 'eps_diluted' and row['end'] == match[0] and row['start'] == match[1]]
            first = min(versions, key=lambda row: row['filed'])
            revenue = [row for row in rows if row['metric'] == 'revenue' and row['end'] == match[0] and row['period'] == 'Q']
            event.update(fiscal_period_end=match[0], eps_reported=first['value'], eps_derived=bool(first.get('derived')),
                         revenue_reported=min(revenue, key=lambda row: row['filed'])['value'] if revenue else None)
        estimates = self.alpha(symbol) if self.alpha else None
        if estimates:
            for event in releases:
                released = date.fromisoformat(event['session'])
                best = min(estimates, key=lambda item: abs((date.fromisoformat(item['reportedDate']) - released).days), default=None)
                if best and abs((date.fromisoformat(best['reportedDate']) - released).days) <= 3:
                    event.update(eps_estimate=_float(best.get('estimatedEPS')), eps_actual=_float(best.get('reportedEPS')),
                                 surprise=_float(best.get('surprise')), surprise_pct=_float(best.get('surprisePercentage')))
            notes.append('EPS estimates and surprises from Alpha Vantage (consensus as published by the provider)')
        elif self.alpha:
            notes.append('add an Alpha Vantage key in Settings → Data sources for EPS estimates and surprises')
        return notes

    def _upcoming(self, symbol: str) -> Optional[Dict[str, Any]]:
        from quanterm.datasources.settings import credential
        if not self.alpha or not credential('ALPHAVANTAGE_API_KEY'):
            return None
        try:
            return _alpha_calendar(symbol)
        except Exception:
            return None


def _float(value: Any) -> Optional[float]:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _alpha_key() -> str:
    from quanterm.datasources.settings import credential
    return credential('ALPHAVANTAGE_API_KEY') or ''


def _alpha_earnings(symbol: str) -> Optional[List[Dict[str, Any]]]:
    """Alpha Vantage EARNINGS (quarterly reported vs estimated EPS), cached for a day; None without a key."""
    from quanterm.datasources.settings import credential
    key = credential('ALPHAVANTAGE_API_KEY')
    if not key:
        return None
    from quanterm.feeds.doccache import document_cache_from_env
    cache = document_cache_from_env()
    cached = cache.get(f'alpha-earnings:{symbol}', 86400) if cache else None
    if cached is not None:
        return cached
    import json
    import urllib.parse
    import urllib.request
    url = 'https://www.alphavantage.co/query?' + urllib.parse.urlencode({'function': 'EARNINGS', 'symbol': symbol, 'apikey': key})
    try:
        with urllib.request.urlopen(url, timeout=15) as response:
            payload = json.load(response)
    except Exception:
        return None
    quarters = payload.get('quarterlyEarnings')
    if not isinstance(quarters, list):
        return None  # rate limit or unknown symbol
    if cache:
        cache.put(f'alpha-earnings:{symbol}', quarters)
    return quarters


def _alpha_calendar(symbol: str) -> Optional[Dict[str, Any]]:
    import csv
    import io
    import urllib.parse
    import urllib.request
    url = 'https://www.alphavantage.co/query?' + urllib.parse.urlencode({'function': 'EARNINGS_CALENDAR', 'symbol': symbol, 'horizon': '3month', 'apikey': _alpha_key()})
    with urllib.request.urlopen(url, timeout=15) as response:
        rows = list(csv.DictReader(io.StringIO(response.read().decode())))
    if not rows or 'reportDate' not in rows[0]:
        return None
    row = rows[0]
    return {'date': row['reportDate'], 'fiscal_period_end': row.get('fiscalDateEnding'), 'eps_estimate': _float(row.get('estimate')), 'timing': row.get('timeOfTheDay') or None}
