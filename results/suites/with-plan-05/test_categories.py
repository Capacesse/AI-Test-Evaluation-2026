"""
Choosing a category: section 3 of TEST_PLAN.md.

The six rules are the ones numbered in ABOUT.md. The first half asks for one
category at a time. The second half imports a statement and reads the category
the dashboard would show.
"""

import sqlite3

import pytest

from core.categoriser import categorise
from core.loader import build_code_cache
from dashboard.data import load_all_transactions
from helpers import import_statement, known_bug, new_database, statement

UNKNOWN_SHOP = "BLOGGS BROTHERS"


@pytest.fixture(scope="module")
def category(tmp_path_factory):
    """category(code, description, amount), using the bank's own list of codes."""
    db = new_database(tmp_path_factory.mktemp("codes") / "finance.db")
    conn = sqlite3.connect(db)
    codes = build_code_cache(conn)
    conn.close()
    return lambda code, description=UNKNOWN_SHOP, amount=-10.00: categorise(
        code, description, amount, codes)


# -- rule 1: cash withdrawal codes ------------------------------------------

@pytest.mark.parametrize("code", ["AWL", "WDL", "ATM", "NWL", "C-WDL"])
def test_rule_1_cash_withdrawal_codes(category, code):
    assert category(code) == "Cash Withdrawals"


def test_rule_1_does_not_take_the_fee_for_a_withdrawal(category):
    assert category("AWF") == "Banking Fees"  # "ATM Withdrawal Fee"


# -- rule 2: codes used in both directions ----------------------------------

@pytest.mark.parametrize("code", ["ICT", "IBG", "GR", "GRP", "GRC", "GRS", "DCR", "DCRT", "PAY"])
@pytest.mark.parametrize("amount, expected", [
    (250.00, "Income"), (0.01, "Income"), (-0.01, "PayNow & FAST"), (-250.00, "PayNow & FAST"),
])
def test_rule_2_two_way_codes_follow_the_sign(category, code, amount, expected):
    assert category(code, amount=amount) == expected


def test_rule_2_leaves_one_way_codes_alone(category):
    # A funds transfer is a transfer whichever way it goes.
    assert category("ITR", amount=-10.00) == "Transfers"
    assert category("ITR", amount=10.00) == "Transfers"


# -- rule 3: codes that decide alone ----------------------------------------

@pytest.mark.parametrize("code, expected", [
    ("AIA", "Insurance"),
    ("INT", "Income"),              # Interest Earned
    ("ANN-FEE", "Banking Fees"),    # Annual Fee For Credit Facilities
    ("CPF", "Government & CPF"),    # Central Provident Fund Board
    ("AMK", "Donations"),           # Donation to AMKFSC Community Services
])
def test_rule_3_codes_that_decide_alone(category, code, expected):
    assert category(code) == expected


# -- rule 4: known merchants ------------------------------------------------

@pytest.mark.parametrize("description, expected", [
    ("SPOTIFY P1D2E3F4", "Subscriptions"),
    ("spotify", "Subscriptions"),
    ("KOPITIAM BEDOK", "Food & Drink"),
    ("COMFORT DELGRO TAXI", "Transport"),
    ("WATSONS SINGAPORE", "Health & Wellness"),
    ("SINGAPORE POWER SERVICES", "Utilities"),
    ("UNIQLO ION", "Shopping"),
    ("GOLDEN VILLAGE VIVO", "Entertainment"),
    ("NUS SCHOOL FEE", "Education"),
    # The more exact name wins over the shorter one inside it.
    ("GRAB", "Transport"),
    ("GRAB FOOD", "Food & Drink"),
    ("AMAZON SG", "Shopping"),
    ("AMAZON PRIME", "Subscriptions"),
])
@pytest.mark.parametrize("code", [None, "POS", "MST", "ZZZ"])
def test_rule_4_known_merchants(category, code, description, expected):
    assert category(code, description) == expected


@pytest.mark.parametrize("description", ["VENUS BEAUTY", "CENTURY SQUARE"])
@known_bug("a known name is also found inside a longer word, such as NUS in VENUS")
def test_rule_4_does_not_find_a_name_inside_another_word(category, description):
    assert category("POS", description) == "Shopping"


# -- rules 5 and 6: the fallbacks -------------------------------------------

@pytest.mark.parametrize("code", ["POS", "MST", "NETS", "BAT"])
def test_rule_5_general_code_at_an_unknown_shop(category, code):
    assert category(code) == "Shopping"


