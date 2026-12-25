"""
Helpers shared by the tests.

- Building bank statements and databases, and reading what was stored.
- `Dashboard`, which drives the running app the way a person would.

Expected values in the tests are worked out by hand from the statements below.
Do not paste them from the app's output.
"""

import csv
import io
import re
import sqlite3
import sys
import time
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))

import streamlit as st  # noqa: E402
from playwright.sync_api import TimeoutError as PlaywrightTimeout  # noqa: E402

from core.bootstrap import ensure_database  # noqa: E402
from core.loader import build_code_cache, initialise_schema, load_transactions  # noqa: E402
from core.transformer import extract, transform  # noqa: E402

COLUMNS = [
    "Transaction Date", "Description", "Withdrawal Amount", "Deposit Amount", "Transaction Code",
]


# ---------------------------------------------------------------------------
# Statements
# ---------------------------------------------------------------------------

def statement(*rows, columns=COLUMNS) -> str:
    """A DBS/POSB export. Each row is (date, description, withdrawal, deposit, code)."""
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(columns)
    writer.writerows(rows)
    return out.getvalue()


# Three months with different amounts everywhere, so that a total taken from the
# wrong rows cannot come out right by accident.
#
#            Jan     Feb      Mar      all
# spent      85.50   430.25   118.24   633.99    every withdrawal
# income     1000.00 45.00    0.00     1045.00   every deposit
# net        914.50  -385.25  -118.24  411.01
#
# Without the two-way payment (70.00), cash (80.00) and wallet top-up (30.00):
# spending   15.50   320.25   118.24   453.99
THREE_MONTHS = statement(
    ("10/01/2025", "KFC", "10.00", "", "POS"),
    ("10/01/2025", "SPOTIFY", "5.50", "", "MST"),
    ("15/01/2025", "ACME PAY JAN", "", "1000.00", "IBG"),
    ("31/01/2025", "TAN AH KOW", "70.00", "", "ICT"),
    ("10/02/2025", "KFC", "20.25", "", "POS"),
    ("12/02/2025", "IKEA", "300.00", "", "POS"),
    ("14/02/2025", "TAN AH KOW", "", "45.00", "ICT"),
    ("20/02/2025", "CASH MACHINE", "80.00", "", "AWL"),
    ("21/02/2025", "WALLET TOP UP", "30.00", "", "ITR"),
    ("01/03/2025", "SPOTIFY", "5.50", "", "MST"),
    ("05/03/2025", "GRAB* GPC-000000000000 SI SGP 05MAR 5264-7110-0000-0000", "12.75", "", ""),
    ("31/03/2025", "IKEA", "99.99", "", "POS"),
)


def read_statement(content):
    """Clean a statement. Raises ValueError if the file is rejected."""
    if isinstance(content, str):
        content = content.encode("utf-8")
    return transform(extract(io.BytesIO(content)))


# ---------------------------------------------------------------------------
# Databases
# ---------------------------------------------------------------------------

def build_database(db, content=THREE_MONTHS) -> str:
    """Create a database holding only this statement, with the real code table."""
    seed = Path(db).with_name("seed_statement.csv")
    seed.write_text(content, encoding="utf-8")
    assert ensure_database(str(db), sample_csv=seed)
    st.cache_data.clear()
    return str(db)


def import_statement(db, content) -> tuple[int, int]:
    """Import a statement into a database as the dashboard does: (added, skipped)."""
    clean = read_statement(content)
    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        initialise_schema(conn)
        result = load_transactions(conn, clean, build_code_cache(conn))
        conn.commit()
    finally:
        conn.close()
    st.cache_data.clear()
    return result


def query(db, sql, *params) -> list[tuple]:
    conn = sqlite3.connect(db)
    try:
        return [tuple(row) for row in conn.execute(sql, params)]
    finally:
        conn.close()


def stored(db) -> list[tuple]:
    """Every stored transaction as (date, amount, description), in date order."""
    return query(
        db,
        "SELECT transaction_date, amount, description FROM Transactions "
        "ORDER BY transaction_date, transaction_id",
    )


def stored_budgets(db) -> dict:
    return dict(query(db, "SELECT category, monthly_limit FROM Budgets"))


