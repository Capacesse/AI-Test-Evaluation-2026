"""Test plan 4 and 7 on the running dashboard: first start, restart, totals and charts."""

import pytest

from screen import CATEGORIES, CHARTS, MONTHS, Dashboard, eventually
from statements import QUARTER, database_with, everything_in, stored
from dashboard.data import add_missing_budget_rows, load_budgets, save_budgets


@pytest.fixture
def db(tmp_path):
    """The database the dashboard uses. It does not exist yet."""
    return tmp_path / "finance.db"


@pytest.fixture
def dashboard(page, app_url):
    return Dashboard(page, app_url)


def test_first_start_shows_the_sample_data(dashboard, db):
    assert not db.exists()

    dashboard.open()

    # Out: 45.30 + 9.99 + 14.20 + 18.50 + 50.00 + 23.10 + 15.98 + 200.00 + 3.98 + 145.00 + 22.40
    # In: 3,500.00 + 1.20. The PayLah top-up and the ATM are not counted as merchants.
    eventually(dashboard.top_row, ("SGD 548.45", "SGD 3,501.20", "SGD 2,952.75", "9"))
    assert dashboard.errors() == []
    assert dashboard.caption() == "Showing 9 expense transactions · 2025-01"
    assert dashboard.chosen(MONTHS) == ["2025-01"]
    assert dashboard.chosen(CATEGORIES) == [
        "Cash Withdrawals", "Food & Drink", "Health & Wellness", "Income",
        "Subscriptions", "Transfers", "Transport", "Utilities",
    ]
    assert any("All transactions are categorised" in m for m in dashboard.messages())
    assert dashboard.limits() == dict.fromkeys(
        ["Food & Drink", "Utilities", "Subscriptions", "Health & Wellness", "Transport"], "0"
    )
    assert len(stored(db)) == 13


def test_all_seven_charts_show_the_sample_data(dashboard):
    dashboard.open()

    for key, title in CHARTS.items():
        eventually(lambda: dashboard.chart_title(key), title)
    assert dashboard.page.locator(".js-plotly-plot").count() == 7

    spent = {
        "Food & Drink": 67.70,         # 45.30 + 22.40
        "Subscriptions": 29.95,        # 9.99 + 15.98 + 3.98
        "Transport": 32.70,            # 14.20 + 18.50
        "Health & Wellness": 23.10,
        "Utilities": 145.00,
    }
    eventually(dashboard.spending, spent)
    assert sum(dashboard.spending().values()) == pytest.approx(298.45)
    assert dashboard.bars("budget_chart") == {
        "Actual Spend": spent, "Budget Limit": dict.fromkeys(spent, 0),
    }
    assert {k: v for s in dashboard.bars("share_chart").values() for k, v in s.items()} == {
        "Food & Drink": 22.7, "Subscriptions": 10.0, "Transport": 11.0,
        "Health & Wellness": 7.7, "Utilities": 48.6,
    }
    assert dashboard.bars("income_chart") == {
        "Income": {"2025-01": 3501.20}, "Spend": {"2025-01": 548.45},
    }
    assert dashboard.bars("daily_chart") == {
        "Food & Drink": {2: 45.30, 15: 22.40},
        "Subscriptions": {3: 9.99, 9: 15.98, 11: 3.98},
        "Transport": {4: 14.20, 5: 18.50},
        "Health & Wellness": {8: 23.10},
        "Utilities": {12: 145.00},
    }
    merchants = dashboard.bars("merchants_chart")
    assert {category: sorted(m.values()) for category, m in merchants.items()} == {
        "Food & Drink": [22.40, 45.30],
        "Subscriptions": [3.98, 9.99, 15.98],
        "Transport": [14.20, 18.50],
        "Health & Wellness": [23.10],
        "Utilities": [145.00],
    }
    assert merchants["Food & Drink"] == {"FOOD PANDA": 22.40, "FAIRPRICE": 45.30}
    (running,) = dashboard.bars("cumulative_chart").values()
    assert {day[:10]: total for day, total in running.items()} == {
        "2025-01-02": 45.30, "2025-01-03": 55.29, "2025-01-04": 69.49,
        "2025-01-05": 87.99, "2025-01-08": 111.09, "2025-01-09": 127.07,
        "2025-01-11": 131.05, "2025-01-12": 276.05, "2025-01-15": 298.45,
    }


def test_starting_with_an_existing_database_changes_nothing_in_it(dashboard, db):
    database_with(db, QUARTER)
    save_budgets(str(db), add_missing_budget_rows(load_budgets(str(db)), ["Shopping"]))
    before = everything_in(db)

    dashboard.open()

    eventually(dashboard.top_row, ("SGD 317.98", "SGD 6,025.50", "SGD 5,707.52", "3"))
    assert dashboard.errors() == []
    assert dashboard.chosen(MONTHS) == ["2025-01", "2025-02", "2025-03"]

    dashboard.reload()

    eventually(dashboard.top_row, ("SGD 317.98", "SGD 6,025.50", "SGD 5,707.52", "3"))
    assert everything_in(db) == before
