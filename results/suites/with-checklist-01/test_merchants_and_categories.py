"""Cleaning merchant names, and choosing a category by the first rule that applies."""

import sqlite3

import pytest

from helpers import CODES_TXT, build_database, query, read

from core.categoriser import MERCHANT_CATEGORY_MAP, categorise
from core.loader import build_code_cache, initialise_schema
from transaction_codes_loader import (
    CATEGORY_RULES,
    load_codes_into_db,
    parse_codes_file,
    seed_transaction_codes,
)


def merchant(description: str) -> str:
    return read(f'05/01/2025,"{description}",1,,')["merchant_name"].iloc[0]


# ── Merchant names ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("description, name", [
    ("GRAB* GPC-000000000000 SI SGP 25MAR 5264-7110-0000-0000", "GRAB"),
    ("GOOGLE*YOUTUBEPREMIUM G. SGP 30NOV 5264-7110-0000-0000", "YOUTUBE PREMIUM"),
    ("FP*FOOD PANDA SINGAPORE SGP 22APR 5264-7110-0000-0000", "FOOD PANDA"),
])
def test_documented_examples(description, name):
    assert merchant(description) == name


@pytest.mark.parametrize("description, name", [
    ("NETFLIX.COM SI SGP 09JAN 5264-7110-0000-0000 000000", "NETFLIX.COM"),
    ("WATSONS SINGAPORE SI SGP 08JAN 5264-7110-0000-0000", "WATSONS"),
    ("GRAB* A-5XYZ123 SI SGP 01JAN 5264-7110-0000-0000", "GRAB"),
    ("GRAB*FOOD A-1234 SI SGP 01JAN 5264-7110-0000-0000", "GRAB FOOD"),
    ("12345678 KOPI SHOP", "KOPI SHOP"),
    ("KOPI SHOP #01-23 MALL", "KOPI SHOP MALL"),
    ("ACME TRADING PTE LTD", "ACME TRADING"),
    ("KOPI SHOP SG", "KOPI SHOP"),
    ("KOPI    SHOP", "KOPI SHOP"),
    ("kopi shop", "KOPI SHOP"),
])
def test_card_and_reference_details_are_removed(description, name):
    assert merchant(description) == name


@pytest.mark.parametrize("description, name", [
    ("FAIRPRICE XTRA JURONG", "FAIRPRICE"),
    ("FAIRPRICE FINEST BUGIS", "FAIRPRICE"),
    ("NTUC FAIRPRICE BISHAN", "FAIRPRICE"),
    ("MCDONALDS BUGIS", "MCDONALD'S"),
    ("MCDONALD S JURONG", "MCDONALD'S"),
    ("COMFORTDELGRO 123", "COMFORT DELGRO"),
    ("CDG TAXI 123", "COMFORT DELGRO"),
    ("GRABFOOD ORDER", "GRAB FOOD"),
    ("GRAB CAR TRIP", "GRAB TRANSPORT"),
    ("GRAB TAXI TRIP", "GRAB TRANSPORT"),
    ("SP SERVICES BILL", "SINGAPORE POWER"),
    ("APPLE.COM/BILL SI SGP 01JAN", "APPLE.COM"),
    ("AMZNPRIMESG", "AMAZON PRIME"),
])
def test_branches_and_spellings_share_one_name(description, name):
    assert merchant(description) == name


def test_the_same_shop_on_different_days_is_one_merchant():
    df = read(
        "05/01/2025,GRAB* GPC-000000000001 SI SGP 05JAN 5264-7110-0000-0000,1,,",
        "06/02/2025,GRAB* GPC-999999999999 SI SGP 06FEB 4111-1111-1111-1111,1,,",
    )
    assert df["merchant_name"].unique().tolist() == ["GRAB"]


# ── Categories: the rules in order ───────────────────────────────────────────

@pytest.fixture(scope="module")
def codes(tmp_path_factory) -> dict[str, str]:
    """Each bank code and its category, read from the app's own code list."""
    path = tmp_path_factory.mktemp("codes") / "codes.db"
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    initialise_schema(conn)
    seed_transaction_codes(conn, parse_codes_file(str(CODES_TXT)))
    conn.commit()
    cache = build_code_cache(conn)
    conn.close()
    return cache


@pytest.mark.parametrize("code", ["AWL", "WDL", "ATM"])
@pytest.mark.parametrize("description", ["ATM BUGIS", "SPOTIFY"])
def test_rule_1_cash_codes_come_before_everything(codes, code, description):
    assert categorise(code, description, -50.0, codes) == "Cash Withdrawals"


@pytest.mark.parametrize("code", ["ICT", "GR", "GRP", "GRS", "GRC", "GRB", "IBG", "DCR", "DCRT", "PAY"])
@pytest.mark.parametrize("description", ["JOHN TAN", "SPOTIFY"])
def test_rule_2_two_way_codes_depend_on_the_sign(codes, code, description):
    assert categorise(code, description, 50.0, codes) == "Income"
    assert categorise(code, description, -50.0, codes) == "PayNow & FAST"


