"""Sorting transactions into categories: the six rules under "Categories" in ABOUT.md.

Each case is a full import with the bank's real code list, so these tests also cover
reading that list and storing the result.
"""

import sqlite3
from contextlib import closing

import pytest

from helpers import CARD, make_db, statement, stored

from core.categoriser import categorise
from core.loader import build_code_cache

RULES = [
    # (code, description, amount, category)
    # 1. Cash withdrawal codes, whatever the description says
    ("AWL", "ATM CASH WITHDRAWAL", -200, "Cash Withdrawals"),
    ("WDL", "WITHDRAWAL AT STARBUCKS", -50, "Cash Withdrawals"),
    ("ATM", "SHELL TAMPINES", -20, "Cash Withdrawals"),
    # 2. Codes used in both directions follow the sign, before any merchant name
    ("ICT", "PAYNOW TO ALEX TAN", -20, "PayNow & FAST"),
    ("ICT", "PAYNOW FROM ALEX TAN", 20, "Income"),
    ("ICT", "SPOTIFY FAMILY SHARE", -5, "PayNow & FAST"),
    ("ICT", "SPOTIFY FAMILY SHARE", 5, "Income"),
    ("IBG", "ACME PTE LTD", 3500, "Income"),
    ("IBG", "ACME PTE LTD", -35, "PayNow & FAST"),
    # 3. Codes that decide alone, before any merchant name
    ("AIA", "POLICY 123", -100, "Insurance"),
    ("AIA", "SPOTIFY", -100, "Insurance"),
    ("INT", "INTEREST CREDIT", 1.2, "Income"),
    ("ITR", "TOP-UP TO PAYLAH! : 91234567", -50, "Transfers"),
    # 4. A known merchant, before the general code
    ("POS", "SPOTIFY P1D2E3F4", -9.99, "Subscriptions"),
    ("MST", "Spotify", -9.99, "Subscriptions"),
    ("", "SPOTIFY", -9.99, "Subscriptions"),
    # 5. A general code is the fallback
    ("POS", "QWERTY STORE", -10, "Shopping"),
    ("NETS", "QWERTY STORE", -10, "Shopping"),
    ("MST", "QWERTY STORE", -10, "Shopping"),
    # 6. Anything else
    ("", "QWERTY STORE", -10, "Uncategorised"),
    ("NOSUCHCODE", "QWERTY STORE", -10, "Uncategorised"),
]


@pytest.fixture
def category_of(tmp_path):
    """Import one transaction and return the category the dashboard shows for it."""

    def _category_of(code, description, amount):
        money = f"{-amount}," if amount < 0 else f",{amount}"
        db = make_db(tmp_path / "one.db", statement(f"05/01/2025,{description},{money},{code}"))
        return stored(db)["category"].item()

    return _category_of


@pytest.mark.parametrize("code, description, amount, expected", RULES)
def test_first_rule_that_applies_decides(category_of, code, description, amount, expected):
    assert category_of(code, description, amount) == expected


@pytest.fixture(scope="module")
def bank_codes(tmp_path_factory):
    db = make_db(tmp_path_factory.mktemp("codes") / "codes.db", statement("05/01/2025,SHOP,1.00,,POS"))
    with closing(sqlite3.connect(db)) as conn:
        return build_code_cache(conn)


@pytest.mark.parametrize("code, description, amount, expected", RULES)
def test_the_category_stored_with_the_merchant_follows_the_same_rules(
    bank_codes, code, description, amount, expected
):
    # The dashboard works out two-way codes again when it loads, which can hide a mistake here.
    assert categorise(code or None, description, amount, bank_codes) == expected


@pytest.mark.parametrize("code", ["ICT", "IBG", "GR", "GRP", "GRS", "GRC", "GRB", "DCR", "DCRT", "PAY"])
def test_every_two_way_code_depends_on_the_sign(bank_codes, code):
    assert categorise(code, "ACME PTE LTD", 10.0, bank_codes) == "Income"
    assert categorise(code, "ACME PTE LTD", -10.0, bank_codes) == "PayNow & FAST"


@pytest.mark.parametrize("code", ["AWL", "WDL", "ATM", "NWL", "C-WDL"])
def test_every_cash_code_is_a_cash_withdrawal(bank_codes, code):
    assert categorise(code, "STARBUCKS", -10.0, bank_codes) == "Cash Withdrawals"


@pytest.mark.parametrize(
    "description, expected",
    [
        ("STARBUCKS", "Food & Drink"),
        ("FP*FOOD PANDA SINGAPORE", "Food & Drink"),
        ("NTUC FAIRPRICE", "Food & Drink"),
        ("NETFLIX.COM", "Subscriptions"),
        ("GOOGLE*YOUTUBEPREMIUM G.", "Subscriptions"),
        ("COMFORT DELGRO TAXI", "Transport"),
        ("GRAB* GPC-000000000000", "Transport"),
        ("WATSONS SINGAPORE", "Health & Wellness"),
        ("SINGTEL", "Utilities"),
        ("SHOPEE", "Shopping"),
        ("GOLDEN VILLAGE", "Entertainment"),
        ("COURSERA", "Education"),
        ("INTERACTIVE BROKERS", "Investments"),
        # A longer name wins over the shorter one inside it
        ("GRAB*FOOD", "Food & Drink"),
        ("GRAB SUBSCRIPTION", "Subscriptions"),
        ("AMAZON PRIME", "Subscriptions"),
        ("AMAZON SG", "Shopping"),
    ],
)
def test_known_merchants(category_of, description, expected):
    assert category_of("", f"{description} SI SGP 05JAN {CARD}", -10) == expected


@pytest.mark.parametrize("code", ["ALEX", "ALX"])
def test_codes_that_share_a_line_in_the_bank_list_both_work(category_of, code):
    # "ALEX / ALX": Bill Payment to Alexandra Hospital
    assert category_of(code, "BILL 123", -80) == "Health & Wellness"


def test_two_way_codes_follow_each_transaction_not_the_merchant(tmp_path):
    db = make_db(
        tmp_path / "finance.db",
        statement(
            "05/01/2025,PAYNOW ALEX TAN,20.00,,ICT",
            "06/01/2025,PAYNOW ALEX TAN,,30.00,ICT",
            "07/01/2025,PAYNOW ALEX TAN,40.00,,ICT",
        ),
    )
    shown = stored(db).sort_values("transaction_date")
    assert shown["merchant"].nunique() == 1
    assert shown["category"].tolist() == ["PayNow & FAST", "Income", "PayNow & FAST"]
