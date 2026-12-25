"""
Test plan 1 and 4 to 7: the running dashboard, used in a browser.

`sample` is a first start, so it shows bank_export_sample.csv. `quarter` shows
the THREE_MONTHS transactions in helpers.py, whose totals are worked out there.
After every save these tests check the message, the screen, and a reload.

Starting the app takes seconds, so the `quarter` tests share one running app.
They must not add transactions or save categories. Those that do use `own_quarter`.
"""

import re
import sqlite3
from contextlib import closing

import pytest
from playwright.sync_api import expect, sync_playwright

from helpers import (
    HEADING, SAMPLE_CSV, THREE_MONTHS, Dashboard, everything_in, import_statement, new_database, query,
    running_app, statement, stored,
)

# Worked out by hand from bank_export_sample.csv:
#   spent    45.30 + 9.99 + 14.20 + 18.50 + 50.00 + 23.10 + 15.98 + 200.00 + 3.98 + 145.00 + 22.40
#   income   3500.00 + 1.20
#   shops    11 withdrawals, less PayLah and the cash machine, which are hidden
SAMPLE_TOP_ROW = (548.45, 3501.20, 2952.75, 9)
SAMPLE_SPENDING = {
    "Food & Drink": 67.70, "Subscriptions": 29.95, "Transport": 32.70, "Health & Wellness": 23.10, "Utilities": 145.00,
}

QUARTER_TOP_ROW = (347.73, 6015.00, 5667.27, 4)
QUARTER_SPENDING = {"Transport": 32.25, "Food & Drink": 74.60, "Shopping": 59.90, "Subscriptions": 15.98}
QUARTER_HIDDEN = {"Cash Withdrawals": 100.00, "PayNow & FAST": 40.00, "Transfers": 25.00}
QUARTER_LOG = [
    "GRAB", "GRAB", "FAIRPRICE", "FAIRPRICE", "UNIQLO ORCHARD", "NETFLIX.COM",
    "ATM CASH WITHDRAWAL", "JOHN TAN", "TOP-UP TO PAYLAH! : 91234567",
]
QUARTER_INCOME = ["SALARY CREDIT JAN 2025", "SALARY CREDIT FEB 2025", "JOHN TAN"]

BY_CATEGORY = "Spend by Category"


@pytest.fixture
def browser():
    """A browser for each test, so that if one crashes the other tests still run."""
    with sync_playwright() as p:
        b = p.chromium.launch()
        yield b
        b.close()


@pytest.fixture
def db(tmp_path):
    """Where the dashboard at app_url keeps its data."""
    return tmp_path / "finance.db"


@pytest.fixture
def sample(page, app_url):
    return Dashboard(page, app_url).open()


@pytest.fixture
def own_quarter(page, app_url, db):
    new_database(db)
    import_statement(db, statement(*THREE_MONTHS))
    return Dashboard(page, app_url).open()


@pytest.fixture(scope="module")
def shared_app(tmp_path_factory):
    folder = tmp_path_factory.mktemp("shared")
    new_database(folder / "finance.db")
    import_statement(folder / "finance.db", statement(*THREE_MONTHS))
    with running_app(folder / "finance.db", folder / "server.log") as url:
        yield url, folder / "finance.db"


@pytest.fixture
def shared_db(shared_app):
    """The shared database, with no limits set by an earlier test."""
    with closing(sqlite3.connect(shared_app[1])) as conn:
        conn.execute("DELETE FROM Budgets")
        conn.commit()
    return shared_app[1]


@pytest.fixture
def quarter(page, shared_app, shared_db):
    return Dashboard(page, shared_app[0]).open()


# --------------------------------------------------------------------------
# 7. Starting
# --------------------------------------------------------------------------

def test_first_start_shows_the_sample_file(sample, db):
    expect(sample.page.get_by_text("Personal Finance Tracker")).to_be_visible()
    sample.eventually(sample.top_row, SAMPLE_TOP_ROW)
    sample.eventually(lambda: sample.bars(BY_CATEGORY), SAMPLE_SPENDING)
    sample.eventually(lambda: sample.selected("Month(s)"), ["2025-01"])
    sample.eventually(lambda: sample.number_in(r"([\d,]+) total transactions"), 13)
    sample.eventually(lambda: sample.metric("Code Coverage"), 69)       # 9 of 13 rows have a code the bank lists
    sample.assert_no_errors()
    assert len(stored(db)) == 13


