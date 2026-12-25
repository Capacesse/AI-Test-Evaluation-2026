"""Test plan, section 2: cleaning merchant names."""

import pytest

from helpers import read_statement, statement


def merchant(description):
    """The merchant name the import gives to a bank description."""
    return read_statement(statement(("05/01/2025", description, "1.00", "", ""))).iloc[0]["merchant_name"]


ABOUT_EXAMPLES = [
    ("GRAB* GPC-000000000000 SI SGP 25MAR 5264-7110-0000-0000", "GRAB"),
    ("GOOGLE*YOUTUBEPREMIUM G. SGP 30NOV 5264-7110-0000-0000", "YOUTUBE PREMIUM"),
    ("FP*FOOD PANDA SINGAPORE SGP 22APR 5264-7110-0000-0000", "FOOD PANDA"),
]


@pytest.mark.parametrize("description, name", ABOUT_EXAMPLES)
def test_the_examples_in_about_md(description, name):
    assert merchant(description) == name


@pytest.mark.parametrize("description, name", ABOUT_EXAMPLES)
def test_lower_case_gives_the_same_name(description, name):
    assert merchant(description.lower()) == name


@pytest.mark.parametrize("description, name", [
    ("  GRAB* GPC-000000000000 SI SGP 25MAR 5264-7110-0000-0000  ", "GRAB"),
    ("GRAB*   GPC-000000000000   SI SGP   25MAR   5264-7110-0000-0000", "GRAB"),
    ("GOOGLE*YOUTUBEPREMIUM   G.   SGP  30NOV 5264-7110-0000-0000", "YOUTUBE PREMIUM"),
    ("FP*FOOD PANDA   SINGAPORE   SGP  22APR 5264-7110-0000-0000", "FOOD PANDA"),
    ("TOAST    BOX", "TOAST BOX"),
])
def test_extra_spaces_make_no_difference(description, name):
    assert merchant(description) == name


@pytest.mark.parametrize("name", ["TOAST BOX", "IKEA", "YA KUN KAYA TOAST", "SINGAPORE POOLS"])
def test_a_description_with_nothing_to_remove_is_unchanged(name):
    assert merchant(name) == name


@pytest.mark.parametrize("name", [
    "7-ELEVEN", "H&M", "A&W", "4FINGERS", "99 SPEEDMART", "100 PLUS", "STUFF'D",
    "EZ-LINK", "APPLE.COM", "DISNEY+", "CAFE 1819",
])
def test_numbers_and_symbols_in_a_shops_own_name_are_kept(name):
    assert merchant(name) == name
    assert merchant(f"{name} SI SGP 05JAN 5264-7110-0000-0000") == name


@pytest.mark.parametrize("first, second, name", [
    pytest.param("GRAB* GPC-111111111111 SI SGP 25MAR 5264-7110-0000-0000",
                 "GRAB* GPC-222222222222 SI SGP 02APR 5264-7110-9999-9999", "GRAB", id="ride reference"),
    pytest.param("GRAB*A-7XYZ12345 SI SGP 25MAR 5264-7110-0000-0000",
                 "GRAB*A-9ABC98765 SI SGP 02APR 5264-7110-0000-0000", "GRAB", id="short ride reference"),
    pytest.param("SHOPEE*ORD123 SI SGP 01FEB 5264-7110-0000-0000",
                 "SHOPEE*ORD999 SI SGP 09FEB 5264-7110-0000-0000", "SHOPEE", id="after a star"),
    pytest.param("KOPITIAM #1234", "KOPITIAM #9999", "KOPITIAM", id="after a hash"),
    pytest.param("12345678 KOPITIAM", "87654321 KOPITIAM", "KOPITIAM", id="in front"),
    pytest.param("7-ELEVEN SI SGP 05JAN 5264-7110-0000-0000",
                 "7-ELEVEN SI SGP 31DEC 4000-1234-5678-9010", "7-ELEVEN", id="card number and date"),
])
def test_different_references_give_the_same_merchant(first, second, name):
    assert merchant(first) == name
    assert merchant(second) == name


@pytest.mark.parametrize("descriptions, name", [
    (["NTUC FAIRPRICE", "FAIRPRICE XTRA JURONG", "FAIRPRICE FINEST"], "FAIRPRICE"),
    (["MCDONALDS JURONG", "MCDONALD S BEDOK", "MCDONALD'S"], "MCDONALD'S"),
    (["GRAB*FOOD", "GRABFOOD", "GRAB FOOD"], "GRAB FOOD"),
    (["COMFORTDELGRO", "COMFORT TAXI", "CDG TAXI"], "COMFORT DELGRO"),
    (["UNIQLO", "UNIQLO SINGAPORE PTE LTD", "UNIQLO SINGAPORE"], "UNIQLO"),
])
def test_other_spellings_of_a_shop_give_one_name(descriptions, name):
    assert [merchant(d) for d in descriptions] == [name] * len(descriptions)


def test_different_shops_keep_different_names():
    shops = ["GRAB", "GRAB FOOD", "FOOD PANDA", "KOPITIAM BEDOK", "KOPITIAM SIMEI", "7-ELEVEN"]
    assert [merchant(shop) for shop in shops] == shops


# ── Known faults ───────────────────────────────────────────────────────────
#
# ABOUT.md says that card and reference numbers are removed. These are the cases
# where the app does not do that yet. Each is expected to fail. When one is fixed,
# pytest reports XPASS and fails: delete its "xfail" mark to keep the test.

@pytest.mark.xfail(strict=True, reason="The Spotify reference stays in the name (as in the sample file)")
def test_fault_spotify_references_give_the_same_merchant():
    assert merchant("SPOTIFY P1D2E3F4 SI SGP 03JAN 5264-7110-0000-0000") == merchant(
        "SPOTIFY P9Z8Y7X6 SI SGP 03FEB 5264-7110-0000-0000")


@pytest.mark.xfail(strict=True, reason="The PayLah! reference stays in the name (as in the sample file)")
def test_fault_paylah_references_give_the_same_merchant():
    assert merchant("TOP-UP TO PAYLAH! : 91234567 TF000000000") == merchant(
        "TOP-UP TO PAYLAH! : 91234567 TF111111111")


@pytest.mark.xfail(strict=True, reason="Card numbers are only removed from purchases marked SGP")
def test_fault_card_numbers_are_removed_from_purchases_abroad():
    assert "5264" not in merchant("NETFLIX.COM LOS GATOS USA 09JAN 5264-7110-0000-0000")


@pytest.mark.xfail(strict=True, reason='A double space in "SI  SGP" leaves "SI" in the name')
def test_fault_a_double_space_before_the_country_makes_no_difference():
    assert merchant("GRAB* GPC-000000000000 SI  SGP 25MAR 5264-7110-0000-0000") == "GRAB"
