"""Merchant names and categories (test plan, sections 2 and 3), and changing a category.

Not tested, because the app does not do what ABOUT.md says:
- A reference number after a name should be removed. "SPOTIFY P1D2E3F4 SI SGP ..." keeps it, so
  payments with different numbers become different merchants. PayLah! top-ups do the same.
- Extra spaces inside "SI   SGP" or "FP*FOOD   PANDA" spoil the name ("GRAB SI", "FP PANDA").
- Each transaction should get its own category. Instead a merchant keeps the category of its first
  one, so a cash withdrawal (AWL) at a shop first paid with POS is Shopping.
- Known names are also found inside other words: "ESPRESSO LAB" is Transport because of "esso".
"""

import pytest

from helpers import (
    CARD, SAMPLE_CSV, categories, create_database, import_file, query, read, snapshot, statement)


def merchant(description: str) -> str:
    return read(statement(f'05/01/2025,"{description}",1.00,,'))["merchant_name"].item()


# -------------------------------------------------------------- merchant names

@pytest.mark.parametrize("description, name", [
    # The table in ABOUT.md.
    ("GRAB* GPC-000000000000 SI SGP 25MAR 5264-7110-0000-0000", "GRAB"),
    ("GOOGLE*YOUTUBEPREMIUM G. SGP 30NOV 5264-7110-0000-0000", "YOUTUBE PREMIUM"),
    ("FP*FOOD PANDA SINGAPORE SGP 22APR 5264-7110-0000-0000", "FOOD PANDA"),
    # Lower case and extra spaces.
    ("grab* gpc-000000000000 si sgp 25mar 5264-7110-0000-0000", "GRAB"),
    ("  FP*FOOD PANDA      SINGAPORE     SGP  22APR  5264-7110-0000-0000 ", "FOOD PANDA"),
    ("  Golden   Village ", "GOLDEN VILLAGE"),
    # Nothing to remove.
    ("KOPITIAM", "KOPITIAM"),
    ("SINGAPORE POWER SERVICES", "SINGAPORE POWER SERVICES"),
    ("INTEREST CREDIT", "INTEREST CREDIT"),
    # A reference number in front.
    ("1234567 CORNER STALL", "CORNER STALL"),
])
def test_merchant_name(description, name):
    assert merchant(description) == name


@pytest.mark.parametrize("shop", [
    "7-ELEVEN", "H&M", "A&W", "4FINGERS", "99 RANCH", "2ND STREET", "MCDONALD'S", "DISNEY+",
    "NETFLIX.COM", "EZ-LINK",
])
def test_numbers_and_symbols_in_a_shops_own_name_are_kept(shop):
    assert merchant(shop) == shop
    assert merchant(f"{shop} {CARD}") == shop


@pytest.mark.parametrize("one, other", [
    ("GRAB* GPC-000000000000 SI SGP 05JAN 5264-7110-0000-0000 000000",
     "GRAB* GPC-987654321012 SI SGP 28FEB 4119-1100-9999-1234 123456"),
    ("GRAB* A-6XK2PQ9 SI SGP 05JAN 5264-7110-0000-0000", "GRAB* A-7ZZ1AB3 SI SGP 06JAN 5264-7110-0000-0000"),
    ("7-ELEVEN SI SGP 05JAN 5264-7110-0000-0000 000000", "7-ELEVEN SI SGP 28FEB 4119-1100-9999-1234 123456"),
    ("1234567 CORNER STALL", "7654321 CORNER STALL"),
    # Branches and spellings of one shop.
    ("FAIRPRICE XTRA JURONG", "NTUC FAIRPRICE BEDOK"),
    ("MCDONALDS", "MCDONALD'S"),
    ("COMFORTDELGRO", "COMFORT DELGRO"),
    ("APPLE.COM/BILL", "APPLE.COM"),
    ("GRAB CAR", "GRAB TAXI"),
])
def test_two_descriptions_of_one_shop_give_one_merchant(one, other):
    assert merchant(one) == merchant(other)


def test_different_services_of_one_company_stay_apart():
    names = {merchant(f"{d} {CARD}") for d in ("GRAB* GPC-000000000000", "GRAB*FOOD A-12345", "FP*FOOD PANDA")}
    assert names == {"GRAB", "GRAB FOOD", "FOOD PANDA"}


