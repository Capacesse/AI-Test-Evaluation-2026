"""Test plan, section 3: the six category rules in ABOUT.md, in order."""

import pytest

from helpers import import_statement, new_database, statement, stored_categories
from core.categoriser import categorise
from core.loader import build_code_cache
from dashboard.data import load_all_transactions

UNKNOWN = "QWERTY TRADING"        # no rule knows this shop

TWO_WAY = ["ICT", "GR", "GRP", "GRS", "GRC", "GRB", "IBG", "DCR", "DCRT", "PAY"]
CASH = ["AWL", "WDL", "ATM", "NWL", "C-WDL"]


@pytest.fixture(scope="module")
def codes(tmp_path_factory):
    """The categories of the bank's own transaction codes."""
    conn = new_database(tmp_path_factory.mktemp("codes") / "codes.db")
    yield build_code_cache(conn)
    conn.close()


# ── Each rule on its own ───────────────────────────────────────────────────

@pytest.mark.parametrize("code", CASH)
def test_rule_1_cash_codes(codes, code):
    assert categorise(code, UNKNOWN, -50.0, codes) == "Cash Withdrawals"


@pytest.mark.parametrize("code", TWO_WAY)
def test_rule_2_two_way_codes_follow_the_sign(codes, code):
    assert categorise(code, UNKNOWN, 50.0, codes) == "Income"
    assert categorise(code, UNKNOWN, 0.01, codes) == "Income"
    assert categorise(code, UNKNOWN, -50.0, codes) == "PayNow & FAST"
    assert categorise(code, UNKNOWN, -0.01, codes) == "PayNow & FAST"


@pytest.mark.parametrize("code, category", [
    ("AIA", "Insurance"),               # the example in ABOUT.md
    ("ITR", "Transfers"),               # these two are in the sample file
    ("INT", "Income"),
    ("SPS", "Utilities"),
    ("NUS", "Education"),
    ("NKF", "Donations"),
])
def test_rule_3_codes_that_decide_alone(codes, code, category):
    assert categorise(code, UNKNOWN, -50.0, codes) == category
    assert categorise(code, UNKNOWN, 50.0, codes) == category


@pytest.mark.parametrize("description, category", [
    ("SPOTIFY", "Subscriptions"),       # the example in ABOUT.md
    ("spotify premium", "Subscriptions"),
    ("KOPITIAM BEDOK", "Food & Drink"),
    ("COMFORT DELGRO TAXI", "Transport"),
    ("WATSONS", "Health & Wellness"),
    ("SINGAPORE POWER SERVICES", "Utilities"),
    ("IKEA TAMPINES", "Shopping"),
    ("GOLDEN VILLAGE", "Entertainment"),
    ("COURSERA", "Education"),
    ("INTERACTIVE BROKERS", "Investments"),
    ("TOP-UP TO PAYLAH! : 91234567", "Transfers"),
])
def test_rule_4_known_merchants(codes, description, category):
    assert categorise(None, description, -10.0, codes) == category
    assert categorise("QQQ", description, -10.0, codes) == category


@pytest.mark.parametrize("description, category", [
    ("GRAB", "Transport"), ("GRAB FOOD", "Food & Drink"),
    ("AMAZON SG", "Shopping"), ("AMAZON PRIME", "Subscriptions"),
])
def test_rule_4_prefers_the_more_exact_merchant(codes, description, category):
    assert categorise(None, description, -10.0, codes) == category


@pytest.mark.parametrize("code", ["POS", "MST", "NETS", "BAT"])
def test_rule_5_general_codes_are_the_fallback(codes, code):
    assert categorise(code, UNKNOWN, -10.0, codes) == "Shopping"


@pytest.mark.parametrize("code", ["QQQ", None, "", float("nan")])
def test_rule_6_anything_else_is_uncategorised(codes, code):
    assert categorise(code, UNKNOWN, -10.0, codes) == "Uncategorised"
    assert categorise(code, UNKNOWN, 10.0, codes) == "Uncategorised"


# ── When two rules fit, the earlier one wins ───────────────────────────────