def test_opening_an_existing_database_changes_nothing(page, app_url, db):
    new_database(db)
    import_statement(db, statement(*THREE_MONTHS))
    before = everything_in(db)

    dash = Dashboard(page, app_url).open()
    dash.eventually(dash.top_row, QUARTER_TOP_ROW)
    dash.reload()
    dash.eventually(dash.top_row, QUARTER_TOP_ROW)
    dash.assert_no_errors()
    assert everything_in(db) == before


def test_everything_saved_is_still_there_after_a_restart(page, tmp_path, db):
    with running_app(db, tmp_path / "first.log") as url:
        dash = Dashboard(page, url).open()
        dash.upload(statement(("05/02/2025", "TOY SHOP", "10.00", "", "POS")))
        assert dash.upload_result() == [1, 0]
        dash.open_log().change_category("NETFLIX.COM", "Entertainment")
        dash.set_limit("Transport", "80")
    before = everything_in(db)

    with running_app(db, tmp_path / "second.log") as url:
        dash = Dashboard(page, url).open()
        dash.eventually(dash.top_row, (558.45, 3501.20, 2942.75, 10))
        dash.eventually(lambda: dash.bars(BY_CATEGORY), {
            **SAMPLE_SPENDING, "Subscriptions": 13.97, "Entertainment": 15.98, "Shopping": 10.00})
        dash.eventually(lambda: dash.limits().get("Transport"), 80)
    assert everything_in(db) == before


# --------------------------------------------------------------------------
# 1. Uploading a statement
# --------------------------------------------------------------------------

def test_upload_is_stored_shown_and_kept(sample, db):
    sample.upload(statement(
        ("05/02/2025", "UNIQLO ORCHARD", "59.90", "", "POS"),
        ("25/02/2025", "SALARY CREDIT FEB 2025", "", "3,000.00", "IBG"),
        ("01/03/2025", "TOP-UP TO PAYLAH! : 98765432", "20.00", "", "ITR"),
    ))
    assert sample.upload_result() == [3, 0]
    expect(sample.sidebar.get_by_test_id("stAlertContentWarning")).to_have_count(0)

    for _ in sample.now_and_after_reload():
        sample.eventually(sample.top_row, (628.35, 6501.20, 5872.85, 10))
        sample.eventually(lambda: sample.bars(BY_CATEGORY), {**SAMPLE_SPENDING, "Shopping": 59.90})
        sample.eventually(lambda: sample.selected("Month(s)"), ["2025-01", "2025-02", "2025-03"])
        sample.eventually(lambda: "Shopping" in sample.selected("Categories"), True)
        sample.eventually(lambda: "Shopping" in sample.limits(), True)
        sample.eventually(lambda: sample.number_in(r"([\d,]+) total transactions"), 16)
        sample.assert_no_errors()

    assert stored(db)[-3:] == [
        ("2025-02-05", -59.90, "UNIQLO ORCHARD"),
        ("2025-02-25", 3000.00, "SALARY CREDIT FEB 2025"),
        ("2025-03-01", -20.00, "TOP-UP TO PAYLAH! : 98765432"),
    ]


def test_uploading_the_same_file_again_adds_nothing(sample, db):
    before = everything_in(db)
    sample.upload(SAMPLE_CSV.read_bytes())
    assert sample.upload_result() == [0, 13]
    sample.eventually(sample.top_row, SAMPLE_TOP_ROW)
    assert everything_in(db) == before


def test_unreadable_rows_are_reported_and_the_rest_is_stored(sample, db):
    sample.upload(statement(
        ("05/02/2025", "BOOK SHOP", "18.00", "", "POS"),        # line 2
        ("31/02/2025", "TOY SHOP", "25.00", "", "POS"),         # line 3: no such day
        ("07/02/2025", "TEA SHOP", "4.00", "", "POS"),          # line 4
        ("08/02/2025", "HAT SHOP", "twelve", "", "POS"),        # line 5: no amount to read
    ))
    assert sample.upload_result() == [2, 0]
    warning = sample.sidebar.get_by_test_id("stAlertContentWarning")
    expect(warning).to_be_visible()
    assert re.findall(r"\d+", warning.inner_text()) == ["2", "3", "5"]      # two rows: lines 3 and 5

    sample.eventually(sample.top_row, (570.45, 3501.20, 2930.75, 11))
    assert [row[2] for row in stored(db)[-2:]] == ["BOOK SHOP", "TEA SHOP"]


