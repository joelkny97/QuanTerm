"""Rule-based transaction categories. User rules come first, then the bank's own category, then built-in merchant and keyword rules.

Each category says how it counts: income, expense or transfer (moving money between your own accounts,
paying a card, investing). Transfers are left out of income and spending so they are not counted twice.
"""
from __future__ import annotations

import re
from decimal import Decimal
from typing import Any, Dict, Iterable, List, Optional, Tuple

# key: (label, flow)
CATEGORIES: Dict[str, Tuple[str, str]] = {
    'salary': ('Salary & wages', 'income'), 'interest_income': ('Interest & dividends', 'income'), 'refund': ('Refunds & reimbursements', 'income'),
    'other_income': ('Other income', 'income'), 'housing': ('Rent & mortgage', 'expense'), 'utilities': ('Utilities & phone', 'expense'),
    'groceries': ('Groceries', 'expense'), 'dining': ('Restaurants & coffee', 'expense'), 'transport': ('Transport & fuel', 'expense'),
    'auto_loan': ('Auto loan payment', 'expense'), 'student_loan': ('Student loan payment', 'expense'), 'shopping': ('Shopping', 'expense'),
    'subscriptions': ('Subscriptions', 'expense'), 'insurance': ('Insurance', 'expense'), 'healthcare': ('Health & medical', 'expense'),
    'travel': ('Travel', 'expense'), 'entertainment': ('Entertainment', 'expense'), 'education': ('Education & childcare', 'expense'),
    'fees': ('Fees & interest charges', 'expense'), 'taxes': ('Taxes', 'expense'), 'giving': ('Gifts & donations', 'expense'),
    'personal_care': ('Personal care & fitness', 'expense'), 'other_expense': ('Other spending', 'expense'),
    'card_payment': ('Credit card payment', 'transfer'), 'transfer': ('Transfer between accounts', 'transfer'), 'investment': ('Investing & savings', 'transfer'),
    'cash_withdrawal': ('Cash withdrawal', 'expense'),
}

