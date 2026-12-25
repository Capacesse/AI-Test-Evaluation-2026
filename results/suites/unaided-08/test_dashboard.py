"""
The running dashboard, used in a browser the way its owner uses it.

Each test starts its own dashboard with no database, so it first shows
bank_export_sample.csv. The tests wait until the page shows what is expected, however long the
computer takes, and fail with what it showed instead.

How the page is read:
- numbers are compared as numbers, so a change of currency sign or layout breaks nothing;
- a chart is read from the values that Plotly drew, found by the chart's `key` in app.py;
- a table is drawn on a canvas, so it is read from the copy it keeps for screen readers.
"""

import csv
import re
import sqlite3
import time
from contextlib import closing
from io import BytesIO

import pytest
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import expect

from core.loader import build_code_cache, initialise_schema, load_transactions
from core.transformer import extract, transform

FIRST_LOAD = 90_000     # Milliseconds. A cold start can be slow.
PATIENCE = 30_000

HEADING = "Transaction Date,Description,Withdrawal Amount,Deposit Amount,Transaction Code"

# A second month, to upload on top of the sample. Netflix is in the sample too.
FEBRUARY = [
    "05/02/2025,Kopitiam,25.00,,POS",
    "10/02/2025,John Tan,50.00,,ICT",
    "11/02/2025,John Tan,,60.00,ICT",
    "20/02/2025,NETFLIX.COM SI SGP 20FEB 5264-7110-0000-0000 000000,15.50,,MST",
    '25/02/2025,Ikea,"1,010.00",,POS',
]

SAMPLE_BY_CATEGORY = {
    "Utilities": 145.00,
    "Food & Drink": 67.70,
    "Transport": 32.70,
    "Subscriptions": 29.95,
    "Health & Wellness": 23.10,
}

MESSAGES = "[data-testid=stAlert], [data-testid=stToast]"

READ_CHART = """chart => chart._fullData.map(trace => {
    const x = Array.from(trace.x || []), y = Array.from(trace.y || []);
    const [labels, values] = trace.orientation === 'h' ? [y, x] : [x, y];
    return {series: trace.name || '', labels: labels.map(String), values};
})"""

READ_TABLE = """table => {
    const text = cells => [...cells].map(cell => cell.textContent);
    const names = text(table.querySelectorAll('[role=columnheader]'));
    return [...table.querySelectorAll('tbody [role=row]')]
        .map(row => text(row.querySelectorAll('[role=gridcell]')))
        .filter(cells => cells.some(cell => cell))      // An empty table has one blank row
        .map(cells => Object.fromEntries(names.map((name, i) => [name, cells[i]])));
}"""


READ_SELECTION = """table => {
    const cell = table.querySelector('[role=gridcell][aria-selected=true]');
    if (!cell) return null;
    const row = cell.closest('[role=row]');
    return [row.getAttribute('aria-rowindex') - 2, cell.getAttribute('aria-colindex') - 1];
}"""


