"""The running dashboard, used in a browser the way its owner would.

Each test starts with no database, so the app first loads bank_export_sample.csv. The numbers
below come from adding up that file by hand. Change them if the sample changes.
"""

import csv
import re
from pathlib import Path

import pytest
from playwright.sync_api import Locator, Page, TimeoutError, expect

PROJECT = Path(__file__).resolve().parent.parent
SAMPLE = PROJECT / "bank_export_sample.csv"
HEADING = "Transaction Date,Description,Withdrawal Amount,Deposit Amount,Transaction Code"

# A second month. FAIRPRICE is also in the sample, the other names are new.
FEBRUARY = f"""{HEADING}
05/02/2025,FAIRPRICE XTRA JURONG SI SGP 04FEB 5264-7110-0000-0000,"1,200.00",,POS
10/02/2025,QWERTY TRADING,80.00,,POS
12/02/2025,MYSTERY PAYEE,12.00,,
25/02/2025,JOHN TAN,,500.00,ICT
26/02/2025,JOHN TAN,30.00,,ICT
"""

SAMPLE_BY_CATEGORY = {
    "Utilities": 145.00,
    "Food & Drink": 67.70,
    "Transport": 32.70,
    "Subscriptions": 29.95,
    "Health & Wellness": 23.10,
}

expect.set_options(timeout=20_000)


# --- reading and using the page ----------------------------------------------


@pytest.fixture
def dashboard(page: Page, app_url: str) -> Page:
    """The dashboard on its first visit. A test fails if it leaves an error on the page."""
    page.goto(app_url)
    wait_until_loaded(page)
    yield page
    expect(page.get_by_test_id("stException")).to_have_count(0)


def wait_until_loaded(page: Page) -> None:
    last_button = page.get_by_role("button", name="Save Budget Limits")
    crash = page.get_by_test_id("stException")
    expect(last_button.or_(crash).first).to_be_visible()
    assert crash.count() == 0, crash.first.inner_text()
    settle(page)


def settle(page: Page) -> None:
    """Wait until the app has finished its work and the page has stopped redrawing."""
    page.evaluate(
        """async () => {
            const busy = () => {
                const app = document.querySelector('[data-testid=stApp]')?.dataset;
                return app?.testScriptState !== 'notRunning' || app.testConnectionState !== 'CONNECTED'
                    || document.querySelector('[data-stale=true]');
            };
            const start = performance.now();
            for (let quiet = start; performance.now() - quiet < 300;) {
                await new Promise(resolve => setTimeout(resolve, 50));
                if (busy()) quiet = performance.now();
                if (performance.now() - start > 60000) throw new Error('The page did not finish within a minute');
            }
        }"""
    )


def reopen(page: Page) -> None:
    """Come back later: only what was saved is still there."""
    page.reload()
    wait_until_loaded(page)


def eventually(page: Page, read, expected) -> None:
    """The page updates a moment after each click, so look again until it shows `expected`."""
    for _ in range(100):
        if read() == expected:
            return
        page.wait_for_timeout(200)
    assert read() == expected


def expect_top_row(page: Page, *, spent: str, income: str, net: str, merchants: str) -> None:
    expected = {"Total Spent": spent, "Total Income": income, "Net Flow": net, "Unique Merchants": merchants}

    def shown() -> dict[str, str]:
        metrics = page.get_by_test_id("stMain").get_by_test_id("stMetric").evaluate_all(
            """metrics => metrics.map(m => ['stMetricLabel', 'stMetricValue']
                .map(part => m.querySelector(`[data-testid=${part}]`).textContent.trim()))"""
        )
        return {name: value for name in expected for label, value in metrics if name in label}

    eventually(page, shown, expected)


def expect_text(place: Page | Locator, text: str | re.Pattern) -> None:
    expect(place.get_by_text(text).first).to_be_visible()


def expect_sample_top_row(page: Page) -> None:
    expect_top_row(page, spent="SGD 548.45", income="SGD 3,501.20", net="SGD 2,952.75", merchants="9")


