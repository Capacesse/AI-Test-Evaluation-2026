"""Turning a bank description into a merchant name (test plan, section 2)."""

import pytest

from helpers import read_statement, statement

CARD = "5264-7110-0000-0000"


def merchant(description: str) -> str:
    [name] = read_statement(statement(("05/01/2025", description, "1.00", "", "POS")))["merchant_name"]
    return name


@pytest.mark.parametrize("description, expected", [
    (f"GRAB* GPC-000000000000 SI SGP 25MAR {CARD}", "GRAB"),
    (f"GOOGLE*YOUTUBEPREMIUM G. SGP 30NOV {CARD}", "YOUTUBE PREMIUM"),
    (f"FP*FOOD PANDA SINGAPORE SGP 22APR {CARD}", "FOOD PANDA"),
])
def test_the_examples_in_about_md(description, expected):
    assert merchant(description) == expected


@pytest.mark.parametrize("description, expected", [
    ("KOPI CORNER", "KOPI CORNER"),
    ("kopi corner", "KOPI CORNER"),
    ("  KOPI    CORNER  ", "KOPI CORNER"),
    (f"kopi corner si sgp 25mar {CARD}", "KOPI CORNER"),
    (f"grab* gpc-000000000000 si sgp 25mar {CARD}", "GRAB"),
])
def test_letter_case_and_extra_spaces_do_not_matter(description, expected):
    assert merchant(description) == expected


@pytest.mark.parametrize("name", [
    "7-ELEVEN", "H&M", "4FINGERS", "DISNEY+", "STUFF'D", "24 HOUR GYM", "E.L.F. COSMETICS", "M1 SHOP",
])
def test_numbers_and_symbols_in_a_shop_s_own_name_are_kept(name):
    assert merchant(name) == name
    assert merchant(f"{name} SI SGP 25MAR {CARD} 000000") == name


@pytest.mark.parametrize("description, expected", [
    (f"KOPI CORNER SI SGP 25MAR {CARD}", "KOPI CORNER"),
    (f"KOPI CORNER SGP 25MAR {CARD} 000000", "KOPI CORNER"),
    ("12345678 KOPI CORNER", "KOPI CORNER"),
    ("KOPI CORNER #8842731", "KOPI CORNER"),
    ("KOPI CORNER *8842731", "KOPI CORNER"),
    ("KOPI CORNER SINGAPORE", "KOPI CORNER"),
    ("KOPI CORNER PTE LTD", "KOPI CORNER"),
    ("KOPI CORNER SG", "KOPI CORNER"),
])
def test_what_the_bank_adds_to_a_name_is_removed(description, expected):
    assert merchant(description) == expected


@pytest.mark.parametrize("name", ["SINGAPORE POWER SERVICES", "SGP BOOKS", "1984 BOOKS", "BIG SGP BOOKS"])
def test_a_name_that_only_resembles_what_the_bank_adds_is_kept(name):
    assert merchant(name) == name


@pytest.mark.parametrize("one, other", [
    (f"GRAB* GPC-000000000000 SI SGP 25MAR {CARD}", "GRAB* GPC-999888777666 SI SGP 02APR 4119-1100-2222-3333"),
    (f"GRAB* A-7XK2PQ9WTZ SI SGP 25MAR {CARD}", f"GRAB* A-8BB1QQ4RST SI SGP 01MAY {CARD}"),
    (f"KOPI CORNER SI SGP 25MAR {CARD} 000000", "KOPI CORNER SI SGP 26MAR 4119-1100-2222-3333 123456"),
    ("KOPI CORNER #1001", "KOPI CORNER #2002"),
    ("11112222 KOPI CORNER", "33334444 KOPI CORNER"),
])
def test_one_shop_with_different_reference_numbers_is_one_merchant(one, other):
    assert merchant(one) == merchant(other)


@pytest.mark.parametrize("spellings, expected", [
    (("NTUC FAIRPRICE", "FAIRPRICE XTRA JURONG", "FAIRPRICE FINEST"), "FAIRPRICE"),
    (("GRAB*FOOD", "GRAB*FOOD A-7XK2PQ9", "GRABFOOD", "GRAB FOOD"), "GRAB FOOD"),
    (("GRAB CAR", "GRAB TAXI", "GRAB RIDE"), "GRAB TRANSPORT"),
    (("MCDONALDS", "MCDONALD S", "MCDONALD'S"), "MCDONALD'S"),
    (("COMFORTDELGRO", "COMFORT TAXI", "CDG TAXI"), "COMFORT DELGRO"),
    (("SP SERVICES",), "SINGAPORE POWER"),
    (("APPLE.COM/BILL", "APPLE COM BILL"), "APPLE.COM"),
    (("AMZNPRIMESG",), "AMAZON PRIME"),
])
def test_other_spellings_of_a_known_shop_are_one_merchant(spellings, expected):
    assert {merchant(spelling) for spelling in spellings} == {expected}


def test_grab_rides_and_grab_food_stay_apart():
    assert merchant(f"GRAB* GPC-000000000000 SI SGP 25MAR {CARD}") != merchant("GRAB*FOOD A-7XK2PQ9")


def test_the_description_itself_is_kept_in_full():
    description = f"GRAB* GPC-000000000000 SI SGP 25MAR {CARD}"
    clean = read_statement(statement(("05/01/2025", description, "1.00", "", "")))

    assert clean["description"].tolist() == [description]