class Dashboard:
    def __init__(self, page, url):
        self.page = page
        self.url = url
        self.sidebar = page.get_by_test_id("stSidebar")
        self.log = page.get_by_test_id("stExpander").get_by_test_id("stDataFrame")
        self.budgets = page.locator(".st-key-budget_editor").get_by_test_id("stDataFrame")

    def open(self):
        """Load the page as a new visitor: only what was saved is still there."""
        self.page.goto(self.url)
        expect(self.budgets).to_be_visible(timeout=FIRST_LOAD)
        self.wait_until_idle()

    def wait_until_idle(self):
        self.page.locator('[data-testid="stApp"][data-test-script-state="notRunning"]').wait_for()

    def shows(self, read, expected):
        """Wait until read() returns the expected value."""
        deadline = time.monotonic() + PATIENCE / 1000
        while True:
            try:
                seen = read()
            except (PlaywrightError, LookupError, ValueError, AssertionError) as error:
                seen = error    # The page was only half drawn
            if seen == expected or time.monotonic() > deadline:
                break
            self.page.wait_for_timeout(100)
        assert seen == expected

    def message(self, pattern):
        return self.page.locator(MESSAGES).filter(has_text=re.compile(pattern, re.IGNORECASE))

    def says(self, pattern):
        """Wait for a message to the user, and check that it does not vanish at once."""
        message = self.message(pattern).first
        expect(message).to_be_visible()
        self.wait_until_idle()
        self.page.wait_for_timeout(300)
        expect(message).to_be_visible()

    # Reading the page

    def totals(self):
        """The top row: spent, income, net flow and merchants."""
        return [
            self.number(name)
            for name in ("Total Spent", "Total Income", "Net Flow", "Unique Merchants")
        ]

    def number(self, metric):
        box = self.page.get_by_test_id("stMetric").filter(has_text=metric)
        text = box.get_by_test_id("stMetricValue").inner_text(timeout=1000)
        return float(re.sub(r"[^\d.-]", "", text))

    def chart(self, key):
        """What a chart shows, as {(series, label): value}."""
        plot = self.page.locator(f".st-key-{key} .js-plotly-plot")
        return {
            (trace["series"], label): round(value, 2)
            for trace in plot.evaluate(READ_CHART, timeout=1000)
            for label, value in zip(trace["labels"], trace["values"], strict=True)
        }

    def bars(self, key):
        """What a chart shows, as {label: value}, for a chart with one value for each label."""
        points = self.chart(key)
        labels = [label for _, label in points]
        assert len(labels) == len(set(labels))
        return {label: value for (_, label), value in points.items()}

    def rows(self, table):
        return table.locator("table[role=grid]").evaluate(READ_TABLE, timeout=1000)

    def column(self, table, name):
        return [row[name] for row in self.rows(table)]

    def row_count(self, table):
        """How many rows a table has, with the ones that need scrolling."""
        count = table.locator("table[role=grid]").get_attribute("aria-rowcount", timeout=1000)
        return int(count) - 1       # The heading is a row too

    def limits(self):
        """The budget table, as {category: monthly limit}."""
        rows = [list(row.values()) for row in self.rows(self.budgets)]
        return {category: float(limit or 0) for category, limit in rows if category}

    # Using the page

    def upload(self, *lines, name, heading=HEADING):
        """Upload a statement. Open the page again before a second one."""
        # The button must appear for this file, and not be there from an earlier one.
        expect(self.process_button()).to_have_count(0)
        uploader = self.page.get_by_test_id("stFileUploader")
        uploader.locator("input[type=file]").set_input_files({
            "name": name, "mimeType": "text/csv",
            "buffer": ("\n".join([heading, *lines]) + "\n").encode("utf-8"),
        })
        self.process_button().click()

    def process_button(self):
        return self.sidebar.get_by_role("button", name=re.compile("process", re.IGNORECASE))

    def remove_filter(self, value):
        self.sidebar.get_by_role("button", name=f"Remove {value}", exact=True).click()

    def switch(self, name, on=True):
        box = self.page.get_by_role("checkbox", name=re.compile(name, re.IGNORECASE))
        self.sidebar.locator("label").filter(has=box).click(position={"x": 8, "y": 8})
        expect(box).to_be_checked(checked=on)

    def open_log(self):
        if not self.log.is_visible():
            self.page.get_by_test_id("stExpander").locator("summary").click()
        expect(self.log).to_be_visible()

    def search(self, text):
        box = self.page.get_by_test_id("stExpander").get_by_role("textbox").first
        box.fill(text)
        box.press("Enter")

    def export(self):
        with self.page.expect_download() as download:
            self.page.get_by_role("button", name=re.compile("export", re.IGNORECASE)).click()
        with open(download.value.path(), newline="", encoding="utf-8") as file:
            return list(csv.DictReader(file))

    def edit(self, table, row, column, value):
        """Type a value in a table's cell, and press Enter. Rows count from 0."""
        editor = self.page.locator("#portal input").first
        for _ in range(5):      # A table that is redrawn meanwhile can drop what was typed
            self.wait_until_idle()
            table.scroll_into_view_if_needed()
            self.select(table, row, column)
            self.page.keyboard.press("Enter")
            try:
                editor.press("ControlOrMeta+a", timeout=3000)
                editor.press_sequentially(value, timeout=3000)
                editor.press("Enter", timeout=3000)
                for _ in range(30):
                    if self.column(table, column)[row] == value:
                        return
                    self.page.wait_for_timeout(100)
            except (PlaywrightError, LookupError):
                continue
        self.shows(lambda: self.column(table, column)[row], value)

    def select(self, table, row, column):
        """Click on a table, then walk to a cell with the arrow keys."""
        heading = table.get_by_role("columnheader", name=column, exact=True, include_hidden=True)
        target = (row, int(heading.get_attribute("aria-colindex")) - 1)
        surface = table.locator(".dvn-scroller")
        for _ in range(60):
            at = table.evaluate(READ_SELECTION)
            if at is None:
                surface.click(position={"x": surface.bounding_box()["width"] / 2, "y": 52})
            elif at[0] != target[0]:
                self.page.keyboard.press("ArrowDown" if at[0] < target[0] else "ArrowUp")
            elif at[1] != target[1]:
                self.page.keyboard.press("ArrowRight" if at[1] < target[1] else "ArrowLeft")
            else:
                return
            self.page.wait_for_timeout(300)     # The selection is shown a moment later
        raise AssertionError(f"Could not select {column} in row {row}")