def chart(page: Page, title: str, series: str | None = None) -> dict[str, float] | None:
    """{label: value} of the chart with this title, for one series or all of them together."""
    points = page.evaluate(
        """title => {
            const plot = [...document.querySelectorAll('.js-plotly-plot')]
                .find(p => (p._fullLayout?.title?.text ?? '').includes(title));
            return plot?._fullData.flatMap(t => {
                const [labels, values] = t.orientation === 'h' ? [t.y, t.x] : [t.x, t.y];
                return Array.from(labels, (label, i) => [t.name, String(label), Number(values[i])]);
            });
        }""",
        title,
    )
    if points is None:
        return None
    totals: dict[str, float] = {}
    for name, label, value in points:
        if series in (None, name):
            totals[label] = round(totals.get(label, 0) + value, 2)
    return totals


def running_total(page: Page) -> dict[str, float]:
    return {day[:10]: total for day, total in (chart(page, "Running Spend Total") or {}).items()}


def expect_chart(page: Page, title: str, expected: dict[str, float], series: str | None = None) -> None:
    eventually(page, lambda: chart(page, title, series), expected)


def click_and_read(page: Page, button: str, **messages: str) -> None:
    """Click a button and check that the user is told, for example success="5 new transactions".

    The message has to be there when the app has finished. One that is wiped by the next redraw
    cannot be read. The page itself keeps watch, as some messages stay for a few seconds only.
    """
    page.evaluate(
        """messages => {
            window.told = false;
            let looks = 0;
            const shown = ([kind, text]) => [...document.querySelectorAll(`[data-testid=stAlertContent${kind}]`)]
                .some(box => box.textContent.toLowerCase().includes(text.toLowerCase()));
            const timer = setInterval(() => {
                const state = document.querySelector('[data-testid=stApp]')?.dataset.testScriptState;
                looks = state === 'notRunning' && messages.every(shown) ? looks + 1 : 0;
                if (looks === 5) { window.told = true; clearInterval(timer); }
            }, 20);
        }""",
        [[kind.capitalize(), text] for kind, text in messages.items()],
    )
    page.get_by_role("button", name=button).click()
    try:
        page.wait_for_function("() => window.told", timeout=20_000)
    except TimeoutError:
        boxes = page.get_by_test_id("stAlert").all_text_contents()
        pytest.fail(f"{button!r} should tell the user {messages}. The page shows {boxes}")
    settle(page)


def upload(page: Page, content: str | bytes, **messages: str) -> None:
    data = content.encode() if isinstance(content, str) else content
    page.get_by_test_id("stFileUploaderDropzoneInput").set_input_files(
        {"name": "statement.csv", "mimeType": "text/csv", "buffer": data}
    )
    click_and_read(page, "Process New Transactions", **messages)


def open_log(page: Page) -> Locator:
    settle(page)
    log = page.get_by_test_id("stExpander").filter(has_text="Full Transaction Log")
    if not log.get_by_test_id("stDataFrame").is_visible():
        log.locator("summary").click()
    expect(log.get_by_test_id("stDataFrame")).to_be_visible()
    return log


def search(page: Page, text: str) -> None:
    box = page.get_by_placeholder("e.g. Grab, Spotify")
    box.fill(text)
    box.press("Enter")
    settle(page)


def expect_rows_shown(page: Page, count: int) -> None:
    expect_text(page, re.compile(rf"^{count:,} rows shown"))


def grid_rows(grid: Locator) -> list[dict[str, str]]:
    """The rows in view of a table. Tables are drawn as a picture with a text copy inside it."""
    headings = grid.locator("th").all_text_contents()
    lines = grid.locator("tbody tr").evaluate_all(
        "rows => rows.map(row => [...row.querySelectorAll('td')].map(cell => cell.textContent))"
    )
    return [dict(zip(headings, line)) for line in lines if any(line)]  # an empty table has one blank row


