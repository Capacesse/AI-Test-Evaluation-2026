"""Shared helpers: building statements, reading the database, and driving the dashboard."""

import io
import re
import sqlite3
import sys
import time
from pathlib import Path

from playwright.sync_api import expect

expect.set_options(timeout=20_000)

PROJECT = Path(__file__).resolve().parent.parent
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))

SAMPLE_CSV = PROJECT / "bank_export_sample.csv"
HEADING = "Transaction Date,Description,Withdrawal Amount,Deposit Amount,Transaction Code"
CARD = "SI SGP 02JAN 5264-7110-0000-0000 000000"  # What the bank adds to a card payment.


# ---------------------------------------------------------------- statements

def statement(*rows: str, heading: str = HEADING) -> bytes:
    """A bank export: the given CSV rows under the DBS/POSB heading. The first row is line 2."""
    return ("\n".join([heading, *rows]) + "\n").encode("utf-8")


def read(content: bytes):
    """What the pipeline makes of a bank export, before it is stored."""
    from core.transformer import extract, transform

    return transform(extract(io.BytesIO(content)))


# ------------------------------------------------------------------ database

def create_database(db: Path, *rows: str) -> Path:
    """A new database that holds only the given statement rows."""
    from core.bootstrap import ensure_database

    start = db.with_suffix(".start.csv")
    start.write_bytes(statement(*rows))
    ensure_database(str(db), sample_csv=start)
    return db


def import_file(db: Path, content: bytes) -> tuple[int, int]:
    """Import a bank export the way an upload does. Returns (rows added, rows skipped)."""
    from core.loader import build_code_cache, initialise_schema, load_transactions

    conn = sqlite3.connect(db)
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        initialise_schema(conn)
        result = load_transactions(conn, read(content), build_code_cache(conn))
        conn.commit()
        return result
    finally:
        conn.close()


def load(db: Path):
    """The transactions as the dashboard loads them, never from its cache."""
    import streamlit as st

    from dashboard.data import load_all_transactions

    st.cache_data.clear()
    return load_all_transactions(str(db))


def categories(db: Path) -> dict[tuple[str, float], str]:
    """The category the dashboard gives each transaction: {(description, amount): category}."""
    df = load(db)
    return dict(zip(zip(df["description"], df["amount"]), df["category"]))


def query(db: Path, sql: str, *params) -> list[tuple]:
    conn = sqlite3.connect(db)
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def stored(db: Path) -> list[tuple]:
    """Every stored transaction as (date, description, amount), in order."""
    return sorted(query(db, "SELECT transaction_date, description, amount FROM Transactions"))


def snapshot(db: Path) -> dict[str, list[tuple]]:
    """The full contents of every table."""
    tables = query(db, "SELECT name FROM sqlite_master WHERE type = 'table'")
    return {t: sorted(query(db, f'SELECT * FROM "{t}"'), key=repr) for (t,) in tables}


# ----------------------------------------------------------------- dashboard

def eventually(read_value, expected, timeout: float = 20):
    """Wait until read_value() gives the expected value, and fail with the last value if not."""
    deadline = time.monotonic() + timeout
    while (value := read_value()) != expected:
        if time.monotonic() > deadline:
            raise AssertionError(f"Expected {expected!r}, but after {timeout} s it was {value!r}")
        time.sleep(0.1)


def open_app(page, app_url: str):
    page.goto(app_url)
    wait_until_drawn(page)


def reload(page):
    page.reload()
    wait_until_drawn(page)


def wait_until_drawn(page):
    """Wait for the last thing on the page, then for the app to stop running."""
    expect(page.get_by_role("button", name="Save Budget Limits")).to_be_visible(timeout=60_000)
    settle(page)


def settle(page):
    page.wait_for_timeout(300)
    expect(page.locator('[data-testid="stApp"]')).to_have_attribute(
        "data-test-script-state", "notRunning", timeout=30_000)


def assert_no_error(page):
    expect(page.locator('[data-testid="stException"]')).to_have_count(0)


def message(page, text):
    """A coloured message box that contains the text."""
    return page.locator('[data-testid="stAlert"]').filter(has_text=text)


def top_row(page) -> dict[str, str]:
    """The four headline figures, such as {"Total Spent": "SGD 548.45"}."""
    names = ["Total Spent", "Total Income", "Net Flow", "Unique Merchants"]
    boxes = page.locator('[data-testid="stMetric"]')
    return {n: boxes.filter(has_text=n).locator('[data-testid="stMetricValue"]').inner_text()
            for n in names}


def charts(page) -> dict[str, dict[str, dict]]:
    """Every chart as drawn: {title: {series: {label: value}}}. An empty one has no labels."""
    drawn = page.evaluate(
        """() => [...document.querySelectorAll('.js-plotly-plot')].map(g => ({
            title: (g.layout.title || {}).text || (g.layout.annotations || []).map(a => a.text).join(),
            series: (g._fullData || []).map(d => ({
                name: d.name || '', across: d.orientation === 'h',
                x: Array.from(d.x || []), y: Array.from(d.y || [])}))
        }))""")
    result = {}
    for chart in drawn:
        series = {}
        for s in chart["series"]:
            labels, values = (s["y"], s["x"]) if s["across"] else (s["x"], s["y"])
            labels = [re.sub(r"T00:00:00.*", "", x) if isinstance(x, str) else x for x in labels]
            series[s["name"]] = {k: round(v, 2) for k, v in zip(labels, values)}
        result[re.sub(r"<[^>]+>", "", chart["title"])] = series
    return result


