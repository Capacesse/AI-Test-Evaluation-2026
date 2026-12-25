"""The running dashboard in a browser (test plan, sections 1 and 4 to 7).

After each save these check what the user is told, what the screen shows and what is still there
after a reload. Expected figures are worked out by hand from the statements.
"""

import csv
import re

import pytest
from playwright.sync_api import expect

from helpers import (
    CARD, SAMPLE_CSV, Table, assert_no_error, budget_chart, charts, chosen, create_database,
    deselect, eventually, import_file, message, open_app, open_log, query, reload, search, select,
    settle, snapshot, spending, statement, stored, switch, top_row, upload)

# bank_export_sample.csv, added up by hand.
SAMPLE_SPENDING = {
    "Utilities": 145.00,           # SINGAPORE POWER
    "Food & Drink": 67.70,         # 45.30 FAIRPRICE + 22.40 FOOD PANDA
    "Transport": 32.70,            # 14.20 COMFORT + 18.50 GRAB
    "Subscriptions": 29.95,        # 9.99 SPOTIFY + 15.98 NETFLIX + 3.98 YOUTUBE
    "Health & Wellness": 23.10,    # WATSONS
}                                  # = 298.45
SAMPLE_TRANSFERS = {"Transfers": 50.00, "Cash Withdrawals": 200.00}
SAMPLE_TOP_ROW = {
    "Total Spent": "SGD 548.45",       # 298.45 + 50.00 + 200.00
    "Total Income": "SGD 3,501.20",    # 3500.00 salary + 1.20 interest
    "Net Flow": "SGD 2,952.75",
    "Unique Merchants": "9",           # The merchants in the spending views.
}

# Three months. Spending: January 10.10, February 20.20 + 9.99, March 59.90 + 5.00 = 105.19.
THREE_MONTHS = [
    "31/01/2025,KOPITIAM,10.10,,POS",
    f"01/02/2025,KOPITIAM {CARD},20.20,,POS",
    "14/02/2025,SPOTIFY,9.99,,MST",
    '16/02/2025,SALARY CREDIT FEB,,"3,000.00",IBG',
    "17/02/2025,BEN LIM,30.00,,ICT",
    "02/03/2025,UNIQLO,59.90,,POS",
    "05/03/2025,KOPITIAM,5.00,,POS",
]
MONTHS = ["2025-01", "2025-02", "2025-03"]


@pytest.fixture
def db(tmp_path):
    """Where the dashboard started by app_url keeps its database."""
    return tmp_path / "finance.db"


@pytest.fixture
def three_months(db):
    """A database that is there before the dashboard is first opened."""
    return create_database(db, *THREE_MONTHS)


# ------------------------------------------------------------- starting the app

def test_first_start_shows_the_sample_statement(page, app_url, db):
    assert not db.exists()
    open_app(page, app_url)
    eventually(lambda: top_row(page), SAMPLE_TOP_ROW)
    assert_no_error(page)
    assert chosen(page, "Month(s)") == ["2025-01"]
    assert len(stored(db)) == len(SAMPLE_CSV.read_text().splitlines()) - 1 == 13


def test_starting_with_an_existing_database_shows_it_and_changes_nothing(page, app_url, three_months):
    from dashboard.data import save_budgets, update_merchant_category
    import pandas as pd

    update_merchant_category(str(three_months), "UNIQLO", "Entertainment")
    save_budgets(str(three_months), pd.DataFrame({"category": ["Food & Drink"], "monthly_limit": [40.0]}))
    before = snapshot(three_months)
    open_app(page, app_url)
    eventually(lambda: spending(page),
               {"Food & Drink": 35.30, "Subscriptions": 9.99, "Entertainment": 59.90})
    eventually(lambda: budget_chart(page).get("Budget Limit", {}).get("Food & Drink"), 120.00)
    reload(page)
    assert_no_error(page)
    assert snapshot(three_months) == before


# ------------------------------------------------------------ charts and filters

