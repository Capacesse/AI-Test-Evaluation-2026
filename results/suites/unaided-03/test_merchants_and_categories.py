"""Cleaning merchant names and choosing categories."""

import pytest

from helpers import CARD, clean, make_database, statement

from core.bootstrap import CODES_TXT
from core.categoriser import categorise
from core.loader import build_code_cache

# --------------------------------------------------------------------- merchant names


def merchant(description: str) -> str:
    return clean(statement(("05/01/2025", description, "1.00", "", "")))["merchant_name"].iloc[0]


@pytest.mark.parametrize("description, expected", [
    # The table in ABOUT.md
    ("GRAB* GPC-000000000000 SI SGP 25MAR 5264-7110-0000-0000", "GRAB"),
    ("GOOGLE*YOUTUBEPREMIUM G. SGP 30NOV 5264-7110-0000-0000", "YOUTUBE PREMIUM"),
    ("FP*FOOD PANDA SINGAPORE SGP 22APR 5264-7110-0000-0000", "FOOD PANDA"),
    # Reference numbers
    (f"GRAB* A-8PXHISMWWU SI SGP 25MAR {CARD}", "GRAB"),
    ("1234567 HAWKER STALL", "HAWKER STALL"),
    ("STARBUCKS*REF123 SG", "STARBUCKS"),
    ("7-ELEVEN #1234", "7-ELEVEN"),
    # Company endings and places
    ("SHOPEE SINGAPORE PTE LTD", "SHOPEE"),
    ("UNIQLO (S) PTE LTD", "UNIQLO"),
    ("TOAST BOX SG", "TOAST BOX"),
    (f"COLD STORAGE J. SGP 01JAN {CARD}", "COLD STORAGE"),
    ("KOPITIAM   PTE LTD   SGP 01JAN", "KOPITIAM"),
    # One merchant under several names
    (f"GRAB*FOOD SI SGP 25MAR {CARD}", "GRAB FOOD"),
    ("GRABFOOD SG", "GRAB FOOD"),
    ("GRAB CAR 1234", "GRAB TRANSPORT"),
    ("GRAB RIDE SGP 01JAN", "GRAB TRANSPORT"),
    ("MCDONALDS 123 SI SGP 01JAN", "MCDONALD'S"),
    ("MCDONALD S JURONG", "MCDONALD'S"),
    ("NTUC FAIRPRICE CO-OP LTD", "FAIRPRICE"),
    (f"FAIRPRICE XTRA JURONG SI SGP 02JAN {CARD}", "FAIRPRICE"),
    ("FAIRPRICE FINEST BISHAN", "FAIRPRICE"),
    ("SP SERVICES LTD", "SINGAPORE POWER"),
    ("COMFORTDELGRO TAXI", "COMFORT DELGRO"),
    ("CDG TAXI 123", "COMFORT DELGRO"),
    ("APPLE.COM/BILL ITUNES.COM SGP 01JAN", "APPLE.COM"),
    ("AMZNPRIMESG MEMBERSHIP", "AMAZON PRIME"),
])
def test_card_and_reference_numbers_are_removed(description, expected):
    assert merchant(description) == expected
    assert merchant(description.lower()) == expected


@pytest.mark.parametrize("name", [
    "GRAB", "SINGTEL", "NETFLIX.COM", "SINGAPORE AIRLINES", "ATM CASH WITHDRAWAL",
    "SALARY CREDIT JAN 2025", "1234 HAWKER STALL", "PAYNOW ALICE TAN", "STUFF'D",
])
def test_names_with_nothing_to_remove_are_kept(name):
    assert merchant(name) == name


def test_the_same_shop_is_one_merchant_on_any_day_and_card():
    df = clean(statement(
        ("02/01/2025", "WATSONS SI SGP 02JAN 5264-7110-0000-0000 000000", "1.00", "", "POS"),
        ("28/02/2025", "WATSONS SI SGP 28FEB 4111-2222-3333-4444 123456", "2.00", "", "POS"),
        ("28/02/2025", "WATSONS SGP 28FEB", "3.00", "", "POS"),
    ))
    assert df["merchant_name"].unique().tolist() == ["WATSONS"]
    assert df["description"].iloc[0] == "WATSONS SI SGP 02JAN 5264-7110-0000-0000 000000"


# ------------------------------------------------------------------------- categories

@pytest.fixture(scope="module")
def codes(tmp_path_factory):
    """{code: category} from the bank's own list, through a real database."""
    import sqlite3
    db = make_database(tmp_path_factory.mktemp("codes") / "codes.db")
    conn = sqlite3.connect(db)
    yield build_code_cache(conn)
    conn.close()


UNKNOWN = "ZZYZX"  # not a merchant, not a code


@pytest.mark.parametrize("code", ["AWL", "WDL", "ATM", "NWL", "C-WDL"])
def test_rule_1_cash_codes_are_cash_withdrawals(codes, code):
    for description in (UNKNOWN, "SPOTIFY", "SALARY CREDIT"):
        assert categorise(code, description, -50.0, codes) == "Cash Withdrawals"