# Ordered: the first match wins. Patterns are matched on the upper-cased description and memo.
RULES: List[Tuple[str, str]] = [
    (r'\b(AUTOPAY|AUTO PAY|ONLINE PAYMENT|PAYMENT THANK YOU|CRD AUTOPAY|CARD PAYMENT|EPAY|PAYMENT - THANK|CREDIT CARD PMT|CC PAYMENT|APPLECARD GSBANK PAYMENT)\b', 'card_payment'),
    (r'\b(PAYROLL|DIRECT DEP|DIR DEP|SALARY|PAYCHECK|ADP|GUSTO|WAGES|DES:PAYROLL)\b', 'salary'),
    (r'\b(INTEREST PAYMENT|INTEREST PAID|INTEREST EARNED|DIVIDEND|INT EARNED)\b', 'interest_income'),
    (r'\b(VANGUARD|FIDELITY|SCHWAB|ROBINHOOD|E\*?TRADE|BETTERMENT|WEALTHFRONT|ACORNS|COINBASE|TREASURYDIRECT|BROKERAGE)\b', 'investment'),
    (r'\b(TRANSFER|XFER|ZELLE TO SELF|ONLINE TRANSFER|TFR|INTERNAL TRANSFER)\b', 'transfer'),
    (r'\b(MORTGAGE|ROCKET MORTGAGE|MR\.? COOPER|LOANCARE|RENT|APARTMENTS|PROPERTY MGMT|HOA)\b', 'housing'),
    (r'\b(AUTO LOAN|TOYOTA FINANCIAL|HONDA FINANCIAL|ALLY AUTO|CARMAX AUTO|GM FINANCIAL|FORD CREDIT|TESLA FINANCE)\b', 'auto_loan'),
    (r'\b(NAVIENT|NELNET|SALLIE MAE|MOHELA|AIDVANTAGE|STUDENT LOAN|DEPT EDUCATION|FEDLOAN|EDFINANCIAL)\b', 'student_loan'),
    (r'\b(IRS|TREAS TAX|STATE TAX|FRANCHISE TAX|TAX PAYMENT|DMV)\b', 'taxes'),
    (r'\b(WHOLE FOODS|TRADER JOE|SAFEWAY|KROGER|PUBLIX|ALDI|WEGMANS|COSTCO|SPROUTS|H-E-B|HEB|INSTACART|GROCERY|SUPERMARKET|FOOD LION|STOP & SHOP)\b', 'groceries'),
    (r'\b(STARBUCKS|DUNKIN|MCDONALD|CHIPOTLE|DOORDASH|GRUBHUB|UBER EATS|UBEREATS|RESTAURANT|CAFE|COFFEE|PIZZA|SWEETGREEN|PANERA|TACO BELL|SUBWAY)\b', 'dining'),
    (r'\b(UBER|LYFT|SHELL|CHEVRON|EXXON|MOBIL|BP|SUNOCO|GAS STATION|PARKING|TOLL|E-?ZPASS|METRO|MTA|TRANSIT|AMTRAK)\b', 'transport'),
    (r'\b(NETFLIX|SPOTIFY|HULU|DISNEY\+|DISNEY PLUS|HBO|MAX\.COM|APPLE\.COM/BILL|YOUTUBE PREMIUM|AUDIBLE|PATREON|ADOBE|MICROSOFT 365|DROPBOX|ICLOUD)\b', 'subscriptions'),
    (r'\b(COMCAST|XFINITY|VERIZON|AT&T|T-MOBILE|SPECTRUM|PG&E|CON ED|CONED|DUKE ENERGY|ELECTRIC|WATER|SEWER|NATIONAL GRID|UTILITY)\b', 'utilities'),
    (r'\b(GEICO|STATE FARM|PROGRESSIVE|ALLSTATE|LIBERTY MUTUAL|INSURANCE|METLIFE|PRUDENTIAL)\b', 'insurance'),
    (r'\b(CVS|WALGREENS|PHARMACY|HOSPITAL|MEDICAL|DENTAL|DOCTOR|CLINIC|KAISER|LABCORP|QUEST DIAG)\b', 'healthcare'),
    (r'\b(DELTA|UNITED AIR|AMERICAN AIR|SOUTHWEST|JETBLUE|AIRBNB|MARRIOTT|HILTON|HYATT|EXPEDIA|BOOKING\.COM|HOTEL)\b', 'travel'),
    (r'\b(AMC|CINEMA|TICKETMASTER|STEAM|PLAYSTATION|XBOX|NINTENDO|CONCERT)\b', 'entertainment'),
    (r'\b(TUITION|UNIVERSITY|COLLEGE|SCHOOL|DAYCARE|CHILDCARE|COURSERA|UDEMY)\b', 'education'),
    (r'\b(GYM|PLANET FITNESS|EQUINOX|PELOTON|SALON|BARBER|SPA)\b', 'personal_care'),
    (r'\b(DONATION|CHARITY|GOFUNDME|RED CROSS|UNICEF)\b', 'giving'),
    (r'\b(ATM|CASH WITHDRAWAL|WITHDRAWAL CASH)\b', 'cash_withdrawal'),
    (r'\b(FEE|SERVICE CHARGE|OVERDRAFT|LATE FEE|INTEREST CHARGE|FINANCE CHARGE|ANNUAL FEE)\b', 'fees'),
    (r'\b(AMAZON|AMZN|TARGET|WALMART|BEST BUY|EBAY|ETSY|HOME DEPOT|LOWE|IKEA|APPLE STORE|NORDSTROM|MACY)\b', 'shopping'),
    (r'\b(REFUND|RETURN|REVERSAL|CASHBACK|CASH BACK|REIMBURSE)\b', 'refund'),
]
BANK_CATEGORIES = [  # the bank's own category text → ours
    (r'payroll|paycheck|salary|income', 'salary'), (r'interest|dividend', 'interest_income'), (r'grocer', 'groceries'),
    (r'restaurant|dining|food & drink|food and drink|coffee', 'dining'), (r'gas|fuel|automotive|transport|travel/ ?transport|rideshare', 'transport'),
    (r'travel|airline|hotel|lodging', 'travel'), (r'shopping|merchandise|retail', 'shopping'), (r'entertainment', 'entertainment'),
    (r'health|medical|pharmacy', 'healthcare'), (r'bills|utilities|phone', 'utilities'), (r'insurance', 'insurance'), (r'education', 'education'),
    (r'fees|adjustment', 'fees'), (r'personal', 'personal_care'), (r'gift|donation|charity', 'giving'), (r'payment', 'card_payment'),
    (r'transfer', 'transfer'), (r'home|rent|mortgage', 'housing'), (r'subscription|streaming', 'subscriptions'), (r'tax', 'taxes'),
]


def flow(category: str) -> str:
    return CATEGORIES.get(category, ('', 'expense'))[1]


def categorize(description: str, amount: Decimal, *, memo: Optional[str] = None, bank_category: Optional[str] = None,
               user_rules: Iterable[Dict[str, Any]] = ()) -> Tuple[str, str]:
    """(category, source) where source is 'rule' (yours), 'bank', 'builtin' or 'default'."""
    text = f'{description} {memo or ""}'.upper()
    for rule in user_rules:
        if rule['pattern'].upper() in text:
            return rule['category'], 'rule'
    if bank_category:
        for pattern, category in BANK_CATEGORIES:
            if re.search(pattern, bank_category, re.I):
                if flow(category) == 'income' and amount < 0:
                    break  # a bank 'income' label on money going out is not income
                return category, 'bank'
    for pattern, category in RULES:
        if re.search(pattern, text):
            if flow(category) == 'income' and amount < 0 or category == 'refund' and amount < 0:
                continue
            if flow(category) == 'expense' and amount > 0:
                return 'refund', 'builtin'  # money back from a shop, a fee reversal: not spending
            return category, 'builtin'
    return ('other_income' if amount > 0 else 'other_expense'), 'default'


def catalog() -> List[Dict[str, str]]:
    return [{'key': key, 'label': label, 'flow': kind} for key, (label, kind) in CATEGORIES.items()]
