"""
Shared pieces for the tests.

    statement(...)          builds the bytes of a DBS/POSB export
    new_database(...)       builds a database without starting the dashboard
    import_statement(...)   imports a statement the way the app does
    Dashboard(page, url)    opens the running dashboard and reads or uses it like a person
"""

import base64
import csv
import io
import os
import re
import sqlite3
import sys
import time
from contextlib import closing
from pathlib import Path

import numpy as np
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import expect

PROJECT = Path(__file__).resolve().parent.parent
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))

from core.loader import build_code_cache, initialise_schema, load_transactions  # noqa: E402
from core.transformer import extract, transform  # noqa: E402
from transaction_codes_loader import load_codes_into_db  # noqa: E402

SAMPLE_CSV = PROJECT / "bank_export_sample.csv"
CODES_TXT = PROJECT / "DBS Transaction Codes & Descriptions.txt"

HEADINGS = (
    "Transaction Date", "Description", "Withdrawal Amount", "Deposit Amount", "Transaction Code",
)

# Three months with every kind of money movement. Totals, worked out by hand:
#
#             spent    income        net | without transfers
#   January   156.08  3,000.00  2,843.92 |  56.08
#   February  345.98  3,000.00  2,654.02 | 265.98
#   March      78.23     30.00    -48.23 |  78.23
#   all       580.29  6,030.00  5,449.71 | 400.29
THREE_MONTHS = (
    ("05/01/2025", "FAIRPRICE BEDOK", "40.10", "", "POS"),            # Food & Drink
    ("06/01/2025", "NETFLIX.COM", "15.98", "", "MST"),                # Subscriptions
    ("25/01/2025", "SALARY CREDIT ACME", "", "3,000.00", "IBG"),      # Income
    ("28/01/2025", "TRANSFER TO ALEX", "100.00", "", "ICT"),          # PayNow & FAST
    ("06/02/2025", "NETFLIX.COM", "15.98", "", "MST"),
    ("14/02/2025", "IKEA TAMPINES", "250.00", "", "POS"),             # Shopping
    ("20/02/2025", "ATM CASH WITHDRAWAL", "80.00", "", "AWL"),        # Cash Withdrawals
    ("25/02/2025", "SALARY CREDIT ACME", "", "3,000.00", "IBG"),
    ("06/03/2025", "NETFLIX.COM", "17.98", "", "MST"),
    ("09/03/2025", "FAIRPRICE BEDOK", "60.25", "", "POS"),
    ("10/03/2025", "TRANSFER FROM ALEX", "", "30.00", "ICT"),         # Income
)


# --- Statements and databases ------------------------------------------------

def statement(*rows, headings=HEADINGS) -> bytes:
    """A bank export. Each row is (date, description, withdrawal, deposit, code)."""
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(headings)
    writer.writerows(rows)
    return out.getvalue().encode("utf-8")


def read_statement(content: bytes):
    """The cleaned rows of a statement, before anything is stored."""
    return transform(extract(io.BytesIO(content)))


def import_statement(db, content: bytes) -> tuple[int, int]:
    """Import a statement and return (added, skipped)."""
    clean = read_statement(content)
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        initialise_schema(conn)
        result = load_transactions(conn, clean, build_code_cache(conn))
        conn.commit()
    return result


def new_database(path, *rows) -> Path:
    """A database that knows the bank codes and holds only the given rows."""
    with closing(sqlite3.connect(path)) as conn:
        initialise_schema(conn)
        conn.commit()
    load_codes_into_db(str(path), str(CODES_TXT))
    if rows:
        import_statement(path, statement(*rows))
    return path


def query(db, sql: str, *params) -> list[tuple]:
    with closing(sqlite3.connect(db)) as conn:
        return conn.execute(sql, params).fetchall()


def stored(db) -> list[tuple]:
    """Every stored transaction as (date, amount, description), oldest first."""
    return query(
        db,
        "SELECT transaction_date, amount, description FROM Transactions "
        "ORDER BY transaction_date, transaction_id",
    )


def merchant_categories(db) -> dict[str, str]:
    return dict(query(
        db,
        "SELECT m.name, c.name FROM Merchants m JOIN Categories c USING (category_id)",
    ))


def saved_budgets(db) -> dict[str, float | None]:
    return dict(query(db, "SELECT category, monthly_limit FROM Budgets"))


def contents(db) -> list[str]:
    """Everything in the database, to check that nothing changed."""
    with closing(sqlite3.connect(db)) as conn:
        return list(conn.iterdump())


# --- The running dashboard ---------------------------------------------------

# Seconds to wait for the page to show something. Raise it on a slow computer.
TIMEOUT = float(os.environ.get("DASHBOARD_TEST_TIMEOUT", 20))
expect.set_options(timeout=TIMEOUT * 1000)

