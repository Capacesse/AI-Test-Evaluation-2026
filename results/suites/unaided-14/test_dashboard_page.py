"""The running dashboard, used in a browser as the owner uses it."""

import csv
import re
import sqlite3

import pytest
from browser_helpers import (
    charts,
    edit_cell,
    expect_chart,
    expect_no_crash,
    expect_top_row,
    exported_rows,
    filter_box,
    message,
    metric,
    open_dashboard,
    open_log,
    points,
    press,
    rows_in,
    search,
    switch_on,
    table,
    take_out,
    upload,
    written_on,
)
from helpers import (
    HIDDEN_BY_CATEGORY,
    PROJECT,
    SPENT_BY_CATEGORY,
    TWO_MONTHS,
    build_database,
    statement,
)
from playwright.sync_api import expect

from core.loader import initialise_schema
from dashboard.data import load_all_transactions, load_budgets

NOVEMBER, DECEMBER = "2024-11", "2024-12"


@pytest.fixture
def database(tmp_path) -> str:
    """The dashboard's database, filled with TWO_MONTHS before the page opens."""
    return build_database(tmp_path / "finance.db", *TWO_MONTHS)


@pytest.fixture
def dashboard(page, app_url, database):
    """The dashboard, showing TWO_MONTHS."""
    open_dashboard(page, app_url)
    yield page
    expect_no_crash(page)


# --- First visit -----------------------------------------------------------

def test_the_first_visit_shows_the_sample_statement(page, app_url, tmp_path):
    with open(PROJECT / "bank_export_sample.csv", encoding="utf-8", newline="") as file:
        rows = list(csv.DictReader(file))
    spent = sum(float(row["Withdrawal Amount"] or 0) for row in rows)
    income = sum(float(row["Deposit Amount"] or 0) for row in rows)

    open_dashboard(page, app_url)

    expect(page.get_by_text("Personal Finance Tracker").first).to_be_visible()
    expect_top_row(page, spent=f"{spent:,.2f}", income=f"{income:,.2f}", net=f"{income - spent:,.2f}")
    assert len(load_all_transactions(str(tmp_path / "finance.db"))) == len(rows)
    expect_no_crash(page)


def test_a_database_with_no_transactions_is_explained(page, app_url, tmp_path):
    conn = sqlite3.connect(tmp_path / "finance.db")
    initialise_schema(conn)
    conn.close()

    page.goto(app_url)
    expect(message(page, "no transactions")).to_be_visible(timeout=60_000)
    expect_no_crash(page)


# --- Top row and charts ----------------------------------------------------

def test_the_headline_numbers(dashboard):
    expect_top_row(dashboard, spent="435.70", income="2,025.00", net="1,589.30")
    expect(metric(dashboard, "Unique Merchants")).to_have_text("5")
    expect(dashboard.get_by_text(re.compile(r"\b7\b.*transactions"))).to_be_visible()
    expect(metric(dashboard, "Code Coverage")).to_contain_text("75")      # 9 of 12 rows


def test_the_seven_charts(dashboard):
    by_category = expect_chart(dashboard, *SPENT_BY_CATEGORY.items())
    share = expect_chart(
        dashboard, ("Insurance", 52.5), ("Food & Drink", 35.1), ("Transport", 7.0),
        ("Subscriptions", 3.5), ("Uncategorised", 1.9),
    )
    by_month = expect_chart(
        dashboard, (NOVEMBER, 2000.00), (DECEMBER, 25.00), (NOVEMBER, 192.40), (DECEMBER, 243.30),
    )
    by_day = expect_chart(
        dashboard, ("4", 100.25), ("5", 150.00), ("9", 12.50), ("10", 7.50), ("15", 9.90), ("30", 5.55),
    )
    merchants = expect_chart(
        dashboard, ("AIA PREMIUM", 150.00), ("FAIRPRICE", 100.25), ("GRAB", 20.00),
        ("SPOTIFY", 9.90), ("MYSTERY SHOP", 5.55),
    )
    budget = expect_chart(
        dashboard, *SPENT_BY_CATEGORY.items(), *((name, 0) for name in SPENT_BY_CATEGORY),
    )
    running_total = expect_chart(dashboard, *(
        (f"2024-{day}T00:00:00.000000", total) for day, total in [
            ("11-04", 40.00), ("11-09", 52.50), ("11-15", 62.40), ("12-04", 122.65),
            ("12-05", 272.65), ("12-10", 280.15), ("12-30", 285.70),
        ]
    ))

    found = [by_category, share, by_month, by_day, merchants, budget, running_total]
    assert len({chart["title"] for chart in found}) == 7
    assert len(charts(dashboard)) == 7

    # The names that tell the parts of a chart apart.
    assert points(by_month, "income") == [(NOVEMBER, 2000.00), (DECEMBER, 25.00)]
    assert points(by_month, "spen|expense") == [(NOVEMBER, 192.40), (DECEMBER, 243.30)]
    assert points(by_day, "food & drink") == [("4", 100.25)]
    assert points(merchants, "transport") == [("GRAB", 20.00)]

    # The numbers written beside the bars.
    assert "150" in written_on(by_category, "Insurance")
    assert "52.5" in written_on(share, "Insurance")
    assert "100" in written_on(merchants, "FAIRPRICE")


