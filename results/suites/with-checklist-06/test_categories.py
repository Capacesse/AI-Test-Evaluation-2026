"""Choosing a category: core/categoriser.py with the real DBS code list."""

import math
import sqlite3

import pytest
from finance_helpers import build_database, query

from core.categoriser import MERCHANT_CATEGORY_MAP, categorise
from core.loader import build_code_cache


@pytest.fixture(scope="module")
def database(tmp_path_factory):
    path = tmp_path_factory.mktemp("codes") / "finance.db"
    return build_database(path, ("05/01/2025", "ACME", "1", "", "POS"))


@pytest.fixture(scope="module")
def codes(database):
    conn = sqlite3.connect(database)
    conn.row_factory = sqlite3.Row
    yield build_code_cache(conn)
    conn.close()


@pytest.mark.parametrize("code", ["AWL", "WDL", "ATM", "NWL", "C-WDL"])
@pytest.mark.parametrize("description", ["ATM CASH", "SPOTIFY", "UNHEARD OF"])
def test_1_cash_codes_come_first(codes, code, description):
    assert categorise(code, description, -50.0, codes) == "Cash Withdrawals"


@pytest.mark.parametrize(
    "code", ["ICT", "IBG", "GR", "GRP", "GRS", "GRC", "GRB", "DCR", "DCRT", "PAY"]
)
@pytest.mark.parametrize("description", ["JOHN TAN", "SPOTIFY", "AIA"])
def test_2_two_way_codes_follow_the_sign(codes, code, description):
    assert categorise(code, description, 20.0, codes) == "Income"
    assert categorise(code, description, -20.0, codes) == "PayNow & FAST"


@pytest.mark.parametrize(
    "code, category", [("AIA", "Insurance"), ("ITR", "Transfers"), ("INT", "Income")]
)
@pytest.mark.parametrize("description", ["UNHEARD OF", "SPOTIFY"])
def test_3_some_codes_decide_alone(codes, code, category, description):
    assert categorise(code, description, -20.0, codes) == category


@pytest.mark.parametrize("code", ["POS", "MST", "NETS", "BAT", "ZZZ", "", None, math.nan])
@pytest.mark.parametrize("description", ["SPOTIFY AB", "spotify", "MY SPOTIFY PLAN"])
def test_4_a_known_merchant_beats_a_general_code(codes, code, description):
    assert categorise(code, description, -9.99, codes) == "Subscriptions"


@pytest.mark.parametrize("code", ["POS", "MST", "NETS", "BAT"])
def test_5_a_general_code_is_the_fallback(codes, code):
    assert categorise(code, "UNHEARD OF", -20.0, codes) == "Shopping"


@pytest.mark.parametrize("code", ["ZZZ", "", None, math.nan])
def test_6_anything_else_is_uncategorised(codes, code):
    assert categorise(code, "UNHEARD OF", -20.0, codes) == "Uncategorised"


@pytest.mark.parametrize(
    "description, category",
    [
        ("FAIRPRICE XTRA", "Food & Drink"),
        ("FP*FOOD PANDA", "Food & Drink"),
        ("MCDONALD'S", "Food & Drink"),
        ("GRAB FOOD", "Food & Drink"),
        ("GRAB*FOOD A-123", "Food & Drink"),
        ("GRAB* GPC-000", "Transport"),
        ("COMFORT DELGRO TAXI", "Transport"),
        ("NETFLIX.COM", "Subscriptions"),
        ("GOOGLE*YOUTUBEPREMIUM", "Subscriptions"),
        ("AMAZON PRIME", "Subscriptions"),
        ("AMAZON SG", "Shopping"),
        ("IKEA TAMPINES", "Shopping"),
        ("WATSONS", "Health & Wellness"),
        ("SINGAPORE POWER SERVICES", "Utilities"),
        ("GOLDEN VILLAGE", "Entertainment"),
        ("COURSERA", "Education"),
        ("INTERACTIVE BROKERS", "Investments"),
        ("TOP-UP TO PAYLAH! : 1", "Transfers"),
        ("SALARY CREDIT JAN", "Income"),
    ],
)
def test_well_known_merchants(codes, description, category):
    assert categorise(None, description, -20.0, codes) == category


def test_no_merchant_keyword_is_hidden_by_an_earlier_one():
    # The first keyword found wins, so "grab" placed above "grab food" would
    # silently turn meals into transport.
    wrong = {
        keyword: found
        for keyword, category in MERCHANT_CATEGORY_MAP.items()
        if (found := categorise(None, keyword.upper(), -1.0, {})) != category
    }
    assert wrong == {}


def test_every_category_a_rule_can_give_exists_in_the_database(database, codes):
    known = {name for (name,) in query(database, "SELECT name FROM Categories")}
    assert set(MERCHANT_CATEGORY_MAP.values()) <= known
    assert set(codes.values()) <= known
    assert {"Cash Withdrawals", "PayNow & FAST", "Income", "Uncategorised"} <= known
