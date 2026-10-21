"""The universe: every company, person, asset manager, fund and instrument QuanTerm knows about, under one id.

Universe ids (uids) are the common relationship id that every dataset joins on:

- ``cik:<n>``: any SEC filer. Companies, insiders (directors, officers, 10% owners), asset managers
  (13F filers) and fund trusts all get CIKs from the SEC, so Berkshire Hathaway is one node whether it
  appears as a stock issuer, a 13F manager or a 10% owner in a Form 4.
- ``series:S…``: a fund portfolio (one series of a trust), e.g. the Vanguard 500 Index Fund.
- ``ticker:<SYM>``: a tradable instrument (a share class, ETF, mutual fund class, index, crypto pair),
  linked to its issuer or fund with ``ISSUED_BY`` / ``SHARE_CLASS_OF``.
- ``lei:<LEI>``: a legal entity known only by its LEI (no SEC filings).
- ``industry:…``, ``sector:…``, ``article:…``, ``event:…``, ``book:…``, ``strategy:…``: derived nodes.

Every other identifier a dataset uses (ticker, CIK, CUSIP, ISIN, LEI, fund series and class ids,
former names) is stored as an alias that resolves to the uid (see ``ids.alias_keys``).
"""
