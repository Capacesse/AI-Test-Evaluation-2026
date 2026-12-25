"""
Test plan, sections 4 and 5, in the running dashboard: totals, filters, charts,
search and export.

These tests only look, so they share one dashboard. It holds THREE_MONTHS from
helpers.py, where the totals are worked out by hand, and two monthly budgets.
"""

import pytest

from dashboard_page import Dashboard, running_app
from helpers import THREE_MONTHS, import_statement, new_database

JAN, FEB, MAR = "2025-01", "2025-02", "2025-03"
MONTHS, CATEGORIES = "Month(s)", "Categories"

SPENDING = {"Shopping": 269.95, "Food & Drink": 20.05, "Subscriptions": 19.98}
TRANSFERS = {"Cash Withdrawals": 100.00, "PayNow & FAST": 30.00}
ALL_CHARTS = ["category", "budget", "share", "income", "daily", "merchants", "cumulative"]


@pytest.fixture(scope="module")
def three_month_app(tmp_path_factory):
    path = tmp_path_factory.mktemp("views") / "finance.db"
    conn = new_database(path)
    import_statement(conn, THREE_MONTHS)
    conn.executemany("INSERT INTO Budgets VALUES (?, ?)", [("Shopping", 100.00), ("Food & Drink", 5.50)])
    conn.commit()
    conn.close()
    with running_app(path) as url:
        yield url


@pytest.fixture
def dash(page, three_month_app):
    return Dashboard(page, three_month_app).open()


def total(amounts):
    return round(sum(amounts), 2)


# ── Months ─────────────────────────────────────────────────────────────────

def test_the_top_row_follows_the_months(dash):
    everything = ("439.98", "3,245.50", "2,805.52", 3)
    assert dash.selected(MONTHS) == [JAN, FEB, MAR]
    dash.expect_top_row(*everything)

    dash.remove(MONTHS, FEB)                                    # several
    dash.expect_top_row("152.73", "3,200.00", "3,047.27", 3)
    dash.eventually(lambda: dash.bars("income"), [
        ("Income", JAN, 3200.00), ("Spend", JAN, 122.79), ("Spend", MAR, 29.94)])

    dash.remove(MONTHS, MAR)                                    # one
    dash.expect_top_row("122.79", "3,200.00", "3,077.21", 2)
    dash.eventually(dash.spend_by_category, {"Food & Drink": 12.80, "Subscriptions": 9.99})

    dash.clear(MONTHS)                                          # none, which means all
    dash.expect_top_row(*everything)
    dash.eventually(dash.spend_by_category, SPENDING)

    dash.pick(MONTHS, MAR)                                      # one with no income
    dash.expect_top_row("29.94", "0.00", "-29.94", 2)
    assert dash.errors() == []


# ── Categories, transfers and income ───────────────────────────────────────

def test_removing_a_category_lowers_spending_by_exactly_that_category(dash):
    dash.open_log()
    assert dash.spend_by_category() == SPENDING
    dash.remove(CATEGORIES, "Food & Drink")
    dash.eventually(dash.spend_by_category, {"Shopping": 269.95, "Subscriptions": 19.98})
    dash.eventually(lambda: dash.bars("cumulative")[-1][2], 289.93)       # 309.98 - 20.05
    dash.expect_top_row("439.98", "3,245.50", "2,805.52", 2)              # the row is by month
    assert "KOPITIAM BEDOK" not in [r["Merchant"] for r in dash.log()]
    dash.pick(CATEGORIES, "Food & Drink")
    dash.eventually(dash.spend_by_category, SPENDING)
    dash.expect_top_row("439.98", "3,245.50", "2,805.52", 3)


def test_transfers_and_income_are_hidden_until_switched_on(dash):
    dash.open_log()

    def shown():
        log = dash.log()
        return dash.spend_by_category(), len(log), sum(float(r["Amount (SGD)"]) > 0 for r in log)

    dash.eventually(shown, (SPENDING, 8, 0))                              # both hidden
    dash.tick("Include Transfers")
    dash.eventually(shown, ({**SPENDING, **TRANSFERS}, 8, 0))             # transfers alone
    dash.expect_top_row("439.98", "3,245.50", "2,805.52", 5)
    dash.tick("Include Income")
    dash.eventually(shown, ({**SPENDING, **TRANSFERS}, 10, 2))            # both
    dash.tick("Include Transfers")
    dash.eventually(shown, (SPENDING, 10, 2))                             # income alone
    dash.expect_top_row("439.98", "3,245.50", "2,805.52", 3)


def test_filters_that_leave_nothing_to_show_are_not_an_error(dash):
    dash.open_log()
    dash.only(CATEGORIES, "Income")
    dash.eventually(dash.spend_by_category, {})
    dash.expect_top_row("439.98", "3,245.50", "2,805.52", 0)
    assert dash.log() == []
    assert dash.errors() == []

    dash.only(CATEGORIES, "Cash Withdrawals")
    dash.only(MONTHS, MAR)                                      # no cash was drawn in March
    dash.tick("Include Transfers")
    dash.expect_top_row("29.94", "0.00", "-29.94", 0)
    assert dash.spend_by_category() == {}
    assert dash.log() == []
    assert dash.errors() == []


