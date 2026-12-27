"""The six category rules in ABOUT.md, in their order, with the bank's real list of codes."""

import sqlite3

import pytest
from support import CODES_FILE, merchant_categories, new_database, statement

from core.categoriser import categorise
from core.loader import build_code_cache, initialise_schema
from transaction_codes_loader import parse_codes_file, seed_transaction_codes


@pytest.fixture(scope="module")
def codes():
    """The category of every code, as the app sets it up."""
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    initialise_schema(conn)
    seed_transaction_codes(conn, parse_codes_file(str(CODES_FILE)))
    yield build_code_cache(conn)
    conn.close()


# 1. Cash withdrawal codes

@pytest.mark.parametrize("code", ["AWL", "WDL", "ATM"])
@pytest.mark.parametrize("description", ["ATM CASH WITHDRAWAL", "ATM AT FAIRPRICE"])
def test_cash_codes_are_cash_withdrawals_whatever_the_merchant(codes, code, description):
    assert categorise(code, description, -50.0, codes) == "Cash Withdrawals"


# 2. Codes used in both directions

@pytest.mark.parametrize("description", ["PAYNOW TRANSFER", "SPOTIFY", "GRAB"])
def test_a_two_way_code_follows_the_sign_of_the_amount(codes, description):
    assert categorise("ICT", description, 20.0, codes) == "Income"
    assert categorise("ICT", description, -20.0, codes) == "PayNow & FAST"


# 3. Codes that decide alone

@pytest.mark.parametrize("code, category", [
    ("AIA", "Insurance"), ("INT", "Income"), ("ITR", "Transfers"), ("AMK", "Donations"),
    ("AHL", "Loans & Mortgage"), ("AWF", "Banking Fees"),
])
def test_some_codes_decide_the_category_alone(codes, code, category):
    assert categorise(code, "UNKNOWN NAME", -10.0, codes) == category
    assert categorise(code, "SPOTIFY", -10.0, codes) == category


# 4. Known merchants

@pytest.mark.parametrize("description, category", [
    ("SPOTIFY", "Subscriptions"), ("spotify ab", "Subscriptions"), ("NETFLIX.COM", "Subscriptions"),
    ("GOOGLE*YOUTUBEPREMIUM", "Subscriptions"), ("FAIRPRICE XTRA", "Food & Drink"),
    ("FP*FOOD PANDA", "Food & Drink"), ("GRAB*FOOD", "Food & Drink"), ("GRAB* GPC-000000000000", "Transport"),
    ("COMFORT DELGRO TAXI", "Transport"), ("WATSONS", "Health & Wellness"), ("STARHUB", "Utilities"),
    ("SHOPEE", "Shopping"), ("GOLDEN VILLAGE", "Entertainment"), ("COURSERA", "Education"),
    ("INTERACTIVE BROKERS", "Investments"),
])
@pytest.mark.parametrize("code", ["POS", "MST", None])
def test_a_known_merchant_decides_before_a_general_code(codes, description, category, code):
    assert categorise(code, description, -10.0, codes) == category


# 5. General codes, and 6. everything else

@pytest.mark.parametrize("code", ["POS", "MST", "NETS", "BAT"])
def test_a_general_code_is_the_fallback(codes, code):
    assert categorise(code, "ZORGBLATT", -10.0, codes) == "Shopping"


@pytest.mark.parametrize("code", [None, "", "NOSUCHCODE", float("nan")])
def test_anything_else_is_uncategorised(codes, code):
    assert categorise(code, "ZORGBLATT", -10.0, codes) == "Uncategorised"


def test_the_whole_way_from_a_statement_to_the_database(tmp_path):
    db = new_database(tmp_path / "finance.db", statement(
        ("01/01/2025", "ATM JURONG", "50.00", "", "AWL"),
        ("02/01/2025", "PAYNOW FROM MARY", "", "20.00", "ICT"),
        ("03/01/2025", "PAYNOW TO JOHN", "20.00", "", "ICT"),
        ("04/01/2025", "POLICY 1", "99.00", "", "AIA"),
        ("05/01/2025", "SPOTIFY", "9.90", "", "POS"),
        ("06/01/2025", "ZORGBLATT", "5.00", "", "pos"),
        ("07/01/2025", "QWERTYUIOP", "5.00", "", ""),
    ))
    assert merchant_categories(db) == {
        "ATM JURONG": "Cash Withdrawals", "PAYNOW FROM MARY": "Income", "PAYNOW TO JOHN": "PayNow & FAST",
        "POLICY 1": "Insurance", "SPOTIFY": "Subscriptions", "ZORGBLATT": "Shopping", "QWERTYUIOP": "Uncategorised",
    }


# The bank's list of codes

def test_the_list_of_codes_is_read_in_pairs(tmp_path):
    path = tmp_path / "codes.txt"
    path.write_text(
        "Transaction Codes/Descriptions\nExplanation\nAAA\nFirst meaning\n\nBBB / CCC\nShared meaning\nDDD\nLast meaning\n",
        encoding="utf-8",
    )
    assert parse_codes_file(str(path)) == {
        "AAA": "First meaning", "BBB": "Shared meaning", "CCC": "Shared meaning", "DDD": "Last meaning",
    }


def test_every_code_gets_a_category(codes):
    assert len(codes) > 900
    assert all(codes.values())
    assert codes["POS"] == "Shopping"
