"""The running dashboard, used in a real browser.

Most tests first store HISTORY: three months with every kind of transaction. The amounts in the
tests are added up by hand from this list.
"""

import re
import sqlite3
from contextlib import closing

import pytest
from playwright.sync_api import expect

from dashboard_page import Dashboard, eventually, money
from helpers import (
    SAMPLE_CSV,
    build_database,
    count_transactions,
    merchant_categories,
    query,
    statement,
)

from core.loader import initialise_schema

CARD = "5264-7110-0000-0000"

HISTORY = statement(
    ("05/01/2025", f"FAIRPRICE XTRA SI SGP 05JAN {CARD}", "100.00", "", "POS"),
    ("06/01/2025", f"SPOTIFY SI SGP 06JAN {CARD}", "10.00", "", "MST"),
    ("07/01/2025", "SALARY CREDIT", "", "3,000.00", "IBG"),
    ("10/02/2025", f"FAIRPRICE FINEST SI SGP 10FEB {CARD}", "50.00", "", "POS"),
    ("11/02/2025", "JANE LIM", "30.00", "", "ICT"),
    ("12/02/2025", "JANE LIM", "", "20.00", "ICT"),
    ("13/02/2025", "ATM CASH WITHDRAWAL", "200.00", "", "AWL"),
    ("05/03/2025", f"GRAB* GPC-000000000000 SI SGP 05MAR {CARD}", "1,234.50", "", ""),
    ("06/03/2025", "QWERTY (S) TRADING", "7.00", "", ""),
)
SPENDING = {"Food & Drink": 150.0, "Subscriptions": 10.0, "Transport": 1234.5, "Uncategorised": 7.0}


@pytest.fixture
def db(tmp_path):
    """Where app_url keeps its database. It is created at the first visit."""
    return tmp_path / "finance.db"


@pytest.fixture
def dashboard(page, app_url, db):
    """The dashboard, open in a browser, with HISTORY in its database."""
    build_database(db, HISTORY)
    dashboard = Dashboard(page, app_url).open()
    yield dashboard
    dashboard.check_no_crash()


# ---------------------------------------------------------------- the first visit

def test_the_first_visit_shows_the_sample_statement(page, app_url, db):
    assert not db.exists()

    dashboard = Dashboard(page, app_url).open()

    expect(page.get_by_text("Personal Finance Tracker")).to_be_visible()
    dashboard.expect_top_row(spent=548.45, income=3501.20, net=2952.75, merchants=9)
    dashboard.expect_chart("category_chart", {
        "Utilities": 145.0, "Food & Drink": 67.7, "Transport": 32.7, "Subscriptions": 29.95,
        "Health & Wellness": 23.1,
    })
    assert count_transactions(db) == 13

    # The sample file itself can be uploaded without adding anything.
    dashboard.upload(SAMPLE_CSV.read_bytes())
    expect(dashboard.success(dashboard.sidebar)).to_have_text(re.compile(r"\b0 new.*\b13\b"))
    assert count_transactions(db) == 13


def test_a_database_without_transactions_is_explained(page, app_url, db):
    with closing(sqlite3.connect(db)) as conn:
        initialise_schema(conn)

    dashboard = Dashboard(page, app_url)
    page.goto(app_url)

    expect(dashboard.error()).to_contain_text("no transactions")
    dashboard.check_no_crash()


# ---------------------------------------------------------------- figures

def test_the_top_row_and_the_seven_charts_show_the_right_figures(dashboard):
    dashboard.expect_top_row(spent=1631.50, income=3020.00, net=1388.50, merchants=4)
    expect(dashboard.metric("Code Coverage")).to_have_text("78%")
    expect(dashboard.main.get_by_test_id("stCaptionContainer").first).to_have_text(
        re.compile(r"\b5 expense transactions.*2025-01, 2025-02, 2025-03"))

    expect(dashboard.page.locator(".js-plotly-plot")).to_have_count(7)
    dashboard.expect_chart("category_chart", SPENDING)
    dashboard.expect_chart("share_chart", {
        "Food & Drink": 10.7, "Subscriptions": 0.7, "Transport": 88.1, "Uncategorised": 0.5})
    dashboard.expect_series("budget_chart", {
        "Actual Spend": SPENDING, "Budget Limit": dict.fromkeys(SPENDING, 0)})
    dashboard.expect_series("income_chart", {
        "Income": {"2025-01": 3000.0, "2025-02": 20.0},
        "Spend": {"2025-01": 110.0, "2025-02": 280.0, "2025-03": 1241.5}})
    dashboard.expect_series("daily_chart", {
        "Food & Drink": {"5": 100.0, "10": 50.0}, "Subscriptions": {"6": 10.0},
        "Transport": {"5": 1234.5}, "Uncategorised": {"6": 7.0}})
    dashboard.expect_chart("merchants_chart", {
        "FAIRPRICE": 150.0, "SPOTIFY": 10.0, "GRAB": 1234.5, "QWERTY TRADING": 7.0})
    eventually(
        lambda: {day[:10]: v for day, v in dashboard.chart("cumulative_chart").items()},
        {"2025-01-05": 100.0, "2025-01-06": 110.0, "2025-02-10": 160.0,
         "2025-03-05": 1394.5, "2025-03-06": 1401.5})