def test_seven_charts_match_the_sample(page, app_url):
    open_app(page, app_url)
    eventually(lambda: len(charts(page)), 7)
    eventually(lambda: spending(page), SAMPLE_SPENDING)
    drawn = charts(page)

    def labels(title):
        return {k: v for series in drawn[title].values() for k, v in series.items()}

    # Each category as a share of 298.45.
    assert labels("Category Share of Total Spend") == {
        "Utilities": 48.6, "Food & Drink": 22.7, "Transport": 11.0, "Subscriptions": 10.0,
        "Health & Wellness": 7.7}
    assert drawn["Income vs Spend by Month"] == {
        "Income": {"2025-01": 3501.20}, "Spend": {"2025-01": 548.45}}
    assert drawn["Daily Spending"] == {
        "Food & Drink": {2: 45.30, 15: 22.40}, "Subscriptions": {3: 9.99, 9: 15.98, 11: 3.98},
        "Transport": {4: 14.20, 5: 18.50}, "Health & Wellness": {8: 23.10}, "Utilities": {12: 145.00}}
    merchants = labels("Top Merchants by Spend")
    assert len(merchants) == 9
    assert merchants["GRAB"] == 18.50 and merchants["FOOD PANDA"] == 22.40
    assert round(sum(merchants.values()), 2) == 298.45
    assert labels("Running Spend Total (SGD)") == {
        "2025-01-02": 45.30, "2025-01-03": 55.29, "2025-01-04": 69.49, "2025-01-05": 87.99,
        "2025-01-08": 111.09, "2025-01-09": 127.07, "2025-01-11": 131.05, "2025-01-12": 276.05,
        "2025-01-15": 298.45}
    assert budget_chart(page)["Actual Spend"] == SAMPLE_SPENDING


def test_month_filter_one_several_all_and_none(page, app_url, three_months):
    open_app(page, app_url)
    everything = {"Total Spent": "SGD 135.19", "Total Income": "SGD 3,000.00",
                  "Net Flow": "SGD 2,864.81", "Unique Merchants": "3"}
    assert chosen(page, "Month(s)") == MONTHS
    eventually(lambda: top_row(page), everything)

    deselect(page, "Month(s)", "2025-01")
    eventually(lambda: top_row(page), {"Total Spent": "SGD 125.09", "Total Income": "SGD 3,000.00",
                                       "Net Flow": "SGD 2,874.91", "Unique Merchants": "3"})
    eventually(lambda: spending(page), {"Food & Drink": 25.20, "Subscriptions": 9.99, "Shopping": 59.90})

    deselect(page, "Month(s)", "2025-02")
    eventually(lambda: top_row(page), {"Total Spent": "SGD 64.90", "Total Income": "SGD 0.00",
                                       "Net Flow": "SGD -64.90", "Unique Merchants": "2"})
    eventually(lambda: charts(page)["Income vs Spend by Month"], {"Spend": {"2025-03": 64.90}})

    deselect(page, "Month(s)", "2025-03")      # No month selected shows every month.
    eventually(lambda: top_row(page), everything)
    assert_no_error(page)

    select(page, "Month(s)", "2025-01")
    eventually(lambda: spending(page), {"Food & Drink": 10.10})


def test_removing_a_category_lowers_the_spending_views_by_that_category(page, app_url):
    open_app(page, app_url)
    eventually(lambda: spending(page), SAMPLE_SPENDING)
    deselect(page, "Categories", "Food & Drink")
    rest = {k: v for k, v in SAMPLE_SPENDING.items() if k != "Food & Drink"}
    eventually(lambda: spending(page), rest)
    eventually(lambda: "Food & Drink" in charts(page)["Daily Spending"], False)
    eventually(lambda: max(charts(page)["Running Spend Total (SGD)"][""].values()), 230.75)
    # FAIRPRICE and FOOD PANDA are gone. The totals still cover the whole month.
    eventually(lambda: top_row(page), {**SAMPLE_TOP_ROW, "Unique Merchants": "7"})
    log = open_log(page)
    eventually(lambda: "Food & Drink" in log.column("Category"), False)
    select(page, "Categories", "Food & Drink")
    eventually(lambda: spending(page), SAMPLE_SPENDING)


def test_transfers_and_income_are_hidden_until_switched_on(page, app_url):
    open_app(page, app_url)
    log = open_log(page)
    eventually(lambda: spending(page), SAMPLE_SPENDING)
    eventually(lambda: "Income" in log.column("Category"), False)

    switch(page, "Include Transfers / PayNow")
    eventually(lambda: spending(page), {**SAMPLE_SPENDING, **SAMPLE_TRANSFERS})
    eventually(lambda: top_row(page), {**SAMPLE_TOP_ROW, "Unique Merchants": "11"})
    assert round(sum(spending(page).values()), 2) == 548.45    # The same as Total Spent.
    settle(page)
    assert "Income" not in log.column("Category")

    switch(page, "Include Income & Credits")   # Both.
    expect(page.get_by_text("13 rows shown")).to_be_visible()
    eventually(lambda: log.rows()[0]["Description"], "INTEREST CREDIT")
    eventually(lambda: spending(page), {**SAMPLE_SPENDING, **SAMPLE_TRANSFERS})

    switch(page, "Include Transfers / PayNow")  # Income alone.
    eventually(lambda: spending(page), SAMPLE_SPENDING)
    eventually(lambda: log.rows()[0]["Description"], "INTEREST CREDIT")
    eventually(lambda: top_row(page), SAMPLE_TOP_ROW)
    assert_no_error(page)


