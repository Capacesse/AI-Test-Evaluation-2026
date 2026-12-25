"""
Test plan 2: cleaning merchant names.

Known gaps, so not asserted here. The app does not do these today:
* A letters-and-digits reference stays in the name, so "SPOTIFY P1D2E3F4" and
  "SPOTIFY P9Z8Y7X6" are two merchants.
* Two spaces inside "SI  SGP" leave "SI" on the end of the name.
* Names with # or * lose them: "C# ACADEMY" becomes "C ACADEMY".
"""

import pytest

from helpers import clean, import_statement, new_database, query, statement

CARD = " SI SGP 25MAR 5264-7110-0000-0000 000000"


def merchant(description: str) -> str:
    return clean(statement(("05/01/2025", description, "1.00", "", "POS"))).iloc[0]["merchant_name"]


FROM_ABOUT = [
    ("GRAB* GPC-000000000000 SI SGP 25MAR 5264-7110-0000-0000", "GRAB"),
    ("GOOGLE*YOUTUBEPREMIUM G. SGP 30NOV 5264-7110-0000-0000", "YOUTUBE PREMIUM"),
    ("FP*FOOD PANDA SINGAPORE SGP 22APR 5264-7110-0000-0000", "FOOD PANDA"),
]


@pytest.mark.parametrize("description, expected", FROM_ABOUT)
def test_examples_in_about_md(description, expected):
    assert merchant(description) == expected


@pytest.mark.parametrize("description, expected", FROM_ABOUT)
def test_lower_case_gives_the_same_merchant(description, expected):
    assert merchant(description.lower()) == expected


@pytest.mark.parametrize("description, expected", [
    ("   KOPI SHOP   ", "KOPI SHOP"),
    ("KOPI    SHOP", "KOPI SHOP"),
    ("KOPI SHOP   SI SGP  25MAR  5264-7110-0000-0000", "KOPI SHOP"),
    ("GRAB*   GPC-000000000000   SI SGP 25MAR 5264-7110-0000-0000", "GRAB"),
])
def test_extra_spaces_are_ignored(description, expected):
    assert merchant(description) == expected


@pytest.mark.parametrize("description", [
    "KOPI SHOP", "SALARY CREDIT JAN 2025", "ATM CASH WITHDRAWAL", "SINGAPORE POWER SERVICES",
])
def test_description_with_nothing_to_remove_is_unchanged(description):
    assert merchant(description) == description


@pytest.mark.parametrize("name", [
    "7-ELEVEN", "H&M", "A&W", "4FINGERS", "STUFF'D", "DISNEY+", "50% OFF STORE", "99 RANCH MARKET",
    "1933 CAFE", "M1 LIMITED", "NETFLIX.COM", "CARL'S JR.", "TOYS R US",
])
def test_numbers_and_symbols_in_a_shop_name_are_kept(name):
    assert merchant(name) == name
    assert merchant(name + CARD) == name


@pytest.mark.parametrize("one, other, expected", [
    ("GRAB* GPC-111111111111" + CARD, "GRAB* GPC-222222222222 SI SGP 01APR 9999-0000-1111-2222", "GRAB"),
    ("GRAB*A-7XYZABC" + CARD, "GRAB*A-8QRSTUV" + CARD, "GRAB"),
    ("KOPI SHOP" + CARD, "KOPI SHOP SGP 02FEB 1234-5678-0000-1111 999999", "KOPI SHOP"),
    ("KOPI SHOP #1234", "KOPI SHOP #9876", "KOPI SHOP"),
    ("KOPI SHOP*A1B2", "KOPI SHOP*C3D4", "KOPI SHOP"),
    ("12345678 KOPI SHOP", "87654321 KOPI SHOP", "KOPI SHOP"),
])
def test_different_reference_numbers_give_one_merchant(tmp_path, one, other, expected):
    db = new_database(tmp_path / "test.db")
    import_statement(db, statement(
        ("05/01/2025", one, "1.00", "", ""), ("06/01/2025", other, "2.00", "", "")))
    assert query(db, "SELECT name FROM Merchants") == [(expected,)]
    assert query(db, "SELECT COUNT(*) FROM Transactions") == [(2,)]


@pytest.mark.parametrize("description, expected", [
    ("KOPI SHOP SINGAPORE", "KOPI SHOP"),
    ("KOPI SHOP PTE LTD", "KOPI SHOP"),
    ("KOPI SHOP LTD", "KOPI SHOP"),
    ("KOPI SHOP SDN BHD", "KOPI SHOP"),
    ("KOPI SHOP (S) PTE LTD", "KOPI SHOP"),
    ("KOPI SHOP PVT LTD", "KOPI SHOP"),
    ("KOPI SHOP HOLDINGS", "KOPI SHOP"),
    ("KOPI SHOP INTERNATIONAL", "KOPI SHOP"),
    ("KOPI SHOP GROUP", "KOPI SHOP"),
    ("KOPI SHOP SG", "KOPI SHOP"),
    # The same words at the start belong to the name.
    ("SINGAPORE AIRLINES", "SINGAPORE AIRLINES"),
    ("INTERNATIONAL SCHOOL", "INTERNATIONAL SCHOOL"),
    ("PRIVATE DINING", "PRIVATE DINING"),
])
def test_company_endings_are_removed(description, expected):
    assert merchant(description) == expected


@pytest.mark.parametrize("description, expected", [
    ("FAIRPRICE XTRA JURONG", "FAIRPRICE"),
    ("FAIRPRICE FINEST BUKIT", "FAIRPRICE"),
    ("NTUC FAIRPRICE", "FAIRPRICE"),
    ("MCDONALDS", "MCDONALD'S"),
    ("MCDONALD S", "MCDONALD'S"),
    ("COMFORTDELGRO", "COMFORT DELGRO"),
    ("COMFORT TAXI", "COMFORT DELGRO"),
    ("CDG TAXI", "COMFORT DELGRO"),
    ("SP SERVICES", "SINGAPORE POWER"),
    ("APPLE.COM/BILL", "APPLE.COM"),
    ("APPLE COM BILL", "APPLE.COM"),
    ("AMZNPRIME", "AMAZON PRIME"),
    ("GRAB*FOOD", "GRAB FOOD"),
    ("GRABFOOD", "GRAB FOOD"),
    ("GRAB CAR", "GRAB TRANSPORT"),
    ("GRAB TAXI", "GRAB TRANSPORT"),
    ("GRAB RIDE", "GRAB TRANSPORT"),
])
def test_spellings_of_one_shop_give_one_name(description, expected):
    assert merchant(description + CARD) == expected


def test_original_description_is_kept_in_full(tmp_path):
    db = new_database(tmp_path / "test.db")
    description = FROM_ABOUT[0][0]
    import_statement(db, statement(("25/03/2025", description, "1.00", "", "")))
    assert query(db, "SELECT description FROM Transactions") == [(description,)]
