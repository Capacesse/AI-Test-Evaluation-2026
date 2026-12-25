"""
Shared pieces for the tests: making statements, building databases, starting the
dashboard on an existing database, and driving the dashboard in a browser.

Nothing in here is a test.
"""

import contextlib
import re
import socket
import sqlite3
import subprocess
import sys
import time
import urllib.request
from io import BytesIO
from pathlib import Path

import pytest
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import expect

PROJECT = Path(__file__).resolve().parent.parent
SAMPLE_CSV = PROJECT / "bank_export_sample.csv"
CODES_TXT = PROJECT / "DBS Transaction Codes & Descriptions.txt"

if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))

from core.loader import build_code_cache, initialise_schema, load_transactions  # noqa: E402
from core.transformer import extract, transform  # noqa: E402
from transaction_codes_loader import parse_codes_file, seed_transaction_codes  # noqa: E402

HEADING = "Transaction Date,Description,Withdrawal Amount,Deposit Amount,Transaction Code"

# The browser waits this long (milliseconds) for something to appear.
WAIT = 20_000
expect.set_options(timeout=WAIT)


def known_bug(what_happens: str):
    """
    Mark a test for something ABOUT.md or TEST_PLAN.md asks for and the app does
    not do yet.

    The test states the right behaviour. It is reported as "xfailed" and does not
    fail the suite. Once the app is fixed it is reported as "xpassed": take the
    mark off then, so that the test guards the fix.
    """
    return pytest.mark.xfail(reason=f"Known bug: {what_happens}", strict=False)


# --------------------------------------------------------------------------
# Statements and databases
# --------------------------------------------------------------------------

def statement(*rows: str, heading: str = HEADING) -> bytes:
    """A DBS/POSB export with these rows, as the bytes of a CSV file."""
    return ("\n".join([heading, *rows]) + "\n").encode("utf-8")


# Three months with every kind of transaction. Worked out by hand:
#
#            spent    income   net flow   without transfers and cash
#   January  170.00  3000.00    2830.00    20.00  (food 10.10, subscriptions 9.90)
#   February 110.10  3000.00    2889.90    80.10  (food 20.20, shopping 59.90)
#   March    150.75     0.55    -150.20   150.75  (food 30.30, utilities 120.45)
#   All      430.85  6000.55    5569.70   250.85
THREE_MONTHS = statement(
    "05/01/2025,KOPITIAM BEDOK,10.10,,POS",
    "05/01/2025,SPOTIFY,9.90,,MST",
    "10/01/2025,SALARY CREDIT ACME,,3000.00,IBG",
    "15/01/2025,PAYNOW TO JOHN TAN,50.00,,ICT",
    "20/01/2025,ATM BEDOK,100.00,,AWL",
    "05/02/2025,KOPITIAM BEDOK,20.20,,POS",
    "10/02/2025,SALARY CREDIT ACME,,3000.00,IBG",
    "14/02/2025,UNIQLO ION,59.90,,POS",
    "28/02/2025,TOP-UP TO PAYLAH!,30.00,,ITR",
    "01/03/2025,KOPITIAM BEDOK,30.30,,POS",
    "10/03/2025,INTEREST EARNED,,0.55,INT",
    "31/03/2025,SINGAPORE POWER,120.45,,",
)


def import_statement(db_path, content: bytes) -> tuple[int, int, list[int]]:
    """
    Import a statement the way the dashboard does, without the dashboard.

    Gives (transactions added, duplicates skipped, lines left out).
    """
    clean = transform(extract(BytesIO(content)))
    conn = sqlite3.connect(db_path)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        added, skipped = load_transactions(conn, clean, build_code_cache(conn))
        conn.commit()
    finally:
        conn.close()
    return added, skipped, clean.attrs["left_out"]


def new_database(db_path, *statements: bytes) -> str:
    """A database with the bank's codes and these statements in it, and no sample data."""
    conn = sqlite3.connect(db_path)
    try:
        conn.row_factory = sqlite3.Row
        initialise_schema(conn)
        seed_transaction_codes(conn, parse_codes_file(str(CODES_TXT)))
        conn.commit()
    finally:
        conn.close()
    for content in statements:
        import_statement(db_path, content)
    return str(db_path)


def query(db_path, sql: str, *params) -> list[tuple]:
    """Read straight from the database file, without going through the app."""
    conn = sqlite3.connect(db_path)
    try:
        return [tuple(row) for row in conn.execute(sql, params)]
    finally:
        conn.close()


