"""Choosing a category (test plan, section 3). Each case goes through a real import."""

import shutil

import pytest

from helpers import import_statement, new_database, query, statement
from transaction_codes_loader import parse_codes_file


@pytest.fixture(scope="module")
def empty_database(tmp_path_factory):
    return new_database(tmp_path_factory.mktemp("categories") / "empty.db")


@pytest.fixture
def category(empty_database, tmp_path):
    """category(description, code, amount) imports that one transaction and returns its category."""

    def import_one(description: str, code: str = "", amount: float = -10.00) -> str:
        db = shutil.copy(empty_database, tmp_path / "finance.db")
        money = f"{abs(amount):.2f}"
        out_and_in = (money, "") if amount < 0 else ("", money)
        assert import_statement(db, statement(("05/01/2025", description, *out_and_in, code))) == (1, 0)
        [(name,)] = query(
            db,
            "SELECT c.name FROM Transactions JOIN Merchants USING (merchant_id) "
            "JOIN Categories c USING (category_id)",
        )
        return name

    return import_one


# --- The six rules ------------------------------------------------------------

@pytest.mark.parametrize("code", ["AWL", "WDL", "ATM", "NWL", "C-WDL"])
def test_rule_1_cash_withdrawal_codes(category, code):
    assert category("BEDOK BRANCH", code) == "Cash Withdrawals"


@pytest.mark.parametrize("code", ["ICT", "GR", "GRP", "GRS", "GRC", "GRB", "IBG", "DCR", "DCRT", "PAY"])
def test_rule_2_two_way_codes_depend_on_the_sign(category, code):
    assert category("ALEX TAN", code, +0.01) == "Income"
    assert category("ALEX TAN", code, -0.01) == "PayNow & FAST"


@pytest.mark.parametrize("code, expected", [
    ("AIA", "Insurance"),
    ("INT", "Income"),
    ("DIV", "Income"),
    ("ITR", "Transfers"),
    ("SC", "Banking Fees"),
    ("FD", "Investments"),
    ("HL", "Loans & Mortgage"),
    ("CPF", "Government & CPF"),
    ("SPS", "Utilities"),
    ("SGH", "Health & Wellness"),
    ("NTU", "Education"),
    ("NKF", "Donations"),
    ("TLG", "Transport"),
    ("SCV", "Entertainment"),
    ("NEW", "Subscriptions"),
])
def test_rule_3_some_codes_decide_alone(category, code, expected):
    assert category("ZENITH", code) == expected


@pytest.mark.parametrize("description, expected", [
    ("spotify", "Subscriptions"),
    ("NETFLIX.COM", "Subscriptions"),
    ("AMAZON PRIME", "Subscriptions"),
    ("AMAZON", "Shopping"),
    ("H&M", "Shopping"),
    ("SHOPEE", "Shopping"),
    ("GRAB", "Transport"),
    ("GRAB FOOD", "Food & Drink"),
    ("GOJEK", "Transport"),
    ("SHELL", "Transport"),
    ("FAIRPRICE", "Food & Drink"),
    ("FOOD PANDA", "Food & Drink"),
    ("STARBUCKS", "Food & Drink"),
    ("WATSONS", "Health & Wellness"),
    ("GUARDIAN", "Health & Wellness"),
    ("SINGTEL", "Utilities"),
    ("STARHUB", "Utilities"),
    ("GOLDEN VILLAGE", "Entertainment"),
    ("COURSERA", "Education"),
    ("INTERACTIVE BROKERS", "Investments"),
])
@pytest.mark.parametrize("code", ["POS", "MST", ""])
def test_rule_4_a_known_merchant_name(category, description, expected, code):
    assert category(description, code) == expected


@pytest.mark.parametrize("code", ["POS", "MST", "NETS", "BAT"])
def test_rule_5_a_general_code_at_an_unknown_merchant(category, code):
    assert category("ZENITH", code) == "Shopping"


@pytest.mark.parametrize("code", ["QQQ", ""])
def test_rule_6_an_unknown_shop_with_an_unknown_code_or_none(category, code):
    assert category("ZENITH", code) == "Uncategorised"


# --- When two rules fit, the earlier one wins ---------------------------------

@pytest.mark.parametrize("code, amount, expected", [
    ("AWL", -10, "Cash Withdrawals"),    # rule 1 before 4 and 5
    ("AWL", +10, "Cash Withdrawals"),
    ("ICT", -10, "PayNow & FAST"),       # rule 2 before 4
    ("ICT", +10, "Income"),
    ("GRS", -10, "PayNow & FAST"),       # rule 2 before 3: the bank's list says "Payroll"
    ("AIA", -10, "Insurance"),           # rule 3 before 4
    ("POS", -10, "Subscriptions"),       # rule 4 before 5
    ("QQQ", -10, "Subscriptions"),       # rule 4 before 6
])
def test_the_earlier_rule_wins(category, code, amount, expected):
    assert category("SPOTIFY", code, amount) == expected


def test_a_code_in_lower_case_counts(category):
    assert category("ZENITH", "aia") == "Insurance"


# --- The bank's list of codes -------------------------------------------------

def test_a_line_with_several_codes_describes_each_of_them(tmp_path):
    codes = tmp_path / "codes.txt"
    codes.write_text(
        "Transaction Codes/Descriptions\nExplanation\n"
        "AIA\nBill Payment to AIA\n"
        "ACO / ACOE\nCashier's Order Equivalent\n",
        encoding="utf-8",
    )

    assert parse_codes_file(str(codes)) == {
        "AIA": "Bill Payment to AIA",
        "ACO": "Cashier's Order Equivalent",
        "ACOE": "Cashier's Order Equivalent",
    }
