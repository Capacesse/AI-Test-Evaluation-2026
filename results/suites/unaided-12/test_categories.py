"""The six category rules in ABOUT.md, using the bank's real list of transaction codes."""

import sqlite3
from contextlib import closing

import pytest

from core.bootstrap import ensure_database
from core.categoriser import categorise
from core.loader import build_code_cache


@pytest.fixture(scope="module")
def codes(tmp_path_factory):
    db = tmp_path_factory.mktemp("codes") / "finance.db"
    ensure_database(str(db))
    with closing(sqlite3.connect(db)) as conn:
        return build_code_cache(conn)


# Rule 1: cash withdrawal codes
@pytest.mark.parametrize("code", ["AWL", "WDL", "ATM"])
@pytest.mark.parametrize("description", ["ATM CASH WITHDRAWAL", "7-ELEVEN", "SPOTIFY"])
def test_cash_codes_are_cash_withdrawals(codes, code, description):
    assert categorise(code, description, -50.0, codes) == "Cash Withdrawals"


# Rule 2: codes used in both directions
@pytest.mark.parametrize("code", ["ICT", "IBG", "GR", "PAY"])
@pytest.mark.parametrize("description", ["JANE LIM", "SPOTIFY"])
def test_two_way_codes_depend_on_the_sign(codes, code, description):
    assert categorise(code, description, 20.0, codes) == "Income"
    assert categorise(code, description, -20.0, codes) == "PayNow & FAST"


# Rule 3: codes that decide alone
@pytest.mark.parametrize("code, category", [
    ("AIA", "Insurance"),
    ("SAL", "Income"),
    ("INT", "Income"),
    ("ITR", "Transfers"),
])
@pytest.mark.parametrize("description", ["UNKNOWN PLACE", "SPOTIFY"])
def test_a_specific_code_decides_before_the_merchant(codes, code, category, description):
    assert categorise(code, description, -10.0, codes) == category


# Rule 4: known merchants
@pytest.mark.parametrize("description, category", [
    ("SPOTIFY P1D2E3F4", "Subscriptions"),
    ("NETFLIX.COM", "Subscriptions"),
    ("STARBUCKS VIVOCITY", "Food & Drink"),
    ("NTUC FAIRPRICE", "Food & Drink"),
    ("GOJEK", "Transport"),
    ("COMFORT DELGRO TAXI", "Transport"),
    ("WATSONS SINGAPORE", "Health & Wellness"),
    ("SINGAPORE POWER SERVICES", "Utilities"),
    ("UNIQLO", "Shopping"),
    ("GOLDEN VILLAGE", "Entertainment"),
    ("COURSERA", "Education"),
    ("INTERACTIVE BROKERS", "Investments"),
    # A longer name wins over a shorter one inside it
    ("GRAB", "Transport"),
    ("GRAB*FOOD", "Food & Drink"),
    ("AMAZON", "Shopping"),
    ("AMAZON PRIME", "Subscriptions"),
    ("NTUC UNITY", "Health & Wellness"),
])
@pytest.mark.parametrize("code", ["POS", "MST", None, "NO-SUCH-CODE"])
def test_a_known_merchant_decides_before_a_general_code(codes, description, category, code):
    assert categorise(code, description, -10.0, codes) == category


def test_merchant_names_match_in_any_case(codes):
    assert categorise(None, "Spotify", -9.99, codes) == "Subscriptions"
    assert categorise(None, "spotify", -9.99, codes) == "Subscriptions"


# Rule 5: a general code is the fallback
@pytest.mark.parametrize("code", ["POS", "MST", "NETS"])
def test_a_general_code_at_an_unknown_merchant_is_shopping(codes, code):
    assert categorise(code, "UNKNOWN PLACE", -10.0, codes) == "Shopping"


# Rule 6: anything else
@pytest.mark.parametrize("code", [None, "", "NO-SUCH-CODE"])
def test_anything_else_is_uncategorised(codes, code):
    assert categorise(code, "UNKNOWN PLACE", -10.0, codes) == "Uncategorised"


def test_the_banks_code_list_is_read(codes):
    assert len(codes) > 900
    # "ACO / ACOE" is one entry in the bank's file and two codes
    assert codes["ACO"] == codes["ACOE"] == "Transfers"
