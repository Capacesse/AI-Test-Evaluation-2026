"""
Shared pieces for the tests: writing statements, reading the database and
driving the running dashboard. There are no tests in this file.
"""

import contextlib
import csv
import io
import re
import sqlite3
import sys
import time
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import expect

from core.bootstrap import ensure_database
from core.loader import build_code_cache, initialise_schema, load_transactions
from core.transformer import extract, transform

expect.set_options(timeout=15_000)

DBS_HEADING = (
    "Transaction Date", "Description", "Withdrawal Amount", "Deposit Amount", "Transaction Code",
)


# ---------------------------------------------------------------- statements

def out(date, description, amount, code=""):
    """A row for money leaving the account."""
    return (date, description, amount, "", code)


def into(date, description, amount, code=""):
    """A row for money entering the account."""
    return (date, description, "", amount, code)


def statement(*rows, heading=DBS_HEADING) -> bytes:
    """A bank export with these rows, as the bytes of a CSV file."""
    text = io.StringIO()
    writer = csv.writer(text, lineterminator="\n")
    writer.writerow(heading)
    writer.writerows(rows)
    return text.getvalue().encode("utf-8")


def read(content: bytes):
    """What the app understands from a file: one clean row per transaction."""
    return transform(extract(io.BytesIO(content)))


# Two months with known totals. Dates are day first, and most would still be
# valid, but wrong, if day and month were swapped.
TWO_MONTHS = statement(
    out("05/01/2025", "SPOTIFY", "10.00", "MST"),
    out("06/01/2025", "FAIRPRICE FINEST", "40.50", "POS"),
    out("06/01/2025", "GRAB* GPC-000000000001 SI SGP 06JAN 5264-7110-0000-0000", "19.50"),
    out("07/01/2025", "ATM CASH", "100.00", "AWL"),
    out("10/01/2025", "JOHN TAN", "30.00", "ICT"),
    into("25/01/2025", "SALARY CREDIT", "2,000.00", "IBG"),
    out("03/02/2025", "FAIRPRICE XTRA", "60.00", "POS"),
    out("06/02/2025", "SPOTIFY", "10.00", "MST"),
    into("11/02/2025", "JOHN TAN", "45.00", "ICT"),
    out("14/02/2025", "WATSONS", "25.25", "POS"),
    into("25/02/2025", "SALARY CREDIT", "2,000.00", "IBG"),
)


# ------------------------------------------------------------------ database

@contextlib.contextmanager
def connect(db):
    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def query(db, sql, *values) -> list[tuple]:
    with connect(db) as conn:
        return [tuple(row) for row in conn.execute(sql, values)]


def count(db) -> int:
    """How many transactions are stored."""
    return query(db, "SELECT COUNT(*) FROM Transactions")[0][0]


def build(db, content: bytes) -> str:
    """Create a database from one statement, the way the app creates its first one."""
    source = Path(db).with_name("first_statement.csv")
    source.write_bytes(content)
    assert ensure_database(str(db), sample_csv=source)
    return str(db)


def add(db, content: bytes) -> tuple[int, int]:
    """Import a statement into an existing database: (added, skipped)."""
    with connect(db) as conn:
        return load_transactions(conn, read(content), build_code_cache(conn))


def empty_database(db) -> str:
    """A database with its tables but no transactions."""
    with connect(db) as conn:
        initialise_schema(conn)
    return str(db)


# ----------------------------------------------------------------- dashboard

def number(text: str) -> float:
    """The number in a label: 'SGD -1,234.50' is -1234.5."""
    digits = re.search(r"\d[\d,]*(\.\d+)?", text).group().replace(",", "")
    return -float(digits) if "-" in text else float(digits)


