"""
The budget table and its chart, in a browser: section 6 of TEST_PLAN.md.

Changing and clearing a limit, and limits without spending, are tested without
the browser in test_dashboard_data.py.
"""

import pytest
from playwright.sync_api import expect

from helpers import THREE_MONTHS, Dashboard, eventually, new_database, query, running_dashboard

NO_LIMITS = {"Utilities": 0, "Food & Drink": 0, "Shopping": 0, "Subscriptions": 0}


@pytest.fixture
def db(tmp_path):
    return new_database(tmp_path / "finance.db", THREE_MONTHS)


@pytest.fixture
def dashboard(page, db, tmp_path):
    with running_dashboard(db, tmp_path / "server.log") as url:
        yield Dashboard(page, url)


def in_database(db) -> dict:
    return {c: limit or 0 for c, limit in query(db, "SELECT category, monthly_limit FROM Budgets")}


def limits_on_screen(dashboard) -> dict:
    dashboard.budgets.scroll_into_view_if_needed()
    return dashboard.limits()


def save(dashboard) -> None:
    told = dashboard.message("budget.*(updated|saved)")
    expect(told).to_have_count(0)  # not left over from the save before
    dashboard.save_budgets()
    expect(told).to_be_visible()
    dashboard.assert_no_error()


def test_every_spending_category_has_a_row_and_transfers_and_income_do_not(dashboard):
    eventually(lambda: limits_on_screen(dashboard), NO_LIMITS)


def test_zero_cents_very_large_and_negative_limits(dashboard, db):
    dashboard.type_limit("Utilities", "0")
    dashboard.type_limit("Food & Drink", "0.05")
    dashboard.type_limit("Shopping", "1000000000.99")
    dashboard.type_limit("Subscriptions", "-20")
    save(dashboard)

    dashboard.open()
    eventually(lambda: "Shopping" in limits_on_screen(dashboard), True)
    for limits in (dashboard.limits(), in_database(db)):
        assert limits["Utilities"] == 0
        assert limits["Food & Drink"] == 0.05
        assert limits["Shopping"] == 1_000_000_000.99
        assert limits["Subscriptions"] >= 0  # a limit below zero makes no sense and is never stored
    dashboard.assert_no_error()


def test_chart_multiplies_the_limit_by_the_months_shown(dashboard):
    dashboard.type_limit("Food & Drink", "100")
    save(dashboard)
    eventually(lambda: dashboard.budget_bars(), {
        "Actual Spend": {"Utilities": 120.45, "Food & Drink": 60.60, "Shopping": 59.90, "Subscriptions": 9.90},
        "Budget Limit": {**NO_LIMITS, "Food & Drink": 300.00}})

    dashboard.remove("Month(s)", "2025-02")
    eventually(lambda: dashboard.budget_bars()["Budget Limit"]["Food & Drink"], 200.00)
    eventually(lambda: dashboard.budget_bars()["Actual Spend"]["Food & Drink"], 40.40)

    dashboard.remove("Month(s)", "2025-03")
    eventually(lambda: dashboard.budget_bars()["Budget Limit"]["Food & Drink"], 100.00)
    eventually(lambda: dashboard.budget_bars()["Actual Spend"]["Food & Drink"], 10.10)