def column(grid: Locator, heading: str) -> list[str]:
    return [row.get(heading, "") for row in grid_rows(grid)]


def select_cell(page: Page, grid: Locator, row_text: str, heading: str) -> Locator:
    """Click the first cell of a row, then move to the wanted column with the arrow keys."""
    settle(page)
    row = grid.locator("tbody tr").filter(has_text=row_text).first
    line = int(row.get_attribute("aria-rowindex")) - 1  # the heading is line 0
    grid.scroll_into_view_if_needed()
    grid.click(position={"x": 60, "y": 35 * line + 17})
    steps = grid.locator("th").all_text_contents().index(heading)
    for _ in range(steps):
        page.keyboard.press("ArrowRight")
    cell = row.locator("td").nth(steps)
    expect(cell).to_have_attribute("aria-selected", "true")
    return cell


def edit_cell(page: Page, grid: Locator, row_text: str, heading: str, value: str) -> None:
    cell = select_cell(page, grid, row_text, heading)
    page.keyboard.press("Enter")
    page.locator("#portal input").fill(value)
    page.keyboard.press("Enter")
    expect(cell).to_have_text(value)
    page.wait_for_timeout(1000)  # a table waits a moment before it sends an edit to the app
    settle(page)


def set_budget(page: Page, category: str, limit: str) -> None:
    edit_cell(page, budget_table(page), category, "Monthly Limit (SGD)", limit)


def budget_table(page: Page) -> Locator:
    return page.get_by_test_id("stDataFrame").filter(has_text="Monthly Limit")


def budget_limits(page: Page) -> dict[str, float]:
    rows = grid_rows(budget_table(page))
    return {r["Category"]: float(r["Monthly Limit (SGD)"]) for r in rows if len(r) == 2}


def save_budgets(page: Page) -> None:
    click_and_read(page, "Save Budget Limits", success="budget")


def choose_category(page: Page, row_text: str, category: str) -> None:
    edit_cell(page, open_log(page).get_by_test_id("stDataFrame"), row_text, "Category", category)


def save_categories(page: Page) -> None:
    click_and_read(page, "Save Category Updates", success="updated")


# --- the first visit ---------------------------------------------------------


def test_the_first_visit_shows_the_sample(dashboard):
    expect(dashboard.get_by_role("heading", name="Personal Finance Tracker")).to_be_visible()
    expect_sample_top_row(dashboard)
    expect_text(dashboard, "Showing 9 expense transactions")
    expect_text(dashboard, "All transactions are categorised")
    expect_text(dashboard, "13 total transactions")
    # 9 of the 13 have a code from the bank's list
    expect(dashboard.get_by_test_id("stMetric").filter(has_text="Code Coverage")).to_contain_text("69%")


def test_the_seven_charts_show_the_sample(dashboard):
    expect(dashboard.get_by_test_id("stPlotlyChart")).to_have_count(7)

    expect_chart(dashboard, "Spend by Category", SAMPLE_BY_CATEGORY)
    expect_chart(dashboard, "Budget vs Actual", SAMPLE_BY_CATEGORY, series="Actual Spend")
    expect_chart(
        dashboard, "Category Share",
        {"Utilities": 48.6, "Food & Drink": 22.7, "Transport": 11.0, "Subscriptions": 10.0, "Health & Wellness": 7.7},
    )
    expect_chart(dashboard, "Income vs Spend", {"2025-01": 3501.20}, series="Income")
    expect_chart(dashboard, "Income vs Spend", {"2025-01": 548.45}, series="Spend")
    expect_chart(
        dashboard, "Daily Spending",
        {"2": 45.30, "3": 9.99, "4": 14.20, "5": 18.50, "8": 23.10, "9": 15.98, "11": 3.98, "12": 145.00, "15": 22.40},
    )
    expect_chart(dashboard, "Daily Spending", {"4": 14.20, "5": 18.50}, series="Transport")
    expect_chart(
        dashboard, "Top Merchants",
        {
            "SINGAPORE POWER SERVICES": 145.00, "FAIRPRICE": 45.30, "WATSONS": 23.10, "FOOD PANDA": 22.40,
            "GRAB": 18.50, "NETFLIX.COM": 15.98, "COMFORT DELGRO TAXI": 14.20, "SPOTIFY P1D2E3F4": 9.99,
            "YOUTUBE PREMIUM": 3.98,
        },
    )
    eventually(
        dashboard, lambda: running_total(dashboard),
        {
            "2025-01-02": 45.30, "2025-01-03": 55.29, "2025-01-04": 69.49, "2025-01-05": 87.99, "2025-01-08": 111.09,
            "2025-01-09": 127.07, "2025-01-11": 131.05, "2025-01-12": 276.05, "2025-01-15": 298.45,
        },
    )

    # The bars are labelled with their values
    plots = dashboard.get_by_test_id("stPlotlyChart")
    expect(plots.filter(has_text="Spend by Category")).to_contain_text("SGD 145")
    expect(plots.filter(has_text="Category Share")).to_contain_text("48.6%")
    expect(plots.filter(has_text="Top Merchants")).to_contain_text("SGD 45")


