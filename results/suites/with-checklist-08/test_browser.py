"""What a person does with the dashboard, in a real browser."""

import csv

import pytest
from playwright.sync_api import expect
from support import (
    TWO_MONTHS,
    add_statement,
    budget_table,
    count_transactions,
    make_database,
    merchant_category,
    open_dashboard,
    open_log,
    query,
    receive,
    settle,
    spend,
    statement,
    tile,
    upload_file,
    wait_for_chart,
    writes_blocked,
)

FOOD, FUN = "Food & Drink", "Subscriptions"
SPEND_BOTH = {FOOD: 160.0, "Transport": 20.0, "Uncategorised": 15.0, FUN: 10.0}

MARCH = statement(
    spend("01/03/2025", "WATSONS", "40.00", "POS"),
    spend("02/03/2025", "ZZ UNKNOWN", "5.00"),
    receive("03/03/2025", "SALARY MAR", "1,000.00", "IBG"),
)


@pytest.fixture
def db(tmp_path):
    """The database file of the dashboard that app_url started, filled with TWO_MONTHS."""
    return make_database(tmp_path / "finance.db", TWO_MONTHS)


@pytest.fixture
def other_page(browser):
    """A second person's browser, sharing nothing with the first."""
    context = browser.new_context(viewport={"width": 1400, "height": 1000})
    yield context.new_page()
    context.close()


def expect_no_errors(page):
    expect(page.get_by_test_id("stException")).to_have_count(0)


def test_first_visit_shows_the_demo(page, other_page, app_url, tmp_path):
    problems = []
    page.on("pageerror", lambda error: problems.append(str(error)))
    open_dashboard(page, app_url)
    expect(tile(page, "Total Spent")).to_have_text("SGD 548.45")
    expect(tile(page, "Total Income")).to_have_text("SGD 3,501.20")
    expect(tile(page, "Net Flow")).to_have_text("SGD 2,952.75")
    expect(tile(page, "Unique Merchants")).to_have_text("9")
    expect(page.locator(".js-plotly-plot .main-svg").first).to_be_visible()
    expect(page.locator(".js-plotly-plot")).to_have_count(7)
    wait_for_chart(page, "Spend by Category", {
        "Utilities": 145.0, FOOD: 67.70, "Transport": 32.70, FUN: 29.95, "Health & Wellness": 23.10,
    })
    expect_no_errors(page)

    open_dashboard(other_page, app_url)
    expect(tile(other_page, "Total Spent")).to_have_text("SGD 548.45")
    assert count_transactions(tmp_path / "finance.db") == 13
    assert problems == []


def test_upload_is_confirmed_kept_and_seen_by_others(page, other_page, app_url, db):
    open_dashboard(page, app_url)
    expect(tile(page, "Total Spent")).to_have_text("SGD 455.00")
    upload_file(page, "march.csv", MARCH)
    expect(page.get_by_text("3 new transactions added")).to_be_visible()
    expect(tile(page, "Total Spent")).to_have_text("SGD 500.00")
    expect(tile(page, "Total Income")).to_have_text("SGD 4,030.00")
    wait_for_chart(page, "Spend by Category", {**SPEND_BOTH, "Uncategorised": 20.0, "Health & Wellness": 40.0})

    page.reload()
    expect(tile(page, "Total Spent")).to_have_text("SGD 500.00")
    open_dashboard(other_page, app_url)
    expect(tile(other_page, "Total Spent")).to_have_text("SGD 500.00")
    assert count_transactions(db) == 12


def test_double_click_and_second_upload_do_not_double_anything(page, app_url, db):
    open_dashboard(page, app_url)
    page.get_by_test_id("stFileUploaderDropzoneInput").set_input_files(
        {"name": "march.csv", "mimeType": "text/csv", "buffer": MARCH.encode()}
    )
    page.get_by_role("button", name="Process New Transactions").dblclick()
    expect(page.get_by_text("Processed successfully")).to_be_visible()
    expect(tile(page, "Total Spent")).to_have_text("SGD 500.00")

    page.reload()
    expect(tile(page, "Total Spent")).to_have_text("SGD 500.00")
    upload_file(page, "march again.csv", MARCH)
    expect(page.get_by_text("0 new transactions added")).to_be_visible()
    expect(page.get_by_text("3 duplicates skipped")).to_be_visible()
    expect(tile(page, "Total Spent")).to_have_text("SGD 500.00")
    assert count_transactions(db) == 12