_READ_CHARTS = """() => {
    const plain = v => v && v.bdata ? {bdata: v.bdata, dtype: v.dtype} : Array.from(v || []);
    return [...document.querySelectorAll('.js-plotly-plot')].map(plot => ({
        title: ((plot.layout.title || {}).text || '').replace(/<[^>]*>/g, ''),
        visible: plot.getBoundingClientRect().height > 100,
        traces: plot.data.map(t => ({
            name: t.name, x: plain(t.x), y: plain(t.y), sideways: t.orientation === 'h',
        })),
    }));
}"""

_READ_GRID = """table => [...table.querySelectorAll('tr')].map(
    row => [...row.querySelectorAll('th, td')].map(cell => cell.textContent)
)"""


def _numbers(values) -> list:
    if isinstance(values, dict):
        return np.frombuffer(base64.b64decode(values["bdata"]), dtype=values["dtype"]).tolist()
    return list(values)


class Dashboard:
    def __init__(self, page, url: str):
        self.page = page
        page.goto(url)
        self.wait_until_drawn()

    # Waiting

    def wait_until_drawn(self) -> None:
        """Wait for the last thing on the page, then for the app to go quiet."""
        expect(self.page.get_by_role("button", name="Save Budget Limits")).to_be_visible(
            timeout=2 * TIMEOUT * 1000
        )
        self.settle()
        self.eventually(lambda: len(self.budgets()) > 0, True)

    def settle(self) -> None:
        """Wait until the app is idle and every chart is drawn."""
        self.page.wait_for_function(
            """() => {
                const app = document.querySelector('[data-testid=stApp]');
                const charts = [...document.querySelectorAll('[data-testid=stPlotlyChart]')];
                return app.dataset.testScriptState === 'notRunning'
                    && charts.every(chart => chart.querySelector('.js-plotly-plot .main-svg'));
            }""",
            timeout=TIMEOUT * 1000,
        )

    def reload(self) -> None:
        self.page.reload()
        self.wait_until_drawn()

    def eventually(self, read, expected) -> None:
        """Keep reading until the page shows what is expected, or fail with the last thing read."""
        deadline = time.monotonic() + TIMEOUT
        while True:
            try:
                seen = read()
            except (PlaywrightError, LookupError, ValueError) as error:  # Being redrawn.
                seen = error
            if seen == expected:
                return
            if time.monotonic() > deadline:
                raise AssertionError(f"The page should show {expected!r} but shows {seen!r}")
            self.page.wait_for_timeout(100)

    # Reading

    def top_row(self) -> dict[str, str]:
        """The four figures at the top, such as {"Total Spent": "SGD 548.45"}."""
        figures = {}
        for metric in self.page.get_by_test_id("stMain").get_by_test_id("stMetric").all():
            label = metric.get_by_test_id("stMetricLabel").inner_text()
            value = metric.get_by_test_id("stMetricValue").inner_text()
            figures[re.sub(r"[^A-Za-z ]", "", label).strip()] = value.strip()
        return figures

    def errors(self) -> list[str]:
        """Crash reports and red error boxes."""
        return (
            self.page.get_by_test_id("stException").all_inner_texts()
            + self.page.get_by_test_id("stAlertContentError").all_inner_texts()
        )

    def expense_count(self) -> int:
        """The number in "Showing 9 expense transactions"."""
        line = self.page.get_by_text(re.compile(r"Showing [\d,]+ expense transactions")).inner_text()
        return int(re.search(r"[\d,]+", line).group().replace(",", ""))

    def charts(self) -> dict[str, dict]:
        """Every chart by its title. Bars and points are {trace name: {position: amount}}."""
        found = {}
        for number, chart in enumerate(self.page.evaluate(_READ_CHARTS)):
            points = {}
            for trace in chart["traces"]:
                x, y = _numbers(trace["x"]), _numbers(trace["y"])
                where, amount = (y, x) if trace["sideways"] else (x, y)
                points[trace["name"]] = {
                    place: round(value, 2) for place, value in zip(where, amount, strict=True)
                }
            found[chart["title"] or f"untitled {number}"] = {**chart, "points": points}
        return found

    def bars(self, title: str) -> dict:
        """The bars of a chart with one bar for each name, such as {"Transport": 32.7}."""
        merged = {}
        for bars in self.charts()[title]["points"].values():
            merged.update(bars)
        return merged

    def category_spend(self) -> dict[str, float]:
        return self.bars("Spend by Category")

    def budget_chart(self) -> dict[str, dict[str, float]]:
        """{"Actual Spend": {category: amount}, "Budget Limit": {category: amount}}"""
        (title,) = [t for t in self.charts() if t.startswith("Budget vs Actual Spend")]
        return self.charts()[title]["points"]

    def grid(self, heading: str):
        """The table on the page that has this column heading."""
        return self.page.get_by_test_id("stDataFrame").filter(
            has=self.page.locator("th", has_text=heading)
        )

    def rows(self, heading: str) -> list[dict[str, str]]:
        """The rows of a table, as {column heading: text}."""
        headings, *rows = self.grid(heading).locator("canvas table").first.evaluate(_READ_GRID)
        # An empty table shows one blank row.
        return [dict(zip(headings, row, strict=True)) for row in rows if any(row)]

    # Sidebar

    def _picker(self, label: str):
        return self.page.get_by_test_id("stMultiSelect").filter(has_text=label)

    def picked(self, label: str) -> list[str]:
        """What a sidebar filter has selected."""
        buttons = self._picker(label).get_by_role("button", name="Remove ").all()
        return [b.get_attribute("aria-label").removeprefix("Remove ") for b in buttons]

    def unpick(self, label: str, *choices: str) -> None:
        for choice in choices:
            button = self._picker(label).get_by_role("button", name=f"Remove {choice}", exact=True)
            button.click()
            expect(button).to_have_count(0)

    def unpick_all(self, label: str) -> None:
        self._picker(label).get_by_role("button", name="Clear all").click()
        self.eventually(lambda: self.picked(label), [])

    def pick(self, label: str, choice: str) -> None:
        self._picker(label).get_by_role("combobox").click()
        self.page.get_by_role("option", name=choice, exact=True).click()
        self.page.keyboard.press("Escape")
        expect(
            self._picker(label).get_by_role("button", name=f"Remove {choice}", exact=True)
        ).to_be_visible()

    def switch(self, label: str) -> None:
        """Turn a sidebar tick box on or off."""
        self.page.get_by_test_id("stSidebar").get_by_text(label).click()

    def upload(self, content: bytes, name: str = "statement.csv") -> None:
        self.page.get_by_test_id("stFileUploaderDropzoneInput").set_input_files(
            files=[{"name": name, "mimeType": "text/csv", "buffer": content}]
        )
        self.page.get_by_role("button", name="Process New Transactions").click()

    # Transaction log

    def open_log(self) -> None:
        self.page.get_by_text("Full Transaction Log").click()
        expect(self.page.get_by_role("button", name="Export to CSV")).to_be_visible()
        # The rows are drawn a moment after the table. It has room for about 11.
        self.eventually(lambda: len(self.log()) >= min(self.log_length(), 11), True)

    def log(self) -> list[dict[str, str]]:
        return self.rows("Description")

    def merchants_in_log(self) -> list[str]:
        """The merchants in view. The table only holds the rows it has room for, about 11."""
        return [row["Merchant"] for row in self.log()]

    def log_length(self) -> int:
        """The number in "11 rows shown" under the log."""
        line = self.page.get_by_text(re.compile(r"^[\d,]+ rows shown$")).inner_text()
        return int(line.split()[0].replace(",", ""))

    def search(self, text: str) -> None:
        box = self.page.get_by_label("Search by merchant or description")
        box.fill(text)
        box.press("Enter")

    def export(self) -> list[dict[str, str]]:
        """Press the export button and read the file."""
        with self.page.expect_download() as download:
            self.page.get_by_role("button", name="Export to CSV").click()
        with open(download.value.path(), encoding="utf-8", newline="") as file:
            return list(csv.DictReader(file))

    # Editing a table

    def edit(self, heading: str, row: int, column: str, value: str) -> None:
        """Type a value into a cell and press Enter. An empty value clears the cell."""
        self.settle()
        grid = self.grid(heading)
        headings = grid.locator("canvas table th").all_text_contents()
        cells = grid.locator("canvas table tr").nth(row + 1).locator("td")
        canvas = grid.locator("canvas").first
        canvas.scroll_into_view_if_needed()
        # The table is a drawing, so click by position: the heading and each row are 35 pixels
        # high. The page may still be moving, so check which cell the click selected.
        for _ in range(5):
            box = canvas.bounding_box()
            self.page.mouse.click(box["x"] + 70, box["y"] + 35 * (row + 1) + 17)
            try:
                expect(cells.first).to_have_attribute("aria-selected", "true", timeout=2000)
                break
            except AssertionError:
                continue
        for step in range(headings.index(column)):
            self.page.keyboard.press("ArrowRight")
            expect(cells.nth(step + 1)).to_have_attribute("aria-selected", "true")
        self.page.keyboard.press("Enter")
        editor = self.page.locator("#portal input")
        expect(editor).to_be_visible()
        editor.fill("")
        editor.press_sequentially(value)
        editor.press("Enter")
        expect(editor).to_have_count(0)

    def change_category(self, merchant: str, category: str) -> None:
        """Pick a new category on the first row of a merchant in the open log."""
        self.eventually(lambda: merchant in self.merchants_in_log(), True)
        row = self.merchants_in_log().index(merchant)
        self.edit("Description", row, "Category", category)
        self.eventually(lambda: self.log()[row]["Category"], category)

    def budgets(self) -> dict[str, float]:
        """The budget table. A blank limit counts as 0."""
        return {
            row["Category"]: float(row["Monthly Limit (SGD)"] or 0)
            for row in self.rows("Monthly Limit")
        }

    def type_budget(self, category: str, limit: str) -> None:
        row = list(self.budgets()).index(category)
        self.edit("Monthly Limit", row, "Monthly Limit (SGD)", limit)

    def save_budgets(self) -> None:
        self.page.get_by_role("button", name="Save Budget Limits").click()
        expect(self.page.get_by_text(re.compile("budgets? .*(updated|saved)", re.I))).to_be_visible()