# --- uploading ---------------------------------------------------------------


def test_an_uploaded_statement_is_added_and_saved(dashboard):
    upload(dashboard, FEBRUARY, success="5 new transactions")
    expect(dashboard.get_by_text("left out")).to_have_count(0)

    for visit in ("now", "the next time"):
        if visit == "the next time":
            reopen(dashboard)
        expect_text(dashboard, re.compile("Showing 12 expense transactions.*2025-01, 2025-02"))
        expect_top_row(dashboard, spent="SGD 1,870.45", income="SGD 4,001.20", net="SGD 2,130.75", merchants="11")
        expect_chart(dashboard, "Income vs Spend", {"2025-01": 3501.20, "2025-02": 500.00}, series="Income")
        expect_chart(dashboard, "Income vs Spend", {"2025-01": 548.45, "2025-02": 1322.00}, series="Spend")
        expect_chart(
            dashboard, "Spend by Category",
            {**SAMPLE_BY_CATEGORY, "Food & Drink": 1267.70, "Shopping": 80.00, "Uncategorised": 12.00},
        )


def test_uploading_a_file_that_was_already_imported_adds_nothing(dashboard):
    upload(dashboard, SAMPLE.read_bytes(), success="0 new transactions")
    expect_text(dashboard, "13 duplicates")
    expect_sample_top_row(dashboard)
    expect_text(dashboard, "13 total transactions")


def test_the_user_is_told_which_lines_were_left_out(dashboard):
    upload(
        dashboard,
        f"{HEADING}\n"
        "05/02/2025,CORNER SHOP,10.00,,POS\n"  # line 2
        "someday,BAD DATE,99.00,,POS\n"  # line 3
        "06/02/2025,CORNER SHOP,20.00,,POS\n"  # line 4
        "07/02/2025,BAD AMOUNT,ninety,,POS\n",  # line 5
        success="2 new transactions",
        warning="lines 3 and 5",
    )
    expect_top_row(dashboard, spent="SGD 578.45", income="SGD 3,501.20", net="SGD 2,922.75", merchants="10")


def test_a_rejected_file_changes_nothing_and_the_user_is_told_why(dashboard):
    for reason, content in {
        "Unsupported": "name,age\nAnn,30\n",
        "no transactions": f"{HEADING}\n05/02/2025,OPENING BALANCE,,,\n",
        "line 2": f"{HEADING}\nsomeday,SHOP,5.00,,POS\n",
        "Error": b"\x89PNG\r\n\x1a\n\x00\x00",
    }.items():
        upload(dashboard, content, error=reason)
        expect(dashboard.get_by_text("new transactions added")).to_have_count(0)
        reopen(dashboard)
        expect_sample_top_row(dashboard)
        expect_text(dashboard, "13 total transactions")


# --- filters -----------------------------------------------------------------


