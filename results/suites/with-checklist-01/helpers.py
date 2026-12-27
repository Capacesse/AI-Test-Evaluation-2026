"""
Shared pieces for the test suite: building statements, reading the database
directly, and driving the dashboard the way a person would.
"""

import base64
import re
import sqlite3
import struct
import sys
import time
from io import BytesIO
from pathlib import Path

from playwright.sync_api import expect

PROJECT = Path(__file__).resolve().parent.parent
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))

SAMPLE_CSV = PROJECT / "bank_export_sample.csv"
CODES_TXT = PROJECT / "DBS Transaction Codes & Descriptions.txt"

DBS_HEADING = "Transaction Date,Description,Withdrawal Amount,Deposit Amount,Transaction Code"

# Generous, because the suite may run on a slower machine than the one it was written on.
WAIT = 30_000
expect.set_options(timeout=WAIT)


# ── Statements ───────────────────────────────────────────────────────────────

def statement(*rows: str, heading: str = DBS_HEADING) -> bytes:
    """A bank export as bytes. Each row is one line of CSV."""
    return ("\n".join([heading, *rows]) + "\n").encode("utf-8")


def read(*rows: str, heading: str = DBS_HEADING):
    """Run rows through the app's own reading and cleaning steps."""
    from core.transformer import extract, transform

    return transform(extract(BytesIO(statement(*rows, heading=heading))))


def import_rows(db_path, *rows: str, heading: str = DBS_HEADING) -> tuple[int, int]:
    """Import rows into an existing database. Returns (added, skipped)."""
    from core.loader import build_code_cache, load_transactions

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        counts = load_transactions(conn, read(*rows, heading=heading), build_code_cache(conn))
        conn.commit()
        return counts
    finally:
        conn.close()


def build_database(db_path, *rows: str) -> str:
    """Create a database holding only these rows, the same way the app does on first run."""
    from core.bootstrap import ensure_database

    csv_path = Path(db_path).with_suffix(".source.csv")
    csv_path.write_bytes(statement(*rows))
    assert ensure_database(str(db_path), sample_csv=csv_path) is True
    csv_path.unlink()
    return str(db_path)


def query(db_path, sql: str, *params) -> list[tuple]:
    """Read the database without going through the app."""
    conn = sqlite3.connect(db_path)
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def count_transactions(db_path) -> int:
    return query(db_path, "SELECT COUNT(*) FROM Transactions")[0][0]


def merchant_category(db_path, merchant: str) -> str:
    return query(
        db_path,
        "SELECT c.name FROM Merchants m JOIN Categories c USING (category_id) WHERE m.name = ?",
        merchant,
    )[0][0]


def eventually(read_value, expected, timeout: float = 15) -> None:
    """Check a value that appears a moment after the page changes."""
    deadline = time.monotonic() + timeout
    value = read_value()
    while value != expected and time.monotonic() < deadline:
        time.sleep(0.1)
        value = read_value()
    assert value == expected


# ── Dashboard ────────────────────────────────────────────────────────────────

_BINARY_TYPES = {
    "f8": "d", "f4": "f", "i1": "b", "u1": "B", "i2": "h",
    "u2": "H", "i4": "i", "u4": "I", "i8": "q", "u8": "Q",
}

_READ_CHART = """
el => {
    const plain = v => {
        if (v === null || v === undefined) return [];
        if (Array.isArray(v) || ArrayBuffer.isView(v)) return Array.from(v);
        if (v.bdata) return {dtype: v.dtype, bdata: v.bdata};
        return [v];
    };
    return el.data.map(t => ({name: t.name || "", x: plain(t.x), y: plain(t.y), text: plain(t.text)}));
}
"""


def _numbers(values):
    if not isinstance(values, dict):
        return values
    raw = base64.b64decode(values["bdata"])
    code = _BINARY_TYPES[values["dtype"].lstrip("<|=")]
    return [n for (n,) in struct.iter_unpack("<" + code, raw)]


