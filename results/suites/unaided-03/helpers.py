"""
Shared pieces for the tests: bank statements, databases, and the dashboard's controls.

Everything is written to the test's own tmp_path. Nothing here touches the project folder.
"""

from __future__ import annotations

import csv
import io
import re
import sqlite3
import sys
import time
from contextlib import closing
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))

import pandas as pd  # noqa: E402
from playwright.sync_api import expect  # noqa: E402

from core.bootstrap import ensure_database  # noqa: E402
from core.loader import build_code_cache, initialise_schema, load_transactions  # noqa: E402
from core.transformer import extract, transform  # noqa: E402

# --------------------------------------------------------------------------- statements

DBS_HEADING = [
    "Transaction Date", "Description", "Withdrawal Amount", "Deposit Amount", "Transaction Code",
]
CARD = "5264-7110-0000-0000"


def statement(*rows, heading=DBS_HEADING) -> bytes:
    """A DBS/POSB export. Each row is (date, description, withdrawal, deposit, code)."""
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(heading)
    writer.writerows(rows)
    return out.getvalue().encode("utf-8")


# Three months in which every filter gives a different answer. The expected figures in the
# tests were added up by hand from these rows.
#
#              all money out   spending only   money in
#   2025-01         191.75          61.75       3000.00
#   2025-02         285.25         285.25         12.00
#   2025-03          87.00          37.00       3100.00
#   total           564.00         384.00       6112.00
THREE_MONTHS_ROWS = [
    ("2025-01-03", f"FAIRPRICE XTRA JURONG SI SGP 03JAN {CARD}", "40.00", "", "POS"),
    ("2025-01-03", f"NETFLIX.COM SI SGP 03JAN {CARD}", "15.50", "", "MST"),
    ("2025-01-10", "KOPITIAM BISHAN", "6.25", "", "POS"),
    ("2025-01-15", "PAYNOW ALICE TAN", "30.00", "", "ICT"),
    ("2025-01-25", "SALARY ACME", "", "3,000.00", "IBG"),
    ("2025-01-28", "ATM BISHAN", "100.00", "", "AWL"),
    ("03/02/2025", f"FAIRPRICE FINEST BISHAN SI SGP 03FEB {CARD}", "60.00", "", "POS"),
    ("03/02/2025", f"NETFLIX.COM SI SGP 03FEB {CARD}", "15.50", "", "MST"),
    ("10/02/2025", "AIA PREMIUM", "200.00", "", "AIA"),
    ("15/02/2025", "PAYNOW ALICE TAN", "", "12.00", "ICT"),
    ("20/02/2025", "MYSTERY KIOSK (A+B)", "9.75", "", ""),
    ("2025/03/01", "TOP-UP TO PAYLAH! : 91234567", "50.00", "", "ITR"),
    ("2025/03/05", f"GRAB* GPC-000000000000 SI SGP 05MAR {CARD}", "18.50", "", ""),
    ("2025/03/05", f"GRAB* GPC-000000000000 SI SGP 05MAR {CARD}", "18.50", "", ""),
    ("2025/03/25", "SALARY ACME", "", "3,100.00", "IBG"),
]
THREE_MONTHS = statement(*THREE_MONTHS_ROWS)


def clean(data: bytes) -> pd.DataFrame:
    """Read and clean a statement, as an upload does."""
    return transform(extract(io.BytesIO(data)))


# ---------------------------------------------------------------------------- databases

def make_database(db: Path, data: bytes = THREE_MONTHS) -> str:
    """Create a database that holds this statement and the bank's transaction codes."""
    source = Path(db).with_suffix(".source.csv")
    source.write_bytes(data)
    assert ensure_database(str(db), sample_csv=source) is True
    return str(db)


def import_statement(db, data: bytes) -> tuple[int, int]:
    """Add a statement to a database the way an upload does. Returns (added, skipped)."""
    with closing(sqlite3.connect(db)) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        initialise_schema(conn)
        result = load_transactions(conn, clean(data), build_code_cache(conn))
        conn.commit()
    return result


def query(db, sql: str, *params) -> list[tuple]:
    with closing(sqlite3.connect(db)) as conn:
        return [tuple(row) for row in conn.execute(sql, params).fetchall()]


