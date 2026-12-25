"""
Cleaning merchant names, and choosing a category for each transaction.
"""

import pytest

from helpers import SAMPLE, query, read_statement, statement

from core.bootstrap import ensure_database
from core.categoriser import categorise


def merchant(description):
    return read_statement(statement(f'05/01/2025,"{description}",1.00,,'))["merchant_name"].item()


# ------------------------------------------------------------- merchant names


@pytest.mark.parametrize(
    "description, expected",
    [
        # The examples in ABOUT.md
        ("GRAB* GPC-000000000000 SI SGP 25MAR 5264-7110-0000-0000", "GRAB"),
        ("GOOGLE*YOUTUBEPREMIUM G. SGP 30NOV 5264-7110-0000-0000", "YOUTUBE PREMIUM"),
        ("FP*FOOD PANDA SINGAPORE SGP 22APR 5264-7110-0000-0000", "FOOD PANDA"),
        # The same merchants, written another way
        ("GRAB* GPC-987654321098 SI SGP 01DEC 5264-7110-9999-1234", "GRAB"),
        ("GRAB* A-1B2C3D4E5F SI SGP 25MAR 5264-7110-0000-0000", "GRAB"),
        ("GOOGLE*YOUTUBEPREMIUM SI SGP 11JAN 5264-7110-0000-0000 000000", "YOUTUBE PREMIUM"),
        ("grab* gpc-000000000000 si sgp 25mar 5264-7110-0000-0000", "GRAB"),
        # Reference numbers before and after the name
        ("1234567 ACME TRADING", "ACME TRADING"),
        ("ACME TRADING #12345", "ACME TRADING"),
        ("ACME TRADING *12345", "ACME TRADING"),
        # Words that are not part of the name
        ("ACME TRADING PTE LTD", "ACME TRADING"),
        ("WATSONS SINGAPORE SI SGP 08JAN 5264-7110-0000-0000 000000", "WATSONS"),
        # Digits and symbols that are part of the name
        ("4FINGERS CHICKEN SI SGP 03JAN 5264-7110-0000-0000", "4FINGERS CHICKEN"),
        ("7-ELEVEN SI SGP 03JAN 5264-7110-0000-0000", "7-ELEVEN"),
        ("H&M SINGAPORE SI SGP 03JAN 5264-7110-0000-0000", "H&M"),
        ("NETFLIX.COM SI SGP 09JAN 5264-7110-0000-0000 000000", "NETFLIX.COM"),
        # Merchants that the bank writes in more than one way
        ("GRAB*FOOD SI SGP 03JAN 5264-7110-0000-0000", "GRAB FOOD"),
        ("GRABFOOD SI SGP 03JAN 5264-7110-0000-0000", "GRAB FOOD"),
        ("GRAB TAXI SI SGP 03JAN 5264-7110-0000-0000", "GRAB TRANSPORT"),
        ("MCDONALDS JURONG SI SGP 02JAN 5264-7110-0000-0000", "MCDONALD'S"),
        ("COMFORTDELGRO TAXI", "COMFORT DELGRO"),
        ("SP SERVICES LTD", "SINGAPORE POWER"),
        ("NTUC FAIRPRICE BEDOK SI SGP 02JAN 5264-7110-0000-0000", "FAIRPRICE"),
        ("FAIRPRICE XTRA JURONG SI SGP 02JAN 5264-7110-0000-0000", "FAIRPRICE"),
        ("APPLE.COM/BILL SI SGP 02JAN 5264-7110-0000-0000", "APPLE.COM"),
    ],
)
def test_merchant_names(description, expected):
    assert merchant(description) == expected


# ----------------------------------------------------------------- categories


@pytest.fixture(scope="module")
def codes(tmp_path_factory):
    """The transaction codes the app knows, with the category of each."""
    db = tmp_path_factory.mktemp("codes") / "finance.db"
    ensure_database(str(db), sample_csv=SAMPLE)
    return dict(
        query(
            db,
            "SELECT code, name FROM TransactionCodes JOIN Categories USING (category_id)",
        )
    )


# In each test below the description would lead to another category by a later
# rule, so the tests also check that the rules are applied in order.


@pytest.mark.parametrize("code", ["AWL", "WDL", "ATM", "NWL", "C-WDL"])
def test_rule_1_cash_withdrawal_codes(codes, code):
    assert categorise(code, "ORCHARD ROAD", -50.0, codes) == "Cash Withdrawals"
    assert categorise(code, "SPOTIFY", -50.0, codes) == "Cash Withdrawals"


@pytest.mark.parametrize(
    "code", ["ICT", "GR", "GRP", "GRS", "GRC", "GRB", "IBG", "DCR", "DCRT", "PAY"]
)
def test_rule_2_codes_used_in_both_directions_depend_on_the_sign(codes, code):
    for description in ("JANE LIM", "SPOTIFY"):
        assert categorise(code, description, 0.01, codes) == "Income"
        assert categorise(code, description, -0.01, codes) == "PayNow & FAST"


@pytest.mark.parametrize(
    "code, category",
    [
        ("AIA", "Insurance"),
        ("INT", "Income"),
        ("ITR", "Transfers"),
        ("AWF", "Banking Fees"),
        ("AHL", "Loans & Mortgage"),
        ("AMK", "Donations"),
    ],
)
def test_rule_3_codes_that_decide_alone(codes, code, category):
    assert categorise(code, "ACME", -50.0, codes) == category
    assert categorise(code, "SPOTIFY", -50.0, codes) == category


@pytest.mark.parametrize("code", [None, "POS", "MST", "BAT", "NETS", "NOT-A-CODE"])
@pytest.mark.parametrize(
    "description, category",
    [
        ("SPOTIFY P1D2E3F4", "Subscriptions"),
        ("spotify", "Subscriptions"),
        ("GOOGLE*YOUTUBEPREMIUM", "Subscriptions"),
        ("GRAB* GPC-000000000000", "Transport"),
        ("GRAB*FOOD", "Food & Drink"),
        ("GRAB FOOD", "Food & Drink"),
        ("FP*FOOD PANDA", "Food & Drink"),
        ("NTUC FAIRPRICE", "Food & Drink"),
        ("WATSONS", "Health & Wellness"),
        ("SINGAPORE POWER SERVICES", "Utilities"),
        ("UNIQLO", "Shopping"),
        ("GOLDEN VILLAGE", "Entertainment"),
        ("COURSERA", "Education"),
        ("INTERACTIVE BROKERS", "Investments"),
    ],
)
def test_rule_4_known_merchants(codes, code, description, category):
    assert categorise(code, description, -50.0, codes) == category


@pytest.mark.parametrize("code", ["POS", "MST", "BAT", "NETS"])
def test_rule_5_general_codes_are_the_fallback(codes, code):
    assert categorise(code, "XYZZY TRADING", -50.0, codes) == "Shopping"


@pytest.mark.parametrize("code", [None, "", "NOT-A-CODE"])
def test_rule_6_anything_else_is_uncategorised(codes, code):
    assert categorise(code, "XYZZY TRADING", -50.0, codes) == "Uncategorised"