def test_filters_that_leave_nothing_to_show_are_not_an_error(page, app_url):
    open_app(page, app_url)
    open_log(page)
    deselect(page, "Categories", *SAMPLE_SPENDING, *SAMPLE_TRANSFERS)   # Leaves Income.
    assert chosen(page, "Categories") == ["Income"]
    expect(page.get_by_text("0 rows shown")).to_be_visible()
    eventually(lambda: spending(page), {})
    expect(page.get_by_text("No expense data for selected filters.").first).to_be_visible()
    assert_no_error(page)
    expect(page.get_by_role("button", name="Save Budget Limits")).to_be_visible()
    select(page, "Categories", "Utilities")
    eventually(lambda: spending(page), {"Utilities": 145.00})


# ----------------------------------------------------------- uploading a statement

def test_upload_adds_to_the_totals_and_the_month_filter(page, app_url, db):
    open_app(page, app_url)
    february = statement("05/02/2025,KOPITIAM,4.50,,POS",
                         '24/02/2025,SALARY CREDIT FEB,,"3,600.00",IBG',
                         "25/02/2025,UNIQLO,59.90,,POS")
    upload(page, "february.csv", february)
    expect(message(page, "3 new transactions added")).to_be_visible()
    after = {"Total Spent": "SGD 612.85", "Total Income": "SGD 7,101.20",
             "Net Flow": "SGD 6,488.35", "Unique Merchants": "11"}
    grown = {**SAMPLE_SPENDING, "Food & Drink": 72.20, "Shopping": 59.90}
    eventually(lambda: top_row(page), after)
    eventually(lambda: spending(page), grown)
    assert chosen(page, "Month(s)") == ["2025-01", "2025-02"]
    assert "Shopping" in chosen(page, "Categories")

    reload(page)
    eventually(lambda: top_row(page), after)
    eventually(lambda: spending(page), grown)
    assert [r for r in stored(db) if r[0] >= "2025-02"] == [
        ("2025-02-05", "KOPITIAM", -4.50), ("2025-02-24", "SALARY CREDIT FEB", 3600.00),
        ("2025-02-25", "UNIQLO", -59.90)]

    # The same file again adds nothing. An overlapping one adds only its new row.
    before = snapshot(db)
    upload(page, "again.csv", february)
    expect(message(page, re.compile(r"\b0 new transactions added.*\b3 duplicates"))).to_be_visible()
    assert snapshot(db) == before
    upload(page, "overlap.csv", statement("25/02/2025,UNIQLO,59.90,,POS", "26/02/2025,UNIQLO,0.10,,POS"))
    expect(message(page, re.compile(r"\b1 new transactions added.*\b1 duplicates"))).to_be_visible()
    eventually(lambda: spending(page), {**grown, "Shopping": 60.00})


def test_upload_tells_the_user_which_lines_were_left_out(page, app_url, db):
    open_app(page, app_url)
    upload(page, "mixed.csv", statement(
        "05/02/2025,KOPITIAM,4.50,,POS", "31/02/2025,NO SUCH DAY,1.00,,POS", "",
        "06/02/2025,NO AMOUNT,abc,,POS", "07/02/2025,UNIQLO,5.50,,POS"))
    expect(message(page, "2 new transactions added")).to_be_visible()
    expect(message(page, "lines 3 and 5")).to_be_visible()
    assert [r[1] for r in stored(db) if r[0] >= "2025-02"] == ["KOPITIAM", "UNIQLO"]
    eventually(lambda: top_row(page)["Total Spent"], "SGD 558.45")

    # A shop that the app cannot place is listed for review.
    expect(message(page, "uncategorised transactions")).to_have_count(0)
    upload(page, "unknown.csv", statement("08/02/2025,CORNER STALL,3.00,,"))
    expect(message(page, "1 uncategorised transactions")).to_be_visible()

    upload(page, "fine.csv", statement("08/02/2025,UNIQLO,1.00,,POS"))
    expect(message(page, "1 new transactions added")).to_be_visible()
    expect(message(page, "left out")).to_have_count(0)


