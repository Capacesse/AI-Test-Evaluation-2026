"""
Shared pieces for the tests: a statement builder, throwaway databases, and a
small driver that uses the dashboard the way a person would.

Expected values in the tests are worked out by hand from the statements that
the tests write themselves. Nothing here computes an expected value.
"""

from __future__ import annotations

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

from playwright.sync_api import Page, expect

PROJECT = Path(__file__).resolve().parent.parent
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))

SAMPLE_CSV = PROJECT / "bank_export_sample.csv"

HEADINGS = (
    "Transaction Date,Description,Withdrawal Amount,Deposit Amount,Transaction Code"
)


# ── statements ────────────────────────────────────────────────────────────────

def statement(*rows: str, headings: str = HEADINGS) -> str:
    """A bank export: the headings, then one line for each row given."""
    return "\n".join([headings, *rows]) + "\n"


def clean(text: str | bytes):
    """Read and clean a statement, as an upload does, without storing it."""
    from core.transformer import extract, transform

    raw = text if isinstance(text, bytes) else text.encode("utf-8")
    return transform(extract(io.BytesIO(raw)))


# Three months, small enough to add up by hand:
#   November  10.10 + 9.99 + 40.00 out,    3000.00 in
#   December  20.25 + 59.90 + 100.00 out,    15.50 in
#   January    5.45 + 12.30 out
THREE_MONTHS = statement(
    "05/11/2024,KOPITIAM,10.10,,POS",
    "06/11/2024,SPOTIFY,9.99,,MST",
    "07/11/2024,SALARY CREDIT NOV,,3000.00,SAL",
    "08/11/2024,PETER TAN,40.00,,ICT",
    "05/12/2024,KOPITIAM,20.25,,POS",
    "12/12/2024,UNIQLO,59.90,,POS",
    "20/12/2024,ATM WITHDRAWAL,100.00,,AWL",
    "25/12/2024,JANE LIM,,15.50,ICT",
    "05/01/2025,KOPITIAM,5.45,,POS",
    "31/01/2025,GRAB,12.30,,",
)


# ── databases ─────────────────────────────────────────────────────────────────

def new_database(folder: Path, text: str, name: str = "finance.db") -> str:
    """Create a database from a statement, the way the app does on first start."""
    from core.bootstrap import ensure_database

    folder = Path(folder)
    source = folder / f"{name}.csv"
    source.write_text(text, encoding="utf-8")
    db = folder / name
    assert ensure_database(str(db), sample_csv=source) is True
    return str(db)


def import_statement(db: str, text: str | bytes) -> tuple[int, int]:
    """Add a statement to a database. Returns (rows added, duplicates skipped)."""
    from core.loader import build_code_cache, load_transactions

    frame = clean(text)
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        result = load_transactions(conn, frame, build_code_cache(conn))
        conn.commit()
    return result


def query(db, sql: str, *args) -> list[tuple]:
    with closing(sqlite3.connect(str(db))) as conn:
        return conn.execute(sql, args).fetchall()


def stored(db) -> list[tuple[str, float, str]]:
    """Every stored transaction as (date, amount, merchant), oldest first."""
    return query(
        db,
        """
        SELECT t.transaction_date, ROUND(t.amount, 4), m.name
        FROM   Transactions t JOIN Merchants m USING (merchant_id)
        ORDER  BY t.transaction_date, t.amount, m.name
        """,
    )


def contents(db) -> dict[str, list[tuple]]:
    """Everything a person could lose: transactions, merchants and budgets."""
    return {
        "transactions": query(
            db,
            "SELECT transaction_id, transaction_date, amount, description, merchant_id,"
            " transaction_code, transaction_hash, created_at FROM Transactions ORDER BY 1",
        ),
        "merchants": query(
            db, "SELECT merchant_id, name, category_id FROM Merchants ORDER BY 1"
        ),
        "budgets": query(
            db, "SELECT category, monthly_limit FROM Budgets ORDER BY 1"
        ),
    }


def categories_of(db: str) -> dict[str, list[str]]:
    """The categories shown for each merchant's transactions, oldest first."""
    from dashboard.data import load_all_transactions

    load_all_transactions.clear()
    frame = load_all_transactions(db).sort_values(
        ["transaction_date", "transaction_id"]
    )
    return frame.groupby("merchant")["category"].apply(list).to_dict()


