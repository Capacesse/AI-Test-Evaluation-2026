"""Sorting a transaction into a category: the six rules in ABOUT.md, in order."""

import math
import sqlite3

import pytest

from helpers import PROJECT, rows_in

from core.categoriser import MERCHANT_CATEGORY_MAP, categorise
from core.loader import build_code_cache, initialise_schema
from transaction_codes_loader import (
    CATEGORY_RULES,
    load_codes_into_db,
    parse_codes_file,
    seed_transaction_codes,
)

CODES_FILE = PROJECT / "DBS Transaction Codes & Descriptions.txt"

# Known gaps, left out on purpose because the app gets them wrong today:
#   * Bank codes described as "... Insurance" (such as INS) are filed under
#     Government & CPF, because "insurance" contains the keyword "ura".
#   * Merchant keywords also match inside other words ("BONUS" contains "nus").


@pytest.fixture(scope="module")
def codes():
    """The bank's codes as the app knows them, built from the real codes file."""
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    initialise_schema(conn)
    seed_transaction_codes(conn, parse_codes_file(str(CODES_FILE)))
    cache = build_code_cache(conn)
    conn.close()
    return cache


# ---- rule 1: cash ----------------------------------------------------------------
@pytest.mark.parametrize("code", ["AWL", "WDL", "ATM"])
@pytest.mark.parametrize("description", ["CASH", "SPOTIFY", "GRAB"])
def test_cash_codes_come_before_everything_else(codes, code, description):
    assert categorise(code, description, -50.0, codes) == "Cash Withdrawals"


# ---- rule 2: codes used in both directions ---------------------------------------
@pytest.mark.parametrize("code", ["ICT", "IBG", "GR", "PAY", "DCR"])
def test_two_way_codes_follow_the_sign(codes, code):
    assert categorise(code, "JANE TAN", 25.0, codes) == "Income"
    assert categorise(code, "JANE TAN", -25.0, codes) == "PayNow & FAST"


def test_two_way_code_beats_a_known_merchant(codes):
    assert categorise("ICT", "SPOTIFY", -9.99, codes) == "PayNow & FAST"
    assert categorise("ICT", "SPOTIFY", 9.99, codes) == "Income"


# ---- rule 3: codes that decide alone ---------------------------------------------
@pytest.mark.parametrize("description", ["AIA SINGAPORE", "GRAB", "SOMETHING ELSE"])
def test_specific_code_beats_a_known_merchant(codes, description):
    assert categorise("AIA", description, -80.0, codes) == "Insurance"


@pytest.mark.parametrize("code, category", [("INT", "Income"), ("ITR", "Transfers")])
def test_other_specific_codes(codes, code, category):
    assert categorise(code, "SOMETHING ELSE", 1.0, codes) == category


# ---- rule 4: known merchants -----------------------------------------------------
@pytest.mark.parametrize(
    "description, category",
    [
        ("SPOTIFY P1D2E3F4", "Subscriptions"),
        ("spotify", "Subscriptions"),
        ("FAIRPRICE XTRA", "Food & Drink"),
        ("GRAB* GPC-000000000000", "Transport"),
        ("WATSONS SINGAPORE", "Health & Wellness"),
        ("SINGAPORE POWER SERVICES", "Utilities"),
        ("IKEA ALEXANDRA", "Shopping"),
        ("GOLDEN VILLAGE", "Entertainment"),
        ("COURSERA", "Education"),
        ("INTERACTIVE BROKERS", "Investments"),
        ("TOP-UP TO PAYLAH!", "Transfers"),
        ("SALARY CREDIT JAN", "Income"),
    ],
)
@pytest.mark.parametrize("code", ["POS", "MST", None], ids=["POS", "MST", "no-code"])
def test_known_merchant_beats_a_general_code(codes, code, description, category):
    assert categorise(code, description, -10.0, codes) == category


@pytest.mark.parametrize(
    "description, category",
    [
        ("GRAB*FOOD A-123", "Food & Drink"),
        ("GRAB FOOD", "Food & Drink"),
        ("GRAB", "Transport"),
        ("AMAZON PRIME", "Subscriptions"),
        ("AMAZON", "Shopping"),
    ],
)
def test_more_specific_merchant_name_wins(codes, description, category):
    assert categorise(None, description, -10.0, codes) == category


# ---- rules 5 and 6: fallbacks ----------------------------------------------------
@pytest.mark.parametrize("code", ["POS", "MST", "BAT", "NETS"])
def test_general_code_is_the_fallback(codes, code):
    assert categorise(code, "UNHEARD OF LLP", -10.0, codes) == "Shopping"


@pytest.mark.parametrize("code", [None, "", math.nan, "NO-SUCH-CODE"])
def test_anything_else_is_uncategorised(codes, code):
    assert categorise(code, "UNHEARD OF LLP", -10.0, codes) == "Uncategorised"


def test_unknown_code_does_not_hide_a_known_merchant(codes):
    assert categorise("NO-SUCH-CODE", "SPOTIFY", -9.99, codes) == "Subscriptions"


# ---- the lists behind the rules --------------------------------------------------
def test_every_rule_uses_a_category_that_exists():
    # A misspelt name would quietly create a second category.
    conn = sqlite3.connect(":memory:")
    initialise_schema(conn)
    known = {name for (name,) in conn.execute("SELECT name FROM Categories")}
    conn.close()
    assert set(MERCHANT_CATEGORY_MAP.values()) <= known
    assert {category for _, category in CATEGORY_RULES} <= known


def test_merchant_keywords_are_lower_case():
    # Descriptions are lowered before matching, so a capital could never match.
    assert [k for k in MERCHANT_CATEGORY_MAP if k != k.lower()] == []


def test_codes_file_is_read_in_pairs(tmp_path):
    source = tmp_path / "codes.txt"
    source.write_text(
        "Transaction Codes/Descriptions\nExplanation\n\nAIA\nBill Payment to AIA\n\n"
        "ACO / ACOE\nCashier's Order\nPOS\nPoint-of-Sale Transaction\n",
        encoding="utf-8",
    )
    assert parse_codes_file(str(source)) == {
        "AIA": "Bill Payment to AIA",
        "ACO": "Cashier's Order",
        "ACOE": "Cashier's Order",
        "POS": "Point-of-Sale Transaction",
    }


def test_real_codes_file_covers_the_codes_the_rules_rely_on(codes):
    assert len(codes) > 900
    assert {"AWL", "WDL", "ATM", "ICT", "AIA", "POS", "MST"} <= set(codes)


def test_loading_the_codes_twice_changes_nothing(tmp_path):
    db = tmp_path / "codes.db"
    conn = sqlite3.connect(db)
    initialise_schema(conn)
    conn.close()

    load_codes_into_db(str(db), str(CODES_FILE))
    first = rows_in(db, "SELECT * FROM TransactionCodes ORDER BY code")
    load_codes_into_db(str(db), str(CODES_FILE))
    assert rows_in(db, "SELECT * FROM TransactionCodes ORDER BY code") == first
    assert len(first) > 900