def test_user_is_told_about_bad_lines_and_bad_files(page, app_url, db):
    open_dashboard(page, app_url)
    upload_file(page, "holiday.csv", "Name,Age\nAnn,30\n")
    expect(page.get_by_text("Unsupported CSV format")).to_be_visible()
    expect(page.get_by_text("Processed successfully")).to_have_count(0)
    assert count_transactions(db) == 9

    page.reload()
    upload_file(page, "march.csv", statement(
        spend("01/03/2025", "GOOD", "1.00"), spend("32/03/2025", "BAD", "1.00"), spend("02/03/2025", "BAD", "x"),
    ))
    expect(page.get_by_text("1 new transactions added")).to_be_visible()
    expect(page.get_by_text("lines 3 and 4")).to_be_visible()
    expect(page.get_by_text("Unsupported CSV format")).to_have_count(0)
    assert count_transactions(db) == 10


def test_changing_a_category_updates_the_whole_dashboard(page, other_page, app_url, db):
    open_dashboard(page, app_url)
    log = open_log(page)
    log.wait_for_column("Merchant", [
        "ZZ UNKNOWN", "SPOTIFY", "FAIRPRICE", "ATM CASH WITHDRAWAL", "JOHN TAN", "GRAB", "FAIRPRICE",
    ])
    expect(page.get_by_text("1 uncategorised transactions")).to_be_visible()

    # Two merchants in one go
    log.choose("ZZ UNKNOWN", "Category", "Entertainment")
    log.choose("SPOTIFY", "Category", "Shopping")
    assert merchant_category(db, "ZZ UNKNOWN") == "Uncategorised", "Nothing is saved before the button is pressed"
    page.get_by_role("button", name="Save Category Updates").click()
    expect(page.get_by_text("Categories successfully updated")).to_be_visible()
    expect(page.get_by_text("All transactions are categorised")).to_be_visible()
    wait_for_chart(page, "Spend by Category", {FOOD: 160.0, "Transport": 20.0, "Entertainment": 15.0, "Shopping": 10.0})
    assert merchant_category(db, "ZZ UNKNOWN") == "Entertainment"
    assert merchant_category(db, "SPOTIFY") == "Shopping"

    # FAIRPRICE has a transaction in each month. Changing the one that was searched for
    # changes the merchant, and nobody else.
    search = page.get_by_placeholder("e.g. Grab, Spotify…")
    search.fill("finest")
    search.press("Enter")
    log.wait_for_column("Description", ["FAIRPRICE FINEST"])
    log.choose("FAIRPRICE", "Category", "Shopping")
    page.get_by_role("button", name="Save Category Updates").click()
    after = {"Shopping": 170.0, "Transport": 20.0, "Entertainment": 15.0}
    wait_for_chart(page, "Spend by Category", after)
    search.fill("")
    search.press("Enter")
    log.wait_for_column("Category", [
        "Entertainment", "Shopping", "Shopping", "Cash Withdrawals", "PayNow & FAST", "Transport", "Shopping",
    ])

    open_dashboard(other_page, app_url)
    wait_for_chart(other_page, "Spend by Category", after)
    expect_no_errors(page)


def test_category_is_not_called_saved_when_it_could_not_be(page, app_url, db):
    open_dashboard(page, app_url)
    open_log(page).choose("SPOTIFY", "Category", "Entertainment")
    with writes_blocked(db):
        page.get_by_role("button", name="Save Category Updates").click()
        expect(page.get_by_test_id("stException").or_(page.get_by_test_id("stAlertContentError")).first).to_be_visible()
    expect(page.get_by_text("Categories successfully updated")).to_have_count(0)
    assert merchant_category(db, "SPOTIFY") == FUN


