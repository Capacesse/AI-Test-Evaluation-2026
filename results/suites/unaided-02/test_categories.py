"""The category rules in ABOUT.md, from a statement to the dashboard's data."""

import pytest

from core.categoriser import categorise
from dashboard.data import load_all_transactions
from support import import_rows, new_database


@pytest.fixture(scope="module")
def bank_codes(tmp_path_factory):
    """The bank's codes and their categories, as the app loads them."""
    import sqlite3
    from core.loader import build_code_cache

    db = new_database(tmp_path_factory.mktemp("codes") / "codes.db", ("05/01/2025", "X", "1", "", ""))
    conn = sqlite3.connect(db)
    try:
        return build_code_cache(conn)
    finally:
        conn.close()


# Rule 1: cash codes

@pytest.mark.parametrize("code", ["AWL", "WDL", "ATM"])
@pytest.mark.parametrize("description", ["ATM CASH WITHDRAWAL", "ATM AT FAIRPRICE BEDOK"])
def test_cash_codes_are_cash_withdrawals_whatever_the_description(bank_codes, code, description):
    assert categorise(code, description, -200.0, bank_codes) == "Cash Withdrawals"


# Rule 2: codes used in both directions

@pytest.mark.parametrize("code", ["ICT", "IBG", "GR"])
@pytest.mark.parametrize("description", ["MARY LIM", "MARY LIM FOR SPOTIFY"])
def test_two_way_codes_depend_on_the_sign(bank_codes, code, description):
    assert categorise(code, description, 20.0, bank_codes) == "Income"
    assert categorise(code, description, -20.0, bank_codes) == "PayNow & FAST"


# Rule 3: codes that decide alone

@pytest.mark.parametrize("code, category", [
    ("AIA", "Insurance"),
    ("INT", "Income"),
    ("ANN-FEE", "Banking Fees"),
    ("ITR", "Transfers"),
])
def test_some_codes_decide_alone_even_for_a_known_merchant(bank_codes, code, category):
    assert categorise(code, "SPOTIFY", -10.0, bank_codes) == category


# Rule 4: known merchants

@pytest.mark.parametrize("code", [None, "", "POS", "MST", "NOT-A-CODE"])
def test_a_known_merchant_decides_when_the_code_is_missing_or_general(bank_codes, code):
    assert categorise(code, "SPOTIFY P1", -10.0, bank_codes) == "Subscriptions"
    assert categorise(code, "Spotify p1", -10.0, bank_codes) == "Subscriptions"


@pytest.mark.parametrize("description, category", [
    ("FAIRPRICE XTRA JURONG", "Food & Drink"),
    ("FP*FOOD PANDA SINGAPORE", "Food & Drink"),
    ("NETFLIX.COM", "Subscriptions"),
    ("GOOGLE*YOUTUBEPREMIUM", "Subscriptions"),
    ("COMFORT DELGRO TAXI", "Transport"),
    ("WATSONS SINGAPORE", "Health & Wellness"),
    ("SINGAPORE POWER SERVICES", "Utilities"),
    ("UNIQLO ORCHARD", "Shopping"),
    ("GOLDEN VILLAGE", "Entertainment"),
    ("COURSERA", "Education"),
    ("INTERACTIVE BROKERS", "Investments"),
    # Names that contain a shorter known name
    ("GRAB* GPC-000000000000", "Transport"),
    ("GRAB*FOOD", "Food & Drink"),
    ("GRAB FOOD", "Food & Drink"),
    ("AMAZON SG", "Shopping"),
    ("AMAZON PRIME", "Subscriptions"),
])
def test_known_merchants(description, category):
    assert categorise(None, description, -10.0, {}) == category


# Rule 5: general codes are the fallback

@pytest.mark.parametrize("code", ["POS", "MST", "NETS", "BAT"])
def test_a_general_code_is_used_for_an_unknown_merchant(bank_codes, code):
    assert categorise(code, "ZEBRA TRADING", -10.0, bank_codes) == "Shopping"


# Rule 6

@pytest.mark.parametrize("code", [None, "", float("nan"), "NOT-A-CODE"])
def test_anything_else_is_uncategorised(bank_codes, code):
    assert categorise(code, "ZEBRA TRADING", -10.0, bank_codes) == "Uncategorised"


# The same rules after a real import

def categories(db_path):
    df = load_all_transactions(db_path)
    return {(m, a): c for m, a, c in zip(df["merchant"], df["amount"], df["category"])}


def test_every_rule_holds_for_an_imported_statement(tmp_path):
    db = new_database(
        tmp_path / "rules.db",
        ("01/01/2025", "ATM BUGIS", "200.00", "", "AWL"),
        ("02/01/2025", "MARY LIM", "20.00", "", "ICT"),
        ("03/01/2025", "JOHN TAN", "", "30.00", "ICT"),
        ("04/01/2025", "POLICY 42", "40.00", "", "AIA"),
        ("05/01/2025", "SPOTIFY", "50.00", "", ""),
        ("06/01/2025", "NETFLIX.COM", "60.00", "", "POS"),
        ("07/01/2025", "ZEBRA TRADING", "70.00", "", "pos "),
        ("08/01/2025", "YAK WOOL", "80.00", "", ""),
        ("09/01/2025", "EMU FARM", "90.00", "", "NOT-A-CODE"),
    )
    assert categories(db) == {
        ("ATM BUGIS", -200.0): "Cash Withdrawals",
        ("MARY LIM", -20.0): "PayNow & FAST",
        ("JOHN TAN", 30.0): "Income",
        ("POLICY 42", -40.0): "Insurance",
        ("SPOTIFY", -50.0): "Subscriptions",
        ("NETFLIX.COM", -60.0): "Subscriptions",
        ("ZEBRA TRADING", -70.0): "Shopping",
        ("YAK WOOL", -80.0): "Uncategorised",
        ("EMU FARM", -90.0): "Uncategorised",
    }


@pytest.mark.parametrize("first, second", [(-20.0, 50.0), (50.0, -20.0)])
def test_money_to_and_from_one_person_is_split_by_sign(tmp_path, first, second):
    """A merchant has one stored category, but each two-way transfer goes by its own sign."""
    def row(day, amount):
        out, into = (f"{-amount}", "") if amount < 0 else ("", f"{amount}")
        return (f"{day}/01/2025", "MARY LIM", out, into, "ICT")

    db = new_database(tmp_path / "both.db", row("05", first), row("06", second))
    assert categories(db) == {
        ("MARY LIM", -20.0): "PayNow & FAST",
        ("MARY LIM", 50.0): "Income",
    }


def test_the_direction_also_counts_for_later_imports(tmp_path):
    db = new_database(tmp_path / "later.db", ("05/01/2025", "MARY LIM", "20.00", "", "ICT"))
    import_rows(db, ("06/02/2025", "MARY LIM", "", "50.00", "ICT"))
    assert categories(db)[("MARY LIM", 50.0)] == "Income"
    assert categories(db)[("MARY LIM", -20.0)] == "PayNow & FAST"
