"""The running dashboard in a browser: what a person sees, clicks, uploads and saves."""

import csv
import io
import re

import pytest
from playwright.sync_api import expect
from support import (
    BOOK, SAMPLE_CSV, alert, budget_table, chart, connect, edit_cell, eventually, grid_with, log_merchants,
    log_table, merchant_categories, merged, metric, metrics, new_database, open_dashboard, open_log, process,
    query, remove_filter, search, set_budget, settle, statement, stored, switch_on, table, upload, upload_message,
)

FEBRUARY = statement(
    ("03/02/2025", "FAIRPRICE", "1,200.00", "", "POS"),
    ("04/02/2025", "BONUS PAY", "", "500.00", "ICT"),
    ("05/02/2025", "ZORGBLATT", "7.10", "", ""),
)
SAMPLE_TOTALS = {
    "Total Spent": "SGD 548.45", "Total Income": "SGD 3,501.20", "Net Flow": "SGD 2,952.75", "Unique Merchants": "9",
}


@pytest.fixture
def db(tmp_path):
    """Where the dashboard started by app_url keeps its database. It is made on the first visit."""
    return tmp_path / "finance.db"


@pytest.fixture
def book(db):
    """The same place, filled with three months of transactions before the first visit."""
    new_database(db, statement(*BOOK))
    return db


def expect_no_crash(page):
    expect(page.get_by_test_id("stException")).to_have_count(0)


# Opening

def test_the_first_visit_shows_the_sample_statement(page, app_url, db):
    open_dashboard(page, app_url)
    expect(page.get_by_role("heading", name="Personal Finance Tracker")).to_be_visible()
    eventually(lambda: metrics(page), SAMPLE_TOTALS)
    eventually(lambda: page.locator(".js-plotly-plot").count(), 7)
    eventually(lambda: merged(chart(page, "Spend by Category")), {
        "Utilities": 145.0, "Food & Drink": 67.7, "Transport": 32.7, "Subscriptions": 29.95, "Health & Wellness": 23.1,
    })
    expect_no_crash(page)
    assert len(stored(db)) == 13


def test_every_chart_and_total_is_right(page, app_url, book):
    open_dashboard(page, app_url)
    eventually(lambda: metrics(page), {
        "Total Spent": "SGD 282.00", "Total Income": "SGD 3,015.00", "Net Flow": "SGD 2,733.00", "Unique Merchants": "4",
    })
    by_category = {"Food & Drink": 100.0, "Transport": 10.0, "Subscriptions": 9.9, "Uncategorised": 7.1}
    eventually(lambda: merged(chart(page, "Spend by Category")), by_category)
    eventually(lambda: merged(chart(page, "Category Share")), {
        "Food & Drink": 78.7, "Transport": 7.9, "Subscriptions": 7.8, "Uncategorised": 5.6,
    })
    eventually(lambda: chart(page, "Income vs Spend"), {
        "Income": {"2025-01": 3000.0, "2025-02": 15.0}, "Spend": {"2025-01": 205.0, "2025-02": 69.9, "2025-03": 7.1},
    })
    eventually(lambda: chart(page, "Daily Spending"), {
        "Food & Drink": {"5": 100.0}, "Transport": {"5": 10.0}, "Uncategorised": {"5": 7.1}, "Subscriptions": {"10": 9.9},
    })
    eventually(lambda: merged(chart(page, "Top Merchants")), {
        "FAIRPRICE": 100.0, "GRAB": 10.0, "SPOTIFY": 9.9, "ZORGBLATT": 7.1,
    })
    eventually(lambda: merged(chart(page, "Running Spend")), {
        "2025-01-05": 50.0, "2025-02-05": 110.0, "2025-02-10": 119.9, "2025-03-05": 127.0,
    })
    eventually(lambda: chart(page, "Budget vs Actual"), {
        "Actual Spend": by_category, "Budget Limit": dict.fromkeys(by_category, 0.0),
    })
    expect(page.get_by_text("5 expense transactions")).to_be_visible()
    eventually(lambda: metric(page, "Code Coverage"), "80%")
    review = grid_with(page, "Total_SGD")
    eventually(lambda: [row["merchant"] for row in table(review)], ["ZORGBLATT"])
    expect_no_crash(page)