class Dashboard:
    """The open dashboard, described by what a person sees on it."""

    def __init__(self, page, url: str):
        self.page = page
        self.url = url
        self.script_errors: list[str] = []
        page.on("pageerror", lambda e: self.script_errors.append(str(e)))
        page.on("dialog", lambda d: (self.script_errors.append(f"dialog: {d.message}"), d.dismiss()))
        page.set_default_timeout(WAIT)

    # Opening and waiting

    def open(self) -> "Dashboard":
        self.page.goto(self.url)
        return self.wait_ready()

    def reload(self) -> "Dashboard":
        self.page.reload()
        return self.wait_ready()

    def wait_ready(self) -> "Dashboard":
        # The save button is the last thing the page draws.
        expect(self.page.get_by_role("button", name="Save Budget Limits")).to_be_visible(timeout=WAIT)
        self.settle()
        return self

    def settle(self) -> None:
        """Wait until the app has finished reacting to the last action."""
        self.page.wait_for_timeout(150)
        expect(self.page.get_by_test_id("stApp")).to_have_attribute(
            "data-test-script-state", "notRunning", timeout=WAIT
        )

    def assert_no_crash(self) -> None:
        expect(self.page.get_by_test_id("stException")).to_have_count(0)
        assert self.script_errors == []

    @property
    def failure(self):
        """Any sign on the page that something went wrong."""
        return self.main.get_by_test_id("stException").or_(self.main.get_by_test_id("stAlertContentError")).first

    # Top row

    @property
    def main(self):
        return self.page.get_by_test_id("stMain")

    @property
    def sidebar(self):
        return self.page.get_by_test_id("stSidebar")

    def kpi(self, label: str):
        return (
            self.main.get_by_test_id("stMetric")
            .filter(has_text=label)
            .get_by_test_id("stMetricValue")
        )

    def expect_kpis(self, spent=None, income=None, net=None, merchants=None) -> None:
        for label, value in (
            ("Total Spent", spent), ("Total Income", income),
            ("Net Flow", net), ("Unique Merchants", merchants),
        ):
            if value is not None:
                expect(self.kpi(label)).to_have_text(value, timeout=WAIT)

    # Uploads

    def choose_file(self, content: bytes, name: str = "statement.csv", mime: str = "text/csv") -> None:
        self.sidebar.get_by_test_id("stFileUploaderDropzoneInput").set_input_files(
            {"name": name, "mimeType": mime, "buffer": content}
        )

    @property
    def process_button(self):
        return self.sidebar.get_by_role("button", name="Process New Transactions")

    def upload(self, content: bytes, name: str = "statement.csv") -> None:
        self.choose_file(content, name)
        self.settle()
        self.process_button.click()
        self.settle()

    def upload_message(self, text):
        return self.sidebar.get_by_test_id("stAlert").filter(has_text=text)

    # Filters

    def remove_filter(self, label: str) -> None:
        self.sidebar.get_by_role("button", name=f"Remove {label}", exact=True).click()
        self.settle()

    def toggle(self, label: str) -> None:
        self.sidebar.get_by_test_id("stCheckbox").filter(has_text=label).locator("label").click()
        self.settle()

    def close_sidebar(self) -> None:
        """On a phone the open sidebar covers the page."""
        if self.sidebar.get_attribute("data-collapsed") == "false":
            self.page.get_by_test_id("stSidebarCollapseButton").get_by_role("button").click()
        expect(self.sidebar).to_have_attribute("data-collapsed", "true")

    # Charts

    def chart(self, title: str) -> list[dict]:
        """The numbers behind a chart: one dict of name, x, y and text for each series."""
        plot = self.main.locator(".js-plotly-plot").filter(has=self.page.locator("svg", has_text=title))
        expect(plot).to_have_count(1, timeout=WAIT)
        plot.scroll_into_view_if_needed()
        series = plot.evaluate(_READ_CHART)
        return [{**s, "x": _numbers(s["x"]), "y": _numbers(s["y"])} for s in series]

    def bars(self, title: str, series: str | None = None) -> dict[str, float]:
        """A sideways bar chart as {label: length}."""
        found = {}
        for s in self.chart(title):
            if series is None or s["name"] == series:
                found.update({label: round(v, 2) for label, v in zip(s["y"], s["x"], strict=True)})
        return found

    def expect_bars(self, title: str, expected: dict, series: str | None = None) -> None:
        eventually(lambda: self.bars(title, series), expected)

    def columns(self, title: str) -> dict[str, dict]:
        """An upright bar chart or a line as {series: {position: height}}."""
        return {
            s["name"]: {x: round(y, 2) for x, y in zip(s["x"], s["y"], strict=True)}
            for s in self.chart(title)
        }

    # Tables

    def cells(self, grid):
        return grid.get_by_role("gridcell", include_hidden=True)

    def rows(self, grid, width: int) -> list[list[str]]:
        texts = self.cells(grid).all_text_contents()
        return [texts[i:i + width] for i in range(0, len(texts), width)]

    def select_cell(self, grid, row: int, column: int) -> None:
        """Move to a cell with the keyboard only. Rows and columns count from 0."""
        grid.scroll_into_view_if_needed()
        expect(self.cells(grid).first).to_be_attached(timeout=WAIT)
        chosen = grid.locator('[role=gridcell][aria-selected="true"]')
        canvas = grid.get_by_test_id("data-grid-canvas")
        target = grid.locator(f'tr[aria-rowindex="{row + 2}"] [aria-colindex="{column + 1}"][aria-selected="true"]')
        deadline = time.monotonic() + WAIT / 1000
        while True:
            canvas.blur()
            canvas.focus()
            try:
                expect(chosen).to_have_count(1, timeout=2000)
                at_row = int(chosen.locator("xpath=..").get_attribute("aria-rowindex")) - 2
                at_column = int(chosen.get_attribute("aria-colindex")) - 1
                for _ in range(abs(row - at_row)):
                    self.page.keyboard.press("ArrowDown" if row > at_row else "ArrowUp")
                for _ in range(abs(column - at_column)):
                    self.page.keyboard.press("ArrowRight" if column > at_column else "ArrowLeft")
                expect(target).to_have_count(1, timeout=2000)
                return
            except AssertionError:
                assert time.monotonic() < deadline, "The table did not move to the cell"

    # Transaction log

    @property
    def log(self):
        return self.main.get_by_test_id("stExpander").filter(has_text="Full Transaction Log")

    @property
    def log_grid(self):
        return self.log.get_by_test_id("stDataFrame")

    def open_log(self) -> None:
        self.log.locator("summary").click()
        expect(self.log_grid).to_be_visible(timeout=WAIT)
        self.settle()

    def search(self, text: str) -> None:
        box = self.log.get_by_role("textbox", name="Search by merchant or description")
        box.fill(text)
        box.press("Enter")
        self.settle()

    def expect_log_count(self, n: int) -> None:
        expect(self.log.get_by_text(re.compile(rf"^{n:,} rows shown$"))).to_be_visible(timeout=WAIT)

    def log_rows(self) -> list[dict]:
        """The rows on screen in the log. Long logs only draw the first few."""
        self.log_grid.scroll_into_view_if_needed()
        self.page.wait_for_timeout(250)  # the table redraws its cells a moment after a change
        names = self.log_grid.get_by_role("columnheader", include_hidden=True).all_text_contents()
        return [dict(zip(names, r, strict=True)) for r in self.rows(self.log_grid, len(names))]

    def export_log(self) -> str:
        with self.page.expect_download() as download:
            self.log.get_by_role("button", name="Export to CSV").click()
        return Path(download.value.path()).read_text(encoding="utf-8")

    def pick_category(self, row: int, category: str) -> None:
        """Choose a new category in the log, without saving it yet."""
        self.select_cell(self.log_grid, row, 4)
        self.page.keyboard.press("Enter")
        box = self.page.locator("#portal input").first
        expect(box).to_be_attached()
        self.page.keyboard.type(category, delay=20)
        # Enter takes the highlighted choice, so wait until only the wanted one is left.
        expect(self.page.locator("#portal").get_by_role("option")).to_have_text([category])
        self.page.keyboard.press("Enter")
        expect(self.log.get_by_text("You have re-categorised")).to_be_visible(timeout=WAIT)
        self.settle()

    def save_categories(self) -> None:
        self.log.get_by_role("button", name="Save Category Updates").click()
        self.settle()

    # Budgets

    @property
    def budget_grid(self):
        return self.main.get_by_test_id("stDataFrame").last

    def budgets(self) -> dict[str, str]:
        self.budget_grid.scroll_into_view_if_needed()
        expect(self.cells(self.budget_grid).first).to_be_attached(timeout=WAIT)
        self.page.wait_for_timeout(250)  # the table redraws its cells a moment after a change
        return dict(self.rows(self.budget_grid, 2))

    def type_budget(self, category: str, amount: str) -> None:
        """Type a limit into the budget table, without saving it yet."""
        row = list(self.budgets()).index(category)
        self.select_cell(self.budget_grid, row, 1)
        self.page.keyboard.press("Enter")
        box = self.page.locator("#portal input").first
        expect(box).to_be_visible()
        box.fill(amount)
        self.page.keyboard.press("Enter")
        self.page.wait_for_timeout(300)
        self.settle()

    def save_budgets(self) -> None:
        self.page.get_by_role("button", name="Save Budget Limits").click()
        self.settle()

    @property
    def budget_saved(self):
        return self.main.get_by_text("Budgets successfully updated")

    @property
    def categories_saved(self):
        return self.main.get_by_text("Categories successfully updated")