def stored(db_path) -> list[tuple]:
    """Every stored transaction as (date, amount, description), oldest first."""
    return query(
        db_path,
        "SELECT transaction_date, amount, description FROM Transactions "
        "ORDER BY transaction_date, description, amount",
    )


def snapshot(db_path) -> dict[str, list[tuple]]:
    """The full content of every table, to show that nothing at all changed."""
    names = [n for (n,) in query(
        db_path, "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"
    )]
    return {n: sorted(query(db_path, f'SELECT * FROM "{n}"'), key=repr) for n in names}


# --------------------------------------------------------------------------
# Running the dashboard on a database of our choice
# --------------------------------------------------------------------------

@contextlib.contextmanager
def running_dashboard(db_path, log_path):
    """
    Start the dashboard on `db_path` and give its address.

    `app_url` in conftest.py always starts with no database. This one is for
    tests that need their own data, a second start, or one server for several
    tests that only read.
    """
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    with open(log_path, "a", encoding="utf-8") as log:
        server = subprocess.Popen(
            [
                sys.executable, "-m", "streamlit", "run", "app.py",
                "--server.port", str(port),
                "--server.headless", "true",
                "--server.fileWatcherType", "none",
                "--browser.gatherUsageStats", "false",
                "--", "--db", str(db_path),
            ],
            cwd=PROJECT, stdout=log, stderr=subprocess.STDOUT,
        )
        try:
            deadline = time.monotonic() + 60
            while True:
                try:
                    urllib.request.urlopen(f"http://127.0.0.1:{port}/_stcore/health", timeout=1)
                    break
                except OSError:
                    if time.monotonic() > deadline:
                        raise RuntimeError("The dashboard did not start") from None
                    time.sleep(0.2)
            yield f"http://127.0.0.1:{port}"
        finally:
            server.terminate()
            server.wait(timeout=15)


@contextlib.contextmanager
def shared_page(browser):
    """A page like the `page` fixture's, for several tests that can use the same one."""
    context = browser.new_context(viewport={"width": 1400, "height": 1000})
    try:
        yield context.new_page()
    finally:
        context.close()


# --------------------------------------------------------------------------
# Driving the dashboard
# --------------------------------------------------------------------------

def eventually(read, expected, timeout: float = WAIT / 1000):
    """
    Read until the result is `expected`, and fail if it never is.

    Streamlit redraws a page piece by piece, so a single look straight after a
    click can still see the old numbers.
    """
    deadline = time.monotonic() + timeout
    while True:
        try:
            actual = read()
        except (PlaywrightError, LookupError, ValueError) as error:  # not drawn yet, or half drawn
            actual = error
        if actual == expected:
            return
        if time.monotonic() > deadline:
            raise AssertionError(f"Expected {expected!r}\nbut it stayed {actual!r}")
        time.sleep(0.1)


_READ_CHARTS = """
() => [...document.querySelectorAll('.js-plotly-plot')]
    .filter(g => g._fullLayout && g._fullData)
    .map(g => ({
        title: ((g.layout.title || {}).text || '').replace(/<[^>]+>/g, ''),
        notes: (g.layout.annotations || []).map(a => a.text),
        traces: g._fullData.map(t => ({
            name: t.name,
            x: Array.from(t.x || []),
            y: Array.from(t.y || []),
        })),
    }))
"""

_READ_GRID = """
grid => [...grid.querySelectorAll('canvas table tr')].map(
    row => [...row.querySelectorAll('th, td')].map(cell => cell.textContent))
"""

_SELECTED_CELL = """
grid => {
    const cell = grid.querySelector('td[aria-selected="true"]');
    return cell && [Number(cell.getAttribute('aria-colindex')) - 1,
                    Number(cell.parentElement.getAttribute('aria-rowindex')) - 2];
}
"""

_SETTLED = """
() => {
    const app = document.querySelector('[data-testid="stApp"]');
    return app && app.dataset.testScriptState === 'notRunning'
        && !document.querySelector('[data-stale="true"]');
}
"""


