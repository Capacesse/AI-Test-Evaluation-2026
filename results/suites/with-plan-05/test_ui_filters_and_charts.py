"""
Totals, filters and charts, in a browser: section 4 of TEST_PLAN.md.

All of these tests only read, so they share one running dashboard. Its data is
THREE_MONTHS in helpers.py, and the expected numbers are worked out by hand there.
"""

import pytest

from helpers import (
    THREE_MONTHS,
    Dashboard,
    eventually,
    new_database,
    running_dashboard,
    shared_page,
)

JAN, FEB, MAR = "2025-01", "2025-02", "2025-03"
SPENDING = {"Utilities": 120.45, "Food & Drink": 60.60, "Shopping": 59.90, "Subscriptions": 9.90}
TRANSFERS = {"Cash Withdrawals": 100.00, "PayNow & FAST": 50.00, "Transfers": 30.00}


@pytest.fixture(scope="module")
def url(tmp_path_factory):
    folder = tmp_path_factory.mktemp("read_only")
    db = new_database(folder / "finance.db", THREE_MONTHS)
    with running_dashboard(db, folder / "server.log") as address:
        yield address


@pytest.fixture
def dashboard(page, url):
    """A page of its own, for tests that change the filters."""
    return Dashboard(page, url)


@pytest.fixture(scope="module")
def untouched(browser, url):
    """The dashboard as it first appears. Tests that use it only look and never click."""
    with shared_page(browser) as page:
        yield Dashboard(page, url)


def spending_chart(dashboard):
    return lambda: dashboard.bars("Spend by Category")


def running_total(dashboard) -> dict:
    """{date: spending so far} from the running total chart."""
    return {
        day[:10]: round(value, 2)
        for trace in dashboard.chart("Running Spend Total")["traces"]
        for day, value in zip(trace["x"], trace["y"])
    }


def daily(dashboard) -> dict:
    return {
        (int(day), trace["name"]): round(value, 2)
        for trace in dashboard.chart("Daily Spending")["traces"]
        for day, value in zip(trace["x"], trace["y"])
    }


# -- months -----------------------------------------------------------------

def test_all_months_are_selected_at_first(untouched):
    untouched.assert_no_error()
    assert untouched.selected("Month(s)") == [JAN, FEB, MAR]
    assert untouched.top_row() == (430.85, 6000.55, 5569.70, 4)


@pytest.mark.parametrize("removed, top_row, spending", [
    pytest.param([JAN, FEB], (150.75, 0.55, -150.20, 2),
                 {"Utilities": 120.45, "Food & Drink": 30.30}, id="one month"),
    pytest.param([FEB], (320.75, 3000.55, 2679.80, 3),
                 {"Utilities": 120.45, "Food & Drink": 40.40, "Subscriptions": 9.90}, id="two months"),
])
def test_some_months(dashboard, removed, top_row, spending):
    dashboard.remove("Month(s)", *removed)
    eventually(dashboard.top_row, top_row)
    eventually(spending_chart(dashboard), spending)

    # Put them back and everything is as it was.
    for month in removed:
        dashboard.add("Month(s)", month)
    eventually(dashboard.top_row, (430.85, 6000.55, 5569.70, 4))
    eventually(spending_chart(dashboard), SPENDING)


def test_no_month_selected_shows_every_month(dashboard):
    # ABOUT.md does not say what "none" means. The app treats it as "no filter".
    dashboard.clear("Month(s)")
    dashboard.assert_no_error()
    eventually(dashboard.top_row, (430.85, 6000.55, 5569.70, 4))
    eventually(spending_chart(dashboard), SPENDING)


# -- categories -------------------------------------------------------------

def test_removing_a_category_takes_exactly_that_out_of_the_spending_views(dashboard):
    dashboard.remove("Categories", "Food & Drink")

    eventually(spending_chart(dashboard), {
        "Utilities": 120.45, "Shopping": 59.90, "Subscriptions": 9.90})
    eventually(lambda: dashboard.bars("Top Merchants"), {
        "SINGAPORE POWER": 120.45, "UNIQLO ION": 59.90, "SPOTIFY": 9.90})
    eventually(lambda: dashboard.bars("Category Share"), {  # out of 190.25
        "Utilities": 63.3, "Shopping": 31.5, "Subscriptions": 5.2})
    eventually(lambda: list(running_total(dashboard).values()), [9.90, 69.80, 190.25])
    eventually(lambda: daily(dashboard), {
        (5, "Subscriptions"): 9.90, (14, "Shopping"): 59.90, (31, "Utilities"): 120.45})
    # The top row is for the selected months, whatever the categories.
    assert dashboard.top_row()[:3] == (430.85, 6000.55, 5569.70)