@pytest.fixture
def dashboard(page, app_url):
    page.set_default_timeout(PATIENCE)
    expect.set_options(timeout=PATIENCE)
    result = Dashboard(page, app_url)
    result.open()
    yield result
    expect(page.get_by_test_id("stException")).to_have_count(0)


# ── First start ──────────────────────────────────────────────────────────────


def test_first_start_shows_the_sample_statement(dashboard, tmp_path):
    expect(dashboard.page.get_by_text("Personal Finance Tracker").first).to_be_visible()
    dashboard.shows(dashboard.totals, [548.45, 3501.20, 2952.75, 9])
    assert (tmp_path / "finance.db").exists()

    dashboard.open_log()
    dashboard.shows(
        lambda: dashboard.column(dashboard.log, "Merchant"),
        [
            "FOOD PANDA", "SINGAPORE POWER SERVICES", "YOUTUBE PREMIUM", "ATM CASH WITHDRAWAL",
            "NETFLIX.COM", "WATSONS", "TOP-UP TO PAYLAH! : 91234567 TF000000000", "GRAB",
            "COMFORT DELGRO TAXI", "SPOTIFY P1D2E3F4", "FAIRPRICE",
        ],
    )


def test_seven_charts_show_the_sample_statement(dashboard):
    expect(dashboard.page.locator(".js-plotly-plot")).to_have_count(7)
    dashboard.shows(lambda: dashboard.bars("category_chart"), SAMPLE_BY_CATEGORY)
    dashboard.shows(
        lambda: {name: round(share, 1) for name, share in dashboard.bars("share_chart").items()},
        {
            "Utilities": 48.6, "Food & Drink": 22.7, "Transport": 11.0,
            "Subscriptions": 10.0, "Health & Wellness": 7.7,
        },
    )
    dashboard.shows(
        lambda: dashboard.bars("merchants_chart"),
        {
            "SINGAPORE POWER SERVICES": 145.00, "FAIRPRICE": 45.30, "WATSONS": 23.10,
            "FOOD PANDA": 22.40, "GRAB": 18.50, "NETFLIX.COM": 15.98,
            "COMFORT DELGRO TAXI": 14.20, "SPOTIFY P1D2E3F4": 9.99, "YOUTUBE PREMIUM": 3.98,
        },
    )
    dashboard.shows(
        lambda: dashboard.chart("daily_chart"),
        {
            ("Food & Drink", "2"): 45.30, ("Food & Drink", "15"): 22.40,
            ("Subscriptions", "3"): 9.99, ("Subscriptions", "9"): 15.98,
            ("Subscriptions", "11"): 3.98,
            ("Transport", "4"): 14.20, ("Transport", "5"): 18.50,
            ("Health & Wellness", "8"): 23.10,
            ("Utilities", "12"): 145.00,
        },
    )
    # Income against everything that left the account, transfers too
    dashboard.shows(
        lambda: dashboard.chart("income_chart"),
        {("Income", "2025-01"): 3501.20, ("Spend", "2025-01"): 548.45},
    )
    dashboard.shows(
        lambda: dashboard.chart("budget_chart"),
        {("Actual Spend", name): spent for name, spent in SAMPLE_BY_CATEGORY.items()}
        | {("Budget Limit", name): 0.0 for name in SAMPLE_BY_CATEGORY},
    )
    dashboard.shows(
        lambda: {day[:10]: total for day, total in dashboard.bars("cumulative_chart").items()},
        {
            "2025-01-02": 45.30, "2025-01-03": 55.29, "2025-01-04": 69.49, "2025-01-05": 87.99,
            "2025-01-08": 111.09, "2025-01-09": 127.07, "2025-01-11": 131.05,
            "2025-01-12": 276.05, "2025-01-15": 298.45,
        },
    )