def test_an_empty_database_gets_an_explanation(page, app_url, db):
    new_database(db)
    page.goto(app_url)
    expect(alert(page, "no transactions")).to_be_visible(timeout=60_000)
    expect_no_crash(page)


def test_a_database_from_before_budgets_existed_still_opens(page, app_url, book):
    conn = connect(book)
    conn.execute("DROP TABLE Budgets")
    conn.commit()
    conn.close()
    open_dashboard(page, app_url)
    eventually(lambda: budget_table(page).get("Food & Drink"), 0.0)
    page.get_by_role("button", name="Save Budget Limits").click()
    expect(alert(page, "Budgets successfully updated")).to_be_visible()
    expect_no_crash(page)


def test_the_dashboard_opens_on_a_phone(browser, app_url, book):
    context = browser.new_context(viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True)
    phone = context.new_page()
    open_dashboard(phone, app_url)
    eventually(lambda: metric(phone, "Total Spent"), "SGD 282.00")
    eventually(lambda: phone.locator(".js-plotly-plot").count(), 7)
    expect_no_crash(phone)
    context.close()


# Uploading

def test_an_upload_is_added_once_and_shown_everywhere(page, app_url, db):
    open_dashboard(page, app_url)
    upload(page, FEBRUARY)
    expect(alert(page, "3 new transactions")).to_be_visible()
    expect(alert(page, "0 duplicates")).to_be_visible()
    totals = {
        "Total Spent": "SGD 1,755.55", "Total Income": "SGD 4,001.20", "Net Flow": "SGD 2,245.65", "Unique Merchants": "10",
    }
    eventually(lambda: metrics(page), totals)
    eventually(lambda: chart(page, "Income vs Spend"), {
        "Income": {"2025-01": 3501.2, "2025-02": 500.0}, "Spend": {"2025-01": 548.45, "2025-02": 1207.1},
    })
    expect(page.get_by_role("button", name="Remove 2025-02")).to_be_visible()
    expect(alert(page, "1 uncategorised")).to_be_visible()

    process(page)  # the same file again
    expect(alert(page, "0 new transactions")).to_be_visible()
    expect(alert(page, "3 duplicates")).to_be_visible()
    eventually(lambda: metrics(page), totals)
    assert len(stored(db)) == 16

    page.reload()
    eventually(lambda: metrics(page), totals)


def test_rows_that_cannot_be_read_are_named_and_the_rest_is_added(page, app_url, db):
    open_dashboard(page, app_url)
    upload(page, statement(
        ("03/02/2025", "GOOD ONE", "1.00", "", "POS"),
        ("31/02/2025", "NO SUCH DAY", "2.00", "", "POS"),
        ("04/02/2025", "GOOD TWO", "3.00", "", "POS"),
        ("05/02/2025", "NOT A NUMBER", "abc", "", "POS"),
    ))
    expect(alert(page, "2 new transactions")).to_be_visible()
    expect(alert(page, "lines 3 and 5")).to_be_visible()
    assert [row[2] for row in stored(db)[-2:]] == ["GOOD ONE", "GOOD TWO"]


def test_files_that_are_not_statements_are_refused(page, app_url, db):
    open_dashboard(page, app_url)
    refused = [
        ("supported", b"Name,Age\nBob,3\n"),
        ("no transactions", statement(("05/01/2025", "BALANCE", "", "", ""))),
        ("line 2", statement(("someday", "SHOP", "1.00", "", "POS"))),
        ("deposit", statement(("05/01/2025", "SHOP", "1.00", "", "POS")).replace(b"Deposit Amount", b"Balance")),
        ("", b"\n\n"),
        ("", b"\x89PNG\r\n\x1a\n\x00\xff\xfe"),
    ]
    for number, (reason, data) in enumerate(refused):
        if number:
            page.reload()
            expect(page.get_by_role("button", name="Save Budget Limits")).to_be_visible(timeout=60_000)
            settle(page)
        upload(page, data, f"file{number}.csv")
        expect(upload_message(page)).to_contain_text(reason, ignore_case=True)
        expect(alert(page, "Processed successfully")).to_have_count(0)
        eventually(lambda: metrics(page), SAMPLE_TOTALS)
        expect_no_crash(page)
    assert len(stored(db)) == 13


