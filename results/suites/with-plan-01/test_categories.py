"""Test plan 3: sorting transactions into categories."""

import pytest

from core.categoriser import categorise
from statements import database_with, paid, query, received, statement, view

CASH_CODES = ["AWL", "WDL", "ATM", "NWL", "C-WDL"]
TWO_WAY_CODES = ["ICT", "GR", "GRP", "GRS", "GRC", "GRB", "IBG", "DCR", "DCRT", "PAY"]


@pytest.fixture
def categories(tmp_path):
    """Import statement lines and return the category each one is shown under."""

    def categories_of(*rows):
        df = view(database_with(tmp_path / "finance.db", statement(*rows)))
        shown = dict(zip(df["description"], df["category"]))
        return [shown[row[1].upper()] for row in rows]

    return categories_of


# ── One rule at a time ───────────────────────────────────────────────────────


@pytest.mark.parametrize("code", CASH_CODES)
def test_rule_1_cash_withdrawal_codes(categories, code):
    assert categories(paid("05/01/2025", "BLK 123 MAIN ROAD", "50.00", code)) == [
        "Cash Withdrawals"
    ]


def test_rule_1_needs_the_code_not_the_words(categories):
    assert categories(
        paid("05/01/2025", "CASH WITHDRAWAL A", "50.00"),
        paid("05/01/2025", "CASH WITHDRAWAL B", "50.00", "POS"),
    ) == ["Uncategorised", "Shopping"]


@pytest.mark.parametrize("code", TWO_WAY_CODES)
def test_rule_2_two_way_codes_depend_on_the_sign(categories, code):
    assert categories(
        received("05/01/2025", "FROM AMY", "50.00", code),
        paid("05/01/2025", "TO BEN", "50.00", code),
        received("05/01/2025", "ONE CENT FROM AMY", "0.01", code),
        paid("05/01/2025", "ONE CENT TO BEN", "0.01", code),
    ) == ["Income", "PayNow & FAST", "Income", "PayNow & FAST"]


@pytest.mark.parametrize("first_in", [True, False], ids=["income first", "payment first"])
def test_rule_2_holds_for_one_person_paying_and_being_paid(tmp_path, first_in):
    money_in = received("05/01/2025", "JOHN TAN", "50.00", "ICT")
    money_out = paid("06/01/2025", "JOHN TAN", "30.00", "ICT")
    rows = [money_in, money_out] if first_in else [money_out, money_in]

    df = view(database_with(tmp_path / "finance.db", statement(*rows)))

    assert dict(zip(df["amount"], df["category"])) == {50.00: "Income", -30.00: "PayNow & FAST"}


@pytest.mark.parametrize(
    "code, category",
    [
        ("AIA", "Insurance"),               # Bill Payment to AIA
        ("INT", "Income"),                  # Interest Earned
        ("SAL", "Income"),                  # Salary
        ("ITR", "Transfers"),               # Funds Transfer
        ("SC", "Banking Fees"),             # Service Charge
        ("ITX", "Government & CPF"),        # Bill Payment to IRAS (Income Tax)
        ("SHB", "Utilities"),               # Bill Payment to StarHub Ltd
        ("SGH", "Health & Wellness"),       # Bill Payment to Singapore General Hospital
        ("NKF", "Donations"),               # Donation to NKF (Singapore)
    ],
)
def test_rule_3_codes_that_decide_alone(categories, code, category):
    assert categories(paid("05/01/2025", "REF ONLY", "50.00", code)) == [category]


@pytest.mark.xfail(
    reason='The code list is searched for "ura" (Urban Redevelopment Authority) first, '
    'and "insurance" contains it, so these codes become Government & CPF.'
)
@pytest.mark.parametrize("code", ["INS", "ABW"])
def test_rule_3_codes_described_as_insurance(categories, code):
    assert categories(paid("05/01/2025", "REF ONLY", "50.00", code)) == ["Insurance"]


@pytest.mark.parametrize(
    "description, category",
    [
        ("SPOTIFY", "Subscriptions"),
        ("NETFLIX.COM", "Subscriptions"),
        ("GOOGLE*YOUTUBEPREMIUM G. SGP 30NOV", "Subscriptions"),
        ("GRAB* GPC-000000000000", "Transport"),
        ("COMFORT DELGRO TAXI", "Transport"),
        ("FP*FOOD PANDA SINGAPORE", "Food & Drink"),
        ("FAIRPRICE XTRA JURONG", "Food & Drink"),
        ("WATSONS SINGAPORE", "Health & Wellness"),
        ("SINGTEL", "Utilities"),
        ("UNIQLO", "Shopping"),
        ("GOLDEN VILLAGE", "Entertainment"),
        ("KAPLAN", "Education"),
        ("INTERACTIVE BROKERS", "Investments"),
        ("TOP-UP TO PAYLAH! : 91234567", "Transfers"),
    ],
)
def test_rule_4_known_merchants(categories, description, category):
    assert categories(paid("05/01/2025", description, "50.00")) == [category]


def test_rule_4_finds_the_name_in_any_case_and_anywhere(categories):
    assert categories(
        paid("05/01/2025", "spotify", "9.99"),
        paid("05/01/2025", "Payment to Spotify AB", "9.99"),
        paid("05/01/2025", "SPOT CLEANERS", "9.99"),
    ) == ["Subscriptions", "Subscriptions", "Uncategorised"]


