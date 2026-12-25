"""Cleaning the bank's description into a merchant name."""

import pytest
from support import read_statement, statement

CARD = "5264-7110-0000-0000"


def merchant(description):
    """The merchant name that an imported row gets."""
    df = read_statement(statement(("05/01/2025", description, "5.00", "", "POS")))
    return df["merchant_name"].item()


# -- the examples in ABOUT.md -----------------------------------------------

EXAMPLES = [
    (f"GRAB* GPC-000000000000 SI SGP 25MAR {CARD}", "GRAB"),
    (f"GOOGLE*YOUTUBEPREMIUM G. SGP 30NOV {CARD}", "YOUTUBE PREMIUM"),
    (f"FP*FOOD PANDA SINGAPORE SGP 22APR {CARD}", "FOOD PANDA"),
]


@pytest.mark.parametrize("description, name", EXAMPLES)
def test_documented_examples(description, name):
    assert merchant(description) == name


@pytest.mark.parametrize("description, name", EXAMPLES)
def test_documented_examples_in_lower_case(description, name):
    assert merchant(description.lower()) == name


# -- spacing and plain names ------------------------------------------------

@pytest.mark.parametrize("description", [
    "TOAST BOX",
    "  TOAST BOX  ",
    "TOAST    BOX",
    "toast box",
    f"TOAST BOX SGP 05FEB {CARD}",
    f"TOAST  BOX   SI SGP  05FEB  {CARD}",
])
def test_case_and_extra_spaces_do_not_make_another_merchant(description):
    assert merchant(description) == "TOAST BOX"


@pytest.mark.xfail(reason=(
    "Known defect: extra spaces inside the bank's own markers leave 'GRAB SI' and 'FP PANDA'. "
    "Delete this mark once it is fixed."
))
@pytest.mark.parametrize("description, name", [
    (f"GRAB* GPC-000000000000 SI  SGP 25MAR {CARD}", "GRAB"),
    (f"FP*FOOD  PANDA SINGAPORE SGP 22APR {CARD}", "FOOD PANDA"),
])
def test_extra_spaces_inside_the_bank_markers(description, name):
    assert merchant(description) == name


@pytest.mark.parametrize("name", [
    "KOPITIAM", "SINGAPORE POWER SERVICES", "SALARY CREDIT JAN 2025", "BOOKS KINOKUNIYA",
])
def test_description_with_nothing_to_remove_is_unchanged(name):
    assert merchant(name) == name


# -- names with numbers or symbols ------------------------------------------

@pytest.mark.parametrize("name", [
    "7-ELEVEN", "H&M", "4FINGERS", "STUFF'D", "DISNEY+", "NETFLIX.COM", "1855 THE BOTTLE SHOP",
    "BOOKS & BEYOND",
])
def test_shop_keeps_the_numbers_and_symbols_of_its_own_name(name):
    assert merchant(name) == name
    assert merchant(f"{name} SI SGP 02JAN {CARD} 000000") == name


# -- reference numbers ------------------------------------------------------

@pytest.mark.parametrize("first, second, name", [
    pytest.param(f"GRAB* GPC-000000000000 SI SGP 25MAR {CARD}",
                 "GRAB* GPC-918273645546 SI SGP 02APR 4119-1100-1234-5678", "GRAB", id="grab"),
    pytest.param(f"GRAB*A-7XYZ12AB SI SGP 25MAR {CARD}",
                 f"GRAB*A-9QRS34CD SI SGP 26MAR {CARD}", "GRAB", id="grab booking"),
    pytest.param(f"SHENG SIONG SI SGP 25MAR {CARD} 111111",
                 "SHENG SIONG SI SGP 01APR 4119-1100-1234-5678 222222", "SHENG SIONG", id="card"),
    pytest.param("SHOPEE*REF123", "SHOPEE*REF999", "SHOPEE", id="after a star"),
    pytest.param("SHOPEE #123", "SHOPEE #999", "SHOPEE", id="after a hash"),
    pytest.param("123456 COLD STORAGE", "987654 COLD STORAGE", "COLD STORAGE", id="in front"),
])
def test_reference_numbers_do_not_make_another_merchant(first, second, name):
    assert merchant(first) == name
    assert merchant(second) == name


@pytest.mark.xfail(reason=(
    "Known defect: references that follow the name after a space are kept, also in the sample file "
    "('SPOTIFY P1D2E3F4'), so each payment becomes its own merchant. Delete this mark once it is "
    "fixed."
))
@pytest.mark.parametrize("first, second", [
    (f"SPOTIFY P1D2E3F4 SI SGP 03JAN {CARD}", f"SPOTIFY P9Z8Y7X6 SI SGP 03FEB {CARD}"),
    ("TOP-UP TO PAYLAH! : 91234567 TF000000000", "TOP-UP TO PAYLAH! : 91234567 TF111111111"),
])
def test_references_after_a_space_do_not_make_another_merchant(first, second):
    assert merchant(first) == merchant(second)


def test_branches_of_one_shop_are_one_merchant():
    names = {merchant(d) for d in ("NTUC FAIRPRICE", "FAIRPRICE XTRA JURONG", "FAIRPRICE FINEST")}
    assert names == {"FAIRPRICE"}


def test_grab_food_and_grab_rides_are_different_merchants():
    assert merchant(f"GRAB*FOOD A-123 SGP 25MAR {CARD}") == "GRAB FOOD"
    assert merchant(f"GRAB* GPC-000000000000 SI SGP 25MAR {CARD}") == "GRAB"
