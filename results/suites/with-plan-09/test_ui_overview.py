"""The running dashboard: starting it, the top row, the charts and the filters."""

import re
import sqlite3

import pandas as pd
import pytest
from support import (
    CHARTS, THREE_MONTHS, Dashboard, build_database, eventually, initialise_schema, snapshot, stored,
)

from dashboard import data

JAN, FEB, MAR = "2025-01", "2025-02", "2025-03"
MONTHS, CATEGORIES = "Month(s)", "Categories"
SPENDING = {"Food & Drink": 30.25, "Subscriptions": 11.00, "Shopping": 399.99, "Transport": 12.75}
TRANSFERS = {"PayNow & FAST": 70.00, "Cash Withdrawals": 80.00, "Transfers": 30.00}


@pytest.fixture
def db(tmp_path):
    """Where the dashboard under test keeps its database. It is created on the first visit."""
    return tmp_path / "finance.db"


@pytest.fixture
def dash(page, app_url):
    return Dashboard(page, app_url)


@pytest.fixture
def three_months(dash, db):
    """The dashboard showing THREE_MONTHS instead of the sample file."""
    build_database(db, THREE_MONTHS)
    return dash.open()


# -- starting ---------------------------------------------------------------

def test_first_start_shows_the_sample_data(dash, db):
    assert not db.exists()

    dash.open()

    dash.assert_no_errors()
    # Worked out by hand from bank_export_sample.csv. Nine merchants are spent at, leaving out
    # the wallet top-up, the cash machine, the salary and the interest.
    assert dash.top_row() == ("548.45", "3501.20", "2952.75", 9)
    assert dash.chosen(MONTHS) == [JAN]
    assert re.search(r"\b13 total", dash.captions())
    assert re.search(r"\b9 expense", dash.captions())
    assert len(stored(db)) == 13


def test_starting_with_an_existing_database_changes_nothing_in_it(dash, db):
    build_database(db, THREE_MONTHS)
    data.update_merchant_category(str(db), "KFC", "Entertainment")
    data.save_budgets(str(db), pd.DataFrame({"category": ["Shopping"], "monthly_limit": [9.5]}))
    before = snapshot(db)

    dash.open()
    dash.reload()

    assert dash.top_row() == ("633.99", "1045.00", "411.01", 4)
    assert snapshot(db) == before


def test_database_without_transactions_is_explained(dash, db):
    conn = sqlite3.connect(db)
    initialise_schema(conn)
    conn.close()

    dash.open()

    dash.assert_message("Error", "no transactions")
    assert dash.page.get_by_test_id("stException").count() == 0


# -- charts -----------------------------------------------------------------

def test_all_seven_charts_match_the_sample_file(dash):
    dash.open()

    eventually(dash.chart_count, 7)
    for key in CHARTS:
        chart = dash.page.locator(f".st-key-{key}_chart .js-plotly-plot")
        chart.scroll_into_view_if_needed()
        assert chart.locator("svg.main-svg").first.is_visible(), key

    spending = {
        "Utilities": 145.00,
        "Food & Drink": 67.70,        # 45.30 + 22.40
        "Transport": 32.70,           # 14.20 + 18.50
        "Subscriptions": 29.95,       # 9.99 + 15.98 + 3.98
        "Health & Wellness": 23.10,
    }                                 # 298.45 together
    assert dash.spending() == spending
    assert dash.chart_totals("share") == {
        "Utilities": 48.6, "Food & Drink": 22.7, "Transport": 11.0, "Subscriptions": 10.0,
        "Health & Wellness": 7.7}
    assert dash.chart_series("budget") == {
        "Actual Spend": spending, "Budget Limit": dict.fromkeys(spending, 0)}
    assert dash.chart_series("income") == {"Income": {JAN: 3501.20}, "Spend": {JAN: 548.45}}
    assert dash.chart_totals("daily") == {
        "2": 45.30, "3": 9.99, "4": 14.20, "5": 18.50, "8": 23.10, "9": 15.98, "11": 3.98,
        "12": 145.00, "15": 22.40}
    assert dash.chart_series("daily")["Transport"] == {"4": 14.20, "5": 18.50}
    assert dash.chart_totals("cumulative") == {
        "2025-01-02": 45.30, "2025-01-03": 55.29, "2025-01-04": 69.49, "2025-01-05": 87.99,
        "2025-01-08": 111.09, "2025-01-09": 127.07, "2025-01-11": 131.05, "2025-01-12": 276.05,
        "2025-01-15": 298.45}

    merchants = dash.chart_totals("merchants")
    assert sorted(merchants.values()) == [
        3.98, 9.99, 14.20, 15.98, 18.50, 22.40, 23.10, 45.30, 145.00]
    assert {"FAIRPRICE": 45.30, "GRAB": 18.50, "FOOD PANDA": 22.40}.items() <= merchants.items()


