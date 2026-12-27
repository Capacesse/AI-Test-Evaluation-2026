"""Shared pieces for the tests: statements, databases, and ways to read the dashboard."""

import base64
import csv
import io
import re
import sqlite3
import sys
from pathlib import Path

import numpy as np
import pytest
from playwright.sync_api import expect

PROJECT = Path(__file__).resolve().parent.parent
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))

from core.bootstrap import ensure_database  # noqa: E402
from core.loader import build_code_cache, initialise_schema, load_transactions  # noqa: E402
from core.transformer import extract, transform  # noqa: E402

expect.set_options(timeout=20_000)

SAMPLE_CSV = PROJECT / "bank_export_sample.csv"
CODES_TXT = PROJECT / "DBS Transaction Codes & Descriptions.txt"

DBS_HEADING = (
    "Transaction Date", "Description", "Withdrawal Amount", "Deposit Amount", "Transaction Code",
)
CARD = "5264-7110-0000-0000"


# --- Statements ---------------------------------------------------------------------------

def spend(date, description, amount, code=""):
    return (date, description, amount, "", code)


def receive(date, description, amount, code=""):
    return (date, description, "", amount, code)


def statement(*rows, heading=DBS_HEADING):
    """The text of a bank export holding these rows."""
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(heading)
    writer.writerows(rows)
    return out.getvalue()


def read(text):
    """Clean a statement the way the app does, from the bytes of an uploaded file."""
    data = text if isinstance(text, bytes) else text.encode("utf-8")
    return transform(extract(io.BytesIO(data)))


# Two months whose totals are easy to check by hand.
#
#              Jan      Feb     both
#   spent      370       85      455    everything that went out
#   income    3030        0     3030
#   shopping   120       85      205    without PayNow and cash
TWO_MONTHS = statement(
    spend("05/01/2025", "NTUC FAIRPRICE JURONG", "100.00", "POS"),
    spend("06/01/2025", f"GRAB* GPC-000000000000 SI SGP 06JAN {CARD}", "20.00"),
    receive("07/01/2025", "SALARY JAN", "3,000.00", "IBG"),
    spend("08/01/2025", "JOHN TAN", "50.00", "ICT"),
    receive("09/01/2025", "JOHN TAN", "30.00", "ICT"),
    spend("10/01/2025", "ATM CASH WITHDRAWAL", "200.00", "AWL"),
    spend("03/02/2025", "FAIRPRICE FINEST", "60.00", "POS"),
    spend("04/02/2025", "SPOTIFY", "10.00", "MST"),
    spend("05/02/2025", "ZZ UNKNOWN", "15.00"),
)


# --- Databases ----------------------------------------------------------------------------

def make_database(path, text):
    """Create the app's database from this statement, with the real list of bank codes."""
    source = Path(path).with_suffix(".csv")
    source.write_text(text, encoding="utf-8")
    assert ensure_database(str(path), sample_csv=source)
    return str(path)


def add_statement(db, text):
    """Import a statement into a database. Returns (added, skipped)."""
    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        initialise_schema(conn)
        result = load_transactions(conn, read(text), build_code_cache(conn))
        conn.commit()
        return result
    finally:
        conn.close()


def query(db, sql, *params):
    conn = sqlite3.connect(db)
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def count_transactions(db):
    return query(db, "SELECT COUNT(*) FROM Transactions")[0][0]


def merchant_category(db, merchant):
    found = query(
        db,
        "SELECT c.name FROM Merchants m JOIN Categories c USING (category_id) WHERE m.name = ?",
        merchant,
    )
    return found[0][0] if found else None


class writes_blocked:
    """While this is open, another program holds the database, so nothing can be saved to it."""

    def __init__(self, db):
        self.db = db

    def __enter__(self):
        self.conn = sqlite3.connect(self.db, isolation_level=None)
        self.conn.execute("BEGIN IMMEDIATE")

    def __exit__(self, *_):
        self.conn.execute("ROLLBACK")
        self.conn.close()


# --- Charts -------------------------------------------------------------------------------

def _numbers(values):
    if isinstance(values, dict):  # Plotly packs long lists of numbers into base64
        return np.frombuffer(base64.b64decode(values["bdata"]), dtype=values["dtype"]).tolist()
    return list(values or [])


def chart_title(figure):
    title = (figure.get("layout") or {}).get("title") or {}
    return re.sub(r"<[^>]+>", "", title.get("text") or "")


def chart_points(figure):
    """{(series, label): value} for every bar or point in a chart."""
    points = {}
    for trace in figure["data"]:
        x, y = _numbers(trace.get("x")), _numbers(trace.get("y"))
        labels, values = (y, x) if trace.get("orientation") == "h" else (x, y)
        for label, value in zip(labels, values):
            points[(trace.get("name") or "", str(label))] = value
    return points


def by_label(points):
    """{label: value}, for charts where each label belongs to one series."""
    return {label: value for (_, label), value in points.items()}


# --- The page in a real browser -----------------------------------------------------------

_READ_CHARTS = """() => [...document.querySelectorAll('.js-plotly-plot')]
    .filter(g => g._fullData && g.layout)
    .map(g => ({
        layout: {title: {text: (g.layout.title || {}).text || ''}},
        data: g._fullData.map(t => ({
            name: t.name, orientation: t.orientation,
            x: Array.from(t.x || []), y: Array.from(t.y || []),
        })),
    }))"""


