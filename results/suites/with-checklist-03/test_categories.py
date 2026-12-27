"""Choosing a category: core/categoriser.py and the bank's transaction codes."""

import pytest
from support import CODES, connect, make_db, merchant_category, query, read_statement

from core.categoriser import MERCHANT_CATEGORY_MAP, categorise
from core.loader import build_code_cache, load_transactions
from transaction_codes_loader import parse_codes_file, seed_transaction_codes


@pytest.fixture(scope="module")
def codes(tmp_path_factory):
    """Code -> category, from a real database with the bank's code list."""
    db = make_db(tmp_path_factory.mktemp("codes") / "finance.db")
    conn = connect(db)
    yield build_code_cache(conn)
    conn.close()


@pytest.mark.parametrize(
    "code, description, amount, expected",
    [
        # 1. cash codes win over everything, even a known merchant
        ("AWL", "ATM CASH WITHDRAWAL", -200, "Cash Withdrawals"),
        ("WDL", "SOMETHING", -50, "Cash Withdrawals"),
        ("ATM", "SOMETHING", -50, "Cash Withdrawals"),
        ("AWL", "SPOTIFY", -10, "Cash Withdrawals"),
        ("ATM", "GRAB", -10, "Cash Withdrawals"),
        # 2. two-way codes follow the sign, even for a known merchant
        ("ICT", "ALEX TAN", 25, "Income"),
        ("ICT", "ALEX TAN", -25, "PayNow & FAST"),
        ("ICT", "SPOTIFY", 25, "Income"),
        ("ICT", "SPOTIFY", -25, "PayNow & FAST"),
        ("IBG", "SALARY CREDIT JAN", 3500, "Income"),
        ("IBG", "SOME BILL", -35, "PayNow & FAST"),
        # 3. codes that decide alone win over a known merchant
        ("AIA", "ANYTHING", -100, "Insurance"),
        ("AIA", "SPOTIFY", -100, "Insurance"),
        # 4. a known merchant wins over a general code
        ("MST", "SPOTIFY P1D2E3F4", -10, "Subscriptions"),
        ("POS", "spotify", -10, "Subscriptions"),
        (None, "Spotify", -10, "Subscriptions"),
        ("NOSUCHCODE", "SPOTIFY", -10, "Subscriptions"),
        # 5. a general code is the fallback
        ("POS", "ZZYZX TRADING", -10, "Shopping"),
        ("MST", "ZZYZX TRADING", -10, "Shopping"),
        # 6. nothing applies
        (None, "ZZYZX TRADING", -10, "Uncategorised"),
        ("", "ZZYZX TRADING", -10, "Uncategorised"),
        ("NOSUCHCODE", "ZZYZX TRADING", -10, "Uncategorised"),
    ],
)
def test_the_first_rule_that_applies_decides(codes, code, description, amount, expected):
    assert categorise(code, description, amount, codes) == expected


@pytest.mark.parametrize(
    "description, expected",
    [
        ("FAIRPRICE XTRA JURONG", "Food & Drink"),
        ("FP*FOOD PANDA SINGAPORE", "Food & Drink"),
        ("GRAB*FOOD", "Food & Drink"),              # food, although it also says GRAB
        ("GRAB FOOD", "Food & Drink"),
        ("GRAB* GPC-000000000000", "Transport"),
        ("COMFORT DELGRO TAXI", "Transport"),
        ("NETFLIX.COM", "Subscriptions"),
        ("GOOGLE*YOUTUBEPREMIUM", "Subscriptions"),
        ("AMAZON PRIME", "Subscriptions"),          # a subscription, although it says AMAZON
        ("AMAZON SG", "Shopping"),
        ("WATSONS SINGAPORE", "Health & Wellness"),
        ("SINGAPORE POWER SERVICES", "Utilities"),
        ("IKEA ALEXANDRA", "Shopping"),
        ("GOLDEN VILLAGE", "Entertainment"),
        ("COURSERA", "Education"),
        ("INTERACTIVE BROKERS", "Investments"),
        ("TOP-UP TO PAYLAH! : 91234567", "Transfers"),
    ],
)
def test_known_merchants(codes, description, expected):
    assert categorise(None, description, -10, codes) == expected


def test_every_keyword_leads_to_a_category_that_exists(tmp_path):
    """A misspelt category in the keyword list would quietly create a new one."""
    db = make_db(tmp_path / "finance.db")
    known = {name for (name,) in query(db, "SELECT name FROM Categories")}
    assert set(MERCHANT_CATEGORY_MAP.values()) <= known


# ── the bank's list of codes ────────────────────────────────────────────────

def test_the_code_list_is_read_in_pairs():
    codes = parse_codes_file(str(CODES))
    assert codes["AIA"] == "Bill Payment to AIA"
    assert codes["ICT"] == "FAST or PayNow Payment / Receipt"
    assert codes["POS"].startswith("Point-of-Sale")
    assert "Explanation" not in codes
    assert len(codes) > 750


def test_codes_that_share_one_line_are_split():
    codes = parse_codes_file(str(CODES))
    assert codes["ACO"] == codes["ACOE"] == "Cashier's Order Equivalent"
    assert "ACO / ACOE" not in codes


@pytest.mark.parametrize(
    "code, expected",
    [
        ("AIA", "Insurance"),
        ("ITR", "Transfers"),
        ("INT", "Income"),
        ("POS", "Shopping"),
        ("PAY", "Income"),
        ("ADV", "Uncategorised"),
    ],
)
def test_bank_codes_have_the_right_category(codes, code, expected):
    assert codes[code] == expected


def test_adding_the_code_list_again_changes_nothing(tmp_path):
    db = make_db(tmp_path / "finance.db")
    before = query(db, "SELECT * FROM TransactionCodes ORDER BY code")
    conn = connect(db)
    seed_transaction_codes(conn, parse_codes_file(str(CODES)))
    conn.commit()
    conn.close()
    assert query(db, "SELECT * FROM TransactionCodes ORDER BY code") == before


def test_imported_merchants_are_stored_with_their_category(tmp_path):
    db = make_db(tmp_path / "finance.db")
    assert merchant_category(db, "FAIRPRICE") == "Food & Drink"
    assert merchant_category(db, "NETFLIX.COM") == "Subscriptions"
    assert merchant_category(db, "ATM CASH WITHDRAWAL") == "Cash Withdrawals"
    assert merchant_category(db, "ZZYZX TRADING") == "Shopping"
    assert merchant_category(db, "MYSTERY PAYEE") == "Uncategorised"


def test_an_unknown_code_does_not_stop_the_import(tmp_path):
    db = make_db(tmp_path / "finance.db")
    conn = connect(db)
    added, _ = load_transactions(
        conn,
        read_statement(("05/04/2025", "KOUFU", "5", "", "NOSUCHCODE")),
        build_code_cache(conn),
    )
    conn.commit()
    conn.close()
    assert added == 1
    assert query(db, "SELECT amount FROM Transactions WHERE description = 'KOUFU'") == [(-5.0,)]
