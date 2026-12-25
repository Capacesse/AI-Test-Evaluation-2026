"""
Test plan 4 and 7 in the running dashboard: starting it, the top row, the
filters and the charts.
"""

import pandas as pd
import pytest
from playwright.sync_api import expect

# helpers comes first: it makes the app's own code importable.
from helpers import (
    CHARTS, THREE_MONTHS, Dashboard, contents, new_database, running_dashboard,
)
from dashboard.data import save_budgets, update_merchant_category

# Worked out by hand from THREE_MONTHS in helpers.py.
ALL_MONTHS = {"spent": "257.99", "income": "3,015.50", "net": "2,757.51", "merchants": "4"}
SPENDING = {"Food & Drink": 35.80, "Shopping": 59.90, "Subscriptions": 9.99, "Transport": 12.30}
TRANSFERS = {"PayNow & FAST": 40.00, "Cash Withdrawals": 100.00}


# ── starting the app ──────────────────────────────────────────────────────────

def test_the_first_start_shows_the_sample_data(page, app_url):
    app = Dashboard(page, app_url)
    expect(page.get_by_role("heading", name="Personal Finance Tracker")).to_be_visible()
    app.assert_no_errors()
    # Out: 45.30 + 9.99 + 14.20 + 18.50 + 50.00 + 23.10 + 15.98 + 200.00 + 3.98
    #      + 145.00 + 22.40.  In: 3500.00 + 1.20.
    # Merchants: 11 with money out, less the PayLah top-up and the cash machine.
    assert app.top_row() == {
        "spent": "548.45", "income": "3,501.20", "net": "2,952.75", "merchants": "9",
    }
    assert app.chosen("Month(s)") == ["2025-01"]
    assert app.bars("category_chart") == {
        "Food & Drink": 67.70, "Health & Wellness": 23.10, "Subscriptions": 29.95,
        "Transport": 32.70, "Utilities": 145.00,
    }


def test_starting_again_with_an_existing_database_changes_nothing(page, tmp_path):
    db = new_database(tmp_path, THREE_MONTHS)
    update_merchant_category(db, "KOPITIAM", "Entertainment")
    save_budgets(db, pd.DataFrame({"category": ["Transport"], "monthly_limit": [12.5]}))
    before = contents(db)
    for _ in range(2):
        with running_dashboard(db) as url:
            app = Dashboard(page, url)
            app.assert_no_errors()
            assert app.top_row() == ALL_MONTHS
            assert app.bars("category_chart")["Entertainment"] == 35.80
            assert app.budgets()["Transport"] == 12.5
        assert contents(db) == before


# ── the top row and the filters ───────────────────────────────────────────────

@pytest.fixture(scope="module")
def three_months(tmp_path_factory):
    """One dashboard for the tests below. They only look, so they can share it."""
    db = new_database(tmp_path_factory.mktemp("dashboard"), THREE_MONTHS)
    with running_dashboard(db) as url:
        yield url


@pytest.fixture
def app(page, three_months):
    dashboard = Dashboard(page, three_months)
    yield dashboard
    dashboard.assert_no_errors()


def test_every_month_is_shown_at_first(app):
    assert app.chosen("Month(s)") == ["2024-11", "2024-12", "2025-01"]
    assert app.top_row() == ALL_MONTHS


def test_one_month(app):
    app.remove("Month(s)", "2024-11", "2025-01")
    # Out: 20.25 + 59.90 + 100.00.  In: 15.50.
    assert app.top_row() == {
        "spent": "180.15", "income": "15.50", "net": "-164.65", "merchants": "2",
    }
    assert app.bars("category_chart") == {"Food & Drink": 20.25, "Shopping": 59.90}


def test_several_months(app):
    app.remove("Month(s)", "2024-12")
    # Out: 60.09 + 17.75.  In: 3000.00.
    assert app.top_row() == {
        "spent": "77.84", "income": "3,000.00", "net": "2,922.16", "merchants": "3",
    }
    assert app.bars("category_chart") == {
        "Food & Drink": 15.55, "Subscriptions": 9.99, "Transport": 12.30,
    }


def test_no_month_means_every_month_and_a_month_can_be_added_back(app):
    app.clear("Month(s)")
    assert app.chosen("Month(s)") == []
    assert app.top_row() == ALL_MONTHS
    app.add("Month(s)", "2025-01")
    assert app.top_row() == {
        "spent": "17.75", "income": "0.00", "net": "-17.75", "merchants": "2",
    }