# ── running the dashboard ─────────────────────────────────────────────────────

@contextmanager
def running_dashboard(db):
    """Start the dashboard on a database of our choosing. Yields its address."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    with open(f"{db}.server.log", "w", encoding="utf-8") as log:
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
            for _ in range(240):
                try:
                    urllib.request.urlopen(
                        f"http://127.0.0.1:{port}/_stcore/health", timeout=1
                    )
                    break
                except OSError:
                    time.sleep(0.125)
            else:
                raise RuntimeError("The dashboard did not start")
            yield f"http://127.0.0.1:{port}"
        finally:
            server.terminate()
            server.wait(timeout=15)


_READ_GRID = """
box => {
  const table = box.querySelector('table[role=grid]');
  if (!table) return null;
  const cells = (row, role) =>
    [...row.querySelectorAll(`[role=${role}]`)].map(c => c.textContent);
  return {
    total: Number(table.getAttribute('aria-rowcount')) - 1,
    head: cells(table.querySelector('thead') || table, 'columnheader'),
    body: [...table.querySelectorAll('tbody tr')].map(r => cells(r, 'gridcell')),
  };
}
"""

_READ_CHART = """
plot => (plot._fullData || []).filter(t => t.visible !== false).map(t => ({
  name: t.name || '', x: Array.from(t.x || []), y: Array.from(t.y || []),
}))
"""

_COUNT_RUNS = """
() => {
  const app = document.querySelector('[data-testid=stApp]');
  window.testRuns = 0;
  new MutationObserver(() => {
    if (app.getAttribute('data-test-script-state') === 'running') window.testRuns++;
  }).observe(app, {attributes: true, attributeFilter: ['data-test-script-state']});
}
"""

CHARTS = [
    "category_chart", "budget_chart", "share_chart", "income_chart",
    "daily_chart", "merchants_chart", "cumulative_chart",
]


class Dashboard:
    """Drives one browser page that shows the dashboard."""

    ROW = 35  # height in pixels of a grid row, and of its heading

    def __init__(self, page: Page, url: str):
        self.page = page
        self._uploads = 0
        page.goto(url)
        self.wait_ready()

    # -- waiting --

    def wait_ready(self):
        expect(
            self.page.get_by_role("button", name="Save Budget Limits")
        ).to_be_visible(timeout=60_000)
        self.settle()
        self.page.evaluate(_COUNT_RUNS)

    def settle(self):
        """Wait until the app has finished reacting to the last action."""
        quiet, deadline = 0, time.monotonic() + 60
        while time.monotonic() < deadline:
            busy = self.page.locator(
                "[data-testid=stApp]:not([data-test-script-state=notRunning]), [data-stale=true]"
            ).count()
            quiet = 0 if busy else quiet + 1
            if quiet >= 4:
                return
            self.page.wait_for_timeout(60)
        raise AssertionError("The dashboard never finished loading")

    @contextmanager
    def _rerun(self):
        """
        Wrap an action that makes the app run again. Waits until that run has
        started, however slow the machine is, and then until it has finished.
        """
        before = self.page.evaluate("window.testRuns")
        yield
        deadline = time.monotonic() + 5  # some actions turn out to change nothing
        while time.monotonic() < deadline:
            if self.page.evaluate("window.testRuns") != before:
                break
            self.page.wait_for_timeout(40)
        self.settle()

    def _wait_still(self, element):
        """Wait until the page has stopped moving an element."""
        before = None
        for _ in range(40):
            now = element.bounding_box()
            if now is not None and now == before:
                return
            before = now
            self.page.wait_for_timeout(120)

    def reload(self):
        self.page.reload()
        self.wait_ready()

    # -- what the page says --

    def kpi(self, label: str) -> str:
        metric = self.page.get_by_test_id("stMain").get_by_test_id("stMetric")
        return (
            metric.filter(has_text=label)
            .get_by_test_id("stMetricValue").inner_text().strip()
        )

    def top_row(self) -> dict[str, str]:
        """The four figures, by a short name, with the currency left off."""
        labels = {
            "spent": "Total Spent", "income": "Total Income",
            "net": "Net Flow", "merchants": "Unique Merchants",
        }
        return {
            key: self.kpi(label).replace("SGD", "").strip()
            for key, label in labels.items()
        }

    def messages(self) -> str:
        """Every coloured message on the page (saved, warning, error)."""
        return " | ".join(
            " ".join(a.split())
            for a in self.page.get_by_test_id("stAlert").all_inner_texts()
        )

    def assert_no_errors(self):
        assert self.page.get_by_test_id("stException").count() == 0
        for word in ("Traceback", "Database error"):
            assert self.page.get_by_text(word).count() == 0

    # -- sidebar --

    def upload(self, text: str | bytes):
        """Upload a statement and press the button, then wait for the answer."""
        self._uploads += 1
        name = f"statement-{self._uploads}.csv"
        raw = text if isinstance(text, bytes) else text.encode("utf-8")
        sidebar = self.page.get_by_test_id("stSidebar")
        with self._rerun():
            sidebar.get_by_test_id("stFileUploaderDropzoneInput").set_input_files(
                {"name": name, "mimeType": "text/csv", "buffer": raw}
            )
        # An earlier file and its message must be gone before the button is used.
        expect(sidebar.get_by_text(name)).to_be_visible(timeout=15_000)
        expect(sidebar.get_by_test_id("stAlert")).to_have_count(0, timeout=15_000)
        with self._rerun():
            sidebar.get_by_role("button", name="Process New Transactions").click()
        expect(sidebar.get_by_test_id("stAlert").first).to_be_visible(timeout=30_000)
        self.settle()

    def _filter(self, label: str):
        return self.page.get_by_test_id("stMultiSelect").filter(has_text=label)

    def chosen(self, label: str) -> list[str]:
        """The values now picked in a sidebar filter."""
        return self._filter(label).locator("[data-tag]").filter(
            visible=True
        ).evaluate_all("tags => tags.map(t => t.getAttribute('aria-label'))")

    def remove(self, label: str, *values: str):
        for value in values:
            with self._rerun():
                self._filter(label).get_by_role(
                    "button", name=f"Remove {value}", exact=True
                ).click()

    def add(self, label: str, value: str):
        self._filter(label).get_by_role("combobox").fill(value)
        with self._rerun():
            self.page.get_by_role("option", name=value, exact=True).click()
        self.page.keyboard.press("Escape")

    def clear(self, label: str):
        with self._rerun():
            self._filter(label).get_by_role("button", name="Clear all").click()

    def tick(self, label: str, on: bool = True):
        box = self.page.get_by_test_id("stCheckbox").filter(has_text=label)
        if box.locator("input").is_checked() != on:
            with self._rerun():
                box.locator("label").first.click()

    # -- charts --

    def chart(self, key: str) -> list[dict]:
        plot = self.page.locator(f".st-key-{key} .js-plotly-plot")
        expect(plot).to_have_count(1, timeout=20_000)
        return plot.evaluate(_READ_CHART)

    def bars(self, key: str) -> dict[str, float]:
        """A sideways bar chart as {label: amount}, to the cent."""
        found: dict[str, float] = {}
        for trace in self.chart(key):
            for label, value in zip(trace["y"], trace["x"]):
                found[label] = round(found.get(label, 0) + value, 2)
        return found

    def series(self, key: str) -> dict[str, dict]:
        """An upright chart as {series name: {position: amount}}, to the cent."""
        return {
            trace["name"]: {
                str(x)[:10] if isinstance(x, str) else x: round(y, 2)
                for x, y in zip(trace["x"], trace["y"])
            }
            for trace in self.chart(key)
        }

    def budget_chart(self) -> tuple[dict[str, float], dict[str, float]]:
        """The budget chart as ({category: spent}, {category: limit})."""
        found = {
            trace["name"]: {c: round(v, 2) for c, v in zip(trace["y"], trace["x"])}
            for trace in self.chart("budget_chart")
        }
        return found["Actual Spend"], found["Budget Limit"]

    # -- grids --

    def open_log(self):
        section = self.page.get_by_test_id("stExpander").filter(
            has_text="Full Transaction Log"
        )
        if section.locator("details").get_attribute("open") is None:
            section.locator("summary").click()
        expect(
            section.get_by_test_id("data-grid-canvas").first
        ).to_be_visible(timeout=20_000)
        self.settle()

    def _log_grid(self):
        return self.page.get_by_test_id("stExpander").filter(
            has_text="Full Transaction Log"
        ).get_by_test_id("stDataFrame")

    def _budget_grid(self):
        return self.page.get_by_test_id("stDataFrame").last

    def _read(self, grid) -> dict:
        """A grid's contents, once it is drawn and has stopped changing."""
        grid.locator("table[role=grid]").wait_for(state="attached", timeout=30_000)
        before = None
        for _ in range(40):
            self.page.wait_for_timeout(200)
            now = grid.evaluate(_READ_GRID)
            if now is not None and now == before:
                return now
            before = now
        raise AssertionError("The table never stopped changing")

    def log_rows(self) -> list[dict[str, str]]:
        """The rows on screen in the log. Keep to 11 rows: the rest scroll."""
        grid = self._read(self._log_grid())
        rows = [dict(zip(grid["head"], r)) for r in grid["body"]]
        return [r for r in rows if r.get("Date")]

    def log_count(self) -> int:
        """How many rows the log holds, including any that need scrolling."""
        grid = self._read(self._log_grid())
        return grid["total"] if any(row[0] for row in grid["body"]) else 0

    def merchants_in_log(self) -> list[str]:
        return sorted(r["Merchant"] for r in self.log_rows())

    def search(self, text: str):
        box = self.page.get_by_role("textbox", name="Search by merchant or description")
        if box.input_value() != text:
            with self._rerun():
                box.fill(text)
                box.press("Enter")

    def export(self) -> list[dict[str, str]]:
        with self.page.expect_download() as download:
            self.page.get_by_role("button", name="Export to CSV").click()
        raw = Path(download.value.path()).read_text(encoding="utf-8")
        return list(csv.DictReader(io.StringIO(raw)))

    def _type_in_cell(self, grid, row: int, column: str, text: str | None):
        """Pick a cell with the mouse and the arrow keys, then type in it."""
        grid_now = self._read(grid)
        head, wanted = grid_now["head"], grid_now["body"][row][0]
        canvas = grid.get_by_test_id("data-grid-canvas")
        for _ in range(8):
            canvas.scroll_into_view_if_needed()
            self._wait_still(canvas)
            canvas.click(
                position={"x": 100, "y": self.ROW * (row + 1) + self.ROW // 2},
                force=True,
            )
            self.page.wait_for_timeout(350)
            picked = grid.evaluate(
                "g => [...g.querySelectorAll('td[aria-selected=true]')]"
                ".map(c => c.closest('tr').textContent)"
            )
            if len(picked) == 1 and wanted in picked[0]:
                break
        else:
            raise AssertionError(f"Could not pick the row for {wanted!r}")
        for _ in head:
            self.page.keyboard.press("ArrowLeft")
        for _ in range(head.index(column)):
            self.page.keyboard.press("ArrowRight")
        with self._rerun():
            if text is None:
                self.page.keyboard.press("Delete")
            else:
                self.page.keyboard.press("Enter")
                self.page.wait_for_timeout(250)
                self.page.keyboard.press("Control+A")
                self.page.keyboard.type(text)
                self.page.wait_for_timeout(250)
                self.page.keyboard.press("Enter")

    def change_category(self, merchant: str, category: str, save: bool = True):
        self.open_log()
        row = [r["Merchant"] for r in self.log_rows()].index(merchant)
        self._type_in_cell(self._log_grid(), row, "Category", category)
        if save:
            with self._rerun():
                self.page.get_by_role("button", name="Save Category Updates").click()
            expect(
                self.page.get_by_text(re.compile("Categories successfully updated"))
            ).to_be_visible(timeout=15_000)

    def budgets(self) -> dict[str, float | None]:
        """The budget table on screen as {category: limit}. None is a blank."""
        grid = self._read(self._budget_grid())
        found = {}
        for category, limit in (r[-2:] for r in grid["body"] if len(r) >= 2):
            if category:
                digits = re.sub(r"[^0-9.\-]", "", limit)
                found[category] = float(digits) if digits else None
        return found

    def set_budget(self, category: str, limit: str | None):
        row = list(self.budgets()).index(category)
        self._type_in_cell(
            self._budget_grid(), row, "Monthly Limit (SGD)", limit
        )

    def save_budgets(self):
        with self._rerun():
            self.page.get_by_role("button", name="Save Budget Limits").click()
        expect(
            self.page.get_by_text(re.compile("Budgets successfully updated"))
        ).to_be_visible(timeout=15_000)