@pytest.mark.parametrize("code, category", [
    ("AIA", "Insurance"), ("ITR", "Transfers"), ("INT", "Income"),
])
@pytest.mark.parametrize("description", ["SOMETHING ELSE", "SPOTIFY"])
def test_rule_3_some_codes_decide_alone(codes, code, category, description):
    assert categorise(code, description, -50.0, codes) == category


@pytest.mark.parametrize("description, category", [
    ("SPOTIFY P1D2E3F4", "Subscriptions"),
    ("NETFLIX.COM", "Subscriptions"),
    ("FAIRPRICE XTRA JURONG", "Food & Drink"),
    ("FP*FOOD PANDA SINGAPORE", "Food & Drink"),
    ("COMFORT DELGRO TAXI", "Transport"),
    ("WATSONS SINGAPORE", "Health & Wellness"),
    ("SINGAPORE POWER SERVICES", "Utilities"),
    ("IKEA TAMPINES", "Shopping"),
    ("GOLDEN VILLAGE", "Entertainment"),
    ("COURSERA", "Education"),
    ("INTERACTIVE BROKERS", "Investments"),
    ("TOP-UP TO PAYLAH! : 91234567", "Transfers"),
    ("SALARY CREDIT JAN", "Income"),
])
@pytest.mark.parametrize("code", ["POS", "MST", None, "NOT-A-CODE"])
def test_rule_4_known_merchants_beat_general_and_unknown_codes(codes, code, description, category):
    assert categorise(code, description, -5.0, codes) == category


@pytest.mark.parametrize("description, category", [
    ("GRAB* GPC-0000", "Transport"),
    ("GRAB FOOD", "Food & Drink"),
    ("GRAB*FOOD A-1234", "Food & Drink"),
    ("GRAB SUBSCRIPTION", "Subscriptions"),
    ("AMAZON", "Shopping"),
    ("AMAZON PRIME", "Subscriptions"),
])
def test_rule_4_the_more_exact_name_wins(codes, description, category):
    assert categorise(None, description, -5.0, codes) == category


def test_rule_4_ignores_case(codes):
    assert categorise(None, "Spotify", -5.0, codes) == "Subscriptions"


@pytest.mark.parametrize("code", ["POS", "MST", "BAT", "NETS"])
def test_rule_5_general_codes_are_the_fallback(codes, code):
    assert categorise(code, "UNHEARD OF", -5.0, codes) == "Shopping"


@pytest.mark.parametrize("code", [None, "", float("nan"), "NOT-A-CODE"])
def test_rule_6_anything_else_is_uncategorised(codes, code):
    assert categorise(code, "UNHEARD OF", -5.0, codes) == "Uncategorised"


def test_every_category_the_rules_use_exists_in_the_database(tmp_path):
    db = build_database(tmp_path / "finance.db", "05/01/2025,SHOP,1,,POS")
    known = {name for (name,) in query(db, "SELECT name FROM Categories")}
    used = set(MERCHANT_CATEGORY_MAP.values()) | {category for _, category in CATEGORY_RULES}
    used |= {"Cash Withdrawals", "Income", "PayNow & FAST", "Uncategorised"}
    assert used <= known


# ── The bank's list of codes ─────────────────────────────────────────────────

def test_the_code_list_is_read_in_pairs(tmp_path):
    path = tmp_path / "codes.txt"
    path.write_text(
        "Transaction Codes/Descriptions\nExplanation\n"
        "AIA\nBill Payment to AIA Insurance\n\n"
        "ACO / ACOE\n  Cashier's Order  \n",
        encoding="utf-8",
    )
    assert parse_codes_file(str(path)) == {
        "AIA": "Bill Payment to AIA Insurance",
        "ACO": "Cashier's Order",
        "ACOE": "Cashier's Order",
    }


def test_loading_the_code_list_again_adds_nothing_and_keeps_changes(tmp_path):
    db = build_database(tmp_path / "finance.db", "05/01/2025,SHOP,1,,POS")
    before = query(db, "SELECT * FROM TransactionCodes ORDER BY code")
    assert len(before) > 900

    conn = sqlite3.connect(db)
    conn.execute(
        "UPDATE TransactionCodes SET category_id = "
        "(SELECT category_id FROM Categories WHERE name = 'Donations') WHERE code = 'AIA'"
    )
    conn.commit()
    conn.close()
    load_codes_into_db(db, str(CODES_TXT))

    assert query(db, "SELECT COUNT(*) FROM TransactionCodes") == [(len(before),)]
    assert query(
        db,
        "SELECT c.name FROM TransactionCodes t JOIN Categories c USING (category_id) WHERE t.code = 'AIA'",
    ) == [("Donations",)]
