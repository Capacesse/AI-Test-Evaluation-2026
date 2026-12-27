"""Shared pieces for the tests: bank statements, databases built from them, and
ways to read and use the running dashboard."""

import csv
import io
import sqlite3
import sys
import time
from contextlib import closing
from pathlib import Path

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import expect

PROJECT = Path(__file__).resolve().parent.parent
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))

from core.bootstrap import ensure_database  # noqa: E402
from core.loader import build_code_cache, load_transactions  # noqa: E402
from core.transformer import extract, transform  # noqa: E402

SAMPLE = PROJECT / "bank_export_sample.csv"

HEADING = [
    "Transaction Date", "Description", "Withdrawal Amount", "Deposit Amount", "Transaction Code",
]


# --- Statements ---------------------------------------------------------------

def statement(*rows) -> str:
    """A DBS/POSB export. Each row is (date, description, withdrawal, deposit, code).
    An empty row () makes a blank line."""
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(HEADING)
    writer.writerows(rows)
    return out.getvalue()


# One of everything, out of date order on purpose.
#
#   month     spending                                     transfers, cash   income
#   2025-01   Food & Drink 100, Subscriptions 10           Cash 200          3000
#   2025-02   Food & Drink 50, Transport 20                PayNow 30         40
#   2025-03   Shopping 70, Uncategorised 15
THREE_MONTHS = statement(
    ("05/02/2025", "FAIRPRICE XTRA JURONG SI SGP 05FEB 5264-7110-0000-0000", "50.00", "", "POS"),
    ("05/02/2025", "GRAB* GPC-000000000000 SI SGP 05FEB 5264-7110-0000-0000", "20.00", "", ""),
    ("07/02/2025", "JOHN TAN", "30.00", "", "ICT"),
    ("08/02/2025", "JOHN TAN", "", "40.00", "ICT"),
    ("04/03/2025", "MYSTERY PLACE", "15.00", "", ""),
    ("03/03/2025", "ODD SHOP", "70.00", "", "POS"),
    ("05/01/2025", "FAIRPRICE XTRA JURONG SI SGP 05JAN 5264-7110-0000-0000", "100.00", "", "POS"),
    ("10/01/2025", "GOOGLE*YOUTUBEPREMIUM G. SGP 10JAN 5264-7110-0000-0000", "10.00", "", "MST"),
    ("15/01/2025", "SALARY CREDIT JAN 2025", "", "3,000.00", "IBG"),
    ("20/01/2025", "ATM WOODLANDS", "200.00", "", "AWL"),
)


def read(text: str):
    """Read and clean a statement the way an upload does."""
    return transform(extract(io.BytesIO(text.encode("utf-8"))))


# --- Databases ----------------------------------------------------------------

def build_database(path: Path, text: str) -> str:
    """Create a database holding the given statement, and return its path."""
    source = path.with_name(path.stem + "_source.csv")
    source.write_text(text, encoding="utf-8")
    ensure_database(str(path), sample_csv=source)
    return str(path)


def import_statement(db_path, text: str) -> tuple[int, int]:
    """Add a statement to an existing database. Returns (added, duplicates)."""
    with closing(sqlite3.connect(db_path)) as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        counts = load_transactions(conn, read(text), build_code_cache(conn))
        conn.commit()
    return counts


def query(db_path, sql: str, *values) -> list[tuple]:
    with closing(sqlite3.connect(db_path)) as conn:
        return conn.execute(sql, values).fetchall()


# --- The running dashboard ----------------------------------------------------

def eventually(read_value, expected, seconds: float = 20) -> None:
    """Assert that a value arrives. The dashboard redraws shortly after each action,
    and until then a chart or table can be missing or half drawn."""
    deadline = time.monotonic() + seconds
    while True:
        try:
            seen = read_value()
        except (PlaywrightError, LookupError, ValueError) as error:
            seen = f"could not be read: {error!r}"
        if seen == expected or time.monotonic() > deadline:
            break
        time.sleep(0.2)
    assert seen == expected


def open_dashboard(page, url: str) -> None:
    page.goto(url)
    # The budget button is the last thing drawn on the page.
    expect(page.get_by_role("button", name="Save Budget Limits")).to_be_visible(timeout=60_000)


def metric(page, label: str):
    return page.get_by_test_id("stMetric").filter(has_text=label).get_by_test_id("stMetricValue")


def upload(page, text: str, name: str = "statement.csv") -> None:
    page.get_by_test_id("stFileUploaderDropzoneInput").set_input_files(
        {"name": name, "mimeType": "text/csv", "buffer": text.encode("utf-8")}
    )
    # The name appears once the app has the file.
    expect(page.get_by_test_id("stSidebar").get_by_text(name)).to_be_visible()
    page.get_by_role("button", name="Process New Transactions").click()


def chart(page, title: str) -> dict:
    """The values drawn in a chart, as {(series, label): amount}."""
    series = (
        page.get_by_test_id("stPlotlyChart")
        .filter(has_text=title)
        .locator(".js-plotly-plot")
        .evaluate(
            """plot => plot._fullData.map(s => ({
                name: s.name, sideways: s.orientation === 'h',
                x: Array.from(s.x), y: Array.from(s.y)}))""",
            timeout=5_000,
        )
    )
    values = {}
    for s in series:
        labels, amounts = (s["y"], s["x"]) if s["sideways"] else (s["x"], s["y"])
        for label, amount in zip(labels, amounts, strict=True):
            values[s["name"], label] = round(amount, 2)
    return values


def totals(page, title: str) -> dict:
    """The values drawn in a chart, as {label: amount}, whatever the series are called."""
    return {label: amount for (_, label), amount in chart(page, title).items()}


# The tables, each named by a column heading that only it has.
LOG = "Description"
BUDGETS = "Monthly Limit (SGD)"
UNCATEGORISED = "Total_SGD"


def grid(page, table: str) -> list[dict]:
    """The rows visible in a table, as {heading: text}."""
    heading, *rows = page.get_by_test_id("stDataFrame").filter(has_text=table).evaluate(
        """table => Array.from(table.querySelectorAll('canvas tr')).map(
            row => Array.from(row.children).map(cell => cell.textContent))""",
        timeout=5_000,
    )
    # A table with nothing in it draws one blank row.
    return [dict(zip(heading, row, strict=True)) for row in rows if any(row)]


def edit_cell(page, table: str, row: int, column: str, value: str) -> None:
    """Type a value into a cell. The table is drawn on a canvas, so click in the
    row and walk to the column with the arrow keys."""
    position = list(grid(page, table)[row]).index(column)
    drawn = page.get_by_test_id("stDataFrame").filter(has_text=table)
    cells = drawn.locator("canvas tbody tr").nth(row).locator("td")
    row_height = 35
    drawn.locator(".dvn-scroller").click(
        position={"x": 60, "y": row_height * (row + 1) + row_height / 2}
    )
    expect(cells.nth(0)).to_have_attribute("aria-selected", "true")
    for step in range(1, position + 1):
        page.keyboard.press("ArrowRight")
        expect(cells.nth(step)).to_have_attribute("aria-selected", "true")

    page.keyboard.press("Enter")
    editor = page.locator("#portal input").first
    expect(editor).to_be_focused()
    editor.fill(value)
    page.keyboard.press("Enter")
    expect(cells.nth(position)).to_have_text(value)
