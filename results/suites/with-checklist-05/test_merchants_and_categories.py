"""Cleaning merchant names, and choosing a category in the documented order."""

import pytest

from finance_helpers import CODES_TXT, SAMPLE_CSV, clean_rows, connect, make_db
from core.categoriser import categorise
from core.loader import build_code_cache
from core.transformer import extract, transform
from dashboard.data import load_all_transactions
from transaction_codes_loader import parse_codes_file


def merchant(description: str) -> str:
    return clean_rows(("2025-01-05", description, "5.00", "", ""))["merchant_name"].iloc[0]


# ------------------------------------------------------------- merchant names

@pytest.mark.parametrize(
    "description, expected",
    [
        # The three examples in ABOUT.md
        ("GRAB* GPC-000000000000 SI SGP 25MAR 5264-7110-0000-0000", "GRAB"),
        ("GOOGLE*YOUTUBEPREMIUM G. SGP 30NOV 5264-7110-0000-0000", "YOUTUBE PREMIUM"),
        ("FP*FOOD PANDA SINGAPORE SGP 22APR 5264-7110-0000-0000", "FOOD PANDA"),
        # Other forms the app handles
        ("WATSONS SINGAPORE SI SGP 08JAN 5264-7110-0000-0000 000000", "WATSONS"),
        ("NETFLIX.COM SI SGP 09JAN 5264-7110-0000-0000 000000", "NETFLIX.COM"),
        ("GRAB*FOOD A-123 SI SGP 25MAR 5264-7110-0000-0000", "GRAB FOOD"),
        ("GRAB* A-5X7Q2 SI SGP 25MAR 5264-7110-0000-0000", "GRAB"),
        ("SHOPEE*88XY21 SI SGP 01FEB 5264-7110-0000-0000", "SHOPEE"),
        ("KOPI SHOP #0123", "KOPI SHOP"),
        ("12345678 KOPI SHOP", "KOPI SHOP"),
        ("KOPI  SHOP   PTE LTD", "KOPI SHOP"),
        ("KOPI SHOP SG", "KOPI SHOP"),
        ("kopi shop", "KOPI SHOP"),
        # Different names for one merchant
        ("NTUC FAIRPRICE BEDOK", "FAIRPRICE"),
        ("FAIRPRICE XTRA JURONG SI SGP 02JAN 5264-7110-0000-0000", "FAIRPRICE"),
        ("MCDONALDS BUGIS", "MCDONALD'S"),
        ("COMFORTDELGRO", "COMFORT DELGRO"),
        ("APPLE.COM/BILL", "APPLE.COM"),
        ("SP SERVICES", "SINGAPORE POWER"),
    ],
)
def test_merchant_name_is_cleaned(description, expected):
    assert merchant(description) == expected


def test_one_merchant_on_two_days_and_two_cards_is_one_merchant():
    names = {
        merchant("GRAB* GPC-111111111111 SI SGP 05JAN 5264-7110-0000-0000 000000"),
        merchant("GRAB* GPC-222222222222 SI SGP 28FEB 4111-1111-1111-1111 123456"),
    }
    assert names == {"GRAB"}


def test_no_card_number_is_left_in_any_name_from_the_sample():
    names = transform(extract(str(SAMPLE_CSV)))["merchant_name"]
    assert not names.str.contains("5264|7110|SGP").any()


def test_the_full_description_is_kept_beside_the_clean_name():
    text = "GRAB* GPC-000000000000 SI SGP 25MAR 5264-7110-0000-0000"
    row = clean_rows(("2025-01-05", text, "5.00", "", "")).iloc[0]
    assert (row["description"], row["merchant_name"]) == (text, "GRAB")


# ----------------------------------------------------------------- categories

@pytest.fixture(scope="module")
def codes(tmp_path_factory):
    """The bank's codes and their categories, as the app loads them."""
    path = tmp_path_factory.mktemp("codes") / "finance.db"
    conn = connect(make_db(path, ("2025-01-05", "KOPI", "1", "", "POS")))
    try:
        return build_code_cache(conn)
    finally:
        conn.close()


