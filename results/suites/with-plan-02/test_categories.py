"""
Categories: the six rules of ABOUT.md, in order.

1. cash codes, 2. two-way codes, 3. codes that decide alone, 4. known merchants,
5. general codes, 6. Uncategorised.
"""

import pytest

from core.categoriser import categorise
from helpers import import_statement, into, new_database, out, statement, stored

UNKNOWN_SHOP = "QXJ TRADING"
UNKNOWN_CODE = "ZZZ"

CASH_CODES = ["AWL", "WDL", "ATM", "NWL", "C-WDL"]
TWO_WAY_CODES = ["ICT", "IBG", "GR", "GRP", "GRS", "GRC", "GRB", "DCR", "DCRT", "PAY"]
GENERAL_CARD_CODES = ["POS", "MST", "NETS", "BAT"]


@pytest.fixture(scope="module")
def codes(tmp_path_factory):
    """Code -> category, read from the bank's list the way the app does it."""
    import sqlite3

    from core.loader import build_code_cache

    db = new_database(tmp_path_factory.mktemp("codes") / "f.db", out("05/01/2025", "ANY", "1.00"))
    conn = sqlite3.connect(db)
    try:
        return build_code_cache(conn)
    finally:
        conn.close()


# ---------------------------------------------------------------- rule 1: cash

@pytest.mark.parametrize("code", CASH_CODES)
@pytest.mark.parametrize("description", [UNKNOWN_SHOP, "KOPITIAM", "SPOTIFY"])
def test_cash_codes_win_over_everything(codes, code, description):
    assert categorise(code, description, -200.0, codes) == "Cash Withdrawals"


@pytest.mark.parametrize("code", ["AW", "ATMX", UNKNOWN_CODE, None])
def test_codes_that_only_resemble_cash_codes_are_not_cash(codes, code):
    assert categorise(code, "ATM AWL WDL", -200.0, codes) != "Cash Withdrawals"


# ---------------------------------------------------------------- rule 2: two-way codes

@pytest.mark.parametrize("code", TWO_WAY_CODES)
@pytest.mark.parametrize("description", [UNKNOWN_SHOP, "GRAB", "SPOTIFY"])
def test_two_way_codes_follow_the_sign_whoever_the_merchant_is(codes, code, description):
    assert categorise(code, description, 0.01, codes) == "Income"
    assert categorise(code, description, -0.01, codes) == "PayNow & FAST"


@pytest.mark.parametrize("amount", [50.0, -50.0])
def test_a_one_way_code_ignores_the_sign(codes, amount):
    assert categorise("ITR", UNKNOWN_SHOP, amount, codes) == "Transfers"


def test_one_person_can_be_income_and_payment(tmp_path):
    """The same name in both directions: each transaction is shown by its own sign."""
    db = new_database(
        tmp_path / "f.db",
        out("05/01/2025", "JOHN TAN", "40.00", "ICT"),
        into("06/01/2025", "JOHN TAN", "25.00", "ICT"),
        out("07/01/2025", "JOHN TAN", "10.00", "ICT"),
        into("08/01/2025", "MARY LEE", "5.00", "ICT"),
        out("09/01/2025", "MARY LEE", "6.00", "ICT"),
    )

    assert stored(db) == [
        ("2025-01-05", -40.00, "JOHN TAN", "PayNow & FAST"),
        ("2025-01-06", 25.00, "JOHN TAN", "Income"),
        ("2025-01-07", -10.00, "JOHN TAN", "PayNow & FAST"),
        ("2025-01-08", 5.00, "MARY LEE", "Income"),
        ("2025-01-09", -6.00, "MARY LEE", "PayNow & FAST"),
    ]


# ---------------------------------------------------------------- rule 3: codes that decide alone

@pytest.mark.parametrize("code, category", [
    ("AIA", "Insurance"),
    ("GEL", "Insurance"),
    ("INT", "Income"),
    ("SAL", "Income"),
    ("ITR", "Transfers"),
    ("SHB", "Utilities"),
    ("SGH", "Health & Wellness"),
    ("NTU", "Education"),
    ("NKF", "Donations"),
    ("HDB", "Government & CPF"),
    ("SHL", "Loans & Mortgage"),
    ("SC", "Banking Fees"),
    ("FD", "Investments"),
    ("TTS", "Health & Wellness"),   # "TTS / TTSH" is one line in the bank's list
    ("TTSH", "Health & Wellness"),
])
def test_a_specific_code_decides_even_for_a_known_merchant(codes, code, category):
    assert categorise(code, UNKNOWN_SHOP, -10.0, codes) == category
    assert categorise(code, "SPOTIFY", -10.0, codes) == category


