"""The transaction log and the budget table in the running dashboard."""

import re

import pandas as pd
import pytest
from support import (
    THREE_MONTHS, Dashboard, build_database, query, statement, stored_budgets,
)

from dashboard import data

JAN, FEB = "2025-01", "2025-02"
MONTHS = "Month(s)"


@pytest.fixture
def db(tmp_path):
    return tmp_path / "finance.db"


@pytest.fixture
def sample(page, app_url):
    """The dashboard on its first start, showing the sample file."""
    return Dashboard(page, app_url).open()


@pytest.fixture
def three_months(page, app_url, db):
    """The dashboard showing THREE_MONTHS instead of the sample file."""
    build_database(db, THREE_MONTHS)
    return Dashboard(page, app_url).open()


# -- searching and exporting ------------------------------------------------

def test_search_matches_the_text_as_typed_and_the_export_follows(sample):
    dash = sample
    dash.open_log()

    for text, merchants in [
        ("panda", ["FOOD PANDA"]),                # part of a merchant name
        ("jurong", ["FAIRPRICE"]),                # only in the description
        ("NetFlix", ["NETFLIX.COM"]),             # another case
        ("zzz", []),
        ("(", []),                                # symbols are not search patterns
        ("x.c", ["NETFLIX.COM"]),
        ("t.x", []),                              # would match NETFLIX as a pattern
        ("*", ["FOOD PANDA", "GRAB", "YOUTUBE PREMIUM"]),
    ]:
        dash.search(text)
        dash.assert_no_errors()
        on_screen = dash.log()
        assert sorted(row[3] for row in on_screen) == merchants, text
        assert re.search(rf"\b{len(merchants)} rows", dash.captions()), text
        if text in ("panda", "zzz", "*"):
            assert dash.export() == on_screen, text

    dash.search("")
    # Eleven withdrawals. The salary and the interest are hidden until switched on.
    assert len(dash.export()) == 11


def test_export_holds_exactly_the_rows_on_screen(three_months):
    dash = three_months
    dash.open_log()
    dash.toggle("Include Transfers")
    dash.toggle("Include Income")
    dash.choose_only(MONTHS, FEB)

    february = [
        ("2025-02-21", -30.00, "ITR", "WALLET TOP UP", "Transfers", "WALLET TOP UP"),
        ("2025-02-20", -80.00, "AWL", "CASH MACHINE", "Cash Withdrawals", "CASH MACHINE"),
        ("2025-02-14", 45.00, "ICT", "TAN AH KOW", "Income", "TAN AH KOW"),
        ("2025-02-12", -300.00, "POS", "IKEA", "Shopping", "IKEA"),
        ("2025-02-10", -20.25, "POS", "KFC", "Food & Drink", "KFC"),
    ]
    assert dash.log() == february
    assert dash.export() == february

    dash.search("k")
    assert dash.log() == february[2:]
    assert dash.export() == february[2:]


# -- changing a category ----------------------------------------------------

def test_new_category_moves_the_whole_merchant_and_survives_a_reload(three_months, db):
    dash = three_months
    before = {"Food & Drink": 30.25, "Subscriptions": 11.00, "Shopping": 399.99, "Transport": 12.75}
    after = {"Entertainment": 30.25, "Subscriptions": 11.00, "Shopping": 399.99, "Transport": 12.75}

    def categories():
        return {merchant: category for merchant, category in query(
            db, "SELECT DISTINCT merchant, category FROM v_transactions_full")}

    stored_before = categories()
    dash.open_log()

    # Picking a category without saving it changes nothing.
    dash.set_category("KFC", "Entertainment")
    assert dash.spending() == before
    assert categories() == stored_before

    dash.save_categories()
    dash.assert_message("Success", r"categor.*(updated|saved)")

    def check():
        dash.assert_no_errors()
        assert dash.spending() == after
        dash.search("kfc")
        assert [(row[0], row[4]) for row in dash.log()] == [
            ("2025-02-10", "Entertainment"), ("2025-01-10", "Entertainment")]
        assert categories() == {**stored_before, "KFC": "Entertainment"}

    check()
    dash.reload()
    dash.open_log()
    check()


