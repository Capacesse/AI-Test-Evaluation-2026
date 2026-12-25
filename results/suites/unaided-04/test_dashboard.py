"""
The running dashboard, used in a real browser the way its owner uses it.

Each test starts its own server with its own database, so tests cannot affect each other.
The page updates a moment after each click, so checks wait for the expected result.
"""

import csv
import re
import sqlite3

import pytest
from playwright.sync_api import expect

from core.bootstrap import ensure_database

DBS = "Transaction Date,Description,Withdrawal Amount,Deposit Amount,Transaction Code"

STATEMENT = """\
05/01/2025,FAIRPRICE XTRA JURONG SI SGP 04JAN 5264-7110-0000-0000,100.00,,POS
12/01/2025,GOOGLE*YOUTUBEPREMIUM G. SGP 11JAN 5264-7110-0000-0000,9.99,,MST
20/01/2025,ATM CASH WITHDRAWAL,200.00,,AWL
25/01/2025,SALARY CREDIT JAN,,3000.00,IBG
03/02/2025,FAIRPRICE XTRA JURONG SI SGP 02FEB 5264-7110-0000-0000,50.25,,POS
12/02/2025,GRAB* GPC-000000000000 SI SGP 11FEB 5264-7110-0000-0000,7.50,,
14/02/2025,PAYNOW AH SENG,40.00,,ICT
09/03/2025,MYSTERY MART (BEDOK),3.00,,
"""

READ_CHARTS = """
() => [...document.querySelectorAll('.js-plotly-plot')].map(plot => ({
    title: (plot.layout?.title?.text || '').replace(/<[^>]*>/g, ''),
    note: (plot.layout?.annotations || []).map(a => a.text).join(' '),
    series: (plot._fullData || []).map(s => ({
        name: s.name,
        labels: Array.from((s.orientation === 'h' ? s.y : s.x) || []),
        values: Array.from((s.orientation === 'h' ? s.x : s.y) || []),
        text: Array.isArray(s.text) ? s.text : [],
    })),
}))
"""

READ_GRID = """
grid => [...grid.querySelectorAll('tbody tr')].map(
    row => [...row.querySelectorAll('[role=gridcell]')].map(cell => cell.textContent))
"""


