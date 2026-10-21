"""Transactions and balance-sheet ingestion: statements, transaction exports, P&L reports and holdings in, accounting data out.

Everything here is deterministic: column detection by header vocabulary, statement parsing, rule-based
categorisation the user can edit, and inference from those facts. No language model or external
service ever sees the files. Raw files are parsed in memory and discarded; only the normalised
transactions, holdings and a file fingerprint (for duplicate detection) are stored.

- ``readers``: CSV, Excel and OFX/QFX files → tables or parsed statements
- ``normalize``: dates, amounts and sign conventions
- ``detect``: what a table is (transactions, holdings, P&L) and which column holds what
- ``categorize``: merchant and keyword rules, user rules first
- ``infer``: balance-sheet proposals (accounts, balances, holdings, monthly income and expenses)
- ``store``: the ledger database owned by the ledger microservice (``services/ledger``)
"""