def test_uncategorised_transactions_are_listed_for_review(dashboard):
    warning = dashboard.warning(dashboard.main)

    expect(warning).to_have_text(re.compile(r"\b1 uncategorised"))
    expect(warning).to_have_text(money(-7))
    expect(dashboard.main.get_by_test_id("stDataFrame").first).to_contain_text("QWERTY TRADING")


# ---------------------------------------------------------------- filters

def test_the_month_filter_applies_to_the_whole_page(dashboard):
    assert dashboard.filter_choices("Month") == ["2025-01", "2025-02", "2025-03"]

    dashboard.remove_filter("2025-01")
    dashboard.expect_top_row(spent=1521.50, income=20.00, net=-1501.50, merchants=3)

    dashboard.remove_filter("2025-03")
    dashboard.expect_top_row(spent=280.00, income=20.00, net=-260.00, merchants=1)
    for chart in ("category_chart", "budget_chart"):
        dashboard.expect_chart(chart, {"Food & Drink": 50.0})
    dashboard.expect_chart("share_chart", {"Food & Drink": 100.0})
    dashboard.expect_series(
        "income_chart", {"Income": {"2025-02": 20.0}, "Spend": {"2025-02": 280.0}})
    dashboard.expect_chart("daily_chart", {"10": 50.0})
    dashboard.expect_chart("merchants_chart", {"FAIRPRICE": 50.0})
    eventually(lambda: list(dashboard.chart("cumulative_chart").values()), [50.0])

    dashboard.open_log()
    eventually(lambda: dashboard.log_column("Merchant"),
               ["ATM CASH WITHDRAWAL", "JANE LIM", "FAIRPRICE"])


def test_the_category_filter_applies_to_the_spending_views(dashboard):
    dashboard.remove_filter("Transport")

    left = {name: spent for name, spent in SPENDING.items() if name != "Transport"}
    dashboard.expect_chart("category_chart", left)
    dashboard.expect_chart("budget_chart", left)
    dashboard.expect_chart("daily_chart", {"5": 100.0, "6": 17.0, "10": 50.0})
    dashboard.expect_chart(
        "merchants_chart", {"FAIRPRICE": 150.0, "SPOTIFY": 10.0, "QWERTY TRADING": 7.0})
    # The amounts in the top row are for the selected months, whatever the categories are.
    dashboard.expect_top_row(spent=1631.50, income=3020.00, net=1388.50, merchants=3)

    dashboard.open_log()
    eventually(lambda: dashboard.log_column("Merchant"), [
        "QWERTY TRADING", "ATM CASH WITHDRAWAL", "JANE LIM", "FAIRPRICE", "SPOTIFY", "FAIRPRICE"])


def test_transfers_are_hidden_until_they_are_switched_on(dashboard):
    dashboard.expect_chart("category_chart", SPENDING)

    dashboard.switch("Include Transfers")

    dashboard.expect_chart(
        "category_chart", {**SPENDING, "PayNow & FAST": 30.0, "Cash Withdrawals": 200.0})
    dashboard.expect_chart("merchants_chart", {
        "FAIRPRICE": 150.0, "SPOTIFY": 10.0, "GRAB": 1234.5, "QWERTY TRADING": 7.0,
        "JANE LIM": 30.0, "ATM CASH WITHDRAWAL": 200.0})
    dashboard.expect_top_row(spent=1631.50, income=3020.00, net=1388.50, merchants=6)

    dashboard.switch("Include Transfers")
    dashboard.expect_chart("category_chart", SPENDING)


def test_income_is_hidden_until_it_is_switched_on(dashboard):
    dashboard.open_log()
    eventually(lambda: dashboard.log_column("Amount (SGD)"),
               ["-7", "-1234.5", "-200", "-30", "-50", "-10", "-100"])

    dashboard.switch("Include Income")

    eventually(lambda: dashboard.log_column("Amount (SGD)"),
               ["-7", "-1234.5", "-200", "20", "-30", "-50", "3000", "-10", "-100"])
    # Income is money received. It is never part of spending.
    dashboard.expect_chart("category_chart", SPENDING)


