"""The category rules in ABOUT.md, in their order, with the bank's real codes."""

import sqlite3

import pytest
from helpers import build_database

from core.categoriser import MERCHANT_CATEGORY_MAP, categorise
from core.loader import build_code_cache


@pytest.fixture(scope="module")
def database(tmp_path_factory):
    path = build_database(tmp_path_factory.mktemp("codes") / "finance.db", "05/01/2025,SHOP,1.00,,POS")
    conn = sqlite3.connect(path)
    yield conn
    conn.close()


@pytest.fixture(scope="module")
def codes(database):
    return build_code_cache(database)


# --- Rule 1: cash withdrawal codes -----------------------------------------

@pytest.mark.parametrize("code", ["AWL", "WDL", "ATM"])
@pytest.mark.parametrize("description", ["ATM CASH WITHDRAWAL", "SPOTIFY", "SOMETHING ELSE"])
def test_cash_codes_win_over_everything(code, description, codes):
    assert categorise(code, description, -50.0, codes) == "Cash Withdrawals"


# --- Rule 2: codes used in both directions ---------------------------------

@pytest.mark.parametrize("code", ["ICT", "IBG", "PAY"])
@pytest.mark.parametrize("description", ["JOHN TAN", "SPOTIFY"])
def test_two_way_codes_depend_on_the_sign(code, description, codes):
    assert categorise(code, description, 50.0, codes) == "Income"
    assert categorise(code, description, -50.0, codes) == "PayNow & FAST"


# --- Rule 3: codes that decide alone ---------------------------------------

@pytest.mark.parametrize("code, category", [
    ("AIA", "Insurance"),
    ("GEL", "Insurance"),
    ("INT", "Income"),
    ("SAL", "Income"),
    ("DIV", "Income"),
    ("ITR", "Transfers"),
    ("SC", "Banking Fees"),
    ("HDB", "Government & CPF"),
    ("NTU", "Education"),
    ("KKH", "Health & Wellness"),
    ("CL", "Loans & Mortgage"),
    ("DNT", "Donations"),
    ("FD", "Investments"),
])
@pytest.mark.parametrize("description", ["SPOTIFY", "SOMETHING ELSE"])
def test_some_codes_decide_the_category_alone(code, category, description, codes):
    assert categorise(code, description, -50.0, codes) == category


def test_codes_that_share_a_line_in_the_bank_file_are_both_known(codes):
    # "ALEX / ALX" is one line in the bank's list and means two codes.
    assert codes["ALEX"] == codes["ALX"] == "Health & Wellness"


# --- Rule 4: known merchants -----------------------------------------------

@pytest.mark.parametrize("description, category", [
    ("FAIRPRICE XTRA JURONG", "Food & Drink"),
    ("SHENG SIONG SUPERMARKET", "Food & Drink"),
    ("COLD STORAGE", "Food & Drink"),
    ("FP*FOOD PANDA SINGAPORE", "Food & Drink"),
    ("DELIVEROO", "Food & Drink"),
    ("MCDONALD'S", "Food & Drink"),
    ("STARBUCKS COFFEE", "Food & Drink"),
    ("TOAST BOX", "Food & Drink"),
    ("YA KUN KAYA TOAST", "Food & Drink"),
    ("KOPITIAM", "Food & Drink"),
    ("KFC", "Food & Drink"),
    ("SPOTIFY", "Subscriptions"),
    ("NETFLIX.COM", "Subscriptions"),
    ("APPLE.COM/BILL", "Subscriptions"),
    ("GOOGLE*YOUTUBEPREMIUM", "Subscriptions"),
    ("DISNEYPLUS", "Subscriptions"),
    ("OPENAI CHATGPT", "Subscriptions"),
    ("DROPBOX", "Subscriptions"),
    ("GRAB* GPC-000000000000", "Transport"),
    ("COMFORT DELGRO TAXI", "Transport"),
    ("CDG TAXI", "Transport"),
    ("GOJEK", "Transport"),
    ("TRANSITLINK", "Transport"),
    ("EZ-LINK TOP UP", "Transport"),
    ("SBS TRANSIT", "Transport"),
    ("SMRT TRAINS", "Transport"),
    ("CALTEX", "Transport"),
    ("WATSONS SINGAPORE", "Health & Wellness"),
    ("GUARDIAN", "Health & Wellness"),
    ("BEDOK POLYCLINIC", "Health & Wellness"),
    ("ANYTIME FITNESS", "Health & Wellness"),
    ("ACTIVESG", "Health & Wellness"),
    ("SINGAPORE POWER SERVICES", "Utilities"),
    ("SP SERVICES", "Utilities"),
    ("STARHUB", "Utilities"),
    ("SINGTEL", "Utilities"),
    ("IKEA ALEXANDRA", "Shopping"),
    ("UNIQLO", "Shopping"),
    ("LAZADA", "Shopping"),
    ("SHOPEE", "Shopping"),
    ("HARVEY NORMAN", "Shopping"),
    ("TAOBAO", "Shopping"),
    ("GOLDEN VILLAGE", "Entertainment"),
    ("SHAW THEATRES", "Entertainment"),
    ("KARAOKE", "Entertainment"),
    ("COURSERA", "Education"),
    ("UDEMY", "Education"),
    ("KAPLAN", "Education"),
    ("INTERACTIVE BROKERS", "Investments"),
    ("TOP-UP TO PAYLAH!", "Transfers"),
    ("SALARY CREDIT JAN", "Income"),
    # The longer name decides when a merchant has several businesses.
    ("GRAB FOOD", "Food & Drink"),
    ("GRABFOOD", "Food & Drink"),
    ("GRAB SUBSCRIPTION", "Subscriptions"),
    ("AMAZON PRIME", "Subscriptions"),
    ("AMAZON", "Shopping"),
    ("NTUC UNITY", "Health & Wellness"),
])
def test_known_merchants(description, category, codes):
    # With no code, with a general code and with a code the bank does not list.
    for code in (None, "MST", "NOT-A-CODE"):
        assert categorise(code, description, -10.0, codes) == category


def test_merchant_names_match_in_any_case(codes):
    for name in ("spotify", "SPOTIFY", "Spotify Premium", "pay to spotify ab"):
        assert categorise(None, name, -10.0, codes) == "Subscriptions"


# --- Rules 5 and 6: general codes, then nothing ----------------------------

@pytest.mark.parametrize("code", ["POS", "MST", "NETS", "BAT"])
def test_general_codes_are_the_fallback(code, codes):
    assert categorise(code, "MYSTERY STALL", -10.0, codes) == "Shopping"


@pytest.mark.parametrize("code", [None, "", float("nan"), "NOT-A-CODE"])
def test_anything_else_is_uncategorised(code, codes):
    assert categorise(code, "MYSTERY STALL", -10.0, codes) == "Uncategorised"


# --- The merchant list the owner adds to -----------------------------------

def test_every_name_in_the_merchant_list_gives_its_own_category():
    """Fails if a new name can never match: it has capitals, or an earlier name covers it."""
    actual = {name: categorise(None, name, -10.0, {}) for name in MERCHANT_CATEGORY_MAP}
    assert actual == MERCHANT_CATEGORY_MAP


def test_the_merchant_list_only_uses_categories_the_dashboard_knows(database):
    """Fails on a misspelt category, which would otherwise appear as a new one."""
    known = {name for (name,) in database.execute("SELECT name FROM Categories")}
    assert set(MERCHANT_CATEGORY_MAP.values()) <= known
