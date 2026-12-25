"""Cleaning merchant names: what is removed from the bank's description and what is kept."""

import pytest

from helpers import out, read_statement, statement

CARD = "SI SGP 25MAR 5264-7110-0000-0000"


def merchant(description: str) -> str:
    """The merchant name that an imported row gets."""
    return read_statement(statement(out("25/03/2025", description, "1.00")))["merchant_name"].iloc[0]


ABOUT_EXAMPLES = [
    ("GRAB* GPC-000000000000 SI SGP 25MAR 5264-7110-0000-0000", "GRAB"),
    ("GOOGLE*YOUTUBEPREMIUM G. SGP 30NOV 5264-7110-0000-0000", "YOUTUBE PREMIUM"),
    ("FP*FOOD PANDA SINGAPORE SGP 22APR 5264-7110-0000-0000", "FOOD PANDA"),
]


@pytest.mark.parametrize("description, name", ABOUT_EXAMPLES)
def test_the_examples_in_about(description, name):
    assert merchant(description) == name


@pytest.mark.parametrize("description, name", ABOUT_EXAMPLES)
def test_lower_case_makes_no_difference(description, name):
    assert merchant(description.lower()) == name


@pytest.mark.parametrize("description, name", [
    ("   GRAB*   GPC-000000000000   SI SGP   25MAR   5264-7110-0000-0000   ", "GRAB"),
    ("  GOOGLE*YOUTUBEPREMIUM   G.   SGP   30NOV   5264-7110-0000-0000  ", "YOUTUBE PREMIUM"),
    ("  FP*FOOD PANDA   SINGAPORE   SGP   22APR   5264-7110-0000-0000  ", "FOOD PANDA"),
    ("  COLD   STORAGE   SI SGP   25MAR   5264-7110-0000-0000  ", "COLD STORAGE"),
])
def test_extra_spaces_make_no_difference(description, name):
    # Known gap, so not tested: extra spaces inside "SI SGP" or "FP*FOOD PANDA" itself still
    # upset the cleaning today. They give "GRAB SI" and "FP PANDA".
    assert merchant(description) == name


@pytest.mark.parametrize("name", ["COLD STORAGE", "KOPITIAM", "UNCLE LIM CHICKEN RICE"])
def test_a_description_with_nothing_to_remove_is_kept(name):
    assert merchant(name) == name
    assert merchant(f"  {name.lower().replace(' ', '  ')} ") == name


@pytest.mark.parametrize("name", [
    "7-ELEVEN", "H&M", "4FINGERS", "STUFF'D", "DISNEY+", "NETFLIX.COM", "365 JUICE BAR", "SHOP 24/7",
])
def test_numbers_and_symbols_in_a_shops_own_name_are_kept(name):
    assert merchant(name) == name
    assert merchant(f"{name} {CARD}") == name


@pytest.mark.parametrize("one, other, name", [
    pytest.param(
        f"GRAB* GPC-000000000000 {CARD}", f"GRAB* GPC-987654321098 {CARD}", "GRAB",
        id="payment reference",
    ),
    pytest.param(
        f"GRAB* GPC-000000000000 {CARD}", f"GRAB* A-7XK2P9QWGH {CARD}", "GRAB",
        id="another kind of reference",
    ),
    pytest.param(
        "WATSONS SI SGP 08JAN 5264-7110-0000-0000 000000",
        "WATSONS SI SGP 31DEC 4000-1234-5678-9010 123456", "WATSONS",
        id="card number and date",
    ),
    pytest.param("12345678 KOPITIAM", "87654321 KOPITIAM", "KOPITIAM", id="leading reference"),
])
def test_different_references_give_the_same_merchant(one, other, name):
    # Known gap, so not tested: a reference written after the name is not removed today.
    # "SPOTIFY P1D2E3F4" in the sample file stays as it is, and each such reference
    # becomes a merchant of its own.
    assert (merchant(one), merchant(other)) == (name, name)


@pytest.mark.parametrize("one, other", [
    (f"GRAB* GPC-000000000000 {CARD}", f"GRAB*FOOD {CARD}"),
    (f"7-ELEVEN {CARD}", f"ELEVEN {CARD}"),
    (f"H&M {CARD}", f"M {CARD}"),
    (f"UNCLE LIM {CARD}", f"UNCLE TAN {CARD}"),
])
def test_different_shops_stay_apart(one, other):
    assert merchant(one) != merchant(other)


@pytest.mark.parametrize("one, other, name", [
    ("MCDONALDS", "MCDONALD S", "MCDONALD'S"),
    ("NTUC FAIRPRICE", "FAIRPRICE XTRA JURONG", "FAIRPRICE"),
    ("GRABFOOD", "GRAB*FOOD", "GRAB FOOD"),
    ("GRAB CAR", "GRAB TAXI", "GRAB TRANSPORT"),
])
def test_spellings_of_one_shop_are_brought_together(one, other, name):
    assert (merchant(f"{one} {CARD}"), merchant(f"{other} {CARD}")) == (name, name)