def test_removing_a_category_lowers_spending_by_exactly_that_category(app):
    assert app.bars("category_chart") == SPENDING
    app.remove("Categories", "Food & Drink")
    without = {"Shopping": 59.90, "Subscriptions": 9.99, "Transport": 12.30}
    assert app.bars("category_chart") == without
    assert app.bars("merchants_chart") == {"UNIQLO": 59.90, "SPOTIFY": 9.99, "GRAB": 12.30}
    assert "Food & Drink" not in app.series("daily_chart")
    [running] = app.series("cumulative_chart").values()
    assert list(running.values())[-1] == 82.19  # 117.99 less 35.80
    # The top row is for the selected months, whatever the categories.
    assert app.top_row() == {**ALL_MONTHS, "merchants": "3"}


def test_transfers_and_income_are_hidden_until_switched_on(app):
    income = {"SALARY CREDIT NOV", "JANE LIM"}
    transfers = {"PETER TAN", "ATM WITHDRAWAL"}
    app.open_log()

    # Neither.
    assert app.bars("category_chart") == SPENDING
    assert not income & set(app.merchants_in_log())

    # Transfers alone.
    app.tick("Include Transfers")
    assert app.bars("category_chart") == {**SPENDING, **TRANSFERS}
    assert app.top_row() == {**ALL_MONTHS, "merchants": "6"}
    assert transfers <= set(app.merchants_in_log())
    assert not income & set(app.merchants_in_log())

    # Income alone.
    app.tick("Include Transfers", on=False)
    app.tick("Include Income")
    assert app.bars("category_chart") == SPENDING
    assert income <= set(app.merchants_in_log())

    # Both.
    app.tick("Include Transfers")
    assert app.bars("category_chart") == {**SPENDING, **TRANSFERS}
    assert app.log_count() == 10
    assert income | transfers <= set(app.merchants_in_log())


def test_filters_that_leave_nothing_do_not_cause_an_error(app):
    app.remove("Month(s)", "2024-11", "2024-12")
    app.clear("Categories")
    app.add("Categories", "Shopping")
    assert app.chosen("Categories") == ["Shopping"]
    app.assert_no_errors()
    assert app.top_row()["merchants"] == "0"
    assert app.bars("category_chart") == {}
    expect(app.page.locator(".js-plotly-plot")).to_have_count(7)
    app.open_log()
    assert app.log_rows() == []


# ── the charts ────────────────────────────────────────────────────────────────

def test_all_seven_charts_appear(app):
    expect(app.page.locator(".js-plotly-plot")).to_have_count(7)
    for key in CHARTS:
        plot = app.page.locator(f".st-key-{key} .js-plotly-plot")
        plot.scroll_into_view_if_needed()
        expect(plot).to_be_visible()
        assert app.chart(key), f"{key} is empty"


def test_the_charts_show_the_right_amounts(app):
    assert app.bars("category_chart") == SPENDING
    # Each amount over the 117.99 spent.
    assert app.bars("share_chart") == {
        "Food & Drink": 30.3, "Shopping": 50.8, "Subscriptions": 8.5, "Transport": 10.4,
    }
    assert app.series("income_chart") == {
        "Income": {"2024-11": 3000.00, "2024-12": 15.50},
        "Spend": {"2024-11": 60.09, "2024-12": 180.15, "2025-01": 17.75},
    }
    assert app.series("daily_chart") == {
        "Food & Drink": {5: 35.80}, "Subscriptions": {6: 9.99},
        "Shopping": {12: 59.90}, "Transport": {31: 12.30},
    }
    assert app.bars("merchants_chart") == {
        "UNIQLO": 59.90, "KOPITIAM": 35.80, "GRAB": 12.30, "SPOTIFY": 9.99,
    }
    assert list(app.series("cumulative_chart").values()) == [{
        "2024-11-05": 10.10, "2024-11-06": 20.09, "2024-12-05": 40.34,
        "2024-12-12": 100.24, "2025-01-05": 105.69, "2025-01-31": 117.99,
    }]


def test_the_categories_add_up_to_the_total_spent(app):
    app.tick("Include Transfers")
    assert round(sum(app.bars("category_chart").values()), 2) == 257.99
    assert app.top_row()["spent"] == "257.99"