def test_uncategorised_transactions_are_listed_until_they_get_a_category(page, app_url, db):
    build_database(db, statement(
        ("01/01/2025", "KFC", "5.00", "", "POS"),
        ("02/01/2025", "QWERTY", "70.00", "", ""),
        ("03/01/2025", "QWERTY", "20.50", "", "NOSUCHCODE"),
    ))
    dash = Dashboard(page, app_url).open()
    dash.assert_message("Warning", r"\b2 uncategorised\b.*90\.50")

    dash.open_log()
    dash.set_category("QWERTY", "Education")
    dash.save_categories()

    assert not any("uncategorised" in text for text in dash.messages("Warning"))
    assert dash.spending() == {"Education": 90.50, "Food & Drink": 5.00}


# -- budgets ----------------------------------------------------------------

def test_limits_can_be_set_changed_and_cleared(sample, db):
    dash = sample
    nothing = {"Food & Drink": 0, "Utilities": 0, "Subscriptions": 0, "Health & Wellness": 0,
               "Transport": 0}
    # One row for each spending category, none for income, cash or transfers.
    assert dash.budgets() == nothing

    dash.set_budget("Food & Drink", "120.55")
    dash.set_budget("Utilities", "145")
    dash.set_budget("Transport", "987654321.99")
    assert set(stored_budgets(db).values()) <= {0}  # not before they are saved
    dash.save_budgets()

    dash.assert_message("Success", r"budget.*(updated|saved)")
    first = {**nothing, "Food & Drink": 120.55, "Utilities": 145, "Transport": 987654321.99}
    assert dash.chart_series("budget")["Budget Limit"] == first
    dash.reload()
    assert dash.budgets() == first
    assert dash.chart_series("budget")["Budget Limit"] == first

    dash.set_budget("Food & Drink", "80")
    dash.clear_budget("Utilities")
    dash.set_budget("Transport", "0")
    dash.save_budgets()
    dash.assert_message("Success", r"budget.*(updated|saved)")
    dash.reload()

    dash.assert_no_errors()
    saved = dash.budgets()
    assert saved.pop("Utilities") in (None, 0)
    assert saved == {"Food & Drink": 80, "Subscriptions": 0, "Health & Wellness": 0, "Transport": 0}
    assert dash.chart_series("budget")["Budget Limit"] == {**nothing, "Food & Drink": 80}


def test_negative_limit_is_never_saved(sample, db):
    dash = sample

    dash.type_budget("Transport", "-50")
    dash.save_budgets()

    dash.assert_no_errors()
    assert all(limit >= 0 for limit in stored_budgets(db).values())
    dash.reload()
    assert all(limit >= 0 for limit in dash.budgets().values())


def test_chart_compares_spending_with_the_limit_for_the_months_shown(page, app_url, db):
    build_database(db, THREE_MONTHS)
    data.save_budgets(str(db), pd.DataFrame({
        "category": ["Shopping", "Transport"], "monthly_limit": [100.10, 12.75]}))
    dash = Dashboard(page, app_url).open()

    # Three months. Food & Drink and Subscriptions have spending but no budget.
    assert dash.chart_series("budget") == {
        "Actual Spend": {"Shopping": 399.99, "Food & Drink": 30.25, "Transport": 12.75,
                         "Subscriptions": 11.00},
        "Budget Limit": {"Shopping": 300.30, "Food & Drink": 0, "Transport": 38.25,
                         "Subscriptions": 0}}

    # One month, in which Shopping and Transport have a budget but no spending.
    dash.choose_only(MONTHS, JAN)
    assert dash.chart_series("budget") == {
        "Actual Spend": {"Shopping": 0, "Food & Drink": 10.00, "Transport": 0,
                         "Subscriptions": 5.50},
        "Budget Limit": {"Shopping": 100.10, "Food & Drink": 0, "Transport": 12.75,
                         "Subscriptions": 0}}
    # The table keeps showing the monthly limit.
    assert dash.budgets()["Shopping"] == 100.10