@pytest.mark.parametrize("code", ["AI", "AIAX", "aia insurance"])
def test_a_code_must_match_in_full(codes, code):
    assert categorise(code, UNKNOWN_SHOP, -10.0, codes) == "Uncategorised"


# ---------------------------------------------------------------- rule 4: known merchants

@pytest.mark.parametrize("description, category", [
    ("SPOTIFY P1D2E3F4", "Subscriptions"),
    ("NETFLIX.COM", "Subscriptions"),
    ("GOOGLE*YOUTUBEPREMIUM G.", "Subscriptions"),
    ("GRAB* GPC-000000000000", "Transport"),
    ("COMFORT DELGRO TAXI", "Transport"),
    ("GOJEK", "Transport"),
    ("GRAB*FOOD", "Food & Drink"),          # not Transport, although "grab" is
    ("FP*FOOD PANDA", "Food & Drink"),
    ("NTUC FAIRPRICE", "Food & Drink"),     # not Education, although "ntu" is
    ("STARBUCKS VIVOCITY", "Food & Drink"),
    ("KOPITIAM", "Food & Drink"),
    ("WATSONS", "Health & Wellness"),
    ("GUARDIAN", "Health & Wellness"),
    ("SINGAPORE POWER", "Utilities"),
    ("SINGTEL", "Utilities"),
    ("AMAZON PRIME", "Subscriptions"),      # not Shopping, although "amazon" is
    ("AMAZON.SG", "Shopping"),
    ("UNIQLO", "Shopping"),
    ("H&M", "Shopping"),
    ("GOLDEN VILLAGE", "Entertainment"),
    ("COURSERA", "Education"),
    ("INTERACTIVE BROKERS", "Investments"),
])
@pytest.mark.parametrize("code", ["MST", UNKNOWN_CODE, None])
def test_a_known_merchant_decides_before_a_general_code(codes, code, description, category):
    assert categorise(code, description, -10.0, codes) == category
    assert categorise(code, description.lower(), -10.0, codes) == category


@pytest.mark.parametrize("description", ["SPOTLESS CLEANERS", "NET FLICKS", "GRUB HOUSE"])
def test_a_name_that_only_resembles_a_known_merchant_is_not_one(codes, description):
    assert categorise(None, description, -10.0, codes) == "Uncategorised"


# ---------------------------------------------------------------- rules 5 and 6: what is left

@pytest.mark.parametrize("code", GENERAL_CARD_CODES)
def test_a_general_code_is_the_fallback_for_an_unknown_shop(codes, code):
    assert categorise(code, UNKNOWN_SHOP, -10.0, codes) == "Shopping"


@pytest.mark.parametrize("code", [UNKNOWN_CODE, None, ""])
@pytest.mark.parametrize("amount", [10.0, -10.0])
def test_anything_else_is_uncategorised(codes, code, amount):
    assert categorise(code, UNKNOWN_SHOP, amount, codes) == "Uncategorised"


# ---------------------------------------------------------------- all six rules, through an import

def test_every_rule_through_an_import(tmp_path):
    rows = [
        (out("01/01/2025", "KOPITIAM ATM", "200.00", "awl"), "Cash Withdrawals"),
        (into("02/01/2025", "GRAB REFUND FROM ANN", "8.00", "ict"), "Income"),
        (out("03/01/2025", "ANN", "8.00", "ict"), "PayNow & FAST"),
        (out("04/01/2025", "NETFLIX POLICY", "90.00", "aia"), "Insurance"),
        (out("05/01/2025", "SPOTIFY", "9.99", "pos"), "Subscriptions"),
        (out("06/01/2025", "UNIQLO", "39.90", UNKNOWN_CODE), "Shopping"),
        (out("07/01/2025", UNKNOWN_SHOP, "5.00", "pos"), "Shopping"),
        (out("08/01/2025", "BFG TRADING", "5.00", UNKNOWN_CODE), "Uncategorised"),
        (out("09/01/2025", "WVV TRADING", "5.00", ""), "Uncategorised"),
    ]
    expected = [category for _, category in rows]

    first = new_database(tmp_path / "first.db", *[row for row, _ in rows])
    assert [row[3] for row in stored(first)] == expected

    later = new_database(tmp_path / "later.db", out("31/12/2024", "ANY", "1.00"))
    import_statement(later, statement(*[row for row, _ in rows]))
    assert [row[3] for row in stored(later)][1:] == expected