def test_the_month_filter_applies_to_the_whole_page(dashboard):
    upload(dashboard, FEBRUARY, success="5 new transactions")
    dashboard.get_by_role("button", name="Remove 2025-01").click()

    expect_top_row(dashboard, spent="SGD 1,322.00", income="SGD 500.00", net="SGD -822.00", merchants="3")
    expect_text(dashboard, "Showing 3 expense transactions")
    february = {"Food & Drink": 1200.00, "Shopping": 80.00, "Uncategorised": 12.00}
    expect_chart(dashboard, "Spend by Category", february)
    expect_chart(dashboard, "Budget vs Actual", february, series="Actual Spend")
    expect_chart(dashboard, "Category Share", {"Food & Drink": 92.9, "Shopping": 6.2, "Uncategorised": 0.9})
    expect_chart(dashboard, "Income vs Spend", {"2025-02": 500.00}, series="Income")
    expect_chart(dashboard, "Daily Spending", {"5": 1200.00, "10": 80.00, "12": 12.00})
    expect_chart(dashboard, "Top Merchants", {"FAIRPRICE": 1200.00, "QWERTY TRADING": 80.00, "MYSTERY PAYEE": 12.00})
    eventually(
        dashboard, lambda: running_total(dashboard),
        {"2025-02-05": 1200.00, "2025-02-10": 1280.00, "2025-02-12": 1292.00},
    )

    grid = open_log(dashboard).get_by_test_id("stDataFrame")
    search(dashboard, "fairprice")
    eventually(dashboard, lambda: column(grid, "Date"), ["2025-02-05"])


def test_the_category_filter_applies_to_the_spending_views(dashboard):
    dashboard.get_by_role("button", name="Remove Food & Drink").click()

    others = {k: v for k, v in SAMPLE_BY_CATEGORY.items() if k != "Food & Drink"}
    expect_chart(dashboard, "Spend by Category", others)
    expect_chart(dashboard, "Budget vs Actual", others, series="Actual Spend")
    # Money in and out is for the selected months, whatever the categories
    expect_top_row(dashboard, spent="SGD 548.45", income="SGD 3,501.20", net="SGD 2,952.75", merchants="7")

    open_log(dashboard)
    search(dashboard, "fairprice")
    expect_rows_shown(dashboard, 0)
    search(dashboard, "singapore power")
    expect_rows_shown(dashboard, 1)


def test_transfers_are_hidden_from_spending_until_switched_on(dashboard):
    expect_chart(dashboard, "Spend by Category", SAMPLE_BY_CATEGORY)
    dashboard.get_by_text("Include Transfers / PayNow").click()

    with_transfers = {**SAMPLE_BY_CATEGORY, "Transfers": 50.00, "Cash Withdrawals": 200.00}
    expect_chart(dashboard, "Spend by Category", with_transfers)
    expect_text(dashboard, "Showing 11 expense transactions")
    expect_top_row(dashboard, spent="SGD 548.45", income="SGD 3,501.20", net="SGD 2,952.75", merchants="11")

    dashboard.get_by_text("Include Transfers / PayNow").click()
    expect_chart(dashboard, "Spend by Category", SAMPLE_BY_CATEGORY)


def test_income_is_hidden_until_switched_on(dashboard):
    log = open_log(dashboard)
    search(dashboard, "credit")
    expect_rows_shown(dashboard, 0)

    dashboard.get_by_text("Include Income & Credits").click()
    expect_rows_shown(dashboard, 2)
    eventually(
        dashboard, lambda: column(log.get_by_test_id("stDataFrame"), "Merchant"),
        ["INTEREST CREDIT", "SALARY CREDIT JAN 2025"],
    )
    expect_chart(dashboard, "Spend by Category", SAMPLE_BY_CATEGORY)