def test_rejected_files_change_nothing_and_say_why(sample, db):
    before = everything_in(db)
    row = ("05/02/2025", "BOOK SHOP", "18.00", "", "POS")
    no_deposits = [h for h in HEADING if h != "Deposit Amount"]
    files = {
        "missing-column.csv": (statement((row[0], row[1], row[2], row[4]), heading=no_deposits), "missing.*deposit"),
        "headings-only.csv": (statement(), "no transactions"),
        "empty.csv": (b"", "."),
        "not-a-statement.csv": (b"Name,Age\nAlice,30\n", "unsupported|not a|supported"),
        "all-unreadable.csv": (statement(("soon", *row[1:])), r"line 2\b"),
    }
    for name, (content, reason) in files.items():
        sample.upload(content, name)
        expect(sample.sidebar.get_by_test_id("stAlertContentError")).to_have_text(re.compile(reason, re.I | re.S))
        expect(sample.sidebar.get_by_test_id("stAlertContentSuccess")).to_have_count(0)
        sample.eventually(sample.top_row, SAMPLE_TOP_ROW)
        assert everything_in(db) == before, name

    sample.upload(statement(row), "good.csv")
    assert sample.upload_result() == [1, 0]
    sample.eventually(sample.top_row, (566.45, 3501.20, 2934.75, 10))
    sample.assert_no_errors()


# --------------------------------------------------------------------------
# 4. Totals, filters and charts
# --------------------------------------------------------------------------

def test_all_seven_charts_show_the_right_amounts(quarter):
    expect(quarter.page.locator(".js-plotly-plot")).to_have_count(7)
    quarter.eventually(quarter.top_row, QUARTER_TOP_ROW)
    quarter.eventually(lambda: quarter.bars(BY_CATEGORY), QUARTER_SPENDING)
    quarter.eventually(lambda: sum(quarter.bars(BY_CATEGORY).values()), pytest.approx(182.73))
    quarter.eventually(quarter.budget_bars, {category: (spent, 0) for category, spent in QUARTER_SPENDING.items()})
    quarter.eventually(lambda: quarter.bars("Category Share of Total Spend"), {
        "Food & Drink": 40.8, "Shopping": 32.8, "Transport": 17.6, "Subscriptions": 8.7})
    quarter.eventually(lambda: quarter.columns("Income vs Spend by Month"), {
        ("Income", "2025-01"): 3000.00, ("Income", "2025-02"): 3015.00,
        ("Spend", "2025-01"): 150.50, ("Spend", "2025-02"): 112.15, ("Spend", "2025-03"): 85.08})
    quarter.eventually(lambda: quarter.columns("Daily Spending"), {
        ("Food & Drink", 1): 44.10, ("Transport", 5): 32.25, ("Food & Drink", 10): 30.50,
        ("Shopping", 14): 59.90, ("Subscriptions", 15): 15.98})
    quarter.eventually(lambda: quarter.bars("Top Merchants by Spend"), {
        "FAIRPRICE": 74.60, "UNIQLO ORCHARD": 59.90, "GRAB": 32.25, "NETFLIX.COM": 15.98})
    quarter.eventually(quarter.running_total, [
        ("2025-01-05", 20.00), ("2025-01-10", 50.50), ("2025-02-05", 62.75),
        ("2025-02-14", 122.65), ("2025-03-01", 166.75), ("2025-03-15", 182.73)])


def test_month_filter(quarter):
    quarter.eventually(lambda: quarter.selected("Month(s)"), ["2025-01", "2025-02", "2025-03"])
    quarter.eventually(quarter.top_row, QUARTER_TOP_ROW)

    quarter.deselect("Month(s)", "2025-02")
    quarter.eventually(quarter.top_row, (235.58, 3000.00, 2764.42, 3))
    quarter.eventually(lambda: quarter.bars(BY_CATEGORY), {
        "Transport": 20.00, "Food & Drink": 74.60, "Subscriptions": 15.98})

    quarter.deselect("Month(s)", "2025-01")
    quarter.eventually(quarter.top_row, (85.08, 0, -85.08, 2))
    quarter.eventually(lambda: quarter.bars(BY_CATEGORY), {"Food & Drink": 44.10, "Subscriptions": 15.98})
    quarter.eventually(quarter.running_total, [("2025-03-01", 44.10), ("2025-03-15", 60.08)])
    quarter.open_log().assert_log(["FAIRPRICE", "NETFLIX.COM", "TOP-UP TO PAYLAH! : 91234567"])

    quarter.deselect("Month(s)", "2025-03")                 # none ticked: no filter
    quarter.eventually(quarter.top_row, QUARTER_TOP_ROW)
    quarter.eventually(lambda: quarter.bars(BY_CATEGORY), QUARTER_SPENDING)

    quarter.select("Month(s)", "2025-01")
    quarter.eventually(quarter.top_row, (150.50, 3000.00, 2849.50, 2))
    quarter.assert_no_errors()


