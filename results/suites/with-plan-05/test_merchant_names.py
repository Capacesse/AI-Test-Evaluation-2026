"""
Cleaning merchant names: section 2 of TEST_PLAN.md.

Each description goes through a whole import, because that is the only way a name
reaches the dashboard.
"""

import csv
from io import BytesIO, StringIO

import pytest

from core.transformer import extract, transform
from helpers import HEADING, known_bug

CARD = "5264-7110-0000-0000"


def merchant(description: str) -> str:
    """The merchant name the app gives a bank description."""
    out = StringIO()
    csv.writer(out).writerows([HEADING.split(","), ["05/01/2025", description, "1.00", "", "POS"]])
    return transform(extract(BytesIO(out.getvalue().encode())))["merchant_name"].item()


ABOUT_EXAMPLES = [
    (f"GRAB* GPC-000000000000 SI SGP 25MAR {CARD}", "GRAB"),
    (f"GOOGLE*YOUTUBEPREMIUM G. SGP 30NOV {CARD}", "YOUTUBE PREMIUM"),
    (f"FP*FOOD PANDA SINGAPORE SGP 22APR {CARD}", "FOOD PANDA"),
]


@pytest.mark.parametrize("description, expected", ABOUT_EXAMPLES)
def test_examples_in_about(description, expected):
    assert merchant(description) == expected


@pytest.mark.parametrize("description, expected", ABOUT_EXAMPLES)
def test_lower_case_gives_the_same_name(description, expected):
    assert merchant(description.lower()) == expected


@pytest.mark.parametrize("description, expected", [
    ("   KOPITIAM BEDOK   ", "KOPITIAM BEDOK"),
    ("KOPITIAM    BEDOK", "KOPITIAM BEDOK"),
    (f"  GRAB*   GPC-000000000000   SI SGP   25MAR   {CARD}  ", "GRAB"),
    (f"WATSONS   SINGAPORE   SGP   08JAN   {CARD}", "WATSONS"),
    pytest.param(f"WATSONS SINGAPORE SI  SGP 08JAN {CARD}", "WATSONS", marks=known_bug(
        "two spaces between SI and SGP leave SI in the merchant name")),
])
def test_extra_spaces_make_no_difference(description, expected):
    assert merchant(description) == expected


@pytest.mark.parametrize("name", ["KOPITIAM BEDOK", "IKEA", "TOAST BOX", "SINGAPORE POOLS"])
def test_a_name_with_nothing_to_remove_is_kept(name):
    assert merchant(name) == name


@pytest.mark.parametrize("name", [
    "7-ELEVEN", "H&M", "A&W", "4FINGERS", "3M", "85 DEGREES", "1855 STEAKHOUSE",
    "STUFF'D", "DISNEY+", "MARKS & SPENCER", "313@SOMERSET", "BOOKING.COM",
])
def test_numbers_and_symbols_in_a_shops_own_name_are_kept(name):
    assert merchant(name) == name
    assert merchant(f"{name} SI SGP 08JAN {CARD} 000000") == name


@pytest.mark.parametrize("first, second, expected", [
    pytest.param(f"GRAB* GPC-111111111111 SI SGP 05JAN {CARD}",
                 "GRAB* GPC-222222222222 SI SGP 19FEB 5264-7110-1111-2222", "GRAB", id="Grab"),
    pytest.param(f"GRAB* A-7XK2J9 SI SGP 05JAN {CARD}",
                 f"GRAB* A-9QP4M1 SI SGP 06JAN {CARD}", "GRAB", id="Grab, short reference"),
    pytest.param("7-ELEVEN #1234", "7-ELEVEN #5678", "7-ELEVEN", id="number at the end"),
    pytest.param("123456 KOPITIAM", "987654 KOPITIAM", "KOPITIAM", id="number at the start"),
    pytest.param(f"NETFLIX.COM SI SGP 09JAN {CARD} 000000",
                 "NETFLIX.COM SI SGP 09FEB 5264-7110-9999-9999 111111", "NETFLIX.COM", id="card number"),
    pytest.param(f"SPOTIFY P1D2E3F4 SI SGP 03JAN {CARD}",
                 f"SPOTIFY P9Z8Y7X6 SI SGP 03FEB {CARD}", "SPOTIFY", id="Spotify",
                 marks=known_bug("Spotify's reference stays, so every charge is a new merchant")),
    pytest.param("TOP-UP TO PAYLAH! : 91234567 TF000000000",
                 "TOP-UP TO PAYLAH! : 91234567 TF111111111", "TOP-UP TO PAYLAH!", id="PayLah",
                 marks=known_bug("the PayLah! phone and reference numbers stay in the name")),
])
def test_one_shop_with_two_reference_numbers_is_one_merchant(first, second, expected):
    assert (merchant(first).rstrip(" :"), merchant(second).rstrip(" :")) == (expected, expected)


@pytest.mark.parametrize("first, second", [
    ("NTUC FAIRPRICE", f"FAIRPRICE XTRA JURONG SI SGP 02JAN {CARD}"),
    ("MCDONALDS", "MCDONALD'S"),
    ("COMFORT TAXI", "CDG TAXI"),
    ("GRAB*FOOD", "GRABFOOD"),
    ("APPLE.COM/BILL", "APPLE COM BILL"),
    ("KOPITIAM PTE LTD", "KOPITIAM"),
])
def test_two_ways_to_write_one_shop_are_one_merchant(first, second):
    assert merchant(first) == merchant(second)


@pytest.mark.parametrize("first, second", [
    ("GRAB", "GRAB*FOOD"),
    ("AMAZON SG", "AMZNPRIME SG"),
    ("KOPITIAM BEDOK", "KOPITIAM SIMEI"),
    ("7-ELEVEN", "11-ELEVEN"),
])
def test_different_shops_stay_different(first, second):
    assert merchant(first) != merchant(second)
