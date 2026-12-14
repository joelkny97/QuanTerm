"""Transactions and balance-sheet ingestion: statements, transaction exports, P&L reports and holdings in, accounting data out.

The default path is deterministic: column detection by header vocabulary, statement parsing, rule-based
categorisation the user can edit, and inference from those facts. Raw files are parsed in memory and
discarded; only the normalised transactions, holdings and a file fingerprint (for duplicate detection)
are stored. One opt-in exception: when the rules recognise no transactions in a PDF, a language model
can read its text (``interpret``), off unless the ledger service enables it; its output is conformed
back through the deterministic normalisers and is only ever a proposal.

- ``readers``: CSV, Excel, PDF and OFX/QFX files → tables or parsed statements
- ``interpret``: optional last-resort PDF reader — a language model's transactions, conformed and proposed
- ``normalize``: dates, amounts and sign conventions
- ``detect``: what a table is (transactions, holdings, P&L) and which column holds what
- ``categorize``: merchant and keyword rules, user rules first
- ``infer``: balance-sheet proposals (accounts, balances, holdings, monthly income and expenses)
- ``store``: the ledger database owned by the ledger microservice (``services/ledger``)
"""