def test_only_csv_files_can_be_chosen(page, app_url, db):
    open_dashboard(page, app_url)
    page.get_by_test_id("stFileUploaderDropzoneInput").set_input_files(
        {"name": "photo.png", "mimeType": "image/png", "buffer": b"\x89PNG"}
    )
    expect(page.get_by_test_id("stFileUploader")).to_contain_text("not allowed")
    expect(page.get_by_role("button", name="Process New Transactions")).to_have_count(0)


def test_an_upload_that_fails_half_way_adds_nothing(page, app_url, db):
    open_dashboard(page, app_url)
    before = stored(db)
    conn = connect(db)
    conn.execute(
        "CREATE TRIGGER full_disk BEFORE INSERT ON Transactions WHEN NEW.description = 'ZORGBLATT' "
        "BEGIN SELECT RAISE(ABORT, 'the disk is full'); END"
    )
    conn.commit()
    conn.close()
    upload(page, FEBRUARY)
    expect(upload_message(page)).to_be_visible()
    expect(alert(page, "Processed successfully")).to_have_count(0)
    assert stored(db) == before
    assert query(db, "SELECT COUNT(*) FROM Merchants WHERE name = 'BONUS PAY'") == [(0,)]


def test_unusual_text_is_shown_as_text(page, app_url, db):
    names = ["O'BRIEN CAFÉ 😀", "<IMG SRC=X ONERROR=ALERT(1)>", "X'); DROP TABLE TRANSACTIONS;--"]
    popups = []
    page.on("dialog", lambda dialog: (popups.append(dialog.message), dialog.dismiss()))
    open_dashboard(page, app_url)
    upload(page, statement(*[("03/02/2025", name, f"{90 + i}.00", "", "POS") for i, name in enumerate(names)]))
    expect(alert(page, "3 new transactions")).to_be_visible()
    eventually(lambda: set(names) <= set(merged(chart(page, "Top Merchants"))), True)
    open_log(page)
    search(page, "café 😀")
    eventually(lambda: [row["Description"] for row in log_table(page)], [names[0]])
    search(page, "onerror")
    eventually(lambda: [row["Description"] for row in log_table(page)], [names[1]])
    assert page.locator("img[src='X' i]").count() == 0
    assert popups == []
    assert len(stored(db)) == 16
    expect_no_crash(page)


# Filters

def test_the_month_filter_changes_every_view(page, app_url, book):
    open_dashboard(page, app_url)
    remove_filter(page, "2025-01")
    eventually(lambda: metrics(page), {
        "Total Spent": "SGD 77.00", "Total Income": "SGD 15.00", "Net Flow": "SGD -62.00", "Unique Merchants": "3",
    })
    left = {"Food & Drink": 60.0, "Subscriptions": 9.9, "Uncategorised": 7.1}
    eventually(lambda: merged(chart(page, "Spend by Category")), left)
    eventually(lambda: chart(page, "Budget vs Actual")["Actual Spend"], left)
    eventually(lambda: chart(page, "Income vs Spend"), {
        "Income": {"2025-02": 15.0}, "Spend": {"2025-02": 69.9, "2025-03": 7.1},
    })
    eventually(lambda: merged(chart(page, "Running Spend")), {
        "2025-02-05": 60.0, "2025-02-10": 69.9, "2025-03-05": 77.0,
    })
    open_log(page)
    eventually(lambda: log_merchants(page), ["FAIRPRICE", "SPOTIFY", "ZORGBLATT"])


def test_the_category_filter_changes_the_spending_views(page, app_url, book):
    open_dashboard(page, app_url)
    remove_filter(page, "Food & Drink")
    left = {"Transport": 10.0, "Subscriptions": 9.9, "Uncategorised": 7.1}
    eventually(lambda: merged(chart(page, "Spend by Category")), left)
    eventually(lambda: merged(chart(page, "Top Merchants")), {"GRAB": 10.0, "SPOTIFY": 9.9, "ZORGBLATT": 7.1})
    eventually(lambda: metric(page, "Total Spent"), "SGD 282.00")  # the top row is for the months
    open_log(page)
    eventually(lambda: "FAIRPRICE" in log_merchants(page), False)
    eventually(lambda: "GRAB" in log_merchants(page), True)