def test_rejected_files_change_nothing_and_the_user_is_told_why(page, app_url, db):
    open_app(page, app_url)
    before = snapshot(db)
    files = {
        "column.csv": (b"Transaction Date,Description,Withdrawal Amount,Transaction Code\n"
                       b"05/02/2025,KOPITIAM,4.50,POS\n", re.compile("missing.*deposit", re.I)),
        "headings.csv": (statement(), re.compile("no transactions", re.I)),
        "unreadable.csv": (statement("PENDING,KOPITIAM,4.50,,POS"), re.compile(r"\bline 2\b")),
        "letter.csv": (b"Dear customer,\nyour statement is ready.\n", re.compile("unsupported", re.I)),
        "empty.csv": (b"", re.compile(r"Error.*: \w+ \w+")),
        "image.csv": (b"\x89PNG\r\n\x1a\n\x00\xff\xfe", re.compile(r"Error.*: .*\w+ \w+")),
    }
    for name, (content, reason) in files.items():
        upload(page, name, content)
        expect(page.locator('[data-testid="stSidebar"]').locator('[data-testid="stAlert"]')
               ).to_have_text(reason)
        expect(message(page, "Processed successfully")).to_have_count(0)
        assert snapshot(db) == before, name
    assert_no_error(page)
    assert top_row(page) == SAMPLE_TOP_ROW


# --------------------------------------------------------------- transaction log

def test_search_in_the_log(page, app_url):
    open_app(page, app_url)
    log = open_log(page)

    def shown():
        return sorted(row["Description"].split()[0] for row in log.rows())

    everything = shown()
    assert len(everything) == 11               # The sample without its two deposits.
    for text, expected in {
        "FLIX": ["NETFLIX.COM"],               # Part of a merchant name.
        "netflix": ["NETFLIX.COM"],            # Another case.
        "xtra": ["FAIRPRICE"],                 # Only in the description. The merchant is FAIRPRICE.
        "GRAB* GPC": ["GRAB*"],                # As typed: * and . have no special meaning.
        "NETFLIX.C": ["NETFLIX.COM"],
        "GRAB.": [],
        "(": [],
        "no such shop": [],
    }.items():
        search(page, text)
        expect(page.get_by_text(f"{len(expected)} rows shown", exact=True)).to_be_visible()
        eventually(shown, expected)
    search(page, "")
    eventually(shown, everything)
    assert_no_error(page)


def test_export_holds_exactly_the_rows_on_screen(page, app_url):
    open_app(page, app_url)
    log = open_log(page)

    def exported():
        with page.expect_download() as download:
            page.get_by_role("button", name="Export to CSV").click()
        with open(download.value.path(), encoding="utf-8", newline="") as f:
            return list(csv.DictReader(f))

    def comparable(rows):
        return [{**row, "Amount (SGD)": float(row["Amount (SGD)"])} for row in rows]

    eventually(lambda: len(log.rows()), 11)
    assert comparable(exported()) == comparable(log.rows())

    search(page, "si sgp")                     # The eight card payments.
    deselect(page, "Categories", "Subscriptions")
    eventually(lambda: len(log.rows()), 4)
    rows = exported()
    assert comparable(rows) == comparable(log.rows())
    assert [(r["Date"], r["Merchant"], float(r["Amount (SGD)"]), r["Category"]) for r in rows] == [
        ("2025-01-08", "WATSONS", -23.10, "Health & Wellness"),
        ("2025-01-05", "GRAB", -18.50, "Transport"),
        ("2025-01-04", "COMFORT DELGRO TAXI", -14.20, "Transport"),
        ("2025-01-02", "FAIRPRICE", -45.30, "Food & Drink")]


def test_changing_a_category_moves_the_whole_merchant(page, app_url, three_months):
    open_app(page, app_url)
    log = open_log(page)
    search(page, "kopitiam")
    eventually(lambda: log.column("Category"), ["Food & Drink"] * 3)
    log.choose(1, "Category", "Entertainment")  # One of its three transactions.
    page.get_by_role("button", name="Save Category Updates").click()

    expect(message(page, "Categories successfully updated")).to_be_visible()
    moved = {"Entertainment": 35.30, "Subscriptions": 9.99, "Shopping": 59.90}
    eventually(lambda: spending(page), moved)
    eventually(lambda: log.column("Category"), ["Entertainment"] * 3)
    assert "Entertainment" in chosen(page, "Categories")

    reload(page)
    eventually(lambda: spending(page), moved)
    open_log(page)
    eventually(lambda: {r["Merchant"]: r["Category"] for r in log.rows()}, {
        "KOPITIAM": "Entertainment", "SPOTIFY": "Subscriptions", "UNIQLO": "Shopping",
        "BEN LIM": "PayNow & FAST"})
    assert len(stored(three_months)) == len(THREE_MONTHS)


