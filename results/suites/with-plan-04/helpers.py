"""
Shared tools for the test suite.

* `statement` writes a bank export, `import_statement` sends it through the same
  steps as an upload, and `stored` reads back what the database holds.
* `Dashboard` drives the running app the way a person would, and reads the
  numbers that are on the screen.
"""

import csv
import io
import re
import socket
import sqlite3
import subprocess
import sys
import time
import urllib.request
from contextlib import closing, contextmanager
from pathlib import Path

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import expect

PROJECT = Path(__file__).resolve().parent.parent
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))

SAMPLE_CSV = PROJECT / "bank_export_sample.csv"
CODES_TXT = PROJECT / "DBS Transaction Codes & Descriptions.txt"

HEADING = [
    "Transaction Date", "Description", "Withdrawal Amount", "Deposit Amount", "Transaction Code",
]

# Three months with every kind of transaction. Worked out by hand:
#
#              Total Spent   Income     Net flow   Shown as spending, by category
#   January         150.50  3000.00      2849.50   Transport 20.00, Food & Drink 30.50
#   February        112.15  3015.00      2902.85   Transport 12.25, Shopping 59.90
#   March            85.08     0.00       -85.08   Food & Drink 44.10, Subscriptions 15.98
#   All             347.73  6015.00      5667.27   182.73
#
# Total Spent includes the hidden transfers: Cash Withdrawals 100.00 in January,
# PayNow & FAST 40.00 in February and Transfers 25.00 in March.
THREE_MONTHS = [
    ("05/01/2025", "GRAB* GPC-111111111111 SI SGP 05JAN 5264-7110-0000-0000", "20.00", "", ""),
    ("10/01/2025", "FAIRPRICE FINEST", "30.50", "", "POS"),
    ("25/01/2025", "SALARY CREDIT JAN 2025", "", "3000.00", "IBG"),
    ("31/01/2025", "ATM CASH WITHDRAWAL", "100.00", "", "AWL"),
    ("05/02/2025", "GRAB* GPC-222222222222 SI SGP 05FEB 5264-7110-0000-0000", "12.25", "", ""),
    ("14/02/2025", "UNIQLO ORCHARD", "59.90", "", "POS"),
    ("20/02/2025", "JOHN TAN", "40.00", "", "ICT"),
    ("25/02/2025", "SALARY CREDIT FEB 2025", "", "3000.00", "IBG"),
    ("28/02/2025", "JOHN TAN", "", "15.00", "ICT"),
    ("01/03/2025", "FAIRPRICE FINEST", "44.10", "", "POS"),
    ("15/03/2025", "NETFLIX.COM", "15.98", "", "MST"),
    ("31/03/2025", "TOP-UP TO PAYLAH! : 91234567", "25.00", "", "ITR"),
]


# --------------------------------------------------------------------------
# Statements and the database
# --------------------------------------------------------------------------

def statement(*rows, heading=HEADING) -> bytes:
    """A CSV export. Each row is (date, description, withdrawal, deposit, code)."""
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(heading)
    writer.writerows(rows)
    return out.getvalue().encode("utf-8")


def clean(content: bytes):
    """Read and clean a statement without storing it."""
    from core.transformer import extract, transform

    return transform(extract(io.BytesIO(content)))


def new_database(path) -> str:
    """A database with the categories and bank codes, and no transactions."""
    from core.loader import initialise_schema
    from transaction_codes_loader import parse_codes_file, seed_transaction_codes

    with closing(sqlite3.connect(path)) as conn:
        conn.row_factory = sqlite3.Row
        initialise_schema(conn)
        seed_transaction_codes(conn, parse_codes_file(str(CODES_TXT)))
        conn.commit()
    return str(path)


def import_statement(db, content: bytes) -> tuple[int, int]:
    """Import a statement and return (rows added, duplicates skipped)."""
    from core.loader import build_code_cache, load_transactions

    cleaned = clean(content)
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        result = load_transactions(conn, cleaned, build_code_cache(conn))
        conn.commit()
    return result


def query(db, sql, *args) -> list[tuple]:
    with closing(sqlite3.connect(db)) as conn:
        return conn.execute(sql, args).fetchall()


def stored(db) -> list[tuple]:
    """Every stored transaction as (date, amount, description), in date order."""
    return query(
        db,
        "SELECT transaction_date, amount, description FROM Transactions "
        "ORDER BY transaction_date, transaction_id",
    )


