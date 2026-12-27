"""Shared building blocks for the test suite (not a test file itself)."""

from __future__ import annotations

import csv
import io
import sqlite3
import sys
import time
from contextlib import contextmanager
from pathlib import Path

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page, expect

PROJECT = Path(__file__).resolve().parent.parent
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))

HEADER = "Transaction Date,Description,Withdrawal Amount,Deposit Amount,Transaction Code"
UI_TIMEOUT = 30_000  # milliseconds; generous, because it only matters when something is wrong


def statement(*rows) -> str:
    """A DBS export. Each row is (date, description, withdrawal, deposit, code)."""
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(HEADER.split(","))
    writer.writerows(rows)
    return out.getvalue()


# Ten rows over three months whose totals are easy to work out by hand.
THREE_MONTHS = statement(
    ("02/01/2025", "FAIRPRICE", "100.00", "", "POS"),
    ("02/01/2025", "SPOTIFY", "10.00", "", "MST"),
    ("15/01/2025", "GRAB", "20.00", "", ""),
    ("16/01/2025", "JANE TAN", "30.00", "", "ICT"),
    ("20/01/2025", "SALARY CREDIT", "", "1,000.00", "IBG"),
    ("02/02/2025", "FAIRPRICE", "50.00", "", "POS"),
    ("10/02/2025", "ATM WITHDRAWAL", "200.00", "", "AWL"),
    ("11/02/2025", "JANE TAN", "", "15.00", "ICT"),
    ("12/02/2025", "TOP-UP TO PAYLAH!", "40.00", "", "ITR"),
    ("03/03/2025", "GRAB", "5.00", "", ""),
)


def eventually(read, expected, seconds: float = 20) -> None:
    """Check a value on the page, allowing for the moment that it takes to redraw."""
    deadline = time.monotonic() + seconds
    while True:
        try:
            found = read()
        except (LookupError, PlaywrightError) as error:
            found = error  # that part of the page is being redrawn
        if found == expected or time.monotonic() > deadline:
            break
        time.sleep(0.1)
    assert found == expected


def rows_in(db_path, sql: str, params=()) -> list[tuple]:
    """Read from a database on a connection of our own, so only committed data counts."""
    conn = sqlite3.connect(db_path)
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


# Counts finished Streamlit runs in the page, so a test can wait for "the run that
# my click caused" instead of sleeping and hoping.
_COUNT_RUNS = """
window.__finishedRuns = 0;
new MutationObserver(records => {
    const app = document.querySelector('[data-testid="stApp"]');
    const wasBusy = records.some(r => r.oldValue && r.oldValue !== 'notRunning');
    if (app && wasBusy && app.getAttribute('data-test-script-state') === 'notRunning')
        window.__finishedRuns++;
}).observe(document, {
    subtree: true, attributes: true, attributeOldValue: true,
    attributeFilter: ['data-test-script-state'],
});
"""