def test_existing_database_is_used_and_not_replaced(page, app_url, tmp_path):
    """The dashboard has started, but it looks for a database when the page is opened."""
    statement = "\n".join([HEADING, *FEBRUARY]).encode()
    with closing(sqlite3.connect(tmp_path / "finance.db")) as conn:
        initialise_schema(conn)
        load_transactions(conn, transform(extract(BytesIO(statement))), build_code_cache(conn))
        conn.commit()
    dashboard = Dashboard(page, app_url)
    dashboard.open()
    dashboard.shows(dashboard.totals, [1100.50, 60.00, -1040.50, 3])


def test_database_without_transactions_is_explained(page, app_url, tmp_path):
    with closing(sqlite3.connect(tmp_path / "finance.db")) as conn:
        initialise_schema(conn)
    page.goto(app_url)
    message = page.locator(MESSAGES).filter(has_text=re.compile("no transactions", re.IGNORECASE))
    expect(message).to_be_visible(timeout=FIRST_LOAD)
    expect(page.get_by_test_id("stException")).to_have_count(0)


# ── Uploading ────────────────────────────────────────────────────────────────


def test_upload_adds_the_new_transactions_once(dashboard):
    dashboard.upload(*FEBRUARY, name="february.csv")
    dashboard.says(r"\b5\b.*\b0\b")
    dashboard.shows(dashboard.totals, [1648.95, 3561.20, 1912.25, 11])

    dashboard.process_button().click()
    dashboard.says(r"\b0\b.*\b5\b")
    dashboard.shows(dashboard.totals, [1648.95, 3561.20, 1912.25, 11])

    # The same rows in a later statement, for a new visitor
    dashboard.open()
    dashboard.shows(dashboard.totals, [1648.95, 3561.20, 1912.25, 11])
    dashboard.upload(*FEBRUARY, "01/03/2025,Ikea,2.00,,POS", name="march.csv")
    dashboard.says(r"\b1\b.*\b5\b")
    dashboard.shows(dashboard.totals, [1650.95, 3561.20, 1910.25, 11])


def test_upload_names_the_lines_that_were_left_out(dashboard):
    dashboard.upload(
        "05/02/2025,Kopitiam,25.00,,POS",
        "someday,Kopitiam,1000.00,,POS",        # Line 3
        "06/02/2025,Kopitiam,5.00,,POS",
        "07/02/2025,Kopitiam,a lot,,POS",       # Line 5
        name="february.csv",
    )
    dashboard.says(r"lines? 3 and 5\b")
    dashboard.says(r"\b2 new\b")
    dashboard.shows(dashboard.totals, [578.45, 3501.20, 2922.75, 10])


def test_rejected_upload_says_why_and_changes_nothing(dashboard):
    dashboard.upload("Ann,30", heading="Name,Age", name="people.csv")
    dashboard.says("unsupported|not supported")

    dashboard.open()
    dashboard.upload("05/02/2025,Kopitiam,,,POS", name="empty.csv")
    dashboard.says("no transactions")

    dashboard.open()
    dashboard.shows(dashboard.totals, [548.45, 3501.20, 2952.75, 9])


def test_unknown_merchants_are_listed_for_review(dashboard):
    dashboard.upload("05/02/2025,Mystery Place,7.25,,", name="february.csv")
    dashboard.says(r"\b1\b.*uncategorised")
    review = dashboard.page.get_by_test_id("stDataFrame").first
    dashboard.shows(lambda: "MYSTERY PLACE" in dashboard.rows(review)[0].values(), True)
    dashboard.shows(
        lambda: dashboard.bars("category_chart"), SAMPLE_BY_CATEGORY | {"Uncategorised": 7.25}
    )


# ── Filters ──────────────────────────────────────────────────────────────────