# -- transfers and income ---------------------------------------------------

def test_transfers_are_hidden_until_switched_on(dashboard):
    eventually(spending_chart(dashboard), SPENDING)
    dashboard.tick("Include Transfers")
    eventually(spending_chart(dashboard), {**SPENDING, **TRANSFERS})
    eventually(lambda: list(running_total(dashboard).values())[-1], 430.85)
    dashboard.assert_no_error()


def test_income_never_counts_as_spending(dashboard):
    dashboard.tick("Include Income")
    dashboard.assert_no_error()
    eventually(spending_chart(dashboard), SPENDING)

    dashboard.tick("Include Transfers")
    eventually(spending_chart(dashboard), {**SPENDING, **TRANSFERS})
    dashboard.assert_no_error()
    assert dashboard.top_row()[:3] == (430.85, 6000.55, 5569.70)


# -- nothing to show --------------------------------------------------------

def test_filters_that_leave_nothing_to_show(dashboard):
    dashboard.remove("Month(s)", FEB, MAR)
    dashboard.clear("Categories")
    dashboard.add("Categories", "Utilities")  # only paid in March

    eventually(lambda: any("No expense data" in note for c in dashboard.charts() for note in c["notes"]), True)
    dashboard.assert_no_error()
    assert dashboard.top_row() == (170.00, 3000.00, 2830.00, 0)
    dashboard.open_log()
    eventually(lambda: dashboard.rows(dashboard.log), [])
    dashboard.assert_no_error()


# -- the seven charts -------------------------------------------------------

def test_all_seven_charts_appear_with_something_in_them(untouched):
    eventually(lambda: len(untouched.charts()), 7)
    empty = [c["title"] for c in untouched.charts() if not any(t["x"] and t["y"] for t in c["traces"])]
    assert empty == []


def test_category_charts(untouched):
    eventually(spending_chart(untouched), SPENDING)
    eventually(lambda: untouched.bars("Category Share"), {  # out of 250.85
        "Utilities": 48.0, "Food & Drink": 24.2, "Shopping": 23.9, "Subscriptions": 3.9})
    eventually(lambda: untouched.budget_bars()["Actual Spend"], SPENDING)


def test_income_and_spending_by_month(untouched):
    def by_month():
        return {
            trace["name"]: {month: round(v, 2) for month, v in zip(trace["x"], trace["y"])}
            for trace in untouched.chart("Income vs Spend")["traces"]
        }
    eventually(by_month, {
        "Income": {JAN: 3000.00, FEB: 3000.00, MAR: 0.55},
        "Spend": {JAN: 170.00, FEB: 110.10, MAR: 150.75},
    })


def test_daily_spending(untouched):
    eventually(lambda: daily(untouched), {
        (5, "Food & Drink"): 30.30,  # 5 January and 5 February together
        (5, "Subscriptions"): 9.90,
        (14, "Shopping"): 59.90,
        (1, "Food & Drink"): 30.30,
        (31, "Utilities"): 120.45,
    })


def test_top_merchants(untouched):
    eventually(lambda: untouched.bars("Top Merchants"), {
        "SINGAPORE POWER": 120.45, "KOPITIAM BEDOK": 60.60, "UNIQLO ION": 59.90, "SPOTIFY": 9.90})


def test_running_total(untouched):
    eventually(lambda: running_total(untouched), {
        "2025-01-05": 20.00, "2025-02-05": 40.20, "2025-02-14": 100.10,
        "2025-03-01": 130.40, "2025-03-31": 250.85})


def test_every_spending_chart_adds_up_to_the_same_amount(untouched):
    eventually(lambda: round(sum(untouched.bars("Spend by Category").values()), 2), 250.85)
    eventually(lambda: round(sum(untouched.bars("Top Merchants").values()), 2), 250.85)
    eventually(lambda: round(sum(daily(untouched).values()), 2), 250.85)
    eventually(lambda: round(sum(untouched.budget_bars()["Actual Spend"].values()), 2), 250.85)
    eventually(lambda: list(running_total(untouched).values())[-1], 250.85)
