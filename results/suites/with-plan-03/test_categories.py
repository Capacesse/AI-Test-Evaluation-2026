"""
Categories, read after a full import. Test plan, section 3.

The rules, in order: 1 cash codes, 2 two-way codes, 3 codes that decide alone,
4 known merchant names, 5 general codes, 6 Uncategorised.

Known gap, not tested because the app does not do it yet: a category is stored
for each merchant, not for each transaction. A cash withdrawal (AWL) at a shop
where you have already paid by card gets the shop's category.
"""

import pytest

from helpers import import_statement, new_database, statement, transactions

from dashboard.data import update_merchant_category  # after helpers, which finds the app

UNKNOWN_SHOP = "ZZYX TRADING"


@pytest.fixture
def category(tmp_path):
    """Import one transaction, and return its category."""

    def run(code, description=UNKNOWN_SHOP, amount=-10.00):
        withdrawal, deposit = (f"{-amount:.2f}", "") if amount < 0 else ("", f"{amount:.2f}")
        file = statement(("05/01/2025", description, withdrawal, deposit, code))
        [found] = transactions(new_database(tmp_path / "finance.db", file))["category"]
        return found

    return run


# ---- rule 1

@pytest.mark.parametrize("code", ["AWL", "WDL", "ATM", "NWL", "C-WDL"])
def test_rule_1_cash_codes(category, code):
    assert category(code) == "Cash Withdrawals"


def test_rule_1_does_not_apply_to_a_shop_with_atm_in_its_name(category):
    assert category("POS", "ATM TRADING") == "Shopping"


# ---- rule 2

@pytest.mark.parametrize("code", ["ICT", "IBG", "PAY", "DCR", "DCRT", "GR", "GRP", "GRS", "GRC", "GRB"])
def test_rule_2_two_way_codes_follow_the_sign(tmp_path, code):
    file = statement(
        ("05/01/2025", "JANE LIM", "10.00", "", code),
        ("06/01/2025", "OMAR ALI", "", "10.00", code),
    )
    df = transactions(new_database(tmp_path / "finance.db", file)).set_index("merchant")
    assert df["category"].to_dict() == {"JANE LIM": "PayNow & FAST", "OMAR ALI": "Income"}


@pytest.mark.parametrize("first", ["money in first", "money out first"])
def test_rule_2_looks_at_each_transaction_when_a_person_pays_and_is_paid(tmp_path, first):
    rows = [("05/01/2025", "JOHN TAN", "", "15.00", "ICT"), ("06/01/2025", "JOHN TAN", "40.00", "", "ICT")]
    if first == "money out first":
        rows.reverse()
    df = transactions(new_database(tmp_path / "finance.db", statement(*rows)))
    assert dict(zip(df["amount"], df["category"])) == {15.00: "Income", -40.00: "PayNow & FAST"}


# ---- rule 3

@pytest.mark.parametrize(
    "code, expected",
    [
        ("AIA", "Insurance"),
        ("ITR", "Transfers"),            # Funds Transfer
        ("ACO", "Transfers"),            # listed by the bank as "ACO / ACOE"
        ("ACOE", "Transfers"),
        ("AC", "Banking Fees"),          # Administrative Charge
        ("SAL", "Income"),               # Salary
        ("UPI", "Shopping"),             # Debit Card Transaction, the last code of the list
    ],
)
def test_rule_3_a_code_can_decide_alone(category, code, expected):
    assert category(code) == expected


@pytest.mark.parametrize("code", ["aia", " AIA "], ids=["lower-case", "with-spaces"])
def test_rule_3_does_not_depend_on_how_the_code_is_typed(category, code):
    assert category(code) == "Insurance"


def test_rule_3_interest_is_income(category):
    assert category("INT", amount=1.20) == "Income"


# ---- rule 4