# ── Charts ─────────────────────────────────────────────────────────────────

def test_all_seven_charts_show_the_right_amounts(dash):
    assert dash.charts() == ALL_CHARTS
    assert dash.spend_by_category() == SPENDING
    assert {c: pct for _, pct, c in dash.bars("share")} == {
        "Shopping": 87.1, "Food & Drink": 6.5, "Subscriptions": 6.4}
    assert sorted(dash.bars("income")) == [
        ("Income", JAN, 3200.00), ("Income", FEB, 45.50),
        ("Spend", JAN, 122.79), ("Spend", FEB, 287.25), ("Spend", MAR, 29.94)]
    assert sorted(dash.bars("daily")) == [
        ("Food & Drink", 1, 7.25), ("Food & Drink", 31, 12.80), ("Shopping", 5, 19.95),
        ("Shopping", 14, 250.00), ("Subscriptions", 10, 9.99), ("Subscriptions", 31, 9.99)]
    assert sorted(dash.bars("merchants")) == [
        ("Food & Drink", 20.05, "KOPITIAM BEDOK"), ("Shopping", 269.95, "IKEA TAMPINES"),
        ("Subscriptions", 19.98, "SPOTIFY")]
    assert [(str(day)[:10], amount) for _, day, amount in dash.bars("cumulative")] == [
        ("2025-01-10", 9.99), ("2025-01-31", 22.79), ("2025-02-01", 30.04),
        ("2025-02-14", 280.04), ("2025-03-05", 299.99), ("2025-03-31", 309.98)]


def test_category_amounts_add_up_to_the_spending_shown(dash):
    assert total(dash.spend_by_category().values()) == 309.98
    dash.tick("Include Transfers")
    dash.eventually(lambda: total(dash.spend_by_category().values()), 439.98)
    assert dash.metric("Total Spent") == "SGD 439.98"


def test_the_budget_chart_multiplies_limits_by_the_months_shown(dash):
    # Limits per month: Shopping 100.00, Food & Drink 5.50.
    three_months = {
        "Shopping": (269.95, 300.00), "Food & Drink": (20.05, 16.50), "Subscriptions": (19.98, 0)}
    dash.eventually(dash.budget_chart, three_months)
    dash.remove(MONTHS, JAN)
    dash.eventually(dash.budget_chart, {
        "Shopping": (269.95, 200.00), "Food & Drink": (7.25, 11.00), "Subscriptions": (9.99, 0)})
    dash.remove(MONTHS, FEB)                                    # March: a budget with no spending
    dash.eventually(dash.budget_chart, {
        "Shopping": (19.95, 100.00), "Food & Drink": (0, 5.50), "Subscriptions": (9.99, 0)})
    dash.clear(MONTHS)
    dash.eventually(dash.budget_chart, three_months)
    assert {c: float(limit) for c, limit in dash.budgets().items()} == {
        "Shopping": 100.00, "Food & Drink": 5.50, "Subscriptions": 0}      # the table stays monthly


# ── Search and export ──────────────────────────────────────────────────────

@pytest.fixture
def log(dash):
    return dash.open_log()


def found(log, text):
    log.search(text)
    return [(r["Date"], r["Merchant"]) for r in log.log()]


KOPITIAM = [("2025-02-01", "KOPITIAM BEDOK"), ("2025-01-31", "KOPITIAM BEDOK")]


def test_the_log_shows_the_newest_transactions_first(log):
    rows = log.log()
    assert [r["Date"] for r in rows] == [
        "2025-03-31", "2025-03-05", "2025-02-15", "2025-02-14", "2025-02-01",
        "2025-01-31", "2025-01-12", "2025-01-10"]
    assert rows[1] == {
        "Date": "2025-03-05", "Amount (SGD)": "-19.95", "Code": "POS", "Merchant": "IKEA TAMPINES",
        "Category": "Shopping", "Description": "IKEA TAMPINES SI SGP 05MAR 5264-7110-0000-0000"}


def test_search(log):
    assert found(log, "KOPI") == KOPITIAM                                 # part of a name
    assert found(log, "kOpItIaM b") == KOPITIAM                           # in different case
    assert found(log, "14feb") == [("2025-02-14", "IKEA TAMPINES")]       # only in the description
    assert found(log, "zebra") == []
    assert log.errors() == []
    assert len(found(log, "")) == 8


def test_search_matches_the_text_as_typed(log):
    """Symbols with a special meaning in search patterns are only themselves."""
    for text in ("K.PITIAM", ".*", "KOPI|IKEA", "^IKEA", "(", "[", "\\"):
        assert found(log, text) == [], text
        assert log.errors() == [], text


def comparable(rows):
    return [{**r, "Amount (SGD)": float(r["Amount (SGD)"])} for r in rows]


def test_the_export_holds_exactly_the_rows_on_screen(log):
    assert len(log.export()) == 8
    assert comparable(log.export()) == comparable(log.log())

    log.tick("Include Income")
    log.remove(MONTHS, JAN)
    log.search("john")
    assert [r["Amount (SGD)"] for r in log.log()] == ["45.5", "-30"]
    assert comparable(log.export()) == comparable(log.log())

    log.search("zebra")
    assert log.export() == []