def test_filters_that_leave_no_spending_say_so(dashboard):
    dashboard.get_by_role("button", name="Clear all").last.click()
    expect(dashboard.get_by_role("button", name="Remove Utilities")).to_have_count(0)
    dashboard.get_by_role("combobox", name="Categories").fill("Income")
    dashboard.get_by_role("option", name="Income").click()
    dashboard.keyboard.press("Escape")

    expect_text(dashboard, "Showing 0 expense transactions")
    expect_text(dashboard, "No expense data for selected filters")
    wait_until_loaded(dashboard)  # all the way down
    expect_top_row(dashboard, spent="SGD 548.45", income="SGD 3,501.20", net="SGD 2,952.75", merchants="0")


# --- the transaction log -----------------------------------------------------


def test_the_log_lists_the_details_newest_first(dashboard):
    grid = open_log(dashboard).get_by_test_id("stDataFrame")
    search(dashboard, "5264-7110")
    expect_rows_shown(dashboard, 8)
    eventually(
        dashboard, lambda: column(grid, "Date"),
        ["2025-01-15", "2025-01-11", "2025-01-09", "2025-01-08", "2025-01-05", "2025-01-04", "2025-01-03", "2025-01-02"],
    )
    fairprice = grid_rows(grid)[-1]
    assert fairprice["Merchant"] == "FAIRPRICE"
    assert float(fairprice["Amount (SGD)"]) == -45.30
    assert fairprice["Code"] == "POS"
    assert fairprice["Category"] == "Food & Drink"
    assert fairprice["Description"].startswith("FAIRPRICE XTRA JURONG SI SGP 02JAN")


def test_the_search_ignores_case_and_takes_the_text_as_typed(dashboard):
    grid = open_log(dashboard).get_by_test_id("stDataFrame")
    for typed, found in {
        "gRaB": ["GRAB"],
        "youtube premium": ["YOUTUBE PREMIUM"],  # only in the merchant name
        "jurong": ["FAIRPRICE"],  # only in the bank's description
        "google*you": ["YOUTUBE PREMIUM"],
        "paylah! : 9": ["TOP-UP TO PAYLAH! : 91234567 TF000000000"],
        ".": ["NETFLIX.COM"],  # a full stop is not "any letter"
        "netflix|grab": [],
        "(": [],
    }.items():
        search(dashboard, typed)
        expect_rows_shown(dashboard, len(found))
        eventually(dashboard, lambda: column(grid, "Merchant"), found)