@pytest.mark.parametrize("code", ["ZZZ", None, ""])
def test_rule_6_unknown_shop_with_an_unknown_code_or_none(category, code):
    assert category(code) == "Uncategorised"


# -- two rules at once: the earlier one wins --------------------------------

@pytest.mark.parametrize("code, description, amount, expected", [
    pytest.param("AWL", "SPOTIFY", -10.00, "Cash Withdrawals", id="1 before 4"),
    pytest.param("ICT", "SPOTIFY", -10.00, "PayNow & FAST", id="2 before 4, paying"),
    pytest.param("ICT", "SPOTIFY", 10.00, "Income", id="2 before 4, receiving"),
    pytest.param("AIA", "SPOTIFY", -10.00, "Insurance", id="3 before 4"),
    pytest.param("POS", "SPOTIFY", -10.00, "Subscriptions", id="4 before 5"),
    pytest.param("BILL", "STARHUB", -10.00, "Utilities", id="4 when the code says nothing", marks=known_bug(
        "a known shop is Uncategorised when its code is on the bank's list without a category")),
])
def test_the_earlier_rule_wins(category, code, description, amount, expected):
    assert category(code, description, amount) == expected


# -- the category the dashboard shows ---------------------------------------

def shown(db) -> dict[str, str]:
    """{description: category} as the dashboard reads it."""
    df = load_all_transactions(db)
    return dict(zip(df["description"], df["category"]))


def test_one_imported_row_for_each_rule(tmp_path):
    db = new_database(tmp_path / "finance.db", statement(
        "01/01/2025,ATM BEDOK,100.00,,AWL",
        "02/01/2025,PAYNOW TO JOHN TAN,20.00,,ICT",
        "03/01/2025,PAYNOW FROM MEI LIM,,20.00,ICT",
        "04/01/2025,POLICY 1,88.00,,AIA",
        "05/01/2025,SPOTIFY,9.90,,POS",
        "06/01/2025,BLOGGS BROTHERS,5.00,,POS",
        "07/01/2025,SMITH AND SONS,5.00,,",
    ))
    assert shown(db) == {
        "ATM BEDOK": "Cash Withdrawals",
        "PAYNOW TO JOHN TAN": "PayNow & FAST",
        "PAYNOW FROM MEI LIM": "Income",
        "POLICY 1": "Insurance",
        "SPOTIFY": "Subscriptions",
        "BLOGGS BROTHERS": "Shopping",
        "SMITH AND SONS": "Uncategorised",
    }


@pytest.mark.parametrize("order", [["paid", "received"], ["received", "paid"]], ids=" then ".join)
def test_paying_and_being_paid_by_the_same_person(tmp_path, order):
    rows = {"paid": "02/01/2025,JOHN TAN,20.00,,ICT", "received": "03/01/2025,JOHN TAN,,35.00,ICT"}
    db = new_database(tmp_path / "finance.db")
    for which in order:
        import_statement(db, statement(rows[which]))
    df = load_all_transactions(db)
    assert dict(zip(df["amount"], df["category"])) == {-20.00: "PayNow & FAST", 35.00: "Income"}


@pytest.mark.parametrize("rows, expected", [
    pytest.param(["02/01/2025,BLOGGS BROTHERS,20.00,,POS", "03/01/2025,BLOGGS BROTHERS,,5.00,ICT"],
                 {-20.00: "Shopping", 5.00: "Income"}, id="bought, then refunded by PayNow"),
    pytest.param(["02/01/2025,BLOGGS BROTHERS,,5.00,ICT", "03/01/2025,BLOGGS BROTHERS,20.00,,POS"],
                 {-20.00: "Shopping", 5.00: "Income"}, id="refunded, then bought"),
    pytest.param(["02/01/2025,DBS BEDOK,20.00,,POS", "03/01/2025,DBS BEDOK,50.00,,AWL"],
                 {-20.00: "Shopping", -50.00: "Cash Withdrawals"}, id="bought, then withdrew cash"),
])
@known_bug("all of a merchant's transactions get the category of its first one")
def test_each_transaction_gets_its_own_category(tmp_path, rows, expected):
    db = new_database(tmp_path / "finance.db", statement(*rows))
    df = load_all_transactions(db)
    assert dict(zip(df["amount"], df["category"])) == expected
