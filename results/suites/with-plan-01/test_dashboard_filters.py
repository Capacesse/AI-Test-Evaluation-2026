"""Test plan 4 on the running dashboard: months, categories, transfers and income.

The numbers are worked out from the table above QUARTER in statements.py.
"""

import pytest

from screen import (
    CATEGORIES,
    CHARTS,
    INCOME_SWITCH,
    MONTHS,
    TRANSFERS_SWITCH,
    Dashboard,
    eventually,
)
from statements import QUARTER, database_with

EVERYTHING = {"Food & Drink": 28.00, "Subscriptions": 19.98, "Shopping": 80.00}
TOP_ROW = ("SGD 317.98", "SGD 6,025.50", "SGD 5,707.52", "3")


@pytest.fixture
def dashboard(page, app_url, tmp_path):
    database_with(tmp_path / "finance.db", QUARTER)
    dashboard = Dashboard(page, app_url).open()
    eventually(dashboard.spending, EVERYTHING)
    return dashboard


def test_months_all_several_one_and_none(dashboard):
    assert dashboard.top_row() == TOP_ROW
    assert dashboard.caption() == "Showing 8 expense transactions · 2025-01, 2025-02, 2025-03"

    dashboard.remove(MONTHS, "2025-02")
    eventually(dashboard.top_row, ("SGD 197.89", "SGD 3,000.00", "SGD 2,802.11", "3"))
    eventually(
        dashboard.spending, {"Food & Drink": 17.80, "Subscriptions": 9.99, "Shopping": 20.10}
    )

    dashboard.remove(MONTHS, "2025-01")
    eventually(dashboard.top_row, ("SGD 75.10", "SGD 0.00", "SGD -75.10", "2"))
    eventually(dashboard.spending, {"Food & Drink": 5.00, "Shopping": 20.10})
    assert dashboard.caption() == "Showing 2 expense transactions · 2025-03"

    # With no month chosen, every month is shown.
    dashboard.remove(MONTHS, "2025-03")
    eventually(dashboard.top_row, TOP_ROW)
    eventually(dashboard.spending, EVERYTHING)
    assert dashboard.errors() == []

    dashboard.add(MONTHS, "2025-02")
    eventually(dashboard.top_row, ("SGD 120.09", "SGD 3,025.50", "SGD 2,905.41", "3"))


def test_charts_over_several_months(dashboard):
    eventually(lambda: dashboard.bars("income_chart"), {
        "Income": {"2025-01": 3000.00, "2025-02": 3025.50},
        "Spend": {"2025-01": 122.79, "2025-02": 120.09, "2025-03": 75.10},
    })
    assert dashboard.bars("daily_chart") == {
        "Food & Drink": {1: 5.00, 5: 23.00},
        "Shopping": {14: 59.90, 31: 20.10},
        "Subscriptions": {20: 19.98},
    }
    assert dashboard.bars("merchants_chart") == {
        "Food & Drink": {"TOAST BOX": 28.00},
        "Shopping": {"UNIQLO": 80.00},
        "Subscriptions": {"SPOTIFY": 19.98},
    }
    (running,) = dashboard.bars("cumulative_chart").values()
    assert list(running.values()) == [12.80, 22.79, 32.99, 92.89, 102.88, 107.88, 127.98]


def test_removing_a_category_lowers_the_spending_views_by_just_that_category(dashboard):
    dashboard.open_log()

    dashboard.remove(CATEGORIES, "Shopping")

    eventually(dashboard.spending, {"Food & Drink": 28.00, "Subscriptions": 19.98})
    assert dashboard.caption().startswith("Showing 6 expense transactions")
    assert set(dashboard.bars("merchants_chart")) == {"Food & Drink", "Subscriptions"}
    assert set(dashboard.bars("daily_chart")) == {"Food & Drink", "Subscriptions"}
    (running,) = dashboard.bars("cumulative_chart").values()
    assert list(running.values())[-1] == 47.98
    # The money in the top row is for the months, whatever the categories.
    assert dashboard.top_row() == ("SGD 317.98", "SGD 6,025.50", "SGD 5,707.52", "2")
    eventually(dashboard.rows_shown, "9 rows shown")
    assert "UNIQLO" not in dashboard.log_merchants()

    dashboard.add(CATEGORIES, "Shopping")

    eventually(dashboard.spending, EVERYTHING)
    eventually(dashboard.rows_shown, "11 rows shown")


def test_transfers_and_income_are_hidden_until_switched_on(dashboard):
    with_transfers = EVERYTHING | {
        "Cash Withdrawals": 100.00, "PayNow & FAST": 40.00, "Transfers": 50.00,
    }
    dashboard.open_log()
    assert dashboard.rows_shown() == "11 rows shown"    # 14 less 3 rows of income

    dashboard.switch(TRANSFERS_SWITCH)
    eventually(dashboard.spending, with_transfers)
    assert dashboard.top_row() == ("SGD 317.98", "SGD 6,025.50", "SGD 5,707.52", "6")
    assert dashboard.rows_shown() == "11 rows shown"

    dashboard.switch(INCOME_SWITCH)
    eventually(dashboard.rows_shown, "14 rows shown")
    assert dashboard.spending() == with_transfers

    dashboard.switch(TRANSFERS_SWITCH)
    eventually(dashboard.spending, EVERYTHING)
    assert dashboard.rows_shown() == "14 rows shown"
    income = [row for row in dashboard.export() if float(row["Amount (SGD)"]) > 0]
    assert sorted(float(row["Amount (SGD)"]) for row in income) == [25.50, 3000.00, 3000.00]
    assert {row["Category"] for row in income} == {"Income"}


def test_filters_that_leave_nothing_to_show(dashboard):
    dashboard.open_log()

    dashboard.choose_only(CATEGORIES, "Income")

    eventually(dashboard.spending, {})
    assert dashboard.errors() == []
    assert dashboard.metric("Unique Merchants") == "0"
    assert dashboard.chart_notes("category_chart") == ["No expense data for selected filters."]
    assert dashboard.page.locator(".js-plotly-plot").count() == len(CHARTS)
    eventually(dashboard.rows_shown, "0 rows shown")
    assert dashboard.export() == []

    dashboard.switch(INCOME_SWITCH)
    eventually(dashboard.rows_shown, "3 rows shown")
    assert dashboard.errors() == []
