"""
Merchant names, read after a full import. Test plan, section 2.

Known gap, not tested because the app does not do it yet: some references stay
in the name, so each one becomes a new merchant. Examples are
"SPOTIFY P1D2E3F4", "TOP-UP TO PAYLAH! : 91234567 TF000000000" and a card number
that does not follow "SGP" and a date.
"""

import pytest

from helpers import new_database, statement, transactions

CARD = " SI SGP 25MAR 5264-7110-0000-0000"


@pytest.fixture
def merchants(tmp_path):
    """Import descriptions, and return the merchant of each one in order."""

    def run(*descriptions):
        rows = [(f"{day:02}/01/2025", d, "1.00", "", "") for day, d in enumerate(descriptions, 1)]
        df = transactions(new_database(tmp_path / "finance.db", statement(*rows)))
        return df.sort_values("transaction_date")["merchant"].tolist()

    return run


@pytest.mark.parametrize(
    "description, merchant",
    [
        ("GRAB* GPC-000000000000 SI SGP 25MAR 5264-7110-0000-0000", "GRAB"),
        ("GOOGLE*YOUTUBEPREMIUM G. SGP 30NOV 5264-7110-0000-0000", "YOUTUBE PREMIUM"),
        ("FP*FOOD PANDA SINGAPORE SGP 22APR 5264-7110-0000-0000", "FOOD PANDA"),
    ],
)
@pytest.mark.parametrize("written", [str.upper, str.lower], ids=["upper", "lower"])
def test_the_examples_in_about(merchants, description, merchant, written):
    assert merchants(written(description)) == [merchant]


@pytest.mark.parametrize(
    "description, merchant",
    [
        ("KOPITIAM BUGIS", "KOPITIAM BUGIS"),
        ("Kopitiam Bugis", "KOPITIAM BUGIS"),
        ("  KOPITIAM    BUGIS  ", "KOPITIAM BUGIS"),
    ],
    ids=["nothing-to-remove", "mixed-case", "extra-spaces"],
)
def test_plain_names(merchants, description, merchant):
    assert merchants(description) == [merchant]


@pytest.mark.parametrize(
    "name", ["7-ELEVEN", "H&M", "STUFF'D", "4FINGERS", "24/7 FITNESS", "99 SPEED MART", "NETFLIX.COM"]
)
def test_a_shop_keeps_the_numbers_and_symbols_in_its_own_name(merchants, name):
    assert merchants(name, name + CARD) == [name, name]


@pytest.mark.parametrize(
    "one, other",
    [
        pytest.param(
            "GRAB* GPC-000000000000 SI SGP 25MAR 5264-7110-0000-0000",
            "GRAB* GPC-123456789012 SI SGP 02APR 5264-7110-1111-2222",
            id="grab-reference",
        ),
        pytest.param("GRAB*A-7XK2P9Q" + CARD, "GRAB*A-1BC9D8E" + CARD, id="grab-ride-reference"),
        pytest.param(
            "WATSONS BUGIS SI SGP 08JAN 5264-7110-0000-0000 000000",
            "WATSONS BUGIS SGP 19DEC 4119-1100-9999-8888 123456",
            id="card-and-date",
        ),
        pytest.param("12345678 COLD STORAGE", "87654321 COLD STORAGE", id="number-in-front"),
        pytest.param("COLD STORAGE #1234", "COLD STORAGE #98", id="number-behind"),
    ],
)
def test_references_do_not_split_a_shop_in_two(merchants, one, other):
    first, second = merchants(one, other)
    assert first == second
    assert first in {"GRAB", "WATSONS BUGIS", "COLD STORAGE"}


@pytest.mark.parametrize(
    "one, other",
    [
        ("NTUC FAIRPRICE", "FAIRPRICE XTRA JURONG"),
        ("FAIRPRICE", "FAIRPRICE FINEST BUGIS"),
        ("MCDONALDS", "MCDONALD'S"),
        ("COMFORTDELGRO", "COMFORT TAXI"),
        ("APPLE.COM/BILL", "APPLE COM BILL"),
        ("SP SERVICES", "SINGAPORE POWER"),
        ("SHOPEE", "SHOPEE SINGAPORE PTE LTD"),
    ],
)
def test_other_names_of_one_company_give_the_same_merchant(merchants, one, other):
    first, second = merchants(one, other)
    assert first == second


@pytest.mark.parametrize(
    "one, other",
    [
        ("KOPITIAM BUGIS", "KOPITIAM CLEMENTI"),
        ("GRAB" + CARD, "GRAB*FOOD" + CARD),
        ("SHOPEE", "SHOPEEPAY"),
    ],
)
def test_different_shops_stay_apart(merchants, one, other):
    first, second = merchants(one, other)
    assert first != second