def test_budgets_are_saved_compared_and_shared(page, other_page, app_url, db):
    open_dashboard(page, app_url)
    limit = "Monthly Limit (SGD)"

    budget_table(page).type_number(FOOD, limit, "150.5")
    budget_table(page).type_number(FUN, limit, "5")
    assert query(db, "SELECT * FROM Budgets") == [], "Nothing is saved before the button is pressed"
    page.get_by_role("button", name="Save Budget Limits").click()
    expect(page.get_by_text("Budgets successfully updated")).to_be_visible()
    expected = {("Actual Spend", name): amount for name, amount in SPEND_BOTH.items()}
    expected |= {("Budget Limit", name): 0 for name in SPEND_BOTH}
    expected |= {("Budget Limit", FOOD): 301.0, ("Budget Limit", FUN): 10.0}
    wait_for_chart(page, "Budget vs Actual Spend over 2 months", expected)

    # Another person, who can see those limits, adds one.
    open_dashboard(other_page, app_url)
    budget_table(other_page).type_number("Transport", limit, "30")
    other_page.get_by_role("button", name="Save Budget Limits").click()
    expect(other_page.get_by_text("Budgets successfully updated")).to_be_visible()

    page.reload()
    wait_for_chart(page, "Budget vs Actual Spend over 2 months", {**expected, ("Budget Limit", "Transport"): 60.0})
    assert dict(query(db, "SELECT * FROM Budgets WHERE monthly_limit > 0")) == {FOOD: 150.5, FUN: 5.0, "Transport": 30.0}
    expect_no_errors(page)


def test_a_budget_cannot_be_negative(page, app_url, db):
    open_dashboard(page, app_url)
    _, editor = budget_table(page).open_cell(FOOD, "Monthly Limit (SGD)")
    editor.fill("-50")
    editor.press("Enter")
    page.keyboard.press("Escape")  # in case the cell refused it and is still open
    settle(page)
    page.get_by_role("button", name="Save Budget Limits").click()
    expect(page.get_by_text("Budgets successfully updated")).to_be_visible()
    assert query(db, "SELECT COUNT(*) FROM Budgets WHERE monthly_limit < 0") == [(0,)]


def test_filters(page, app_url, db):
    open_dashboard(page, app_url)
    wait_for_chart(page, "Spend by Category", SPEND_BOTH)
    page.get_by_role("button", name="Remove 2025-02").click()
    expect(tile(page, "Total Spent")).to_have_text("SGD 370.00")
    expect(tile(page, "Unique Merchants")).to_have_text("2")
    wait_for_chart(page, "Spend by Category", {FOOD: 100.0, "Transport": 20.0})

    transfers = page.get_by_role("checkbox", name="Include Transfers / PayNow")
    transfers.focus()
    page.keyboard.press("Space")  # the switches also work without a mouse
    wait_for_chart(page, "Spend by Category", {
        FOOD: 100.0, "Transport": 20.0, "PayNow & FAST": 50.0, "Cash Withdrawals": 200.0,
    })
    page.get_by_role("button", name=f"Remove {FOOD}").click()
    wait_for_chart(page, "Spend by Category", {"Transport": 20.0, "PayNow & FAST": 50.0, "Cash Withdrawals": 200.0})
    expect(tile(page, "Total Spent")).to_have_text("SGD 370.00")