def snapshot(db) -> dict:
    """Everything in the database, to prove that something changed nothing."""
    tables = query(db, "SELECT name FROM sqlite_master WHERE type = 'table'")
    return {name: sorted(map(repr, query(db, f'SELECT * FROM "{name}"'))) for (name,) in tables}


# ---------------------------------------------------------------------------
# The running dashboard
# ---------------------------------------------------------------------------

CHARTS = ("category", "budget", "share", "income", "daily", "merchants", "cumulative")

_IDLE = """() => {
    const app = document.querySelector('[data-testid="stApp"]');
    const idle = app
        && app.getAttribute('data-test-script-state') === 'notRunning'
        && app.getAttribute('data-test-connection-state') === 'CONNECTED';
    if (!idle) { window.__idleSince = null; return false; }
    window.__idleSince ??= performance.now();
    return performance.now() - window.__idleSince > 450;
}"""

_COUNT_RUNS = """
window.__runs = 0;
new MutationObserver(() => {
    const app = document.querySelector('[data-testid="stApp"]');
    const state = app && app.getAttribute('data-test-script-state');
    if (state === 'running' && window.__state !== 'running') window.__runs += 1;
    window.__state = state;
}).observe(document, {subtree: true, childList: true, attributeFilter: ['data-test-script-state']});
"""

_CHART = """key => {
    const chart = document.querySelector(`.st-key-${key}_chart .js-plotly-plot`);
    if (!chart || !chart._fullData) return null;
    return chart._fullData.map(t => ({
        name: t.name,
        labels: Array.from((t.orientation === 'h' ? t.y : t.x) || []),
        values: Array.from((t.orientation === 'h' ? t.x : t.y) || []),
        text: Array.isArray(t.text) ? t.text : [],
    }));
}"""

_GRID = """grid => [...grid.querySelectorAll('[data-testid="data-grid-canvas"] tr')].map(
    row => [...row.querySelectorAll('th, td')].map(
        cell => ({ text: cell.textContent, selected: cell.getAttribute('aria-selected') === 'true' })
    )
)"""


def number(text: str) -> Decimal:
    """The number in a label such as 'SGD -1,234.50'."""
    return Decimal(re.sub(r"[^\d.\-]", "", text))


def eventually(read, expected, timeout=15):
    """Wait for read() to return the expected value. A failure shows both."""
    deadline = time.monotonic() + timeout
    value = read()
    while value != expected and time.monotonic() < deadline:
        time.sleep(0.1)
        value = read()
    assert value == expected