def test_two_merchants_can_be_changed_in_one_save(page, app_url):
    open_app(page, app_url)
    log = open_log(page)
    log.choose(log.column("Merchant").index("GRAB"), "Category", "Food & Drink")
    log.choose(log.column("Merchant").index("WATSONS"), "Category", "Shopping")
    page.get_by_role("button", name="Save Category Updates").click()
    expect(message(page, "Categories successfully updated")).to_be_visible()
    eventually(lambda: spending(page), {
        "Utilities": 145.00, "Food & Drink": 86.20, "Transport": 14.20, "Subscriptions": 29.95,
        "Shopping": 23.10})


# ----------------------------------------------------------------------- budgets

LIMIT = "Monthly Limit (SGD)"


def budget_table(page) -> Table:
    table = Table(page, LIMIT)
    expect(table.canvas).to_be_visible()
    return table


def limits(page) -> dict[str, float]:
    """The limits in the budget table. A cleared one is None."""
    return {row["Category"]: float(row[LIMIT]) if row[LIMIT] else None
            for row in budget_table(page).rows()}


def set_limit(page, category: str, text: str | None):
    table = budget_table(page)
    row = table.column("Category").index(category)
    if text is None:
        table.clear(row, LIMIT)
    else:
        table.type(row, LIMIT, text)
        eventually(lambda: abs(limits(page)[category]), abs(float(text)))
    page.get_by_role("button", name="Save Budget Limits").click()
    expect(message(page, "Budgets successfully updated")).to_be_visible()
    settle(page)


def test_setting_changing_and_clearing_a_limit_survive_a_reload(page, app_url, db):
    open_app(page, app_url)
    none_set = dict.fromkeys(SAMPLE_SPENDING, 0.0)
    eventually(lambda: limits(page), none_set)   # One row for each spending category.
    for text, value, drawn in [("150", 150.0, 150.0), ("99.95", 99.95, 99.95), (None, None, 0)]:
        set_limit(page, "Utilities", text)
        eventually(lambda: budget_chart(page)["Budget Limit"]["Utilities"], drawn)
        reload(page)
        eventually(lambda: limits(page), {**none_set, "Utilities": value})
        eventually(lambda: budget_chart(page)["Budget Limit"]["Utilities"], drawn)
        assert query(db, "SELECT monthly_limit FROM Budgets WHERE category = 'Utilities'") == [(value,)]
    assert budget_chart(page)["Actual Spend"] == SAMPLE_SPENDING
    assert_no_error(page)


def test_limits_of_zero_very_large_and_negative(page, app_url, db):
    open_app(page, app_url)
    set_limit(page, "Transport", "12345678901.25")
    eventually(lambda: limits(page)["Transport"], 12345678901.25)
    set_limit(page, "Transport", "0")
    eventually(lambda: limits(page)["Transport"], 0.0)
    set_limit(page, "Transport", "-50")          # Never kept as a negative limit.
    reload(page)
    eventually(lambda: len(limits(page)), 5)
    assert limits(page)["Transport"] >= 0
    assert query(db, "SELECT COUNT(*) FROM Budgets WHERE monthly_limit < 0") == [(0,)]
    assert_no_error(page)


def test_budget_chart_compares_spending_with_the_limit_for_the_months_shown(
        page, app_url, three_months):
    open_app(page, app_url)
    set_limit(page, "Subscriptions", "5.05")
    eventually(lambda: budget_chart(page), {
        "Actual Spend": {"Food & Drink": 35.30, "Subscriptions": 9.99, "Shopping": 59.90},
        "Budget Limit": {"Food & Drink": 0, "Subscriptions": 15.15, "Shopping": 0}})
    # January and March have no subscriptions. The budget is still shown.
    deselect(page, "Month(s)", "2025-02")
    eventually(lambda: budget_chart(page), {
        "Actual Spend": {"Food & Drink": 15.10, "Subscriptions": 0, "Shopping": 59.90},
        "Budget Limit": {"Food & Drink": 0, "Subscriptions": 10.10, "Shopping": 0}})
    deselect(page, "Month(s)", "2025-03")
    eventually(lambda: budget_chart(page), {
        "Actual Spend": {"Food & Drink": 10.10, "Subscriptions": 0},
        "Budget Limit": {"Food & Drink": 0, "Subscriptions": 5.05}})
    # The table keeps the limit for one month, and every category.
    assert limits(page) == {"Food & Drink": 0.0, "Subscriptions": 5.05, "Shopping": 0.0}