@pytest.mark.parametrize(
    "description, expected",
    [
        ("SPOTIFY", "Subscriptions"),
        ("spotify premium", "Subscriptions"),
        ("KOPITIAM BUGIS", "Food & Drink"),
        ("COMFORT TAXI", "Transport"),
        ("WATSONS", "Health & Wellness"),
        ("STARHUB", "Utilities"),
        ("UNIQLO", "Shopping"),
        ("GOLDEN VILLAGE", "Entertainment"),
        ("COURSERA", "Education"),
        ("INTERACTIVE BROKERS", "Investments"),
        # the longer name decides, not the shorter one inside it
        ("GRAB", "Transport"),
        ("GRAB FOOD", "Food & Drink"),
        ("AMAZON", "Shopping"),
        ("AMAZON PRIME", "Subscriptions"),
    ],
)
def test_rule_4_a_known_merchant_decides(category, description, expected):
    assert category("", description) == expected


def test_rule_4_applies_when_the_code_is_unknown(category):
    assert category("QQQ", "SPOTIFY") == "Subscriptions"


# ---- rule 5

@pytest.mark.parametrize("code", ["POS", "MST", "NETS", "BAT"])
def test_rule_5_a_general_code_is_the_fallback(category, code):
    assert category(code) == "Shopping"


# ---- rule 6

@pytest.mark.parametrize("code", ["", "QQQ"], ids=["no-code", "unknown-code"])
def test_rule_6_anything_else_is_uncategorised(category, code):
    assert category(code) == "Uncategorised"


# ---- a transaction that fits two rules gets the earlier one

@pytest.mark.parametrize(
    "code, description, amount, expected",
    [
        pytest.param("AWL", "SPOTIFY", -10, "Cash Withdrawals", id="1-before-4"),
        pytest.param("ICT", "SPOTIFY", -10, "PayNow & FAST", id="2-before-4-out"),
        pytest.param("ICT", "SPOTIFY", 10, "Income", id="2-before-4-in"),
        pytest.param("AIA", "SPOTIFY", -10, "Insurance", id="3-before-4"),
        *(pytest.param(code, "SPOTIFY", -10, "Subscriptions", id=f"4-before-5-{code}")
          for code in ("POS", "MST", "NETS", "BAT")),
    ],
)
def test_the_earlier_rule_wins(category, code, description, amount, expected):
    assert category(code, description, amount) == expected


# ---- a category chosen by the user

@pytest.fixture
def db(tmp_path):
    return new_database(
        tmp_path / "finance.db",
        statement(
            ("05/01/2025", "KOPITIAM", "4.50", "", "POS"),
            ("06/01/2025", "KOPITIAM", "6.25", "", "POS"),
            ("07/01/2025", "KOPITIAM BUGIS", "3.00", "", "POS"),
            ("08/01/2025", "JOHN TAN", "40.00", "", "ICT"),
            ("09/01/2025", "JOHN TAN", "", "15.00", "ICT"),
        ),
    )


def test_a_new_category_moves_every_transaction_of_that_merchant_only(db):
    update_merchant_category(db, "KOPITIAM", "Entertainment")
    assert transactions(db).sort_values("transaction_date")["category"].tolist() == [
        "Entertainment", "Entertainment", "Food & Drink", "PayNow & FAST", "Income",
    ]


def test_a_new_category_also_replaces_a_two_way_one(db):
    update_merchant_category(db, "JOHN TAN", "Entertainment")
    john = transactions(db).query("merchant == 'JOHN TAN'")
    assert john["category"].tolist() == ["Entertainment", "Entertainment"]


def test_a_category_that_does_not_exist_changes_nothing(db):
    before = transactions(db)["category"].tolist()
    update_merchant_category(db, "KOPITIAM", "No Such Category")
    assert transactions(db)["category"].tolist() == before


def test_later_imports_keep_the_category_the_user_chose(db):
    update_merchant_category(db, "KOPITIAM", "Entertainment")
    import_statement(db, statement(("10/01/2025", "KOPITIAM", "5.00", "", "POS")))
    newest = transactions(db).sort_values("transaction_date").iloc[-1]
    assert (newest["amount"], newest["category"]) == (-5.00, "Entertainment")