def test_removing_a_category_lowers_only_the_spending_views(quarter):
    quarter.open_log()
    quarter.deselect("Categories", "Food & Drink")
    left = {c: v for c, v in QUARTER_SPENDING.items() if c != "Food & Drink"}

    quarter.eventually(lambda: quarter.bars(BY_CATEGORY), left)
    quarter.eventually(quarter.budget_bars, {c: (v, 0) for c, v in left.items()})
    quarter.eventually(lambda: quarter.bars("Category Share of Total Spend"), {
        "Shopping": 55.4, "Transport": 29.8, "Subscriptions": 14.8})        # out of 108.13
    quarter.eventually(lambda: sorted(quarter.bars("Top Merchants by Spend")), ["GRAB", "NETFLIX.COM", "UNIQLO ORCHARD"])
    quarter.eventually(lambda: sum(quarter.columns("Daily Spending").values()), pytest.approx(108.13))
    quarter.eventually(lambda: quarter.running_total()[-1], ("2025-03-15", 108.13))
    quarter.assert_log([m for m in QUARTER_LOG if m != "FAIRPRICE"])
    # The money totals are for the whole month. Unique Merchants follows the filter.
    quarter.eventually(quarter.top_row, (347.73, 6015.00, 5667.27, 3))

    quarter.select("Categories", "Food & Drink")
    quarter.eventually(lambda: quarter.bars(BY_CATEGORY), QUARTER_SPENDING)


def test_transfers_and_income_switches(quarter):
    transfers, income = "Include Transfers", "Include Income"
    everything = {**QUARTER_SPENDING, **QUARTER_HIDDEN}
    quarter.open_log()

    quarter.eventually(lambda: quarter.bars(BY_CATEGORY), QUARTER_SPENDING)     # both off
    quarter.assert_log(QUARTER_LOG)

    quarter.switch(transfers)                                                   # transfers alone
    quarter.eventually(lambda: quarter.bars(BY_CATEGORY), everything)
    quarter.eventually(lambda: quarter.running_total()[-1], ("2025-03-31", 347.73))
    quarter.eventually(quarter.top_row, (347.73, 6015.00, 5667.27, 7))
    quarter.assert_log(QUARTER_LOG)

    quarter.switch(income)                                                      # both on
    quarter.assert_log(QUARTER_LOG + QUARTER_INCOME)
    quarter.eventually(lambda: quarter.bars(BY_CATEGORY), everything)

    quarter.switch(transfers)                                                   # income alone
    quarter.eventually(lambda: quarter.bars(BY_CATEGORY), QUARTER_SPENDING)
    quarter.assert_log(QUARTER_LOG + QUARTER_INCOME)
    quarter.eventually(quarter.top_row, QUARTER_TOP_ROW)
    quarter.assert_no_errors()


def test_filters_that_leave_nothing_are_not_an_error(quarter):
    quarter.open_log()
    quarter.deselect("Categories", *[c for c in quarter.selected("Categories") if c != "Income"])
    quarter.assert_log([])
    quarter.eventually(lambda: quarter.bars(BY_CATEGORY), {})
    quarter.eventually(quarter.running_total, [])
    expect(quarter.page.locator(".js-plotly-plot")).to_have_count(7)
    quarter.eventually(quarter.top_row, (347.73, 6015.00, 5667.27, 0))
    quarter.assert_no_errors()

    quarter.switch("Include Income")
    quarter.assert_log(QUARTER_INCOME)
    quarter.select("Categories", "Transport")
    quarter.eventually(lambda: quarter.bars(BY_CATEGORY), {"Transport": 32.25})
    quarter.assert_no_errors()


