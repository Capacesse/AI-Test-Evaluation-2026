"""
The six category rules of ABOUT.md, in order, with the bank's real code list.

1. cash codes  2. two-way codes by sign  3. codes that decide alone
4. known merchants  5. general codes  6. Uncategorised
"""

import pytest
from support import build_database, import_statement, query, statement

from core.categoriser import categorise
from core.loader import build_code_cache
from dashboard.data import load_all_transactions

UNKNOWN_SHOP = "ZZYZX TRADING"


@pytest.fixture(scope="module")
def codes(tmp_path_factory):
    """The code table as the app builds it: {code: category}."""
    import sqlite3
    db = build_database(tmp_path_factory.mktemp("codes") / "finance.db")
    conn = sqlite3.connect(db)
    yield build_code_cache(conn)
    conn.close()


# -- one rule at a time -----------------------------------------------------

@pytest.mark.parametrize("code", ["AWL", "WDL", "ATM", "NWL", "C-WDL"])
def test_rule_1_cash_codes(codes, code):
    assert categorise(code, "ATM CASH", -50.0, codes) == "Cash Withdrawals"


# ICT "FAST or PayNow Payment / Receipt", IBG "Payments / Collections via GIRO",
# GR "Payments or Collections via GIRO".
@pytest.mark.parametrize("code", ["ICT", "IBG", "GR"])
@pytest.mark.parametrize("amount, category", [
    (0.01, "Income"), (3500.0, "Income"), (-0.01, "PayNow & FAST"), (-3500.0, "PayNow & FAST"),
])
def test_rule_2_two_way_codes_follow_the_sign(codes, code, amount, category):
    assert categorise(code, UNKNOWN_SHOP, amount, codes) == category


@pytest.mark.parametrize("code, category", [
    ("AIA", "Insurance"),       # Bill Payment to AIA
    ("INT", "Income"),          # Interest Earned
    ("ITR", "Transfers"),       # Funds Transfer
    ("ANN-FEE", "Banking Fees"),
    ("ARC", "Donations"),
])
def test_rule_3_codes_that_decide_alone(codes, code, category):
    assert categorise(code, UNKNOWN_SHOP, -20.0, codes) == category


@pytest.mark.parametrize("description, category", [
    ("KFC JURONG", "Food & Drink"),
    ("SPOTIFY", "Subscriptions"),
    ("spotify ab", "Subscriptions"),
    ("GRAB RIDE", "Transport"),
    ("WATSONS", "Health & Wellness"),
    ("SINGTEL BILL", "Utilities"),
    ("IKEA TAMPINES", "Shopping"),
    ("GOLDEN VILLAGE", "Entertainment"),
    ("COURSERA", "Education"),
    ("INTERACTIVE BROKERS", "Investments"),
])
def test_rule_4_known_merchants(codes, description, category):
    assert categorise(None, description, -20.0, codes) == category


@pytest.mark.parametrize("description, category", [
    ("GRAB*FOOD A-123", "Food & Drink"),
    ("GRAB* GPC-000000000000", "Transport"),
    ("AMAZON PRIME", "Subscriptions"),
    ("AMAZON SG", "Shopping"),
])
def test_rule_4_prefers_the_more_exact_name(codes, description, category):
    assert categorise(None, description, -20.0, codes) == category


@pytest.mark.parametrize("code", ["POS", "MST", "NETS", "BAT"])
def test_rule_5_general_codes(codes, code):
    assert categorise(code, UNKNOWN_SHOP, -20.0, codes) == "Shopping"


@pytest.mark.parametrize("code", ["NOSUCHCODE", "", None, float("nan")])
def test_rule_6_unknown_shop_with_an_unknown_code_or_none(codes, code):
    assert categorise(code, UNKNOWN_SHOP, -20.0, codes) == "Uncategorised"
    assert categorise(code, UNKNOWN_SHOP, 20.0, codes) == "Uncategorised"


# -- two rules at once: the earlier one wins --------------------------------