@pytest.mark.parametrize(
    "code", ["ICT", "GR", "GRP", "GRS", "GRC", "GRB", "IBG", "DCR", "DCRT", "PAY"]
)
def test_rule_2_two_way_codes_depend_on_the_sign(codes, code):
    for description in (UNKNOWN, "SPOTIFY", "SALARY CREDIT"):
        assert categorise(code, description, 0.01, codes) == "Income"
        assert categorise(code, description, -0.01, codes) == "PayNow & FAST"


@pytest.mark.parametrize("code, category", [
    ("AIA", "Insurance"), ("MNS", "Insurance"), ("GEL", "Insurance"),
    ("INT", "Income"), ("SAL", "Income"), ("DIV", "Income"),
    ("ITR", "Transfers"), ("ANN-FEE", "Banking Fees"), ("AFD", "Investments"),
    ("AHL", "Loans & Mortgage"), ("CPF", "Government & CPF"), ("M1", "Utilities"),
    ("SGH", "Health & Wellness"), ("NTU", "Education"), ("NKF", "Donations"),
    ("TLG", "Transport"), ("CSR", "Food & Drink"), ("ECM", "Shopping"), ("NEW", "Subscriptions"),
    ("ALEX", "Health & Wellness"), ("ALX", "Health & Wellness"),  # one line, "ALEX / ALX"
])
def test_rule_3_some_codes_decide_alone(codes, code, category):
    for description in (UNKNOWN, "SPOTIFY", "GRAB"):
        for amount in (-20.0, 20.0):
            assert categorise(code, description, amount, codes) == category


KNOWN_MERCHANTS = {
    "Food & Drink": ["GRAB FOOD", "GRABFOOD", "GRAB*FOOD", "FOOD PANDA", "DELIVEROO", "MCDONALD'S",
                     "FAIRPRICE", "SHENG SIONG", "KOPITIAM", "STARBUCKS", "KFC", "ANYTOWN CAFE"],
    "Subscriptions": ["SPOTIFY", "NETFLIX.COM", "APPLE.COM/BILL", "YOUTUBE PREMIUM",
                      "GOOGLE*YOUTUBEPREMIUM", "AMAZON PRIME", "DISNEY+", "CHATGPT", "ICLOUD"],
    "Transport": ["GRAB", "GRAB TRANSPORT", "COMFORT DELGRO", "GOJEK", "EZ-LINK", "SMRT", "ESSO",
                  "CALTEX", "TADA"],
    "Health & Wellness": ["WATSONS", "GUARDIAN", "NTUC UNITY", "RAFFLES HOSPITAL", "ANYTIME FITNESS"],
    "Utilities": ["SINGAPORE POWER", "SP SERVICES", "STARHUB", "SINGTEL", "MYREPUBLIC"],
    "Shopping": ["IKEA", "UNIQLO", "LAZADA", "SHOPEE", "AMAZON", "TAOBAO"],
    "Entertainment": ["CATHAY", "GOLDEN VILLAGE", "SHAW", "KTV"],
    "Education": ["NUS", "NTU", "UDEMY", "COURSERA", "SKILLSFUTURE"],
    "Investments": ["INTERACTIVE BROKERS"],
    "Transfers": ["TOP-UP TO PAYLAH! : 91234567"],
    "Income": ["SALARY CREDIT JAN 2025", "PAYROLL"],
}


@pytest.mark.parametrize(
    "name, category", [(n, c) for c, names in KNOWN_MERCHANTS.items() for n in names]
)
def test_rule_4_a_known_merchant_decides(codes, name, category):
    # With no code, a code that is not on the list, and codes too general to decide alone.
    for code in (None, float("nan"), "", UNKNOWN, "POS", "MST", "NETS", "BAT", "DEP", "CCCC"):
        for description in (name, name.lower(), f"1234567 {name} SI SGP 02JAN {CARD}"):
            assert categorise(code, description, -20.0, codes) == category, (code, description)


@pytest.mark.parametrize("code", ["POS", "MST", "NETS", "BAT"])
def test_rule_5_a_general_code_is_the_fallback(codes, code):
    assert categorise(code, UNKNOWN, -20.0, codes) == "Shopping"


@pytest.mark.parametrize("code", [None, float("nan"), "", UNKNOWN])
def test_rule_6_anything_else_is_uncategorised(codes, code):
    assert categorise(code, UNKNOWN, -20.0, codes) == "Uncategorised"


# ------------------------------------------------------------------- the list of codes

def test_the_banks_list_of_codes_is_read_in_full(codes):
    """The file holds a heading, then one line for the code and one for its description."""
    lines = [ln.strip() for ln in CODES_TXT.read_text(encoding="utf-8").splitlines() if ln.strip()]
    listed = {c.strip().upper() for code in lines[2::2] for c in code.split(" / ")}
    assert set(codes) == listed
    assert {"ACO", "ACOE", "ABHP"} <= listed


def test_every_two_way_code_is_on_the_list(codes):
    """Only listed codes are stored, and the dashboard needs these to tell in from out."""
    from core.categoriser import BIDIRECTIONAL_CODES
    assert BIDIRECTIONAL_CODES <= set(codes)