def test_search_and_export(page, app_url, db):
    add_statement(db, statement(
        spend("06/02/2025", 'CAFÉ "L\'ÉLAN", 🍜', "1,234.50", "POS"), spend("07/02/2025", "MCDONALDS", "8.00", "POS"),
    ))
    open_dashboard(page, app_url)
    log = open_log(page)

    def export():
        with page.expect_download() as download:
            page.get_by_role("button", name="Export to CSV").click()
        assert download.value.suggested_filename.endswith(".csv")
        with open(download.value.path(), encoding="utf-8-sig", newline="") as file:
            return list(csv.DictReader(file))

    search = page.get_by_placeholder("e.g. Grab, Spotify…")
    search.fill("fairPRICE")
    search.press("Enter")
    log.wait_for_column("Description", ["FAIRPRICE FINEST", "NTUC FAIRPRICE JURONG"])
    assert [(r["Date"], float(r["Amount (SGD)"]), r["Merchant"], r["Category"], r["Description"]) for r in export()] == [
        ("2025-02-03", -60.0, "FAIRPRICE", FOOD, "FAIRPRICE FINEST"),
        ("2025-01-05", -100.0, "FAIRPRICE", FOOD, "NTUC FAIRPRICE JURONG"),
    ]

    search.fill("café \"l'")
    search.press("Enter")
    log.wait_for_column("Description", ['CAFÉ "L\'ÉLAN", 🍜'])
    assert [(r["Description"], float(r["Amount (SGD)"])) for r in export()] == [('CAFÉ "L\'ÉLAN", 🍜', -1234.5)]

    search.fill("")
    search.press("Enter")
    expect(page.get_by_text("9 rows shown")).to_be_visible()
    everything = export()
    assert len(everything) == 9
    assert sum(float(row["Amount (SGD)"]) for row in everything) == pytest.approx(-455 - 1234.5 - 8)


def test_text_in_a_statement_cannot_run_in_the_page(page, app_url, db):
    asked_for, dialogs = [], []
    page.on("request", lambda request: asked_for.append(request.url))
    page.on("dialog", lambda dialog: (dialogs.append(dialog.message), dialog.dismiss()))
    nasty = [
        '<IMG SRC="/PLANTED" ONERROR="ALERT(1)">',
        "<SCRIPT SRC='/PLANTED'></SCRIPT>",
        "![X](/PLANTED) **BOLD**",
    ]
    add_statement(db, statement(*(spend("08/02/2025", text, "99.00") for text in nasty)))
    open_dashboard(page, app_url)
    log = open_log(page)
    expect(page.get_by_text("10 rows shown")).to_be_visible()
    assert set(nasty) <= set(log.column("Description"))
    expect(tile(page, "Total Spent")).to_have_text("SGD 752.00")
    assert not [url for url in asked_for if "PLANTED" in url.upper()]
    assert dialogs == []
    expect(page.locator("[src*=PLANTED]")).to_have_count(0)


@pytest.mark.parametrize("place", ["America/Los_Angeles", "Pacific/Auckland"])
def test_dates_are_the_same_wherever_the_reader_is(browser, app_url, db, place):
    context = browser.new_context(viewport={"width": 1400, "height": 1000}, timezone_id=place)
    try:
        page = context.new_page()
        open_dashboard(page, app_url)
        open_log(page).wait_for_column("Date", [
            "2025-02-05", "2025-02-04", "2025-02-03", "2025-01-10", "2025-01-08", "2025-01-06", "2025-01-05",
        ])
        wait_for_chart(page, "Daily Spending", {
            (FOOD, "3"): 60.0, (FUN, "4"): 10.0, (FOOD, "5"): 100.0, ("Uncategorised", "5"): 15.0, ("Transport", "6"): 20.0,
        })
    finally:
        context.close()


def test_phone(browser, app_url, db):
    context = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
    try:
        page = context.new_page()
        open_dashboard(page, app_url)
        close = page.get_by_test_id("stSidebarCollapseButton").get_by_role("button")
        if close.is_visible():
            close.click()
        for label, value in [("Total Spent", "SGD 455.00"), ("Total Income", "SGD 3,030.00"), ("Net Flow", "SGD 2,575.00")]:
            figure = tile(page, label)
            expect(figure).to_have_text(value)
            figure.click(trial=True)  # fails if something covers it
            box = figure.bounding_box()
            assert box["x"] >= 0 and box["x"] + box["width"] <= 390, f"{label} is cut off"
        too_wide = "e => e.scrollWidth > e.clientWidth + 1"
        assert not page.get_by_test_id("stMain").evaluate(too_wide), "The page scrolls sideways"

        page.get_by_test_id("stExpandSidebarButton").click()
        upload_file(page, "march.csv", MARCH)
        expect(page.get_by_text("3 new transactions added")).to_be_visible()
        assert count_transactions(db) == 12
    finally:
        context.close()
