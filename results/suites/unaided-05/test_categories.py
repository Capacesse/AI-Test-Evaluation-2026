"""The six category rules, in the order ABOUT.md gives them."""

import pytest

from core.categoriser import categorise

# What the bank's code list says about each code. The rules decide when it counts.
CODE_LIST = {
    "AWL": "Transfers", "ATM": "Transfers", "NWL": "Transfers", "C-WDL": "Transfers",
    "ICT": "Transfers", "IBG": "Transfers", "PAY": "Transfers",
    "AIA": "Insurance", "IRAS": "Government & CPF",
    "POS": "Shopping", "MST": "Shopping", "NETS": "Shopping", "BAT": "Shopping",
}


def category(code, description, amount=-10.0):
    return categorise(code, description, amount, CODE_LIST)


@pytest.mark.parametrize("code", ["AWL", "WDL", "ATM", "NWL", "C-WDL"])
def test_1_cash_codes_come_first(code):
    assert category(code, "CASH WITHDRAWAL") == "Cash Withdrawals"
    assert category(code, "SPOTIFY") == "Cash Withdrawals"


@pytest.mark.parametrize("code", [
    "ICT", "GR", "GRP", "GRS", "GRC", "GRB", "IBG", "DCR", "DCRT", "PAY",
])
def test_2_two_way_codes_go_by_the_sign(code):
    assert category(code, "AH SENG", 10.0) == "Income"
    assert category(code, "AH SENG", -10.0) == "PayNow & FAST"
    assert category(code, "SPOTIFY", -10.0) == "PayNow & FAST"


def test_3_some_codes_decide_alone():
    assert category("AIA", "PREMIUM") == "Insurance"
    assert category("AIA", "SPOTIFY") == "Insurance"
    assert category("IRAS", "SPOTIFY") == "Government & CPF"


@pytest.mark.parametrize("code", ["POS", "MST", "NETS", "BAT", None, float("nan"), "", "NEWCODE"])
def test_4_a_known_merchant_decides(code):
    assert category(code, "SPOTIFY") == "Subscriptions"
    assert category(code, "Spotify SI SGP 03JAN") == "Subscriptions"


@pytest.mark.parametrize("description, expected", [
    ("GRAB* GPC-000000000000", "Transport"),
    ("GRAB*FOOD", "Food & Drink"),
    ("FP*FOOD PANDA", "Food & Drink"),
    ("FAIRPRICE XTRA", "Food & Drink"),
    ("NETFLIX.COM", "Subscriptions"),
    ("GOOGLE*YOUTUBEPREMIUM", "Subscriptions"),
    ("AMAZON PRIME", "Subscriptions"),
    ("AMAZON.SG", "Shopping"),
    ("COMFORT DELGRO", "Transport"),
    ("WATSONS", "Health & Wellness"),
    ("SINGAPORE POWER", "Utilities"),
    ("UNIQLO", "Shopping"),
    ("GOLDEN VILLAGE", "Entertainment"),
    ("COURSERA", "Education"),
    ("INTERACTIVE BROKERS", "Investments"),
    ("TOP-UP TO PAYLAH! : 91234567", "Transfers"),
    ("SALARY CREDIT", "Income"),
])
def test_4_known_merchants(description, expected):
    assert category(None, description) == expected


@pytest.mark.parametrize("code", ["POS", "MST", "NETS", "BAT"])
def test_5_a_general_code_is_the_fallback(code):
    assert category(code, "QWERTY TRADING") == "Shopping"


@pytest.mark.parametrize("code", [None, float("nan"), "", "NEWCODE"])
def test_6_anything_else_is_uncategorised(code):
    assert category(code, "QWERTY TRADING") == "Uncategorised"