# ---------------------------------------------------------------- the transaction log

def test_the_log_can_be_searched(dashboard):
    dashboard.open_log()

    def finds(text, *merchants):
        dashboard.search(text)
        eventually(lambda: dashboard.log_column("Merchant"), list(merchants))

    finds("fairprice", "FAIRPRICE", "FAIRPRICE")            # any letter case
    finds("Finest", "FAIRPRICE")                            # only in the bank's description
    finds("qwerty trading", "QWERTY TRADING")               # only in the merchant name
    finds("grab* gpc", "GRAB")                              # symbols are ordinary text
    finds("(s)", "QWERTY TRADING")
    finds("no such shop")
    finds("", "QWERTY TRADING", "GRAB", "ATM CASH WITHDRAWAL", "JANE LIM", "FAIRPRICE", "SPOTIFY",
          "FAIRPRICE")


def test_the_log_is_exported_as_it_is_shown(dashboard):
    dashboard.open_log()

    everything = dashboard.export_log()
    assert [(r["Date"], float(r["Amount (SGD)"]), r["Merchant"], r["Category"], r["Code"])
            for r in everything] == [
        ("2025-03-06", -7.0, "QWERTY TRADING", "Uncategorised", ""),
        ("2025-03-05", -1234.5, "GRAB", "Transport", ""),
        ("2025-02-13", -200.0, "ATM CASH WITHDRAWAL", "Cash Withdrawals", "AWL"),
        ("2025-02-11", -30.0, "JANE LIM", "PayNow & FAST", "ICT"),
        ("2025-02-10", -50.0, "FAIRPRICE", "Food & Drink", "POS"),
        ("2025-01-06", -10.0, "SPOTIFY", "Subscriptions", "MST"),
        ("2025-01-05", -100.0, "FAIRPRICE", "Food & Drink", "POS"),
    ]
    assert everything[0]["Description"] == "QWERTY (S) TRADING"

    dashboard.search("fairprice")
    eventually(lambda: len(dashboard.table("txn_log_editor")), 2)
    assert [r["Date"] for r in dashboard.export_log()] == ["2025-02-10", "2025-01-05"]


def test_a_merchant_can_be_moved_to_another_category(dashboard, db):
    dashboard.open_log()
    before = merchant_categories(db)

    dashboard.edit_cell(
        "txn_log_editor", row="FAIRPRICE", column="Category", value="Shopping", menu=True)
    save = dashboard.page.get_by_role("button", name="Save Category Updates")
    expect(save).to_be_visible()
    assert merchant_categories(db) == before        # nothing changes until it is saved

    save.click()
    expect(dashboard.success(dashboard.main).filter(has_text="updated")).to_be_visible()

    moved = {"Shopping": 150.0, "Subscriptions": 10.0, "Transport": 1234.5, "Uncategorised": 7.0}
    dashboard.expect_chart("category_chart", moved)
    assert merchant_categories(db) == {**before, "FAIRPRICE": "Shopping"}

    # It applies to all transactions of the merchant, and it is still there on the next visit.
    dashboard.open()
    dashboard.expect_chart("category_chart", moved)
    dashboard.open_log()
    eventually(lambda: [row["Category"] for row in dashboard.table("txn_log_editor")
                        if row["Merchant"] == "FAIRPRICE"], ["Shopping", "Shopping"])


def test_an_uncategorised_merchant_can_be_found_and_fixed(dashboard, db):
    before = merchant_categories(db)
    dashboard.open_log()
    dashboard.search("qwerty")
    eventually(lambda: dashboard.log_column("Merchant"), ["QWERTY TRADING"])

    dashboard.edit_cell("txn_log_editor", row="QWERTY TRADING", column="Category",
                        value="Entertainment", menu=True)
    dashboard.page.get_by_role("button", name="Save Category Updates").click()

    expect(dashboard.success(dashboard.main).filter(has_text="categorised")).to_be_visible()
    assert merchant_categories(db) == {**before, "QWERTY TRADING": "Entertainment"}


# ---------------------------------------------------------------- budgets