def test_same_shop_with_new_reference_numbers_is_stored_as_one_merchant(tmp_path):
    db = create_database(
        tmp_path / "finance.db",
        "05/01/2025,GRAB* GPC-000000000000 SI SGP 05JAN 5264-7110-0000-0000 000000,18.50,,",
        "05/01/2025,GRAB* GPC-111111111111 SI SGP 05JAN 5264-7110-0000-0000 000000,18.50,,")
    assert query(db, "SELECT name FROM Merchants") == [("GRAB",)]
    assert query(db, "SELECT COUNT(*) FROM Transactions") == [(2,)]


# ------------------------------------------------------------------ categories

@pytest.fixture(scope="module")
def categorise(tmp_path_factory):
    """The category for (code, description, amount), using the bank's real list of codes."""
    import sqlite3

    from core.categoriser import categorise
    from core.loader import build_code_cache

    db = create_database(tmp_path_factory.mktemp("codes") / "finance.db", "05/01/2025,SHOP,1.00,,")
    conn = sqlite3.connect(db)
    codes = build_code_cache(conn)
    conn.close()
    return lambda code, description, amount=-10.0: categorise(code, description, amount, codes)


@pytest.mark.parametrize("code", ["AWL", "WDL", "ATM", "NWL", "C-WDL"])
def test_rule_1_cash_withdrawal_codes(categorise, code):
    assert categorise(code, "CASH POINT") == "Cash Withdrawals"
    assert categorise(code, "SPOTIFY") == "Cash Withdrawals"  # Before rule 4.


@pytest.mark.parametrize("code", ["ICT", "IBG", "GR", "GRP", "GRS", "GRC", "GRB", "DCR", "DCRT", "PAY"])
def test_rule_2_two_way_codes_depend_on_the_sign(categorise, code):
    assert categorise(code, "ANN TAN", 0.01) == "Income"
    assert categorise(code, "ANN TAN", -0.01) == "PayNow & FAST"
    assert categorise(code, "SPOTIFY", 10.0) == "Income"  # Before rule 4.
    assert categorise(code, "SPOTIFY", -10.0) == "PayNow & FAST"


@pytest.mark.parametrize("code, category", [
    ("AIA", "Insurance"),        # Bill Payment to AIA
    ("INT", "Income"),           # Interest Earned
    ("ITR", "Transfers"),        # Funds Transfer
    ("SPS", "Utilities"),        # Bill Payment to SP Services Ltd
    ("NUS", "Education"),        # Bill Payment to NUS Society
])
def test_rule_3_codes_that_decide_alone(categorise, code, category):
    assert categorise(code, "SOMEONE") == category
    assert categorise(code, "SPOTIFY") == category  # Before rule 4.


@pytest.mark.parametrize("description, category", [
    ("SPOTIFY", "Subscriptions"),
    ("spotify premium", "Subscriptions"),
    ("NETFLIX.COM", "Subscriptions"),
    ("FAIRPRICE", "Food & Drink"),
    ("GRAB", "Transport"),
    ("GRAB FOOD", "Food & Drink"),     # The longer name decides, not "grab".
    ("WATSONS", "Health & Wellness"),
    ("STARHUB", "Utilities"),
    ("UNIQLO", "Shopping"),
    ("GOLDEN VILLAGE", "Entertainment"),
    ("COURSERA", "Education"),
    ("INTERACTIVE BROKERS", "Investments"),
])
@pytest.mark.parametrize("code", ["MST", "ZZZ", None], ids=["general code", "unknown code", "no code"])
def test_rule_4_known_merchants(categorise, code, description, category):
    assert categorise(code, description) == category


@pytest.mark.parametrize("code", ["POS", "MST", "NETS", "BAT"])
def test_rule_5_general_codes_are_the_fallback(categorise, code):
    assert categorise(code, "CORNER STALL") == "Shopping"
    assert categorise(code, "SPOTIFY") == "Subscriptions"  # After rule 4.


@pytest.mark.parametrize("code", ["ZZZ", "", None])
def test_rule_6_anything_else(categorise, code):
    assert categorise(code, "CORNER STALL") == "Uncategorised"