def everything_in(db) -> dict:
    """The full contents of every table, to check that nothing at all changed."""
    tables = [name for (name,) in query(
        db, "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name")]
    return {t: sorted(query(db, f'SELECT * FROM "{t}"'), key=repr) for t in tables}


def load(db):
    """All transactions as the dashboard sees them, never from the cache."""
    from dashboard.data import load_all_transactions

    load_all_transactions.clear()
    return load_all_transactions(str(db))


def categories_by_merchant(db) -> dict:
    return dict(load(db)[["merchant", "category"]].itertuples(index=False))


# --------------------------------------------------------------------------
# The running dashboard
# --------------------------------------------------------------------------

@contextmanager
def running_app(db, log_path):
    """Start the dashboard on a database of our choice. Used to test restarts."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    with open(log_path, "w", encoding="utf-8") as log:
        server = subprocess.Popen(
            [
                sys.executable, "-m", "streamlit", "run", "app.py",
                "--server.port", str(port),
                "--server.headless", "true",
                "--server.fileWatcherType", "none",
                "--browser.gatherUsageStats", "false",
                "--", "--db", str(db),
            ],
            cwd=PROJECT, stdout=log, stderr=subprocess.STDOUT,
        )
        try:
            for _ in range(120):
                try:
                    urllib.request.urlopen(f"http://127.0.0.1:{port}/_stcore/health", timeout=1)
                    break
                except OSError:
                    time.sleep(0.25)
            else:
                raise RuntimeError("The dashboard did not start")
            yield f"http://127.0.0.1:{port}"
        finally:
            server.terminate()
            server.wait(timeout=15)


_READ_CHARTS = """
() => [...document.querySelectorAll('.js-plotly-plot')].map(plot => ({
    title: (plot.layout?.title?.text || '').replace(/<[^>]*>/g, ''),
    traces: (plot._fullData || []).map(t => ({
        name: t.name, x: Array.from(t.x || []), y: Array.from(t.y || []),
    })),
}))
"""


def _cents(value):
    return round(value, 2) if isinstance(value, (int, float)) else value


def _number(text):
    """The number in a table cell, or None if the cell is blank."""
    return float(text) if text else None


class Dashboard:
    """The dashboard in a browser."""

    def __init__(self, page, url):
        self.page = page
        self.url = url
        self.sidebar = page.get_by_test_id("stSidebar")
        self.log = page.get_by_test_id("stExpander").get_by_test_id("stDataFrame")
        self.budget_table = page.get_by_test_id("stDataFrame").last

    # Opening and waiting

    def open(self):
        # Tall enough to show the whole page, so that nothing needs scrolling.
        self.page.set_viewport_size({"width": 1400, "height": 3400})
        self.page.goto(self.url)
        return self._ready()

    def reload(self):
        self.page.reload()
        return self._ready()

    def now_and_after_reload(self):
        """For checks that must hold on the screen and again after a reload."""
        yield "now"
        self.reload()
        yield "after a reload"

    def _ready(self):
        expect(self.page.get_by_role("button", name="Save Budget Limits")).to_be_visible(timeout=30_000)
        self.settle()
        return self

    def settle(self):
        """Wait until the app has stopped working."""
        self.page.wait_for_timeout(150)
        expect(self.page.get_by_test_id("stApp")).to_have_attribute(
            "data-test-script-state", "notRunning", timeout=20_000)

    def eventually(self, read, expected, timeout=10):
        """
        Wait for something on the screen to become what it should be. While the
        app redraws, old and new parts can be on the page together, so read the
        screen through this and never just once.
        """
        deadline = time.monotonic() + timeout
        while True:
            try:
                value = read()
            except (PlaywrightError, LookupError) as error:     # not drawn yet
                value = error
            if value == expected:
                return
            if time.monotonic() > deadline:
                raise AssertionError(f"The screen shows {value!r}, not {expected!r}")
            self.page.wait_for_timeout(100)

    # What the screen says

    def metric(self, label) -> float:
        text = self.page.get_by_test_id("stMetric").filter(has_text=label).get_by_test_id(
            "stMetricValue").inner_text()
        return float(re.sub(r"[^\d.-]", "", text))

    def top_row(self) -> tuple:
        """Total Spent, Total Income, Net Flow and Unique Merchants."""
        return tuple(self.metric(label) for label in (
            "Total Spent", "Total Income", "Net Flow", "Unique Merchants"))

    def number_in(self, pattern) -> int | None:
        """The number in a line of text such as "13 total transactions"."""
        found = re.search(pattern, self.page.get_by_test_id("stApp").inner_text())
        return int(found.group(1).replace(",", "")) if found else None

    def message(self, kind, about):
        """A message of one kind (Success, Warning or Error) that mentions `about`."""
        return self.page.get_by_test_id(f"stAlertContent{kind}").filter(has_text=re.compile(about, re.I))

    def assert_no_errors(self):
        expect(self.page.get_by_test_id("stException")).to_have_count(0)
        expect(self.page.get_by_test_id("stAlertContentError")).to_have_count(0)

    # Charts

    def chart(self, title) -> list[dict]:
        """The bars or line of the chart whose title starts with `title`."""
        for plot in self.page.evaluate(_READ_CHARTS):
            if plot["title"].startswith(title):
                return plot["traces"]
        return []

    def bars(self, title) -> dict:
        """Label to amount for a chart with horizontal bars."""
        return {
            label: _cents(amount)
            for trace in self.chart(title)
            for label, amount in zip(trace["y"], trace["x"])
        }

    def columns(self, title) -> dict:
        """(series, position) to amount for a chart with upright bars."""
        return {
            (trace["name"], position): _cents(amount)
            for trace in self.chart(title)
            for position, amount in zip(trace["x"], trace["y"])
        }

    def budget_bars(self) -> dict:
        """Category to (spent, limit) in the budget chart."""
        series = {
            trace["name"]: dict(zip(trace["y"], map(_cents, trace["x"])))
            for trace in self.chart("Budget vs Actual Spend")
        }
        spent, limit = series.get("Actual Spend", {}), series.get("Budget Limit", {})
        return {c: (spent[c], limit[c]) for c in spent}

    def running_total(self) -> list:
        """(day, total so far) in the running total chart."""
        return [
            (day[:10], _cents(total))
            for trace in self.chart("Running Spend Total")
            for day, total in zip(trace["x"], trace["y"])
        ]

    # Sidebar

    def upload(self, content: bytes, name="statement.csv"):
        with self.page.expect_response(lambda r: "/upload_file/" in r.url and r.request.method != "OPTIONS"):
            self.page.locator("input[type=file]").set_input_files(
                {"name": name, "mimeType": "text/csv", "buffer": content})
        self.page.wait_for_timeout(300)     # The button of an earlier file goes away first.
        self.settle()
        self.page.get_by_role("button", name="Process New Transactions").click()
        self.settle()

    def upload_result(self) -> list[int]:
        """The numbers in the upload message: [added, duplicates skipped]."""
        message = self.sidebar.get_by_test_id("stAlertContentSuccess")
        expect(message).to_be_visible()
        return [int(n) for n in re.findall(r"\d+", message.inner_text())]

    def _filter(self, label):
        return self.page.get_by_test_id("stMultiSelect").filter(has_text=label)

    def selected(self, label) -> list[str]:
        """What is ticked in the "Month(s)" or "Categories" filter."""
        return self._filter(label).locator("[data-tag]").evaluate_all(
            "tags => tags.map(t => t.getAttribute('aria-label'))")

    def deselect(self, label, *choices):
        for choice in choices:
            remaining = [c for c in self.selected(label) if c != choice]
            # The tags can be scrolled out of sight inside the filter box.
            self._filter(label).get_by_role("button", name=f"Remove {choice}", exact=True).dispatch_event("click")
            self.eventually(lambda: self.selected(label), remaining)
        self.settle()

    def select(self, label, choice):
        self._filter(label).get_by_role("combobox").click()
        self.page.get_by_role("option", name=choice, exact=True).click()
        self.eventually(lambda: choice in self.selected(label), True)
        self.page.keyboard.press("Escape")
        self.settle()

    def switch(self, label):
        """Turn a view option on or off."""
        self.sidebar.get_by_test_id("stCheckbox").filter(has_text=label).locator("label").click()
        self.settle()

    # Tables

    @staticmethod
    def rows(table) -> list[dict]:
        lines = table.locator("canvas table tr").evaluate_all(
            "rows => rows.map(r => [...r.querySelectorAll('td,th')].map(c => c.textContent))")
        return [dict(zip(lines[0], line)) for line in lines[1:]] if lines else []

    def _edit(self, table, find, column, text):
        """Type `text` in one cell, in the first row where `find` matches."""
        self.eventually(lambda: any(find(r) for r in self.rows(table)), True)
        row = [find(r) for r in self.rows(table)].index(True)
        target = int(table.locator("canvas table th").filter(
            has_text=re.compile(f"^{re.escape(column)}$")).get_attribute("aria-colindex"))
        editor = self.page.locator("#portal input")

        # A table that is being redrawn drops the selection, so start over if that happens.
        for _ in range(8):
            if not self._select(table, row, target):
                continue
            self.page.keyboard.press("Delete" if text == "" else "Enter")
            if text == "":
                break
            try:
                expect(editor).to_be_focused(timeout=2_000)
            except AssertionError:
                continue
            if editor.get_attribute("role") == "combobox":
                editor.press_sequentially(text)
            else:
                editor.fill(text)
            self.page.keyboard.press("Enter")
            break
        else:
            raise AssertionError(f"Could not edit {column} in row {row + 1}")
        self.page.wait_for_timeout(400)
        self.settle()

    def _select(self, table, row, target) -> bool:
        """Click in a row, then walk to a column. True if that cell has the focus."""
        line = f'canvas table tr[aria-rowindex="{row + 2}"]'
        table.click(position={"x": 120, "y": 35 + 35 * row + 17})
        self.page.wait_for_timeout(250)
        clicked = table.locator(f"{line} td:focus")
        if clicked.count() != 1:
            return False
        steps = target - int(clicked.get_attribute("aria-colindex"))
        for _ in range(abs(steps)):
            self.page.keyboard.press("ArrowRight" if steps > 0 else "ArrowLeft")
            self.page.wait_for_timeout(50)
        try:
            expect(table.locator(f'{line} td[aria-colindex="{target}"]')).to_be_focused(timeout=1_500)
        except AssertionError:
            return False
        return True

    # Transaction log

    def open_log(self):
        self.page.get_by_text("Full Transaction Log").click()
        expect(self.log).to_be_visible()
        self.eventually(lambda: self.log.locator("canvas table").count() > 0, True)
        self.settle()
        return self

    def log_rows(self) -> list[tuple]:
        """(date, amount, merchant, category) for each row in the log."""
        return [
            (r["Date"], _number(r["Amount (SGD)"]), r["Merchant"], r["Category"])
            for r in self.rows(self.log) if r["Date"]      # an empty table draws one blank row
        ]

    def log_merchants(self) -> list[str]:
        return sorted(row[2] for row in self.log_rows())

    def assert_log(self, merchants):
        """The log lists exactly these merchants, once for each transaction."""
        self.eventually(lambda: self.number_in(r"([\d,]+) rows shown"), len(merchants))
        self.eventually(self.log_merchants, sorted(merchants))

    def search(self, text):
        box = self.page.get_by_label("Search by merchant or description")
        box.fill(text)
        box.press("Enter")
        self.settle()

    def export(self) -> list[dict]:
        """Press Export and read the downloaded file."""
        with self.page.expect_download() as download:
            self.page.get_by_role("button", name="Export to CSV").click()
        text = Path(download.value.path()).read_text(encoding="utf-8")
        self.settle()
        return list(csv.DictReader(io.StringIO(text)))

    def pick_category(self, merchant, category):
        """Choose a new category in the merchant's first row, without saving."""
        self._edit(self.log, lambda r: r["Merchant"] == merchant, "Category", category)
        expect(self.page.get_by_role("button", name="Save Category Updates")).to_be_visible()

    def change_category(self, merchant, category):
        self.pick_category(merchant, category)
        self.page.get_by_role("button", name="Save Category Updates").click()
        expect(self.message("Success", "(updated|saved)")).to_be_visible()
        self.settle()

    # Budgets

    def limits(self) -> dict:
        """Category to monthly limit in the budget table. A cleared limit is None."""
        return {
            r["Category"]: _number(r["Monthly Limit (SGD)"])
            for r in self.rows(self.budget_table) if r["Category"]
        }

    def type_limit(self, category, text):
        self._edit(self.budget_table, lambda r: r["Category"] == category, "Monthly Limit (SGD)", text)

    def save_limits(self):
        self.page.get_by_role("button", name="Save Budget Limits").click()
        expect(self.message("Success", "budget")).to_be_visible()
        self.settle()

    def set_limit(self, category, text):
        self.type_limit(category, text)
        self.save_limits()