def test_a_budget_is_saved_and_compared_for_the_months_shown(dashboard, db):
    eventually(lambda: sorted(row["Category"] for row in dashboard.table("budget_editor")),
               sorted(SPENDING))           # spending categories only: no income or transfers

    dashboard.edit_cell("budget_editor", row="Food & Drink",
                        column="Monthly Limit (SGD)", value="120")
    dashboard.page.get_by_role("button", name="Save Budget Limits").click()

    expect(dashboard.success(dashboard.main).filter(has_text="Budget")).to_be_visible()
    saved = dict(query(db, "SELECT category, monthly_limit FROM Budgets WHERE monthly_limit > 0"))
    assert saved == {"Food & Drink": 120.0}
    dashboard.expect_limit("Food & Drink", 360.0)       # three months

    dashboard.open()                                    # still there on the next visit
    dashboard.expect_limit("Food & Drink", 360.0)
    dashboard.remove_filter("2025-03")
    dashboard.expect_limit("Food & Drink", 240.0)
    dashboard.remove_filter("2025-02")
    dashboard.expect_limit("Food & Drink", 120.0)
    assert dashboard.chart_series("budget_chart")["Actual Spend"]["Food & Drink"] == 100.0


# ---------------------------------------------------------------- uploads

APRIL = statement(
    ("06/03/2025", "QWERTY (S) TRADING", "7.00", "", ""),       # already in HISTORY
    ("01/04/2025", "NETFLIX.COM", "15.50", "", "MST"),
    ("02/04/2025", "EMPLOYER", "", "1,000.00", "IBG"),
)


def test_an_uploaded_statement_is_added_once(dashboard, db):
    dashboard.upload(APRIL, "april.csv")

    expect(dashboard.success(dashboard.sidebar)).to_have_text(re.compile(r"\b2 new.*\b1 dup"))
    expect(dashboard.warning(dashboard.sidebar)).to_have_count(0)
    dashboard.expect_top_row(spent=1647.00, income=4020.00, net=2373.00, merchants=5)
    dashboard.expect_chart("category_chart", {**SPENDING, "Subscriptions": 25.5})
    eventually(lambda: dashboard.filter_choices("Month"),
               ["2025-01", "2025-02", "2025-03", "2025-04"])
    assert count_transactions(db) == 11

    dashboard.upload(APRIL, "april again.csv")

    expect(dashboard.success(dashboard.sidebar)).to_have_text(re.compile(r"\b0 new.*\b3 dup"))
    dashboard.expect_top_row(spent=1647.00, income=4020.00, net=2373.00, merchants=5)
    assert count_transactions(db) == 11


def test_the_user_is_told_which_lines_could_not_be_read(dashboard, db):
    dashboard.upload(statement(
        ("01/04/2025", "NETFLIX.COM", "15.50", "", "MST"),
        ("not a date", "SHOP", "1.00", "", "POS"),              # line 3
        ("03/04/2025", "NETFLIX.COM", "16.50", "", "MST"),
        ("04/04/2025", "SHOP", "not an amount", "", "POS"),     # line 5
    ))

    expect(dashboard.warning(dashboard.sidebar)).to_contain_text("lines 3 and 5")
    expect(dashboard.success(dashboard.sidebar)).to_have_text(re.compile(r"\b2 new"))
    dashboard.expect_top_row(spent=1663.50, income=3020.00, net=1356.50, merchants=5)
    assert count_transactions(db) == 11


def test_a_file_that_cannot_be_used_is_refused_with_a_reason(dashboard, db):
    error = dashboard.error(dashboard.sidebar)

    dashboard.upload("Name,Phone\nJane,123\n", "contacts.csv")
    expect(error).to_contain_text(re.compile("unsupported", re.I))

    dashboard.upload(statement(("01/04/2025", "NOTHING", "", "", "POS")), "empty.csv")
    expect(error).to_contain_text("no transactions")

    dashboard.upload(b"\x89PNG\r\n\x1a\n\xff\xfe\x00", "picture.csv")
    expect(error).to_have_text(re.compile(r"^(?!.*no transactions).+", re.S))     # a new message

    dashboard.expect_top_row(spent=1631.50, income=3020.00, net=1388.50, merchants=4)
    assert count_transactions(db) == 9

    # A good file still works after that.
    dashboard.upload(APRIL, "april.csv")
    expect(dashboard.success(dashboard.sidebar)).to_have_text(re.compile(r"\b2 new"))
    expect(error).to_have_count(0)


def test_an_import_that_fails_half_way_adds_nothing(dashboard, db):
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("""
            CREATE TRIGGER fail BEFORE INSERT ON Transactions WHEN NEW.description = 'EMPLOYER'
            BEGIN SELECT RAISE(ABORT, 'disk is full'); END
        """)
        conn.commit()

    dashboard.upload(APRIL)

    expect(dashboard.error(dashboard.sidebar)).to_contain_text("disk is full")
    expect(dashboard.success(dashboard.sidebar)).to_have_count(0)
    assert count_transactions(db) == 9
    assert "NETFLIX.COM" not in merchant_categories(db)