class Dashboard:
    """What the owner can see and do on the page."""

    def __init__(self, page, url):
        self.page = page
        self.url = url

    def open(self):
        self.page.goto(self.url)
        self.wait_until(lambda: min(len(self.charts()), 7), 7, seconds=30)

    def wait_until(self, read, expected, seconds=15):
        """Wait until read() returns the expected value, and fail with the difference if not."""
        def attempt():
            try:
                return read()
            except LookupError as not_there_yet:
                return not_there_yet

        for _ in range(seconds * 10):
            if attempt() == expected:
                return
            self.page.wait_for_timeout(100)
        assert attempt() == expected

    # The top row

    def shows_totals(self, spent, income, net, merchants):
        for name, value in [("Total Spent", spent), ("Total Income", income),
                            ("Net Flow", net), ("Unique Merchants", merchants)]:
            metric = self.page.get_by_test_id("stMetric").filter(has_text=name)
            expect(metric.get_by_test_id("stMetricValue")).to_have_text(value)

    # Charts

    def charts(self):
        return self.page.evaluate(READ_CHARTS)

    def chart(self, title):
        """The chart as {(series, label): value}. Dates are cut to the day."""
        return {
            (series["name"], label[:10] if "Running" in title else label): round(value, 2)
            for chart in self.charts() if title in chart["title"]
            for series in chart["series"]
            for label, value in zip(series["labels"], series["values"])
        }

    def bars(self, title):
        """The chart as {label: value}, for charts with one bar for each label."""
        return {label: value for (_, label), value in self.chart(title).items()}

    def bar_text(self, title):
        """What is written next to each bar."""
        return {
            label: text
            for chart in self.charts() if title in chart["title"]
            for series in chart["series"]
            for label, text in zip(series["labels"], series["text"])
        }

    def limits(self):
        chart = self.chart("Budget vs Actual")
        return {label: value for (name, label), value in chart.items() if "Limit" in name}

    # The sidebar

    def filter(self, name):
        return self.page.get_by_test_id("stMultiSelect").filter(has_text=name)

    def deselect(self, name, *options):
        for option in options:
            button = self.filter(name).get_by_role("button", name=f"Remove {option}")
            button.click()
            expect(button).to_have_count(0)

    def switch(self, name):
        self.page.get_by_test_id("stCheckbox").filter(has_text=name).locator("label").click()

    def upload(self, content, name="statement.csv"):
        self.page.locator("input[type=file]").set_input_files(
            files=[{"name": name, "mimeType": "text/csv", "buffer": content.encode()}]
        )
        self.page.get_by_role("button", name="Process New Transactions").click()

    # Messages

    def message(self, kind, text):
        """A message box: kind is Success, Warning or Error, and text is a pattern in any case."""
        return self.page.get_by_test_id(f"stAlertContent{kind}").filter(
            has_text=re.compile(text, re.IGNORECASE)
        )

    # Tables

    def open_log(self):
        self.page.get_by_text("Full Transaction Log").click()
        return self.page.get_by_test_id("stExpander").get_by_test_id("stDataFrame")

    def rows(self, grid):
        """The text in the cells of a table. A table with no rows has nothing to read."""
        table = grid.locator("table")
        return table.first.evaluate(READ_GRID) if table.count() else []

    def log_rows(self, log):
        """The log as (date, amount, category) in the order shown."""
        return [(row[0], float(row[1]), row[4]) for row in self.rows(log) if len(row) == 6]

    def search(self, text):
        box = self.page.get_by_placeholder("e.g. Grab")
        box.fill(text)
        box.press("Enter")

    def edit(self, grid, find, column, value):
        """Type a value into one cell of the row that has the text `find`."""
        cell = grid.locator("[role=gridcell]").get_by_text(find, exact=True).first
        cell.wait_for(state="attached")
        row = int(cell.get_attribute("data-testid").rsplit("-", 1)[1])
        grid.locator("canvas").first.focus()
        for key in ["Control+Home", *["ArrowRight"] * column, *["ArrowDown"] * row, "Enter"]:
            self.page.keyboard.press(key)
        editor = self.page.locator("#portal input")
        editor.fill(value)
        editor.press("Enter")
        expect(editor).to_have_count(0)
        self.wait_until(lambda: self.rows(grid)[row][column], value)

    @property
    def budget_table(self):
        return self.page.get_by_test_id("stDataFrame").last

    def budgets(self):
        return {row[0]: float(row[1]) for row in self.rows(self.budget_table) if len(row) == 2}


@pytest.fixture
def first_visit(page, app_url):
    """The dashboard before anyone has opened it: there is no database yet."""
    expect.set_options(timeout=15_000)
    yield Dashboard(page, app_url)
    expect(page.get_by_test_id("stException")).to_have_count(0)


@pytest.fixture
def dashboard(first_visit, tmp_path):
    """The dashboard, open, with STATEMENT already imported."""
    csv_file = tmp_path / "statement.csv"
    csv_file.write_text(f"{DBS}\n{STATEMENT}", encoding="utf-8")
    ensure_database(str(tmp_path / "finance.db"), sample_csv=csv_file)
    first_visit.open()
    return first_visit


# --- What the page shows -------------------------------------------------------------


def test_the_first_visit_shows_the_sample_statement(first_visit):
    first_visit.open()

    expect(first_visit.page.get_by_text("Personal Finance Tracker")).to_be_visible()
    first_visit.shows_totals("SGD 548.45", "SGD 3,501.20", "SGD 2,952.75", "9")
    assert first_visit.bars("Spend by Category") == {
        "Utilities": 145.00, "Food & Drink": 67.70, "Transport": 32.70,
        "Subscriptions": 29.95, "Health & Wellness": 23.10,
    }
    expect(first_visit.message("Success", "All transactions are categorised")).to_be_visible()


