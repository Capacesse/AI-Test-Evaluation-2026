"""The running dashboard, used in a browser.

Most tests open it on the THREE_MONTHS statement in helpers.py, whose totals are
listed there. The database is only made when the page is first opened, so a test
can put its own in place before that."""

import csv
import re
import sqlite3
from contextlib import closing

import pytest
from playwright.sync_api import expect

from helpers import (
    BUDGETS, LOG, SAMPLE, THREE_MONTHS, UNCATEGORISED, build_database, chart, edit_cell,
    eventually, grid, metric, open_dashboard, query, statement, totals, upload,
)

expect.set_options(timeout=20_000)


@pytest.fixture
def db(tmp_path):
    """The database that app_url uses, holding THREE_MONTHS."""
    return build_database(tmp_path / "finance.db", THREE_MONTHS)


@pytest.fixture
def dashboard(db, page, app_url):
    """The dashboard, open on THREE_MONTHS."""
    open_dashboard(page, app_url)
    yield page
    expect(page.get_by_test_id("stException")).to_have_count(0)


def expect_top_row(page, spent: str, income: str, net: str, merchants: str) -> None:
    expect(metric(page, "Total Spent")).to_have_text(f"SGD {spent}")
    expect(metric(page, "Total Income")).to_have_text(f"SGD {income}")
    expect(metric(page, "Net Flow")).to_have_text(f"SGD {net}")
    expect(metric(page, "Unique Merchants")).to_have_text(merchants)


def open_log(page) -> None:
    page.get_by_text("Full Transaction Log").click()
    expect(page.get_by_role("button", name="Export to CSV")).to_be_visible()


def logged(page) -> list[tuple]:
    """The transactions listed in the log."""
    return [(r["Date"], r["Merchant"], float(r["Amount (SGD)"])) for r in grid(page, LOG)]


def deselect(page, option: str) -> None:
    """Take a month or a category out of its filter."""
    page.get_by_role("button", name=f"Remove {option}", exact=True).click()


def budget_limits(page) -> dict:
    return {r["Category"]: float(r["Monthly Limit (SGD)"]) for r in grid(page, BUDGETS)}


# --- Opening the dashboard ----------------------------------------------------

