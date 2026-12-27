"""Choosing a category (core/categoriser.py), with the bank's own code list."""

import sqlite3
from contextlib import closing

import pytest

from helpers import THREE_MONTHS, build_database
from core.categoriser import categorise
from core.loader import build_code_cache


@pytest.fixture(scope="module")
def category(tmp_path_factory):
    """category(code, description, amount), using the codes the app loads."""
    path = build_database(tmp_path_factory.mktemp("codes") / "finance.db", THREE_MONTHS)
    with closing(sqlite3.connect(path)) as conn:
        codes = build_code_cache(conn)
    return lambda code, description="UNKNOWN PLACE", amount=-10.0: categorise(
        code, description, amount, codes
    )


@pytest.mark.parametrize("code", ["AWL", "WDL", "ATM"])
def test_cash_codes_are_cash_withdrawals_whatever_the_description(category, code):
    assert category(code) == "Cash Withdrawals"
    assert category(code, "SPOTIFY") == "Cash Withdrawals"


@pytest.mark.parametrize("code", ["ICT", "IBG", "GR"])
def test_two_way_codes_follow_the_sign_whatever_the_description(category, code):
    assert category(code, "SPOTIFY", 10.0) == "Income"
    assert category(code, "SPOTIFY", -10.0) == "PayNow & FAST"


@pytest.mark.parametrize("code, expected", [
    ("AIA", "Insurance"),
    ("INT", "Income"),
    ("ITR", "Transfers"),
    ("SC", "Banking Fees"),
    ("FD", "Investments"),
    ("HL", "Loans & Mortgage"),
    ("CPF", "Government & CPF"),
    ("SPS", "Utilities"),
    ("HOS", "Health & Wellness"),
    ("ALX", "Health & Wellness"),  # the bank lists it as "ALEX / ALX"
    ("SCH", "Education"),
    ("DNT", "Donations"),
    ("CAB", "Transport"),
    ("CSR", "Food & Drink"),
    ("ECM", "Shopping"),
    ("CLB", "Entertainment"),
    ("NEW", "Subscriptions"),
])
def test_some_codes_decide_alone(category, code, expected):
    assert category(code) == expected
    # Even at a merchant known for something else.
    other = "SPOTIFY" if expected != "Subscriptions" else "GRAB"
    assert category(code, other) == expected


@pytest.mark.parametrize("description, expected", [
    ("SPOTIFY", "Subscriptions"),
    ("NETFLIX.COM", "Subscriptions"),
    ("GOOGLE*YOUTUBEPREMIUM", "Subscriptions"),
    ("AMAZON PRIME", "Subscriptions"),
    ("AMAZON SG", "Shopping"),
    ("UNIQLO", "Shopping"),
    ("GRAB*FOOD", "Food & Drink"),
    ("FP*FOOD PANDA", "Food & Drink"),
    ("NTUC FAIRPRICE", "Food & Drink"),
    ("MCDONALDS", "Food & Drink"),
    ("GRAB* GPC-000000000000", "Transport"),
    ("COMFORT DELGRO TAXI", "Transport"),
    ("WATSONS SINGAPORE", "Health & Wellness"),
    ("SINGAPORE POWER SERVICES", "Utilities"),
    ("GOLDEN VILLAGE", "Entertainment"),
    ("COURSERA", "Education"),
    ("INTERACTIVE BROKERS", "Investments"),
    ("TOP-UP TO PAYLAH! : 91234567", "Transfers"),
])
def test_a_known_merchant_decides_when_the_code_does_not(category, description, expected):
    assert category(None, description) == expected     # no code
    assert category("POS", description) == expected    # a general code
    assert category("ZZZZ", description) == expected   # a code the bank does not list
    assert category("POS", description.lower()) == expected


@pytest.mark.parametrize("code", ["POS", "MST", "NETS", "BAT"])
def test_a_general_code_is_the_fallback(category, code):
    assert category(code) == "Shopping"


@pytest.mark.parametrize("code", [None, "", float("nan"), "ZZZZ"])
def test_anything_else_is_uncategorised(category, code):
    assert category(code) == "Uncategorised"