def test_transfers_and_income_are_hidden_until_switched_on(page, app_url, book):
    open_dashboard(page, app_url)
    spending = {"Food & Drink": 100.0, "Transport": 10.0, "Subscriptions": 9.9, "Uncategorised": 7.1}
    eventually(lambda: merged(chart(page, "Spend by Category")), spending)
    switch_on(page, "Include Transfers / PayNow")
    eventually(lambda: merged(chart(page, "Spend by Category")), {
        **spending, "Cash Withdrawals": 100.0, "Transfers": 30.0, "PayNow & FAST": 25.0,
    })
    open_log(page)
    eventually(lambda: "SALARY CREDIT" in log_merchants(page), False)
    switch_on(page, "Include Income & Credits")
    eventually(lambda: log_merchants(page), sorted(row[2] for row in stored(book)))
    assert "Income" not in merged(chart(page, "Spend by Category"))


def test_clearing_the_filters_never_breaks_the_page(page, app_url, book):
    open_dashboard(page, app_url)
    for number in (0, 1):
        choices = page.get_by_test_id("stMultiSelect").nth(number)
        choices.get_by_role("button", name="Clear all").click()
        expect(choices.get_by_role("button", name=re.compile("^Remove"))).to_have_count(0)
        page.wait_for_timeout(300)
        settle(page)
        expect_no_crash(page)
        expect(page.get_by_role("button", name="Save Budget Limits")).to_be_visible()


# The transaction log

def test_the_search_ignores_case_and_takes_the_text_as_typed(page, app_url, book):
    open_dashboard(page, app_url)
    open_log(page)
    for text, found in {
        "fairprice": ["FAIRPRICE", "FAIRPRICE"],
        "SpOtIfY": ["SPOTIFY"],
        "gpc-0000": ["GRAB"],             # only in the bank's description
        "GRAB* GPC": ["GRAB"],            # * is not a wildcard
        "GRAB.": [],                      # nor is the full stop
        "(": [],
        "no such shop": [],
        "": ["ATM WITHDRAWAL", "FAIRPRICE", "FAIRPRICE", "GRAB", "PAYNOW TO JOHN", "SPOTIFY", "TOP-UP TO PAYLAH!", "ZORGBLATT"],
    }.items():
        search(page, text)
        eventually(lambda: log_merchants(page), found)
        expect_no_crash(page)


def test_the_log_is_newest_first_and_keeps_its_dates_in_another_time_zone(browser, app_url, book):
    context = browser.new_context(viewport={"width": 1400, "height": 1000}, timezone_id="America/Los_Angeles")
    page = context.new_page()
    open_dashboard(page, app_url)
    open_log(page)
    eventually(lambda: [row["Date"] for row in log_table(page)], [
        "2025-03-05", "2025-02-10", "2025-02-05", "2025-01-23", "2025-01-22", "2025-01-21", "2025-01-05", "2025-01-05",
    ])
    row = next(row for row in log_table(page) if row["Merchant"] == "PAYNOW TO JOHN")
    assert float(row["Amount (SGD)"]) == -25.0
    assert (row["Code"], row["Category"], row["Description"]) == ("ICT", "PayNow & FAST", "PAYNOW TO JOHN")
    context.close()


def test_the_export_holds_every_row_of_the_current_view(page, app_url, db):
    rides = [(f"{day:02}/03/2025", f"BUS {line}", f"{line}.20", "", "POS") for day in range(1, 31) for line in range(1, 11)]
    new_database(db, statement(*BOOK, *rides, ("06/03/2025", "O'BRIEN, CAFÉ 😀", "1234.50", "", "POS")))
    open_dashboard(page, app_url)
    open_log(page)

    def export():
        with page.expect_download() as download:
            page.get_by_role("button", name="Export to CSV").click()
        assert download.value.suggested_filename.endswith(".csv")
        with open(download.value.path(), encoding="utf-8-sig", newline="") as file:
            rows = list(csv.DictReader(io.StringIO(file.read())))
        return sorted((r["Date"], float(r["Amount (SGD)"]), r["Merchant"], r["Category"]) for r in rows)

    everything = [row for row in stored(db) if row[1] < 0]
    assert len(everything) == 309
    assert export() == sorted(everything)
    search(page, "fairprice")
    eventually(lambda: len(log_table(page)), 2)
    assert export() == [row for row in everything if row[2] == "FAIRPRICE"]
    search(page, "café")
    eventually(lambda: len(log_table(page)), 1)
    assert export() == [("2025-03-06", -1234.5, "O'BRIEN, CAFÉ 😀", "Shopping")]


