"""Choosing a category: the six rules in ABOUT.md, in their order, with the bank's real codes."""

import sqlite3

import pytest

from support import PROJECT

from core.categoriser import MERCHANT_CATEGORY_MAP, categorise
from core.loader import build_code_cache, initialise_schema
from transaction_codes_loader import CATEGORY_RULES, parse_codes_file, seed_transaction_codes

CODES_FILE = PROJECT / "DBS Transaction Codes & Descriptions.txt"


@pytest.fixture(scope="module")
def conn():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    initialise_schema(conn)
    seed_transaction_codes(conn, parse_codes_file(str(CODES_FILE)))
    yield conn
    conn.close()


@pytest.fixture(scope="module")
def codes(conn):
    return build_code_cache(conn)


@pytest.fixture(scope="module")
def category_names(conn):
    return {name for (name,) in conn.execute("SELECT name FROM Categories")}


# ---------------------------------------------------------- the rules in order

@pytest.mark.parametrize("code", ["AWL", "WDL", "ATM"])
@pytest.mark.parametrize("description", ["ATM CASH", "SPOTIFY"])
def test_rule_1_cash_codes_are_cash_withdrawals(codes, code, description):
    assert categorise(code, description, -100.0, codes) == "Cash Withdrawals"


@pytest.mark.parametrize("code", ["ICT", "IBG", "PAY", "GRP", "DCR"])
@pytest.mark.parametrize("description", ["JOHN TAN", "SPOTIFY"])
def test_rule_2_two_way_codes_depend_on_the_sign(codes, code, description):
    assert categorise(code, description, 0.01, codes) == "Income"
    assert categorise(code, description, -0.01, codes) == "PayNow & FAST"


@pytest.mark.parametrize("code, category", [
    ("AIA", "Insurance"), ("INT", "Income"), ("SAL", "Income"), ("ITR", "Transfers"),
])
@pytest.mark.parametrize("description", ["SOMETHING", "SPOTIFY"])
def test_rule_3_some_codes_decide_alone(codes, code, category, description):
    assert categorise(code, description, -10.0, codes) == category


@pytest.mark.parametrize("code", [None, "", "POS", "MST", "NO SUCH CODE"])
@pytest.mark.parametrize("description, category", [
    ("SPOTIFY", "Subscriptions"), ("FOOD PANDA", "Food & Drink"), ("WATSONS", "Health & Wellness"),
])
def test_rule_4_a_known_merchant_decides(codes, code, description, category):
    assert categorise(code, description, -10.0, codes) == category


@pytest.mark.parametrize("code", ["POS", "MST", "NETS", "BAT"])
def test_rule_5_a_general_code_is_the_fallback(codes, code):
    assert categorise(code, "ZZZ TRADING", -10.0, codes) == "Shopping"


@pytest.mark.parametrize("code", [None, "", float("nan"), "NO SUCH CODE"])
def test_rule_6_anything_else_is_uncategorised(codes, code):
    assert categorise(code, "ZZZ TRADING", -10.0, codes) == "Uncategorised"


# -------------------------------------------------------------- known merchants

@pytest.mark.parametrize("description, category", [
    ("MCDONALD'S JURONG", "Food & Drink"), ("FAIRPRICE XTRA", "Food & Drink"),
    ("SHENG SIONG", "Food & Drink"), ("KOPITIAM", "Food & Drink"), ("STARBUCKS", "Food & Drink"),
    ("NETFLIX.COM", "Subscriptions"), ("GOOGLE*YOUTUBEPREMIUM", "Subscriptions"),
    ("APPLE.COM/BILL", "Subscriptions"), ("AMAZON PRIME", "Subscriptions"),
    ("GRAB* GPC-000000000000", "Transport"), ("GOJEK", "Transport"), ("COMFORT DELGRO", "Transport"),
    ("SMRT", "Transport"), ("SHELL", "Transport"),
    ("GUARDIAN", "Health & Wellness"), ("ANYTIME FITNESS", "Health & Wellness"),
    ("SINGTEL", "Utilities"), ("SP SERVICES", "Utilities"), ("SINGAPORE POWER", "Utilities"),
    ("IKEA", "Shopping"), ("SHOPEE", "Shopping"), ("AMAZON", "Shopping"),
    ("GOLDEN VILLAGE", "Entertainment"), ("COURSERA", "Education"),
    ("INTERACTIVE BROKERS", "Investments"), ("TOP-UP TO PAYLAH! : 91234567", "Transfers"),
    ("SALARY CREDIT", "Income"),
])
def test_known_merchants(codes, description, category):
    assert categorise(None, description, -10.0, codes) == category


@pytest.mark.parametrize("description", ["GRABFOOD", "GRAB FOOD", "GRAB*FOOD A-123"])
def test_food_from_grab_is_not_transport(codes, description):
    assert categorise(None, description, -10.0, codes) == "Food & Drink"


@pytest.mark.parametrize("description", ["spotify", "Spotify", "SPOTIFY P1D2E3F4", "PAYMENT TO SPOTIFY AB"])
def test_a_merchant_is_known_in_any_case_and_position(codes, description):
    assert categorise(None, description, -10.0, codes) == "Subscriptions"


# ------------------------------------------- mistakes when adding to the lists

def test_no_keyword_is_hidden_by_an_earlier_one():
    hidden = {
        keyword: found for keyword, category in MERCHANT_CATEGORY_MAP.items()
        if (found := categorise(None, keyword.upper(), -1.0, {})) != category
    }
    assert hidden == {}


def test_every_category_in_the_lists_exists_in_the_database(category_names):
    used = set(MERCHANT_CATEGORY_MAP.values()) | {category for _, category in CATEGORY_RULES}
    assert used - category_names == set()


# ------------------------------------------------------------- the bank's codes

def test_the_code_list_is_read_as_pairs(conn):
    codes = parse_codes_file(str(CODES_FILE))
    assert codes["ABHP"] == "Bill Payment to Abwin Hire Purchase"  # the first
    assert codes["UPI"] == "Debit Card Transaction"                # the last
    assert codes["ACO"] == codes["ACOE"] == "Cashier's Order Equivalent"  # written "ACO / ACOE"
    stored = conn.execute("SELECT COUNT(*) FROM TransactionCodes").fetchone()[0]
    assert stored > 700


def test_adding_the_codes_again_changes_nothing(conn):
    before = conn.execute("SELECT * FROM TransactionCodes ORDER BY code").fetchall()
    seed_transaction_codes(conn, parse_codes_file(str(CODES_FILE)))
    assert conn.execute("SELECT * FROM TransactionCodes ORDER BY code").fetchall() == before
