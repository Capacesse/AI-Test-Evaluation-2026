"""Starting the dashboard, in a browser: section 7 of TEST_PLAN.md."""

from playwright.sync_api import expect

from dashboard.data import save_budgets, update_merchant_category
from helpers import (
    THREE_MONTHS,
    Dashboard,
    eventually,
    new_database,
    query,
    running_dashboard,
    snapshot,
    stored,
)

import pandas as pd


def test_first_start_shows_the_sample_data_without_errors(page, app_url, tmp_path):
    dashboard = Dashboard(page, app_url)
    dashboard.assert_no_error()

    # Added up by hand from bank_export_sample.csv, to the cent.
    assert "548.45" in dashboard.metric("Total Spent")
    assert "3,501.20" in dashboard.metric("Total Income")
    assert "2,952.75" in dashboard.metric("Net Flow")
    # Nine shops. The PayLah! top-up, the cash, the salary and the interest are hidden at first.
    assert dashboard.metric("Unique Merchants") == "9"

    eventually(lambda: dashboard.bars("Spend by Category"), {
        "Utilities": 145.00,
        "Food & Drink": 67.70,      # 45.30 + 22.40
        "Transport": 32.70,         # 14.20 + 18.50
        "Subscriptions": 29.95,     # 9.99 + 15.98 + 3.98
        "Health & Wellness": 23.10,
    })
    assert dashboard.selected("Month(s)") == ["2025-01"]
    assert len(stored(tmp_path / "finance.db")) == 13


def test_starting_again_keeps_the_owners_data(page, tmp_path):
    db = new_database(tmp_path / "finance.db", THREE_MONTHS)
    update_merchant_category(db, "KOPITIAM BEDOK", "Entertainment")
    save_budgets(db, pd.DataFrame({"category": ["Entertainment"], "monthly_limit": [40.0]}))
    before = snapshot(db)

    for _ in range(2):
        with running_dashboard(db, tmp_path / "server.log") as url:
            dashboard = Dashboard(page, url)
            dashboard.assert_no_error()
            assert dashboard.top_row() == (430.85, 6000.55, 5569.70, 4)
            eventually(lambda: dashboard.bars("Spend by Category").get("Entertainment"), 60.60)
            eventually(lambda: dashboard.budget_bars()["Budget Limit"].get("Entertainment"), 120.00)
        assert snapshot(db) == before


def test_a_database_without_transactions_gets_an_explanation(page, tmp_path):
    db = new_database(tmp_path / "finance.db")
    with running_dashboard(db, tmp_path / "server.log") as url:
        page.goto(url)
        expect(page.get_by_test_id("stAlert").filter(has_text="no transactions")).to_be_visible()
        expect(page.get_by_test_id("stException")).to_have_count(0)
    assert query(db, "SELECT COUNT(*) FROM Transactions") == [(0,)]