def test_rule_4_prefers_the_more_exact_name(categories):
    assert categories(
        paid("05/01/2025", "GRAB*FOOD", "12.00"),
        paid("05/01/2025", "GRAB FOOD ORDER", "12.00"),
        paid("05/01/2025", "GRAB RIDE", "12.00"),
        paid("05/01/2025", "AMAZON PRIME", "2.99"),
        paid("05/01/2025", "AMAZON SG STORE", "30.00"),
    ) == ["Food & Drink", "Food & Drink", "Transport", "Subscriptions", "Shopping"]


@pytest.mark.parametrize("code", ["POS", "MST", "NETS", "BAT"])
def test_rule_5_general_codes_at_an_unknown_merchant(categories, code):
    assert categories(paid("05/01/2025", "ZZYZX TRADING", "50.00", code)) == ["Shopping"]


def test_rule_6_everything_else(categories):
    assert categories(
        paid("05/01/2025", "ZZYZX WITH AN UNKNOWN CODE", "50.00", "QQQ"),
        paid("05/01/2025", "ZZYZX WITH NO CODE", "50.00"),
        received("05/01/2025", "ZZYZX MONEY IN", "50.00"),
    ) == ["Uncategorised"] * 3


def test_codes_are_matched_in_any_case_but_only_whole(categories):
    assert categories(
        paid("05/01/2025", "A", "50.00", "aia"),
        paid("05/01/2025", "B", "50.00", " awl "),
        paid("05/01/2025", "C", "50.00", "AIAX"),
        paid("05/01/2025", "D", "50.00", "AW"),
    ) == ["Insurance", "Cash Withdrawals", "Uncategorised", "Uncategorised"]


# ── When two rules fit, the earlier one wins ─────────────────────────────────


@pytest.mark.parametrize("code", CASH_CODES)
def test_cash_code_beats_a_known_merchant(categories, code):
    assert categories(paid("05/01/2025", "SPOTIFY", "50.00", code)) == ["Cash Withdrawals"]


@pytest.mark.parametrize("code", TWO_WAY_CODES)
def test_two_way_code_beats_a_known_merchant(categories, code):
    assert categories(
        paid("05/01/2025", "SPOTIFY", "50.00", code),
        received("05/01/2025", "UNIQLO", "50.00", code),
    ) == ["PayNow & FAST", "Income"]


def test_deciding_code_beats_a_known_merchant(categories):
    assert categories(paid("05/01/2025", "SPOTIFY", "50.00", "AIA")) == ["Insurance"]


@pytest.mark.parametrize("code", ["POS", "MST", "NETS", "BAT"])
def test_known_merchant_beats_a_general_code(categories, code):
    assert categories(paid("05/01/2025", "SPOTIFY", "50.00", code)) == ["Subscriptions"]


def test_known_merchant_with_an_unknown_code_keeps_its_category(categories):
    assert categories(paid("05/01/2025", "SPOTIFY", "50.00", "QQQ")) == ["Subscriptions"]


@pytest.mark.xfail(
    reason="A category is stored per merchant, so the first transaction decides for the others."
)
def test_rules_apply_to_each_transaction_of_one_merchant(tmp_path):
    df = view(database_with(tmp_path / "finance.db", statement(
        paid("05/01/2025", "SINGTEL", "60.00", "IBG"),
        paid("06/01/2025", "SINGTEL", "35.00", "POS"),
    )))

    assert dict(zip(df["amount"], df["category"])) == {-60.00: "PayNow & FAST", -35.00: "Utilities"}


# ── The rules without a database ─────────────────────────────────────────────

BANK_CODES = {"AWL": "Transfers", "ICT": "Transfers", "AIA": "Insurance", "POS": "Shopping"}


@pytest.mark.parametrize(
    "code, description, amount, category",
    [
        ("AWL", "SPOTIFY", -50.0, "Cash Withdrawals"),
        ("ICT", "SPOTIFY", 50.0, "Income"),
        ("ICT", "SPOTIFY", -50.0, "PayNow & FAST"),
        ("AIA", "SPOTIFY", -50.0, "Insurance"),
        ("POS", "SPOTIFY", -50.0, "Subscriptions"),
        ("POS", "ZZYZX", -50.0, "Shopping"),
        ("QQQ", "ZZYZX", -50.0, "Uncategorised"),
        (None, "ZZYZX", -50.0, "Uncategorised"),
        ("", "ZZYZX", -50.0, "Uncategorised"),
        (float("nan"), "ZZYZX", -50.0, "Uncategorised"),
        (None, "SPOTIFY", -50.0, "Subscriptions"),
    ],
)
def test_categorise(code, description, amount, category):
    assert categorise(code, description, amount, BANK_CODES) == category


def test_every_bank_code_has_one_of_the_known_categories(tmp_path):
    db = database_with(tmp_path / "finance.db")

    codes = dict(query(
        db,
        "SELECT t.code, c.name FROM TransactionCodes t JOIN Categories c USING (category_id)",
    ))

    assert codes["AIA"] == "Insurance"
    assert codes["POS"] == "Shopping"
    # "DCR / DCRT" is one entry in the bank's list and stands for two codes.
    assert {"DCR", "DCRT"} <= codes.keys()
    assert set(CASH_CODES + TWO_WAY_CODES) <= codes.keys()
    assert "TRANSACTION CODES/DESCRIPTIONS" not in codes