def test_labels_on_the_bars_agree_with_the_bars(dash):
    dash.open()

    for key, rounding in (("category", 0.5), ("merchants", 0.5), ("share", 0.05)):
        bars = [(value, text) for trace in dash.chart(key)
                for value, text in zip(trace["values"], trace["text"])]
        assert len(bars) == {"category": 5, "merchants": 9, "share": 5}[key]
        for value, text in bars:
            shown = float(re.sub(r"[^\d.]", "", text))
            assert abs(shown - value) <= rounding + 1e-6, (key, value, text)


# -- filters ----------------------------------------------------------------

def assert_all_spending_views_total(dash, expected):
    """The five spending charts and the spent side of the budget chart agree on one total."""
    assert round(sum(dash.chart_totals("category").values()), 2) == expected
    assert round(sum(dash.chart_totals("daily").values()), 2) == expected
    assert round(sum(dash.chart_totals("merchants").values()), 2) == expected
    assert round(sum(dash.chart_series("budget")["Actual Spend"].values()), 2) == expected
    assert max(dash.chart_totals("cumulative").values()) == expected
    assert abs(sum(dash.chart_totals("share").values()) - 100) < 0.5


def test_months_one_several_all_and_none(three_months):
    dash = three_months
    everything = ("633.99", "1045.00", "411.01", 4)

    assert dash.chosen(MONTHS) == [JAN, FEB, MAR]
    assert dash.top_row() == everything
    assert dash.spending() == SPENDING
    assert_all_spending_views_total(dash, 453.99)
    assert dash.chart_series("income") == {
        "Income": {JAN: 1000.00, FEB: 45.00}, "Spend": {JAN: 85.50, FEB: 430.25, MAR: 118.24}}

    dash.choose_only(MONTHS, FEB)
    assert dash.top_row() == ("430.25", "45.00", "-385.25", 2)
    assert dash.spending() == {"Food & Drink": 20.25, "Shopping": 300.00}
    assert_all_spending_views_total(dash, 320.25)
    assert dash.chart_series("income") == {"Income": {FEB: 45.00}, "Spend": {FEB: 430.25}}

    dash.choose_only(MONTHS, JAN, MAR)
    assert dash.top_row() == ("203.74", "1000.00", "796.26", 4)
    assert_all_spending_views_total(dash, 133.74)

    # With no month chosen the dashboard shows all of them.
    dash.clear(MONTHS)
    dash.assert_no_errors()
    assert dash.top_row() == everything
    assert dash.spending() == SPENDING


def test_removing_a_category_lowers_spending_by_exactly_that_category(three_months):
    dash = three_months

    dash.remove(CATEGORIES, "Shopping")

    assert dash.spending() == {"Food & Drink": 30.25, "Subscriptions": 11.00, "Transport": 12.75}
    assert_all_spending_views_total(dash, 54.00)  # 453.99 - 399.99
    # The amounts in the top row are for the months, whatever the category.
    assert dash.top_row()[:3] == ("633.99", "1045.00", "411.01")
    dash.open_log()
    assert "IKEA" not in {row[3] for row in dash.log()}

    dash.clear(CATEGORIES)
    dash.assert_no_errors()
    assert dash.spending() == SPENDING


def test_transfers_and_income_are_hidden_until_switched_on(three_months):
    dash = three_months
    dash.open_log()

    def received():
        return sorted((row[1], row[3]) for row in dash.export() if row[1] > 0)

    income = [(45.00, "TAN AH KOW"), (1000.00, "ACME PAY JAN")]

    assert dash.spending() == SPENDING
    assert received() == []

    dash.toggle("Include Transfers")
    assert dash.spending() == {**SPENDING, **TRANSFERS}
    assert_all_spending_views_total(dash, 633.99)
    assert received() == []
    assert set(TRANSFERS) <= {row[4] for row in dash.export()}

    dash.toggle("Include Income")
    assert dash.spending() == {**SPENDING, **TRANSFERS}
    assert received() == income

    dash.toggle("Include Transfers")
    assert dash.spending() == SPENDING
    assert received() == income

    # The top row always counts everything.
    assert dash.top_row() == ("633.99", "1045.00", "411.01", 4)


def test_filters_that_leave_nothing_do_not_cause_an_error(three_months):
    dash = three_months
    dash.open_log()

    dash.choose_only(CATEGORIES, "Income")

    dash.assert_no_errors()
    eventually(dash.chart_count, 7)
    assert dash.spending() == {}
    assert dash.log() == []
    assert dash.export() == []

    dash.choose_only(CATEGORIES, "Transport")
    dash.choose_only(MONTHS, JAN)
    dash.assert_no_errors()
    assert dash.spending() == {}
    assert dash.top_row() == ("85.50", "1000.00", "914.50", 0)