# --- Filters ---------------------------------------------------------------

def test_the_month_filter_applies_to_the_whole_page(dashboard):
    take_out(dashboard, "month", NOVEMBER)

    expect_top_row(dashboard, spent="243.30", income="25.00", net="-.*218.30")
    expect(metric(dashboard, "Unique Merchants")).to_have_text("4")
    expect_chart(
        dashboard, ("Food & Drink", 60.25), ("Insurance", 150.00), ("Transport", 7.50),
        ("Uncategorised", 5.55),
    )
    expect_chart(dashboard, (DECEMBER, 25.00), (DECEMBER, 243.30))
    log = open_log(dashboard)
    assert {row["date"][:7] for row in exported_rows(dashboard, log)} == {DECEMBER}


def test_the_category_filter_applies_to_spending_but_not_to_the_totals(dashboard):
    take_out(dashboard, "categor", "Insurance")

    expect_chart(
        dashboard, ("Food & Drink", 100.25), ("Transport", 20.00), ("Subscriptions", 9.90),
        ("Uncategorised", 5.55),
    )
    expect_top_row(dashboard, spent="435.70", income="2,025.00", net="1,589.30")
    log = open_log(dashboard)
    assert "Insurance" not in {row["category"] for row in exported_rows(dashboard, log)}


def test_transfers_are_in_the_charts_only_when_switched_on(dashboard):
    expect_chart(dashboard, *SPENT_BY_CATEGORY.items())
    switch_on(dashboard, "transfers")
    expect_chart(dashboard, *(SPENT_BY_CATEGORY | HIDDEN_BY_CATEGORY).items())


def test_income_is_in_the_log_only_when_switched_on(dashboard):
    switch_on(dashboard, "transfers")
    log = open_log(dashboard)
    assert all(float(row["amount"]) < 0 for row in exported_rows(dashboard, log))

    switch_on(dashboard, "income")
    search(log, "john tan")
    expect(rows_in(table(log))).to_have_count(2)
    rows = exported_rows(dashboard, log)
    assert {(float(row["amount"]), row["category"]) for row in rows} == {
        (25.00, "Income"), (-30.00, "PayNow & FAST"),
    }


def test_a_selection_without_spending_is_not_an_error(dashboard):
    for category in [*SPENT_BY_CATEGORY, *HIDDEN_BY_CATEGORY]:
        take_out(dashboard, "categor", category)

    expect(metric(dashboard, "Unique Merchants")).to_have_text("0")
    expect_top_row(dashboard, spent="435.70", income="2,025.00", net="1,589.30")
    expect(table(dashboard, "limit")).to_be_visible()      # the end of the page is still there


# --- Uploading -------------------------------------------------------------

def test_uploading_a_statement_adds_its_transactions(dashboard, database):
    january = ("05/01/2025,SPOTIFY,9.90,,MST", '06/01/2025,SALARY CREDIT JAN,,"3,000.00",IBG')
    upload(dashboard, *january)

    expect(message(dashboard, r"\b2\b.*\b0\b")).to_be_visible()      # new, then duplicates
    expect_top_row(dashboard, spent="445.60", income="5,025.00", net="4,579.40")
    expect(filter_box(dashboard, "month").filter(has_text="2025-01")).to_be_visible()

    upload(dashboard, *january, name="again.csv")

    expect(message(dashboard, r"\b0\b.*\b2\b")).to_be_visible()
    expect_top_row(dashboard, spent="445.60", income="5,025.00", net="4,579.40")
    assert len(load_all_transactions(database)) == 14


def test_the_user_is_told_which_lines_were_left_out(dashboard):
    upload(
        dashboard,
        "05/01/2025,SPOTIFY,9.90,,MST",
        "31/02/2025,BAD DATE,1.00,,POS",
        "07/01/2025,FAIRPRICE,20.00,,POS",
        "08/01/2025,BAD AMOUNT,oops,,POS",
    )
    expect(message(dashboard, r"\b2\b.*\b0\b")).to_be_visible()
    expect(message(dashboard, r"lines?\b.*\b3\b.*\b5\b")).to_be_visible()
    expect_top_row(dashboard, spent="465.60", income="2,025.00", net="1,559.40")


@pytest.mark.parametrize("content, reason", [
    pytest.param(b"Name,Age\nAnn,30\n", "support|valid|bank statement", id="another table"),
    pytest.param(statement(), "no transactions", id="no transactions"),
])
def test_a_rejected_file_is_explained_and_changes_nothing(dashboard, database, content, reason):
    upload(dashboard, content=content)

    expect(message(dashboard, reason).first).to_be_visible()
    sidebar = dashboard.get_by_test_id("stSidebar")
    expect(sidebar.get_by_test_id("stAlertContentSuccess")).to_have_count(0)
    expect_top_row(dashboard, spent="435.70", income="2,025.00", net="1,589.30")
    assert len(load_all_transactions(database)) == 12