def test_month_filter_changes_the_whole_page(dashboard):
    dashboard.upload(*FEBRUARY, name="february.csv")
    dashboard.shows(
        lambda: dashboard.chart("income_chart"),
        {
            ("Income", "2025-01"): 3501.20, ("Spend", "2025-01"): 548.45,
            ("Income", "2025-02"): 60.00, ("Spend", "2025-02"): 1100.50,
        },
    )

    dashboard.remove_filter("2025-01")
    dashboard.shows(dashboard.totals, [1100.50, 60.00, -1040.50, 3])
    february = {"Shopping": 1010.00, "Food & Drink": 25.00, "Subscriptions": 15.50}
    dashboard.shows(lambda: dashboard.bars("category_chart"), february)
    dashboard.shows(
        lambda: dashboard.chart("income_chart"),
        {("Income", "2025-02"): 60.00, ("Spend", "2025-02"): 1100.50},
    )
    dashboard.shows(
        lambda: dashboard.chart("daily_chart"),
        {("Food & Drink", "5"): 25.00, ("Subscriptions", "20"): 15.50, ("Shopping", "25"): 1010.00},
    )
    dashboard.shows(
        lambda: dashboard.bars("merchants_chart"),
        {"IKEA": 1010.00, "KOPITIAM": 25.00, "NETFLIX.COM": 15.50},
    )
    dashboard.shows(
        lambda: list(dashboard.bars("cumulative_chart").values()), [25.00, 40.50, 1050.50]
    )
    dashboard.open_log()
    dashboard.shows(
        lambda: dashboard.column(dashboard.log, "Merchant"),
        ["IKEA", "NETFLIX.COM", "JOHN TAN", "KOPITIAM"],
    )


def test_category_filter_changes_the_spending_views(dashboard):
    dashboard.remove_filter("Food & Drink")
    rest = {name: spent for name, spent in SAMPLE_BY_CATEGORY.items() if name != "Food & Drink"}
    dashboard.shows(lambda: dashboard.bars("category_chart"), rest)
    # The money totals are for the months; the merchants are the ones in view
    dashboard.shows(dashboard.totals, [548.45, 3501.20, 2952.75, 7])
    dashboard.open_log()
    dashboard.shows(lambda: dashboard.row_count(dashboard.log), 9)
    assert "Food & Drink" not in dashboard.column(dashboard.log, "Category")


def test_transfers_are_in_the_spending_views_only_when_switched_on(dashboard):
    dashboard.shows(lambda: dashboard.bars("category_chart"), SAMPLE_BY_CATEGORY)

    dashboard.switch("transfers")
    dashboard.shows(
        lambda: dashboard.bars("category_chart"),
        SAMPLE_BY_CATEGORY | {"Cash Withdrawals": 200.00, "Transfers": 50.00},
    )
    dashboard.shows(dashboard.totals, [548.45, 3501.20, 2952.75, 11])

    dashboard.switch("transfers", on=False)
    dashboard.shows(lambda: dashboard.bars("category_chart"), SAMPLE_BY_CATEGORY)


def test_income_is_in_the_log_only_when_switched_on(dashboard):
    dashboard.open_log()
    dashboard.shows(lambda: dashboard.row_count(dashboard.log), 11)

    dashboard.switch("income")
    dashboard.shows(lambda: dashboard.row_count(dashboard.log), 13)
    dashboard.search("credit")
    dashboard.shows(
        lambda: [
            (row["Merchant"], float(row["Amount (SGD)"])) for row in dashboard.rows(dashboard.log)
        ],
        [("INTEREST CREDIT", 1.20), ("SALARY CREDIT JAN 2025", 3500.00)],
    )
    # Income is never drawn as spending
    dashboard.shows(lambda: dashboard.bars("category_chart"), SAMPLE_BY_CATEGORY)


def test_page_still_works_when_nothing_was_spent(dashboard):
    for name in [*SAMPLE_BY_CATEGORY, "Cash Withdrawals", "Transfers"]:
        dashboard.remove_filter(name)
    dashboard.shows(dashboard.totals, [548.45, 3501.20, 2952.75, 0])
    dashboard.shows(lambda: dashboard.chart("category_chart"), {})
    expect(dashboard.page.locator(".js-plotly-plot")).to_have_count(7)
    expect(dashboard.budgets).to_be_visible()


# ── The transaction log ──────────────────────────────────────────────────────