@pytest.mark.parametrize("code, description, amount, category", [
    pytest.param("AWL", "SPOTIFY", -20.0, "Cash Withdrawals", id="1 before 4"),
    pytest.param("AWL", UNKNOWN_SHOP, -20.0, "Cash Withdrawals", id="1 before 5"),
    pytest.param("ICT", "SPOTIFY", -20.0, "PayNow & FAST", id="2 before 4, paid"),
    pytest.param("ICT", "SPOTIFY", 20.0, "Income", id="2 before 4, received"),
    pytest.param("AIA", "SPOTIFY", -20.0, "Insurance", id="3 before 4"),
    pytest.param("POS", "SPOTIFY", -20.0, "Subscriptions", id="4 before 5"),
    pytest.param("NOSUCHCODE", "SPOTIFY", -20.0, "Subscriptions", id="4 before 6"),
])
def test_the_earlier_rule_wins(codes, code, description, amount, category):
    assert categorise(code, description, amount, codes) == category


# -- through a whole import -------------------------------------------------

def shown(db):
    """{(description, amount): category} as the dashboard shows it."""
    df = load_all_transactions(db)
    return dict(zip(zip(df["description"], df["amount"]), df["category"]))


def test_all_rules_in_one_statement(tmp_path):
    db = build_database(tmp_path / "finance.db", statement(
        ("01/01/2025", "CASH POINT", "50.00", "", "awl"),
        ("02/01/2025", "BOB", "20.00", "", "ICT"),
        ("03/01/2025", "ALICE", "", "30.00", " ICT "),
        ("04/01/2025", "POLICY 1", "40.00", "", "AIA"),
        ("05/01/2025", "SPOTIFY", "9.90", "", "MST"),
        ("06/01/2025", UNKNOWN_SHOP, "60.00", "", "POS"),
        ("07/01/2025", "QWERTY", "70.00", "", ""),
    ))

    assert shown(db) == {
        ("CASH POINT", -50.0): "Cash Withdrawals",
        ("BOB", -20.0): "PayNow & FAST",
        ("ALICE", 30.0): "Income",
        ("POLICY 1", -40.0): "Insurance",
        ("SPOTIFY", -9.9): "Subscriptions",
        (UNKNOWN_SHOP, -60.0): "Shopping",
        ("QWERTY", -70.0): "Uncategorised",
    }


@pytest.mark.parametrize("first, second", [
    (("", "30.00"), ("20.00", "")),
    (("20.00", ""), ("", "30.00")),
])
def test_one_person_who_pays_and_is_paid_gets_both_categories(tmp_path, first, second):
    db = build_database(tmp_path / "finance.db", statement(
        ("01/01/2025", "TAN AH KOW", *first, "ICT"), ("02/01/2025", "TAN AH KOW", *second, "ICT"),
    ))

    assert shown(db) == {("TAN AH KOW", 30.0): "Income", ("TAN AH KOW", -20.0): "PayNow & FAST"}


@pytest.mark.xfail(reason=(
    "Known defect: the category is stored per merchant, so the first transaction decides it for "
    "all later ones. A shop that first refunds by FAST has its purchases shown as Income. Delete "
    "this mark once it is fixed."
))
def test_each_transaction_of_a_merchant_follows_its_own_rule(tmp_path):
    db = build_database(tmp_path / "finance.db", statement(
        ("01/01/2025", "SHOPEE", "", "5.00", "ICT"), ("02/01/2025", "SHOPEE", "10.00", "", "POS"),
    ))

    assert shown(db) == {("SHOPEE", 5.0): "Income", ("SHOPEE", -10.0): "Shopping"}


def test_later_statements_keep_the_merchant_and_its_category(tmp_path):
    db = build_database(tmp_path / "finance.db", statement(("01/01/2025", "KFC", "5.00", "", "POS")))
    import_statement(db, statement(("01/02/2025", "kfc", "6.00", "", "MST")))

    assert query(db, "SELECT name FROM Merchants") == [("KFC",)]
    assert set(shown(db).values()) == {"Food & Drink"}
