"""
Choosing a category: `categorise` in core/categoriser.py, and the bank's code list.

The rules are tried in the order that ABOUT.md gives. Most mistakes here would be in that
order, so each rule is tested against one that comes after it.
"""

import sqlite3
from contextlib import closing

import pytest

from core.bootstrap import ensure_database
from core.categoriser import categorise
from core.loader import build_code_cache, initialise_schema
from transaction_codes_loader import parse_codes_file, seed_transaction_codes


@pytest.fixture(scope="module")
def codes(tmp_path_factory):
    """The category of each bank code, from the real code list, as the app has it."""
    path = tmp_path_factory.mktemp("codes") / "finance.db"
    ensure_database(str(path))
    with closing(sqlite3.connect(path)) as conn:
        return build_code_cache(conn)


# ── Rule 1: cash withdrawal codes ────────────────────────────────────────────


@pytest.mark.parametrize("code", ["AWL", "WDL", "ATM", "NWL", "C-WDL"])
@pytest.mark.parametrize("description", ["UNKNOWN PLACE", "SPOTIFY"])
def test_cash_code_comes_first(codes, code, description):
    assert categorise(code, description, -50.0, codes) == "Cash Withdrawals"


# ── Rule 2: codes used in both directions ────────────────────────────────────


@pytest.mark.parametrize(
    "code", ["ICT", "IBG", "GR", "GRP", "GRS", "GRC", "GRB", "DCR", "DCRT", "PAY"]
)
@pytest.mark.parametrize("description", ["JOHN TAN", "SPOTIFY"])
def test_two_way_code_depends_on_the_sign(codes, code, description):
    assert categorise(code, description, 50.0, codes) == "Income"
    assert categorise(code, description, -50.0, codes) == "PayNow & FAST"


# ── Rule 3: codes that decide the category alone ─────────────────────────────


@pytest.mark.parametrize(
    "code, category",
    [
        ("AIA", "Insurance"),
        ("GEL", "Insurance"),
        ("SAL", "Income"),
        ("INT", "Income"),
        ("ITR", "Transfers"),
        ("SPS", "Utilities"),
        ("CPF", "Government & CPF"),
        ("KAP", "Education"),
        ("HOS", "Health & Wellness"),
        ("AFD", "Investments"),
        ("AC", "Banking Fees"),
        ("AHL", "Loans & Mortgage"),
        ("AMK", "Donations"),
        ("NEW", "Subscriptions"),
        ("CAB", "Transport"),
    ],
)
def test_specific_code_beats_the_merchant_name(codes, code, category):
    assert categorise(code, "UNKNOWN PLACE", -50.0, codes) == category
    assert categorise(code, "KOPITIAM", -50.0, codes) == category


# ── Rule 4: known merchants ──────────────────────────────────────────────────


@pytest.mark.parametrize("code", ["POS", "MST", "NETS", "BAT", None, "", "NOT-A-CODE"])
def test_known_merchant_beats_a_general_or_missing_code(codes, code):
    assert categorise(code, "SPOTIFY P1D2E3F4", -9.99, codes) == "Subscriptions"


@pytest.mark.parametrize("description", ["spotify", "Spotify AB", "PAYMENT TO SPOTIFY"])
def test_merchant_name_is_found_in_any_case_and_anywhere(codes, description):
    assert categorise(None, description, -9.99, codes) == "Subscriptions"


@pytest.mark.parametrize(
    "description, category",
    [
        ("FAIRPRICE XTRA", "Food & Drink"),
        ("SHENG SIONG", "Food & Drink"),
        ("KOPITIAM", "Food & Drink"),
        ("STARBUCKS", "Food & Drink"),
        ("FP*FOOD PANDA SINGAPORE", "Food & Drink"),
        ("NETFLIX.COM", "Subscriptions"),
        ("GOOGLE*YOUTUBEPREMIUM", "Subscriptions"),
        ("COMFORT DELGRO TAXI", "Transport"),
        ("GOJEK", "Transport"),
        ("EZ-LINK", "Transport"),
        ("WATSONS", "Health & Wellness"),
        ("GUARDIAN", "Health & Wellness"),
        ("ANYTIME FITNESS", "Health & Wellness"),
        ("SINGAPORE POWER SERVICES", "Utilities"),
        ("STARHUB", "Utilities"),
        ("SINGTEL", "Utilities"),
        ("IKEA", "Shopping"),
        ("UNIQLO", "Shopping"),
        ("SHOPEE", "Shopping"),
        ("GOLDEN VILLAGE", "Entertainment"),
        ("COURSERA", "Education"),
        ("INTERACTIVE BROKERS", "Investments"),
        ("TOP-UP TO PAYLAH! : 91234567", "Transfers"),
        # Names that contain another known name
        ("GRAB* GPC-000000000000", "Transport"),
        ("GRAB FOOD", "Food & Drink"),
        ("GRAB*FOOD A-123", "Food & Drink"),
        ("AMAZON.SG", "Shopping"),
        ("AMAZON PRIME", "Subscriptions"),
    ],
)
def test_known_merchants(codes, description, category):
    assert categorise(None, description, -10.0, codes) == category
    assert categorise("POS", description, -10.0, codes) == category


def test_salary_without_a_code_is_income(codes):
    assert categorise(None, "SALARY CREDIT JAN 2025", 3500.0, codes) == "Income"


# ── Rule 5: general codes ────────────────────────────────────────────────────


@pytest.mark.parametrize("code", ["POS", "MST", "NETS", "BAT"])
def test_general_code_is_the_fallback(codes, code):
    assert categorise(code, "UNKNOWN PLACE", -10.0, codes) == "Shopping"


# ── Rule 6: anything else ────────────────────────────────────────────────────


@pytest.mark.parametrize("code", [None, "", float("nan"), "NOT-A-CODE"])
def test_anything_else_is_uncategorised(codes, code):
    assert categorise(code, "UNKNOWN PLACE", -10.0, codes) == "Uncategorised"


# ── The bank's code list ─────────────────────────────────────────────────────


def test_code_list_is_read_in_pairs_of_lines(tmp_path):
    path = tmp_path / "codes.txt"
    path.write_text(
        "Transaction Codes/Descriptions\nExplanation\n"
        "AIA\nBill Payment to AIA\n\n"
        "  ALEX / ALX  \n  Bill Payment to Alexandra Hospital  \n"
        "SAL\nSalary\n",
        encoding="utf-8",
    )
    assert parse_codes_file(str(path)) == {
        "AIA": "Bill Payment to AIA",
        "ALEX": "Bill Payment to Alexandra Hospital",
        "ALX": "Bill Payment to Alexandra Hospital",
        "SAL": "Salary",
    }


def test_codes_are_stored_once_in_upper_case_with_their_category():
    with closing(sqlite3.connect(":memory:")) as conn:
        conn.row_factory = sqlite3.Row
        initialise_schema(conn)
        listed = {"Sal": "Salary", "AIA": "Bill Payment to AIA", "QQQ": "Something else"}
        assert seed_transaction_codes(conn, listed) == 3
        assert seed_transaction_codes(conn, listed) == 0
        assert build_code_cache(conn) == {
            "SAL": "Income", "AIA": "Insurance", "QQQ": "Uncategorised",
        }