@pytest.mark.parametrize(
    "rule, code, description, amount, expected",
    [
        # 1. Cash codes win over everything
        ("cash", "AWL", "ATM CASH WITHDRAWAL", -200, "Cash Withdrawals"),
        ("cash", "WDL", "ATM CASH WITHDRAWAL", -200, "Cash Withdrawals"),
        ("cash", "ATM", "ATM CASH WITHDRAWAL", -200, "Cash Withdrawals"),
        ("cash", "AWL", "SPOTIFY", -200, "Cash Withdrawals"),
        ("cash", "ATM", "FAIRPRICE", -200, "Cash Withdrawals"),
        # 2. Two-way codes follow the sign, even at a known merchant
        ("two-way", "ICT", "JOHN TAN", 25, "Income"),
        ("two-way", "ICT", "JOHN TAN", -25, "PayNow & FAST"),
        ("two-way", "ICT", "SPOTIFY", 25, "Income"),
        ("two-way", "ICT", "SPOTIFY", -25, "PayNow & FAST"),
        ("two-way", "IBG", "SALARY CREDIT", 3500, "Income"),
        ("two-way", "IBG", "GIRO PAYMENT", -80, "PayNow & FAST"),
        # 3. Some codes decide alone, even at a known merchant
        ("code alone", "AIA", "AIA", -150, "Insurance"),
        ("code alone", "AIA", "SPOTIFY", -150, "Insurance"),
        ("code alone", "INT", "INTEREST CREDIT", 1.2, "Income"),
        ("code alone", "ITR", "TOP-UP TO PAYLAH! : 91234567", -50, "Transfers"),
        # 4. A known merchant wins over a general code, no code or an unknown code
        ("merchant", "POS", "SPOTIFY", -10, "Subscriptions"),
        ("merchant", "MST", "spotify p1d2", -10, "Subscriptions"),
        ("merchant", None, "Spotify AB", -10, "Subscriptions"),
        ("merchant", float("nan"), "SPOTIFY", -10, "Subscriptions"),
        ("merchant", "", "SPOTIFY", -10, "Subscriptions"),
        ("merchant", "ZZZ9", "SPOTIFY", -10, "Subscriptions"),
        # 5. A general code is the fallback
        ("general code", "POS", "KOPI SHOP 88", -5, "Shopping"),
        ("general code", "MST", "KOPI SHOP 88", -5, "Shopping"),
        ("general code", "NETS", "KOPI SHOP 88", -5, "Shopping"),
        # 6. Anything else
        ("nothing", None, "KOPI SHOP 88", -5, "Uncategorised"),
        ("nothing", float("nan"), "KOPI SHOP 88", -5, "Uncategorised"),
        ("nothing", "", "KOPI SHOP 88", -5, "Uncategorised"),
        ("nothing", "ZZZ9", "KOPI SHOP 88", -5, "Uncategorised"),
    ],
)
def test_the_first_rule_that_applies_decides(codes, rule, code, description, amount, expected):
    assert categorise(code, description, amount, codes) == expected


@pytest.mark.parametrize(
    "description, expected",
    [
        ("GRAB", "Transport"),
        ("GRAB FOOD", "Food & Drink"),
        ("GRABFOOD", "Food & Drink"),
        ("COMFORT DELGRO TAXI", "Transport"),
        ("SBS TRANSIT", "Transport"),
        ("SHELL WOODLANDS", "Transport"),
        ("FAIRPRICE XTRA", "Food & Drink"),
        ("FOOD PANDA", "Food & Drink"),
        ("MCDONALD'S", "Food & Drink"),
        ("STARBUCKS", "Food & Drink"),
        ("NETFLIX.COM", "Subscriptions"),
        ("GOOGLE*YOUTUBEPREMIUM", "Subscriptions"),
        ("AMAZON PRIME", "Subscriptions"),
        ("AMAZON SG", "Shopping"),
        ("SHOPEE", "Shopping"),
        ("UNIQLO", "Shopping"),
        ("WATSONS", "Health & Wellness"),
        ("RAFFLES HOSPITAL", "Health & Wellness"),
        ("SINGAPORE POWER SERVICES", "Utilities"),
        ("SINGTEL", "Utilities"),
        ("GOLDEN VILLAGE", "Entertainment"),
        ("NUS SCHOOL FEE", "Education"),
        ("INTERACTIVE BROKERS", "Investments"),
        ("TOP-UP TO PAYLAH!", "Transfers"),
    ],
)
def test_known_merchants(codes, description, expected):
    assert categorise("POS", description, -5, codes) == expected


def test_the_bank_code_list_is_read_as_pairs():
    listed = parse_codes_file(str(CODES_TXT))
    assert listed["AIA"] == "Bill Payment to AIA"
    assert listed["ICT"] == "FAST or PayNow Payment / Receipt"
    assert listed["AWL"] == "Cash Withdrawal"
    # "ACO / ACOE" is one line in the file for two codes
    assert listed["ACO"] == listed["ACOE"] == "Cashier's Order Equivalent"
    assert len(listed) > 900


def test_every_sample_transaction_is_cleaned_and_sorted(tmp_path):
    """The whole path from the sample file to what the dashboard loads."""
    db = str(tmp_path / "finance.db")
    from core.bootstrap import ensure_database

    ensure_database(db)
    df = load_all_transactions(db).sort_values("transaction_date")
    loaded = [
        (d.strftime("%Y-%m-%d"), round(a, 2), m, c)
        for d, a, m, c in zip(df["transaction_date"], df["amount"], df["merchant"], df["category"])
    ]
    # Two names still carry a reference number, so only their start is compared.
    shortened = [
        (d, a, next((s for s in ("SPOTIFY", "TOP-UP TO PAYLAH!") if m.startswith(s)), m), c)
        for d, a, m, c in loaded
    ]
    assert shortened == [
        ("2025-01-02", -45.30, "FAIRPRICE", "Food & Drink"),
        ("2025-01-03", -9.99, "SPOTIFY", "Subscriptions"),
        ("2025-01-04", -14.20, "COMFORT DELGRO TAXI", "Transport"),
        ("2025-01-05", -18.50, "GRAB", "Transport"),
        ("2025-01-06", -50.00, "TOP-UP TO PAYLAH!", "Transfers"),
        ("2025-01-07", 3500.00, "SALARY CREDIT JAN 2025", "Income"),
        ("2025-01-08", -23.10, "WATSONS", "Health & Wellness"),
        ("2025-01-09", -15.98, "NETFLIX.COM", "Subscriptions"),
        ("2025-01-10", -200.00, "ATM CASH WITHDRAWAL", "Cash Withdrawals"),
        ("2025-01-11", -3.98, "YOUTUBE PREMIUM", "Subscriptions"),
        ("2025-01-12", -145.00, "SINGAPORE POWER SERVICES", "Utilities"),
        ("2025-01-15", -22.40, "FOOD PANDA", "Food & Drink"),
        ("2025-01-20", 1.20, "INTEREST CREDIT", "Income"),
    ]