def test_a_new_category_is_saved_for_the_whole_merchant(page, app_url, book):
    before = merchant_categories(book)
    open_dashboard(page, app_url)
    open_log(page)
    search(page, "fairprice")
    eventually(lambda: [row["Category"] for row in log_table(page)], ["Food & Drink"] * 2)
    edit_cell(page, grid_with(page, "Merchant").last, 0, "Category", "Education")
    save = page.get_by_role("button", name="Save Category Updates")
    expect(save).to_be_visible()
    assert merchant_categories(book) == before  # nothing is saved before the button is pressed

    save.click()
    expect(alert(page, "Categories successfully updated")).to_be_visible()
    eventually(lambda: [row["Category"] for row in log_table(page)], ["Education"] * 2)
    changed = {"Education": 100.0, "Transport": 10.0, "Subscriptions": 9.9, "Uncategorised": 7.1}
    eventually(lambda: merged(chart(page, "Spend by Category")), changed)
    assert merchant_categories(book) == {**before, "FAIRPRICE": "Education"}

    page.reload()
    eventually(lambda: merged(chart(page, "Spend by Category")), changed)
    upload(page, statement(*BOOK, ("01/04/2025", "FAIRPRICE", "8.00", "", "POS")))
    expect(alert(page, "1 new transactions")).to_be_visible()
    eventually(lambda: merged(chart(page, "Spend by Category")), {**changed, "Education": 108.0})


# Budgets

def test_a_budget_is_saved_and_compared_with_the_months_shown(page, app_url, book):
    open_dashboard(page, app_url)
    listed = {"Food & Drink": 0.0, "Transport": 0.0, "Subscriptions": 0.0, "Uncategorised": 0.0}
    eventually(lambda: budget_table(page), listed)
    set_budget(page, "Food & Drink", "50.5")
    page.get_by_role("button", name="Save Budget Limits").click()
    expect(alert(page, "Budgets successfully updated")).to_be_visible()
    eventually(lambda: budget_table(page), {**listed, "Food & Drink": 50.5})
    eventually(lambda: chart(page, "Budget vs Actual")["Budget Limit"]["Food & Drink"], 151.5)  # three months

    set_budget(page, "Transport", "20")
    page.get_by_role("button", name="Save Budget Limits").click()
    saved = {**listed, "Food & Drink": 50.5, "Transport": 20.0}
    eventually(lambda: budget_table(page), saved)
    eventually(lambda: dict(query(book, "SELECT category, monthly_limit FROM Budgets")), saved)

    page.reload()
    eventually(lambda: budget_table(page), saved)
    remove_filter(page, "2025-03")
    eventually(lambda: chart(page, "Budget vs Actual"), {
        "Actual Spend": {"Food & Drink": 100.0, "Transport": 10.0, "Subscriptions": 9.9},
        "Budget Limit": {"Food & Drink": 101.0, "Transport": 40.0, "Subscriptions": 0.0},
    })


def test_a_budget_is_never_negative(page, app_url, book):
    open_dashboard(page, app_url)
    set_budget(page, "Transport", "-20")
    page.get_by_role("button", name="Save Budget Limits").click()
    expect(alert(page, "Budgets successfully updated")).to_be_visible()
    assert min(limit for _, limit in query(book, "SELECT category, monthly_limit FROM Budgets")) >= 0


def test_a_second_browser_sees_what_the_first_one_saved(page, browser, app_url, db):
    open_dashboard(page, app_url)
    context = browser.new_context()
    other = context.new_page()
    open_dashboard(other, app_url)
    eventually(lambda: metrics(other), SAMPLE_TOTALS)
    upload(page, FEBRUARY)
    expect(alert(page, "3 new transactions")).to_be_visible()
    set_budget(page, "Transport", "20")
    page.get_by_role("button", name="Save Budget Limits").click()
    expect(alert(page, "Budgets successfully updated")).to_be_visible()

    other.reload()
    eventually(lambda: metric(other, "Total Spent"), "SGD 1,755.55")
    eventually(lambda: budget_table(other).get("Transport"), 20.0)
    context.close()


def test_the_sample_file_itself_can_be_uploaded(page, app_url, db):
    open_dashboard(page, app_url)
    upload(page, SAMPLE_CSV.read_bytes())
    expect(alert(page, "0 new transactions")).to_be_visible()
    expect(alert(page, "13 duplicates")).to_be_visible()
    assert metrics(page) == SAMPLE_TOTALS
