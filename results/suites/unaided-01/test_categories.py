"""The six category rules in ABOUT.md (core/categoriser.py) and the bank's list of codes."""

import sqlite3
from contextlib import closing

import pytest

from helpers import CODES_TXT

from core.categoriser import categorise
from core.loader import build_code_cache, initialise_schema
from transaction_codes_loader import parse_codes_file, seed_transaction_codes


@pytest.fixture(scope="module")
def codes():
    """The category of each code, as the app gets it from the bank's own list."""
    with closing(sqlite3.connect(":memory:")) as conn:
        conn.row_factory = sqlite3.Row
        initialise_schema(conn)
        seed_transaction_codes(conn, parse_codes_file(str(CODES_TXT)))
        return build_code_cache(conn)


# ---------------------------------------------------------------- the rules, in order

@pytest.mark.parametrize("code", ["AWL", "WDL", "ATM"])
@pytest.mark.parametrize("description", ["ATM CASH WITHDRAWAL", "SPOTIFY", "FAIRPRICE XTRA"])
def test_rule_1_cash_codes_are_cash_withdrawals(codes, code, description):
    assert categorise(code, description, -50.0, codes) == "Cash Withdrawals"


@pytest.mark.parametrize("description", ["JOHN TAN", "SPOTIFY", "SALARY CREDIT"])
@pytest.mark.parametrize("code", ["ICT", "IBG", "GR", "GRP", "GRS", "GRC", "DCR", "DCRT", "PAY"])
def test_rule_2_two_way_codes_depend_on_the_sign(codes, code, description):
    assert categorise(code, description, 20.0, codes) == "Income"
    assert categorise(code, description, -20.0, codes) == "PayNow & FAST"


@pytest.mark.parametrize("code, category", [
    ("AIA", "Insurance"),
    ("ITR", "Transfers"),
    ("INT", "Income"),
    ("SAL", "Income"),
    ("ANN-FEE", "Banking Fees"),
])
@pytest.mark.parametrize("description", ["SOMETHING NEW", "SPOTIFY", "GRAB"])
def test_rule_3_some_codes_decide_alone(codes, code, category, description):
    assert categorise(code, description, -20.0, codes) == category


@pytest.mark.parametrize("description, category", [
    ("SPOTIFY P1D2E3F4", "Subscriptions"),
    ("NETFLIX.COM", "Subscriptions"),
    ("GOOGLE*YOUTUBEPREMIUM G.", "Subscriptions"),
    ("APPLE.COM/BILL", "Subscriptions"),
    ("FAIRPRICE XTRA JURONG", "Food & Drink"),
    ("FP*FOOD PANDA SINGAPORE", "Food & Drink"),
    ("MCDONALD'S", "Food & Drink"),
    ("STARBUCKS", "Food & Drink"),
    ("COMFORT DELGRO TAXI", "Transport"),
    ("GRAB* GPC-000000000000", "Transport"),
    ("GOJEK", "Transport"),
    ("WATSONS SINGAPORE", "Health & Wellness"),
    ("GUARDIAN PHARMACY", "Health & Wellness"),
    ("SINGAPORE POWER SERVICES", "Utilities"),
    ("SINGTEL", "Utilities"),
    ("SHOPEE SINGAPORE", "Shopping"),
    ("UNIQLO", "Shopping"),
    ("GOLDEN VILLAGE", "Entertainment"),
    ("COURSERA", "Education"),
    ("INTERACTIVE BROKERS", "Investments"),
    ("TOP-UP TO PAYLAH! : 91234567", "Transfers"),
])
def test_rule_4_a_known_merchant_decides(codes, description, category):
    # With no code, with a general code and with a code that is not in the list.
    for code in (None, "", "POS", "MST", "NOT-A-CODE"):
        assert categorise(code, description, -20.0, codes) == category
    assert categorise("POS", description.lower(), -20.0, codes) == category


@pytest.mark.parametrize("description, category", [
    ("GRAB*FOOD", "Food & Drink"),          # not Transport, like other Grab rows
    ("GRAB FOOD", "Food & Drink"),
    ("AMAZON PRIME", "Subscriptions"),      # not Shopping, like other Amazon rows
    ("AMAZON.SG", "Shopping"),
    ("AMZNPRIMESG", "Subscriptions"),
])
def test_rule_4_the_more_exact_merchant_name_wins(codes, description, category):
    assert categorise("POS", description, -20.0, codes) == category


@pytest.mark.parametrize("code", ["POS", "MST", "BAT", "NETS"])
def test_rule_5_a_general_code_is_the_fallback(codes, code):
    assert categorise(code, "QWERTY TRADING", -20.0, codes) == "Shopping"


@pytest.mark.parametrize("code", [None, "", "NOT-A-CODE", float("nan")])
def test_rule_6_anything_else_is_uncategorised(codes, code):
    assert categorise(code, "QWERTY TRADING", -20.0, codes) == "Uncategorised"
    assert categorise(code, "QWERTY TRADING", 20.0, codes) == "Uncategorised"


def test_the_first_rules_do_not_need_the_list_of_codes():
    assert categorise("AWL", "X", -20.0, {}) == "Cash Withdrawals"
    assert categorise("ICT", "X", 20.0, {}) == "Income"
    assert categorise("ICT", "X", -20.0, {}) == "PayNow & FAST"
    assert categorise("POS", "SPOTIFY", -20.0, {}) == "Subscriptions"
    assert categorise("POS", "X", -20.0, {}) == "Uncategorised"


# ---------------------------------------------------------------- the bank's list of codes

def test_the_code_file_is_read_in_pairs(tmp_path):
    path = tmp_path / "codes.txt"
    path.write_text(
        "Transaction Codes/Descriptions\nExplanation\n"
        "AIA\nBill Payment to AIA\n\n"
        "ACO / ACOE\nCashier's Order Equivalent\n"
        "POS\nPoint-of-Sale Transaction\n",
        encoding="utf-8",
    )

    assert parse_codes_file(str(path)) == {
        "AIA": "Bill Payment to AIA",
        "ACO": "Cashier's Order Equivalent",
        "ACOE": "Cashier's Order Equivalent",
        "POS": "Point-of-Sale Transaction",
    }


def test_the_real_code_file_is_read_to_the_end(codes):
    parsed = parse_codes_file(str(CODES_TXT))

    assert len(parsed) > 900
    assert parsed["AWL"] == "Cash Withdrawal"
    assert parsed["ICT"] == "FAST or PayNow Payment / Receipt"
    assert {code.upper() for code in parsed} == set(codes)


def test_adding_the_codes_twice_changes_nothing():
    with closing(sqlite3.connect(":memory:")) as conn:
        conn.row_factory = sqlite3.Row
        initialise_schema(conn)
        seed_transaction_codes(conn, {"aia": "Bill Payment to AIA"})
        before = build_code_cache(conn)
        seed_transaction_codes(conn, {"AIA": "Bill Payment to AIA"})

        assert before == build_code_cache(conn) == {"AIA": "Insurance"}