def test_the_top_row_and_the_seven_charts_agree_with_the_statement(dashboard):
    assert len(dashboard.charts()) == 7
    dashboard.shows_totals("SGD 410.74", "SGD 3,000.00", "SGD 2,589.26", "4")
    expect(dashboard.page.get_by_text("5 expense transactions")).to_be_visible()

    by_category = {"Food & Drink": 150.25, "Subscriptions": 9.99, "Transport": 7.50,
                   "Uncategorised": 3.00}
    assert dashboard.bars("Spend by Category") == by_category
    assert dashboard.chart("Budget vs Actual") == {
        **{("Actual Spend", category): spent for category, spent in by_category.items()},
        **{("Budget Limit", category): 0 for category in by_category},
    }
    assert dashboard.bars("Category Share") == {
        "Food & Drink": 88.0, "Subscriptions": 5.9, "Transport": 4.4, "Uncategorised": 1.8,
    }
    assert dashboard.chart("Income vs Spend") == {
        ("Income", "2025-01"): 3000, ("Spend", "2025-01"): 309.99,
        ("Spend", "2025-02"): 97.75, ("Spend", "2025-03"): 3.00,
    }
    assert dashboard.chart("Daily Spending") == {
        ("Food & Drink", 3): 50.25, ("Food & Drink", 5): 100.00, ("Subscriptions", 12): 9.99,
        ("Transport", 12): 7.50, ("Uncategorised", 9): 3.00,
    }
    assert dashboard.bars("Top Merchants") == {
        "FAIRPRICE": 150.25, "YOUTUBE PREMIUM": 9.99, "GRAB": 7.50, "MYSTERY MART (BEDOK)": 3.00,
    }
    assert dashboard.bars("Running Spend Total") == {
        "2025-01-05": 100.00, "2025-01-12": 109.99, "2025-02-03": 160.24,
        "2025-02-12": 167.74, "2025-03-09": 170.74,
    }


def test_the_text_next_to_a_bar_belongs_to_that_bar(dashboard):
    assert dashboard.bar_text("Spend by Category") == {
        "Food & Drink": "SGD 150", "Subscriptions": "SGD 10", "Transport": "SGD 8",
        "Uncategorised": "SGD 3",
    }
    assert dashboard.bar_text("Category Share") == {
        "Food & Drink": "88.0%", "Subscriptions": "5.9%", "Transport": "4.4%",
        "Uncategorised": "1.8%",
    }
    assert dashboard.bar_text("Top Merchants") == {
        "FAIRPRICE": "SGD 150", "YOUTUBE PREMIUM": "SGD 10", "GRAB": "SGD 8",
        "MYSTERY MART (BEDOK)": "SGD 3",
    }


def test_uncategorised_transactions_are_pointed_out(dashboard):
    expect(dashboard.message("Warning", r"1 uncategorised.*SGD -3\.00")).to_be_visible()

    review = dashboard.page.get_by_test_id("stDataFrame").first
    dashboard.wait_until(lambda: dashboard.rows(review), [["MYSTERY MART (BEDOK)", "1", "-3"]])


def test_a_database_without_transactions_is_explained(first_visit, tmp_path):
    ensure_database(str(tmp_path / "finance.db"))
    conn = sqlite3.connect(tmp_path / "finance.db")
    conn.execute("DELETE FROM Transactions")
    conn.commit()
    conn.close()

    first_visit.page.goto(first_visit.url)

    expect(first_visit.message("Error", "no transactions")).to_be_visible()


# --- Filters -------------------------------------------------------------------------


def test_choosing_months_changes_every_figure(dashboard):
    log = dashboard.open_log()
    dashboard.deselect("Month(s)", "2025-01", "2025-03")

    dashboard.shows_totals("SGD 97.75", "SGD 0.00", "SGD -97.75", "2")
    dashboard.wait_until(
        lambda: dashboard.bars("Spend by Category"), {"Food & Drink": 50.25, "Transport": 7.50}
    )
    dashboard.wait_until(
        lambda: dashboard.chart("Income vs Spend"), {("Spend", "2025-02"): 97.75}
    )
    dashboard.wait_until(
        lambda: dashboard.bars("Running Spend Total"), {"2025-02-03": 50.25, "2025-02-12": 57.75}
    )
    dashboard.wait_until(lambda: dashboard.log_rows(log), [
        ("2025-02-14", -40.00, "PayNow & FAST"),
        ("2025-02-12", -7.50, "Transport"),
        ("2025-02-03", -50.25, "Food & Drink"),
    ])


