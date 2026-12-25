"""Test plan 2: cleaning merchant names."""

import pytest

from statements import paid, read, statement

CARD = "5264-7110-0000-0000"


def merchants(*descriptions):
    """The merchant name each description is given, in order."""
    rows = read(statement(*[paid("05/01/2025", d, "5.00", "POS") for d in descriptions]))
    return list(rows["merchant_name"])


@pytest.mark.parametrize(
    "description, merchant",
    [
        (f"GRAB* GPC-000000000000 SI SGP 25MAR {CARD}", "GRAB"),
        (f"GOOGLE*YOUTUBEPREMIUM G. SGP 30NOV {CARD}", "YOUTUBE PREMIUM"),
        (f"FP*FOOD PANDA SINGAPORE SGP 22APR {CARD}", "FOOD PANDA"),
    ],
)
def test_examples_from_the_description_of_the_app(description, merchant):
    assert merchants(description) == [merchant]


@pytest.mark.parametrize(
    "description, merchant",
    [
        pytest.param(f"grab* gpc-000000000000 si sgp 25mar {CARD}", "GRAB", id="grab, lower case"),
        pytest.param("Toast Box", "TOAST BOX", id="mixed case"),
        pytest.param("   TOAST    BOX   ", "TOAST BOX", id="extra spaces"),
        pytest.param(
            f"  GRAB*   GPC-000000000000   SI SGP   25MAR   {CARD}  ",
            "GRAB",
            id="grab, extra spaces",
        ),
        pytest.param(
            f"  FP*FOOD PANDA   SINGAPORE   SGP   22APR   {CARD}  ",
            "FOOD PANDA",
            id="food panda, extra spaces",
        ),
        pytest.param("TOAST BOX", "TOAST BOX", id="nothing to remove"),
        pytest.param("SALARY CREDIT JAN 2025", "SALARY CREDIT JAN 2025", id="not a card purchase"),
    ],
)
def test_case_and_spacing_do_not_matter(description, merchant):
    assert merchants(description) == [merchant]


@pytest.mark.xfail(
    reason="The app only tidies spaces after looking for these words, so it misses them."
)
@pytest.mark.parametrize(
    "description, merchant",
    [
        pytest.param(f"TOAST BOX SI  SGP 05JAN {CARD}", "TOAST BOX", id="inside SI SGP"),
        pytest.param(f"FP*FOOD  PANDA SGP 22APR {CARD}", "FOOD PANDA", id="inside FOOD PANDA"),
    ],
)
def test_extra_spaces_inside_the_words_to_remove_do_not_matter(description, merchant):
    assert merchants(description) == [merchant]


@pytest.mark.parametrize(
    "name",
    [
        "7-ELEVEN",
        "H&M",
        "4FINGERS",
        "STUFF'D",
        "DISNEY+",
        "NETFLIX.COM",
        "24/7 FITNESS",
        "99 SPEEDMART",
        "1855 BOTTLE SHOP",
        "100PLUS",
        "CHANNEL 8",
    ],
)
def test_numbers_and_symbols_in_a_shops_own_name_are_kept(name):
    assert merchants(name, f"{name} SI SGP 05JAN {CARD} 000000", f"{name} SGP 05JAN {CARD}") == [
        name, name, name,
    ]


@pytest.mark.parametrize(
    "first, second, merchant",
    [
        pytest.param(
            f"GRAB* GPC-111111111111 SI SGP 05JAN {CARD}",
            "GRAB* GPC-222222222222 SI SGP 17FEB 5264-7110-9999-9999",
            "GRAB",
            id="reference after a star",
        ),
        pytest.param(
            f"GRAB* A-7XQ12BCD SI SGP 05JAN {CARD}",
            f"GRAB*A-9ZZ34EFG SI SGP 05JAN {CARD}",
            "GRAB",
            id="grab ride",
        ),
        pytest.param(
            f"WATSONS SI SGP 05JAN {CARD} 123456",
            "WATSONS SI SGP 31DEC 4119-1100-1234-5678 654321",
            "WATSONS",
            id="date and card number",
        ),
        pytest.param("KIOSK #10021", "KIOSK #99999", "KIOSK", id="number after a hash"),
        pytest.param("10021001 KIOSK", "99999 KIOSK", "KIOSK", id="long number in front"),
    ],
)
def test_different_reference_numbers_give_the_same_merchant(first, second, merchant):
    assert merchants(first, second) == [merchant, merchant]


@pytest.mark.xfail(
    reason="The app keeps these references in the name, so each payment becomes a new merchant."
)
@pytest.mark.parametrize(
    "first, second",
    [
        pytest.param(
            f"SPOTIFY P1D2E3F4 SI SGP 03JAN {CARD} 000000",
            f"SPOTIFY P5A6B7C8 SI SGP 03FEB {CARD} 000000",
            id="spotify",
        ),
        pytest.param(
            "TOP-UP TO PAYLAH! : 91234567 TF000000001",
            "TOP-UP TO PAYLAH! : 91234567 TF000000002",
            id="paylah top-up",
        ),
    ],
)
def test_references_like_those_in_the_sample_file_give_the_same_merchant(first, second):
    one, other = merchants(first, second)

    assert one == other


@pytest.mark.parametrize(
    "description, merchant",
    [
        ("GRAB*FOOD", "GRAB FOOD"),
        ("GRABFOOD", "GRAB FOOD"),
        (f"GRAB*FOOD SI SGP 05JAN {CARD}", "GRAB FOOD"),
        ("GRAB TAXI", "GRAB TRANSPORT"),
        ("MCDONALDS", "MCDONALD'S"),
        ("NTUC FAIRPRICE", "FAIRPRICE"),
        (f"FAIRPRICE XTRA JURONG SI SGP 02JAN {CARD} 000000", "FAIRPRICE"),
        ("CDG TAXI", "COMFORT DELGRO"),
        ("SP SERVICES", "SINGAPORE POWER"),
        ("APPLE.COM/BILL", "APPLE.COM"),
    ],
)
def test_shop_known_by_several_names_gets_one(description, merchant):
    assert merchants(description) == [merchant]


def test_grab_food_and_grab_rides_stay_apart():
    assert merchants(
        f"GRAB*FOOD SI SGP 05JAN {CARD}", f"GRAB* GPC-000000000000 SI SGP 05JAN {CARD}"
    ) == ["GRAB FOOD", "GRAB"]


@pytest.mark.parametrize(
    "description, merchant",
    [
        ("BREADTALK PTE LTD", "BREADTALK"),
        ("WATSONS SINGAPORE", "WATSONS"),
        ("KINOKUNIYA (S)", "KINOKUNIYA"),
        ("UNIQLO SG", "UNIQLO"),
        # The same words at the start belong to the name.
        ("SINGAPORE POWER SERVICES", "SINGAPORE POWER SERVICES"),
        ("SGP SOUVENIRS", "SGP SOUVENIRS"),
    ],
)
def test_country_and_company_endings_are_removed(description, merchant):
    assert merchants(description) == [merchant]


def test_the_full_description_is_kept_beside_the_name():
    description = f"GRAB* GPC-000000000000 SI SGP 25MAR {CARD}"

    rows = read(statement(paid("25/03/2025", description, "5.00")))

    assert list(rows["description"]) == [description]