def test_uncategorised_transactions_are_listed(sample):
    expect(sample.message("Success", "all transactions are categorised")).to_be_visible()
    sample.upload(statement(
        ("05/02/2025", "MYSTERY", "12.00", "", "NOSUCHCODE"),
        ("06/02/2025", "MYSTERY", "8.50", "", ""),
        ("07/02/2025", "KOPITIAM", "5.00", "", ""),
    ))
    expect(sample.message("Warning", r"\b2 uncategorised.*20\.50")).to_be_visible()
    expect(sample.message("Success", "all transactions are categorised")).to_have_count(0)
    table = sample.page.get_by_test_id("stDataFrame").first
    sample.eventually(lambda: [(r["merchant"], r["Count"], float(r["Total_SGD"])) for r in sample.rows(table)],
                      [("MYSTERY", "2", -20.50)])


# --------------------------------------------------------------------------
# 5. Transaction log
# --------------------------------------------------------------------------

def test_log_shows_each_transaction_newest_first(quarter):
    quarter.open_log()
    quarter.eventually(quarter.log_rows, [
        ("2025-03-31", -25.00, "TOP-UP TO PAYLAH! : 91234567", "Transfers"),
        ("2025-03-15", -15.98, "NETFLIX.COM", "Subscriptions"),
        ("2025-03-01", -44.10, "FAIRPRICE", "Food & Drink"),
        ("2025-02-20", -40.00, "JOHN TAN", "PayNow & FAST"),
        ("2025-02-14", -59.90, "UNIQLO ORCHARD", "Shopping"),
        ("2025-02-05", -12.25, "GRAB", "Transport"),
        ("2025-01-31", -100.00, "ATM CASH WITHDRAWAL", "Cash Withdrawals"),
        ("2025-01-10", -30.50, "FAIRPRICE", "Food & Drink"),
        ("2025-01-05", -20.00, "GRAB", "Transport"),
    ])


def test_search(quarter):
    quarter.open_log()
    for text, found in [
        ("FAIR", ["FAIRPRICE", "FAIRPRICE"]),                # part of a merchant name
        ("fairprice", ["FAIRPRICE", "FAIRPRICE"]),           # another case
        ("FINEST", ["FAIRPRICE", "FAIRPRICE"]),              # only in the description
        ("gpc-2222", ["GRAB"]),                              # only in one description
        ("no such shop", []),
        ("GRAB*", ["GRAB", "GRAB"]),                         # symbols are taken as typed
        ("NETFLIX.COM", ["NETFLIX.COM"]),
        ("NETFLI..COM", []),
        ("(", []),
        ("", QUARTER_LOG),
    ]:
        quarter.search(text)
        quarter.assert_log(found)
        quarter.assert_no_errors()
    quarter.eventually(lambda: quarter.bars(BY_CATEGORY), QUARTER_SPENDING)     # the charts do not follow the search


def test_export_holds_exactly_the_rows_on_screen(quarter):
    def exported():
        return [(r["Date"], float(r["Amount (SGD)"]), r["Merchant"], r["Category"]) for r in quarter.export()]

    quarter.open_log().assert_log(QUARTER_LOG)
    assert exported() == quarter.log_rows()

    quarter.search("grab")
    quarter.assert_log(["GRAB", "GRAB"])
    assert quarter.export() == [
        {"Date": "2025-02-05", "Amount (SGD)": "-12.25", "Code": "", "Merchant": "GRAB", "Category": "Transport",
         "Description": "GRAB* GPC-222222222222 SI SGP 05FEB 5264-7110-0000-0000"},
        {"Date": "2025-01-05", "Amount (SGD)": "-20.0", "Code": "", "Merchant": "GRAB", "Category": "Transport",
         "Description": "GRAB* GPC-111111111111 SI SGP 05JAN 5264-7110-0000-0000"},
    ]

    quarter.deselect("Month(s)", "2025-01")
    quarter.assert_log(["GRAB"])
    assert exported() == [("2025-02-05", -12.25, "GRAB", "Transport")]

    quarter.search("no such shop")
    quarter.assert_log([])
    assert exported() == []


def test_changing_a_category_moves_the_merchant_and_is_kept(own_quarter, db):
    """GRAB has two transactions, 12.25 and 20.00. Only one row is edited."""
    own_quarter.open_log().change_category("GRAB", "Entertainment")

    spending = {**QUARTER_SPENDING, "Entertainment": 32.25}
    del spending["Transport"]
    for when in own_quarter.now_and_after_reload():
        if when == "after a reload":
            own_quarter.open_log()
        own_quarter.eventually(
            lambda: sorted(row for row in own_quarter.log_rows() if row[2] == "GRAB"),
            [("2025-01-05", -20.00, "GRAB", "Entertainment"), ("2025-02-05", -12.25, "GRAB", "Entertainment")])
        own_quarter.eventually(lambda: own_quarter.bars(BY_CATEGORY), spending)
        own_quarter.eventually(own_quarter.top_row, QUARTER_TOP_ROW)
        own_quarter.eventually(lambda: own_quarter.selected("Categories"), [
            "Cash Withdrawals", "Entertainment", "Food & Drink", "Income", "PayNow & FAST", "Shopping",
            "Subscriptions", "Transfers"])
        own_quarter.assert_no_errors()

    assert query(db, "SELECT m.name, c.name FROM Merchants m JOIN Categories c USING (category_id) "
                     "WHERE c.name IN ('Transport', 'Entertainment')") == [("GRAB", "Entertainment")]


