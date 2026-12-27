"""Cleaning merchant names, and sorting transactions into categories."""

import sqlite3

import pytest
from support import CARD, CODES_TXT, make_database, query, read, receive, spend, statement

from core.categoriser import (
    BIDIRECTIONAL_CODES,
    MERCHANT_CATEGORY_MAP,
    categorise,
)
from core.loader import initialise_schema
from transaction_codes_loader import CATEGORY_RULES, parse_codes_file, seed_transaction_codes


def merchant(description):
    return read(statement(spend("05/01/2025", description, "1.00")))["merchant_name"].iloc[0]


# --- Merchant names -----------------------------------------------------------------------

@pytest.mark.parametrize("description, expected", [
    # The three examples in ABOUT.md
    ("GRAB* GPC-000000000000 SI SGP 25MAR 5264-7110-0000-0000", "GRAB"),
    ("GOOGLE*YOUTUBEPREMIUM G. SGP 30NOV 5264-7110-0000-0000", "YOUTUBE PREMIUM"),
    ("FP*FOOD PANDA SINGAPORE SGP 22APR 5264-7110-0000-0000", "FOOD PANDA"),
    # Other shapes the bank uses
    ("GRAB* A-5X7YZ8QW SI SGP 01JAN 5264-7110-0000-0000", "GRAB"),
    ("GRAB*FOOD SI SGP 01JAN 5264-7110-0000-0000", "GRAB FOOD"),
    ("WATSONS SINGAPORE SI SGP 08JAN 5264-7110-0000-0000 000000", "WATSONS"),
    ("12345678 COFFEE BEAN", "COFFEE BEAN"),
    ("7-ELEVEN #1234 SG", "7-ELEVEN"),
    ("TOAST BOX SG", "TOAST BOX"),
    ("IKEA PTE LTD", "IKEA"),
    ("ACME   TOOLS", "ACME TOOLS"),
])
def test_merchant_name_is_cleaned(description, expected):
    assert merchant(description) == expected


@pytest.mark.parametrize("description, expected", [
    ("NTUC FAIRPRICE JURONG", "FAIRPRICE"),
    ("FAIRPRICE XTRA NEX", "FAIRPRICE"),
    ("FAIRPRICE FINEST", "FAIRPRICE"),
    ("MCDONALDS SINGAPORE", "MCDONALD'S"),
    ("MCDONALD S (S)", "MCDONALD'S"),
    ("COMFORTDELGRO TAXI", "COMFORT DELGRO"),
    ("CDG TAXI", "COMFORT DELGRO"),
    ("GRABFOOD", "GRAB FOOD"),
    ("GRAB RIDE", "GRAB TRANSPORT"),
    ("SP SERVICES", "SINGAPORE POWER"),
    ("APPLE.COM/BILL", "APPLE.COM"),
    ("AMZNPRIME SG", "AMAZON PRIME"),
])
def test_different_names_for_one_merchant_are_joined(description, expected):
    assert merchant(description) == expected


def test_one_shop_is_one_merchant_whatever_the_day_or_card():
    df = read(statement(
        spend("08/01/2025", f"WATSONS SINGAPORE SI SGP 08JAN {CARD} 000000", "1.00"),
        spend("19/12/2025", "WATSONS SINGAPORE SI SGP 19DEC 4111-2222-3333-4444 123456", "1.00"),
        spend("19/12/2025", "WATSONS SGP 18DEC 4111-2222-3333-4444", "1.00"),
    ))
    assert set(df["merchant_name"]) == {"WATSONS"}


# --- The order of the category rules ------------------------------------------------------

CODES = {
    "POS": "Shopping", "MST": "Shopping", "AIA": "Insurance", "ICT": "Transfers", "AWL": "Transfers",
    "ATM": "Transfers", "WDL": "Uncategorised", "IBG": "Transfers",
}


@pytest.mark.parametrize("code", ["AWL", "WDL", "ATM"])
def test_rule_1_cash_codes_win_over_everything(code):
    assert categorise(code, "SPOTIFY", -50.0, CODES) == "Cash Withdrawals"
    assert categorise(code, "ZZ UNKNOWN", -50.0, {}) == "Cash Withdrawals"


@pytest.mark.parametrize("code", sorted(BIDIRECTIONAL_CODES))
def test_rule_2_two_way_codes_follow_the_direction_of_the_money(code):
    for description in ("JOHN TAN", "SPOTIFY"):
        assert categorise(code, description, 0.01, CODES) == "Income"
        assert categorise(code, description, -0.01, CODES) == "PayNow & FAST"


def test_rule_2_covers_paynow_and_giro():
    assert {"ICT", "IBG"} <= BIDIRECTIONAL_CODES


def test_rule_3_a_deciding_code_wins_over_the_merchant():
    assert categorise("AIA", "SPOTIFY", -10.0, CODES) == "Insurance"
    assert categorise("AIA", "ZZ UNKNOWN", -10.0, CODES) == "Insurance"


@pytest.mark.parametrize("code", ["POS", "MST", "NOT-A-CODE", "", None, float("nan")])
def test_rule_4_a_known_merchant_wins_over_a_general_code(code):
    assert categorise(code, "Spotify P1D2E3F4", -10.0, CODES) == "Subscriptions"


def test_rule_5_a_general_code_is_the_fallback():
    assert categorise("POS", "ZZ UNKNOWN", -10.0, CODES) == "Shopping"