def test_choosing_categories_changes_the_spending_but_not_the_totals(dashboard):
    dashboard.deselect("Categories", "Food & Drink", "Uncategorised")

    dashboard.wait_until(
        lambda: dashboard.bars("Spend by Category"), {"Subscriptions": 9.99, "Transport": 7.50}
    )
    dashboard.wait_until(
        lambda: dashboard.bars("Top Merchants"), {"YOUTUBE PREMIUM": 9.99, "GRAB": 7.50}
    )
    # The totals cover everything in the selected months.
    dashboard.shows_totals("SGD 410.74", "SGD 3,000.00", "SGD 2,589.26", "2")


def test_transfers_are_hidden_from_spending_until_switched_on(dashboard):
    dashboard.wait_until(lambda: dashboard.bars("Spend by Category"), {
        "Food & Drink": 150.25, "Subscriptions": 9.99, "Transport": 7.50, "Uncategorised": 3.00,
    })

    dashboard.switch("Transfers")

    dashboard.wait_until(lambda: dashboard.bars("Spend by Category"), {
        "Cash Withdrawals": 200.00, "Food & Drink": 150.25, "PayNow & FAST": 40.00,
        "Subscriptions": 9.99, "Transport": 7.50, "Uncategorised": 3.00,
    })
    dashboard.shows_totals("SGD 410.74", "SGD 3,000.00", "SGD 2,589.26", "6")


def test_income_is_hidden_from_the_log_until_switched_on(dashboard):
    log = dashboard.open_log()
    salary = ("2025-01-25", 3000.00, "Income")
    dashboard.wait_until(lambda: len(dashboard.log_rows(log)), 7)
    assert salary not in dashboard.log_rows(log)

    dashboard.switch("Income")

    dashboard.wait_until(lambda: len(dashboard.log_rows(log)), 8)
    assert salary in dashboard.log_rows(log)


def test_filters_with_no_spending_leave_a_working_page(dashboard):
    dashboard.deselect("Month(s)", "2025-01", "2025-02")
    dashboard.deselect("Categories", "Uncategorised")

    dashboard.wait_until(
        lambda: sum("No expense data" in chart["note"] for chart in dashboard.charts()), 2
    )
    dashboard.shows_totals("SGD 3.00", "SGD 0.00", "SGD -3.00", "0")
    expect(dashboard.page.get_by_role("button", name="Save Budget Limits")).to_be_visible()


# --- Uploading a statement -----------------------------------------------------------


def test_an_upload_adds_its_transactions_once(dashboard):
    april = f"{DBS}\n02/04/2025,STARBUCKS,6.50,,POS\n03/04/2025,STARBUCKS,,1.00,ICT\n"

    dashboard.upload(april)

    expect(dashboard.message("Success", r"\b2 new.*\b0 duplicate")).to_be_visible()
    dashboard.shows_totals("SGD 417.24", "SGD 3,001.00", "SGD 2,583.76", "5")
    dashboard.wait_until(lambda: dashboard.bars("Spend by Category")["Food & Drink"], 156.75)

    dashboard.upload(april, name="same statement again.csv")

    expect(dashboard.message("Success", r"\b0 new.*\b2 duplicate")).to_be_visible()
    dashboard.shows_totals("SGD 417.24", "SGD 3,001.00", "SGD 2,583.76", "5")


def test_an_upload_names_the_lines_it_could_not_read(dashboard):
    dashboard.upload(
        f"{DBS}\n02/04/2025,CAFE,6.50,,POS\nsomeday,CAFE,1,,POS\n"
        "04/04/2025,CAFE,2.00,,POS\n05/04/2025,CAFE,lots,,POS\n"
    )

    expect(dashboard.message("Warning", r"\b2 row.*lines 3 and 5\b")).to_be_visible()
    expect(dashboard.message("Success", r"\b2 new")).to_be_visible()
    dashboard.shows_totals("SGD 419.24", "SGD 3,000.00", "SGD 2,580.76", "5")


@pytest.mark.parametrize(
    "content, reason",
    [("Name,Age\nAnn,30\n", "unsupported"), (f"{DBS}\n", "no transactions")],
    ids=["not a statement", "no transactions"],
)
def test_an_upload_that_is_rejected_says_why_and_changes_nothing(dashboard, content, reason):
    dashboard.upload(content)

    expect(dashboard.message("Error", reason)).to_be_visible()
    expect(dashboard.message("Success", "new transactions")).to_have_count(0)
    dashboard.shows_totals("SGD 410.74", "SGD 3,000.00", "SGD 2,589.26", "4")