def test_category_is_not_changed_until_it_is_saved(quarter, shared_db):
    before = everything_in(shared_db)
    quarter.open_log().pick_category("GRAB", "Entertainment")
    expect(quarter.message("Success", "(updated|saved)")).to_have_count(0)
    assert everything_in(shared_db) == before
    quarter.reload()
    quarter.eventually(lambda: quarter.bars(BY_CATEGORY), QUARTER_SPENDING)


# --------------------------------------------------------------------------
# 6. Budgets
# --------------------------------------------------------------------------

def test_budget_table_lists_the_spending_categories(quarter):
    quarter.eventually(quarter.limits, {c: 0 for c in QUARTER_SPENDING})


def test_setting_changing_and_clearing_a_limit(quarter, shared_db):
    others = {c: 0 for c in QUARTER_SPENDING if c != "Transport"}
    expect(quarter.message("Success", "budget")).to_have_count(0)

    # The chart shows three months, so it multiplies the limit by three.
    for typed, limit, in_chart in [("15", 15, 45), ("10.75", 10.75, 32.25), ("", None, 0)]:
        quarter.set_limit("Transport", typed)
        for _ in quarter.now_and_after_reload():
            quarter.eventually(quarter.limits, {**others, "Transport": limit})
            quarter.eventually(lambda: quarter.budget_bars()["Transport"], (32.25, in_chart))
            quarter.assert_no_errors()
        assert dict(query(shared_db, "SELECT category, monthly_limit FROM Budgets"))["Transport"] == limit
    quarter.eventually(quarter.top_row, QUARTER_TOP_ROW)


def test_unusual_limits(quarter, shared_db):
    for typed, limit in [("0", 0), ("0.05", 0.05), ("1234567890.12", 1234567890.12)]:
        quarter.set_limit("Shopping", typed)
        quarter.reload()
        quarter.eventually(lambda: quarter.limits().get("Shopping"), limit)

    quarter.type_limit("Shopping", "-50")
    quarter.save_limits()
    quarter.reload()
    quarter.eventually(lambda: len(quarter.limits()), 4)
    quarter.eventually(lambda: [limit for limit in quarter.limits().values() if limit < 0], [])
    assert query(shared_db, "SELECT COUNT(*) FROM Budgets WHERE monthly_limit < 0") == [(0,)]
    quarter.assert_no_errors()


def test_budget_chart_follows_the_number_of_months(quarter):
    quarter.set_limit("Transport", "15.50")
    quarter.eventually(lambda: quarter.budget_bars()["Transport"], (32.25, 46.50))
    quarter.deselect("Month(s)", "2025-03")
    quarter.eventually(lambda: quarter.budget_bars()["Transport"], (32.25, 31.00))
    quarter.deselect("Month(s)", "2025-01")
    quarter.eventually(lambda: quarter.budget_bars()["Transport"], (12.25, 15.50))
    quarter.eventually(quarter.budget_bars, {"Transport": (12.25, 15.50), "Shopping": (59.90, 0)})


def test_limit_with_no_spending_in_the_month_is_still_shown(quarter):
    quarter.set_limit("Subscriptions", "20")
    quarter.deselect("Month(s)", "2025-02", "2025-03")
    quarter.eventually(quarter.budget_bars, {
        "Subscriptions": (0, 20.00), "Transport": (20.00, 0), "Food & Drink": (30.50, 0)})


def test_limit_is_not_kept_until_it_is_saved(quarter, shared_db):
    before = everything_in(shared_db)
    quarter.type_limit("Transport", "15")
    quarter.eventually(lambda: quarter.limits().get("Transport"), 15)
    expect(quarter.message("Success", "budget")).to_have_count(0)
    assert everything_in(shared_db) == before
    quarter.reload()
    quarter.eventually(lambda: quarter.limits().get("Transport"), 0)
