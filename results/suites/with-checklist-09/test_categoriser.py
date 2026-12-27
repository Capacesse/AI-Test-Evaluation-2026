"""The category rules from ABOUT.md, with the bank's real code list: core/categoriser.py."""

import pytest

from helpers import connect, create_database
from core.categoriser import categorise
from core.loader import build_code_cache


@pytest.fixture(scope="module")
def codes(tmp_path_factory):
    db = tmp_path_factory.mktemp("codes") / "codes.db"
    create_database(db)
    conn = connect(db)
    yield build_code_cache(conn)
    conn.close()


@pytest.mark.parametrize("code", ["AWL", "WDL", "ATM"])
@pytest.mark.parametrize("description, amount", [("ATM WITHDRAWAL", -100), ("SPOTIFY", -100), ("REVERSAL", 100)])
def test_rule_1_cash_codes_come_before_everything(codes, code, description, amount):
    assert categorise(code, description, amount, codes) == "Cash Withdrawals"


@pytest.mark.parametrize("code", ["ICT", "IBG"])
@pytest.mark.parametrize("description", ["JOHN TAN", "SPOTIFY"])
def test_rule_2_two_way_codes_depend_on_the_sign(codes, code, description):
    assert categorise(code, description, 0.01, codes) == "Income"
    assert categorise(code, description, -0.01, codes) == "PayNow & FAST"


@pytest.mark.parametrize("code, category", [
    ("AIA", "Insurance"), ("ITR", "Transfers"), ("INT", "Income"), ("INV", "Investments"),
])
def test_rule_3_some_codes_decide_alone(codes, code, category):
    assert categorise(code, "ZZYZX", -10, codes) == category
    assert categorise(code, "SPOTIFY", -10, codes) == category


@pytest.mark.parametrize("description, category", [
    ("spotify", "Subscriptions"),
    ("SPOTIFY P1D2E3F4 SI SGP 03JAN", "Subscriptions"),
    ("Netflix.com", "Subscriptions"),
    ("GOOGLE*YOUTUBEPREMIUM", "Subscriptions"),
    ("GRAB* GPC-000000000000", "Transport"),
    ("GRAB*FOOD", "Food & Drink"),
    ("GRAB FOOD", "Food & Drink"),
    ("FP*FOOD PANDA", "Food & Drink"),
    ("NTUC FAIRPRICE", "Food & Drink"),
    ("STUFF'D", "Food & Drink"),
    ("WATSONS", "Health & Wellness"),
    ("SINGAPORE POWER SERVICES", "Utilities"),
    ("SHOPEE", "Shopping"),
    ("AMAZON PRIME", "Subscriptions"),
    ("AMAZON SG", "Shopping"),
    ("GOLDEN VILLAGE", "Entertainment"),
    ("COURSERA", "Education"),
    ("INTERACTIVE BROKERS", "Investments"),
    ("TOP-UP TO PAYLAH! : 91234567", "Transfers"),
    ("SALARY CREDIT JAN 2025", "Income"),
])
def test_rule_4_a_known_merchant_comes_before_a_general_or_missing_code(codes, description, category):
    for code in ("POS", "MST", "BAT", None, "", float("nan"), "NOSUCHCODE"):
        assert categorise(code, description, -10, codes) == category


@pytest.mark.parametrize("code", ["POS", "MST", "BAT", "NETS"])
def test_rule_5_a_general_code_is_the_fallback(codes, code):
    assert categorise(code, "ZZYZX TRADING", -10, codes) == "Shopping"


@pytest.mark.parametrize("code", [None, "", float("nan"), "NOSUCHCODE"])
def test_rule_6_anything_else_is_uncategorised(codes, code):
    assert categorise(code, "ZZYZX TRADING", -10, codes) == "Uncategorised"