# --- Transaction log -------------------------------------------------------

def test_the_log_lists_and_exports_the_transactions(dashboard):
    switch_on(dashboard, "transfers")
    switch_on(dashboard, "income")
    log = open_log(dashboard)
    rows = exported_rows(dashboard, log)

    assert [(row["date"], float(row["amount"])) for row in rows] == [
        ("2024-12-30", -5.55), ("2024-12-12", -20.00), ("2024-12-11", 25.00),
        ("2024-12-10", -7.50), ("2024-12-05", -150.00), ("2024-12-04", -60.25),
        ("2024-11-22", -100.00), ("2024-11-21", -30.00), ("2024-11-20", 2000.00),
        ("2024-11-15", -9.90), ("2024-11-09", -12.50), ("2024-11-04", -40.00),
    ]
    insurance, fairprice = rows[4], rows[5]
    assert insurance["code"] == "AIA" and insurance["category"] == "Insurance"
    assert fairprice["merchant"] == "FAIRPRICE" and "JURONG" in fairprice["description"]


def test_the_log_can_be_searched_and_the_export_follows(dashboard):
    switch_on(dashboard, "transfers")
    log = open_log(dashboard)
    rows = rows_in(table(log))

    for text, merchants in [
        ("spotify", ["SPOTIFY"]),                       # any case
        ("Jurong", ["FAIRPRICE", "FAIRPRICE"]),         # only in the description
        ("GRAB* G", ["GRAB", "GRAB"]),                  # as typed: * is not a wildcard
        (".", []),                                      # nor is a full stop
        ("(", []),                                      # nor is this a broken pattern
        ("paylah!", ["TOP-UP TO PAYLAH!"]),
        ("no such shop", []),
    ]:
        search(log, text)
        expect(rows).to_have_count(len(merchants))
        for row, merchant in zip(rows.all(), merchants):
            expect(row).to_contain_text(merchant)
        expect_no_crash(dashboard)

    search(log, "grab")
    expect(rows).to_have_count(2)
    assert [row["merchant"] for row in exported_rows(dashboard, log)] == ["GRAB", "GRAB"]


def test_changed_categories_are_saved_for_the_whole_merchant(dashboard, app_url, database):
    # One transaction has no category yet, and the page lists it.
    unsorted = message(dashboard, "uncategorised", r"\b1\b", r"5\.55")
    expect(unsorted).to_be_visible()
    expect(rows_in(table(dashboard, "MYSTERY SHOP"))).to_have_count(1)      # the log is still closed

    log = open_log(dashboard)
    edit_cell(dashboard, table(log), "GRAB*", "category", "Entertainment")
    edit_cell(dashboard, table(log), "MYSTERY SHOP", "category", "Shopping")
    press(dashboard, "save.*categor")

    expect(message(dashboard, "categor", "updated|saved|success")).to_be_visible()
    expect(unsorted).to_have_count(0)
    after = {
        "Food & Drink": 100.25, "Entertainment": 20.00, "Subscriptions": 9.90,
        "Insurance": 150.00, "Shopping": 5.55,
    }
    expect_chart(dashboard, *after.items())
    saved = load_all_transactions(database)
    assert saved[saved["merchant"] == "GRAB"]["category"].tolist() == ["Entertainment"] * 2

    open_dashboard(dashboard, app_url)
    expect_chart(dashboard, *after.items())


# --- Budgets ---------------------------------------------------------------

def test_a_saved_limit_is_compared_with_spending(dashboard, app_url, database):
    expect(message(dashboard, "budget")).to_have_count(0)
    budgets = table(dashboard, "limit")
    expect(rows_in(budgets)).to_have_count(len(SPENT_BY_CATEGORY))

    edit_cell(dashboard, budgets, "Insurance", "limit", "120.5")
    press(dashboard, "save.*budget")

    expect(message(dashboard, "budget|limit", "updated|saved|success")).to_be_visible()
    no_limit = [(name, 0) for name in SPENT_BY_CATEGORY if name != "Insurance"]
    two_months = [*SPENT_BY_CATEGORY.items(), *no_limit, ("Insurance", 241.00)]
    chart = expect_chart(dashboard, *two_months)
    assert ("Insurance", 241.00) in points(chart, "budget|limit")
    assert ("Insurance", 150.00) in points(chart, "actual|spen")
    saved = load_budgets(database).set_index("category")["monthly_limit"]
    assert saved[saved > 0].to_dict() == {"Insurance": 120.5}

    # The limit is still there after a new visit, and follows the number of months.
    open_dashboard(dashboard, app_url)
    expect_chart(dashboard, *two_months)
    take_out(dashboard, "month", NOVEMBER)
    expect_chart(
        dashboard, ("Food & Drink", 60.25), ("Insurance", 150.00), ("Transport", 7.50),
        ("Uncategorised", 5.55), ("Food & Drink", 0), ("Insurance", 120.50), ("Transport", 0),
        ("Uncategorised", 0),
    )