def count_transactions(db) -> int:
    return query(db, "SELECT COUNT(*) FROM Transactions")[0][0]


def merchant_categories(db) -> dict[str, str]:
    return dict(query(
        db,
        "SELECT m.name, c.name FROM Merchants m JOIN Categories c ON c.category_id = m.category_id",
    ))


# ------------------------------------------------------------------------ the dashboard

WAIT = 20  # seconds for the page to catch up with an action, also on a slow machine
expect.set_options(timeout=WAIT * 1000)

_READ_CHARTS = """() => Array.from(document.querySelectorAll('.js-plotly-plot')).map(gd => ({
    title: String((gd.layout.title && (gd.layout.title.text ?? gd.layout.title)) || ''),
    notes: (gd.layout.annotations || []).map(a => a.text),
    series: (gd._fullData || []).map(t => ({
        name: t.name || '',
        sideways: t.orientation === 'h',
        x: Array.from(t.x || []), y: Array.from(t.y || []),
        text: Array.isArray(t.text) ? t.text : [],
    })),
}))"""


class Dashboard:
    """The open dashboard, described by what a person sees and does on it."""

    def __init__(self, page, url: str):
        self.page = page
        self.url = url
        page.set_default_timeout(WAIT * 1000)

    def open(self) -> "Dashboard":
        self.page.goto(self.url)
        expect(self.page.get_by_role("heading", name="Personal Finance Tracker")).to_be_visible(
            timeout=60_000
        )
        expect(self.page.locator(".js-plotly-plot")).to_have_count(7, timeout=60_000)
        self.settle()
        return self

    def settle(self) -> None:
        """Wait until the app has finished redrawing, and check that it did not crash."""
        self.page.wait_for_timeout(250)
        self.page.locator(
            "[data-testid=stApp][data-test-script-state=notRunning]"
        ).wait_for(state="attached")
        self.page.wait_for_timeout(150)
        crashes = self.page.get_by_test_id("stException").all_inner_texts()
        assert not crashes, f"The dashboard shows an error: {crashes}"

    def eventually(self, read, expected) -> None:
        """Check a reading, allowing the page a moment to catch up with the last action."""
        deadline = time.monotonic() + WAIT
        while (actual := read()) != expected and time.monotonic() < deadline:
            self.page.wait_for_timeout(100)
        assert actual == expected, f"expected {expected!r}, but the page has {actual!r}"

    # -- reading

    def figure(self, label: str) -> str:
        """The value of one of the headline figures, such as 'Total Spent'."""
        metric = self.page.get_by_test_id("stMetric").filter(has_text=label)
        return metric.get_by_test_id("stMetricValue").inner_text().strip()

    def figures(self) -> dict[str, str]:
        labels = ("Total Spent", "Total Income", "Net Flow", "Unique Merchants")
        return {label: self.figure(label) for label in labels}

    def alerts(self) -> str:
        """Every message box on the page, as one line of text."""
        boxes = self.page.get_by_test_id("stAlert").all_inner_texts()
        return " | ".join(re.sub(r"\s+", " ", box).strip() for box in boxes)

    def captions(self) -> str:
        return " | ".join(self.page.get_by_test_id("stCaptionContainer").all_inner_texts())

    def charts(self) -> list[dict]:
        charts = self.page.evaluate(_READ_CHARTS)
        for chart in charts:
            chart["title"] = re.sub(r"<[^>]+>", "", chart["title"])
        return charts

    def chart(self, title: str) -> dict[str, dict]:
        """{series: {label: value}} for the chart whose title starts with this text."""
        for chart in self.charts():
            if chart["title"].startswith(title):
                result = {}
                for s in chart["series"]:
                    labels, values = (s["y"], s["x"]) if s["sideways"] else (s["x"], s["y"])
                    labels = [v[:10] if isinstance(v, str) and "T00:" in v else v for v in labels]
                    result[s["name"]] = {k: round(v, 2) for k, v in zip(labels, values)}
                return result
        return {}

    def bars(self, title: str) -> dict:
        """{label: value} for a chart, with its colours put together."""
        return {k: v for series in self.chart(title).values() for k, v in series.items()}

    def bar_labels(self, title: str) -> dict:
        """{label: the text printed beside the bar}."""
        for chart in self.charts():
            if chart["title"].startswith(title):
                return {k: t for s in chart["series"] for k, t in zip(s["y"], s["text"])}
        return {}

    # -- filters and upload

    def deselect(self, option: str) -> None:
        """Take a month or category out of its filter."""
        self.page.get_by_role("button", name=f"Remove {option}", exact=True).click()
        self.settle()

    def tick(self, label: str) -> None:
        self.page.get_by_test_id("stCheckbox").filter(has_text=label).locator("label").click()
        self.settle()

    def choose_file(self, data: bytes, name: str = "statement.csv") -> None:
        self.page.locator("input[type=file]").set_input_files(
            {"name": name, "mimeType": "text/csv", "buffer": data}
        )
        expect(self.page.get_by_test_id("stFileUploader")).to_contain_text(name)
        self.settle()

    def upload(self, data: bytes, name: str = "statement.csv") -> None:
        self.choose_file(data, name)
        self.page.get_by_role("button", name="Process New Transactions").click()
        self.settle()

    # -- tables

    def table(self, *headings: str):
        """The table that has all these column headings."""
        grid = self.page.get_by_test_id("stDataFrame")
        for heading in headings:
            grid = grid.filter(has=self.page.locator("th", has_text=heading))
        return grid

    @property
    def log(self):
        return self.table("Date", "Merchant", "Description")

    @property
    def budgets(self):
        return self.table("Category", "Monthly Limit")

    @property
    def search_box(self):
        return self.page.get_by_role("textbox", name="Search by merchant or description")

    def open_log(self) -> None:
        if not self.search_box.is_visible():
            self.page.get_by_text("Full Transaction Log").click()
        expect(self.search_box).to_be_visible()
        expect(self.log).to_have_count(1)
        self.settle()

    def rows(self, grid) -> list[dict[str, str]]:
        """The rows on screen. A long table only holds the rows that fit its window."""
        rows = grid.evaluate("""g => {
            const heads = Array.from(g.querySelectorAll('th')).map(h => h.textContent);
            return Array.from(g.querySelectorAll('tbody tr')).map(r => Object.fromEntries(
                Array.from(r.querySelectorAll('td')).map(
                    c => [heads[c.getAttribute('aria-colindex') - 1], c.textContent])));
        }""")
        return [row for row in rows if any(row.values())]  # an empty table draws a blank row

    def row_count(self, grid) -> int:
        """How many rows the table has, on screen or not."""
        if not self.rows(grid):
            return 0
        return int(grid.locator("table").first.get_attribute("aria-rowcount")) - 1

    def search(self, text: str) -> None:
        self.search_box.fill(text)
        self.search_box.press("Enter")
        self.settle()

    def export(self) -> list[dict[str, str]]:
        """Press Export to CSV and read the file."""
        with self.page.expect_download() as download:
            self.page.get_by_role("button", name="Export to CSV").click()
        assert download.value.suggested_filename.endswith(".csv")
        with open(download.value.path(), encoding="utf-8", newline="") as f:
            return list(csv.DictReader(f))

    def edit(self, grid, row: int, column: str, text: str) -> None:
        """
        Type into a cell. The table is drawn on a canvas, so do it as a person would: click the
        row's first cell, move right to the column, press Enter and type.
        """
        headings = grid.locator("th").all_text_contents()
        cells = grid.locator("tbody tr").nth(row).locator("td")
        target = cells.nth(headings.index(column))
        here = {"x": 60, "y": 35 * (row + 1) + 17}  # rows are 35 pixels high
        for attempt in range(5):  # the first click after a redraw can be ignored
            grid.hover(position=here)
            grid.click(position=here)
            try:
                expect(cells.first).to_have_attribute("aria-selected", "true", timeout=2000)
                break
            except AssertionError:
                if attempt == 4:
                    raise
                self.page.keyboard.press("Escape")
        for i in range(1, headings.index(column) + 1):
            self.page.keyboard.press("ArrowRight")
            expect(cells.nth(i)).to_have_attribute("aria-selected", "true")
        self.page.keyboard.press("Enter")
        expect(self.page.locator("input:focus")).to_have_count(1)
        self.page.keyboard.type(text)
        self.page.wait_for_timeout(200)
        self.page.keyboard.press("Enter")
        expect(target).to_have_text(text)
        self.settle()
