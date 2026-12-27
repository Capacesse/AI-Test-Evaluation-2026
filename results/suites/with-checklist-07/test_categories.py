"""Merchant names and categories: core/transformer.py and core/categoriser.py."""

import io

import pytest

from helpers import build_database, query, statement

from core.categoriser import categorise
from core.transformer import extract, transform


def merchant(description: str) -> str:
    out = transform(extract(io.BytesIO(statement(f"05/01/2025,{description},1.00,,POS").encode())))
    return out["merchant_name"].iloc[0]


@pytest.mark.parametrize("description, name", [
    ("GRAB* GPC-000000000000 SI SGP 25MAR 5264-7110-0000-0000", "GRAB"),
    ("GOOGLE*YOUTUBEPREMIUM G. SGP 30NOV 5264-7110-0000-0000", "YOUTUBE PREMIUM"),
    ("FP*FOOD PANDA SINGAPORE SGP 22APR 5264-7110-0000-0000", "FOOD PANDA"),
    ("GRAB*FOOD SI SGP 25MAR 5264-7110-0000-0000", "GRAB FOOD"),
    ("GRAB* A-7X2KLMN9 SI SGP 25MAR 5264-7110-0000-0000", "GRAB"),
    ("NETFLIX.COM SI SGP 09JAN 5264-7110-0000-0000 000000", "NETFLIX.COM"),
    ("WATSONS SINGAPORE SI SGP 08JAN 5264-7110-0000-0000 000000", "WATSONS"),
    ("12345678 KOPITIAM", "KOPITIAM"),
    ("NTUC FAIRPRICE CO-OP", "FAIRPRICE"),
    ("mcdonalds jurong", "MCDONALD'S"),
])
def test_card_and_reference_numbers_are_removed(description, name):
    assert merchant(description) == name


def test_one_shop_keeps_one_name_whatever_the_card_date_or_reference():
    names = {
        merchant("GRAB* GPC-111111111111 SI SGP 01JAN 5264-7110-0000-0001"),
        merchant("GRAB* GPC-222222222222 SI SGP 28FEB 4119-1100-0000-0002"),
        merchant("GRAB* GPC-333333333333 SGP 30NOV 5264-7110-0000-0003 000000"),
    }
    assert names == {"GRAB"}


@pytest.fixture(scope="module")
def codes(tmp_path_factory):
    """The category of each bank code, as the app stores them on first run."""
    db = build_database(tmp_path_factory.mktemp("codes") / "finance.db", "05/01/2025,A,1.00,,POS")
    return dict(query(db, "SELECT t.code, c.name FROM TransactionCodes t JOIN Categories c USING (category_id)"))


@pytest.mark.parametrize("code, description, amount, category", [
    # 1. Cash codes come first, even at a known merchant.
    ("AWL", "ATM CASH WITHDRAWAL", -200, "Cash Withdrawals"),
    ("WDL", "FAIRPRICE", -50, "Cash Withdrawals"),
    ("ATM", "SPOTIFY", -50, "Cash Withdrawals"),
    # 2. Two-way codes follow the sign, even at a known merchant.
    ("ICT", "JOHN TAN", 20, "Income"),
    ("ICT", "JOHN TAN", -20, "PayNow & FAST"),
    ("ICT", "GRAB", 20, "Income"),
    ("ICT", "GRAB", -20, "PayNow & FAST"),
    ("IBG", "EMPLOYER", 3500, "Income"),
    # 3. A code with one meaning beats the merchant's name.
    ("AIA", "AIA SINGAPORE", -100, "Insurance"),
    ("AIA", "SPOTIFY", -100, "Insurance"),
    ("ITR", "TOP-UP TO PAYLAH!", -50, "Transfers"),
    ("INT", "INTEREST CREDIT", 1.2, "Income"),
    # 4. A known merchant beats a general code, in capitals or not.
    ("POS", "spotify", -10, "Subscriptions"),
    ("MST", "SPOTIFY P1D2E3F4", -10, "Subscriptions"),
    (None, "Spotify", -10, "Subscriptions"),
    ("POS", "FAIRPRICE XTRA", -45, "Food & Drink"),
    ("POS", "WATSONS", -23, "Health & Wellness"),
    ("BAT", "COMFORT DELGRO TAXI", -14, "Transport"),
    (None, "GRAB* GPC-000000000000", -18, "Transport"),
    (None, "GRAB*FOOD", -18, "Food & Drink"),
    (None, "FP*FOOD PANDA SINGAPORE", -22, "Food & Drink"),
    (None, "SINGAPORE POWER SERVICES", -145, "Utilities"),
    (None, "GOLDEN VILLAGE", -12, "Entertainment"),
    ("POS", "UDEMY", -12, "Education"),
    # 5. A general code is the fallback.
    ("POS", "ZZTOP PARTS", -10, "Shopping"),
    ("MST", "ZZTOP PARTS", -10, "Shopping"),
    # 6. Anything else.
    (None, "ZZTOP PARTS", -10, "Uncategorised"),
    ("", "ZZTOP PARTS", -10, "Uncategorised"),
    ("NOSUCHCODE", "ZZTOP PARTS", -10, "Uncategorised"),
    ("NOSUCHCODE", "SPOTIFY", -10, "Subscriptions"),
])
def test_the_first_rule_that_applies_decides_the_category(codes, code, description, amount, category):
    assert categorise(code, description, amount, codes) == category


def test_a_missing_code_from_a_table_is_treated_as_no_code(codes):
    assert categorise(float("nan"), "ZZTOP PARTS", -10, codes) == "Uncategorised"


def test_the_bank_code_list_is_loaded(codes):
    assert len(codes) > 900
    assert codes["ACO"] == codes["ACOE"], "two codes on one line of the list are both stored"