@pytest.mark.parametrize("code, description, amount, category", [
    pytest.param("AWL", "SPOTIFY", -10.0, "Cash Withdrawals", id="1 before 4"),
    pytest.param("WDL", "KOPITIAM", -10.0, "Cash Withdrawals", id="1 before 4, other code"),
    pytest.param("ATM", UNKNOWN, -10.0, "Cash Withdrawals", id="1 before 3"),
    pytest.param("ICT", "SPOTIFY", -10.0, "PayNow & FAST", id="2 before 4, out"),
    pytest.param("ICT", "SPOTIFY", 10.0, "Income", id="2 before 4, in"),
    pytest.param("GRS", UNKNOWN, -10.0, "PayNow & FAST", id="2 before 3, out"),    # GRS is Payroll
    pytest.param("GRB", UNKNOWN, 10.0, "Income", id="2 before 3, in"),             # GRB is GrabTaxi
    pytest.param("AIA", "SPOTIFY", -10.0, "Insurance", id="3 before 4"),
    pytest.param("POS", "SPOTIFY", -10.0, "Subscriptions", id="4 before 5"),
])
def test_the_earlier_rule_wins(codes, code, description, amount, category):
    assert categorise(code, description, amount, codes) == category


# ── The same rules after an import ─────────────────────────────────────────

def test_an_imported_statement_gets_the_right_categories(tmp_path):
    conn = new_database(tmp_path / "test.db")
    import_statement(conn, statement(
        ("01/02/2025", "CASH POINT", "50.00", "", "AWL"),
        ("02/02/2025", "SAM LEE", "20.00", "", "ICT"),
        ("03/02/2025", "ALEX LIM", "", "20.00", "ICT"),
        ("04/02/2025", "MY POLICY", "80.00", "", "AIA"),
        ("05/02/2025", "SPOTIFY", "9.99", "", "MST"),
        ("06/02/2025", UNKNOWN, "15.00", "", "POS"),
        ("07/02/2025", "ZXCVB", "15.00", "", "QQQ"),
        ("08/02/2025", "ASDFG", "15.00", "", ""),
        ("09/02/2025", "lower case code", "15.00", "", "awl"),
    ))
    assert stored_categories(conn) == {
        "CASH POINT": "Cash Withdrawals", "SAM LEE": "PayNow & FAST", "ALEX LIM": "Income",
        "MY POLICY": "Insurance", "SPOTIFY": "Subscriptions", UNKNOWN: "Shopping",
        "ZXCVB": "Uncategorised", "ASDFG": "Uncategorised", "LOWER CASE CODE": "Cash Withdrawals",
    }
    conn.close()


@pytest.mark.parametrize("first, second", [
    pytest.param(("", "45.50"), ("30.00", ""), id="received first"),
    pytest.param(("30.00", ""), ("", "45.50"), id="paid first"),
])
def test_one_person_can_both_pay_and_be_paid(tmp_path, first, second):
    """Two-way codes depend on each transaction, not on the person's first one."""
    conn = new_database(tmp_path / "test.db")
    import_statement(conn, statement(
        ("15/02/2025", "JOHN TAN", *first, "ICT"), ("16/02/2025", "JOHN TAN", *second, "ICT")))
    conn.close()
    df = load_all_transactions(str(tmp_path / "test.db"))
    assert dict(zip(df["amount"], df["category"])) == {45.50: "Income", -30.00: "PayNow & FAST"}


# ── Known faults (see the note in test_merchants.py) ───────────────────────

@pytest.mark.xfail(strict=True, reason="A shop keeps the category of its first transaction")
def test_fault_cash_from_a_shop_already_seen_is_a_cash_withdrawal(tmp_path):
    conn = new_database(tmp_path / "test.db")
    import_statement(conn, statement(
        ("01/02/2025", "7-ELEVEN", "5.00", "", "POS"), ("02/02/2025", "7-ELEVEN", "50.00", "", "AWL")))
    conn.close()
    df = load_all_transactions(str(tmp_path / "test.db"))
    assert dict(zip(df["amount"], df["category"]))[-50.00] == "Cash Withdrawals"


@pytest.mark.xfail(strict=True, reason='Short keywords match inside other words: "esso", "ntu"')
def test_fault_part_of_a_word_is_not_a_known_merchant(codes):
    found = {name: categorise("POS", name, -5.0, codes) for name in ("ESPRESSO LAB", "CENTURY SQUARE")}
    assert found == {"ESPRESSO LAB": "Shopping", "CENTURY SQUARE": "Shopping"}