def export(page: Page) -> list[dict[str, str]]:
    with page.expect_download() as download:
        page.get_by_role("button", name="Export to CSV").click()
    assert download.value.suggested_filename.endswith(".csv")
    with open(download.value.path(), newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def test_the_export_holds_the_transactions_in_the_log(dashboard):
    open_log(dashboard)
    dashboard.get_by_text("Include Transfers / PayNow").click()
    dashboard.get_by_text("Include Income & Credits").click()
    expect_rows_shown(dashboard, 13)

    exported = [(r["Date"], float(r["Amount (SGD)"]), r["Description"]) for r in export(dashboard)]
    with open(SAMPLE, newline="", encoding="utf-8") as f:
        sample = [
            (r["Transaction Date"], float(r["Deposit Amount"] or 0) - float(r["Withdrawal Amount"] or 0), r["Description"])
            for r in csv.DictReader(f)
        ]
    assert sorted(exported) == sorted(sample)

    search(dashboard, "spotify")
    expect_rows_shown(dashboard, 1)
    (spotify,) = export(dashboard)
    assert spotify["Merchant"] == "SPOTIFY P1D2E3F4"
    assert spotify["Category"] == "Subscriptions"
    assert spotify["Code"] == "MST"
    assert float(spotify["Amount (SGD)"]) == -9.99


def test_a_changed_category_applies_to_the_whole_merchant_and_is_saved(dashboard):
    upload(dashboard, FEBRUARY, success="5 new transactions")
    grid = open_log(dashboard).get_by_test_id("stDataFrame")
    search(dashboard, "fairprice")
    eventually(dashboard, lambda: column(grid, "Category"), ["Food & Drink", "Food & Drink"])

    choose_category(dashboard, "2025-02-05", "Donations")  # a category with no transactions yet
    save_categories(dashboard)

    for visit in ("now", "the next time"):
        if visit == "the next time":
            reopen(dashboard)
            open_log(dashboard)
        search(dashboard, "fairprice")
        eventually(dashboard, lambda: column(grid, "Category"), ["Donations", "Donations"])
        expect_chart(
            dashboard, "Spend by Category",
            {**SAMPLE_BY_CATEGORY, "Food & Drink": 22.40, "Donations": 1245.30, "Shopping": 80.00, "Uncategorised": 12.00},
        )


# --- uncategorised transactions ----------------------------------------------


def test_uncategorised_transactions_are_listed_until_they_get_a_category(dashboard):
    upload(
        dashboard,
        f"{HEADING}\n05/02/2025,MYSTERY PAYEE,12.00,,\n06/02/2025,MYSTERY PAYEE,8.50,,\n07/02/2025,WHO KNOWS,5.00,,\n",
        success="3 new transactions",
    )
    warning = dashboard.get_by_test_id("stAlertContentWarning").filter(has_text="uncategorised")
    expect(warning).to_contain_text("3 uncategorised transactions")
    expect(warning).to_contain_text("SGD -25.50")
    review = dashboard.get_by_test_id("stDataFrame").filter(has_text="Count")
    eventually(
        dashboard, lambda: [(r["merchant"], r["Count"], float(r["Total_SGD"])) for r in grid_rows(review)],
        [("MYSTERY PAYEE", "2", -20.50), ("WHO KNOWS", "1", -5.00)],
    )

    open_log(dashboard)
    choose_category(dashboard, "MYSTERY PAYEE", "Education")
    choose_category(dashboard, "WHO KNOWS", "Shopping")
    save_categories(dashboard)
    expect_text(dashboard, "All transactions are categorised")
    expect(warning).to_have_count(0)
    with_new = {**SAMPLE_BY_CATEGORY, "Education": 20.50, "Shopping": 5.00}
    expect_chart(dashboard, "Spend by Category", with_new)


# --- budgets -----------------------------------------------------------------


def test_budgets_are_saved_and_compared_with_spending(dashboard):
    no_limits = dict.fromkeys(SAMPLE_BY_CATEGORY, 0.0)
    eventually(dashboard, lambda: budget_limits(dashboard), no_limits)

    set_budget(dashboard, "Food & Drink", "250.5")
    save_budgets(dashboard)
    set_budget(dashboard, "Transport", "60")
    save_budgets(dashboard)

    limits = {**no_limits, "Food & Drink": 250.50, "Transport": 60.00}
    for visit in ("now", "the next time"):
        if visit == "the next time":
            reopen(dashboard)
        eventually(dashboard, lambda: budget_limits(dashboard), limits)
        expect_chart(dashboard, "Budget vs Actual", limits, series="Budget Limit")
        expect_chart(dashboard, "Budget vs Actual", SAMPLE_BY_CATEGORY, series="Actual Spend")


def test_the_budget_chart_multiplies_the_limit_by_the_months_shown(dashboard):
    set_budget(dashboard, "Food & Drink", "250.5")
    save_budgets(dashboard)
    upload(dashboard, FEBRUARY, success="5 new transactions")

    def limit_in_chart() -> float:
        return (chart(dashboard, "Budget vs Actual", "Budget Limit") or {}).get("Food & Drink")

    eventually(dashboard, limit_in_chart, 501.00)
    expect_text(dashboard.get_by_test_id("stPlotlyChart"), re.compile("Budget vs Actual.*2 months"))
    # The table still shows the monthly limit, and has a row for each new category
    eventually(
        dashboard, lambda: budget_limits(dashboard),
        {**dict.fromkeys(SAMPLE_BY_CATEGORY, 0.0), "Food & Drink": 250.50, "Shopping": 0.0, "Uncategorised": 0.0},
    )

    dashboard.get_by_role("button", name="Remove 2025-01").click()
    eventually(dashboard, limit_in_chart, 250.50)