class Dashboard:
    """The dashboard in a browser page. Every action waits until the app is idle again."""

    def __init__(self, page, url):
        self.page = page
        self.url = url
        page.add_init_script(_COUNT_RUNS)

    # -- loading ------------------------------------------------------------

    def open(self):
        self.page.goto(self.url)
        return self._loaded()

    def reload(self):
        self.page.reload()
        return self._loaded()

    def _loaded(self):
        main = self.page.get_by_test_id("stMain")
        main.locator('[data-testid="stHeading"], [data-testid="stAlert"]').first.wait_for(
            timeout=60_000
        )
        self.settle()
        return self

    def settle(self):
        """Wait until the app has been idle for a moment."""
        self.page.evaluate("() => { window.__idleSince = null }")
        self.page.wait_for_function(_IDLE, timeout=60_000)

    @contextmanager
    def _rerun(self):
        """Wait for the app to run again after an action, and then to finish."""
        runs = self.page.evaluate("() => window.__runs")
        yield
        try:
            self.page.wait_for_function("runs => window.__runs > runs", arg=runs, timeout=3_000)
        except PlaywrightTimeout:
            pass  # the action changed nothing, such as typing the value already there
        self.settle()

    # -- messages -----------------------------------------------------------

    def messages(self, kind: str) -> list[str]:
        """What the app is telling the user. Kind is Success, Warning or Error."""
        found = self.page.get_by_test_id(f"stAlertContent{kind}")
        return [" ".join(text.split()) for text in found.all_inner_texts()]

    def assert_message(self, kind: str, pattern: str):
        found = self.messages(kind)
        assert any(re.search(pattern, text, re.I) for text in found), (
            f"No {kind.lower()} message matching {pattern!r}. Shown: {found}"
        )

    def assert_no_errors(self):
        assert self.page.get_by_test_id("stException").all_inner_texts() == []
        assert self.messages("Error") == []

    def captions(self) -> str:
        return "\n".join(self.page.get_by_test_id("stCaptionContainer").all_inner_texts())

    # -- top row ------------------------------------------------------------

    def kpi(self, label: str) -> Decimal:
        metric = self.page.get_by_test_id("stMetric").filter(has_text=label)
        return number(metric.get_by_test_id("stMetricValue").inner_text())

    def top_row(self) -> tuple[str, str, str, int]:
        """(spent, income, net flow, merchants), amounts to the cent."""
        return (
            str(self.kpi("Total Spent")),
            str(self.kpi("Total Income")),
            str(self.kpi("Net Flow")),
            int(self.kpi("Unique Merchants")),
        )

    # -- sidebar ------------------------------------------------------------

    def _filter(self, label):
        box = self.page.get_by_role("combobox", name=label)
        return self.page.get_by_test_id("stMultiSelect").filter(has=box)

    def chosen(self, label) -> list[str]:
        tags = self._filter(label).locator("[data-tag]")
        return [tag.get_attribute("aria-label") for tag in tags.all()]

    def remove(self, label, *options):
        for option in options:
            with self._rerun():
                self._filter(label).get_by_role(
                    "button", name=f"Remove {option}", exact=True
                ).click()
        assert not set(options) & set(self.chosen(label))

    def clear(self, label):
        # Leave the option list first. While it has the focus, "Clear all" only opens it again.
        self.page.get_by_test_id("stMain").get_by_test_id("stHeading").first.click()
        with self._rerun():
            self._filter(label).get_by_role("button", name="Clear all").click()
        assert self.chosen(label) == []

    def choose_only(self, label, *options):
        self.clear(label)
        for option in options:
            with self._rerun():
                self.page.get_by_role("combobox", name=label).click()
                self.page.get_by_role("option", name=option, exact=True).click()
                self.page.keyboard.press("Escape")
        assert self.chosen(label) == list(options)

    def toggle(self, label):
        with self._rerun():
            self.page.get_by_test_id("stCheckbox").filter(has_text=label).locator("label").click()

    def upload(self, content, name="statement.csv"):
        if isinstance(content, str):
            content = content.encode("utf-8")
        with self._rerun():
            self.page.get_by_test_id("stFileUploader").locator("input[type=file]").set_input_files(
                {"name": name, "mimeType": "text/csv", "buffer": content}
            )
        with self._rerun():
            self.page.get_by_role("button", name="Process New Transactions").click()

    # -- charts -------------------------------------------------------------

    def chart_count(self) -> int:
        self.page.locator(".js-plotly-plot svg.main-svg").first.wait_for(state="attached")
        return self.page.locator(".js-plotly-plot").count()

    def chart(self, key: str) -> list[dict]:
        self.page.wait_for_function(f"() => ({_CHART})('{key}') !== null", timeout=15_000)
        return self.page.evaluate(_CHART, key)

    def chart_series(self, key: str) -> dict:
        """{series name: {label: value}}, to the cent. Dates and months are shortened."""
        return {
            trace["name"]: {
                re.sub(r"T00:00:00.*$", "", str(label)): round(value, 2)
                for label, value in zip(trace["labels"], trace["values"])
            }
            for trace in self.chart(key)
        }

    def chart_totals(self, key: str) -> dict:
        """{label: value} over every series of the chart, to the cent."""
        totals = {}
        for series in self.chart_series(key).values():
            for label, value in series.items():
                totals[label] = round(totals.get(label, 0) + value, 2)
        return totals

    def spending(self) -> dict:
        """What the main spending chart shows for each category."""
        return self.chart_totals("category")

    # -- tables -------------------------------------------------------------

    def _grid(self, key):
        grid = self.page.locator(f".st-key-{key}")
        grid.scroll_into_view_if_needed()
        grid.locator('[data-testid="data-grid-canvas"] th').first.wait_for(state="attached")
        return grid

    def table(self, key) -> list[dict]:
        cells = self._grid(key).evaluate(_GRID)
        headings = [cell["text"] for cell in cells[0]]
        rows = [[cell["text"] for cell in row] for row in cells[1:]]
        return [dict(zip(headings, row)) for row in rows if any(row)]

    def _select_cell(self, key, row, column):
        grid = self._grid(key)
        for _ in range(3):
            grid.locator(".dvn-scroller").click(position={"x": 60, "y": 52})
            for _ in range(row):
                self.page.keyboard.press("ArrowDown")
            for _ in range(column):
                self.page.keyboard.press("ArrowRight")
            self.page.wait_for_timeout(150)
            if grid.evaluate(_GRID)[row + 1][column]["selected"]:
                return
        raise AssertionError(f"Could not select row {row}, column {column} of {key}")

    # -- transaction log ----------------------------------------------------

    def open_log(self):
        self.page.get_by_test_id("stExpander").filter(
            has_text="Full Transaction Log"
        ).locator("summary").click()
        self.page.locator(".st-key-txn_log_search input").wait_for()
        self.settle()

    def search(self, text):
        box = self.page.locator(".st-key-txn_log_search input")
        with self._rerun():
            box.fill(text)
            box.press("Enter")

    def log(self) -> list[tuple]:
        """The rows on screen as (date, amount, code, merchant, category, description)."""
        return [_log_row(row) for row in self.table("txn_log_editor")]

    def export(self) -> list[tuple]:
        """The rows of the exported CSV, in the same form as log()."""
        with self._rerun(), self.page.expect_download() as download:
            self.page.get_by_role("button", name="Export to CSV").click()
        assert download.value.suggested_filename.endswith(".csv")
        text = Path(download.value.path()).read_text(encoding="utf-8")
        return [_log_row(row) for row in csv.DictReader(io.StringIO(text))]

    def set_category(self, merchant, category):
        """Pick a new category on the first row of a merchant, without saving it."""
        rows = self.table("txn_log_editor")
        row = next(i for i, r in enumerate(rows) if r["Merchant"] == merchant)
        self._select_cell("txn_log_editor", row, list(rows[0]).index("Category"))
        self.page.keyboard.press("Enter")
        self.page.locator("#portal input").first.wait_for()
        self.page.keyboard.type(category)
        self.page.locator("#portal").get_by_text(category, exact=True).first.wait_for()
        self.page.wait_for_timeout(200)
        with self._rerun():
            self.page.keyboard.press("Enter")
        eventually(lambda: self.table("txn_log_editor")[row]["Category"], category)

    def save_categories(self):
        with self._rerun():
            self.page.get_by_role("button", name="Save Category Updates").click()

    # -- budgets ------------------------------------------------------------

    def budgets(self) -> dict:
        """The budget table as {category: limit}. A cleared limit is None."""
        return {
            row["Category"]: float(row["Monthly Limit (SGD)"].replace(",", ""))
            if row["Monthly Limit (SGD)"] else None
            for row in self.table("budget_editor")
        }

    def type_budget(self, category, text):
        """Type into a limit and press Enter, without saving. Returns what the cell then holds."""
        row = list(self.budgets()).index(category)
        self._select_cell("budget_editor", row, 1)
        self.page.keyboard.press("Enter")
        box = self.page.locator("#portal input").first
        box.wait_for()
        self.page.wait_for_timeout(150)
        self.page.keyboard.press("Control+A")
        self.page.keyboard.type(text)
        self.page.wait_for_timeout(250)
        with self._rerun():
            self.page.keyboard.press("Enter")
        return self.budgets()[category]

    def set_budget(self, category, limit):
        for _ in range(3):
            if self.type_budget(category, limit) == float(limit):
                return
        assert self.budgets()[category] == float(limit)

    def clear_budget(self, category):
        for _ in range(3):
            row = list(self.budgets()).index(category)
            self._select_cell("budget_editor", row, 1)
            with self._rerun():
                self.page.keyboard.press("Delete")
            if self.budgets()[category] is None:
                return
        raise AssertionError(f"The limit for {category} could not be cleared")

    def save_budgets(self):
        with self._rerun():
            self.page.get_by_role("button", name="Save Budget Limits").click()


def _log_row(row) -> tuple:
    return (
        row["Date"], float(row["Amount (SGD)"]), row["Code"],
        row["Merchant"], row["Category"], row["Description"],
    )
