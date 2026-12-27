"""The running dashboard: monthly budgets."""

import sqlite3

import pytest
from finance_helpers import (
    budget_table,
    build_database,
    chart,
    execute,
    expect_equal,
    expect_budgets_saved,
    expect_imported,
    expect_no_crash,
    open_app,
    query,
    remove_filter,
    save_budgets,
    settle,
    statement,
    stored_budgets,
    table_rows,
    type_budget,
    upload,
)
from playwright.sync_api import expect

TWO_MONTHS = [
    ("05/01/2025", "FAIRPRICE", "100.00", "", "POS"),        # Food & Drink
    ("25/01/2025", "ATM CASH", "200.00", "", "AWL"),         # Cash Withdrawals
    ("28/01/2025", "SALARY CREDIT", "", "3,000.00", "IBG"),   # Income
    ("05/02/2025", "FAIRPRICE", "30.00", "", "POS"),
    ("06/02/2025", "GRAB", "12.50", "", ""),                 # Transport
]


@pytest.fixture
def db(tmp_path):
    """Where app_url keeps its database."""
    return tmp_path / "finance.db"


def limits(page):
    return {category: float(limit) for category, limit in table_rows(budget_table(page))}


def test_every_spending_category_can_have_a_budget(page, app_url, db):
    build_database(db, *TWO_MONTHS)
    open_app(page, app_url)
    expect_equal(lambda: limits(page), {"Food & Drink": 0, "Transport": 0})


def test_a_budget_is_saved_and_still_there_after_a_refresh(page, app_url, db):
    open_app(page, app_url)
    type_budget(page, "Transport", "120.50")
    assert stored_budgets(db) == {}                     # not before saving
    save_budgets(page)
    expect_budgets_saved(page)
    assert stored_budgets(db) == {"Transport": 120.5}
    expect_equal(lambda: chart(page, "Budget vs Actual Spend")["Budget Limit"]["Transport"], 120.5)

    page.reload()
    settle(page)
    expect_equal(lambda: limits(page)["Transport"], 120.5)
    expect(page.get_by_text("Budgets successfully updated")).to_have_count(0)

    # Changing one and adding another keeps one row for each category.
    type_budget(page, "Transport", "80")
    type_budget(page, "Utilities", "150")
    save_budgets(page)
    expect_budgets_saved(page)
    assert stored_budgets(db) == {"Transport": 80, "Utilities": 150}
    names = [name for (name,) in query(db, "SELECT category FROM Budgets")]
    assert len(names) == len(set(names))
    expect_equal(lambda: limits(page)["Transport"], 80)
    expect_equal(lambda: limits(page)["Utilities"], 150)


def test_the_chart_multiplies_the_limit_by_the_months_shown(page, app_url, db):
    build_database(db, *TWO_MONTHS)
    execute(db, "INSERT INTO Budgets VALUES ('Food & Drink', 90.0), ('Transport', 50.0)")
    open_app(page, app_url)
    expect_equal(lambda: chart(page, "Budget vs Actual Spend"), {
        "Actual Spend": {"Food & Drink": 130, "Transport": 12.5},
        "Budget Limit": {"Food & Drink": 180, "Transport": 100},
    })
    expect(page.get_by_text("over 2 months")).to_be_visible()
    remove_filter(page, "2025-02")
    expect_equal(lambda: chart(page, "Budget vs Actual Spend"), {
        "Actual Spend": {"Food & Drink": 100, "Transport": 0},
        "Budget Limit": {"Food & Drink": 90, "Transport": 50},
    })
    # The table keeps showing the limit for one month.
    expect_equal(lambda: limits(page), {"Food & Drink": 90, "Transport": 50})


def test_budgets_survive_an_upload(page, app_url, db):
    open_app(page, app_url)
    type_budget(page, "Transport", "120")
    save_budgets(page)
    expect_budgets_saved(page)
    upload(page, statement(("05/02/2025", "IKEA", "10", "", "POS")))
    expect_imported(page, added=1)
    expect_equal(lambda: limits(page)["Transport"], 120)
    expect_equal(lambda: limits(page)["Shopping"], 0)
    assert stored_budgets(db) == {"Transport": 120}


def test_a_negative_budget_is_not_accepted(page, app_url, db):
    open_app(page, app_url)
    type_budget(page, "Transport", "-50")
    save_budgets(page)
    settle(page)
    assert all(limit >= 0 for limit in stored_budgets(db).values())
    expect_no_crash(page)


def test_the_page_does_not_say_saved_when_a_budget_was_not(page, app_url, db):
    build_database(db, *TWO_MONTHS)
    execute(db, "INSERT INTO Budgets VALUES ('Transport', 50.0)")
    open_app(page, app_url)
    type_budget(page, "Transport", "75")
    busy = sqlite3.connect(db, isolation_level=None)
    busy.execute("BEGIN IMMEDIATE")                     # another program is writing
    try:
        save_budgets(page)
        problem = page.locator("[data-testid=stException], [data-testid=stAlertContentError]")
        expect(problem.first).to_be_visible(timeout=30_000)
        settle(page)
        expect(page.get_by_text("successfully updated")).to_have_count(0)
    finally:
        busy.execute("ROLLBACK")
        busy.close()
    assert stored_budgets(db) == {"Transport": 50}