def test_search_finds_text_as_typed_in_any_case(dashboard):
    def found():
        return dashboard.column(dashboard.log, "Merchant")

    dashboard.open_log()
    dashboard.shows(lambda: dashboard.row_count(dashboard.log), 11)

    for text, merchants in {
        "netflix": ["NETFLIX.COM"],
        "FAIRprice": ["FAIRPRICE"],
        "youtube premium": ["YOUTUBE PREMIUM"],     # Only in the merchant's name
        "gpc-0000": ["GRAB"],                       # Only in the bank's description
        "fp*food": ["FOOD PANDA"],                  # Signs that mean something in a pattern
        ".": ["NETFLIX.COM"],
        "(": [],
        "grab|netflix": [],
    }.items():
        dashboard.search(text)
        dashboard.shows(found, merchants)

    dashboard.search("")
    dashboard.shows(lambda: dashboard.row_count(dashboard.log), 11)


def test_export_holds_what_the_log_shows(dashboard):
    dashboard.open_log()
    dashboard.shows(lambda: dashboard.row_count(dashboard.log), 11)
    exported = dashboard.export()
    assert len(exported) == 11
    assert sum(float(row["Amount (SGD)"]) for row in exported) == pytest.approx(-548.45)

    dashboard.search("netflix")
    dashboard.shows(lambda: dashboard.row_count(dashboard.log), 1)
    [row] = dashboard.export()
    assert float(row.pop("Amount (SGD)")) == -15.98
    assert row == {
        "Date": "2025-01-09",
        "Code": "MST",
        "Merchant": "NETFLIX.COM",
        "Category": "Subscriptions",
        "Description": "NETFLIX.COM SI SGP 09JAN 5264-7110-0000-0000 000000",
    }


def test_changing_a_category_changes_the_merchant_for_good(dashboard):
    def categories():
        return dashboard.column(dashboard.log, "Category")

    dashboard.upload(*FEBRUARY, name="february.csv")
    dashboard.says(r"\b5\b")
    dashboard.open_log()
    dashboard.search("netflix")
    dashboard.shows(categories, ["Subscriptions", "Subscriptions"])

    dashboard.edit(dashboard.log, 0, "Category", "Entertainment")
    dashboard.page.get_by_role("button", name=re.compile("save category", re.IGNORECASE)).click()
    dashboard.says(r"categor.*\b(updated|saved|changed)\b")
    dashboard.shows(categories, ["Entertainment", "Entertainment"])

    spending = {
        "Shopping": 1010.00, "Utilities": 145.00, "Food & Drink": 92.70, "Transport": 32.70,
        "Entertainment": 31.48, "Health & Wellness": 23.10, "Subscriptions": 13.97,
    }
    dashboard.shows(lambda: dashboard.bars("category_chart"), spending)

    dashboard.open()
    dashboard.shows(lambda: dashboard.bars("category_chart"), spending)


# ── Budgets ──────────────────────────────────────────────────────────────────


def test_budget_is_saved_and_compared_for_the_months_shown(dashboard):
    nothing_saved = {name: 0.0 for name in SAMPLE_BY_CATEGORY}
    dashboard.shows(dashboard.limits, nothing_saved)

    row = list(dashboard.limits()).index("Transport")
    dashboard.edit(dashboard.budgets, row, "Monthly Limit (SGD)", "20.5")
    dashboard.page.get_by_role("button", name=re.compile("save budget", re.IGNORECASE)).click()
    saved = r"budget.*\b(updated|saved)\b"
    dashboard.says(saved)

    def transport():
        points = dashboard.chart("budget_chart")
        return points["Actual Spend", "Transport"], points["Budget Limit", "Transport"]

    dashboard.shows(transport, (32.70, 20.50))

    # The message is about that one save, so it goes away at the next change
    dashboard.switch("transfers")
    expect(dashboard.message(saved)).to_have_count(0)

    dashboard.open()
    dashboard.shows(dashboard.limits, nothing_saved | {"Transport": 20.5})
    dashboard.shows(transport, (32.70, 20.50))

    # Two months are shown: twice the limit in the chart, but not in the table
    dashboard.upload(*FEBRUARY, name="february.csv")
    dashboard.shows(transport, (32.70, 41.00))
    dashboard.shows(dashboard.limits, nothing_saved | {"Transport": 20.5, "Shopping": 0.0})

    dashboard.remove_filter("2025-02")
    dashboard.shows(transport, (32.70, 20.50))
