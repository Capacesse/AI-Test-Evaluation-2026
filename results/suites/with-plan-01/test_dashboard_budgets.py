"""Test plan 6 and 7 on the running dashboard: monthly limits."""

import pandas as pd
import pytest

from dashboard.data import save_budgets
from screen import MONTHS, Dashboard, eventually
from statements import QUARTER, database_with, limits_in

SAVED = "Budgets successfully updated"
SPENT = {"Food & Drink": 28.00, "Subscriptions": 19.98, "Shopping": 80.00}


@pytest.fixture
def db(tmp_path):
    return database_with(tmp_path / "finance.db", QUARTER)


@pytest.fixture
def dashboard(db, page, app_url):
    return Dashboard(page, app_url)


def said_saved(dashboard):
    return any(SAVED in message for message in dashboard.messages())


def save(dashboard):
    """Save the limits and wait to be told so."""
    dashboard.save_limits()
    eventually(lambda: said_saved(dashboard), True)


def drawn_limits(dashboard):
    return dashboard.bars("budget_chart")["Budget Limit"]


def test_limit_is_confirmed_drawn_and_kept(dashboard, db):
    dashboard.open()
    eventually(dashboard.limits, dict.fromkeys(["Shopping", "Food & Drink", "Subscriptions"], "0"))
    assert not said_saved(dashboard)

    dashboard.type_limit("Food & Drink", "300.55")
    save(dashboard)

    # Three months are shown, so the chart compares with three times 300.55.
    expected = {"Food & Drink": 901.65, "Subscriptions": 0, "Shopping": 0}
    eventually(lambda: drawn_limits(dashboard), expected)
    assert dashboard.bars("budget_chart")["Actual Spend"] == SPENT
    assert dashboard.chart_title("budget_chart") == "Budget vs Actual Spend over 3 months (SGD)"
    assert dashboard.errors() == []

    dashboard.reload()

    eventually(lambda: dashboard.limits()["Food & Drink"], "300.55")
    eventually(lambda: drawn_limits(dashboard), expected)
    assert limits_in(db) == {"Food & Drink": 300.55, "Subscriptions": 0, "Shopping": 0}

    dashboard.choose_only(MONTHS, "2025-02")
    eventually(
        lambda: drawn_limits(dashboard), {"Food & Drink": 300.55, "Subscriptions": 0, "Shopping": 0}
    )
    assert dashboard.chart_title("budget_chart") == "Budget vs Actual Spend (SGD)"
    assert dashboard.bars("budget_chart")["Actual Spend"] == {
        "Food & Drink": 10.20, "Subscriptions": 9.99, "Shopping": 59.90,
    }


def test_limit_can_be_changed_and_cleared(dashboard, db):
    dashboard.open()
    dashboard.type_limit("Shopping", "100")
    save(dashboard)

    dashboard.reload()
    eventually(lambda: dashboard.limits()["Shopping"], "100")
    dashboard.type_limit("Shopping", "80.25")
    save(dashboard)

    dashboard.reload()
    eventually(lambda: dashboard.limits()["Shopping"], "80.25")
    eventually(lambda: drawn_limits(dashboard)["Shopping"], 240.75)
    dashboard.clear_limit("Shopping")
    save(dashboard)

    dashboard.reload()
    eventually(lambda: dashboard.limits()["Shopping"], "")
    eventually(lambda: drawn_limits(dashboard)["Shopping"], 0)
    assert dashboard.errors() == []
    assert limits_in(db)["Shopping"] is None


def test_zero_very_large_and_negative_limits(dashboard, db):
    save_budgets(db, pd.DataFrame(
        {"category": ["Shopping", "Food & Drink", "Subscriptions"], "monthly_limit": [50.0, 0, 0]}
    ))
    dashboard.open()

    dashboard.type_limit("Shopping", "0")
    dashboard.type_limit("Food & Drink", "1234567890.12")
    dashboard.type_limit("Subscriptions", "-20")
    save(dashboard)
    dashboard.reload()

    eventually(lambda: dashboard.limits()["Shopping"], "0")
    assert dashboard.limits()["Food & Drink"] == "1234567890.12"
    # The table does not take a minus sign, so a limit can never be below zero.
    assert not dashboard.limits()["Subscriptions"].startswith("-")
    saved = limits_in(db)
    assert (saved["Shopping"], saved["Food & Drink"]) == (0, 1234567890.12)
    assert saved["Subscriptions"] >= 0
    assert dashboard.errors() == []


def test_budget_without_spending_is_compared_and_kept(dashboard, db):
    save_budgets(db, pd.DataFrame({"category": ["Utilities"], "monthly_limit": [60.0]}))
    dashboard.open()

    # Nothing was spent on Utilities, and the other three have no limit.
    eventually(lambda: dashboard.bars("budget_chart"), {
        "Actual Spend": SPENT | {"Utilities": 0},
        "Budget Limit": dict.fromkeys(SPENT, 0) | {"Utilities": 180.00},
    })

    dashboard.type_limit("Shopping", "25")
    save(dashboard)
    dashboard.reload()

    eventually(
        dashboard.limits,
        {"Utilities": "60", "Shopping": "25", "Food & Drink": "0", "Subscriptions": "0"},
    )
    assert limits_in(db) == {
        "Utilities": 60, "Shopping": 25, "Food & Drink": 0, "Subscriptions": 0,
    }


def test_limit_that_is_not_saved_is_not_kept(dashboard, db):
    dashboard.open()
    dashboard.type_limit("Shopping", "100")

    dashboard.reload()

    eventually(lambda: dashboard.limits()["Shopping"], "0")
    assert limits_in(db) == {}