def open_dashboard(page, url):
    page.set_default_timeout(20_000)
    page.goto(url)
    expect(page.get_by_role("heading", name="Personal Finance Tracker")).to_be_visible()
    # The budget button is the last thing on the page, so the whole script has run.
    expect(page.get_by_role("button", name="Save Budget Limits")).to_be_attached()


def tile(page, label):
    """The figure under one of the headings in the top row."""
    return page.get_by_test_id("stMetric").filter(has_text=label).get_by_test_id("stMetricValue")


def wait_for_chart(page, title, expected):
    """Wait until the chart with this title shows exactly these bars.

    Give {label: value}, or {(series, label): value} for a chart with several series.
    """
    with_series = any(isinstance(key, tuple) for key in expected)
    shown = None
    for _ in range(150):
        for figure in page.evaluate(_READ_CHARTS):
            if chart_title(figure).startswith(title):
                points = chart_points(figure)
                shown = points if with_series else by_label(points)
                if shown == pytest.approx(expected):
                    return
        page.wait_for_timeout(100)
    raise AssertionError(f"Chart {title!r} shows {shown}, expected {expected}")


def upload_file(page, name, data):
    """Choose a statement in the sidebar and press the import button."""
    data = data if isinstance(data, bytes) else data.encode("utf-8")
    page.get_by_test_id("stFileUploaderDropzoneInput").set_input_files(
        {"name": name, "mimeType": "text/csv", "buffer": data}
    )
    page.get_by_role("button", name="Process New Transactions").click()


class Table:
    """One of the dashboard's tables. It is drawn on a canvas, so cells are found by position."""

    ROW_HEIGHT = 35

    def __init__(self, page, heading):
        self.page = page
        self.root = page.get_by_test_id("stDataFrame").filter(
            has=page.locator("th", has_text=heading)
        )

    def _read(self):
        """(headings, rows), read in one step because the table can be redrawn at any moment."""
        found = self.root.evaluate_all("""tables => tables.map(table => [
            [...table.querySelectorAll('th')].map(c => c.textContent),
            [...table.querySelectorAll('tbody tr')].map(
                r => [...r.querySelectorAll('td')].map(c => c.textContent)),
        ])""")
        return found[0] if len(found) == 1 else ([], [])

    def headings(self):
        return self._read()[0]

    def rows(self):
        return self._read()[1]

    def column(self, heading):
        """The cells under this heading, or None while the table is not there."""
        headings, rows = self._read()
        if heading not in headings or any(len(row) != len(headings) for row in rows):
            return None
        position = headings.index(heading)
        return [row[position] for row in rows]

    def wait_for_column(self, heading, expected):
        shown = None
        for _ in range(150):
            shown = self.column(heading)
            if shown == expected:
                return
            self.page.wait_for_timeout(100)
        raise AssertionError(f"Column {heading!r} shows {shown}, expected {expected}")

    def _selected(self):
        """[row, column] of the selected cell, counting from 0."""
        return self.root.evaluate("""table => {
            const cell = table.querySelector('td[aria-selected=true]');
            return cell && [cell.parentElement.sectionRowIndex, cell.cellIndex];
        }""")

    def _reaches(self, cell):
        for _ in range(12):
            self.page.wait_for_timeout(50)
            if self._selected() == cell:
                return True
        return False

    def open_cell(self, row_label, heading):
        """Open the cell in this column of the first row that has this label."""
        expect(self.root.locator("tbody tr", has_text=row_label).first).to_be_attached()
        headings, rows = self._read()
        row = next(i for i, cells in enumerate(rows) if row_label in cells)
        column = headings.index(heading)
        area = self.root.locator(".dvn-scroller")
        area.evaluate("e => e.scrollIntoView({block: 'center'})")
        self.page.wait_for_timeout(300)
        for _ in range(10):  # the table ignores the first click after an edit
            box = area.bounding_box()
            self.page.mouse.click(box["x"] + 70, box["y"] + self.ROW_HEIGHT * (row + 1.5))
            if self._reaches([row, 0]):
                break
        else:
            raise AssertionError(f"Could not select {row_label!r}, the selection is {self._selected()}")
        for position in range(1, column + 1):
            self.page.keyboard.press("ArrowRight")
            assert self._reaches([row, position]), f"The selection is {self._selected()}"
        self.page.keyboard.press("Enter")
        editor = self.page.locator("#portal input").first
        expect(editor).to_be_attached()
        return row, editor

    def _finish(self, row, heading, value):
        for _ in range(100):
            cells = self.column(heading) or []
            if row < len(cells) and cells[row] == value:
                break
            self.page.wait_for_timeout(100)
        else:
            raise AssertionError(f"The cell did not become {value!r}: {self.column(heading)}")
        settle(self.page)

    def type_number(self, row_label, heading, value):
        row, editor = self.open_cell(row_label, heading)
        editor.fill(value)
        editor.press("Enter")
        self._finish(row, heading, value)

    def choose(self, row_label, heading, option):
        row, _ = self.open_cell(row_label, heading)
        self.page.keyboard.type(option)
        expect(self.page.locator("#portal [role=option]")).to_have_count(1)
        self.page.keyboard.press("Enter")
        self._finish(row, heading, option)


def settle(page):
    """Let the dashboard take in an edit. A table sends it a moment after the cell closes."""
    page.wait_for_timeout(600)
    expect(page.get_by_test_id("stApp")).to_have_attribute("data-test-script-state", "notRunning")


def open_log(page):
    page.get_by_text("Full Transaction Log").click()
    log = Table(page, "Description")
    expect(log.root).to_be_visible()
    return log


def budget_table(page):
    return Table(page, "Monthly Limit")