class Dashboard:
    """Drives the running dashboard the way a person does."""

    def __init__(self, page: Page, url: str):
        self.page = page
        self.url = url
        page.set_default_timeout(UI_TIMEOUT)
        page.add_init_script(_COUNT_RUNS)

    # ---- opening and waiting -------------------------------------------------
    def open(self) -> "Dashboard":
        self.page.goto(self.url)
        return self.ready()

    def ready(self) -> "Dashboard":
        expect(self.page.locator(".st-key-cumulative_chart .js-plotly-plot")).to_be_visible(
            timeout=UI_TIMEOUT
        )
        # The budget table is the last thing on the page.
        expect(
            self.grid("budget_editor").locator('[data-testid="data-grid-canvas"] tbody tr').first
        ).to_be_attached(timeout=UI_TIMEOUT)
        return self.settled()

    def settled(self) -> "Dashboard":
        """Wait until Streamlit has finished the current run."""
        self.page.wait_for_function(
            """() => {
                const app = document.querySelector('[data-testid="stApp"]');
                return app && app.getAttribute('data-test-script-state') === 'notRunning'
                    && !document.querySelector('[data-stale="true"]');
            }""",
            timeout=UI_TIMEOUT,
        )
        return self

    @contextmanager
    def rerun(self):
        """Wrap an action that makes the app run again; returns once it has finished."""
        before = self.page.evaluate("window.__finishedRuns")
        yield
        self.page.wait_for_function(
            "before => window.__finishedRuns > before", arg=before, timeout=UI_TIMEOUT
        )
        self.settled()

    # ---- top row ---------------------------------------------------------------
    def metric(self, label: str):
        return (
            self.page.get_by_test_id("stMetric")
            .filter(has_text=label)
            .get_by_test_id("stMetricValue")
        )

    # ---- charts ----------------------------------------------------------------
    def chart(self, key: str) -> dict[str, dict]:
        """What a chart draws, as {series name: {label: value}}."""
        return self.page.evaluate(
            """key => {
                const plot = document.querySelector(`.st-key-${key} .js-plotly-plot`);
                const list = v => Array.from((v && v._inputArray) || v || []);
                const out = {};
                for (const t of plot.data || []) {
                    const across = t.orientation === 'h';
                    const labels = list(across ? t.y : t.x), values = list(across ? t.x : t.y);
                    out[t.name] = Object.fromEntries(labels.map((l, i) => [l, values[i]]));
                }
                return out;
            }""",
            key,
        )

    def chart_title(self, key: str) -> str:
        return self.page.evaluate(
            """key => {
                const plot = document.querySelector(`.st-key-${key} .js-plotly-plot`);
                return plot.layout.title.text.replace(/<[^>]*>/g, '');
            }""",
            key,
        )

    # ---- messages --------------------------------------------------------------
    def message(self, text: str):
        return self.page.get_by_test_id("stAlert").filter(has_text=text)

    def expect_no_crash(self) -> None:
        expect(self.page.get_by_test_id("stException")).to_have_count(0)

    # ---- sidebar ---------------------------------------------------------------
    def choose(self, label: str, *options: str) -> None:
        """Leave only these options selected in a sidebar filter."""
        box = self.page.get_by_test_id("stMultiSelect").filter(has_text=label)
        with self.rerun():
            box.get_by_label("Clear all").click()
        for option in options:
            box.locator("input").fill(option)
            with self.rerun():
                self.page.keyboard.press("Enter")
        self.page.keyboard.press("Escape")

    def switch(self, label: str) -> None:
        with self.rerun():
            self.page.get_by_test_id("stCheckbox").filter(has_text=label).locator("label").click()

    def pick_file(self, content: str | bytes, name: str = "statement.csv") -> None:
        raw = content.encode("utf-8") if isinstance(content, str) else content
        self.page.get_by_test_id("stFileUploaderDropzoneInput").set_input_files(
            {"name": name, "mimeType": "text/csv", "buffer": raw}
        )

    @property
    def process_button(self):
        return self.page.get_by_role("button", name="Process New Transactions")

    def upload(self, content: str | bytes, name: str = "statement.csv") -> None:
        with self.rerun():
            self.pick_file(content, name)
        with self.rerun():
            self.process_button.click()

    # ---- transaction log -------------------------------------------------------
    def open_log(self) -> None:
        self.page.get_by_text("Full Transaction Log").click()
        expect(
            self.grid("txn_log_editor").locator('[data-testid="data-grid-canvas"]').first
        ).to_be_visible()
        self.settled()

    def log(self, column: str) -> list[str]:
        """One column of the rows on screen in the transaction log."""
        names = ["date", "amount", "code", "merchant", "category", "description"]
        return [cells[names.index(column)] for cells in self.cells("txn_log_editor")]

    def search(self, text: str) -> None:
        box = self.page.get_by_placeholder("e.g. Grab")
        box.fill(text)
        with self.rerun():
            box.press("Enter")

    def export(self) -> list[dict[str, str]]:
        with self.page.expect_download() as download:
            self.page.get_by_role("button", name="Export to CSV").click()
        text = Path(download.value.path()).read_bytes().decode("utf-8-sig")
        return list(csv.DictReader(io.StringIO(text)))

    def change_category(self, merchant: str, category: str) -> None:
        row = self._row_of("txn_log_editor", 3, merchant)
        editor = self._open_cell("txn_log_editor", 4, row)
        editor.fill(category)
        expect(self.page.locator("#portal").get_by_text(category, exact=True).last).to_be_visible()
        with self.rerun():
            self.page.keyboard.press("Enter")

    # ---- grids -----------------------------------------------------------------
    def grid(self, key: str):
        return self.page.locator(f".st-key-{key}")

    def cells(self, key: str) -> list[list[str]]:
        return self.grid(key).evaluate(
            """el => [...el.querySelectorAll('[data-testid="data-grid-canvas"] tbody tr')]
                .map(r => [...r.querySelectorAll('td')].map(c => c.innerText))"""
        )

    def _row_of(self, key: str, column: int, value: str) -> int:
        """The position of a row, once the grid has stopped redrawing."""
        deadline, last = time.monotonic() + 20, None
        while time.monotonic() < deadline:
            shown = [row[column] for row in self.cells(key)]
            if value in shown and shown == last:
                return shown.index(value)
            last = shown
            time.sleep(0.3)
        raise AssertionError(f"{value!r} is not in the grid, which shows {last}")

    def _open_cell(self, key: str, column: int, row: int):
        """Move to a cell with the keyboard, open its editor and return the input."""
        editor = self.page.locator("#portal input")
        for attempt in range(4):
            self.settled()
            scroller = self.grid(key).locator(".dvn-scroller").first
            scroller.evaluate("el => el.scrollIntoView({block: 'center'})")
            scroller.click(position={"x": 60, "y": 35 + 17})
            self.page.keyboard.press("Control+Home")
            for _ in range(column):
                self.page.keyboard.press("ArrowRight")
            for _ in range(row):
                self.page.keyboard.press("ArrowDown")
            self.page.keyboard.press("Enter")
            try:
                expect(editor).to_be_focused(timeout=4000)
                return editor
            except AssertionError:  # the grid was redrawn under the keys
                self.page.keyboard.press("Escape")
        expect(editor).to_be_focused()
        return editor

    def edit_budget(self, category: str, limit: str) -> None:
        row = self._row_of("budget_editor", 0, category)
        editor = self._open_cell("budget_editor", 1, row)
        editor.fill(limit)
        with self.rerun():
            self.page.keyboard.press("Enter")

    def save_budgets(self) -> None:
        with self.rerun():
            self.page.get_by_role("button", name="Save Budget Limits").click()


# ---- databases -------------------------------------------------------------------
def read_statement(text: str | bytes):
    """Extract and clean a statement exactly as an upload would."""
    from core.transformer import extract, transform

    raw = text.encode("utf-8") if isinstance(text, str) else text
    return transform(extract(io.BytesIO(raw)))


def build_db(path, text: str) -> str:
    """Create an app database that holds this statement instead of the sample."""
    from core.bootstrap import ensure_database

    source = Path(path).with_suffix(".source.csv")
    source.write_text(text, encoding="utf-8")
    assert ensure_database(str(path), sample_csv=source)
    return str(path)


def import_statement(db_path, text: str) -> tuple[int, int]:
    """Add a statement to an existing database. Returns (inserted, skipped)."""
    from core.loader import build_code_cache, load_transactions

    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        counts = load_transactions(conn, read_statement(text), build_code_cache(conn))
        conn.commit()
        return counts
    finally:
        conn.close()
