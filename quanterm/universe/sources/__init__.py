"""SEC sources for the universe.

- ``listings``: exchange-listed companies and fund share classes
- ``ownership``: Forms 3/4/5 (directors, officers, 10% owners)
- ``holdings``: 13F manager holdings and N-PORT fund holdings
- ``annual``: 10-K major customers (XBRL), subsidiaries (Exhibit 21) and supplier/competitor/partner sentences
- ``text_rules``: organisation matching and relationship rules for those sentences
- ``proxy``: DEF 14A directors, committees, tenure and CEO pay
- ``changes``: 8-K Item 5.02 appointments and departures

All are free EDGAR documents (``QUANTERM_SEC_USER_AGENT`` is required). Filings never change once
published, so what is parsed from them is cached by accession number.
"""
from .annual import annual_report, parse_concentration, parse_exhibit21
from .changes import leadership_changes, parse_502
from .holdings import FUNDS, MANAGERS, SERIES_FEED, latest_13f, latest_nport, parse_13f, parse_nport
from .listings import EXCHANGE_URL, FUNDS_URL, fund_classes, listed_companies
from .ownership import OWNERSHIP_FORMS, insider_filings, insider_roles, parse_ownership
from .proxy import latest_proxy, parse_directors, parse_pay
from .text_rules import KNOWN_ORGS, OrgMatcher, extract
