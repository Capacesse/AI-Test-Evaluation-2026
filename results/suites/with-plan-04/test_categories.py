"""
Test plan 3: choosing a category.

Known gaps, so not asserted here. The app does not do these today:
* A category belongs to a merchant. A cash withdrawal or a PayNow receipt at a
  merchant first seen with POS gets that merchant's old category.
* Shop names match inside other words: "ESPRESSO BAR" is Transport (esso) and
  "CENTURY SQUARE" is Education (ntu).
* The same happens to the bank's explanations. Codes explained as "insurance"
  are Government & CPF (ura), and MAG, for magazines and publications, is
  Utilities (pub).
"""

import sqlite3
from contextlib import closing

import pytest

from core.categoriser import categorise
from core.loader import build_code_cache
from helpers import categories_by_merchant, import_statement, load, new_database, statement

TWO_WAY = ["ICT", "GR", "GRP", "GRS", "GRC", "GRB", "IBG", "DCR", "DCRT", "PAY"]


@pytest.fixture(scope="module")
def codes(tmp_path_factory):
    """The bank codes as the app stores them."""
    db = new_database(tmp_path_factory.mktemp("codes") / "codes.db")
    with closing(sqlite3.connect(db)) as conn:
        return build_code_cache(conn)


@pytest.fixture
def db(tmp_path):
    return new_database(tmp_path / "test.db")


# One rule at a time

@pytest.mark.parametrize("code", ["AWL", "WDL", "ATM", "NWL", "C-WDL"])
def test_rule_1_cash_codes(codes, code):
    assert categorise(code, "SOMEWHERE", -50, codes) == "Cash Withdrawals"


def test_rule_1_does_not_cover_the_withdrawal_fee(codes):
    assert categorise("AWF", "SOMEWHERE", -5, codes) == "Banking Fees"


@pytest.mark.parametrize("code", TWO_WAY)
def test_rule_2_two_way_codes_follow_the_sign(codes, code):
    assert categorise(code, "JOHN TAN", 50, codes) == "Income"
    assert categorise(code, "JOHN TAN", 0.01, codes) == "Income"
    assert categorise(code, "JOHN TAN", -50, codes) == "PayNow & FAST"
    assert categorise(code, "JOHN TAN", -0.01, codes) == "PayNow & FAST"


def test_rule_2_does_not_cover_one_way_transfers(codes):
    assert categorise("ITR", "JOHN TAN", 50, codes) == "Transfers"
    assert categorise("ITR", "JOHN TAN", -50, codes) == "Transfers"


@pytest.mark.parametrize("code, category", [
    # Expected from each code's explanation in the bank's own list.
    ("AIA", "Insurance"),               # Bill Payment to AIA
    ("ALEX", "Health & Wellness"),      # Bill Payment to Alexandra Hospital
    ("ALX", "Health & Wellness"),       # listed together as "ALEX / ALX"
    ("SGH", "Health & Wellness"),       # Bill Payment to Singapore General Hospital
    ("BP TO SPS", "Utilities"),         # Bill Payment to SP Services
    ("CPF", "Government & CPF"),        # Central Provident Fund Board
    ("SHL", "Loans & Mortgage"),        # Housing Loan
    ("NKF", "Donations"),               # Donation to NKF
    ("NUS", "Education"),               # Bill Payment to NUS
    ("SC", "Banking Fees"),             # Service Charge
    ("FD", "Investments"),              # Fixed Deposit Placement
    ("INT", "Income"),                  # Interest Earned
    ("DIV", "Income"),                  # Dividends Payment
])
def test_rule_3_codes_that_decide_alone(codes, code, category):
    assert categorise(code, "SOMEWHERE", -50, codes) == category


@pytest.mark.parametrize("name, category", [
    ("SPOTIFY", "Subscriptions"), ("NETFLIX.COM", "Subscriptions"), ("GOOGLE*YOUTUBEPREMIUM", "Subscriptions"),
    ("APPLE.COM/BILL", "Subscriptions"), ("DISNEY+", "Subscriptions"), ("CHATGPT", "Subscriptions"),
    ("AMAZON PRIME", "Subscriptions"), ("AMAZON", "Shopping"),
    ("GRAB* GPC-000000000000", "Transport"), ("GRAB*FOOD", "Food & Drink"), ("GRAB FOOD", "Food & Drink"),
    ("COMFORT DELGRO TAXI", "Transport"), ("GOJEK", "Transport"), ("SMRT", "Transport"), ("CALTEX", "Transport"),
    ("FAIRPRICE XTRA", "Food & Drink"), ("FP*FOOD PANDA", "Food & Drink"), ("STARBUCKS", "Food & Drink"),
    ("MCDONALD'S", "Food & Drink"), ("KOPITIAM", "Food & Drink"), ("STUFF'D", "Food & Drink"),
    ("SHENG SIONG", "Food & Drink"),
    ("WATSONS", "Health & Wellness"), ("GUARDIAN", "Health & Wellness"), ("NTUC UNITY", "Health & Wellness"),
    ("SINGAPORE POWER SERVICES", "Utilities"), ("SINGTEL", "Utilities"), ("STARHUB", "Utilities"),
    ("UNIQLO", "Shopping"), ("H&M", "Shopping"), ("SHOPEE", "Shopping"), ("IKEA", "Shopping"),
    ("GOLDEN VILLAGE", "Entertainment"), ("KARAOKE", "Entertainment"),
    ("COURSERA", "Education"), ("UDEMY", "Education"),
    ("INTERACTIVE BROKERS", "Investments"),
    ("TOP-UP TO PAYLAH!", "Transfers"), ("SALARY CREDIT", "Income"),
])
def test_rule_4_known_merchants(codes, name, category):
    assert categorise(None, name + " SI SGP 25MAR", -50, codes) == category
    assert categorise("POS", name.lower(), -50, codes) == category


