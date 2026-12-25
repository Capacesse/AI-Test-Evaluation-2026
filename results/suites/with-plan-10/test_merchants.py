"""Test plan 2: cleaning merchant names (the data code; no browser)."""

import pytest

from helpers import clean, statement

CARD = "SI SGP 25MAR 5264-7110-0000-0000"


def merchant(description: str) -> str:
    quoted = '"' + description.replace('"', '""') + '"'
    [name] = clean(statement(f"25/03/2025,{quoted},1.00,,"))["merchant_name"]
    return name


@pytest.mark.parametrize(
    "description, name",
    [
        ("GRAB* GPC-000000000000 SI SGP 25MAR 5264-7110-0000-0000", "GRAB"),
        ("GOOGLE*YOUTUBEPREMIUM G. SGP 30NOV 5264-7110-0000-0000", "YOUTUBE PREMIUM"),
        ("FP*FOOD PANDA SINGAPORE SGP 22APR 5264-7110-0000-0000", "FOOD PANDA"),
    ],
)
def test_the_examples_in_about(description, name):
    assert merchant(description) == name
    assert merchant(description.lower()) == name


@pytest.mark.parametrize(
    "description, name",
    [
        ("kopitiam", "KOPITIAM"),
        ("  KOPITIAM   BUGIS  ", "KOPITIAM BUGIS"),
        ("KOPITIAM BUGIS", "KOPITIAM BUGIS"),
        ("SINGAPORE AIRLINES", "SINGAPORE AIRLINES"),
    ],
)
def test_case_and_spaces_are_tidied_and_the_rest_is_left_alone(description, name):
    assert merchant(description) == name


@pytest.mark.parametrize(
    "name",
    [
        "7-ELEVEN", "H&M", "4FINGERS", "99 SPEEDMART", "3M", "A&W", "STUFF'D",
        "DISNEY+", "24/7 FITNESS", "MARKS & SPENCER", "TOYS R US", "85C BAKERY",
    ],
)
def test_numbers_and_symbols_in_a_shop_name_are_kept(name):
    assert merchant(name) == name
    assert merchant(f"{name} {CARD}") == name


@pytest.mark.parametrize(
    "first, second, name",
    [
        (
            "GRAB* GPC-111111111111 SI SGP 25MAR 5264-7110-0000-0000",
            "GRAB* GPC-222222222222 SI SGP 02APR 5264-7110-9999-9999",
            "GRAB",
        ),
        (
            "GRAB* A-7XK2PQ9 SI SGP 25MAR 5264-7110-0000-0000",
            "GRAB* A-1BC8RT4 SI SGP 26MAR 5264-7110-0000-0000",
            "GRAB",
        ),
        (
            "NETFLIX.COM SI SGP 09JAN 5264-7110-0000-0000 000000",
            "NETFLIX.COM SI SGP 09FEB 5264-7110-0000-1234 123456",
            "NETFLIX.COM",
        ),
        ("SHOPEE #12345", "SHOPEE #67890", "SHOPEE"),
        ("12345678 WATSONS", "87654321 WATSONS", "WATSONS"),
    ],
)
def test_one_shop_with_two_reference_numbers_is_one_merchant(first, second, name):
    assert merchant(first) == merchant(second) == name


def test_branches_and_spellings_of_one_shop_are_one_merchant():
    names = ["NTUC FAIRPRICE", "FAIRPRICE XTRA JURONG", f"FAIRPRICE FINEST {CARD}"]
    assert {merchant(n) for n in names} == {"FAIRPRICE"}
    assert merchant("MCDONALDS") == merchant("MCDONALD'S") == "MCDONALD'S"


def test_the_country_and_company_type_are_dropped():
    assert merchant(f"WATSONS SINGAPORE {CARD}") == "WATSONS"
    assert merchant("ZARA PTE LTD") == "ZARA"


def test_grab_rides_and_grab_food_stay_apart():
    assert merchant(f"GRAB*FOOD {CARD}") == "GRAB FOOD"
    assert merchant(f"GRAB* GPC-000000000000 {CARD}") == "GRAB"


# ── known faults, reported to the owner ───────────────────────────────────────
# ABOUT.md says card and reference numbers are removed. Remove the mark once fixed.

@pytest.mark.xfail(reason="Some reference and card numbers stay in the merchant name")
@pytest.mark.parametrize(
    "first, second",
    [
        pytest.param(
            f"SPOTIFY P1D2E3F4 {CARD}", f"SPOTIFY P9X8Y7Z6 {CARD}",
            id="Spotify, as in the sample file",
        ),
        pytest.param(
            "TOP-UP TO PAYLAH! : 91234567 TF000000000",
            "TOP-UP TO PAYLAH! : 91234567 TF111111111",
            id="PayLah, as in the sample file",
        ),
        pytest.param(
            "MUJI 5264-7110-0000-0000", "MUJI 5264-7110-9999-9999",
            id="a card number with no date before it",
        ),
    ],
)
def test_known_fault_reference_numbers_split_one_shop_into_two(first, second):
    assert merchant(first) == merchant(second)
