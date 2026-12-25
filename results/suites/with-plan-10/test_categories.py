"""Test plan 3: sorting transactions into categories (the data code; no browser)."""

import pytest

from helpers import categories_of, import_statement, new_database, query, statement


def category(tmp_path, description: str, code: str, amount: float = -10.00) -> str:
    """The category shown for a single transaction, all the way through."""
    out, into = (f"{-amount:.2f}", "") if amount < 0 else ("", f"{amount:.2f}")
    db = new_database(
        tmp_path, statement(f"05/01/2025,{description},{out},{into},{code}")
    )
    [[found]] = categories_of(db).values()
    return found


# ── rule 1: cash withdrawal codes ─────────────────────────────────────────────

@pytest.mark.parametrize("code", ["AWL", "WDL", "ATM", "NWL", "C-WDL"])
def test_rule_1_every_cash_code_is_a_cash_withdrawal(tmp_path, code):
    assert category(tmp_path, "BLK 123 CLEMENTI", code) == "Cash Withdrawals"


def test_rule_1_comes_before_a_known_merchant(tmp_path):
    assert category(tmp_path, "KOPITIAM", "AWL") == "Cash Withdrawals"


# ── rule 2: codes used in both directions ─────────────────────────────────────

TWO_WAY = ["ICT", "IBG", "GR", "GRP", "GRS", "GRC", "DCR", "DCRT", "PAY"]


@pytest.mark.parametrize("code", TWO_WAY)
def test_rule_2_money_in_is_income(tmp_path, code):
    assert category(tmp_path, "PETER TAN", code, 25.00) == "Income"


@pytest.mark.parametrize("code", TWO_WAY)
def test_rule_2_money_out_is_paynow_and_fast(tmp_path, code):
    assert category(tmp_path, "PETER TAN", code, -25.00) == "PayNow & FAST"


@pytest.mark.parametrize("amount, expected", [(0.01, "Income"), (-0.01, "PayNow & FAST")])
def test_rule_2_goes_by_the_sign_however_small(tmp_path, amount, expected):
    assert category(tmp_path, "PETER TAN", "ICT", amount) == expected


def test_rule_2_comes_before_a_known_merchant(tmp_path):
    assert category(tmp_path, "SPOTIFY", "ICT", -9.99) == "PayNow & FAST"


@pytest.mark.parametrize("in_first", [True, False])
def test_rule_2_goes_by_each_transaction_not_by_the_person(tmp_path, in_first):
    into, out = "{},PETER TAN,,50.00,ICT", "{},PETER TAN,20.00,,ICT"
    first, second = (into, out) if in_first else (out, into)
    db = new_database(
        tmp_path, statement(first.format("05/01/2025"), second.format("06/01/2025"))
    )
    expected = ["Income", "PayNow & FAST"]
    assert categories_of(db)["PETER TAN"] == (expected if in_first else expected[::-1])


def test_rule_2_is_stored_with_the_right_sign(tmp_path):
    db = new_database(tmp_path, statement(
        "05/01/2025,PETER TAN,,50.00,ICT", "06/01/2025,JANE LIM,20.00,,ICT",
    ))
    assert query(
        db, "SELECT m.name, c.name FROM Merchants m JOIN Categories c USING (category_id)"
            " ORDER BY m.name",
    ) == [("JANE LIM", "PayNow & FAST"), ("PETER TAN", "Income")]


# ── rule 3: codes that decide alone ───────────────────────────────────────────

@pytest.mark.parametrize(
    "code, amount, expected",
    [
        ("AIA", -80.00, "Insurance"),
        ("SAL", 3000.00, "Income"),
        ("INT", 1.20, "Income"),
        ("ITR", -50.00, "Transfers"),
    ],
)
def test_rule_3_a_specific_code_decides_the_category(tmp_path, code, amount, expected):
    assert category(tmp_path, "NAME NOBODY KNOWS", code, amount) == expected


def test_rule_3_comes_before_a_known_merchant(tmp_path):
    assert category(tmp_path, "SPOTIFY", "AIA") == "Insurance"


# ── rule 4: known merchants ───────────────────────────────────────────────────