def spending(page) -> dict[str, float]:
    """The amounts in the chart of spending by category."""
    return {k: v for s in charts(page).get("Spend by Category", {}).values() for k, v in s.items()}


def budget_chart(page) -> dict[str, dict[str, float]]:
    """The chart that compares spending with the limits."""
    return next((s for t, s in charts(page).items() if t.startswith("Budget vs Actual")), {})


def chosen(page, label: str) -> list[str]:
    """What is selected in a sidebar filter."""
    box = page.locator('[data-testid="stMultiSelect"]').filter(has_text=label)
    return [b.get_attribute("aria-label").removeprefix("Remove ")
            for b in box.get_by_role("button", name="Remove ").all()]


def deselect(page, label: str, *values: str):
    box = page.locator('[data-testid="stMultiSelect"]').filter(has_text=label)
    for value in values:
        box.get_by_role("button", name=f"Remove {value}", exact=True).click()
        expect(box.get_by_role("button", name=f"Remove {value}", exact=True)).to_have_count(0)
        settle(page)


def select(page, label: str, value: str):
    box = page.locator('[data-testid="stMultiSelect"]').filter(has_text=label)
    box.locator("input").click()
    page.get_by_role("option", name=value, exact=True).click()
    page.keyboard.press("Escape")
    expect(box.get_by_role("button", name=f"Remove {value}", exact=True)).to_have_count(1)
    settle(page)


def switch(page, label: str):
    page.locator('[data-testid="stCheckbox"]').filter(has_text=label).locator("label").click()
    settle(page)


def upload(page, name: str, content: bytes):
    """Choose a file in the sidebar and process it.

    The button is only there while the app holds a file. Taking the last file away first means that
    the button cannot be pressed before the new one has arrived.
    """
    process = page.get_by_role("button", name="Process New Transactions")
    for old in page.get_by_role("button", name=re.compile(r"^Remove .*\.csv$")).all():
        old.click()
    expect(process).to_have_count(0)
    settle(page)
    page.locator('input[type="file"]').set_input_files(
        {"name": name, "mimeType": "text/csv", "buffer": content})
    expect(process).to_be_visible()
    settle(page)
    process.click()


def open_log(page) -> "Table":
    page.get_by_text("Full Transaction Log").click()
    log = Table(page, "Description")
    expect(log.canvas).to_be_visible()
    return log


def search(page, text: str):
    box = page.get_by_label("Search by merchant or description")
    box.fill(text)
    box.press("Enter")
    settle(page)


class Table:
    """One of the app's editable tables, found by one of its headings.

    Streamlit paints these on a canvas that also holds an accessible copy of the rows in view.
    The copy is read here, and cells are changed as a user would: click, arrow keys, type.
    """

    ROW_HEIGHT = 35

    def __init__(self, page, heading: str):
        self.page = page
        self.canvas = page.locator('canvas[data-testid="data-grid-canvas"]').filter(
            has=page.locator(f'th:text-is("{heading}")'))

    def rows(self) -> list[dict[str, str]]:
        """The rows in view, as {heading: text}."""
        headings, rows = self.canvas.evaluate(
            """c => [[...c.querySelectorAll('th')].map(h => h.textContent),
                     [...c.querySelectorAll('tbody tr')].map(
                         r => [...r.querySelectorAll('td')].map(d => d.textContent))]""")
        headings = [h for h in headings if h]
        return [dict(zip(headings, r[-len(headings):])) for r in rows if any(r)]

    def column(self, heading: str) -> list[str]:
        return [row[heading] for row in self.rows()]

    def select(self, row: int, heading: str):
        column = list(self.rows()[row]).index(heading) + 1
        cell = self.canvas.locator("tbody tr").nth(row).locator(f'[aria-colindex="{column}"]')
        for _ in range(4):  # A chart that is still being drawn can move the table under the mouse.
            self.canvas.evaluate("c => c.scrollIntoView({block: 'center'})")
            self.page.wait_for_timeout(200)
            box = self.canvas.bounding_box()
            self.page.mouse.click(box["x"] + 100, box["y"] + self.ROW_HEIGHT * (row + 1.5))
            self.page.keyboard.press("Home")
            for _ in range(column - 1):
                self.page.keyboard.press("ArrowRight")
            self.page.wait_for_timeout(400)
            if cell.get_attribute("aria-selected") == "true":
                return
        raise AssertionError(f"Could not select {heading!r} in row {row}")

    def choose(self, row: int, heading: str, option: str):
        """Pick an option in a cell with a drop-down list."""
        self.select(row, heading)
        self.page.keyboard.press("Enter")
        self.page.keyboard.type(option)
        expect(self.page.get_by_role("option")).to_have_text([option])
        self.page.keyboard.press("Enter")
        eventually(lambda: self.column(heading)[row], option)
        settle(self.page)

    def type(self, row: int, heading: str, text: str):
        self.select(row, heading)
        self.page.keyboard.press("Enter")
        editor = self.page.locator("#portal input")
        expect(editor).to_be_focused()
        self.page.keyboard.press("Control+A")
        self.page.keyboard.type(text, delay=50)
        self.page.wait_for_timeout(300)  # The cell takes over what was typed after a short delay.
        self.page.keyboard.press("Enter")
        expect(editor).to_have_count(0)
        settle(self.page)

    def clear(self, row: int, heading: str):
        self.select(row, heading)
        self.page.keyboard.press("Delete")
        settle(self.page)