@pytest.mark.parametrize("code", ["NOT-A-CODE", "", None, float("nan")])
def test_rule_6_anything_else_is_uncategorised(code):
    assert categorise(code, "ZZ UNKNOWN", -10.0, CODES) == "Uncategorised"


@pytest.mark.parametrize("description, category", [
    ("FAIRPRICE XTRA", "Food & Drink"),
    ("FP*FOOD PANDA", "Food & Drink"),
    ("STARBUCKS", "Food & Drink"),
    ("NETFLIX.COM", "Subscriptions"),
    ("GOOGLE*YOUTUBEPREMIUM", "Subscriptions"),
    ("COMFORT DELGRO TAXI", "Transport"),
    ("WATSONS", "Health & Wellness"),
    ("SINGAPORE POWER SERVICES", "Utilities"),
    ("SHOPEE", "Shopping"),
    ("GOLDEN VILLAGE", "Entertainment"),
    ("NUS TUITION", "Education"),
    ("INTERACTIVE BROKERS", "Investments"),
    ("TOP-UP TO PAYLAH! : 91234567", "Transfers"),
    ("SALARY CREDIT", "Income"),
    # A longer name must win over the shorter one inside it
    ("GRAB", "Transport"),
    ("GRAB FOOD", "Food & Drink"),
    ("GRAB SUBSCRIPTION", "Subscriptions"),
    ("AMAZON", "Shopping"),
    ("AMAZON PRIME", "Subscriptions"),
])
def test_known_merchants(description, category):
    assert categorise(None, description, -10.0, {}) == category
    assert categorise(None, description.lower(), -10.0, {}) == category


def test_no_merchant_keyword_is_hidden_by_an_earlier_one():
    """The first match wins, so a new short keyword can quietly take over a longer one."""
    wrong = {
        keyword: (category, categorise(None, keyword, -1.0, {}))
        for keyword, category in MERCHANT_CATEGORY_MAP.items()
        if categorise(None, keyword, -1.0, {}) != category
    }
    assert wrong == {}


# --- The bank's own list of codes ---------------------------------------------------------

@pytest.fixture
def seeded():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    initialise_schema(conn)
    yield conn
    conn.close()


def code_categories(conn):
    return {
        row["code"]: row["name"]
        for row in conn.execute("SELECT code, name FROM TransactionCodes JOIN Categories USING (category_id)")
    }


def test_every_category_the_rules_can_give_exists(seeded):
    known = {row["name"] for row in seeded.execute("SELECT name FROM Categories")}
    used = set(MERCHANT_CATEGORY_MAP.values()) | {category for _, category in CATEGORY_RULES}
    used |= {"Income", "PayNow & FAST", "Cash Withdrawals", "Uncategorised"}
    assert used - known == set()


def test_bank_codes_are_loaded_with_their_category(seeded):
    seed_transaction_codes(seeded, parse_codes_file(str(CODES_TXT)))
    found = code_categories(seeded)
    assert len(found) > 900
    expected = {
        "AIA": "Insurance", "MNS": "Insurance", "GEL": "Insurance",
        "POS": "Shopping", "MST": "Shopping", "NETS": "Shopping",
        "SAL": "Income", "INT": "Income",
        "ITR": "Transfers",
        "INV": "Investments",
    }
    assert {code: found.get(code) for code in expected} == expected


def test_loading_the_bank_codes_again_changes_nothing(seeded):
    codes = parse_codes_file(str(CODES_TXT))
    seed_transaction_codes(seeded, codes)
    before = code_categories(seeded)
    seed_transaction_codes(seeded, codes)
    assert code_categories(seeded) == before


def test_code_list_format(tmp_path):
    listing = tmp_path / "codes.txt"
    listing.write_text(
        "Transaction Codes/Descriptions\nExplanation\n"
        "AIA\nBill Payment to AIA\n\n"
        "ACO / ACOE\nCashier's Order Equivalent\n"
        "SAL\nSalary\n",
        encoding="utf-8",
    )
    assert parse_codes_file(str(listing)) == {
        "AIA": "Bill Payment to AIA",
        "ACO": "Cashier's Order Equivalent",
        "ACOE": "Cashier's Order Equivalent",
        "SAL": "Salary",
    }


# --- From statement to stored category ----------------------------------------------------

def test_imported_transactions_get_their_category(tmp_path):
    db = make_database(tmp_path / "finance.db", statement(
        spend("01/01/2025", "ATM CASH", "50.00", "AWL"),
        spend("02/01/2025", "MARY LIM", "10.00", "ICT"),
        receive("03/01/2025", "ACME PAYROLL OFFICE", "900.00", "IBG"),
        spend("04/01/2025", "POLICY 123", "80.00", "aia"),
        spend("05/01/2025", "SPOTIFY", "10.00", "MST"),
        spend("06/01/2025", "ZZ BOUTIQUE", "30.00", "POS"),
        spend("07/01/2025", "ZZ MYSTERY", "5.00"),
        spend("08/01/2025", "ZZ ODD CODE", "5.00", "NOT-A-CODE"),
    ))
    assert dict(query(db, "SELECT description, category FROM v_transactions_full")) == {
        "ATM CASH": "Cash Withdrawals",
        "MARY LIM": "PayNow & FAST",
        "ACME PAYROLL OFFICE": "Income",
        "POLICY 123": "Insurance",
        "SPOTIFY": "Subscriptions",
        "ZZ BOUTIQUE": "Shopping",
        "ZZ MYSTERY": "Uncategorised",
        "ZZ ODD CODE": "Uncategorised",
    }