# --- The transaction log -------------------------------------------------------------


def test_the_log_can_be_searched(dashboard):
    log = dashboard.open_log()
    everything = ["2025-03-09", "2025-02-14", "2025-02-12", "2025-02-03", "2025-01-20",
                  "2025-01-12", "2025-01-05"]

    for text, found in [
        ("", everything),
        ("fairPRICE", ["2025-02-03", "2025-01-05"]),  # any case
        ("youtube premium", ["2025-01-12"]),          # only in the merchant's name
        ("gpc-0000", ["2025-02-12"]),                 # only in the description
        ("mart (", ["2025-03-09"]),                   # symbols mean themselves
        ("f.irprice", []),
        ("", everything),
    ]:
        dashboard.search(text)
        expect(dashboard.page.get_by_text(f"{len(found)} rows shown")).to_be_visible()
        dashboard.wait_until(lambda: [row[0] for row in dashboard.log_rows(log)], found)


def test_the_export_holds_the_rows_that_were_searched_for(dashboard):
    dashboard.open_log()
    dashboard.search("fairprice")
    expect(dashboard.page.get_by_text("2 rows shown")).to_be_visible()

    with dashboard.page.expect_download() as download:
        dashboard.page.get_by_role("button", name="Export to CSV").click()

    assert download.value.suggested_filename.endswith(".csv")
    with open(download.value.path(), encoding="utf-8", newline="") as file:
        rows = [{**row, "Amount (SGD)": float(row["Amount (SGD)"])} for row in csv.DictReader(file)]
    assert rows == [
        {
            "Date": date, "Amount (SGD)": amount, "Code": "POS", "Merchant": "FAIRPRICE",
            "Category": "Food & Drink",
            "Description": f"FAIRPRICE XTRA JURONG SI SGP {day} 5264-7110-0000-0000",
        }
        for date, amount, day in [("2025-02-03", -50.25, "02FEB"), ("2025-01-05", -100.00, "04JAN")]
    ]


def test_the_category_of_merchants_can_be_changed(dashboard):
    log = dashboard.open_log()

    dashboard.edit(log, "FAIRPRICE", column=4, value="Shopping")
    dashboard.edit(log, "YOUTUBE PREMIUM", column=4, value="Entertainment")
    dashboard.page.get_by_role("button", name="Save Category Updates").click()

    expect(dashboard.message("Success", "categor.*updated")).to_be_visible()
    expected = {"Shopping": 150.25, "Entertainment": 9.99, "Transport": 7.50, "Uncategorised": 3.00}
    dashboard.wait_until(lambda: dashboard.bars("Spend by Category"), expected)
    dashboard.wait_until(
        lambda: [row for row in dashboard.log_rows(log) if row[2] == "Shopping"],
        [("2025-02-03", -50.25, "Shopping"), ("2025-01-05", -100.00, "Shopping")],
    )

    dashboard.open()
    dashboard.wait_until(lambda: dashboard.bars("Spend by Category"), expected)


# --- Budgets -------------------------------------------------------------------------


def test_a_budget_is_saved_and_compared_for_the_months_shown(dashboard):
    dashboard.wait_until(dashboard.budgets, {
        "Food & Drink": 0, "Subscriptions": 0, "Transport": 0, "Uncategorised": 0,
    })

    dashboard.edit(dashboard.budget_table, "Transport", column=1, value="50")
    dashboard.page.get_by_role("button", name="Save Budget Limits").click()

    expect(dashboard.message("Success", "budget.*updated")).to_be_visible()
    three_months = {"Food & Drink": 0, "Subscriptions": 0, "Transport": 150, "Uncategorised": 0}
    dashboard.wait_until(dashboard.limits, three_months)

    dashboard.open()
    dashboard.wait_until(lambda: dashboard.budgets()["Transport"], 50)
    dashboard.wait_until(dashboard.limits, three_months)

    dashboard.deselect("Month(s)", "2025-03")
    dashboard.wait_until(lambda: dashboard.limits()["Transport"], 100)
    dashboard.deselect("Month(s)", "2025-01")
    dashboard.wait_until(lambda: dashboard.limits()["Transport"], 50)