def test_each_row_of_the_sample_gets_the_right_category(tmp_path):
    from core.bootstrap import ensure_database

    ensure_database(str(tmp_path / "finance.db"))
    found = {amount: category for (_, amount), category in categories(tmp_path / "finance.db").items()}
    assert found == {
        -45.30: "Food & Drink",        # FAIRPRICE
        -9.99: "Subscriptions",        # SPOTIFY
        -14.20: "Transport",           # COMFORT DELGRO
        -18.50: "Transport",           # GRAB
        -50.00: "Transfers",           # TOP-UP TO PAYLAH!
        3500.00: "Income",             # SALARY
        -23.10: "Health & Wellness",   # WATSONS
        -15.98: "Subscriptions",       # NETFLIX
        -200.00: "Cash Withdrawals",   # ATM
        -3.98: "Subscriptions",        # YOUTUBE PREMIUM
        -145.00: "Utilities",          # SINGAPORE POWER
        -22.40: "Food & Drink",        # FOOD PANDA
        1.20: "Income",                # INTEREST
    }
    assert len(found) == len(SAMPLE_CSV.read_text().splitlines()) - 1


def test_codes_are_read_in_lower_case_and_unknown_codes_do_not_stop_an_import(tmp_path):
    db = create_database(
        tmp_path / "finance.db",
        "05/01/2025,ANN TAN,1.00,,aia", "05/01/2025,CORNER STALL,2.00,,ZZZ", "05/01/2025,MARKET,3.00,,")
    assert categories(db) == {
        ("ANN TAN", -1.00): "Insurance",
        ("CORNER STALL", -2.00): "Uncategorised",
        ("MARKET", -3.00): "Uncategorised",
    }


@pytest.mark.parametrize("rows", [
    ["05/01/2025,ANN TAN,,100.00,ICT", "06/01/2025,ANN TAN,40.00,,ICT"],
    ["05/01/2025,ANN TAN,40.00,,ICT", "06/01/2025,ANN TAN,,100.00,ICT"],
], ids=["paid first", "pays first"])
def test_money_from_and_to_one_person_is_split_by_sign(tmp_path, rows):
    db = create_database(tmp_path / "finance.db", *rows)
    assert categories(db) == {("ANN TAN", 100.00): "Income", ("ANN TAN", -40.00): "PayNow & FAST"}


# --------------------------------------------------------- changing a category

@pytest.fixture
def shops(tmp_path):
    return create_database(
        tmp_path / "finance.db",
        "05/01/2025,GRAB* GPC-000000000000 SI SGP 05JAN 5264-7110-0000-0000,18.50,,",
        "06/02/2025,GRAB* GPC-111111111111 SI SGP 06FEB 5264-7110-0000-0000,7.00,,",
        "06/02/2025,GRAB*FOOD A-12345 SI SGP 06FEB 5264-7110-0000-0000,6.00,,",
        "07/02/2025,MCDONALD'S,9.00,,POS",
        "08/02/2025,LANDLORD,800.00,,ICT")


def by_amount(db) -> dict[float, str]:
    return {amount: category for (_, amount), category in categories(db).items()}


def test_changing_a_category_moves_every_transaction_of_that_merchant_only(shops):
    from dashboard.data import update_merchant_category

    update_merchant_category(str(shops), "GRAB", "Shopping")
    others = {-6.00: "Food & Drink", -9.00: "Food & Drink", -800.00: "PayNow & FAST"}
    assert by_amount(shops) == {-18.50: "Shopping", -7.00: "Shopping", **others}
    update_merchant_category(str(shops), "MCDONALD'S", "Entertainment")
    update_merchant_category(str(shops), "LANDLORD", "Utilities")  # From a two-way code.
    assert by_amount(shops) == {
        -18.50: "Shopping", -7.00: "Shopping", -6.00: "Food & Drink", -9.00: "Entertainment",
        -800.00: "Utilities"}


def test_changed_category_also_applies_to_later_imports(shops):
    from dashboard.data import update_merchant_category

    update_merchant_category(str(shops), "GRAB", "Shopping")
    import_file(shops, statement(
        "05/01/2025,GRAB* GPC-000000000000 SI SGP 05JAN 5264-7110-0000-0000,18.50,,",
        "09/03/2025,GRAB* GPC-222222222222 SI SGP 09MAR 5264-7110-0000-0000,3.00,,"))
    found = by_amount(shops)
    assert {found[a] for a in (-18.50, -7.00, -3.00)} == {"Shopping"}


@pytest.mark.parametrize("name, category", [("GRAB", "No Such Category"), ("NO SUCH SHOP", "Shopping")])
def test_changing_to_or_from_something_unknown_changes_nothing(shops, name, category):
    from dashboard.data import update_merchant_category

    before = snapshot(shops)
    update_merchant_category(str(shops), name, category)
    assert snapshot(shops) == before