def test_the_first_visit_shows_the_sample_statement(page, app_url, tmp_path):
    with open(SAMPLE, encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    spent = sum(float(r["Withdrawal Amount"] or 0) for r in rows)
    income = sum(float(r["Deposit Amount"] or 0) for r in rows)

    open_dashboard(page, app_url)

    expect(page.get_by_role("heading", name="Personal Finance Tracker")).to_be_visible()
    expect(metric(page, "Total Spent")).to_have_text(f"SGD {spent:,.2f}")
    expect(metric(page, "Total Income")).to_have_text(f"SGD {income:,.2f}")
    expect(metric(page, "Net Flow")).to_have_text(f"SGD {income - spent:,.2f}")
    expect(page.get_by_text(f"{len(rows)} total transactions")).to_be_visible()
    expect(page.get_by_test_id("stException")).to_have_count(0)
    assert query(tmp_path / "finance.db", "SELECT COUNT(*) FROM Transactions") == [(len(rows),)]


def test_an_existing_database_is_shown_as_it_is(dashboard):
    expect_top_row(dashboard, spent="495.00", income="3,040.00", net="2,545.00", merchants="5")
    expect(dashboard.get_by_text("Showing 6 expense transactions")).to_be_visible()


def test_a_database_without_transactions_is_explained(db, page, app_url):
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("DELETE FROM Transactions")
        conn.commit()
    page.goto(app_url)
    expect(page.get_by_test_id("stAlert")).to_contain_text("has no transactions", timeout=60_000)


# --- Charts -------------------------------------------------------------------

def test_the_seven_charts(dashboard):
    expect(dashboard.get_by_test_id("stPlotlyChart")).to_have_count(7)
    by_category = {
        "Food & Drink": 150, "Shopping": 70, "Transport": 20, "Uncategorised": 15, "Subscriptions": 10,
    }

    eventually(lambda: totals(dashboard, "Spend by Category"), by_category)
    eventually(lambda: totals(dashboard, "Category Share of Total Spend"), {
        "Food & Drink": 56.6, "Shopping": 26.4, "Transport": 7.5, "Uncategorised": 5.7, "Subscriptions": 3.8,
    })
    eventually(lambda: chart(dashboard, "Budget vs Actual Spend"), {
        **{("Actual Spend", category): spent for category, spent in by_category.items()},
        **{("Budget Limit", category): 0 for category in by_category},
    })
    # Everything that left or entered the account, transfers included.
    eventually(lambda: chart(dashboard, "Income vs Spend by Month"), {
        ("Income", "2025-01"): 3000, ("Income", "2025-02"): 40,
        ("Spend", "2025-01"): 310, ("Spend", "2025-02"): 100, ("Spend", "2025-03"): 85,
    })
    eventually(lambda: chart(dashboard, "Daily Spending"), {
        ("Shopping", 3): 70, ("Uncategorised", 4): 15, ("Food & Drink", 5): 150,
        ("Transport", 5): 20, ("Subscriptions", 10): 10,
    })
    eventually(lambda: chart(dashboard, "Top Merchants by Spend"), {
        ("Food & Drink", "FAIRPRICE"): 150, ("Shopping", "ODD SHOP"): 70, ("Transport", "GRAB"): 20,
        ("Uncategorised", "MYSTERY PLACE"): 15, ("Subscriptions", "YOUTUBE PREMIUM"): 10,
    })
    eventually(lambda: {day[:10]: total for day, total in totals(dashboard, "Running Spend Total").items()}, {
        "2025-01-05": 100, "2025-01-10": 110, "2025-02-05": 180, "2025-03-03": 250, "2025-03-04": 265,
    })


# --- Filters ------------------------------------------------------------------

def test_the_month_filter(dashboard):
    open_log(dashboard)
    deselect(dashboard, "2025-01")

    expect_top_row(dashboard, spent="185.00", income="40.00", net="-145.00", merchants="4")
    eventually(lambda: totals(dashboard, "Spend by Category"), {
        "Food & Drink": 50, "Shopping": 70, "Transport": 20, "Uncategorised": 15,
    })
    eventually(lambda: chart(dashboard, "Income vs Spend by Month"), {
        ("Income", "2025-02"): 40, ("Spend", "2025-02"): 100, ("Spend", "2025-03"): 85,
    })
    eventually(lambda: {date[:7] for date, _, _ in logged(dashboard)}, {"2025-02", "2025-03"})

    deselect(dashboard, "2025-02")
    expect_top_row(dashboard, spent="85.00", income="0.00", net="-85.00", merchants="2")


def test_the_category_filter(dashboard):
    open_log(dashboard)
    deselect(dashboard, "Food & Drink")

    eventually(lambda: totals(dashboard, "Spend by Category"), {
        "Shopping": 70, "Transport": 20, "Uncategorised": 15, "Subscriptions": 10,
    })
    eventually(lambda: set(totals(dashboard, "Top Merchants by Spend")),
               {"ODD SHOP", "GRAB", "MYSTERY PLACE", "YOUTUBE PREMIUM"})
    eventually(lambda: "FAIRPRICE" in {merchant for _, merchant, _ in logged(dashboard)}, False)
    # The totals in the top row are for the months, whatever the category.
    expect(metric(dashboard, "Total Spent")).to_have_text("SGD 495.00")
    expect(metric(dashboard, "Total Income")).to_have_text("SGD 3,040.00")


def test_transfers_are_shown_when_switched_on(dashboard):
    spending = {"Food & Drink": 150, "Shopping": 70, "Transport": 20, "Uncategorised": 15, "Subscriptions": 10}
    eventually(lambda: totals(dashboard, "Spend by Category"), spending)

    switch = dashboard.get_by_text("Include Transfers / PayNow")
    switch.click()
    eventually(lambda: totals(dashboard, "Spend by Category"),
               {**spending, "Cash Withdrawals": 200, "PayNow & FAST": 30})
    switch.click()
    eventually(lambda: totals(dashboard, "Spend by Category"), spending)


def test_income_is_listed_when_switched_on(dashboard):
    income = [("2025-02-08", "JOHN TAN", 40.0), ("2025-01-15", "SALARY CREDIT JAN 2025", 3000.0)]
    open_log(dashboard)
    eventually(lambda: [row for row in logged(dashboard) if row[2] > 0], [])

    dashboard.get_by_text("Include Income & Credits").click()
    eventually(lambda: [row for row in logged(dashboard) if row[2] > 0], income)
    # Income is never counted as spending.
    eventually(lambda: "Income" in totals(dashboard, "Spend by Category"), False)


# --- Transaction log ----------------------------------------------------------

def test_the_log_can_be_searched(dashboard):
    open_log(dashboard)
    box = dashboard.get_by_role("textbox", name="Search by merchant or description")

    # Each search finds something else than the one before, so a stale table shows.
    for text, found in [
        # Only in the merchant's name. The bank writes it as one word.
        ("Youtube Premium", [("2025-01-10", "YOUTUBE PREMIUM", -10.0)]),
        # Only in the description.
        ("jurong", [("2025-02-05", "FAIRPRICE", -50.0), ("2025-01-05", "FAIRPRICE", -100.0)]),
        # As typed: a star is a star and a dot is a dot.
        ("grab*", [("2025-02-05", "GRAB", -20.0)]),
        ("sgp 05.eb", []),
        ("place", [("2025-03-04", "MYSTERY PLACE", -15.0)]),
        ("(", []),
    ]:
        box.fill(text)
        box.press("Enter")
        expect(dashboard.get_by_text(f"{len(found):,} rows shown")).to_be_visible()
        eventually(lambda: logged(dashboard), found)


def test_the_log_is_exported_as_shown(dashboard, tmp_path):
    open_log(dashboard)
    box = dashboard.get_by_role("textbox", name="Search by merchant or description")
    box.fill("fairprice")
    box.press("Enter")
    expect(dashboard.get_by_text("2 rows shown")).to_be_visible()

    with dashboard.expect_download() as download:
        dashboard.get_by_role("button", name="Export to CSV").click()

    assert download.value.suggested_filename.endswith(".csv")
    saved = tmp_path / "export.csv"
    download.value.save_as(saved)
    with open(saved, encoding="utf-8", newline="") as f:
        exported = list(csv.DictReader(f))
    description = "FAIRPRICE XTRA JURONG SI SGP 05{} 5264-7110-0000-0000"
    assert [
        (r["Date"], float(r["Amount (SGD)"]), r["Code"], r["Merchant"], r["Category"], r["Description"])
        for r in exported
    ] == [
        ("2025-02-05", -50.0, "POS", "FAIRPRICE", "Food & Drink", description.format("FEB")),
        ("2025-01-05", -100.0, "POS", "FAIRPRICE", "Food & Drink", description.format("JAN")),
    ]


def test_changing_the_category_of_merchants(dashboard, app_url, db):
    open_log(dashboard)
    eventually(lambda: ("2025-01-05", "FAIRPRICE", -100.0) in logged(dashboard), True)
    merchants = [merchant for _, merchant, _ in logged(dashboard)]

    edit_cell(dashboard, LOG, merchants.index("FAIRPRICE"), "Category", "Shopping")
    edit_cell(dashboard, LOG, merchants.index("YOUTUBE PREMIUM"), "Category", "Entertainment")
    expect(dashboard.get_by_text("re-categorised 2 transaction")).to_be_visible()
    # Nothing is stored until it is saved.
    assert query(db, "SELECT category FROM v_transactions_full WHERE merchant = 'FAIRPRICE'") == [("Food & Drink",)] * 2
    dashboard.get_by_role("button", name="Save Category Updates").click()
    expect(dashboard.get_by_text("Categories successfully updated")).to_be_visible()

    # It covers every transaction of the merchant, and the charts follow.
    after = {"Shopping": 220, "Transport": 20, "Uncategorised": 15, "Entertainment": 10}
    eventually(
        lambda: [r["Category"] for r in grid(dashboard, LOG) if r["Merchant"] == "FAIRPRICE"],
        ["Shopping", "Shopping"],
    )
    eventually(lambda: totals(dashboard, "Spend by Category"), after)
    expect(dashboard.get_by_role("button", name="Save Category Updates")).to_have_count(0)

    # It is still there on the next visit.
    open_dashboard(dashboard, app_url)
    eventually(lambda: totals(dashboard, "Spend by Category"), after)


def test_uncategorised_transactions_are_pointed_out_until_sorted(dashboard):
    notice = dashboard.get_by_test_id("stAlert").filter(has_text="uncategorised transactions")
    expect(notice).to_contain_text("1 uncategorised transactions totalling SGD -15.00")
    eventually(lambda: grid(dashboard, UNCATEGORISED), [{"merchant": "MYSTERY PLACE", "Count": "1", "Total_SGD": "-15"}])

    open_log(dashboard)
    eventually(lambda: logged(dashboard)[0], ("2025-03-04", "MYSTERY PLACE", -15.0))
    edit_cell(dashboard, LOG, 0, "Category", "Entertainment")
    dashboard.get_by_role("button", name="Save Category Updates").click()

    expect(dashboard.get_by_text("All transactions are categorised")).to_be_visible()
    expect(notice).to_have_count(0)


# --- Budgets ------------------------------------------------------------------

def test_a_budget_is_saved_and_compared_with_the_spending(dashboard, app_url):
    spending = {"Food & Drink": 150, "Shopping": 70, "Transport": 20, "Uncategorised": 15, "Subscriptions": 10}
    eventually(lambda: budget_limits(dashboard), dict.fromkeys(spending, 0))
    row = list(budget_limits(dashboard)).index("Food & Drink")

    edit_cell(dashboard, BUDGETS, row, "Monthly Limit (SGD)", "80.5")
    dashboard.get_by_role("button", name="Save Budget Limits").click()
    expect(dashboard.get_by_text("Budgets successfully updated")).to_be_visible()

    def compared():
        return {
            (series, category): amount
            for (series, category), amount in chart(dashboard, "Budget vs Actual Spend").items()
            if category in ("Food & Drink", "Shopping")
        }

    # Three months are shown, so three times the limit.
    eventually(compared, {
        ("Actual Spend", "Food & Drink"): 150, ("Budget Limit", "Food & Drink"): 241.5,
        ("Actual Spend", "Shopping"): 70, ("Budget Limit", "Shopping"): 0,
    })

    # It is still there on the next visit, and follows the months shown.
    open_dashboard(dashboard, app_url)
    eventually(lambda: budget_limits(dashboard)["Food & Drink"], 80.5)
    deselect(dashboard, "2025-02")
    deselect(dashboard, "2025-03")
    eventually(compared, {("Actual Spend", "Food & Drink"): 100, ("Budget Limit", "Food & Drink"): 80.5})


# --- Uploading a statement ----------------------------------------------------

APRIL = statement(
    ("2025-04-01", "GRAB* GPC-000000000000 SI SGP 01APR 5264-7110-0000-0000", "5.00", "", ""),
    ("2025-04-02", "AIA PREMIUM", "1,100.00", "", "AIA"),
    ("2025-04-03", "SALARY CREDIT APR 2025", "", "2,000.00", "IBG"),
)


def test_uploading_a_statement(dashboard):
    upload(dashboard, APRIL)
    expect(dashboard.get_by_text(re.compile(r"\b3 new transactions.*\b0 duplicates"))).to_be_visible()

    # The new month is shown straight away.
    expect(dashboard.get_by_role("button", name="Remove 2025-04")).to_be_visible()
    expect_top_row(dashboard, spent="1,600.00", income="5,040.00", net="3,440.00", merchants="6")
    eventually(lambda: totals(dashboard, "Spend by Category"), {
        "Insurance": 1100, "Food & Drink": 150, "Shopping": 70,
        "Transport": 25, "Uncategorised": 15, "Subscriptions": 10,
    })

    # The same file again adds nothing.
    dashboard.get_by_role("button", name="Process New Transactions").click()
    expect(dashboard.get_by_text(re.compile(r"\b0 new transactions.*\b3 duplicates"))).to_be_visible()
    expect_top_row(dashboard, spent="1,600.00", income="5,040.00", net="3,440.00", merchants="6")


def test_uploading_a_statement_with_unreadable_rows(dashboard):
    upload(dashboard, statement(
        ("05/04/2025", "KOPITIAM", "5.00", "", "POS"),
        ("sometime", "KOPITIAM", "6.00", "", "POS"),
        ("06/04/2025", "KOPITIAM", "7.00", "", "POS"),
        ("07/04/2025", "KOPITIAM", "a lot", "", "POS"),
    ))
    expect(dashboard.get_by_text(re.compile(r"\b2 new transactions"))).to_be_visible()
    expect(dashboard.get_by_text("lines 3 and 5")).to_be_visible()
    expect(metric(dashboard, "Total Spent")).to_have_text("SGD 507.00")


@pytest.mark.parametrize("text, reason", [
    ("Name,Score\nAnn,3\n", "Unsupported"),
    (statement(), "no transactions"),
    (statement(("sometime", "KOPITIAM", "5.00", "", "POS")), "line 2"),
], ids=["not a bank statement", "no transactions", "nothing readable"])
def test_a_file_that_is_no_use_is_rejected_with_the_reason(dashboard, db, text, reason):
    before = query(db, "SELECT * FROM Transactions")
    upload(dashboard, text)
    expect(dashboard.get_by_test_id("stSidebar").get_by_test_id("stAlert")).to_contain_text(reason)
    expect(dashboard.get_by_text("Processed successfully")).to_have_count(0)
    assert query(db, "SELECT * FROM Transactions") == before
    expect(metric(dashboard, "Total Spent")).to_have_text("SGD 495.00")