@pytest.mark.parametrize(
    "description, expected",
    [
        ("SPOTIFY", "Subscriptions"),
        ("NETFLIX.COM", "Subscriptions"),
        ("GOOGLE*YOUTUBEPREMIUM", "Subscriptions"),
        ("KOPITIAM BUGIS", "Food & Drink"),
        ("FP*FOOD PANDA SINGAPORE", "Food & Drink"),
        ("NTUC FAIRPRICE", "Food & Drink"),
        ("GRAB*FOOD", "Food & Drink"),
        ("GRAB* GPC-000000000000", "Transport"),
        ("COMFORT DELGRO TAXI", "Transport"),
        ("WATSONS", "Health & Wellness"),
        ("SINGAPORE POWER SERVICES", "Utilities"),
        ("UNIQLO", "Shopping"),
        ("GOLDEN VILLAGE", "Entertainment"),
        ("COURSERA", "Education"),
    ],
)
@pytest.mark.parametrize("code", ["", "POS"])
def test_rule_4_a_known_merchant_decides(tmp_path, description, expected, code):
    assert category(tmp_path, description, code) == expected


@pytest.mark.parametrize("code", ["POS", "MST", "NETS", "BAT", "DEP", "ZZZ", ""])
def test_rule_4_comes_before_a_general_or_unknown_code(tmp_path, code):
    assert category(tmp_path, "SPOTIFY", code) == "Subscriptions"


def test_rule_4_ignores_case(tmp_path):
    assert category(tmp_path, "Spotify", "pos") == "Subscriptions"


# ── rule 5: general codes ─────────────────────────────────────────────────────

@pytest.mark.parametrize("code", ["POS", "MST", "NETS", "BAT"])
def test_rule_5_a_general_code_is_the_fallback(tmp_path, code):
    assert category(tmp_path, "NAME NOBODY KNOWS", code) == "Shopping"


# ── rule 6: anything else ─────────────────────────────────────────────────────

@pytest.mark.parametrize("code", ["ZZZ", ""])
@pytest.mark.parametrize("amount", [-10.00, 10.00])
def test_rule_6_an_unknown_shop_is_uncategorised(tmp_path, code, amount):
    assert category(tmp_path, "NAME NOBODY KNOWS", code, amount) == "Uncategorised"


# ── codes as the bank writes them ─────────────────────────────────────────────

@pytest.mark.parametrize(
    "written, expected",
    [(" awl ", "Cash Withdrawals"), ("ict", "PayNow & FAST"), ("aia", "Insurance")],
)
def test_a_code_works_in_lower_case_and_with_spaces(tmp_path, written, expected):
    assert category(tmp_path, "NAME NOBODY KNOWS", written) == expected


def test_a_later_import_is_sorted_like_the_first(tmp_path):
    db = new_database(tmp_path, statement("05/01/2025,KOPITIAM,4.50,,POS"))
    import_statement(db, statement(
        "06/01/2025,SPOTIFY,9.99,,MST", "07/01/2025,AIA,80.00,,AIA",
        "08/01/2025,PETER TAN,,5.00,ICT", "09/01/2025,NOBODY,1.00,,",
    ))
    assert categories_of(db) == {
        "KOPITIAM": ["Food & Drink"], "SPOTIFY": ["Subscriptions"],
        "AIA": ["Insurance"], "PETER TAN": ["Income"], "NOBODY": ["Uncategorised"],
    }


# ── known faults, reported to the owner ───────────────────────────────────────
# ABOUT.md says one thing and the app does another. Remove the mark once fixed.

@pytest.mark.xfail(
    reason="One category is stored per merchant, so its first transaction decides for all"
)
@pytest.mark.parametrize(
    "rows, name, expected",
    [
        pytest.param(
            ("05/01/2025,KOPITIAM,50.00,,AWL", "06/01/2025,KOPITIAM,4.50,,POS"),
            "KOPITIAM", ["Cash Withdrawals", "Food & Drink"],
            id="cash machine, then a meal",
        ),
        pytest.param(
            ("05/01/2025,GRAB,20.00,,ICT", "06/01/2025,GRAB,12.00,,POS"),
            "GRAB", ["PayNow & FAST", "Transport"],
            id="PayNow, then a ride (the ride is hidden from spending)",
        ),
        pytest.param(
            ("05/01/2025,GRAB,12.00,,POS", "06/01/2025,GRAB,,5.00,ICT"),
            "GRAB", ["Transport", "Income"],
            id="a ride, then money back by PayNow",
        ),
    ],
)
def test_known_fault_each_transaction_gets_its_own_category(tmp_path, rows, name, expected):
    assert categories_of(new_database(tmp_path, statement(*rows)))[name] == expected


@pytest.mark.xfail(reason="A known name is also found inside longer, unrelated words")
@pytest.mark.parametrize("shop", ["VENUS BEAUTY", "CENTURY SQUARE"])
def test_known_fault_a_known_name_inside_another_word_is_not_a_match(tmp_path, shop):
    # VE-NUS and CE-NTU-RY are taken for the universities, so for Education.
    assert category(tmp_path, shop, "POS") == "Shopping"