class Dashboard:
    """The running dashboard, as someone using it sees it."""

    def __init__(self, page, url, db):
        self.page, self.url, self.db = page, url, Path(db)

    # -- opening and waiting

    def open(self):
        self.page.goto(self.url)
        expect(self.button("Save Budget Limits")).to_be_visible(timeout=60_000)
        self.settle()
        self.has_not_crashed()
        return self

    def settle(self):
        """Wait for the page to finish the work that the last action started."""
        self.page.wait_for_timeout(300)
        idle = '[data-testid="stApp"][data-test-script-state="notRunning"]'
        expect(self.page.locator(idle)).to_have_count(1, timeout=30_000)

    def eventually(self, look, expected, timeout=15.0):
        """Wait until look() gives the expected value. A failure shows both."""
        deadline = time.monotonic() + timeout
        while True:
            try:
                seen = look()
            except (PlaywrightError, LookupError, AttributeError) as error:
                seen = f"not on the page yet ({type(error).__name__}: {error})"
            if seen == expected or time.monotonic() > deadline:
                break
            self.page.wait_for_timeout(100)
        assert seen == expected, f"\n  on the page: {seen!r}\n  expected:    {expected!r}"

    def has_not_crashed(self):
        expect(self.page.get_by_test_id("stException")).to_have_count(0)

    # -- reading the page

    def button(self, name):
        return self.page.get_by_role("button", name=name)

    def message(self, text):
        """A coloured message box that contains this text or pattern."""
        return self.page.get_by_test_id("stAlert").filter(has_text=text)

    def metrics(self) -> dict[str, float]:
        """The headline numbers: {'Total Spent': 548.45, ...}."""
        boxes = self.page.get_by_test_id("stMetric").evaluate_all(
            """boxes => boxes.map(box => [
                box.querySelector('[data-testid="stMetricLabel"]').innerText,
                box.querySelector('[data-testid="stMetricValue"]').innerText])"""
        )
        return {re.sub(r"[^A-Za-z ]", "", label).strip(): number(value) for label, value in boxes}

    def headline(self) -> tuple[float, float, float, float]:
        """Total Spent, Total Income, Net Flow and Unique Merchants."""
        seen = self.metrics()
        return tuple(
            seen[k] for k in ("Total Spent", "Total Income", "Net Flow", "Unique Merchants")
        )

    def series(self, chart) -> dict[str, dict]:
        """What a chart draws: {series: {label: value}}, whichever way the bars point."""
        drawn = self.page.evaluate(
            """key => {
                const plot = document.querySelector(`.st-key-${key} .js-plotly-plot`);
                return plot._fullData.map(t => {
                    const x = Array.from(t.x || []), y = Array.from(t.y || []);
                    return t.orientation === 'h' ? [t.name, y, x] : [t.name, x, y];
                });
            }""",
            chart,
        )
        return {
            name: {str(label): round(value, 2) for label, value in zip(labels, values)}
            for name, labels, values in drawn
        }

    def bars(self, chart) -> dict[str, float]:
        """What a chart draws, without the split into series: {label: value}."""
        return {k: v for one in self.series(chart).values() for k, v in one.items()}

    def running_total(self) -> dict[str, float]:
        """What the running total chart draws: {day: total so far}."""
        return {day[:10]: total for day, total in self.bars("cumulative_chart").items()}

    def table(self, key) -> list[dict]:
        """The rows on screen in one of the tables, by column heading."""
        rows = self.page.locator(f".st-key-{key} canvas tr").evaluate_all(
            "rows => rows.map(row => [...row.children].map(cell => cell.textContent))"
        )
        return [dict(zip(rows[0], row)) for row in rows[1:] if any(row)]  # an empty table has a blank row

    def log(self, *columns) -> list:
        """The transaction log on screen. One column gives values, several give tuples."""
        rows = [tuple(row[c] for c in columns) for row in self.table("txn_log_editor")]
        return [row[0] for row in rows] if len(columns) == 1 else rows

    def budgets(self) -> dict[str, float]:
        return {
            row["Category"]: number(row["Monthly Limit (SGD)"] or "0")
            for row in self.table("budget_editor")
        }

    # -- using the page

    def open_log(self):
        self.page.get_by_text("Full Transaction Log").click()
        expect(self.page.locator(".st-key-txn_log_editor canvas").first).to_be_visible()
        return self

    def search(self, text):
        box = self.page.get_by_label("Search by merchant or description")
        box.fill(text)
        box.press("Enter")
        self.settle()

    def export(self) -> list[dict]:
        """Use the export button and read the file that it gives."""
        with self.page.expect_download() as download:
            self.button("Export to CSV").click()
        text = Path(download.value.path()).read_text(encoding="utf-8")
        return list(csv.DictReader(io.StringIO(text)))

    def choose_file(self, content: bytes, name="statement.csv", kind="text/csv"):
        self.page.locator("input[type=file]").set_input_files(
            {"name": name, "mimeType": kind, "buffer": content}
        )

    def upload(self, content: bytes, name="statement.csv"):
        self.choose_file(content, name)
        self.button("Process New Transactions").click()

    def edit(self, key, row_label, column, value):
        """Change one cell of a table with the keyboard."""
        page = self.page
        grid = page.locator(f".st-key-{key}")
        grid.scroll_into_view_if_needed()
        position = grid.locator("canvas th").filter(has_text=column).get_attribute("aria-colindex")
        row = grid.locator("canvas tbody tr").filter(
            has=page.locator("td").get_by_text(row_label, exact=True)
        ).first
        cell = row.locator(f'td[aria-colindex="{position}"]')
        for _ in range(8):  # the first focus can land on the table instead of the cell
            cell.evaluate("cell => cell.focus()")
            page.wait_for_timeout(350)
            if cell.get_attribute("aria-selected") == "true":
                break
        page.keyboard.press("Enter")
        expect(page.locator("#portal input, #portal textarea").first).to_be_visible()
        page.keyboard.press("Control+A")
        page.keyboard.type(value)
        page.wait_for_timeout(200)
        page.keyboard.press("Enter")
        self.settle()

    def set_category(self, merchant, category):
        self.edit("txn_log_editor", merchant, "Category", category)

    def set_budget(self, category, limit):
        self.edit("budget_editor", category, "Monthly Limit", limit)
