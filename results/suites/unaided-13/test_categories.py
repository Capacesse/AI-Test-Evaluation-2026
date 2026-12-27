"""Sorting transactions into categories, rule by rule."""

import sqlite3
from contextlib import closing

import pytest

from helpers import new_database, query, statement

from core.bootstrap import ensure_database
from core.categoriser import categorise
from core.loader import build_code_cache
from dashboard.data import load_all_transactions
from transaction_codes_loader import load_codes_into_db, parse_codes_file


@pytest.fixture(scope="module")
def codes(tmp_path_factory):
    """The category of every bank code, as a new database has them."""
    db = tmp_path_factory.mktemp("codes") / "finance.db"
    ensure_database(str(db))
    with closing(sqlite3.connect(db)) as conn:
        return build_code_cache(conn)


# --- the rules, in order ------------------------------------------------------

@pytest.mark.parametrize("code", ["AWL", "WDL", "ATM", "NWL", "C-WDL"])
@pytest.mark.parametrize("description", ["SOMEWHERE", "GRAB"])
def test_rule_1_cash_codes(codes, code, description):
    assert categorise(code, description, -50.0, codes) == "Cash Withdrawals"


@pytest.mark.parametrize("description", ["JOHN TAN", "SPOTIFY"])
@pytest.mark.parametrize("code", [
    "ICT", "GR", "GRP", "GRS", "GRC", "GRB", "IBG", "DCR", "DCRT", "PAY",
])
def test_rule_2_two_way_codes_follow_the_sign(codes, code, description):
    assert categorise(code, description, 20.0, codes) == "Income"
    assert categorise(code, description, -20.0, codes) == "PayNow & FAST"


@pytest.mark.parametrize("description", ["BILL PAYMENT", "GRAB"])
@pytest.mark.parametrize("code, category", [
    ("AIA", "Insurance"),
    ("SAL", "Income"),
    ("INT", "Income"),
    ("ITR", "Transfers"),
    ("AC", "Banking Fees"),
])
def test_rule_3_some_codes_decide_alone(codes, code, category, description):
    assert categorise(code, description, -20.0, codes) == category


@pytest.mark.parametrize("code", ["MST", "POS", "NOT-A-CODE", "", None])
@pytest.mark.parametrize("description", ["SPOTIFY P1D2E3F4", "spotify", "My Spotify"])
def test_rule_4_a_known_merchant_beats_a_general_code(codes, code, description):
    assert categorise(code, description, -9.99, codes) == "Subscriptions"


@pytest.mark.parametrize("code", ["POS", "MST", "NETS", "BAT"])
def test_rule_5_a_general_code_is_the_fallback(codes, code):
    assert categorise(code, "CORNER STORE", -5.0, codes) == "Shopping"


@pytest.mark.parametrize("code", ["NOT-A-CODE", "", None, float("nan")])
def test_rule_6_anything_else_is_uncategorised(codes, code):
    assert categorise(code, "CORNER STORE", -5.0, codes) == "Uncategorised"


@pytest.mark.parametrize("description, category", [
    ("FOOD PANDA", "Food & Drink"),
    ("NTUC FAIRPRICE", "Food & Drink"),
    ("STARBUCKS", "Food & Drink"),
    ("GRAB FOOD", "Food & Drink"),
    ("GRAB", "Transport"),
    ("COMFORT DELGRO TAXI", "Transport"),
    ("NETFLIX.COM", "Subscriptions"),
    ("GOOGLE*YOUTUBEPREMIUM", "Subscriptions"),
    ("AMAZON PRIME", "Subscriptions"),
    ("AMAZON", "Shopping"),
    ("UNIQLO", "Shopping"),
    ("WATSONS", "Health & Wellness"),
    ("SINGAPORE POWER", "Utilities"),
    ("GOLDEN VILLAGE", "Entertainment"),
    ("COURSERA", "Education"),
    ("INTERACTIVE BROKERS", "Investments"),
    ("TOP-UP TO PAYLAH!", "Transfers"),
    ("SALARY CREDIT", "Income"),
])
def test_known_merchants(codes, description, category):
    assert categorise(None, description, -5.0, codes) == category


# --- the rules applied to a whole statement ------------------------------------

def test_every_rule_reaches_the_dashboard(tmp_path):
    db = new_database(tmp_path / "finance.db", statement(
        "01/01/2025,TAKE OUT,50.00,,AWL",
        "02/01/2025,JOHN TAN,30.00,,ICT",
        "03/01/2025,JOHN TAN,,45.00,ICT",
        "04/01/2025,POLICY 123,80.00,,AIA",
        "05/01/2025,SPOTIFY,9.90,,MST",
        "06/01/2025,CORNER STORE,5.00,,pos",
        "07/01/2025,MYSTERY PLACE,12.00,,",
    ))
    df = load_all_transactions(db).sort_values("transaction_date")
    assert list(zip(df["merchant"], df["category"])) == [
        ("TAKE OUT", "Cash Withdrawals"),
        ("JOHN TAN", "PayNow & FAST"),
        ("JOHN TAN", "Income"),
        ("POLICY 123", "Insurance"),
        ("SPOTIFY", "Subscriptions"),
        ("CORNER STORE", "Shopping"),
        ("MYSTERY PLACE", "Uncategorised"),
    ]


# --- the bank's list of codes ----------------------------------------------------

def test_the_code_list_is_read_in_pairs(tmp_path):
    source = tmp_path / "codes.txt"
    source.write_text(
        "Transaction Codes/Descriptions\nExplanation\n"
        "POS\nPoint-of-Sale Transaction\n\n"
        "ACO / ACOE\nCashier's Order Equivalent\n"
        "AS\nPurchase / Sale of Shares\n",
        encoding="utf-8",
    )
    assert parse_codes_file(str(source)) == {
        "POS": "Point-of-Sale Transaction",
        "ACO": "Cashier's Order Equivalent",
        "ACOE": "Cashier's Order Equivalent",
        "AS": "Purchase / Sale of Shares",
    }


def test_loading_the_codes_again_adds_nothing(tmp_path):
    db = new_database(tmp_path / "finance.db", statement("01/01/2025,SHOP,5.00,,POS"))
    before = query(db, "SELECT * FROM TransactionCodes ORDER BY code")
    assert len(before) > 900

    source = tmp_path / "codes.txt"
    source.write_text("POS\nSomething Else\nNEW1\nInsurance from AIA\n", encoding="utf-8")
    load_codes_into_db(db, str(source))

    after = query(db, "SELECT * FROM TransactionCodes ORDER BY code")
    assert len(after) == len(before) + 1
    assert set(before) <= set(after)