class Dashboard:
    """The running dashboard, in the words of ABOUT.md rather than of the page's HTML."""

    def __init__(self, page, url: str):
        self.page = page
        self.url = url
        self.sidebar = page.get_by_test_id("stSidebar")
        self.open()

    # -- opening ------------------------------------------------------------

    def open(self) -> "Dashboard":
        """Load the page, or load it again. Filters go back to how they start."""
        self.page.goto(self.url)
        expect(self._metric_card("Total Spent")).to_be_visible(timeout=60_000)
        self.settle()
        return self

    def settle(self) -> None:
        """Wait until Streamlit has finished drawing."""
        self.page.wait_for_function(_SETTLED, timeout=WAIT)

    def assert_no_error(self) -> None:
        self.settle()
        expect(self.page.get_by_test_id("stException")).to_have_count(0)
        expect(self.errors).to_have_count(0)

    # -- top row ------------------------------------------------------------

    def _metric_card(self, label: str):
        return self.page.get_by_test_id("stMetric").filter(has_text=label)

    def metric(self, label: str) -> str:
        return self._metric_card(label).get_by_test_id("stMetricValue").inner_text().strip()

    def top_row(self) -> tuple[float, float, float, float]:
        """(Total Spent, Total Income, Net Flow, Unique Merchants) as numbers."""
        return tuple(
            float(re.sub(r"[^\d.-]", "", self.metric(label)))
            for label in ("Total Spent", "Total Income", "Net Flow", "Unique Merchants")
        )

    # -- charts -------------------------------------------------------------

    def charts(self) -> list[dict]:
        return self.page.evaluate(_READ_CHARTS)

    def chart(self, title: str) -> dict:
        """The chart whose title starts with `title`."""
        found = [c for c in self.charts() if c["title"].startswith(title)]
        if len(found) != 1:
            raise LookupError(f"{len(found)} charts are called {title!r}")
        return found[0]

    def bars(self, title: str) -> dict[str, float]:
        """A sideways bar chart as {label: length to the cent}."""
        return {
            label: round(length, 2)
            for trace in self.chart(title)["traces"]
            for label, length in zip(trace["y"], trace["x"])
        }

    def budget_bars(self) -> dict[str, dict[str, float]]:
        """The budget chart as {"Actual Spend": {category: amount}, "Budget Limit": {...}}."""
        return {
            trace["name"]: {c: round(v, 2) for c, v in zip(trace["y"], trace["x"])}
            for trace in self.chart("Budget vs Actual Spend")["traces"]
        }

    # -- sidebar ------------------------------------------------------------

    def upload(self, content: bytes, name: str = "statement.csv") -> None:
        """Choose a file and press the button that imports it."""
        if self.process_button.count():  # take the file from last time away first
            self.sidebar.get_by_test_id("stFileUploader").get_by_role(
                "button", name=re.compile("^Remove ")).click()
            expect(self.process_button).to_have_count(0)
        self.page.get_by_test_id("stFileUploaderDropzoneInput").set_input_files(
            {"name": name, "mimeType": "text/csv", "buffer": content}
        )
        self.process_button.click()
        self.settle()

    @property
    def process_button(self):
        return self.sidebar.get_by_role("button", name="Process New Transactions")

    def message(self, pattern: str):
        """A coloured message box whose text matches, ignoring case."""
        return self.page.get_by_test_id("stAlert").filter(has_text=re.compile(pattern, re.IGNORECASE))

    @property
    def errors(self):
        return self.page.get_by_test_id("stAlertContentError")

    def _filter(self, label: str):
        return self.sidebar.get_by_test_id("stMultiSelect").filter(
            has=self.page.get_by_role("combobox", name=label)
        ).locator(".react-aria-ComboBox")

    def selected(self, label: str) -> list[str]:
        tags = self._filter(label).locator("[data-tag]")
        return [t.get_attribute("aria-label") for t in tags.all()]

    def remove(self, label: str, *values: str) -> None:
        for value in values:
            self._filter(label).get_by_role(
                "button", name=f"Remove {value}", exact=True, include_hidden=True
            ).click()
            self._wait_for_filter(label, value, present=False)

    def clear(self, label: str) -> None:
        self._filter(label).get_by_role("button", name="Clear all").click()
        eventually(lambda: self.selected(label), [])
        self.settle()

    def add(self, label: str, value: str) -> None:
        self._filter(label).get_by_role("combobox").click()
        self.page.get_by_role("option", name=value, exact=True).click()
        self.page.keyboard.press("Escape")
        self._wait_for_filter(label, value, present=True)

    def _wait_for_filter(self, label: str, value: str, present: bool) -> None:
        eventually(lambda: value in self.selected(label), present)
        self.settle()

    def tick(self, label: str) -> None:
        self.sidebar.get_by_test_id("stCheckbox").filter(has_text=label).locator("label").first.click()
        expect(self.sidebar.get_by_role("checkbox", name=label)).to_be_checked()
        self.settle()

    # -- tables -------------------------------------------------------------

    def open_log(self) -> None:
        self.page.get_by_test_id("stExpander").get_by_text("Full Transaction Log").click()
        expect(self.search_box).to_be_visible()
        expect(self.log).to_be_visible()

    @property
    def search_box(self):
        return self.page.get_by_role("textbox", name=re.compile("Search by merchant"))

    def search(self, text: str) -> None:
        self.search_box.fill(text)
        self.search_box.press("Enter")
        self.settle()

    @property
    def log(self):
        return self.page.get_by_test_id("stExpander").get_by_test_id("stDataFrame")

    @property
    def budgets(self):
        # The budget table is the last one on the page.
        return self.page.get_by_test_id("stDataFrame").last

    def rows(self, grid) -> list[dict[str, str]]:
        """The rows of a table that are in view, as {heading: text}."""
        # A table that has just become empty can keep a row with nothing in it.
        table = grid.evaluate(_READ_GRID)
        return [dict(zip(table[0], row)) for row in table[1:] if any(row)] if table else []

    def row_count(self, grid) -> int:
        """How many rows a table has, counting those that need scrolling."""
        return int(grid.locator("canvas table").get_attribute("aria-rowcount")) - 1

    def go_to_cell(self, grid, heading: str, row: int) -> None:
        """
        Select one cell. The table is a drawing, so there are no cells to click:
        this clicks the first one and walks to the right one with the arrow keys.
        """
        grid.scroll_into_view_if_needed()
        eventually(lambda: heading in (grid.evaluate(_READ_GRID) or [[]])[0], True)
        column = grid.evaluate(_READ_GRID)[0].index(heading)
        grid.locator(".dvn-scroller").click(position={"x": 60, "y": 52})
        eventually(lambda: grid.evaluate(_SELECTED_CELL), [0, 0])
        for _ in range(column):
            self.page.keyboard.press("ArrowRight")
        for _ in range(row):
            self.page.keyboard.press("ArrowDown")
        eventually(lambda: grid.evaluate(_SELECTED_CELL), [column, row])

    def _type_in_cell(self, grid, heading: str, row: int, text: str) -> None:
        self.go_to_cell(grid, heading, row)
        self.page.keyboard.press("Enter")
        # Keys pressed before the cell's editor has the focus would be lost.
        self.page.wait_for_function("""() => {
            const portal = document.querySelector('#portal');
            return portal && document.activeElement && document.activeElement.tagName === 'INPUT'
                && portal.contains(document.activeElement);
        }""", timeout=WAIT)
        self.page.wait_for_timeout(100)
        self.page.keyboard.press("ControlOrMeta+A")
        self.page.keyboard.type(text, delay=30)
        self.page.wait_for_timeout(300)  # Enter too soon would keep the old value
        self.page.keyboard.press("Enter")
        expect(self.page.locator("#portal [id^='gdg-overlay']")).to_have_count(0)
        self._send_edit()

    def _send_edit(self) -> None:
        # The table waits a moment after the last key before it sends an edit.
        self.page.wait_for_timeout(500)
        self.settle()

    def choose_category(self, row: int, category: str) -> None:
        """Pick a category in the transaction log, without saving it."""
        self._type_in_cell(self.log, "Category", row, category)
        eventually(lambda: self.rows(self.log)[row]["Category"], category)

    def save_categories(self) -> None:
        self.page.get_by_role("button", name="Save Category Updates").click()
        self.settle()

    def limits(self) -> dict[str, float]:
        """The budget table as {category: monthly limit}. An empty cell counts as 0."""
        return {
            row["Category"]: float(row["Monthly Limit (SGD)"] or 0) for row in self.rows(self.budgets)
        }

    def _budget_row(self, category: str) -> int:
        self.budgets.scroll_into_view_if_needed()
        eventually(lambda: category in self.limits(), True)
        return list(self.limits()).index(category)

    def type_limit(self, category: str, text: str) -> None:
        """Type a monthly limit into the budget table, without saving it."""
        for attempt in (1, 2, 3):
            self._type_in_cell(self.budgets, "Monthly Limit (SGD)", self._budget_row(category), text)
            if text.startswith("-"):  # what a negative limit turns into is for the test to check
                return
            try:
                eventually(lambda: self.limits().get(category), float(text), timeout=4)
                return
            except AssertionError:
                if attempt == 3:
                    raise

    def clear_limit(self, category: str) -> None:
        self.go_to_cell(self.budgets, "Monthly Limit (SGD)", self._budget_row(category))
        self.page.keyboard.press("Delete")
        # The cell can go on showing the old number until the limits are saved.
        self._send_edit()

    def save_budgets(self) -> None:
        self.page.get_by_role("button", name="Save Budget Limits").click()
        self.settle()
