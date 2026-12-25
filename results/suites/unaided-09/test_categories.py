"""Sorting transactions into categories (core/categoriser.py and the bank's code list).

The rules are the numbered list in ABOUT.md. The first rule that applies wins.
"""

import sqlite3
from contextlib import closing

import pytest

from core.bootstrap import ensure_database
from core.categoriser import MERCHANT_CATEGORY_MAP, categorise
from core.loader import build_code_cache
from dashboard.data import load_category_names


@pytest.fixture(scope="module")
def database(tmp_path_factory) -> str:
    path = str(tmp_path_factory.mktemp("codes") / "finance.db")
    ensure_database(path)
    return path


@pytest.fixture(scope="module")
def codes(database) -> dict[str, str]:
    """The category of each bank code, from the code list that ships with the app."""
    with closing(sqlite3.connect(database)) as conn:
        return build_code_cache(conn)


# --- 1. cash withdrawal codes ------------------------------------------------


@pytest.mark.parametrize("code", ["AWL", "WDL", "ATM", "NWL", "C-WDL"])
def test_cash_codes_are_cash_withdrawals_whatever_the_description(codes, code):
    assert categorise(code, "ATM CASH WITHDRAWAL", -200.0, codes) == "Cash Withdrawals"
    assert categorise(code, "ATM AT STARBUCKS", -200.0, codes) == "Cash Withdrawals"
    assert categorise(code, "ATM CASH WITHDRAWAL", -200.0, {}) == "Cash Withdrawals"


# --- 2. codes used in both directions ----------------------------------------


@pytest.mark.parametrize(
    "code", ["ICT", "IBG", "GR", "GRP", "GRS", "GRC", "GRB", "DCR", "DCRT", "PAY"]
)
def test_two_way_codes_follow_the_sign(codes, code):
    for description in ("JOHN TAN", "SPOTIFY"):  # a known merchant does not matter
        assert categorise(code, description, 0.01, codes) == "Income"
        assert categorise(code, description, -0.01, codes) == "PayNow & FAST"


# --- 3. codes that decide alone ----------------------------------------------


@pytest.mark.parametrize(
    "code, category",
    [
        ("AIA", "Insurance"),
        ("ITR", "Transfers"),
        ("INT", "Income"),
        ("SAL", "Income"),
        ("NUS", "Education"),
        ("PUB", "Utilities"),
        ("HDB", "Government & CPF"),
        ("SC", "Banking Fees"),
    ],
)
def test_specific_codes_decide_the_category_alone(codes, code, category):
    assert categorise(code, "SOMETHING ELSE", -80.0, codes) == category
    assert categorise(code, "SPOTIFY", -80.0, codes) == category


def test_codes_that_share_a_line_in_the_bank_list_are_both_known(codes):
    assert codes["ACO"] == codes["ACOE"]


# --- 4. known merchants ------------------------------------------------------


@pytest.mark.parametrize("code", [None, "", "POS", "MST", "BAT", "NETS", "NOT-A-CODE"])
def test_a_known_merchant_decides_when_the_code_does_not(codes, code):
    assert categorise(code, "Spotify P1D2E3F4", -9.99, codes) == "Subscriptions"


@pytest.mark.parametrize(
    "description, category",
    [
        ("spotify", "Subscriptions"),
        ("SPOTIFY", "Subscriptions"),
        ("NETFLIX.COM", "Subscriptions"),
        ("GOOGLE*YOUTUBEPREMIUM G.", "Subscriptions"),
        ("FAIRPRICE XTRA JURONG", "Food & Drink"),
        ("FP*FOOD PANDA SINGAPORE", "Food & Drink"),
        ("GRAB* GPC-000000000000", "Transport"),
        ("COMFORT DELGRO TAXI", "Transport"),
        ("WATSONS SINGAPORE", "Health & Wellness"),
        ("SINGAPORE POWER SERVICES", "Utilities"),
        ("UNIQLO ION", "Shopping"),
        ("GOLDEN VILLAGE", "Entertainment"),
        ("COURSERA", "Education"),
        ("INTERACTIVE BROKERS", "Investments"),
        ("TOP-UP TO PAYLAH! : 91234567", "Transfers"),
        ("SALARY CREDIT JAN 2025", "Income"),
        # A longer name beats the shorter one inside it
        ("GRAB*FOOD A-123", "Food & Drink"),
        ("GRABFOOD", "Food & Drink"),
        ("AMAZON PRIME", "Subscriptions"),
        ("AMAZON SG", "Shopping"),
    ],
)
def test_known_merchants(codes, description, category):
    assert categorise(None, description, -10.0, codes) == category


def test_every_merchant_category_exists_in_the_app(database):
    """Catches a misspelt category in the merchant list, such as "Food and Drink"."""
    assert set(MERCHANT_CATEGORY_MAP.values()) <= set(load_category_names(database))


def test_merchant_keywords_can_match():
    """Descriptions are compared in lower case, so a keyword in capitals never matches."""
    assert [k for k in MERCHANT_CATEGORY_MAP if k != k.lower() or not k.strip()] == []


# --- 5 and 6. fallbacks ------------------------------------------------------


@pytest.mark.parametrize("code", ["POS", "MST", "BAT", "NETS"])
def test_a_general_code_is_the_fallback_for_an_unknown_merchant(codes, code):
    assert categorise(code, "QWERTY TRADING", -25.0, codes) == "Shopping"


@pytest.mark.parametrize("code", [None, float("nan"), "", "NOT-A-CODE"])
def test_anything_else_is_uncategorised(codes, code):
    assert categorise(code, "QWERTY TRADING", -25.0, codes) == "Uncategorised"