def test_rule_4_does_not_cover_a_similar_name(codes):
    assert categorise(None, "SPOTIFAI", -50, codes) == "Uncategorised"


@pytest.mark.parametrize("code", ["POS", "NETS", "MST", "BAT"])
def test_rule_5_general_codes_are_the_fallback(codes, code):
    assert categorise(code, "SOMEWHERE", -50, codes) == "Shopping"


@pytest.mark.parametrize("code", ["NOSUCHCODE", "", None, float("nan")])
def test_rule_6_anything_else_is_uncategorised(codes, code):
    assert categorise(code, "SOMEWHERE", -50, codes) == "Uncategorised"
    assert categorise(code, "SOMEWHERE", 50, codes) == "Uncategorised"


# When two rules fit, the earlier one wins

@pytest.mark.parametrize("code, name, amount, category", [
    ("AWL", "SPOTIFY", -50, "Cash Withdrawals"),        # 1 before 4
    ("WDL", "SOMEWHERE", -50, "Cash Withdrawals"),      # 1 before 5
    ("ICT", "SPOTIFY", -50, "PayNow & FAST"),           # 2 before 4
    ("ICT", "GRAB", 50, "Income"),                      # 2 before 4
    ("PAY", "SOMEWHERE", -50, "PayNow & FAST"),         # 2 before 3: the bank lists PAY as salary
    ("GRB", "GRAB", -50, "PayNow & FAST"),              # 2 before 3 and 4
    ("AIA", "SPOTIFY", -50, "Insurance"),               # 3 before 4
    ("SGH", "STARBUCKS", -50, "Health & Wellness"),     # 3 before 4
    ("POS", "SPOTIFY", -50, "Subscriptions"),           # 4 before 5
    ("NOSUCHCODE", "SPOTIFY", -50, "Subscriptions"),    # 4 before 6
])
def test_the_earlier_rule_wins(codes, code, name, amount, category):
    assert categorise(code, name, amount, codes) == category


# From the statement to the dashboard

def test_every_rule_in_one_statement(db):
    import_statement(db, statement(
        ("01/01/2025", "ATM CASH WITHDRAWAL", "100.00", "", "AWL"),
        ("02/01/2025", "JOHN TAN", "20.00", "", "ICT"),
        ("03/01/2025", "MARY LIM", "", "20.00", "ICT"),
        ("04/01/2025", "AIA SINGAPORE", "80.00", "", "aia"),
        ("05/01/2025", "SPOTIFY", "9.99", "", "MST"),
        ("06/01/2025", "CORNER STORE", "5.00", "", "POS"),
        ("07/01/2025", "MYSTERY", "5.00", "", "NOSUCHCODE"),
        ("08/01/2025", "RIDDLE", "5.00", "", ""),
    ))
    assert categories_by_merchant(db) == {
        "ATM CASH WITHDRAWAL": "Cash Withdrawals",
        "JOHN TAN": "PayNow & FAST",
        "MARY LIM": "Income",
        "AIA": "Insurance",
        "SPOTIFY": "Subscriptions",
        "CORNER STORE": "Shopping",
        "MYSTERY": "Uncategorised",
        "RIDDLE": "Uncategorised",
    }


@pytest.mark.parametrize("code", TWO_WAY)
@pytest.mark.parametrize("first", ["paid", "received"])
def test_one_person_can_be_both_paid_and_received_from(db, code, first):
    """Each transaction counts by its own sign, whichever came first."""
    rows = [("01/01/2025", "JOHN TAN", "20.00", "", code), ("02/01/2025", "JOHN TAN", "", "35.00", code)]
    import_statement(db, statement(*(rows if first == "paid" else reversed(rows))))
    found = load(db).set_index("amount")["category"].to_dict()
    assert found == {-20.00: "PayNow & FAST", 35.00: "Income"}
